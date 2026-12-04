import json
from base64 import b64encode
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from time import monotonic
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .records import ApiError


CURRENCIES = {"USD", "INR", "EUR", "GBP"}
PAYPAL_RECEIPTS = {
    "T0000", "T0002", "T0003", "T0004", "T0005", "T0006", "T0007", "T0010",
    "T0011", "T0012", "T0018", "T0019", "T0022", "T0023",
}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def basic_auth(key, secret):
    return "Basic " + b64encode(f"{key}:{secret}".encode()).decode("ascii")


def request_json(provider, url, authorization, *, query=None, form=None):
    if query:
        url += "?" + urlencode(query)
    headers = {"Accept": "application/json", "Authorization": authorization}
    if provider == "PayPal":
        headers["PayPal-Enforce-ISO8601-Format"] = "true"
    request = Request(url, data=urlencode(form).encode() if form else None, headers=headers)
    try:
        with build_opener(NoRedirect()).open(request, timeout=5) as response:
            return json.load(response)
    except HTTPError as error:
        if error.code in {401, 403}:
            raise ApiError(422, f"{provider} rejected access. Check the keys, account mode and API permissions.") from error
        raise ApiError(502, f"{provider} could not complete the import. Try again or upload a CSV.") from error
    except (URLError, OSError, ValueError) as error:
        raise ApiError(502, f"{provider} could not complete the import. Try again or upload a CSV.") from error


def import_window():
    end = datetime.now(timezone.utc).replace(microsecond=0)
    start = end.replace(day=1, hour=0, minute=0, second=0)
    for _ in range(3):
        start = (start - timedelta(days=1)).replace(day=1)
    return start, end


def check_time(provider, deadline):
    if monotonic() > deadline:
        raise ApiError(503, f"{provider} took too long to return the complete history. Try again or upload a CSV.")


def page_rows(provider, payload, field):
    if not isinstance(payload, dict) or not isinstance(payload.get(field), list):
        raise ApiError(502, f"{provider} returned an unexpected response. Your previous payment data is still available.")
    return payload[field]


def result(provider, rows, currency, start):
    if not rows:
        raise ApiError(422, f"{provider} returned no supported payment records for the import period. Check the account and mode.")
    currencies = {code for code, _ in rows.values()}
    if len(currencies) != 1:
        raise ApiError(422, f"{provider} returned multiple currencies. Upload a single-currency CSV.")
    imported = currencies.pop()
    if imported not in CURRENCIES or (currency and imported != currency):
        raise ApiError(422, "The imported currency must match the workspace and be USD, INR, EUR, or GBP.")
    return [row for _, row in rows.values()], imported, start.date().isoformat()


def read_razorpay(key, secret, currency):
    start, end = import_window()
    deadline = monotonic() + 23
    authorization = basic_auth(key, secret)
    rows = {}
    statuses = {"created": "pending", "authorized": "pending", "captured": "paid",
                "refunded": "paid", "failed": "declined"}
    for offset in range(0, 10_000, 100):
        check_time("Razorpay", deadline)
        query = {"from": int(start.timestamp()), "to": int(end.timestamp()), "count": 100, "skip": offset}
        payload = request_json("Razorpay", "https://api.razorpay.com/v1/payments", authorization, query=query)
        items = page_rows("Razorpay", payload, "items")
        for item in items:
            reference, amount = item["id"], item["amount"]
            if amount <= 0:
                continue
            status = statuses[item["status"]]
            reason = None
            if status == "declined":
                reason = item.get("error_reason") or item.get("error_code")
            elif item["status"] == "refunded" or (item.get("amount_refunded") or 0) >= amount:
                reason = "fully_refunded"
            elif item.get("amount_refunded"):
                reason = "partially_refunded"
            occurred_on = datetime.fromtimestamp(item["created_at"], timezone.utc).date().isoformat()
            rows[reference] = (item["currency"].upper(), (
                reference, occurred_on, "Razorpay customer", amount, status, reason,
            ))
        if len(items) < 100:
            return result("Razorpay", rows, currency, start)
    raise ApiError(422, "Razorpay history is too large for an interactive import. Upload a CSV instead.")


def paypal_payment(info):
    if info.get("transaction_event_code") not in PAYPAL_RECEIPTS:
        return None
    status = {"S": "paid", "V": "paid", "D": "declined", "P": "pending"}.get(info.get("transaction_status"))
    if not status:
        return None
    money = info["transaction_amount"]
    amount = Decimal(money["value"]) * 100
    if not amount.is_finite() or amount != amount.to_integral_value() or amount > 99_999_999_999:
        raise ValueError("Unexpected PayPal amount")
    if amount <= 0:
        return None
    reference = info["transaction_id"]
    initiated = datetime.fromisoformat(info["transaction_initiation_date"]).astimezone(timezone.utc)
    occurred_on = initiated.date().isoformat()
    updated = info.get("transaction_updated_date")
    latest = datetime.fromisoformat(updated).astimezone(timezone.utc) if updated else initiated
    reason = "fully_refunded" if info["transaction_status"] == "V" else info.get("decline_code")
    priority = (latest, {"P": 0, "D": 1, "S": 2, "V": 3}[info["transaction_status"]])
    return priority, (money["currency_code"].upper(), (
        reference, occurred_on, "PayPal customer", int(amount), status, reason,
    ))


def read_paypal(key, secret, currency, mode):
    host = "api-m.sandbox.paypal.com" if mode == "sandbox" else "api-m.paypal.com"
    base = f"https://{host}/v1"
    token_data = request_json("PayPal", f"{base}/oauth2/token", basic_auth(key, secret),
                              form={"grant_type": "client_credentials"})
    if not isinstance(token_data, dict) or not isinstance(token_data.get("access_token"), str):
        raise ApiError(502, "PayPal returned an incomplete authorization response.")
    authorization = "Bearer " + token_data["access_token"]
    start, end = import_window()
    deadline = monotonic() + 23
    rows = {}
    begin = start
    while begin <= end:
        stop = min(end, begin + timedelta(days=30) - timedelta(seconds=1))
        for number in range(1, 41):
            check_time("PayPal", deadline)
            block = request_json("PayPal", f"{base}/reporting/transactions", authorization, query={
                "start_date": begin.isoformat(), "end_date": stop.isoformat(), "page": number, "page_size": 500,
                "balance_affecting_records_only": "N", "fields": "transaction_info",
            })
            for item in page_rows("PayPal", block, "transaction_details"):
                parsed = paypal_payment(item["transaction_info"])
                if parsed is None:
                    continue
                priority, (_, row) = parsed
                if row[0] not in rows or priority > rows[row[0]][0]:
                    rows[row[0]] = parsed
            if number >= block["total_pages"]:
                break
        else:
            raise ApiError(422, "PayPal history is too large for an interactive import. Upload a CSV instead.")
        begin = stop + timedelta(seconds=1)
    return result("PayPal", {key: entry for key, (_, entry) in rows.items()}, currency, start)


def read_provider(provider, key, secret, currency, mode):
    try:
        if provider == "razorpay":
            return read_razorpay(key, secret, currency)
        return read_paypal(key, secret, currency, mode)
    except (KeyError, TypeError, ValueError, OverflowError, InvalidOperation) as error:
        raise ApiError(502, "The provider returned unexpected payment data. Your previous dataset is still available.") from error
