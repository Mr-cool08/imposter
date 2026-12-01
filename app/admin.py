from __future__ import annotations

from datetime import timedelta
from hashlib import sha256
from secrets import compare_digest, token_bytes, token_urlsafe

from flask import Blueprint, Flask, abort, jsonify, make_response, redirect, render_template, request, session, url_for


def register_admin(app: Flask, translations: dict[str, str]) -> None:
    if not app.config.get("ADMIN_ENABLED"):
        return

    app.config.update(
        SECRET_KEY=app.secret_key or token_bytes(32),
        SESSION_COOKIE_NAME="imposter_admin",
        SESSION_COOKIE_PATH="/admin",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
        SESSION_COOKIE_SECURE=app.config["ADMIN_COOKIE_SECURE"] or app.config["SESSION_COOKIE_SECURE"],
        SESSION_REFRESH_EACH_REQUEST=False,
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
    )
    admin = Blueprint("admin", __name__, url_prefix="/admin")
    username_digest = sha256(app.config["ADMIN_USERNAME"].encode()).digest()
    password_digest = sha256(app.config["ADMIN_PASSWORD"].encode()).digest()
    phase_names = {"roles": "Visar kort", "playing": "Spelar"}
    live_games = app.extensions["live_games"]

    @admin.after_request
    def private_headers(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
        return response

    def csrf_token() -> str:
        if "csrf_token" not in session:
            session["csrf_token"] = token_urlsafe(32)
        return session["csrf_token"]

    def check_csrf() -> None:
        request.max_content_length = 4096
        expected = session.get("csrf_token", "")
        given = request.form.get("csrf_token", "")
        if not expected or not compare_digest(expected.encode(), given.encode()):
            abort(400)

    def login_page(error: str = "", status: int = 200):
        return render_template("admin.html", csrf_token=csrf_token(), error=error), status

    @admin.get("", strict_slashes=False)
    def dashboard():
        if not session.get("admin_authenticated"):
            return login_page()
        return render_template(
            "admin.html", games=live_games.snapshot(), translations=translations,
            phase_names=phase_names, csrf_token=csrf_token(),
        )

    @admin.post("/login")
    def login():
        check_csrf()
        username_matches = compare_digest(sha256(request.form.get("username", "").encode()).digest(), username_digest)
        password_matches = compare_digest(sha256(request.form.get("password", "").encode()).digest(), password_digest)
        if not (username_matches and password_matches):
            return login_page("Fel användarnamn eller lösenord.", 401)
        session.clear()
        session.permanent = True
        session["admin_authenticated"] = True
        return redirect(url_for("admin.dashboard"), code=303)

    @admin.get("/games")
    def games():
        if not session.get("admin_authenticated"):
            abort(401)
        snapshot = live_games.snapshot()
        if request.accept_mimetypes.best_match(["application/json", "text/html"]) == "text/html":
            response = make_response(render_template(
                "admin_games.html", games=snapshot, translations=translations, phase_names=phase_names,
            ))
        else:
            response = jsonify(games=snapshot)
        response.vary.add("Accept")
        return response

    @admin.post("/logout")
    def logout():
        check_csrf()
        session.clear()
        return redirect(url_for("admin.dashboard"), code=303)

    app.register_blueprint(admin)
