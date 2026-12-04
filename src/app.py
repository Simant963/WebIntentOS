import os
from pathlib import Path
from sqlite3 import OperationalError
from threading import Lock
from time import perf_counter_ns

from flask import Flask, g, jsonify, send_from_directory
from werkzeug.exceptions import HTTPException

from .auth import auth, get_session
from .cache import ReadCache
from . import data_setup
from .database import WriteBusy, close_database, database, initialize, is_busy_error
from .workflows import ApiError, reports

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "public"
ASSET_TYPES = {"style.css": "text/css", "app.js": "text/javascript", "auth.js": "text/javascript",
               "local-database.js": "text/javascript", "sw.js": "text/javascript"}


def create_app(config=None):
    app = Flask(__name__, static_folder=None)
    app.config.from_mapping(
        DATABASE=os.environ.get("INTENT_DATABASE", str(ROOT / "data" / "webintentos.sqlite")),
        REDIS_URL=os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0"),
        MAX_CONTENT_LENGTH=2048,
        STRIPE_CLIENT_ID=os.environ.get("STRIPE_CLIENT_ID", ""),
        STRIPE_APP_SECRET_KEY=os.environ.get("STRIPE_APP_SECRET_KEY", ""),
        STRIPE_REDIRECT_URI=os.environ.get("STRIPE_REDIRECT_URI", ""),
    )
    if config:
        app.config.update(config)
    initialize(app.config["DATABASE"])
    app.extensions["write_gate"] = Lock()
    app.extensions["read_cache"] = ReadCache(app.config["REDIS_URL"], app.config["DATABASE"])
    app.teardown_appcontext(close_database)
    app.register_blueprint(reports, url_prefix="/api/reports")
    app.register_blueprint(auth, url_prefix="/api/auth")

    @app.get("/")
    def home():
        page = "index.html" if get_session(database()) else "auth.html"
        response = send_from_directory(PUBLIC, page, mimetype="text/html", conditional=False)
        response.vary.add("Cookie")
        return response

    @app.get('/<any("style.css","app.js","auth.js","local-database.js","sw.js"):asset>')
    @app.get('/assets/<any("style.css","app.js","auth.js","local-database.js","sw.js"):asset>')
    def public_asset(asset):
        return send_from_directory(PUBLIC, asset, mimetype=ASSET_TYPES[asset])

    @app.get("/api/health")
    def health():
        try:
            database().execute("SELECT 1 FROM payments LIMIT 1").fetchone()
            database().execute("SELECT 1 FROM products LIMIT 1").fetchone()
        except Exception:
            app.logger.exception("Database health check failed")
            return jsonify(status="unavailable", database="unavailable"), 503
        return jsonify(status="ready", database="connected", cache=app.extensions["read_cache"].status())

    @app.errorhandler(ApiError)
    def api_error(error):
        return jsonify(error=error.detail), error.status

    @app.errorhandler(HTTPException)
    def http_error(error):
        return jsonify(error=error.description), error.code

    @app.errorhandler(WriteBusy)
    @app.errorhandler(OperationalError)
    def sqlite_error(error):
        if is_busy_error(error):
            return jsonify(error="The workspace is busy saving another change. Try again."), 503, {"Retry-After": "1"}
        return unexpected(error)

    @app.before_request
    def clock_request():
        g.started_ns = perf_counter_ns()

    @app.errorhandler(Exception)
    def unexpected(error):
        app.logger.exception("Workspace request failed")
        return jsonify(error="The workspace could not complete the request."), 500

    @app.after_request
    def headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
        response.headers["Cache-Control"] = "no-store"
        if "started_ns" in g:
            elapsed = (perf_counter_ns() - g.started_ns) / 1_000_000
            response.headers["Server-Timing"] = f"app;dur={elapsed:.3f}"
        return response

    return app
