import re
from datetime import UTC, datetime, timedelta
from threading import Thread
from types import SimpleNamespace

import pytest

from app import create_app


ADMIN_USERNAME = "speladmin"
ADMIN_PASSWORD = "test-password"
ROUND_WORD = "Hemligt äpple"
ROUND_HINT = "Hemlig fruktledtråd"
ROUND = {
    "phase": "roles",
    "mode": "classic",
    "selectedMode": "classic",
    "word": ROUND_WORD,
    "pairedWord": None,
    "players": [
        {
            "name": "Alva", "role": "civil",
            "card": {"role": "civil", "word": ROUND_WORD, "hint": None, "partners": []},
        },
        {
            "name": "Bo", "role": "imposter",
            "card": {"role": "imposter", "word": None, "hint": ROUND_HINT, "partners": []},
        },
        {
            "name": "Cia", "role": "civil",
            "card": {"role": "civil", "word": ROUND_WORD, "hint": None, "partners": []},
        },
    ],
}
FIRST_GAME = {"Authorization": "Bearer " + "a" * 64}
SECOND_GAME = {"Authorization": "Bearer " + "b" * 64}


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("ADMIN_USERNAME", ADMIN_USERNAME)
    monkeypatch.setenv("ADMIN_PASSWORD", ADMIN_PASSWORD)
    return create_app({"TESTING": True})


def csrf_token(response):
    token = re.search(
        r'<input\b(?=[^>]*\bname="csrf_token")(?=[^>]*\bvalue="([^"]+)")[^>]*>',
        response.get_data(as_text=True),
    )
    assert token is not None
    return token.group(1)


def login(client, password=ADMIN_PASSWORD):
    return client.post("/admin/login", data={
        "username": ADMIN_USERNAME,
        "password": password,
        "csrf_token": csrf_token(client.get("/admin")),
    })


@pytest.mark.parametrize("missing_key", ["ADMIN_USERNAME", "ADMIN_PASSWORD"])
def test_admin_and_game_reporting_require_both_env_variables(monkeypatch, missing_key):
    monkeypatch.setenv("ADMIN_USERNAME", ADMIN_USERNAME)
    monkeypatch.setenv("ADMIN_PASSWORD", ADMIN_PASSWORD)
    monkeypatch.setenv(missing_key, "")
    client = create_app({"TESTING": True}).test_client()

    assert 'data-live-games="true"' not in client.get("/").get_data(as_text=True)
    assert client.get("/admin").status_code == 404
    assert client.get("/admin/games").status_code == 404
    assert client.put("/api/live-games", json=ROUND, headers=FIRST_GAME).status_code == 404


def test_admin_authentication_and_logout_protect_active_game_data(app):
    browser = app.test_client()
    assert 'data-live-games="true"' in browser.get("/").get_data(as_text=True)
    report = browser.put("/api/live-games", json=ROUND, headers=FIRST_GAME)
    assert report.status_code == 204
    assert not report.data

    anonymous_dashboard = browser.get("/admin")
    assert anonymous_dashboard.status_code == 200
    assert anonymous_dashboard.cache_control.no_store
    anonymous_games = browser.get("/admin/games", headers={"Accept": "text/html"})
    assert anonymous_games.status_code == 401
    for response in (anonymous_dashboard, anonymous_games, browser.get("/")):
        assert all(text not in response.get_data(as_text=True) for text in ("Alva", ROUND_WORD, ROUND_HINT))
    assert browser.get("/api/live-games", headers=FIRST_GAME).status_code == 405

    invalid_login = browser.post("/admin/login", data={
        "username": ADMIN_USERNAME, "password": ADMIN_PASSWORD,
    })
    assert invalid_login.status_code == 400
    assert login(browser, "wrong password").status_code == 401
    assert browser.get("/admin/games").status_code == 401
    accepted_login = login(browser)
    assert accepted_login.status_code in {302, 303}
    session_cookie = accepted_login.headers["Set-Cookie"]
    assert all(attribute in session_cookie for attribute in ("HttpOnly", "Path=/admin", "SameSite=Strict"))

    private_games = browser.get("/admin/games")
    assert private_games.status_code == 200
    assert private_games.cache_control.no_store
    game, = private_games.json["games"]
    assert {key: game[key] for key in ROUND} == ROUND
    assert FIRST_GAME["Authorization"].split()[1] not in private_games.get_data(as_text=True)
    assert app.test_client().get("/admin/games").status_code == 401

    dashboard = browser.get("/admin")
    assert dashboard.status_code == 200
    assert dashboard.cache_control.no_store
    assert browser.post("/admin/logout").status_code == 400
    assert browser.get("/admin/games").status_code == 200
    assert browser.post("/admin/logout", data={"csrf_token": csrf_token(dashboard)}).status_code in {302, 303}
    assert browser.get("/admin/games").status_code == 401


def test_admin_keeps_only_the_roster_and_status_for_question_rounds(app):
    browser = app.test_client()
    report = {
        **ROUND,
        "mode": "question",
        "selectedMode": "question",
        "question": "Vad tycker du om stark mat?",
        "alternativeQuestion": "Vad tycker du om sur mat?",
        "answers": [0, 5, 10],
        "players": [{**player, "answer": 5} for player in ROUND["players"]],
    }
    assert browser.put("/api/live-games", json=report, headers=FIRST_GAME).status_code == 204
    assert login(browser).status_code == 303

    game, = browser.get("/admin/games").json["games"]
    assert {key: game[key] for key in report if key in game} == {
        "phase": "roles",
        "mode": "question",
        "selectedMode": "question",
        "word": None,
        "pairedWord": None,
        "players": [{"name": player["name"], "role": player["role"]} for player in ROUND["players"]],
    }
    html = browser.get("/admin/games", headers={"Accept": "text/html"}).get_data(as_text=True)
    assert "Frågeimposter" in html
    assert "Svarar på frågor" in html
    assert "Kortinnehåll" not in html
    assert all(text not in html for text in (ROUND_WORD, ROUND_HINT, report["question"], report["alternativeQuestion"]))


def test_disconnected_live_game_stays_visible_and_reconnects_on_the_same_row(app, monkeypatch):
    now = 0.0
    started_at = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    monkeypatch.setattr("app.live_games.monotonic", lambda: now)
    monkeypatch.setattr("app.live_games.datetime", SimpleNamespace(
        now=lambda tz: (started_at + timedelta(seconds=now)).astimezone(tz),
    ))
    player = app.test_client()
    admin = app.test_client()
    assert login(admin).status_code in {302, 303}

    assert player.put("/api/live-games", json=ROUND, headers=FIRST_GAME).status_code == 204
    first, = admin.get("/admin/games").json["games"]
    assert first["connected"] is True
    assert datetime.fromisoformat(first["updatedAt"]) == started_at

    now += 89
    assert admin.get("/admin/games").json == {"games": [first]}
    now += 1
    assert admin.get("/admin/games").json == {"games": [{**first, "connected": False}]}
    anonymous_games = app.test_client().get("/admin/games")
    assert anonymous_games.status_code == 401
    assert ROUND_WORD not in anonymous_games.get_data(as_text=True)

    now += 3600
    assert player.put("/api/live-games", json={**ROUND, "phase": "playing"}, headers=FIRST_GAME).status_code == 204
    reconnected, = admin.get("/admin/games").json["games"]
    assert reconnected == {
        **first,
        "phase": "playing",
        "connected": True,
        "updatedAt": (started_at + timedelta(seconds=now)).isoformat(timespec="milliseconds"),
    }

    # A delayed report can signal contact without reverting the round to role handoff.
    now += 90
    assert player.put("/api/live-games", json=ROUND, headers=FIRST_GAME).status_code == 204
    assert admin.get("/admin/games").json == {"games": [reconnected]}


def test_live_game_expires_24_hours_after_latest_report(app, monkeypatch):
    now = 0.0
    monkeypatch.setattr("app.live_games.monotonic", lambda: now)
    player = app.test_client()
    admin = app.test_client()
    assert login(admin).status_code in {302, 303}
    assert player.put("/api/live-games", json=ROUND, headers=FIRST_GAME).status_code == 204

    now += 60 * 60
    assert player.put("/api/live-games", json=ROUND, headers=FIRST_GAME).status_code == 204
    latest, = admin.get("/admin/games").json["games"]

    now += 24 * 60 * 60 - 1
    assert admin.get("/admin/games").json == {"games": [{**latest, "connected": False}]}
    now += 1
    assert admin.get("/admin/games").json == {"games": []}


def test_live_game_is_purged_when_the_server_is_idle(app, monkeypatch):
    workers = []

    def capture_worker(*args, **kwargs):
        worker = Thread(*args, **kwargs)
        workers.append(worker)
        return worker

    monkeypatch.setattr("app.live_games.Thread", capture_worker)
    monkeypatch.setattr("app.live_games.LIVE_GAME_RETENTION_SECONDS", 0.05)
    player = app.test_client()
    assert player.put("/api/live-games", json=ROUND, headers=FIRST_GAME).status_code == 204

    worker, = workers
    worker.join(timeout=5)
    assert not worker.is_alive()
    # Check storage directly so a snapshot cannot trigger the cleanup being tested.
    assert app.extensions["live_games"]._games == {}


def test_closing_disconnected_live_game_removes_only_that_round(app, monkeypatch):
    now = 0.0
    monkeypatch.setattr("app.live_games.monotonic", lambda: now)
    player = app.test_client()
    admin = app.test_client()
    assert login(admin).status_code in {302, 303}
    assert player.put("/api/live-games", json=ROUND, headers=FIRST_GAME).status_code == 204
    first, = admin.get("/admin/games").json["games"]
    assert player.put("/api/live-games", json=ROUND, headers=SECOND_GAME).status_code == 204

    now += 90
    assert len(admin.get("/admin/games").json["games"]) == 2
    assert player.delete("/api/live-games", headers=SECOND_GAME).status_code == 204
    assert admin.get("/admin/games").json == {"games": [{**first, "connected": False}]}

    assert player.put("/api/live-games", json=ROUND, headers=SECOND_GAME).status_code == 204
    assert admin.get("/admin/games").json == {"games": [{**first, "connected": False}]}


def test_live_game_reporting_rejects_bad_credentials_and_invalid_rounds(app):
    player = app.test_client()
    assert player.put("/api/live-games", json=ROUND).status_code == 401
    assert player.delete("/api/live-games", headers={"Authorization": "Bearer short"}).status_code == 401
    assert player.put("/api/live-games", json={**ROUND, "phase": "reveal"}, headers=FIRST_GAME).status_code == 400
    assert player.put("/api/live-games", json={**ROUND, "players": []}, headers=FIRST_GAME).status_code == 400
    assert player.put("/api/live-games", json={**ROUND, "word": ["äpple"]}, headers=FIRST_GAME).status_code == 400
    roster = ROUND["players"].copy()
    roster[1] = {**roster[1], "card": {**roster[1]["card"], "partners": ["Saknad spelare"]}}
    assert player.put("/api/live-games", json={**ROUND, "players": roster}, headers=FIRST_GAME).status_code == 400
    assert app.extensions["live_games"].snapshot() == []
