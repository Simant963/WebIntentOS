from datetime import datetime, timezone
from uuid import uuid4

from flask import current_app

from .database import many, one
from .planner import MONTH_PATTERN

REPORT_FIELDS = "id, month, paid_count AS paidCount, revenue_cents AS revenueCents, currency"
MAX_SAFE_INTEGER = 9_007_199_254_740_991
PAYMENT_OUTCOMES = {
    "insufficient_funds": (
        "The issuer declined the payment because the available balance was too low.",
        "Ask the customer to use another payment method or retry after adding funds.",
    ),
    "authentication_required": (
        "The issuer required additional cardholder authentication.",
        "Ask the customer to retry and complete the authentication step.",
    ),
    "fully_refunded": ("The provider recorded a full refund.", "Check the provider for the refund date and reference."),
    "partially_refunded": ("The provider recorded a partial refund.", "Check the provider for the amount refunded."),
    "paid": ("The payment settled successfully.", "No follow-up is needed."),
    "pending": (
        "The payment is waiting for a final processor response.",
        "Check its status before asking the customer to retry.",
    ),
}


class ApiError(Exception):
    def __init__(self, status, detail):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def verify_totals(report):
    count, cents = report["paidCount"], report["revenueCents"]
    if (type(count) is not int or type(cents) is not int or not 0 <= count <= cents <= MAX_SAFE_INTEGER
            or (count == 0 and cents != 0)):
        raise ApiError(500, "Sales totals could not be verified.")


def payment_scope(db, owner, month):
    if owner is None:
        return "payments", "", ()
    source = one(db, "SELECT payment_source, payment_since FROM workspace_data WHERE session_id = ?", (owner,))
    if not source or not source["payment_source"]:
        raise ApiError(409, "Connect a payment provider or upload a payments CSV in Setup first.")
    if month and source["payment_since"] and month < source["payment_since"][:7]:
        raise ApiError(422, f"The {source['payment_source']} import starts in {source['payment_since'][:7]}. Choose a later month or upload older records.")
    return "workspace_payments", "session_id = ? AND", (owner,)


def calculate_totals(db, month, owner=None):
    if not isinstance(month, str) or not MONTH_PATTERN.fullmatch(month):
        raise ApiError(400, "Choose a valid reporting month.")
    table, scope, params = payment_scope(db, owner, month)
    totals = one(db, f"""
        SELECT COUNT(*) AS paidCount, COALESCE(SUM(amount_cents), 0) AS revenueCents
        FROM {table} WHERE {scope} status = 'paid' AND occurred_on BETWEEN ? AND ?
    """, (*params, month + "-01", month + "-31"))
    verify_totals(totals)
    return totals


def search_payments(db, owner, filters, currency):
    start, end = filters["start"], filters["end"]
    table, scope, scope_parameters = payment_scope(db, owner, start[:7] if start else "")
    conditions = []
    parameters = list(scope_parameters)
    if start:
        conditions.append("p.occurred_on BETWEEN ? AND ?")
        parameters.extend((start, end))
    if filters["customer"]:
        conditions.append("INSTR(LOWER(p.customer), LOWER(?)) > 0")
        parameters.append(filters["customer"])
    operators = {"gt": ">", "lt": "<", "gte": ">=", "lte": "<="}
    for amount in filters["amounts"]:
        if amount["currency"] and amount["currency"] != currency:
            raise ApiError(422, f"This workspace uses {currency}. Use that currency for the payment amount filter.")
        conditions.append(f"p.amount_cents {operators[amount['operator']]} ?")
        parameters.append(amount["cents"])

    refunded = "p.processor_code IN ('fully_refunded', 'partially_refunded')"
    if owner is None and one(db, "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'retail_payment_details'"):
        refunded = f"""({refunded} OR EXISTS (
            SELECT 1 FROM retail_payment_details d WHERE d.reference = p.reference
              AND d.order_outcome IN ('fully_refunded', 'partially_refunded')
        ))"""

    statuses = [status for status in filters["statuses"] if status != "refunded"]
    status_conditions = []
    if statuses:
        status_conditions.append("p.status IN (" + ", ".join("?" for _ in statuses) + ")")
        parameters.extend(statuses)
    if "refunded" in filters["statuses"]:
        status_conditions.append(refunded)
    if status_conditions:
        conditions.append("(" + " OR ".join(status_conditions) + ")")

    where = " AND ".join(conditions) or "1 = 1"
    matching = f"FROM {table} p WHERE {scope} {where}"
    totals = one(db, f"""
        SELECT COUNT(*) AS matchedCount,
               COUNT(*) FILTER (WHERE p.status = 'paid') AS paidCount,
               COALESCE(SUM(p.amount_cents) FILTER (WHERE p.status = 'paid'), 0) AS grossPaidCents
        {matching}
    """, parameters)
    ordering = "p.amount_cents DESC, " if filters["order"] == "amount" else ""
    rows = many(db, f"""
        SELECT p.reference, p.occurred_on AS date, p.customer, p.amount_cents AS amountCents,
               CASE WHEN {refunded} THEN 'refunded' ELSE p.status END AS status
        {matching}
        ORDER BY {ordering}p.occurred_on DESC, p.reference DESC LIMIT ?
    """, (*parameters, filters["limit"]))
    return {**totals, "filters": filters, "rows": rows}


def latest_report(db, owner, month="", *, revision=0):
    query = f"SELECT {REPORT_FIELDS} FROM sales_reports WHERE session_id = ? AND data_version = ?"
    return one(db, query + (" AND month = ?" if month else "") + " ORDER BY rowid DESC LIMIT 1",
               (owner, revision, month) if month else (owner, revision))


def report_library(db, owner, month, before, *, revision=0):
    limit = 20
    cursor = None
    version_scope = "data_version > 0" if revision else "data_version = 0"
    if before:
        row = one(db, f"SELECT rowid FROM sales_reports WHERE session_id = ? AND {version_scope} AND id = ?", (owner, before))
        if not row:
            raise ApiError(404, "That page of saved reports is unavailable.")
        cursor = row["rowid"]

    filters = ["session_id = ?", version_scope]
    parameters = [owner]
    if month:
        filters.append("month = ?")
        parameters.append(month)
    if cursor is not None:
        filters.append("rowid < ?")
        parameters.append(cursor)

    rows = many(db, f"""
        SELECT {REPORT_FIELDS},
            (SELECT a.occurred_at FROM audit_events a
             WHERE a.session_id = r.session_id AND a.report_id = r.id AND a.action = 'report.save'
               AND a.outcome = 'verified'
             ORDER BY a.id DESC LIMIT 1) AS savedAt,
            EXISTS (
                SELECT 1 FROM report_plans p
                WHERE p.session_id = r.session_id AND p.result_report_id = r.id
                  AND p.source_report_id IS NULL AND p.next_step < json_array_length(p.steps)
                  AND EXISTS (SELECT 1 FROM json_each(p.steps) WHERE value = 'export')
            ) AS exportPending
        FROM sales_reports r
        WHERE {" AND ".join(filters)}
        ORDER BY rowid DESC LIMIT ?
    """, (*parameters, limit + 1))

    for row in rows:
        row["exportPending"] = bool(row["exportPending"])
    return rows[:limit], rows[limit - 1]["id"] if len(rows) > limit else None


def find_report(db, owner, report_id):
    return one(db, f"SELECT {REPORT_FIELDS} FROM sales_reports WHERE session_id = ? AND id = ?", (owner, report_id))


def require_report(db, owner, report_id):
    report = find_report(db, owner, report_id)
    if not report:
        raise ApiError(404, "Report not found in this workspace.")
    if not MONTH_PATTERN.fullmatch(report["month"]):
        raise ApiError(500, "The saved reporting month could not be verified.")
    verify_totals(report)
    return report


def save_report(db, owner, month, totals, *, revision=0, currency="USD"):
    report_id = str(uuid4())
    db.execute(
        """INSERT INTO sales_reports (id, session_id, month, paid_count, revenue_cents, data_version, currency)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (report_id, owner, month, totals["paidCount"], totals["revenueCents"], revision, currency),
    )
    report = find_report(db, owner, report_id)
    if report != {"id": report_id, "month": month, "currency": currency, **totals}:
        raise ApiError(500, "The saved report did not match the calculated totals.")
    return report


def format_csv(report):
    dollars, cents = divmod(report["revenueCents"], 100)
    return f"month,successful_payments,revenue_{report['currency'].lower()}\r\n{report['month']},{report['paidCount']},{dollars}.{cents:02}\r\n"


def catalog_plans(db, owner=None):
    if owner is not None:
        return many(db, """
            SELECT id, name, monthly_price_cents AS priceCents, included_seats AS seats,
                   monthly_order_limit AS orderLimit, support
            FROM workspace_products WHERE session_id = ? ORDER BY monthly_price_cents, id
        """, (owner,))
    return current_app.extensions["read_cache"].fetch("catalog", 300, lambda: many(db, """
        SELECT id, name, monthly_price_cents AS priceCents, included_seats AS seats,
               monthly_order_limit AS orderLimit, support
        FROM products ORDER BY monthly_price_cents, id
    """))


def lookup_payment(db, reference, owner=None):
    if owner is not None:
        return one(db, """
            SELECT reference, occurred_on AS date, customer, amount_cents AS amountCents,
                   status, processor_code AS processorCode
            FROM workspace_payments WHERE session_id = ? AND reference = ?
        """, (owner, reference))
    return current_app.extensions["read_cache"].fetch(f"payment:{reference}", 60, lambda: one(db, """
        SELECT reference, occurred_on AS date, customer, amount_cents AS amountCents, status, processor_code AS processorCode
        FROM payments WHERE reference = ?
    """, (reference,)))


def monthly_insight(db, month, owner=None):
    finance = None
    if owner is not None:
        finance = one(db, """
            SELECT net_sales_cents AS netSalesCents, cost_of_goods_cents AS costOfGoodsCents,
                   operating_expenses_cents AS operatingExpensesCents
            FROM workspace_finances WHERE session_id = ? AND month = ?
        """, (owner, month))
    elif one(db, "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'retail_monthly_profit_loss'"):
        finance = one(db, """
            SELECT net_sales_cents AS netSalesCents, net_sales_cents - contribution_cents AS costOfGoodsCents,
                   operating_costs_cents AS operatingExpensesCents
            FROM retail_monthly_profit_loss WHERE month = ?
        """, (month,))
        if finance:
            finance["directCosts"] = True

    payments = None
    try:
        table, scope, params = payment_scope(db, owner, month)
        if owner is None and finance:
            table = "payments JOIN retail_payment_details USING (reference)"
        payments = one(db, f"""
            SELECT COUNT(*) AS attempts,
                   COUNT(*) FILTER (WHERE status = 'paid') AS paid,
                   COUNT(*) FILTER (WHERE status = 'declined') AS declined,
                   COUNT(*) FILTER (WHERE status = 'pending') AS pending,
                   COALESCE(SUM(amount_cents) FILTER (WHERE status = 'paid'), 0) AS grossRevenueCents
            FROM {table} WHERE {scope} occurred_on BETWEEN ? AND ?
        """, (*params, month + "-01", month + "-31"))
    except ApiError:
        if not finance:
            raise
    if finance:
        profit = finance["netSalesCents"] - finance["costOfGoodsCents"] - finance["operatingExpensesCents"]
        finance["netProfitCents"] = profit
        finance["marginPercent"] = round(100 * profit / finance["netSalesCents"], 1) if finance["netSalesCents"] > 0 else None
    return {"month": month, "payments": payments, "profitLoss": finance}


def write_audit(db, event, outcome, detail, report_id=None):
    stamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    db.execute("""
        INSERT INTO audit_events (session_id, role, action, outcome, detail, plan_id, report_id, occurred_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (event["owner"], event["role"], event["action"], outcome, detail, event.get("plan"), report_id, stamp))
