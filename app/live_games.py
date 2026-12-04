from __future__ import annotations

import re
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from threading import Condition, Thread
from time import monotonic
from typing import Literal, NotRequired, TypeGuard, TypedDict

from flask import Flask, abort, request


LIVE_GAME_DISCONNECT_SECONDS = 90
LIVE_GAME_RETENTION_SECONDS = 24 * 60 * 60
MAX_TRACKED_GAMES = 1000
MAX_REPORT_BYTES = 256 * 1024
MAX_NAME_LENGTH = 32
MAX_WORD_LENGTH = 100
MAX_HINT_LENGTH = 160
MAX_QUESTION_LENGTH = 300
MAX_SAFE_INTEGER = 2 ** 53 - 1
PHASES = {"roles", "playing"}
BASE_ROLES = {"civil", "imposter", "joker", "undercover"}
TOKEN_PATTERN = re.compile(r"[0-9a-f]{64}")
DECIMAL_INTEGER_PATTERN = re.compile(r"0|-?[1-9][0-9]*")
INVALID_TEXT_CHARACTERS = re.compile(r"[\x00-\x1f\x7f\ud800-\udfff]")


class LiveCard(TypedDict):
    role: str | None
    word: str | None
    hint: str | None
    partners: list[str]


class LivePlayer(TypedDict):
    name: str
    role: str
    card: NotRequired[LiveCard]
    answer: NotRequired[int | str]


class LiveReport(TypedDict):
    phase: str
    mode: str
    selectedMode: str
    word: str | None
    pairedWord: str | None
    players: list[LivePlayer]
    question: NotRequired[str]
    alternativeQuestion: NotRequired[str]
    answerType: NotRequired[Literal["unbounded"]]


def keep_question_progress(previous: LiveReport, report: LiveReport) -> None:
    old_players, players = previous["players"], report["players"]
    old_roster = [(player["name"], player["role"]) for player in old_players]
    roster = [(player["name"], player["role"]) for player in players]
    if old_roster != roster:
        return

    # Older reports can arrive after newer answers have already been locked.
    if "question" in previous:
        report.setdefault("question", previous["question"])
        report.setdefault("alternativeQuestion", previous["alternativeQuestion"])
    # Keep unbounded strings separate from the names and integers in legacy reports.
    if "answerType" in previous and "answerType" not in report:
        report["answerType"] = previous["answerType"]
        for player in players:
            player.pop("answer", None)
    elif "answerType" in report and "answerType" not in previous:
        return
    for old_player, player in zip(old_players, players):
        if "answer" in old_player:
            player.setdefault("answer", old_player["answer"])


@dataclass(frozen=True, slots=True)
class LiveGame:
    id: str
    report: LiveReport
    started_at: str
    updated_at: str
    last_seen: float


class LiveGames:
    def __init__(self) -> None:
        self._games: dict[str, LiveGame] = {}
        self._closed: dict[str, float] = {}
        self._condition = Condition()
        self._expiry_worker_active = False

    def _prune(self, now: float) -> None:
        self._games = {
            key: game for key, game in self._games.items()
            if game.last_seen + LIVE_GAME_RETENTION_SECONDS > now
        }
        self._closed = {key: expires for key, expires in self._closed.items() if expires > now}

    def _ensure_expiry_worker(self) -> None:
        if self._expiry_worker_active:
            return
        self._expiry_worker_active = True
        Thread(target=self._expire_while_idle, name="live-game-expiry", daemon=True).start()

    def _expire_while_idle(self) -> None:
        with self._condition:
            while True:
                now = monotonic()
                self._prune(now)
                deadlines = [game.last_seen + LIVE_GAME_RETENTION_SECONDS for game in self._games.values()]
                deadlines.extend(self._closed.values())
                if not deadlines:
                    break
                # Updates and closures cannot move the earliest deadline sooner.
                self._condition.wait(timeout=min(deadlines) - now)
            self._expiry_worker_active = False

    def record(self, key: str, report: LiveReport) -> bool:
        with self._condition:
            now = monotonic()
            self._prune(now)
            existing = self._games.get(key)
            if key in self._closed:
                return True
            if existing is None and len(self._games) >= MAX_TRACKED_GAMES:
                return False
            stamp = datetime.now(UTC).isoformat(timespec="milliseconds")
            if existing and existing.report["phase"] == "playing" and report["phase"] == "roles":
                report = existing.report
                stamp = existing.updated_at
            elif existing and existing.report["mode"] == report["mode"] == "question":
                keep_question_progress(existing.report, report)
            self._games[key] = LiveGame(
                id=key[:16], report=report,
                started_at=existing.started_at if existing else stamp,
                updated_at=stamp, last_seen=now,
            )
            self._ensure_expiry_worker()
            return True

    def close(self, key: str) -> None:
        with self._condition:
            now = monotonic()
            self._prune(now)
            self._games.pop(key, None)
            # A request queued before the end of the round can arrive after this one.
            self._closed.pop(key, None)
            self._closed[key] = now + LIVE_GAME_RETENTION_SECONDS
            if len(self._closed) > MAX_TRACKED_GAMES:
                del self._closed[next(iter(self._closed))]
            self._ensure_expiry_worker()

    def snapshot(self) -> list[dict]:
        with self._condition:
            now = monotonic()
            self._prune(now)
            games = sorted(self._games.values(), key=lambda game: game.started_at, reverse=True)
        return [
            {
                "id": game.id,
                **deepcopy(game.report),
                "startedAt": game.started_at,
                "updatedAt": game.updated_at,
                "connected": now < game.last_seen + LIVE_GAME_DISCONNECT_SECONDS,
            }
            for game in games
        ]


def valid_text(value: object, max_length: int) -> TypeGuard[str]:
    return (
        isinstance(value, str)
        and 1 <= len(value) <= max_length
        and bool(value.strip())
        and INVALID_TEXT_CHARACTERS.search(value) is None
    )


def optional_text(value: object, max_length: int) -> str | None:
    if value is None or valid_text(value, max_length):
        return value
    abort(400)


def read_card(card: object, roles: set[str], max_partners: int) -> LiveCard:
    if not isinstance(card, dict):
        abort(400)
    role = card.get("role")
    if role is not None and (not isinstance(role, str) or role not in roles):
        abort(400)
    partners = card.get("partners")
    if not isinstance(partners, list) or len(partners) > max_partners:
        abort(400)
    if any(not valid_text(name, MAX_NAME_LENGTH) for name in partners):
        abort(400)
    return {
        "role": role,
        "word": optional_text(card.get("word"), MAX_WORD_LENGTH),
        "hint": optional_text(card.get("hint"), MAX_HINT_LENGTH),
        "partners": partners.copy(),
    }


def register_live_games(app: Flask) -> None:
    games = LiveGames()
    app.extensions["live_games"] = games
    rules = app.extensions["game_rules"]
    modes = frozenset(rules["modes"])
    roles = BASE_ROLES.union(rules["extras"])
    min_players = min(mode["min"] for mode in rules["modes"].values())
    max_players = rules["playerMax"]

    @app.route("/api/live-games", methods=["PUT", "DELETE"])
    def live_game():
        if not app.config["ADMIN_ENABLED"]:
            abort(404)

        authorization = request.authorization
        token = authorization.token if authorization and authorization.type == "bearer" else None
        if token is None or not TOKEN_PATTERN.fullmatch(token):
            abort(401)
        key = sha256(token.encode("ascii")).hexdigest()

        if request.method == "DELETE":
            games.close(key)
            return "", 204

        request.max_content_length = MAX_REPORT_BYTES
        try:
            report = request.get_json()
        except RecursionError:
            abort(400)
        if not isinstance(report, dict):
            abort(400)
        phase = report.get("phase")
        mode = report.get("mode")
        selected_mode = report.get("selectedMode", mode)
        players = report.get("players")
        if not isinstance(phase, str) or phase not in PHASES or not isinstance(mode, str) or mode not in modes:
            abort(400)
        if not isinstance(selected_mode, str) or selected_mode not in modes:
            abort(400)
        if not isinstance(players, list) or not min_players <= len(players) <= max_players:
            abort(400)

        question_mode = mode == "question"
        has_questions = "question" in report or "alternativeQuestion" in report
        unbounded_answers = question_mode and report.get("answerType") == "unbounded"
        if question_mode and "answerType" in report and (not unbounded_answers or not has_questions):
            abort(400)
        roster: list[LivePlayer] = []
        for player in players:
            if not isinstance(player, dict):
                abort(400)
            name, role = player.get("name"), player.get("role")
            if not valid_text(name, MAX_NAME_LENGTH) or not isinstance(role, str) or role not in roles:
                abort(400)
            entry: LivePlayer = {"name": name, "role": role}
            if question_mode and "answer" in player:
                if not has_questions:
                    abort(400)
                answer = player["answer"]
                if unbounded_answers:
                    if not isinstance(answer, str) or DECIMAL_INTEGER_PATTERN.fullmatch(answer) is None:
                        abort(400)
                    entry["answer"] = answer
                elif type(answer) is int and -MAX_SAFE_INTEGER <= answer <= MAX_SAFE_INTEGER:
                    entry["answer"] = answer
                elif valid_text(answer, MAX_NAME_LENGTH):
                    entry["answer"] = answer
                else:
                    abort(400)
            elif not question_mode and "card" in player:
                entry["card"] = read_card(player["card"], roles, len(players) - 1)
            roster.append(entry)

        names = {player["name"] for player in roster}
        if any("card" in player and not names.issuperset(player["card"]["partners"]) for player in roster):
            abort(400)
        if not unbounded_answers and any(
            isinstance(player.get("answer"), str) and player["answer"] not in names for player in roster
        ):
            abort(400)

        live_report: LiveReport = {
            "phase": phase,
            "mode": mode,
            "selectedMode": selected_mode,
            "word": None if question_mode else optional_text(report.get("word"), MAX_WORD_LENGTH),
            "pairedWord": None if question_mode else optional_text(report.get("pairedWord"), MAX_WORD_LENGTH),
            "players": roster,
        }
        if question_mode and has_questions:
            question, alternative = report.get("question"), report.get("alternativeQuestion")
            if not valid_text(question, MAX_QUESTION_LENGTH) or not valid_text(alternative, MAX_QUESTION_LENGTH):
                abort(400)
            live_report["question"] = question
            live_report["alternativeQuestion"] = alternative
            if unbounded_answers:
                live_report["answerType"] = "unbounded"

        if not games.record(key, live_report):
            abort(503)
        return "", 204
