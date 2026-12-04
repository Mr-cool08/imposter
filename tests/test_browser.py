"""Browser journeys from setup through private cards, voting, and shared reveal."""

import json
import os
import re
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from threading import Event, Thread
from urllib.parse import urlsplit

import pytest

IN_CI = os.getenv("CI", "").lower() in {"1", "true"}
if IN_CI:
    from playwright import sync_api as playwright_api
else:
    playwright_api = pytest.importorskip("playwright.sync_api")


@contextmanager
def serve_app(app):
    from werkzeug.serving import make_server

    server = make_server("127.0.0.1", 0, app, threaded=True)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=5)


@pytest.fixture(scope="module")
def app_url():
    external_url = os.getenv("IMPOSTER_TEST_URL")
    if external_url:
        yield external_url.rstrip("/")
        return

    from app import create_app

    app = create_app({"APP_NAME": "Imposter Party", "TRUSTED_HOSTS": None})
    with serve_app(app) as url:
        yield url


@pytest.fixture(scope="module")
def chromium():
    with playwright_api.sync_playwright() as playwright:
        channel = os.getenv("IMPOSTER_BROWSER_CHANNEL")
        browser_type = playwright.chromium
        if not channel:
            if Path(browser_type.executable_path).exists():
                # Use the full Chromium browser so tab focus behaves like installed Chrome.
                channel = "chromium"
            else:
                message = "Install Chromium with `python -m playwright install chromium`."
                if IN_CI:
                    pytest.fail(message)
                local_chrome = Path(os.getenv("PROGRAMFILES", "/opt")) / (
                    "Google/Chrome/Application/chrome.exe" if os.name == "nt" else "google/chrome/chrome"
                )
                if not local_chrome.exists():
                    pytest.skip(message)
                channel = "chrome"
        browser = browser_type.launch(channel=channel, headless=True)
        try:
            yield browser, playwright.devices["Pixel 7"]
        finally:
            browser.close()


def expect_no_horizontal_scroll(page):
    assert page.evaluate("document.documentElement.scrollWidth") <= page.viewport_size["width"]


def expect_no_clue_timer_controls(page):
    removed_controls = page.get_by_test_id(re.compile(r"local-(clue-next|end-discussion)$"))
    playwright_api.expect(removed_controls).to_have_count(0)
    playwright_api.expect(page.get_by_role("timer")).to_have_count(0)


@pytest.mark.parametrize("device", ["desktop", "mobile"])
def test_start_page_and_public_apis(app_url, chromium, device):
    browser, mobile = chromium
    options = mobile if device == "mobile" else {"viewport": {"width": 1440, "height": 900}}
    context = browser.new_context(base_url=app_url, **options)
    page = context.new_page()
    try:
        page.add_init_script("""() => {
            for (const key of ["imposter:preferences", "imposter:localSettings"]) {
                if (localStorage.getItem(key) === null) {
                    localStorage.setItem(key, JSON.stringify({ language: "en" }));
                }
            }
        }""")
        errors = []
        requests = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda request: requests.append(request.url))
        response = page.goto(app_url)
        assert response is not None and response.ok
        playwright_api.expect(page.locator("html")).to_have_attribute("lang", "sv")
        playwright_api.expect(page.get_by_test_id("local-player-name")).to_be_visible()
        playwright_api.expect(page.get_by_test_id("local-start")).to_be_disabled()
        playwright_api.expect(page.get_by_text("Onlinespel", exact=True)).to_have_count(0)
        expect_no_clue_timer_controls(page)
        playwright_api.expect(page.get_by_test_id("local-start-voting")).to_have_count(0)
        assert page.request.get(f"{app_url}/healthz").ok
        catalog = page.request.get(f"{app_url}/api/content/manifest").json()
        category_ids = {entry["id"] for entry in catalog["categories"]}
        assert category_ids >= {"minecraft", "clash-royale"}
        groups = page.locator(".category-groups")
        cards = groups.locator(".category-card[data-category]")
        playwright_api.expect(cards).to_have_count(len(category_ids))
        assert set(cards.evaluate_all("cards => cards.map(card => card.dataset.category)")) == category_ids
        for name, category_id in (
            ("Spel och underhållning", "minecraft"),
            ("Vardag", "everyday"),
            ("Teknik och fordon", "technology"),
            ("Natur och fritid", "nature"),
        ):
            group = groups.get_by_role("region", name=name, exact=True)
            heading = group.get_by_role("heading", level=3, name=name, exact=True)
            playwright_api.expect(heading).to_be_visible()
            playwright_api.expect(heading.locator("input, button, a, [tabindex]")).to_have_count(0)
            assert heading.evaluate("heading => heading.tabIndex") == -1
            playwright_api.expect(group.locator(f'[data-category="{category_id}"]')).to_be_visible()
        playwright_api.expect(page.locator('link[rel="manifest"]')).to_have_count(0)
        expect_no_horizontal_scroll(page)

        page.locator("#preferences-menu > summary").click()
        playwright_api.expect(page.get_by_text("Spela utan nätverk", exact=True)).to_have_count(0)
        playwright_api.expect(page.locator("#app-language")).to_have_count(0)
        swedish = page.request.get("/api/i18n/sv.json").json()
        settings = page.locator("#local-view")
        playwright_api.expect(settings.get_by_role("heading", name=swedish["local.setup.title"], exact=True)).to_be_visible()
        playwright_api.expect(settings.get_by_label(swedish["settings.language"], exact=True)).to_have_count(0)
        page.locator("#app-theme").select_option("light")
        playwright_api.expect(page.locator("html")).to_have_attribute("data-theme", "light")
        page.reload()
        playwright_api.expect(page.locator("html")).to_have_attribute("lang", "sv")
        playwright_api.expect(page.locator("html")).to_have_attribute("data-theme", "light")
        playwright_api.expect(page.get_by_test_id("local-player-name")).to_be_visible()
        add_players(page, ["Anna", "Bo", "Cecilia"])
        expect_no_horizontal_scroll(page)
        origin = urlsplit(app_url).netloc
        assert all(urlsplit(url).netloc == origin for url in requests if url.startswith(("http:", "https:")))
        assert not any("socket.io" in url or "/js/online.mjs" in url or "/api/i18n/en.json" in url for url in requests)
        assert page.evaluate("async () => (await navigator.serviceWorker?.getRegistrations())?.length ?? 0") == 0
        assert not errors
    finally:
        context.close()


def expect_rules_content(page, translations):
    expect = playwright_api.expect
    guide = page.get_by_test_id("rules-guide")
    expect(guide.get_by_role("heading", name=translations["guide.title"], exact=True)).to_be_visible()

    steps = guide.locator("#guide-steps")
    for step in ("setup", "cards", "reveal"):
        title = translations[f"guide.steps.{step}.title"]
        expect(steps.get_by_text(title, exact=True)).to_be_visible()
        description = translations[f"guide.steps.{step}.text"]
        expect(steps.get_by_text(description, exact=True)).to_be_visible()

    modes = guide.locator("#guide-modes")
    for mode in ("classic", "question", "random", "joker", "undercover", "alliance", "chaos", "none", "reverse", "all"):
        entry = modes.locator(f'[data-mode="{mode}"]')
        expect(entry.get_by_text(translations[f"ui.mode.{mode}"], exact=True)).to_be_visible()
        expect(entry.get_by_text(translations[f"guide.mode.{mode}"], exact=True)).to_be_visible()
    expect(modes.locator('[data-mode="random"] [data-mode]')).to_have_count(3)
    expect(modes.locator('[data-mode="blind"]')).to_have_count(0)

    roles = guide.locator("#guide-roles")
    for role in ("civil", "imposter", "joker", "spy", "accomplice", "double_agent", "undercover"):
        entry = roles.locator(f'[data-role="{role}"]')
        expect(entry.get_by_text(translations[f"rules.roleName.{role}"], exact=True)).to_be_visible()
        expect(entry.get_by_text(translations[f"guide.role.{role}"], exact=True)).to_be_visible()

    tabletop = roles.locator("details")
    tabletop.get_by_text(translations["guide.roles.tabletop"], exact=True).click()
    for role in ("detective", "guardian"):
        entry = tabletop.locator(f'[data-role="{role}"]')
        expect(entry.get_by_text(translations[f"guide.role.{role}"], exact=True)).to_be_visible()


def test_rules_page_direct_entry_and_navigation(app_url, chromium):
    browser, mobile = chromium
    context = browser.new_context(base_url=app_url, **mobile)
    page = context.new_page()
    expect = playwright_api.expect
    try:
        page.goto(f"{app_url}/#regler")
        swedish = page.request.get("/api/i18n/sv.json").json()
        expect_rules_content(page, swedish)
        expect(page.get_by_test_id("local-player-name")).not_to_be_visible()
        expect_no_horizontal_scroll(page)

        page.get_by_role("link", name=swedish["guide.back"], exact=True).click()
        expect(page.get_by_test_id("local-player-name")).to_be_visible()
        expect(page.get_by_test_id("rules-guide")).not_to_be_visible()
        page.get_by_role("link", name=swedish["guide.navigation"], exact=True).click()
        expect(page).to_have_url(re.compile(r"#regler$"))
        expect(page.get_by_test_id("rules-guide")).to_be_visible()
        page.go_back()
        expect(page.get_by_test_id("local-player-name")).to_be_visible()
        expect(page.get_by_test_id("rules-guide")).not_to_be_visible()
    finally:
        context.close()


def add_players(page, names):
    name_input = page.get_by_test_id("local-player-name")
    for name in names:
        name_input.fill(name)
        page.get_by_test_id("local-add-player").click()
    playwright_api.expect(page.get_by_test_id("local-start")).to_be_enabled(timeout=15000)


def saved_players(page):
    return page.evaluate("""() => JSON.parse(localStorage.getItem("imposter:localPlayers"))""")


def test_reorder_players_on_narrow_touch_screen(app_url, chromium):
    browser, mobile = chromium
    expect = playwright_api.expect
    viewport = {"width": 320, "height": 568}
    options = {**mobile, "viewport": viewport, "screen": viewport}
    with browser.new_context(base_url=app_url, **options) as context:
        page = context.new_page()
        page.goto(app_url)
        long_name = "WilhelminaKristofferssonLindberg"
        add_players(page, ["Anna", long_name, "Cia"])
        original = saved_players(page)
        names = page.locator(".local-player-name")
        move_up = page.get_by_role("button", name=f"Flytta {long_name} upp", exact=True)
        move_down = page.get_by_role("button", name="Flytta Anna ner", exact=True)

        expect(page.get_by_role("button", name="Flytta Anna upp", exact=True)).to_be_disabled()
        expect(page.get_by_role("button", name="Flytta Cia ner", exact=True)).to_be_disabled()
        for control in (move_up, move_down):
            bounds = control.bounding_box()
            assert bounds is not None and bounds["width"] >= 44 and bounds["height"] >= 44
        move_up.tap()
        expect(names).to_have_text([long_name, "Anna", "Cia"])
        expect(move_up).to_be_disabled()
        move_down.tap()
        reordered = [long_name, "Cia", "Anna"]
        expect(names).to_have_text(reordered)
        expect(move_down).to_be_disabled()
        assert saved_players(page) == [original[1], original[2], original[0]]

        page.reload()
        expect(names).to_have_text(reordered)
        expect_no_horizontal_scroll(page)

        row = page.locator(".local-player-row").first
        row.get_by_role("button", name=f"Redigera {long_name}", exact=True).tap()
        expect(row.get_by_role("textbox", name="Namn", exact=True)).to_have_value(long_name)
        expect_no_horizontal_scroll(page)
        page.get_by_role("button", name="Avbryt", exact=True).tap()

        open_random_settings(page)
        expect_no_horizontal_scroll(page)
        page.locator('select[name="mode"]').select_option("classic")
        page.get_by_test_id("local-start").tap()
        read_private_cards(page, reordered)


def test_edit_player_and_undo_roster_removals(app_url, chromium):
    browser, mobile = chromium
    expect = playwright_api.expect
    with browser.new_context(base_url=app_url, **mobile) as context:
        page = context.new_page()
        page.goto(app_url)
        add_players(page, ["Anna", "Bo", "Cia"])
        original = saved_players(page)
        rows = page.locator(".local-player-row")
        player = rows.nth(1)
        start = page.get_by_test_id("local-start")
        count = page.locator(".local-player-count")
        undo = page.get_by_role("button", name="Ångra", exact=True)

        player.get_by_role("button", name="Redigera Bo", exact=True).click()
        name = player.get_by_role("textbox", name="Namn", exact=True)
        expect(name).to_have_value("Bo")
        name.fill(" anna ")
        player.get_by_role("button", name="Spara namn", exact=True).click()
        expect(page.get_by_text("En spelare har redan det namnet.", exact=True)).to_be_visible()
        assert saved_players(page) == original

        name.fill("  Bea   Lind  ")
        player.get_by_role("button", name="Spara namn", exact=True).click()
        edited = [original[0], {**original[1], "name": "Bea Lind"}, original[2]]
        expect(rows.locator(".local-player-name")).to_have_text(["Anna", "Bea Lind", "Cia"])
        assert saved_players(page) == edited

        player.get_by_role("button", name="Ta bort Bea Lind", exact=True).click()
        expect(count).to_have_text("2 av 20 spelare")
        expect(start).to_be_disabled()
        assert saved_players(page) == [edited[0], edited[2]]
        undo.click()
        expect(rows.locator(".local-player-name")).to_have_text(["Anna", "Bea Lind", "Cia"])
        expect(count).to_have_text("3 av 20 spelare")
        expect(start).to_be_enabled()
        assert saved_players(page) == edited

        page.get_by_role("button", name="Rensa namn", exact=True).click()
        expect(rows).to_have_count(0)
        expect(count).to_have_text("0 av 20 spelare")
        expect(start).to_be_disabled()
        assert saved_players(page) == []
        undo.click()
        expect(count).to_have_text("3 av 20 spelare")
        expect(start).to_be_enabled()
        assert saved_players(page) == edited

        page.reload()
        expect(rows.locator(".local-player-name")).to_have_text(["Anna", "Bea Lind", "Cia"])
        expect_no_horizontal_scroll(page)


def test_roster_changes_respect_disabled_name_persistence(app_url, chromium):
    browser, _ = chromium
    expect = playwright_api.expect
    with browser.new_context(base_url=app_url) as context:
        page = context.new_page()
        page.goto(app_url)
        add_players(page, ["Anna", "Bo", "Cia"])
        preferences = page.locator("#preferences-menu > summary")
        preferences.click()
        page.get_by_label("Spara spelarnamn", exact=True).uncheck()
        preferences.click()
        assert saved_players(page) is None

        player = page.locator(".local-player-row").nth(1)
        player.get_by_role("button", name="Redigera Bo", exact=True).click()
        player.get_by_role("textbox", name="Namn", exact=True).fill("Bea")
        player.get_by_role("button", name="Spara namn", exact=True).click()
        player.get_by_role("button", name="Ta bort Bea", exact=True).click()
        page.get_by_role("button", name="Ångra", exact=True).click()
        expect(player.locator(".local-player-name")).to_have_text("Bea")
        assert saved_players(page) is None
        page.reload()
        expect(page.locator(".local-player-row")).to_have_count(0)
        expect(page.get_by_test_id("local-start")).to_be_disabled()


def test_start_explains_when_undercover_has_no_word_pairs(app_url, chromium):
    browser, mobile = chromium
    expect = playwright_api.expect
    with browser.new_context(base_url=app_url, **mobile) as context:
        page = context.new_page()
        page.goto(app_url)
        translations = page.request.get("/api/i18n/sv.json").json()
        start = page.get_by_test_id("local-start")
        reason = page.locator("#local-start-help")
        expect(start).to_be_disabled()
        expect(start).to_have_attribute("aria-describedby", re.compile(r"(?:^|\s)local-start-help(?:\s|$)"))
        expect(reason).to_have_attribute("role", "status")
        expect(reason).to_have_attribute("aria-atomic", "true")
        expect(reason).to_have_text(translations["local.players.minimum"])

        add_players(page, ["Alex", "Bo", "Cia"])
        expect(reason).to_be_empty()
        page.get_by_role("button", name="Rensa kategorier", exact=True).click()
        minecraft = page.locator('[data-category="minecraft"] .category-card__select input')
        minecraft.check()
        expect(reason).to_have_text(translations["settings.issue.no_words"])
        page.get_by_role("checkbox", name="Expert", exact=True).check()
        expect(start).to_be_enabled()
        page.locator('select[name="mode"]').select_option("undercover")
        expect(start).to_be_disabled()
        expect(reason).to_be_visible()
        expect(reason).to_have_text(translations["settings.issue.no_pairs"])

        food = page.locator('[data-category="food"] .category-card__select input')
        food.check()
        expect(start).to_be_enabled()
        expect(reason).to_be_empty()


def test_existing_service_worker_releases_the_website(chromium):
    from flask import Response, request

    from app import create_app

    app = create_app({"APP_NAME": "Imposter Party", "TRUSTED_HOSTS": None})
    publish_update = Event()

    @app.before_request
    def serve_legacy_worker():
        if request.path == "/sw.js" and not publish_update.is_set():
            return Response("""
                self.addEventListener("activate", event => event.waitUntil(self.clients.claim()));
                self.addEventListener("fetch", event => {
                    if (new URL(event.request.url).pathname === "/") {
                        event.respondWith(caches.match("/"));
                    }
                });
            """, mimetype="text/javascript", headers={"Cache-Control": "no-cache"})

    browser, _ = chromium
    with serve_app(app) as url, browser.new_context(base_url=url) as context:
        page = context.new_page()
        page.goto(url)
        add_players(page, ["Ellie", "Samir", "Lo"])
        page.evaluate("""async () => {
            const shell = await caches.open("imposter-shell-test");
            await shell.put("/", new Response("Cached legacy page"));
            await caches.open("imposter-content-test");
            await caches.open("unrelated-cache");
            await navigator.serviceWorker.register("/sw.js");
        }""")
        page.wait_for_function("navigator.serviceWorker.controller !== null")
        assert page.evaluate("async () => (await fetch('/')).text()") == "Cached legacy page"

        publish_update.set()
        page.evaluate("""async () => {
            const registration = await navigator.serviceWorker.getRegistration();
            registration.addEventListener("updatefound", () => {
                window.updatedWorker = registration.installing;
            }, { once: true });
            await registration.update();
        }""")
        page.wait_for_function("window.updatedWorker?.state === 'activated'")
        assert page.evaluate("async () => !(await navigator.serviceWorker.getRegistration())")
        assert page.evaluate("caches.keys()") == ["unrelated-cache"]

        response = page.reload()
        assert response is not None and response.ok and not response.from_service_worker
        playwright_api.expect(page.get_by_test_id("local-player-name")).to_be_visible()
        playwright_api.expect(page.get_by_text("Ellie", exact=True)).to_be_visible()


def read_private_cards(page, names, *, check_privacy=False):
    expect = playwright_api.expect
    handoff = page.get_by_test_id("local-handoff")
    private_content = page.get_by_test_id("local-private-content")
    reveal = page.get_by_test_id("local-show-roles")
    start_voting = page.get_by_test_id("local-start-voting")
    first_clue_giver = page.get_by_test_id("local-first-clue-giver")
    cards = []
    other_tab = None
    if check_privacy:
        other_tab = page.context.new_page()
        # Headless Playwright emulates focus per page unless it is disabled.
        for tab in (page, other_tab):
            page.context.new_cdp_session(tab).send("Emulation.setFocusEmulationEnabled", {"enabled": False})
        page.bring_to_front()

    for index, name in enumerate(names):
        expect(handoff.get_by_role("heading", level=1)).to_contain_text(name)
        expect(private_content).to_have_count(0)
        expect(reveal).to_have_count(0)
        expect(start_voting).to_have_count(0)
        expect(first_clue_giver).to_have_count(0)
        page.get_by_test_id("local-show-private").click()
        expect(private_content).to_be_visible()
        expect(first_clue_giver).to_have_count(0)
        value = private_content.locator(".local-card-value").inner_text()
        assert value
        if index == 0 and other_tab is not None:
            other_tab.bring_to_front()
            page.wait_for_function("!document.hasFocus()")
            expect(private_content).to_have_count(0)
            other_tab.close()
            page.bring_to_front()
            page.wait_for_function("document.hasFocus()")
            expect(private_content).to_have_count(0)
            page.get_by_test_id("local-show-private").click()
            expect(private_content.locator(".local-card-value")).to_have_text(value)
            page.get_by_role("link", name="Spelregler", exact=True).click()
            expect(page.get_by_test_id("rules-guide")).to_be_visible()
            expect(private_content).to_have_count(0)
            page.get_by_role("link", name="Tillbaka till spelet", exact=True).click()
            expect(handoff.get_by_role("heading", level=1)).to_contain_text(name)
            expect(private_content).to_have_count(0)
            page.get_by_test_id("local-show-private").click()
            expect(private_content.locator(".local-card-value")).to_have_text(value)
        title = private_content.get_by_role("heading", level=2).inner_text()
        cards.append((name, title, value))
        page.get_by_test_id("local-hide-card").click()
        expect(private_content).to_have_count(0)
    expect(reveal).to_be_visible()
    expect(reveal).to_have_accessible_name("Visa roller")
    expect(start_voting).to_be_visible()
    expect(start_voting).to_have_accessible_name("Starta omröstning")
    expect(first_clue_giver).to_be_visible()
    assert first_clue_giver.inner_text() in {f"{name} börjar" for name in names}
    return cards, reveal


def confirm_reveal(page, reveal, *, check_cancel=False):
    expect = playwright_api.expect
    dialog = page.get_by_test_id("local-reveal-confirmation")
    result = page.get_by_test_id("local-result")
    first_clue_giver = page.get_by_test_id("local-first-clue-giver")
    confirm = dialog.get_by_test_id("local-confirm-reveal")

    reveal.click()
    expect(dialog).to_have_accessible_name("Vill ni avslöja ord och roller?")
    expect(dialog.get_by_text("Vill ni avslöja ord och roller?", exact=True)).to_be_visible()
    expect(result).to_have_count(0)
    expect(confirm).to_have_accessible_name("Avslöja roller")

    if check_cancel:
        starter = first_clue_giver.inner_text()
        cancel = dialog.get_by_test_id("local-continue-playing")
        expect(cancel).to_have_accessible_name("Fortsätt spela")
        expect(cancel).to_be_focused()
        cancel.click()
        expect(dialog).not_to_be_visible()
        expect(reveal).to_be_focused()
        expect(result).to_have_count(0)
        expect(first_clue_giver).to_be_visible()
        expect(first_clue_giver).to_have_text(starter)

        reveal.click()
        page.keyboard.press("Escape")
        expect(dialog).not_to_be_visible()
        expect(reveal).to_be_focused()
        expect(result).to_have_count(0)
        expect(first_clue_giver).to_have_text(starter)

        reveal.click()
        expect(result).to_have_count(0)

    confirm.click()
    expect(result).to_be_visible()
    expect(dialog).not_to_be_visible()
    expect(first_clue_giver).to_have_count(0)
    expect(page.get_by_test_id("local-vote-handoff")).to_have_count(0)
    expect(page.get_by_test_id("local-private-vote")).to_have_count(0)
    expect(page.get_by_test_id("local-vote-result")).to_have_count(0)
    return result


def expect_player_result(result, name, role, value):
    player = result.page.get_by_role("rowheader", name=name, exact=True)
    row = result.get_by_role("row").filter(has=player)
    playwright_api.expect(row).to_be_visible()
    playwright_api.expect(row.get_by_role("cell")).to_have_text([role, value])


@pytest.fixture
def admin_app_url():
    from app import create_app

    app = create_app({
        "ADMIN_USERNAME": "speladmin",
        "ADMIN_PASSWORD": "browser-test-password",
        "ADMIN_COOKIE_SECURE": False,
    })
    with serve_app(app) as url:
        yield url


@pytest.fixture
def advance_admin_clock(monkeypatch):
    from time import monotonic

    elapsed = 0

    def advance(seconds):
        nonlocal elapsed
        elapsed += seconds

    monkeypatch.setattr("app.live_games.monotonic", lambda: monotonic() + elapsed)
    return advance


def open_admin_dashboard(context):
    admin = context.new_page()
    admin.goto("/admin")
    admin.locator('input[name="username"]').fill("speladmin")
    admin.locator('input[name="password"]').fill("browser-test-password")
    admin.get_by_role("button", name="Logga in", exact=True).click()
    playwright_api.expect(admin.locator("#admin-games")).to_be_visible()
    return admin


def expect_admin_cards(games, snapshot):
    expect = playwright_api.expect
    expect(games.locator("[data-game-mode]")).to_have_attribute("data-game-mode", snapshot["mode"])
    selected_mode = games.locator("[data-selected-mode]")
    if snapshot["selectedMode"] == snapshot["mode"]:
        expect(selected_mode).to_have_count(0)
    else:
        expect(selected_mode).to_have_attribute("data-selected-mode", snapshot["selectedMode"])

    expect(games.locator("[data-round-word]")).to_have_text(snapshot["word"])
    paired_word = games.locator("[data-paired-word]")
    if snapshot["pairedWord"]:
        expect(paired_word).to_have_text(snapshot["pairedWord"])
    else:
        expect(paired_word).to_have_count(0)

    rows = games.locator("tbody tr")
    expect(rows).to_have_count(len(snapshot["players"]))
    for index, player in enumerate(snapshot["players"]):
        row = rows.nth(index)
        card = player["card"]
        expect(row.get_by_role("cell").first).to_have_text(player["name"])
        expect(row.locator("[data-role]")).to_have_attribute("data-role", player["role"])
        if card["word"] is not None:
            expect(row.locator("[data-card-word]")).to_have_text(card["word"])
        elif card["hint"] is not None:
            expect(row.locator("[data-card-hint]")).to_have_text(card["hint"])
        else:
            expect(row.locator("[data-card-empty]")).to_be_visible()
        if card["role"] is None:
            expect(row.get_by_text("Dold roll", exact=True)).to_be_visible()
        if card["partners"]:
            partner_names = ", ".join(card["partners"])
            expect(row.get_by_text(f"Känner till {partner_names}", exact=True)).to_be_visible()


def expect_reported_cards_match_handoffs(snapshot, handoffs, translations):
    cards = {player["name"]: player["card"] for player in snapshot["players"]}
    assert set(cards) == {name for name, _, _ in handoffs}
    for name, title, value in handoffs:
        card = cards[name]
        role_title = f"rules.roleName.{card['role']}" if card["role"] else "local.card.word"
        assert title == translations[role_title]
        assert value == (card["word"] or card["hint"] or translations["local.card.empty"])


def test_admin_dashboard_follows_local_rounds(admin_app_url, chromium):
    browser, mobile = chromium
    expect = playwright_api.expect
    with (
        browser.new_context(base_url=admin_app_url, **mobile) as player_context,
        browser.new_context(base_url=admin_app_url, viewport={"width": 390, "height": 844}) as admin_context,
    ):
        admin = open_admin_dashboard(admin_context)
        games = admin.locator("#admin-games")

        game = player_context.new_page()
        game.goto("/")
        translations = game.request.get("/api/i18n/sv.json").json()
        names = ["Alva", "<b>Bo</b>", "Cia"]
        add_players(game, names)
        expect(game.get_by_test_id("local-live-games-notice")).to_be_visible()
        assert game.request.get("/admin/games").status == 401
        game.get_by_test_id("local-start").click()
        for name in names:
            expect(games.get_by_text(name, exact=True)).to_be_visible(timeout=12000)
        dealing, = admin.request.get("/admin/games").json()["games"]
        assert dealing["phase"] == "roles"
        assert dealing["selectedMode"] == dealing["mode"] == "classic"
        expect_admin_cards(games, dealing)
        expect_no_horizontal_scroll(admin)

        game.bring_to_front()
        handoffs, reveal = read_private_cards(game, names)
        expect_reported_cards_match_handoffs(dealing, handoffs, translations)
        playing = admin.wait_for_function("""async () => {
            const response = await fetch('/admin/games');
            if (!response.ok) return false;
            const { games } = await response.json();
            return games.length === 1 && games[0].phase === 'playing' && games[0];
        }""", polling=100).json_value()
        assert playing["id"] == dealing["id"]
        assert playing["players"] == dealing["players"]
        assert playing["word"] == dealing["word"]

        result = confirm_reveal(game, reveal)
        expect(result.locator(".local-result-words .local-card-value")).to_have_text(playing["word"])
        actual_roles = result.locator("tbody tr").evaluate_all("""rows => rows.map(row => ({
            name: row.querySelector('th').textContent,
            role: row.querySelector('[data-role]').dataset.role,
        }))""")
        assert {player["name"]: player["role"] for player in playing["players"]} == {
            player["name"]: player["role"] for player in actual_roles
        }
        expect(games.get_by_text(names[0], exact=True)).to_have_count(0, timeout=12000)
        assert admin.request.get("/admin/games").json() == {"games": []}

        game.get_by_test_id("local-next-round").click()
        expect(games.get_by_text(names[0], exact=True)).to_be_visible(timeout=12000)
        replay, = admin.request.get("/admin/games").json()["games"]
        assert replay["id"] != playing["id"]
        game.get_by_test_id("local-cancel-round").click()
        game.get_by_test_id("local-confirm-cancel").click()
        expect(games.get_by_text(names[0], exact=True)).to_have_count(0, timeout=12000)
        assert admin.request.get("/admin/games").json() == {"games": []}


def test_admin_keeps_closed_tab_round_until_expiry(admin_app_url, chromium, advance_admin_clock):
    browser, mobile = chromium
    expect = playwright_api.expect
    with (
        browser.new_context(base_url=admin_app_url, **mobile) as player_context,
        browser.new_context(base_url=admin_app_url) as admin_context,
    ):
        game = player_context.new_page()
        game.goto("/")
        add_players(game, ["Alva", "Bo", "Cia"])
        expect(game.get_by_test_id("local-live-games-notice")).to_contain_text("24 timmar")
        with game.expect_response("**/api/live-games") as report:
            game.get_by_test_id("local-start").click()
        assert report.value.status == 204

        admin = open_admin_dashboard(admin_context)
        games = admin.locator("#admin-games")
        original, = admin.request.get("/admin/games").json()["games"]
        expect(games.get_by_text("Ansluten", exact=True)).to_be_visible()

        with game.expect_event("close"):
            game.close(run_before_unload=True)
        advance_admin_clock(91)
        expect(games.get_by_text("Frånkopplad", exact=True)).to_be_visible(timeout=12000)
        expect(games.locator("[data-game-updated]")).to_have_attribute("datetime", original["updatedAt"])
        expect(games.locator("[data-phase]")).to_have_text("Visar kort")
        expect_admin_cards(games, original)
        assert admin.request.get("/admin/games").json()["games"] == [{**original, "connected": False}]

        advance_admin_clock(24 * 60 * 60 - 91)
        expect(games.get_by_text("Inga pågående omgångar just nu.")).to_be_visible(timeout=12000)
        assert admin.request.get("/admin/games").json() == {"games": []}


def test_admin_updates_same_round_after_reconnect_and_reload(admin_app_url, chromium, advance_admin_clock):
    browser, mobile = chromium
    expect = playwright_api.expect
    names = ["Alva", "Bo", "Cia"]
    with (
        browser.new_context(base_url=admin_app_url, **mobile) as player_context,
        browser.new_context(base_url=admin_app_url) as admin_context,
    ):
        game = player_context.new_page()
        game.goto("/")
        add_players(game, names)
        with game.expect_response("**/api/live-games") as report:
            game.get_by_test_id("local-start").click()
        assert report.value.status == 204

        admin = open_admin_dashboard(admin_context)
        games = admin.locator("#admin-games")
        original, = admin.request.get("/admin/games").json()["games"]

        player_context.set_offline(True)
        advance_admin_clock(91)
        expect(games.get_by_text("Frånkopplad", exact=True)).to_be_visible(timeout=12000)
        game.bring_to_front()
        read_private_cards(game, names)

        with game.expect_response("**/api/live-games") as report:
            player_context.set_offline(False)
        assert report.value.status == 204
        admin.bring_to_front()
        expect(games.get_by_text("Ansluten", exact=True)).to_be_visible(timeout=12000)
        expect(games.locator("[data-phase]")).to_have_text("Spelar")
        reconnected, = admin.request.get("/admin/games").json()["games"]
        assert reconnected == {**original, "phase": "playing", "updatedAt": reconnected["updatedAt"]}
        assert reconnected["updatedAt"] > original["updatedAt"]

        with game.expect_response("**/api/live-games") as report:
            game.reload()
        assert report.value.request.method == "PUT"
        assert report.value.status == 204
        resumed, = admin.request.get("/admin/games").json()["games"]
        assert resumed == {**reconnected, "updatedAt": resumed["updatedAt"]}


def test_admin_clears_round_cancelled_offline_when_game_page_returns(admin_app_url, chromium):
    browser, mobile = chromium
    expect = playwright_api.expect
    with (
        browser.new_context(base_url=admin_app_url, **mobile) as player_context,
        browser.new_context(base_url=admin_app_url) as admin_context,
    ):
        game = player_context.new_page()
        game.goto("/")
        add_players(game, ["Alva", "Bo", "Cia"])
        with game.expect_response("**/api/live-games") as report:
            game.get_by_test_id("local-start").click()
        assert report.value.status == 204

        admin = open_admin_dashboard(admin_context)
        original, = admin.request.get("/admin/games").json()["games"]
        player_context.set_offline(True)
        game.bring_to_front()
        game.get_by_test_id("local-cancel-round").click()
        game.get_by_test_id("local-confirm-cancel").click()
        expect(game.get_by_test_id("local-start")).to_be_visible()
        assert admin.request.get("/admin/games").json()["games"] == [original]

        game.close()
        player_context.set_offline(False)
        game = player_context.new_page()
        with game.expect_response("**/api/live-games") as closure:
            game.goto("/")
        assert closure.value.request.method == "DELETE"
        assert closure.value.status == 204
        assert admin.request.get("/admin/games").json() == {"games": []}


@pytest.mark.parametrize(("selected_mode", "mode", "settings", "role_counts"), [
    ("undercover", "undercover", {}, {"civil": 2, "undercover": 1}),
    ("classic", "classic", {"hint": "none"}, {"civil": 2, "imposter": 1}),
    ("chaos", "alliance", {"chaos": [{"mode": "alliance", "weight": 1}]}, {"civil": 3, "imposter": 2}),
    ("random", "all", {"randomMin": 3, "randomMax": 3}, {"imposter": 3}),
])
def test_admin_cards_match_player_handoffs(admin_app_url, chromium, selected_mode, mode, settings, role_counts):
    browser, _ = chromium
    expect = playwright_api.expect
    saved_settings = {
        "cookies": [],
        "origins": [{
            "origin": admin_app_url,
            "localStorage": [{
                "name": "imposter:localSettings",
                "value": json.dumps({"mode": selected_mode, **settings}),
            }],
        }],
    }
    with (
        browser.new_context(base_url=admin_app_url, storage_state=saved_settings) as player_context,
        browser.new_context(base_url=admin_app_url) as admin_context,
    ):
        game = player_context.new_page()
        game.goto("/")
        translations = game.request.get("/api/i18n/sv.json").json()
        names = ["Alva", "Bo", "Cia", "Dante", "Ellie"][:sum(role_counts.values())]
        add_players(game, names)

        with game.expect_response(lambda response: response.url == f"{admin_app_url}/api/live-games") as report:
            game.get_by_test_id("local-start").click()
        assert report.value.status == 204

        admin = open_admin_dashboard(admin_context)
        snapshot, = admin.request.get("/admin/games").json()["games"]
        assert snapshot["selectedMode"] == selected_mode
        assert snapshot["mode"] == mode
        assert Counter(player["role"] for player in snapshot["players"]) == role_counts
        expect_admin_cards(admin.locator("#admin-games"), snapshot)

        if mode == "alliance":
            imposters = {player["name"] for player in snapshot["players"] if player["role"] == "imposter"}
            for player in snapshot["players"]:
                if player["name"] in imposters:
                    assert set(player["card"]["partners"]) == imposters - {player["name"]}

        game.bring_to_front()
        handoffs, reveal = read_private_cards(game, names)
        expect_reported_cards_match_handoffs(snapshot, handoffs, translations)
        result = confirm_reveal(game, reveal)
        words = [snapshot["word"]]
        if snapshot["pairedWord"]:
            words.append(snapshot["pairedWord"])
        expect(result.locator(".local-result-words .local-card-value")).to_have_text(words)


def test_cancel_round_while_dealing_keeps_private_cards_hidden(app_url, chromium):
    browser, mobile = chromium
    expect = playwright_api.expect
    with browser.new_context(base_url=app_url, **mobile) as context:
        page = context.new_page()
        page.goto(app_url)
        names = ["Alex", "Bo", "Cia"]
        add_players(page, names)
        mode = page.locator('select[name="mode"]')
        mode.select_option("undercover")
        page.get_by_role("button", name="Rensa kategorier", exact=True).click()
        food = page.locator('[data-category="food"] .category-card__select input')
        food.check()
        start = page.get_by_test_id("local-start")
        start.click()

        handoff = page.get_by_test_id("local-handoff")
        show = page.get_by_test_id("local-show-private")
        private_content = page.get_by_test_id("local-private-content")
        cancel = page.get_by_test_id("local-cancel-round")
        dialog = page.get_by_test_id("local-cancel-confirmation")
        continue_round = dialog.get_by_role("button", name="Fortsätt omgången", exact=True)
        confirm = dialog.get_by_role("button", name="Avbryt omgång", exact=True)

        show.click()
        page.get_by_test_id("local-hide-card").click()
        expect(handoff.get_by_role("heading", level=1)).to_contain_text("Bo")
        show.click()
        value = private_content.locator(".local-card-value").inner_text()
        expect(cancel).to_have_accessible_name("Avbryt omgång")
        cancel.click()
        expect(dialog).to_have_accessible_name("Vill ni avbryta omgången?")
        expect(continue_round).to_be_focused()
        expect(confirm).to_be_visible()
        expect(private_content).to_have_count(0)

        continue_round.click()
        expect(dialog).not_to_be_visible()
        expect(handoff.get_by_role("heading", level=1)).to_contain_text("Bo")
        expect(private_content).to_have_count(0)
        show.click()
        expect(private_content.locator(".local-card-value")).to_have_text(value)

        cancel.click()
        expect(dialog).to_be_visible()
        page.keyboard.press("Escape")
        expect(dialog).not_to_be_visible()
        expect(handoff.get_by_role("heading", level=1)).to_contain_text("Bo")
        expect(private_content).to_have_count(0)
        expect(show).to_be_visible()

        cancel.click()
        confirm.click()
        expect(start).to_be_enabled()
        expect(handoff).to_have_count(0)
        expect(dialog).to_have_count(0)
        expect(page.get_by_test_id("local-result")).to_have_count(0)
        expect(mode).to_have_value("undercover")
        expect(food).to_be_checked()
        expect(page.locator(".local-player-name")).to_have_text(names)

        assert page.evaluate('sessionStorage.getItem("imposter:activeRound")') is None
        page.reload()
        expect(start).to_be_enabled(timeout=15000)
        expect(handoff).to_have_count(0)
        expect(page.get_by_test_id("local-result")).to_have_count(0)
        start.click()
        expect(handoff.get_by_role("heading", level=1)).to_contain_text("Alex")
        expect(private_content).to_have_count(0)


def test_cancel_round_while_group_is_playing(app_url, chromium):
    browser, mobile = chromium
    expect = playwright_api.expect
    with browser.new_context(base_url=app_url, **mobile) as context:
        page = context.new_page()
        page.goto(app_url)
        names = ["Alex", "Bo", "Cia"]
        add_players(page, names)
        start = page.get_by_test_id("local-start")
        start.click()
        _, reveal = read_private_cards(page, names)
        starter = page.get_by_test_id("local-first-clue-giver")
        starter_name = starter.inner_text()
        cancel = page.get_by_test_id("local-cancel-round")
        dialog = page.get_by_test_id("local-cancel-confirmation")

        cancel.click()
        dialog.get_by_role("button", name="Fortsätt omgången", exact=True).click()
        expect(dialog).not_to_be_visible()
        expect(starter).to_have_text(starter_name)
        expect(reveal).to_be_visible()

        cancel.click()
        dialog.get_by_role("button", name="Avbryt omgång", exact=True).click()
        expect(start).to_be_enabled()
        expect(page.locator(".local-player-name")).to_have_text(names)
        expect(reveal).to_have_count(0)
        expect(page.get_by_test_id("local-result")).to_have_count(0)

        page.reload()
        expect(start).to_be_enabled(timeout=15000)
        expect(starter).to_have_count(0)
        expect(reveal).to_have_count(0)


def test_private_handoff_updates_the_focused_button_description(app_url, chromium):
    browser, mobile = chromium
    expect = playwright_api.expect
    with browser.new_context(base_url=app_url, **mobile) as context:
        page = context.new_page()
        page.goto(app_url)
        names = ["Alva", "Alex", "Cia", "Dante", "Elin", "Felix"]
        add_players(page, names)
        page.get_by_test_id("local-start").click()

        show = page.get_by_role("button", name="Visa mitt rollkort", exact=True)
        private_content = page.get_by_test_id("local-private-content")
        expect(show).to_be_focused()
        expect(show).to_have_accessible_description("Alva, spelare 1 av 6")
        expect(private_content).to_have_count(0)
        show.click()
        expect(private_content).to_be_visible()
        page.get_by_test_id("local-hide-card").click()
        expect(show).to_be_focused()
        expect(show).to_have_accessible_description("Alex, spelare 2 av 6")
        expect(private_content).to_have_count(0)


@pytest.mark.parametrize("mode", ["classic", "undercover"])
def test_active_round_resumes_across_card_handoffs_and_during_play(app_url, chromium, mode):
    browser, mobile = chromium
    expect = playwright_api.expect
    names = ["Anna", "Bo", "Cia"]
    with browser.new_context(base_url=app_url, **mobile) as context:
        page = context.new_page()
        page.add_init_script('localStorage.setItem("imposter:preferences", JSON.stringify({ rememberNames: false }))')
        page.goto(app_url)
        add_players(page, names)
        page.locator('select[name="mode"]').select_option(mode)
        page.get_by_test_id("local-start").click()

        show = page.get_by_test_id("local-show-private")
        expect(show).to_be_visible()
        assert page.evaluate('sessionStorage.getItem("imposter:activeRound")') is not None
        assert saved_players(page) is None
        private_content = page.get_by_test_id("local-private-content")
        role_title = private_content.get_by_role("heading", level=2)
        card_value = private_content.locator(".local-card-value")
        cards = []
        for step, name in enumerate(names, start=1):
            description = f"{name}, spelare {step} av {len(names)}"
            expect(show).to_have_accessible_description(description)
            expect(private_content).to_have_count(0)
            show.click()
            role, value = role_title.inner_text(), card_value.inner_text()
            cards.append((name, role, value))

            if step == 1:
                page.reload()
                expect(show).to_have_accessible_description(description)
                expect(private_content).to_have_count(0)
                show.click()
                expect(role_title).to_have_text(role)
                expect(card_value).to_have_text(value)

            page.get_by_test_id("local-hide-card").click()
            if step == 1:
                expect(show).to_have_accessible_description(f"{names[1]}, spelare 2 av {len(names)}")
                page.reload()

        starter = page.get_by_test_id("local-first-clue-giver")
        first_player = starter.inner_text()
        assert first_player in {f"{name} börjar" for name in names}
        page.reload()
        expect(starter).to_have_text(first_player)
        expect(page.get_by_test_id("local-handoff")).to_have_count(0)
        expect(private_content).to_have_count(0)
        expect(page.get_by_test_id("local-start-voting")).to_be_visible()

        result = confirm_reveal(page, page.get_by_test_id("local-show-roles"))
        word_counts = Counter(value for _, role, value in cards if mode == "undercover" or role == "Civil")
        assert sorted(word_counts.values()) == ([1, 2] if mode == "undercover" else [2])
        expect(result.locator(".local-result-words .local-card-value")).to_have_count(len(word_counts))
        assert set(result.locator(".local-result-words .local-card-value").all_text_contents()) == set(word_counts)
        for name, role, value in cards:
            if mode == "undercover":
                role = "Undercover" if word_counts[value] == 1 else "Civil"
            elif role == "Imposter":
                value = f"Ledtråd – {value}"
            expect_player_result(result, name, role, value)

        assert page.evaluate('sessionStorage.getItem("imposter:activeRound")') is None
        page.reload()
        expect(page.get_by_test_id("local-player-name")).to_be_visible()
        expect(page.get_by_test_id("local-start")).to_be_disabled()
        expect(result).to_have_count(0)
        expect(starter).to_have_count(0)


@pytest.mark.parametrize("snapshot", ["{", '{"version":1,"phase":"playing"}'], ids=["invalid-json", "incomplete"])
def test_invalid_saved_round_opens_setup(app_url, chromium, snapshot):
    browser, _ = chromium
    expect = playwright_api.expect
    with browser.new_context(base_url=app_url) as context:
        page = context.new_page()
        page.goto(app_url)
        add_players(page, ["Anna", "Bo", "Cia"])
        page.evaluate('(snapshot) => sessionStorage.setItem("imposter:activeRound", snapshot)', snapshot)
        page.reload()

        start = page.get_by_test_id("local-start")
        expect(start).to_be_enabled(timeout=15000)
        expect(page.get_by_test_id("local-handoff")).to_have_count(0)
        expect(page.get_by_test_id("local-result")).to_have_count(0)
        start.click()
        expect(page.get_by_test_id("local-show-private")).to_have_accessible_description("Anna, spelare 1 av 3")


@pytest.mark.parametrize("hint_level", ["normal", "none"])
def test_mobile_local_game_after_reload_can_skip_voting(app_url, chromium, hint_level):
    browser, mobile = chromium
    context = browser.new_context(base_url=app_url, **mobile)
    page = context.new_page()
    names = ["Ellie", "Samir", "Lo"]
    expect = playwright_api.expect
    try:
        page.goto(app_url)
        translations = page.request.get("/api/i18n/sv.json").json()
        start = page.get_by_test_id("local-start")
        expect(start).to_be_disabled()
        add_players(page, names)
        mode = page.locator('select[name="mode"]')
        hint = page.locator('select[name="hint"]')
        expect(mode.locator('option[value="blind"]')).to_have_count(0)
        expect(hint.locator('option[value="none"]')).to_have_text("Ingen ledtråd")
        hint.select_option(hint_level)
        mode.select_option("undercover")
        expect(hint).to_be_hidden()
        mode.select_option("classic")
        expect(hint).to_be_visible()
        expect(hint).to_have_value(hint_level)
        page.get_by_role("button", name="Rensa kategorier", exact=True).click()
        food = page.locator('[data-category="food"] .category-card__select input')
        food.check()
        expect(start).to_be_enabled(timeout=15000)
        page.goto(f"{app_url}/#regler")
        page.reload()
        guide = page.get_by_test_id("rules-guide")
        expect(guide.get_by_role("heading", name="Spelregler", exact=True)).to_be_visible()
        page.get_by_role("link", name="Tillbaka till spelet", exact=True).click()
        expect(start).to_be_enabled(timeout=15000)
        expect(food).to_be_checked()
        expect(hint).to_have_value(hint_level)
        for name in names:
            expect(page.get_by_text(name, exact=True)).to_be_visible()
        expect_no_horizontal_scroll(page)
        start.click()
        cards, reveal = read_private_cards(page, names, check_privacy=True)
        word, matches = Counter(value for _, _, value in cards).most_common(1)[0]
        assert matches == 2

        expect_no_clue_timer_controls(page)
        result = confirm_reveal(page, reveal, check_cancel=True)
        expect(result.get_by_text(word, exact=True).first).to_be_visible()
        expect(result.get_by_role("columnheader", name="Ord eller ledtråd", exact=True)).to_be_visible()
        for name, role, value in cards:
            if role == "Imposter":
                if hint_level == "none":
                    assert value == translations["local.card.empty"]
                    value = translations["local.result.empty"]
                else:
                    assert value != translations["local.card.empty"]
                    value = f"Ledtråd – {value}"
            expect_player_result(result, name, role, value)
        expect(page.get_by_test_id("local-next-round")).to_be_enabled()
        expect_no_clue_timer_controls(page)
        expect_no_horizontal_scroll(page)
    finally:
        context.close()


@pytest.mark.parametrize("through_setup", [False, True])
def test_local_round_roles_change_between_rounds(app_url, chromium, through_setup):
    browser, _ = chromium
    names = ["Anna", "Bo", "Cecilia"]
    with browser.new_context(base_url=app_url) as context:
        page = context.new_page()
        page.add_init_script("""() => {
            const getRandomValues = crypto.getRandomValues.bind(crypto);
            crypto.getRandomValues = (array) => {
                if (array instanceof Uint32Array && array.length === 1) return array.fill(0);
                return getRandomValues(array);
            };
        }""")
        page.goto("/")
        add_players(page, names)
        page.get_by_test_id("local-start").click()
        first_cards, reveal = read_private_cards(page, names)
        result = confirm_reveal(page, reveal)

        if through_setup:
            result.get_by_role("button", name="Ändra spelinställningar", exact=True).click()
            page.reload()
            page.get_by_test_id("local-start").click()
        else:
            page.get_by_test_id("local-next-round").click()
        second_cards, _ = read_private_cards(page, names)

    first, second = ({name: role for name, role, _ in cards} for cards in (first_cards, second_cards))
    assert second != first
    assert Counter(second.values()) == Counter(first.values())
    assert any(first[name] == second[name] for name in names)


def open_private_vote(page, name, options):
    expect = playwright_api.expect
    handoff = page.get_by_test_id("local-vote-handoff")
    vote = page.get_by_test_id("local-private-vote")
    show = page.get_by_test_id("local-show-vote")
    expect(handoff.get_by_role("heading", level=1)).to_have_text(f"Lämna mobilen till {name}.")
    expect(vote).to_have_count(0)
    expect(page.get_by_role("radio")).to_have_count(0)
    expect(page.get_by_test_id("local-private-content")).to_have_count(0)
    expect(page.get_by_test_id("local-result")).to_have_count(0)
    expect(show).to_have_accessible_name("Visa min röstvy")
    show.click()

    expect(vote.get_by_role("heading", name="Din röst", exact=True)).to_be_visible()
    expect(vote.get_by_role("radio")).to_have_count(len(options))
    for option in options:
        expect(vote.get_by_role("radio", name=option, exact=True)).not_to_be_checked()
    confirm = vote.get_by_test_id("local-confirm-vote")
    expect(confirm).to_have_accessible_name("Bekräfta röst")
    expect(confirm).to_be_disabled()
    expect_no_horizontal_scroll(page)
    return vote, confirm


def cast_private_vote(page, name, options, target):
    vote, confirm = open_private_vote(page, name, options)
    vote.get_by_role("radio", name=target, exact=True).check()
    confirm.click()
    playwright_api.expect(vote).to_have_count(0)


def expect_vote_total(summary, option, total):
    option_header = summary.page.get_by_role("rowheader", name=option, exact=True)
    row = summary.get_by_role("row").filter(has=option_header)
    playwright_api.expect(row.get_by_role("cell", name=str(total), exact=True)).to_be_visible()


def use_question_answer_type(page, answer_type, *, free_choice=False):
    response = page.request.get("/api/content/rules")
    assert response.ok
    rules = response.json()
    pairs = [pair for pair in rules["questionPairs"] if pair.get("answerType", "integer") == answer_type]
    assert pairs
    rules["questionPairs"] = pairs
    rules["questionFreeChoice"]["chance"] = int(free_choice)
    page.route("**/api/content/rules", lambda route: route.fulfill(json=rules))
    return pairs


def open_private_question(page, name):
    expect = playwright_api.expect
    expect(page.get_by_test_id("local-handoff").get_by_role("heading", level=1)).to_contain_text(name)
    expect(page.get_by_test_id("local-private-question")).to_have_count(0)
    expect(page.get_by_test_id("local-question-summary")).to_have_count(0)
    page.get_by_test_id("local-show-question").click()
    expect(page.get_by_test_id("local-private-question")).to_be_visible()
    expect(page.get_by_test_id("local-lock-answer")).to_have_accessible_name("Lås mitt svar")
    return page.get_by_test_id("local-question-text").inner_text()


def test_admin_dashboard_follows_question_round_answers_after_reload(admin_app_url, chromium):
    browser, mobile = chromium
    expect = playwright_api.expect
    names = ["Anna", "Bo", "Cia"]
    with (
        browser.new_context(base_url=admin_app_url, **mobile) as player_context,
        browser.new_context(base_url=admin_app_url, viewport={"width": 390, "height": 844}) as admin_context,
    ):
        admin = open_admin_dashboard(admin_context)
        games = admin.locator("#admin-games")
        page = player_context.new_page()
        pairs = use_question_answer_type(page, "integer")
        page.add_init_script('localStorage.setItem("imposter:localSettings", JSON.stringify({ mode: "question" }))')
        pack_requests = []

        def block_pack(route):
            pack_requests.append(route.request.url)
            route.abort()

        page.route("**/api/content/packs/**", block_pack)
        page.goto("/")
        expect(page.locator('select[name="mode"]')).to_have_value("question")
        expect(page.locator('select[name="mode"] option:checked')).to_have_text("Frågeimposter")
        expect(page.locator('select[name="hint"]')).to_be_hidden()
        expect(page.locator(".category-groups")).to_be_hidden()
        all_questions = {pair[key] for pair in pairs for key in ("mainQuestion", "alternativeQuestion")}
        add_players(page, names)
        expect(page.get_by_test_id("local-live-games-notice")).to_contain_text("frågor")
        expect(page.get_by_test_id("local-live-games-notice")).to_contain_text("svar")
        with page.expect_response("**/api/live-games") as first_report:
            page.get_by_test_id("local-start").click()
        assert first_report.value.status == 204
        assert page.request.get("/admin/games").status == 401

        dealing, = admin.request.get("/admin/games").json()["games"]
        admin.bring_to_front()
        expect(games.locator("[data-game-mode]")).to_have_text("Frågeimposter", timeout=12000)
        expect(games.locator("[data-phase]")).to_have_text("Svarar på frågor")
        expect(games.locator("[data-main-question]")).to_have_text(dealing["question"])
        expect(games.locator("[data-alternative-question]")).to_have_text(dealing["alternativeQuestion"])
        expect(games.get_by_role("columnheader", name="Svar", exact=True)).to_be_visible()
        expect(games.get_by_text("Ej svarat", exact=True)).to_have_count(len(names))
        expect_no_horizontal_scroll(admin)
        assert all("answer" not in player for player in dealing["players"])
        page.bring_to_front()

        received = {}
        values = {}
        answer = page.get_by_test_id("local-answer")
        low, high = None, None
        for index, name in enumerate(names):
            question = open_private_question(page, name)
            expect(answer).to_have_value("")
            received[name] = question
            expect(page.locator("#local-view").get_by_text(question, exact=True)).to_have_count(1)
            for other_question in all_questions - {question}:
                expect(page.locator("#local-view").get_by_text(other_question, exact=True)).to_have_count(0)
            question_range = page.get_by_test_id("local-question-range")
            if index == 0:
                low, high = int(answer.get_attribute("min")), int(answer.get_attribute("max"))
                answer.fill(str(high + 1))
                page.get_by_test_id("local-lock-answer").click()
                expect(answer).to_have_attribute("aria-invalid", "true")
                answer.fill(str(low))
                page.reload()
                assert open_private_question(page, name) == question
                expect(answer).to_have_value("")
            expect(answer).to_have_attribute("min", str(low))
            expect(answer).to_have_attribute("max", str(high))
            expect(question_range).to_contain_text(str(low))
            expect(question_range).to_contain_text(str(high))
            value = (low, high, (low + high) // 2)[index]
            values[name] = value
            answer.fill(str(value))
            with page.expect_response(lambda response: (
                urlsplit(response.url).path == "/api/live-games" and response.request.method == "PUT"
                and response.request.post_data_json["players"][index].get("answer") == value
            )) as answer_report:
                page.get_by_test_id("local-lock-answer").click()
            assert answer_report.value.status == 204
            expect(page.get_by_test_id("local-private-question")).to_have_count(0)
            if index == 0:
                admin.bring_to_front()
                expect(games.locator("[data-player-answer]")).to_have_text(str(value), timeout=12000)
                expect(games.get_by_text("Ej svarat", exact=True)).to_have_count(len(names) - 1)
                expect(games.locator("[data-phase]")).to_have_text("Svarar på frågor")
                page.bring_to_front()
                with page.expect_response("**/api/live-games") as restored_report:
                    page.reload()
                assert restored_report.value.status == 204
                restored, = admin.request.get("/admin/games").json()["games"]
                assert restored["id"] == dealing["id"]
                assert restored["players"][0]["answer"] == value

        question_counts = Counter(received.values())
        assert sorted(question_counts.values()) == [1, 2]
        main, alternative = [question for question, _ in question_counts.most_common()]
        assert {"mainQuestion": main, "alternativeQuestion": alternative, "min": low, "max": high} in pairs
        imposter, = [name for name, question in received.items() if question == alternative]
        page.reload()

        summary = page.get_by_test_id("local-question-summary")
        expect(summary.get_by_text(main, exact=True)).to_be_visible()
        expect(page.locator("#local-view").get_by_text(alternative, exact=True)).to_have_count(0)
        expect(page.get_by_test_id("local-handoff")).to_have_count(0)
        for name, value in values.items():
            row = summary.get_by_role("row").filter(has=page.get_by_role("rowheader", name=name, exact=True))
            expect(row.get_by_role("cell")).to_have_text(str(value))
        expect_no_horizontal_scroll(page)

        admin.bring_to_front()
        expect(games.locator("[data-phase]")).to_have_text("Spelar", timeout=12000)
        expect(games.locator("[data-main-question]")).to_have_text(main)
        expect(games.locator("[data-alternative-question]")).to_have_text(alternative)
        expect(games.locator("[data-player-answer]")).to_have_text([str(values[name]) for name in names])
        expect(games.get_by_text("Ej svarat", exact=True)).to_have_count(0)
        roster = [
            {"name": name, "role": "imposter" if name == imposter else "civil", "answer": values[name]}
            for name in names
        ]
        playing, = admin.request.get("/admin/games").json()["games"]
        assert playing["id"] == dealing["id"]
        assert playing["players"] == roster
        assert playing["mode"] == "question"

        page.bring_to_front()
        page.get_by_test_id("local-start-voting").click()
        for name in names:
            options = [option for option in names if option != name]
            cast_private_vote(page, name, options, imposter if name != imposter else options[0])
        result = page.get_by_test_id("local-result")
        expect(result.get_by_test_id("local-alternative-question")).to_have_text(alternative)
        expect(result.get_by_test_id("local-question-imposter")).to_contain_text(imposter)
        expect_vote_total(result.get_by_test_id("local-vote-result"), imposter, 2)
        admin.bring_to_front()
        expect(games.locator("[data-game-mode]")).to_have_count(0, timeout=12000)
        assert not pack_requests


@pytest.mark.parametrize("free_choice", [False, True], ids=["paired-question", "free-choice"])
def test_mobile_question_round_can_show_roles_without_voting(app_url, chromium, free_choice):
    browser, mobile = chromium
    expect = playwright_api.expect
    names = ["Alva", "Bo", "Cia"]
    with browser.new_context(base_url=app_url, **mobile) as context:
        page = context.new_page()
        pairs = use_question_answer_type(page, "integer", free_choice=free_choice)
        page.goto("/")
        add_players(page, names)
        page.locator('select[name="mode"]').select_option("question")
        page.get_by_test_id("local-start").click()
        questions = {}
        for name in names:
            question = open_private_question(page, name)
            questions[name] = question
            answer = page.get_by_test_id("local-answer")
            if free_choice and question.startswith("Välj ett heltal mellan "):
                page.reload()
                assert open_private_question(page, name) == question
            answer.fill(answer.get_attribute("min"))
            page.get_by_test_id("local-lock-answer").click()

        counts = Counter(questions.values())
        assert sorted(counts.values()) == [1, 2]
        main, alternative = [question for question, _ in counts.most_common()]
        pair, = [pair for pair in pairs if pair["mainQuestion"] == main]
        expected = f"Välj ett heltal mellan {pair['min']} och {pair['max']}." if free_choice else pair["alternativeQuestion"]
        assert alternative == expected
        expect(page.get_by_text(alternative, exact=True)).to_have_count(0)
        page.get_by_test_id("local-show-roles").click()
        page.get_by_test_id("local-reveal-confirmation").get_by_test_id("local-confirm-reveal").click()
        result = page.get_by_test_id("local-result")
        imposter, = [name for name, question in questions.items() if question == alternative]
        expect(result.get_by_test_id("local-alternative-question")).to_have_text(alternative)
        expect(result.get_by_test_id("local-question-imposter")).to_contain_text(imposter)
        expect(result.get_by_test_id("local-vote-result")).to_have_count(0)
        page.get_by_test_id("local-next-round").click()
        expect(page.get_by_test_id("local-show-question")).to_be_visible()
        expect(page.get_by_test_id("local-private-question")).to_have_count(0)


@pytest.mark.parametrize("free_choice", [False, True], ids=["paired-question", "free-choice"])
def test_mobile_question_round_can_answer_with_a_player_name(app_url, chromium, free_choice):
    browser, mobile = chromium
    expect = playwright_api.expect
    answers = {"Alva": "Alva", "Bo": "Cia", "Cia": "Bo"}
    with browser.new_context(base_url=app_url, **mobile) as context:
        page = context.new_page()
        pairs = use_question_answer_type(page, "player", free_choice=free_choice)
        page.goto("/")
        add_players(page, list(answers))
        page.locator('select[name="mode"]').select_option("question")
        page.get_by_test_id("local-start").click()

        questions = {}
        handoff = page.get_by_test_id("local-handoff")
        form = page.get_by_test_id("local-private-question")
        lock = form.get_by_test_id("local-lock-answer")
        for index, (name, selected) in enumerate(answers.items()):
            expect(page.get_by_role("radio")).to_have_count(0)
            questions[name] = open_private_question(page, name)
            expect(form.get_by_role("radio")).to_have_count(len(answers))
            for candidate in answers:
                expect(form.get_by_role("radio", name=candidate, exact=True)).not_to_be_checked()
            expect(lock).to_be_disabled()
            expect(form.get_by_role("spinbutton")).to_have_count(0)

            choice = form.get_by_role("radio", name=selected, exact=True)
            choice.check()
            if index == 0:
                page.reload()
                expect(handoff.get_by_role("heading", level=1)).to_contain_text(name)
                expect(form).to_have_count(0)
                assert open_private_question(page, name) == questions[name]
                expect(choice).not_to_be_checked()
                expect(lock).to_be_disabled()
                choice.check()
            lock.click()
            expect(form).to_have_count(0)
            if index == 0:
                page.reload()

        counts = Counter(questions.values())
        assert sorted(counts.values()) == [1, 2]
        main, alternative = [question for question, _ in counts.most_common()]
        pair, = [pair for pair in pairs if pair["mainQuestion"] == main]
        assert alternative == ("Välj valfri spelare." if free_choice else pair["alternativeQuestion"])
        imposter, = [name for name, question in questions.items() if question == alternative]
        summary = page.get_by_test_id("local-question-summary")
        expect(summary.get_by_role("heading", name=main, exact=True)).to_be_visible()
        expect(page.get_by_text(alternative, exact=True)).to_have_count(0)
        for name, selected in answers.items():
            row = summary.get_by_role("row").filter(has=page.get_by_role("rowheader", name=name, exact=True))
            expect(row.get_by_role("cell")).to_have_text(selected)
        expect_no_horizontal_scroll(page)

        page.get_by_test_id("local-show-roles").click()
        page.get_by_test_id("local-confirm-reveal").click()
        result = page.get_by_test_id("local-result")
        expect(result.get_by_test_id("local-alternative-question")).to_have_text(alternative)
        expect(result.get_by_test_id("local-question-imposter")).to_contain_text(imposter)


def test_mobile_question_round_preserves_unbounded_whole_numbers(app_url, chromium):
    browser, mobile = chromium
    expect = playwright_api.expect
    answers = {
        "Alva": ("900719925474099312345678901234567890123456789",) * 2,
        "Bo": ("+8 500 000", "8500000"),
        "Cia": ("-42", "-42"),
    }
    with browser.new_context(base_url=app_url, **mobile) as context:
        page = context.new_page()
        use_question_answer_type(page, "unbounded")
        page.goto("/")
        add_players(page, list(answers))
        page.locator('select[name="mode"]').select_option("question")
        page.get_by_test_id("local-start").click()

        answer = page.get_by_test_id("local-answer")
        lock = page.get_by_test_id("local-lock-answer")
        for index, (name, (entered, _)) in enumerate(answers.items()):
            open_private_question(page, name)
            expect(page.get_by_test_id("local-question-unbounded")).to_be_visible()
            expect(page.get_by_test_id("local-question-range")).to_have_count(0)
            expect(answer).to_have_attribute("type", "text")
            expect(answer).to_have_value("")
            assert answer.get_attribute("min") is None
            assert answer.get_attribute("max") is None
            assert answer.get_attribute("maxlength") is None
            if index == 0:
                answer.fill("4,5")
                lock.click()
                expect(answer).to_have_attribute("aria-invalid", "true")
                expect(page.locator("#local-answer-error")).to_have_text("Svaret måste vara ett heltal.")
            answer.fill(entered)
            lock.click()
            expect(answer).to_have_count(0)
            if index == 0:
                page.reload()

        summary = page.get_by_test_id("local-question-summary")
        for name, (_, expected) in answers.items():
            row = summary.get_by_role("row").filter(has=page.get_by_role("rowheader", name=name, exact=True))
            expect(row.get_by_role("cell")).to_have_text(expected)
        expect_no_horizontal_scroll(page)


def test_mobile_secret_vote_handoffs_and_group_result(app_url, chromium):
    browser, mobile = chromium
    expect = playwright_api.expect
    names = ["Anna", "Bo", "Cia"]
    with browser.new_context(base_url=app_url, **mobile) as context:
        page = context.new_page()
        page.goto(app_url)
        add_players(page, names)
        page.get_by_test_id("local-start").click()
        cards, reveal = read_private_cards(page, names)
        imposter, = (name for name, role, _ in cards if role == "Imposter")
        civils = [name for name in names if name != imposter]
        start_voting = page.get_by_test_id("local-start-voting")
        start_voting.click()

        expect(reveal).to_have_count(0)
        expect(start_voting).to_have_count(0)
        first_voter = names[0]
        vote, confirm = open_private_vote(page, first_voter, names[1:])
        vote.get_by_role("radio", name=names[1], exact=True).check()
        expect(confirm).to_be_enabled()
        page.get_by_role("link", name="Spelregler", exact=True).click()
        expect(page.get_by_test_id("rules-guide")).to_be_visible()
        expect(vote).to_have_count(0)
        page.get_by_role("link", name="Tillbaka till spelet", exact=True).click()

        vote, confirm = open_private_vote(page, first_voter, names[1:])
        vote.get_by_role("radio", name=names[1], exact=True).check()
        expect(confirm).to_be_enabled()
        page.reload()

        for index, name in enumerate(names):
            options = [option for option in names if option != name]
            target = civils[0] if name == imposter else imposter
            cast_private_vote(page, name, options, target)
            if index == 0:
                page.reload()

        result = page.get_by_test_id("local-result")
        expect(result).to_be_visible()
        expect(page.get_by_test_id("local-vote-handoff")).to_have_count(0)
        expect(page.get_by_role("radio")).to_have_count(0)
        summary = result.get_by_test_id("local-vote-result")
        expect(summary.get_by_role("heading", name="Omröstningsresultat", exact=True)).to_be_visible()
        expect(summary.get_by_text(f"Flest röster fick {imposter}.", exact=True)).to_be_visible()
        expect(summary.get_by_text("De civila vinner.", exact=True)).to_be_visible()
        expect(summary.get_by_role("columnheader")).to_have_text(["Röstalternativ", "Röster"])
        expect_vote_total(summary, imposter, 2)
        expect_vote_total(summary, civils[0], 1)

        roles = result.get_by_role("table").filter(
            has=page.get_by_role("columnheader", name="Roll", exact=True)
        )
        expect(roles.get_by_role("columnheader")).to_have_text(["Spelare", "Roll", "Ord eller ledtråd"])
        for name, role, value in cards:
            expect_player_result(roles, name, role, f"Ledtråd – {value}" if name == imposter else value)
        expect(result.locator(".local-result-words .local-card-value")).to_have_text(
            next(value for name, _, value in cards if name in civils)
        )
        expect_no_horizontal_scroll(page)

        page.get_by_test_id("local-next-round").click()
        expect(page.get_by_test_id("local-show-private")).to_have_accessible_description("Anna, spelare 1 av 3")
        expect(page.get_by_test_id("local-private-content")).to_have_count(0)


def test_mobile_secret_vote_tie_uses_round_winner_rules(app_url, chromium):
    browser, mobile = chromium
    expect = playwright_api.expect
    names = ["Anna", "Bo", "Cia"]
    with browser.new_context(base_url=app_url, **mobile) as context:
        page = context.new_page()
        page.goto(app_url)
        add_players(page, names)
        page.get_by_test_id("local-start").click()
        read_private_cards(page, names)
        page.get_by_test_id("local-start-voting").click()

        for name, target in zip(names, ["Bo", "Cia", "Anna"], strict=True):
            cast_private_vote(page, name, [option for option in names if option != name], target)

        summary = page.get_by_test_id("local-vote-result")
        expect(summary.get_by_text("Det blev lika om förstaplatsen.", exact=True)).to_be_visible()
        expect(summary.get_by_text("Imposters vinner.", exact=True)).to_be_visible()
        for name in names:
            expect_vote_total(summary, name, 1)


@pytest.mark.parametrize(("settings", "resolved_mode"), [
    ({"mode": "random", "randomMin": 0, "randomMax": 0}, "Ingen är imposter"),
    ({
        "mode": "chaos",
        "chaos": [{"mode": "random", "weight": 1, "randomMin": 3, "randomMax": 3}],
    }, "Alla är imposters"),
], ids=["random-none", "chaos-all"])
def test_secret_vote_ballot_does_not_identify_resolved_mode(app_url, chromium, settings, resolved_mode):
    browser, mobile = chromium
    expect = playwright_api.expect
    names = ["Anna", "Bo", "Cia"]
    group_options = ["Alla är imposters", "Ingen är imposter"]
    with browser.new_context(base_url=app_url, **mobile) as context:
        page = context.new_page()
        page.add_init_script(f'localStorage.setItem("imposter:localSettings", JSON.stringify({json.dumps(settings)}))')
        page.goto(app_url)
        add_players(page, names)
        page.get_by_test_id("local-start").click()
        read_private_cards(page, names)
        page.get_by_test_id("local-start-voting").click()

        for name in names:
            options = [option for option in names if option != name] + group_options
            cast_private_vote(page, name, options, resolved_mode)

        result = page.get_by_test_id("local-result")
        mode = result.get_by_text("Spelat läge", exact=True)
        expect(mode.locator("xpath=following-sibling::dd[1]")).to_have_text(resolved_mode)
        summary = result.get_by_test_id("local-vote-result")
        expect(summary.get_by_text("Alla spelare vinner.", exact=True)).to_be_visible()
        expect_vote_total(summary, resolved_mode, len(names))


def test_undercover_uses_indistinguishable_cards_and_reveals_both_words(app_url, chromium):
    browser, _ = chromium
    context = browser.new_context(base_url=app_url)
    page = context.new_page()
    try:
        page.goto(app_url)
        names = ["Anna", "Bo", "Dani"]
        add_players(page, names)
        page.locator('select[name="mode"]').select_option("undercover")
        page.get_by_test_id("local-start").click()
        cards, reveal = read_private_cards(page, names)
        assert len({title for _, title, _ in cards}) == 1
        word_counts = Counter(value for _, _, value in cards)
        assert sorted(word_counts.values()) == [1, 2]
        result = confirm_reveal(page, reveal)
        assert set(result.locator(".local-card-value").all_text_contents()) == set(word_counts)
        for name, _, word in cards:
            role = "Undercover" if word_counts[word] == 1 else "Civil"
            expect_player_result(result, name, role, word)
        expect_no_clue_timer_controls(page)
    finally:
        context.close()


def open_random_settings(page):
    mode = page.locator('select[name="mode"]')
    options = mode.locator("option").evaluate_all("options => options.map(option => option.value)")
    assert {"all", "none", "reverse"}.isdisjoint(options)
    mode.select_option("random")
    minimum = page.locator('[data-random-range="main"] input[name="randomMin"]')
    maximum = page.locator('[data-random-range="main"] input[name="randomMax"]')
    playwright_api.expect(minimum).to_be_visible()
    playwright_api.expect(maximum).to_be_visible()
    return minimum, maximum


@pytest.mark.parametrize("actual_mode,imposters", [("none", 0), ("random", 2), ("reverse", 3), ("all", 4)])
def test_random_fixed_counts_reveal_resolved_mode(app_url, chromium, actual_mode, imposters):
    browser, _ = chromium
    context = browser.new_context(base_url=app_url)
    page = context.new_page()
    names = ["Alva", "Bill", "Cia", "Dante"]
    expect = playwright_api.expect
    try:
        page.goto(app_url)
        translations = page.request.get("/api/i18n/sv.json").json()
        add_players(page, names)
        minimum, maximum = open_random_settings(page)
        minimum.fill(str(imposters))
        maximum.fill(str(imposters))
        hint = page.locator('select[name="hint"]')
        if imposters == 0:
            expect(hint).to_be_hidden()
        else:
            expect(hint).to_be_visible()
        page.get_by_test_id("local-start").click()

        cards, reveal = read_private_cards(page, names)
        imposter = translations["rules.roleName.imposter"]
        civil = translations["rules.roleName.civil"]
        titles = Counter(title for _, title, _ in cards)
        assert set(titles) <= {imposter, civil}
        assert titles[imposter] == imposters
        assert titles[civil] == len(names) - imposters

        result = confirm_reveal(page, reveal)
        mode_label = result.get_by_text(translations["local.result.mode"], exact=True)
        expect(mode_label.locator("xpath=following-sibling::dd[1]")).to_have_text(
            translations[f"ui.mode.{actual_mode}"]
        )
        for name, title, value in cards:
            if title == imposter:
                value = f"Ledtråd – {value}"
            expect_player_result(result, name, title, value)
    finally:
        context.close()


def test_saved_reverse_becomes_random_with_fixed_roster_relative_counts(app_url, chromium):
    browser, _ = chromium
    players = [{"id": f"saved-{index}", "name": name} for index, name in enumerate(["Alva", "Bill", "Cia"])]
    saved_state = {
        "cookies": [],
        "origins": [{
            "origin": app_url,
            "localStorage": [
                {"name": "imposter:localSettings", "value": json.dumps({"mode": "reverse"})},
                {"name": "imposter:localPlayers", "value": json.dumps(players)},
            ],
        }],
    }
    context = browser.new_context(base_url=app_url, storage_state=saved_state)
    page = context.new_page()
    expect = playwright_api.expect
    try:
        page.goto(app_url)
        mode = page.locator('select[name="mode"]')
        expect(mode).to_have_value("random")
        bounds = page.locator('[data-random-range="main"] input')
        expect(bounds).to_have_count(2)
        for bound in bounds.all():
            expect(bound).to_have_value("2")

        add_players(page, ["Dante"])
        for bound in bounds.all():
            expect(bound).to_have_value("3")
        page.reload()
        expect(mode).to_have_value("random")
        expect(bounds).to_have_count(2)
        for bound in bounds.all():
            expect(bound).to_have_value("3")
    finally:
        context.close()


@pytest.mark.parametrize("settings,expected_mode,expected_hint", [
    ({"mode": "blind", "hint": "easy"}, "classic", "none"),
    ({"mode": "chaos", "chaos": [{"mode": "blind", "weight": 2}]}, "chaos", "none"),
    ({"mode": "chaos", "hint": "hard", "chaos": [
        {"mode": "blind", "weight": 2}, {"mode": "classic", "weight": 1},
    ]}, "chaos", "hard"),
])
def test_saved_blind_settings_are_migrated(app_url, chromium, settings, expected_mode, expected_hint):
    browser, _ = chromium
    expect = playwright_api.expect
    saved_state = {
        "cookies": [],
        "origins": [{
            "origin": app_url,
            "localStorage": [{"name": "imposter:localSettings", "value": json.dumps(settings)}],
        }],
    }
    with browser.new_context(base_url=app_url, storage_state=saved_state) as context:
        page = context.new_page()
        page.goto(app_url)
        add_players(page, ["Alva", "Bill", "Cia"])
        expect(page.locator('select[name="mode"]')).to_have_value(expected_mode)
        expect(page.locator('select[name="hint"]')).to_have_value(expected_hint)
        if expected_mode == "chaos":
            choices = page.locator('input[name="chaos_mode"]:checked')
            assert choices.evaluate_all("inputs => inputs.map(input => input.value)") == ["classic"]
        expect(page.get_by_test_id("local-start")).to_be_enabled()


def test_random_automatic_bounds_track_roster_and_reject_reversed_interval(app_url, chromium):
    browser, _ = chromium
    context = browser.new_context(base_url=app_url)
    page = context.new_page()
    expect = playwright_api.expect
    try:
        page.goto(app_url)
        translations = page.request.get("/api/i18n/sv.json").json()
        add_players(page, ["Alva", "Bill", "Cia"])
        minimum, maximum = open_random_settings(page)
        for bound in (minimum, maximum):
            expect(bound).to_have_attribute("min", "0")
            expect(bound).to_have_attribute("max", "3")
            expect(bound).to_have_value("")

        add_players(page, ["Dante"])
        expect(minimum).to_have_attribute("max", "4")
        expect(maximum).to_have_attribute("max", "4")
        automatic = translations["settings.auto_count"]
        expect(minimum).to_have_attribute("placeholder", automatic.replace("{count}", "0"))
        expect(maximum).to_have_attribute("placeholder", automatic.replace("{count}", "4"))
        minimum.fill("3")
        maximum.fill("2")
        start = page.get_by_test_id("local-start")
        expect(start).to_be_disabled()
        issue = page.locator(".settings-editor").get_by_text(translations["settings.issue.invalid_random_range"], exact=True)
        expect(issue).to_be_visible()
        minimum.fill("")
        maximum.fill("")
        expect(start).to_be_enabled()
    finally:
        context.close()


def test_chaos_mode_uses_only_the_saved_mode_selection(app_url, chromium):
    browser, mobile = chromium
    names = ["Alva", "Bill", "Cia"]
    expect = playwright_api.expect
    with browser.new_context(base_url=app_url, **mobile) as context:
        page = context.new_page()
        page.goto(app_url)
        translations = page.request.get("/api/i18n/sv.json").json()
        add_players(page, names)

        mode = page.locator('select[name="mode"]')
        choices = 'input[name="chaos_mode"]'
        classic = page.locator(f'{choices}[value="classic"]')
        random = page.locator(f'{choices}[value="random"]')
        joker = page.locator(f'{choices}[value="joker"]')
        undercover = page.locator(f'{choices}[value="undercover"]')
        hint = page.locator('select[name="hint"]')
        checked = page.locator(f"{choices}:checked")
        start = page.get_by_test_id("local-start")
        empty_issue = page.locator(".settings-editor").get_by_text(translations["settings.issue.chaos_empty"], exact=True)

        mode.select_option("chaos")
        available = page.locator(choices).evaluate_all("inputs => inputs.map(input => input.value)")
        assert set(available) == {"classic", "random", "joker", "undercover", "alliance"}
        expect(classic).to_be_checked()
        expect(random).to_be_checked()
        expect(checked).to_have_count(2)
        expect(hint).to_be_visible()
        classic.click()
        random.click()
        expect(start).to_be_disabled()
        expect(empty_issue).to_be_visible()

        mode.select_option("classic")
        expect(classic).not_to_be_visible()
        page.reload()
        expect(start).to_be_enabled()
        mode.select_option("chaos")
        expect(undercover).to_be_visible()
        expect(checked).to_have_count(0)
        expect(empty_issue).to_be_visible()

        undercover.click()
        expect(hint).to_be_hidden()
        classic.click()
        expect(hint).to_be_visible()
        classic.click()
        expect(start).to_be_enabled()
        joker.click()
        expect(start).to_be_disabled()
        expect(page.locator(".settings-editor").get_by_text("Imposter + Joker · 5–20 spelare krävs för det här läget.")).to_be_visible()
        joker.click()
        expect(start).to_be_enabled()
        page.reload()
        expect(mode).to_have_value("chaos")
        expect(undercover).to_be_checked()
        expect(checked).to_have_count(1)
        expect(hint).to_be_hidden()
        expect_no_horizontal_scroll(page)
        start.click()

        _, reveal = read_private_cards(page, names)
        result = confirm_reveal(page, reveal)
        mode_label = result.get_by_text(translations["local.result.mode"], exact=True)
        expect(mode_label.locator("xpath=following-sibling::dd[1]")).to_have_text(translations["ui.mode.undercover"])


def test_chaos_mode_retains_custom_profile_settings_when_toggled(app_url, chromium):
    browser, _ = chromium
    expect = playwright_api.expect
    profiles = [
        {"mode": "classic", "weight": 1},
        {"mode": "random", "weight": 3, "randomMin": 1, "randomMax": 1},
    ]
    saved_state = {
        "cookies": [],
        "origins": [{
            "origin": app_url,
            "localStorage": [{
                "name": "imposter:localSettings",
                "value": json.dumps({"mode": "chaos", "chaos": profiles}),
            }],
        }],
    }
    with browser.new_context(base_url=app_url, storage_state=saved_state) as context:
        page = context.new_page()
        page.goto(app_url)
        add_players(page, ["Alva", "Bill", "Cia"])
        random = page.locator('input[name="chaos_mode"][value="random"]')
        expect(random).to_be_checked()
        random.click()
        page.reload()
        expect(random).not_to_be_checked()
        random.click()
        expect(random).to_be_checked()

        page.get_by_text("Vikter och profiler", exact=True).click()
        random_range = page.locator("[data-random-range]")
        expect(random_range.locator('input[name="randomMin"]')).to_have_value("1")
        expect(random_range.locator('input[name="randomMax"]')).to_have_value("1")
        profile = random_range.locator("xpath=ancestor::fieldset[1]")
        expect(profile.locator('input[name="weight"]')).to_have_value("3")

