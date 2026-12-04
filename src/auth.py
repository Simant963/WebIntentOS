import re
from hashlib import sha256
from secrets import token_urlsafe
from time import time
from urllib.parse import urlsplit
from uuid import uuid4

from flask import Blueprint, jsonify, request
from werkzeug.exceptions import BadRequest
from werkzeug.security import check_password_hash, generate_password_hash

from .database import database, one, request_transaction
from .records import ApiError


auth = Blueprint("auth", __name__)
SESSION_COOKIE = "intent_session"
LEGACY_COOKIE = "intent_demo"
SESSION_AGE = 7 * 24 * 60 * 60
SESSION_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
USERNAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{2,39}")
EMAIL = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
LEGACY_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
DUMMY_HASH = generate_password_hash(token_urlsafe(32))


class AuthError(ApiError):
    def __init__(self, status, detail, field=None, retry_after=None):
        super().__init__(status, detail)
        self.field = field
        self.retry_after = retry_after


@auth.errorhandler(AuthError)
def auth_error(error):
    body = {"error": error.detail}
    if error.field:
        body["field"] = error.field
    headers = {"Retry-After": str(error.retry_after)} if error.retry_after is not None else {}
    return jsonify(body), error.status, headers


def digest(value):
    return sha256(value.encode("utf-8")).hexdigest()


def session_digest():
    token = request.cookies.get(SESSION_COOKIE, "")
    return digest(token) if SESSION_TOKEN.fullmatch(token) else None


def get_session(db):
    token_hash = session_digest()
    if not token_hash:
        return None
    return one(db, """
        SELECT w.id, w.role, COALESCE(d.revision, 0) AS revision, COALESCE(d.currency, 'USD') AS currency,
               a.name, a.company, n.username
        FROM login_sessions s
        JOIN accounts a ON a.workspace_id = s.workspace_id
        JOIN username_nodes n ON n.workspace_id = a.workspace_id
        JOIN demo_sessions w ON w.id = a.workspace_id
        LEFT JOIN workspace_data d ON d.session_id = w.id
        WHERE s.token_hash = ? AND s.expires_at > ?
    """, (token_hash, int(time())))


def require_session(db):
    actor = get_session(db)
    if not actor:
        raise ApiError(401, "Sign in to use your workflow workspace.")
    return actor


def auth_payload():
    if not request.is_secure and not (
        request.remote_addr in {"127.0.0.1", "::1"}
        and urlsplit(request.host_url).hostname in {"localhost", "127.0.0.1", "::1"}
    ):
        raise AuthError(403, "Use HTTPS or open WebIntentOS on your local computer to sign in.")
    if request.mimetype != "application/json":
        raise AuthError(415, "Send the credentials as a JSON object.")
    request.max_content_length = 8192
    try:
        body = request.get_json()
    except BadRequest as error:
        raise AuthError(400, "Send a valid JSON object.") from error
    if not isinstance(body, dict):
        raise AuthError(400, "Send a valid JSON object.")
    return body


def consume_attempt(db, *limits):
    now = int(time())
    with request_transaction(db):
        db.execute("DELETE FROM auth_attempts WHERE expires_at <= ?", (now,))
        for bucket, limit, window in limits:
            key = digest(bucket)
            attempt = one(db, "SELECT attempts, expires_at FROM auth_attempts WHERE bucket = ?", (key,))
            if attempt and attempt["attempts"] >= limit:
                raise AuthError(429, "Too many attempts. Wait a few minutes and try again.",
                                retry_after=attempt["expires_at"] - now)
            db.execute("""
                INSERT INTO auth_attempts (bucket, attempts, expires_at) VALUES (?, 1, ?)
                ON CONFLICT (bucket) DO UPDATE SET attempts = attempts + 1
            """, (key, now + window))


def registration_values(body):
    profile = {}
    for field, label, limit in (("name", "full name", 100), ("company", "company name", 120),
                                ("username", "username", 40), ("email", "email address", 254),
                                ("phone", "phone number", 35)):
        raw = body.get(field)
        value = raw.strip() if isinstance(raw, str) else ""
        if not value or len(value) > limit or not value.isprintable():
            raise AuthError(400, f"Enter a valid {label}.", field)
        profile[field] = value

    profile["username"] = profile["username"].lower()
    profile["email"] = profile["email"].lower()
    if not USERNAME.fullmatch(profile["username"]):
        raise AuthError(400, "Use 3 to 40 letters, digits, dots, dashes, or underscores for your username.", "username")
    if not EMAIL.fullmatch(profile["email"]):
        raise AuthError(400, "Enter a valid email address.", "email")
    phone = re.sub(r"[(). -]", "", profile["phone"])
    if not re.fullmatch(r"\+?[0-9]{7,15}", phone):
        raise AuthError(400, "Enter a phone number with 7 to 15 digits.", "phone")
    profile["phone"] = phone

    password = body.get("password")
    if (not isinstance(password, str) or not 15 <= len(password) <= 128
            or not password.isprintable() or not password.strip()):
        raise AuthError(400, "Use a password of 15 to 128 characters.", "password")
    if password != body.get("confirmPassword"):
        raise AuthError(400, "The passwords must match.", "confirmPassword")
    return profile, password


def workspace_for_registration(db):
    legacy = request.cookies.get(LEGACY_COOKIE, "")
    if LEGACY_ID.fullmatch(legacy) and one(db, """
        SELECT id FROM demo_sessions w WHERE id = ?
          AND NOT EXISTS (SELECT 1 FROM accounts a WHERE a.workspace_id = w.id)
    """, (legacy,)):
        return legacy
    workspace_id = str(uuid4())
    db.execute("INSERT INTO demo_sessions (id, role) VALUES (?, 'operator')", (workspace_id,))
    return workspace_id


def append_username(db, username, workspace_id):
    tail = one(db, "SELECT tail_username FROM username_list WHERE id = 1")["tail_username"]
    db.execute("INSERT INTO username_nodes (username, workspace_id) VALUES (?, ?)", (username, workspace_id))
    if tail:
        updated = db.execute("UPDATE username_nodes SET next_username = ? WHERE username = ? AND next_username IS NULL",
                             (username, tail))
        if updated.rowcount != 1:
            raise RuntimeError("The username list tail is inconsistent.")
    db.execute("""
        UPDATE username_list SET head_username = COALESCE(head_username, ?), tail_username = ? WHERE id = 1
    """, (username, username))


def issue_session(db, workspace_id):
    now = int(time())
    old = session_digest()
    if old:
        db.execute("DELETE FROM login_sessions WHERE token_hash = ?", (old,))
    db.execute("DELETE FROM login_sessions WHERE expires_at <= ?", (now,))
    token = token_urlsafe(32)
    db.execute("INSERT INTO login_sessions (token_hash, workspace_id, expires_at) VALUES (?, ?, ?)",
               (digest(token), workspace_id, now + SESSION_AGE))
    return token


def login_response(token, status, *, clear_legacy=False):
    response = jsonify(signedIn=True)
    response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_AGE, httponly=True, secure=request.is_secure,
                        samesite="Strict")
    if clear_legacy and LEGACY_COOKIE in request.cookies:
        response.delete_cookie(LEGACY_COOKIE, httponly=True, secure=request.is_secure, samesite="Strict")
    return response, status


@auth.post("/register")
def register():
    profile, password = registration_values(auth_payload())
    db = database()
    if get_session(db):
        raise AuthError(409, "Sign out of your current account before creating a new one.")
    consume_attempt(db, (f"register:{request.remote_addr}", 10, 600))
    password_hash = generate_password_hash(password)
    username = profile["username"]
    with request_transaction(db):
        if one(db, "SELECT 1 FROM username_nodes WHERE username = ?", (username,)):
            raise AuthError(409, "That username is already in use. Choose a different one.", "username")
        if one(db, "SELECT 1 FROM accounts WHERE email = ?", (profile["email"],)):
            raise AuthError(409, "That email is already registered. Sign in or use another email.", "email")
        workspace_id = workspace_for_registration(db)
        db.execute("""
            INSERT INTO accounts (workspace_id, name, company, email, phone, password_hash, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (workspace_id, profile["name"], profile["company"], profile["email"], profile["phone"],
              password_hash, int(time())))
        append_username(db, username, workspace_id)
        token = issue_session(db, workspace_id)
    return login_response(token, 201, clear_legacy=True)


@auth.post("/login")
def login():
    body = auth_payload()
    raw_username, password = body.get("username"), body.get("password")
    username = raw_username.strip().lower() if isinstance(raw_username, str) else ""
    if (not USERNAME.fullmatch(username) or not isinstance(password, str)
            or not 1 <= len(password) <= 128 or not password.isprintable()):
        raise AuthError(400, "Enter your username and password.")
    db = database()
    consume_attempt(db, (f"login-ip:{request.remote_addr}", 30, 300), (f"login-user:{username}", 10, 300))
    account = one(db, """
        SELECT a.workspace_id, a.password_hash FROM username_nodes n
        JOIN accounts a ON a.workspace_id = n.workspace_id WHERE n.username = ?
    """, (username,))
    valid = check_password_hash(account["password_hash"] if account else DUMMY_HASH, password)
    if not account or not valid:
        raise AuthError(401, "The username or password is incorrect.")
    with request_transaction(db):
        token = issue_session(db, account["workspace_id"])
    return login_response(token, 200)


@auth.get("/session")
def active_session():
    actor = require_session(database())
    return jsonify(account={field: actor[field] for field in ("name", "company", "username")})


@auth.post("/logout")
def logout():
    auth_payload()
    token_hash = session_digest()
    if token_hash:
        db = database()
        with request_transaction(db):
            db.execute("DELETE FROM login_sessions WHERE token_hash = ?", (token_hash,))
    response = jsonify(signedIn=False)
    response.delete_cookie(SESSION_COOKIE, httponly=True, secure=request.is_secure, samesite="Strict")
    return response

