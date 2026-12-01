from __future__ import annotations

import re
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from threading import Lock
from time import monotonic
from typing import NotRequired, TypeGuard, TypedDict

from flask import Flask, abort, request


LIVE_GAME_TTL = 90
MAX_TRACKED_GAMES = 1000
MAX_REPORT_BYTES = 256 * 1024
MAX_NAME_LENGTH = 32
MAX_WORD_LENGTH = 100
MAX_HINT_LENGTH = 160
PHASES = {"roles", "playing"}
BASE_ROLES = {"civil", "imposter", "joker", "undercover"}
TOKEN_PATTERN = re.compile(r"[0-9a-f]{64}")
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


class LiveReport(TypedDict):
    phase: str
    mode: str
    selectedMode: str
    word: str | None
    pairedWord: str | None
    players: list[LivePlayer]


@dataclass(frozen=True, slots=True)
class LiveGame:
    id: str
    report: LiveReport
    started_at: str
    updated_at: str
    expires_at: float


class LiveGames:
    def __init__(self) -> None:
        self._games: dict[str, LiveGame] = {}
        self._closed: dict[str, float] = {}
        self._lock = Lock()

    def _prune(self, now: float) -> None:
        self._games = {key: game for key, game in self._games.items() if game.expires_at > now}
        self._closed = {key: expires for key, expires in self._closed.items() if expires > now}

    def record(self, key: str, report: LiveReport) -> bool:
        with self._lock:
            now = monotonic()
            self._prune(now)
            existing = self._games.get(key)
            if key in self._closed or (existing and existing.report["phase"] == "playing" and report["phase"] == "roles"):
                return True
            if existing is None and len(self._games) >= MAX_TRACKED_GAMES:
                return False
            stamp = datetime.now(UTC).isoformat(timespec="milliseconds")
            self._games[key] = LiveGame(
                id=key[:16], report=report,
                started_at=existing.started_at if existing else stamp,
                updated_at=stamp, expires_at=now + LIVE_GAME_TTL,
            )
            return True

    def close(self, key: str) -> None:
        with self._lock:
            now = monotonic()
            self._prune(now)
            self._games.pop(key, None)
            # A request queued before the end of the round can arrive after this one.
            self._closed.pop(key, None)
            self._closed[key] = now + LIVE_GAME_TTL
            if len(self._closed) > MAX_TRACKED_GAMES:
                del self._closed[next(iter(self._closed))]

    def snapshot(self) -> list[dict]:
        with self._lock:
            self._prune(monotonic())
            games = sorted(self._games.values(), key=lambda game: game.started_at, reverse=True)
        return [
            {
                "id": game.id,
                **deepcopy(game.report),
                "startedAt": game.started_at,
                "updatedAt": game.updated_at,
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

        roster: list[LivePlayer] = []
        for player in players:
            if not isinstance(player, dict):
                abort(400)
            name, role = player.get("name"), player.get("role")
            if not valid_text(name, MAX_NAME_LENGTH) or not isinstance(role, str) or role not in roles:
                abort(400)
            entry: LivePlayer = {"name": name, "role": role}
            if "card" in player:
                entry["card"] = read_card(player["card"], roles, len(players) - 1)
            roster.append(entry)

        names = {player["name"] for player in roster}
        if any("card" in player and not names.issuperset(player["card"]["partners"]) for player in roster):
            abort(400)

        if not games.record(key, {
            "phase": phase,
            "mode": mode,
            "selectedMode": selected_mode,
            "word": optional_text(report.get("word"), MAX_WORD_LENGTH),
            "pairedWord": optional_text(report.get("pairedWord"), MAX_WORD_LENGTH),
            "players": roster,
        }):
            abort(503)
        return "", 204
