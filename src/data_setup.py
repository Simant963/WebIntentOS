import csv
import io
import re
from datetime import date, datetime, timezone
from hashlib import sha256
from secrets import token_urlsafe
from time import time
from urllib.parse import urlencode, urlsplit

from flask import current_app, jsonify, request

from .auth import require_session
from .database import database, one, request_transaction
from .payment_sources import CURRENCIES, read_provider
from .planner import MONTH_PATTERN, PAYMENT_REFERENCE
from .records import ApiError, write_audit
from .stripe_source import read_stripe_payments
from .workflows import reports, read_json


MAX_ROWS = 20_000
PAYMENT_FIELDS = ("reference", "occurred_on", "customer", "amount_cents", "status", "processor_code")
PRODUCT_FIELDS = ("id", "name", "monthly_price_cents", "included_seats", "monthly_order_limit", "support")
FINANCE_FIELDS = ("month", "net_sales_cents", "cost_of_goods_cents", "operating_expenses_cents")
DATASETS = {
    "payments": ("workspace_payments", PAYMENT_FIELDS),
    "plans": ("workspace_products", PRODUCT_FIELDS),
    "profit-loss": ("workspace_finances", FINANCE_FIELDS),
}


def money_integer(value, *, minimum=0):
    if not re.fullmatch(r"-?[0-9]{1,11}", value) or int(value) < minimum:
        raise ValueError("Use whole numbers in minor units, such as 1250 for 12.50.")
    return int(value)


def payment_row(row):
    reference, occurred_on, customer, amount, status, code = (row[column] for column in PAYMENT_FIELDS)
    if not PAYMENT_REFERENCE.fullmatch(reference):
        raise ValueError("Use a payment reference of up to 120 letters, digits, dots, colons, dashes, or underscores.")
    if date.fromisoformat(occurred_on).isoformat() != occurred_on:
        raise ValueError("Payment dates must use YYYY-MM-DD.")
    aliases = {"succeeded": "paid", "successful": "paid", "failed": "declined", "processing": "pending"}
    status = aliases.get(status.lower(), status.lower())
    if status not in {"paid", "declined", "pending"}:
        raise ValueError("Use paid, declined, or pending for status.")
    if not customer or len(customer) > 120 or len(code) > 100:
        raise ValueError("Provide a customer name or ID and keep processor codes under 101 characters.")
    return reference, occurred_on, customer, money_integer(amount, minimum=1), status, code or None


def product_row(row):
    key, name, price, seats, orders, support = (row[column] for column in PRODUCT_FIELDS)
    if not PAYMENT_REFERENCE.fullmatch(key) or not 1 <= len(name) <= 60 or not 1 <= len(support) <= 140:
        raise ValueError("Provide a plan ID, name (up to 60 characters) and support description (up to 140).")
    return key, name, money_integer(price), money_integer(seats, minimum=1), money_integer(orders, minimum=1), support


def finance_row(row):
    month, sales, costs, expenses = (row[column] for column in FINANCE_FIELDS)
    if not MONTH_PATTERN.fullmatch(month):
        raise ValueError("Use YYYY-MM for the reporting month.")
    return month, money_integer(sales, minimum=-99_999_999_999), money_integer(costs), money_integer(expenses)


def read_csv(upload, kind, currency):
    _, fields = DATASETS[kind]
    parse_row = {"payments": payment_row, "plans": product_row, "profit-loss": finance_row}[kind]
    reader = csv.DictReader(io.StringIO(upload.read().decode("utf-8-sig"), newline=""), strict=True)
    if not reader.fieldnames or not set(fields) <= set(reader.fieldnames) or len(set(reader.fieldnames)) != len(reader.fieldnames):
        raise ApiError(400, f"Required columns: {', '.join(fields)}. Use the CSV template for this dataset.")
    rows = []
    keys = set()
    names = set()
    for row in reader:
        if len(rows) >= MAX_ROWS:
            raise ApiError(400, f"Upload at most {MAX_ROWS:,} rows per dataset.")
        try:
            if None in row or None in row.values():
                raise ValueError("This row has a different number of fields from the header.")
            row = {key: value.strip() for key, value in row.items()}
            if row.get("currency") and row["currency"].upper() != currency:
                raise ValueError(f"Use {currency} for every row in this workspace.")
            parsed = parse_row(row)
            duplicate_name = kind == "plans" and parsed[1].casefold() in names
            if parsed[0] in keys or duplicate_name:
                raise ValueError("The file contains a duplicate reference, month, or plan.")
        except ValueError as error:
            raise ApiError(400, f"CSV line {reader.line_num}: {error}") from error
        keys.add(parsed[0])
        if kind == "plans":
            names.add(parsed[1].casefold())
        rows.append(parsed)
    if not rows:
        raise ApiError(400, "The file has column headers but no records.")
    return rows


def stripe_settings():
    keys = ("STRIPE_CLIENT_ID", "STRIPE_APP_SECRET_KEY", "STRIPE_REDIRECT_URI")
    values = tuple(current_app.config[key] for key in keys)
    return values if all(values) else None


def secure_provider_request():
    return request.is_secure or (
        request.remote_addr in {"127.0.0.1", "::1"}
        and urlsplit(request.host_url).hostname in {"localhost", "127.0.0.1", "::1"}
    )


def setup_status(db, actor):
    owner = actor["id"]
    status = one(db, """
        SELECT currency, payment_source AS paymentSource, payment_since AS paymentSince, updated_at AS updatedAt
        FROM workspace_data WHERE session_id = ?
    """, (owner,)) or {"currency": "USD"}
    status["custom"] = actor["revision"] > 0
    status["stripeAvailable"] = bool(stripe_settings())
    status["providerCredentialsAvailable"] = secure_provider_request()
    status["counts"] = {
        kind: one(db, f"SELECT COUNT(*) AS rows FROM {table} WHERE session_id = ?", (owner,))["rows"]
        for kind, (table, _) in DATASETS.items()
    }
    return status


def replace_dataset(db, actor, kind, currency, rows, source, since=None):
    require_session(db)
    owner = actor["id"]
    existing = one(db, "SELECT revision, currency FROM workspace_data WHERE session_id = ?", (owner,))
    if (existing or {}).get("revision", 0) != actor["revision"]:
        raise ApiError(409, "Workspace data changed during setup. Reopen Setup and try again.")
    if existing and currency != existing["currency"]:
        raise ApiError(409, f"This workspace uses {existing['currency']}. Import a file in that currency.")
    if not existing:
        db.execute("UPDATE demo_sessions SET role = 'operator' WHERE id = ?", (owner,))
    db.execute("INSERT INTO workspace_data (session_id, currency) VALUES (?, ?) ON CONFLICT DO NOTHING",
               (owner, currency))
    table, fields = DATASETS[kind]
    columns = ", ".join(("session_id", *fields))
    placeholders = ", ".join("?" for _ in range(len(fields) + 1))
    db.execute(f"DELETE FROM {table} WHERE session_id = ?", (owner,))
    db.executemany(f"INSERT INTO {table} ({columns}) VALUES ({placeholders})",
                   ((owner, *row) for row in rows))
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    db.execute("UPDATE workspace_data SET revision = revision + 1, updated_at = ? WHERE session_id = ?",
               (stamp, owner))
    if kind == "payments":
        db.execute("UPDATE workspace_data SET payment_source = ?, payment_since = ? WHERE session_id = ?",
                   (source, since, owner))
    write_audit(db, {"owner": owner, "role": actor["role"], "action": "setup.import"}, "verified",
                f"Loaded {len(rows):,} {kind} rows from {source}.")


@reports.get("/setup")
def setup():
    db = database()
    return jsonify(setup_status(db, require_session(db)))


@reports.post("/setup/import/<kind>")
def import_csv(kind):
    if kind not in DATASETS:
        raise ApiError(404, "Choose payments, plans, or profit and loss.")
    db = database()
    actor = require_session(db)
    if request.headers.get("X-Workspace-Setup") != "import":
        raise ApiError(415, "Use the Setup form to import a CSV.")
    request.max_content_length = 8 * 1024 * 1024
    upload = request.files.get("file")
    currency = request.form.get("currency", "").upper()
    if not upload or currency not in CURRENCIES:
        raise ApiError(400, "Choose a CSV file and a supported currency.")
    try:
        rows = read_csv(upload, kind, currency)
    except (UnicodeDecodeError, csv.Error) as error:
        raise ApiError(400, "Save the file as a valid UTF-8 CSV, then upload it again.") from error
    with request_transaction(db):
        replace_dataset(db, actor, kind, currency, rows, "CSV")
    return jsonify(setup_status(db, require_session(db))), 201


@reports.post("/setup/stripe/start")
def start_stripe():
    read_json()
    settings = stripe_settings()
    if not settings:
        raise ApiError(503, "Stripe is unavailable on this server. You can import your payments as a CSV.")
    db = database()
    actor = require_session(db)
    state = token_urlsafe(32)
    with request_transaction(db):
        db.execute("""
            INSERT INTO stripe_authorizations (session_id, state_digest, expires_at) VALUES (?, ?, ?)
            ON CONFLICT (session_id) DO UPDATE SET state_digest = excluded.state_digest, expires_at = excluded.expires_at
        """, (actor["id"], sha256(state.encode()).hexdigest(), int(time()) + 600))
    client, _, callback = settings
    parameters = urlencode({"client_id": client, "redirect_uri": callback, "state": state})
    return jsonify(url=f"https://marketplace.stripe.com/oauth/v2/authorize?{parameters}")


@reports.post("/setup/stripe/finish")
def finish_stripe():
    settings = stripe_settings()
    if not settings:
        raise ApiError(503, "Stripe is unavailable on this server.")
    body = read_json()
    state, code = body.get("state"), body.get("code")
    if not isinstance(state, str) or not isinstance(code, str) or not state or not code:
        raise ApiError(400, "The Stripe authorization is incomplete. Start again from Setup.")
    db = database()
    actor = require_session(db)
    with request_transaction(db):
        valid = db.execute("""
            DELETE FROM stripe_authorizations WHERE session_id = ? AND state_digest = ? AND expires_at >= ?
        """, (actor["id"], sha256(state.encode()).hexdigest(), int(time()))).rowcount
        if not valid:
            raise ApiError(400, "This Stripe authorization expired or belongs to a different browser. Start again from Setup.")
    selected_currency = actor["currency"] if actor["revision"] else None
    rows, currency, since = read_stripe_payments(settings[1], code, selected_currency)
    with request_transaction(db):
        replace_dataset(db, actor, "payments", currency, rows, "Stripe", since)
    return jsonify(setup_status(db, require_session(db))), 201



@reports.post("/setup/providers/<provider>/import")
def import_provider_payments(provider):
    if provider not in {"razorpay", "paypal"}:
        raise ApiError(404, "Choose Razorpay or PayPal in Setup.")
    if not secure_provider_request():
        raise ApiError(403, "Open Setup on an HTTPS site or on your local computer to import with API credentials.")

    db = database()
    actor = require_session(db)
    body = read_json()
    key, secret = body.get("key"), body.get("secret")
    if (not isinstance(key, str) or not isinstance(secret, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", key)
            or not re.fullmatch(r"[A-Za-z0-9_.~+/-]{1,256}", secret)):
        raise ApiError(400, "Enter the API key or client ID and its secret as shown in your provider dashboard.")
    if provider == "razorpay":
        match = re.fullmatch(r"rzp_(test|live)_[A-Za-z0-9]+", key)
        if not match:
            raise ApiError(400, "Enter a Razorpay key ID starting with rzp_test_ or rzp_live_.")
        mode = match[1]
        source = "Razorpay" if mode == "live" else "Razorpay test"
    else:
        mode = body.get("mode")
        if mode not in ("sandbox", "live"):
            raise ApiError(400, "Choose PayPal Sandbox or Live to match your credentials.")
        source = "PayPal" if mode == "live" else "PayPal sandbox"

    selected_currency = actor["currency"] if actor["revision"] else None
    rows, currency, since = read_provider(provider, key, secret, selected_currency, mode)
    with request_transaction(db):
        replace_dataset(db, actor, "payments", currency, rows, source, since)
    return jsonify(setup_status(db, require_session(db))), 201
