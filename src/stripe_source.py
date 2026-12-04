import json
from datetime import datetime, timedelta, timezone
from time import monotonic
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .records import ApiError


def stripe_request(path, secret, *, parameters=None, form=None):
    url = f"https://api.stripe.com/v1/{path}"
    if parameters:
        url += "?" + urlencode(parameters)
    data = urlencode(form).encode() if form else None
    request = Request(url, data=data, headers={"Authorization": f"Bearer {secret}"})
    try:
        with urlopen(request, timeout=5) as response:
            return json.load(response)
    except (URLError, OSError, ValueError) as error:
        raise ApiError(502, "Stripe could not complete the import. Check the app permissions and reconnect.") from error


def read_stripe_payments(secret, code, currency):
    token = stripe_request("oauth/token", secret, form={"grant_type": "authorization_code", "code": code})
    if not token.get("access_token"):
        raise ApiError(502, "Stripe did not authorize payment access. Reconnect from Setup.")

    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    month = today.replace(day=1)
    for _ in range(3):
        month = (month - timedelta(days=1)).replace(day=1)
    parameters = {"limit": 100, "created[gte]": int(month.timestamp())}
    deadline = monotonic() + 24
    rows = []
    currencies = set()
    for _ in range(100):
        if monotonic() >= deadline:
            raise ApiError(503, "This Stripe import took too long. Try again or use a CSV export.")
        page = stripe_request("charges", token["access_token"], parameters=parameters)
        charges = page["data"]
        for charge in charges:
            code = charge.get("failure_code")
            status = charge["status"]
            if status == "succeeded":
                amount = charge["amount_captured"]
                if amount:
                    status = "paid"
                else:
                    status, amount = "pending", charge["amount"]
            else:
                status, amount = {"failed": "declined", "pending": "pending"}[status], charge["amount"]
            if amount <= 0:
                continue
            currencies.add(charge["currency"].upper())
            name = (charge.get("billing_details") or {}).get("name") or charge.get("customer") or "Stripe customer"
            occurred_on = datetime.fromtimestamp(charge["created"], timezone.utc).date().isoformat()
            rows.append((charge["id"], occurred_on, name[:120], amount, status, code))
        if not page["has_more"]:
            break
        if not charges:
            raise ApiError(502, "Stripe returned an incomplete page. Reconnect or use a CSV export.")
        parameters["starting_after"] = charges[-1]["id"]
    else:
        raise ApiError(400, "This Stripe history is too large for interactive setup. Use a CSV export.")
    if len(currencies) > 1:
        raise ApiError(400, "This Stripe account contains multiple currencies. Upload a single-currency CSV.")
    imported_currency = next(iter(currencies), currency or "USD")
    if imported_currency not in {"USD", "INR", "EUR", "GBP"} or (currency and imported_currency != currency):
        raise ApiError(400, "Stripe charges must use the workspace currency (USD, INR, EUR, or GBP).")
    return rows, imported_currency, month.date().isoformat()

