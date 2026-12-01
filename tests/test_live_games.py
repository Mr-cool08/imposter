import re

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


def test_live_game_updates_and_expiry_are_scoped_to_each_browser(app, monkeypatch):
    now = 100.0
    monkeypatch.setattr("app.live_games.monotonic", lambda: now)
    player = app.test_client()
    admin = app.test_client()
    assert login(admin).status_code in {302, 303}

    assert player.put("/api/live-games", json=ROUND, headers=FIRST_GAME).status_code == 204
    first, = admin.get("/admin/games").json["games"]
    now += 60
    assert player.put("/api/live-games", json={**ROUND, "phase": "playing"}, headers=FIRST_GAME).status_code == 204
    assert player.put("/api/live-games", json=ROUND, headers=SECOND_GAME).status_code == 204
    games = {game["id"]: game for game in admin.get("/admin/games").json["games"]}
    assert len(games) == 2
    assert games[first["id"]]["phase"] == "playing"
    assert games[first["id"]]["startedAt"] == first["startedAt"]

    assert player.delete("/api/live-games", headers=SECOND_GAME).status_code == 204
    assert player.put("/api/live-games", json=ROUND, headers=SECOND_GAME).status_code == 204
    now += 60
    active, = admin.get("/admin/games").json["games"]
    assert active["id"] == first["id"]
    now += 60
    assert admin.get("/admin/games").json == {"games": []}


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
