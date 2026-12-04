import re
from calendar import monthrange
from collections import deque
from datetime import date, timedelta
from decimal import Decimal

DEFAULT_MONTH = "2026-11"
CURRENT_MONTH = "2026-12"
MONTH_PATTERN = re.compile(r"[1-9][0-9]{3}-(0[1-9]|1[0-2])")
PAYMENT_REFERENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,119}")
PROVIDER_REFERENCE = re.compile(
    r"\b(?:ch|pay)_[A-Za-z0-9]+\b|\b(?=[A-Z0-9]{17,19}\b)(?=[A-Z0-9]*[0-9])[A-Z0-9]+\b"
)
READ_PERMISSIONS = {"reports:read", "payments:read", "products:read"}
ROLE_PERMISSIONS = {
    "operator": {"reports:write", "reports:export"} | READ_PERMISSIONS,
    "analyst": {"reports:write"} | READ_PERMISSIONS,
}
# Each action specifies its label, prerequisites, result, and permission.
ACTIONS = {
    "calculate": ("Calculate sales totals", {"period"}, "totals", "reports:write"),
    "save": ("Save the report", {"totals"}, "report", "reports:write"),
    "export": ("Prepare the CSV download", {"report"}, "csv", "reports:export"),
    "search_payments": ("Search payment records and calculate totals", {"paymentFilters"}, "paymentSearch", "payments:read"),
    "lookup": ("Look up the payment", {"reference"}, "payment", "payments:read"),
    "explain": ("Explain the payment outcome", {"payment"}, "diagnosis", "payments:read"),
    "compare": ("Compare catalog plans", {"productSelection"}, "comparison", "products:read"),
    "insight": ("Calculate monthly insights", {"insightPeriod"}, "insight", "reports:read"),
    "compare_sales": ("Compare verified monthly sales", {"salesPeriods"}, "salesComparison", "reports:read"),
}
UNSUPPORTED = "Try asking for sales, profit, payment records, or a comparison of plans."
REPORT = re.compile(
    r"\b(?:reports?|sales|revenues?|gross receipts|turnover|"
    r"(?:money|cash) (?:came in|did .{1,30} (?:make|collect|earn))|"
    r"how much (?:did|have|has) .{1,35} (?:make|made|earn|earned|collect|collected|sell|sold)|"
    r"(?:money|cash|amount) collected)\b"
)
FINANCIAL = re.compile(
    r"\b(?:insights?|p\s*&\s*l|pnl|profit(?:s|able)?|expenses?|margin|net (?:sales|revenue)|loss(?:es)?|"
    r"business performance|how did (?:we|i|my business) do)\b"
)
PAYMENT_WORD = re.compile(r"\b(?:payments?|transactions?|charges?)\b")
COMPARE = re.compile(r"\b(?:compar\w*|versus|vs|difference|side.by.side|which (?:month|plan)|stack up|changed?|higher|cheaper|costs? less)\b")
MONTH_NAMES = "january february march april may june july august september october november december".split()
MONTH_NUMBERS = {name: number for number, name in enumerate(MONTH_NAMES, 1)}
MONTH_NUMBERS.update({name[:3]: number for number, name in enumerate(MONTH_NAMES, 1)})
MONTH_NUMBERS["sept"] = 9
AMOUNT_FILTER = re.compile(
    r"\b(over|above|more than|greater than|under|below|less than|at least|at most)\s+"
    r"(USD|INR|EUR|GBP|[$\u20b9\u20ac\u00a3])?\s*([0-9][0-9,]{0,11}(?:\.[0-9]{1,2})?)(?![0-9]|[.,][0-9])",
    re.IGNORECASE,
)
PAYMENT_LIST_LIMIT = 12
PAYMENT_PREVIEW_ORDER = re.compile(r"\b(?:(top|latest|last|recent)\s+([0-9]{1,3})\s+(?:paid\s+|failed\s+|pending\s+)?(?:payments?|transactions?|charges?)|(largest|highest)\s+(?:payments?|transactions?|charges?))\b")
AMOUNT_CONDITIONS = {
    "over": "gt", "above": "gt", "more than": "gt", "greater than": "gt",
    "under": "lt", "below": "lt", "less than": "lt", "at least": "gte", "at most": "lte",
}
NAMED_MONTH = re.compile(r"\b(" + "|".join(MONTH_NUMBERS) + r")\.?(?:[\s,]+([1-9][0-9]{3})\b)?(?!\w)")
ISO_DAY = re.compile(r"\b[1-9][0-9]{3}-[0-9]{2}-[0-9]{2}\b")
NON_MONTH_PERIOD = re.compile(r"\b(?:quarters?|years?|weeks?|days?|today|yesterday|date range)\b")
STATUS_WORDS = {
    "declined": re.compile(r"\b(?:fail(?:ed|ures?)?|declin(?:e[ds]?|ing)|reject(?:ed|ion)?)\b"),
    "pending": re.compile(r"\b(?:pending|processing|awaiting|unsettled|in progress)\b"),
    "paid": re.compile(r"\b(?:paid|successful|succeeded|completed|captured|settled)\b"),
    "refunded": re.compile(r"\b(?:refunds?|refunded|reversals?|reversed)\b"),
}
ALL_PLANS = re.compile(r"\ball\s+(?:(?:three|3)\s+)?(?:product\s+)?(?:plans|products)\b")
COMPARE_WORDS = re.compile(
    r"\b(?:i|we|want|need|would|like|can|could|you|please|to|show|me|a|the|these|those|compare|comparison|"
    r"of|between|against|with|vs|versus|and|or|for|on|in|is|are|which|better|plans?|products?|one|two|"
    r"three|2|3|side|by|prices?|pricing|costs?|seats?|orders?|limits?|support|features|differences?|monthly|"
    r"how|do|does|differ|what|s|cheaper|higher|less|more|stack|up|each|other)\b"
)


def requests_csv(text):
    export_request = re.sub(r"\b(?:without|no|skip|do not|don't)\s+(?:an?\s+)?(?:export|download|csv)\b", "", text)
    return bool(re.search(r"\b(?:export|download|csv)\b", export_request))


def reporting_months(live):
    if not live:
        return DEFAULT_MONTH, CURRENT_MONTH
    this_month = date.today().replace(day=1)
    return (this_month - timedelta(days=1)).strftime("%Y-%m"), this_month.strftime("%Y-%m")


def month_choices(periods):
    return [{"label": label, "value": value} for label, value in zip(("Last month", "This month"), periods)]


def interpret_months(text, periods=(DEFAULT_MONTH, CURRENT_MONTH)):
    dates = {f"{year}-{int(month):02}" for year, month in re.findall(r"\b([1-9][0-9]{3})-([0-9]{1,2})(?![0-9-])", text)}
    named = [(match[1], match[2]) for match in NAMED_MONTH.finditer(text)
             if match[1] != "may" or match[2] or re.search(r"\b(?:in|for|during|and|to|from)\s+$", text[:match.start()])]
    explicit_years = {year for _, year in named if year}
    year_hint = next(iter(explicit_years)) if len(explicit_years) == 1 else periods[1][:4]
    dates.update(f"{year or year_hint}-{MONTH_NUMBERS[name]:02}" for name, year in named)
    if re.search(r"\b(?:last|previous) month\b", text):
        dates.add(periods[0])
    if re.search(r"\b(?:this|current) month\b", text):
        dates.add(periods[1])
    return dates


def sales_comparison(text, answer, periods):
    if requests_csv(text):
        return {"unsupported": "Sales comparisons appear in the workspace. Ask for a monthly sales report to download a CSV."}
    supplied = interpret_months(answer.lower(), periods)
    months = supplied if len(supplied) >= 2 else interpret_months(text, periods) | supplied
    requested = answer.lower() or text
    specific_days = NON_MONTH_PERIOD.search(requested) or ISO_DAY.search(requested)
    if specific_days or len(months) != 2 or any(not MONTH_PATTERN.fullmatch(month) for month in months):
        return {"question": "Which two months should I compare?", "field": "sales_months",
                "examples": ["Last month and this month", f"{periods[0]} and {periods[1]}"]}
    return {"kind": "comparison", "target": "salesComparison", "facts": ["salesPeriods"],
            "inputs": {"months": sorted(months)}}


def report_intent(text, answer, periods):
    wants_csv = requests_csv(text)
    leave_unsaved = bool(re.search(
        r"\b(?:(?:do not|don't|never)\s+(?:generate|create|prepare|build|make|save)|without\s+(?:generating|creating|saving))\b",
        text,
    ))
    if leave_unsaved and not wants_csv:
        return {"unsupported": "Try “Export my latest saved report” to use an existing report."}
    fresh = not leave_unsaved and bool(re.search(r"\b(?:prepare|generate|create|build|make|run|new|fresh|recalculate)\b", text))
    saved_only = wants_csv and (leave_unsaved or (not fresh and bool(re.search(r"\b(?:saved|existing|latest)\b", text))))
    dates = interpret_months(text, periods)
    spans_periods = NON_MONTH_PERIOD.search(text) or ISO_DAY.search(text)
    month = answer or (next(iter(dates)) if len(dates) == 1 and not spans_periods else "")
    latest = saved_only and not month and not dates and not spans_periods and re.search(r"\blatest\b", text)
    if not latest and not MONTH_PATTERN.fullmatch(month):
        return {
            "question": "Which single month should the sales report cover?",
            "field": "month",
            "choices": month_choices(periods),
        }
    return {"kind": "report", "month": month, "target": "csv" if wants_csv else "report",
            "may_reuse": wants_csv and not fresh, "saved_only": saved_only}


def select_plans(text, catalog):
    text = text.lower()
    remainder = ALL_PLANS.sub(" ", text)
    selects_all = text != remainder
    ids = set()
    for plan in sorted(catalog, key=lambda item: -len(item["name"])):
        remainder, matches = re.subn(r"(?<!\w)" + re.escape(plan["name"].lower()) + r"(?!\w)", " ", remainder)
        if matches:
            ids.add(plan["id"])
    if selects_all:
        ids = {plan["id"] for plan in catalog}
    return ids, any(character.isalnum() for character in COMPARE_WORDS.sub(" ", remainder))


def payment_reference(goal, answer, live):
    if answer and PAYMENT_REFERENCE.fullmatch(answer):
        return {answer if live else answer.upper()}
    if live:
        references = set(PROVIDER_REFERENCE.findall(goal))
        references.update(re.findall(r"\bPAY-[0-9]{1,14}\b", goal, flags=re.IGNORECASE))
        for token in re.findall(r"\b(?:payment|transaction|charge|reference)\s+(?:id\s+)?[#]?([A-Za-z0-9][A-Za-z0-9_.:-]{0,119})", goal, re.IGNORECASE):
            token = token.rstrip(".:")
            if re.search(r"\d", token) and not re.fullmatch(r"\d{4}(?:-\d{1,2}(?:-\d{2})?)?", token):
                references.add(token)
        return references
    return set(re.findall(r"\bPAY-[0-9]{1,14}\b", goal.upper()))


def comparison_intent(text, answer, catalog, live):
    requested, unknown = select_plans(text, catalog)
    supplied, answer_unknown = select_plans(answer, catalog)
    selected = supplied if len(supplied) >= 2 else requested | supplied
    unresolved = answer_unknown or (unknown and len(supplied) < 2)
    required = 3 if re.search(r"\b(?:three|3)\b", text) else 2
    if unresolved or len(selected) < required:
        if len(catalog) < 2 and live:
            return {"unsupported": "Import at least two product plans from Setup to compare them."}
        return {"question": "Which plans should I compare?", "field": "plans",
                "examples": [", ".join(plan["name"] for plan in catalog)]}
    ids = [plan["id"] for plan in catalog if plan["id"] in selected]
    return {"kind": "comparison", "target": "comparison", "facts": ["productSelection"], "inputs": {"productIds": ids}}


def search_dates(text, periods, live):
    today = date.today() if live else date.fromisoformat(CURRENT_MONTH + "-01")
    if re.search(r"\b(?:before|after|since|until)\s+(?:[1-9][0-9]{3}|last|this|today|yesterday|" +
                 "|".join(MONTH_NUMBERS) + r")\b", text) and not re.search(r"\b(?:between|from)\b", text):
        raise ValueError("Enter both ends of the requested date range.")
    days = [date.fromisoformat(value) for value in ISO_DAY.findall(text)]
    connects_dates = re.search(r"\b(?:to|through|until|between)\b", text)
    if days:
        if len(days) > 2 or (len(days) == 2 and (not connects_dates or days[0] > days[1])):
            raise ValueError("Enter a date range such as 2026-10-01 to 2026-11-30.")
        return days[0], days[-1]
    if re.search(r"\btoday\b", text):
        return today, today
    if re.search(r"\byesterday\b", text):
        yesterday = today - timedelta(days=1)
        return yesterday, yesterday
    relative_days = re.search(r"\b(?:last|past)\s+([0-9]{1,3})\s+days\b", text)
    if relative_days:
        days_back = int(relative_days[1])
        if days_back < 1:
            raise ValueError("Enter a positive number of days.")
        return today - timedelta(days=days_back - 1), today

    months = sorted(interpret_months(text, periods))
    if months:
        if len(months) > 2 or (len(months) == 2 and not connects_dates):
            raise ValueError("Enter one month or a range such as October to November 2026.")
        start = date.fromisoformat(months[0] + "-01")
        end = date.fromisoformat(months[-1] + "-01")
        return start, end.replace(day=monthrange(end.year, end.month)[1])
    year = re.search(r"\b(?:in|during|for|year)\s+([1-9][0-9]{3})\b", text)
    if not year:
        year = re.search(r"\b([1-9][0-9]{3})\s+(?:sales|payments|revenue|transactions)\b", text)
    relative_year = re.search(r"\b(this|last|previous) year\b", text)
    if year or relative_year:
        selected = int(year[1]) if year else today.year - (relative_year[1] != "this")
        return date(selected, 1, 1), date(selected, 12, 31)
    if NON_MONTH_PERIOD.search(text):
        raise ValueError("Use a month, an exact date range, or a period such as the last 7 days.")
    return None, None


def search_customer(goal):
    quoted = re.search(r'\b(?:customer|for|from|by)\s+["]([^"]+)["]', goal, re.IGNORECASE)
    if quoted:
        return quoted[1].strip()
    match = re.search(r"\b(?:for (?:the )?customer|customer(?: name)?|for)\s+(.+)", goal, re.IGNORECASE)
    if not match:
        return ""
    phrase = AMOUNT_FILTER.split(match[1], maxsplit=1)[0]
    name = re.split(r"\s+(?:on|in|during|between|last|this|from|since|today|yesterday|starting)\b",
                    phrase, maxsplit=1, flags=re.IGNORECASE)[0].strip(" .?!,")
    if (name.lower().startswith(("last ", "this ", "the ", "past ", "previous ", "today", "yesterday"))
            or NAMED_MONTH.search(name.lower()) or re.match(r"^[1-9][0-9]{3}\b", name)):
        return ""
    return name


def payment_search_intent(goal, text, periods, live, statuses):
    if requests_csv(text):
        return {"unsupported": "To download a CSV, ask for a monthly sales report. To search payments, remove the export request."}
    try:
        start, end = search_dates(text, periods, live)
    except (ValueError, OverflowError):
        return {"unsupported": "Enter a valid date, one month, or a date range such as 2026-10-01 to 2026-11-30."}
    amounts = []
    symbols = {"$": "USD", "\u20b9": "INR", "\u20ac": "EUR", "\u00a3": "GBP"}
    for match in AMOUNT_FILTER.finditer(text):
        operator, currency, value = match.groups()
        currency = symbols.get(currency, (currency or "").upper())
        amounts.append({"operator": AMOUNT_CONDITIONS[operator], "currency": currency,
                        "cents": int(Decimal(value.replace(",", "")) * 100)})
    order = PAYMENT_PREVIEW_ORDER.search(text)
    largest = bool(order and (order[1] == "top" or order[3]))
    requested = int(order[2]) if order and order[2] else PAYMENT_LIST_LIMIT
    if requested < 1:
        return {"unsupported": "Enter a positive number of payments to display."}
    filters = {
        "start": start.isoformat() if start else None, "end": end.isoformat() if end else None,
        "statuses": statuses, "customer": search_customer(goal), "amounts": amounts,
        "order": "amount" if largest else "date", "limit": min(requested, PAYMENT_LIST_LIMIT),
    }
    return {"kind": "payment", "target": "paymentSearch", "facts": ["paymentFilters"], "inputs": filters}


def interpret_goal(goal, month, answer, catalog, *, live=False, payment_examples=None):
    periods = reporting_months(live)
    text = " ".join(goal.lower().replace("\u2019", "'").split())
    if (re.search(r"\b(?:delete|remove|update|edit|cancel|send|email|schedule)\b", text)
            or re.search(r"(?:^|\b(?:please|to|you|and|then)\s+)refund\b", text)):
        return {"unsupported": UNSUPPORTED}

    money = REPORT.search(text)
    financial = FINANCIAL.search(text)
    compares = COMPARE.search(text)
    mentions_payment = PAYMENT_WORD.search(text)
    references = payment_reference(goal, answer if mentions_payment else "", live)
    statuses = [status for status, pattern in STATUS_WORDS.items() if pattern.search(text)]
    many_payments = re.search(r"\b(?:payments|transactions|charges|how many|count|list|history)\b", text) or PAYMENT_PREVIEW_ORDER.search(text)

    if financial:
        dates = interpret_months(text, periods)
        period = month or (next(iter(dates)) if len(dates) == 1 and not ISO_DAY.search(text) else "")
        if not MONTH_PATTERN.fullmatch(period):
            return {"question": "Which month should the insight cover?", "field": "month",
                    "choices": month_choices(periods)}
        return {"kind": "comparison", "target": "insight", "facts": ["insightPeriod"], "month": period}

    if compares:
        if money and not re.search(r"\b(?:plans?|products?)\b", text):
            return sales_comparison(text, answer, periods)
        if not mentions_payment and not references:
            return comparison_intent(text, answer, catalog(), live)

    if references or (mentions_payment and not (money or many_payments)):
        if len(references) != 1:
            return {"question": "Which payment should I investigate?", "field": "reference",
                    "examples": (payment_examples() if payment_examples else []) if live else ["PAY-1042", "PAY-1086"]}
        return {"kind": "payment", "target": "diagnosis", "facts": ["reference"],
                "inputs": {"reference": next(iter(references))}}

    if money:
        months = interpret_months(text, periods)
        range_months = len(months) == 2 and re.search(r"\b(?:between|to|through)\b", text)
        explicit_year = not months and re.search(
            r"\b(?:in|during|for)\s+[1-9][0-9]{3}\b(?!-)|\b[1-9][0-9]{3}\s+(?:sales|revenue)\b", text,
        )
        expanded_period = range_months or ISO_DAY.search(text) or NON_MONTH_PERIOD.search(text) or explicit_year
        if ((expanded_period or AMOUNT_FILTER.search(text)) and not month and not requests_csv(text)
                and not re.search(r"\b(?:don't|do not|never|without)\b", text)):
            return payment_search_intent(goal, text, periods, live, statuses or ["paid"])
        if not (mentions_payment and statuses and statuses != ["paid"]):
            return report_intent(text, month, periods)

    if mentions_payment or (statuses and many_payments) or re.search(r"\brefunds\b", text):
        return payment_search_intent(goal, text, periods, live, statuses)
    return {"unsupported": UNSUPPORTED}


def shortest_plan(starting_facts, target, permissions):
    initial = frozenset(starting_facts)
    queue = deque([(initial, [])])
    seen = {initial}
    while queue:
        facts, steps = queue.popleft()
        if target in facts:
            return steps
        for name, (_, needs, gives, permission) in ACTIONS.items():
            if permission in permissions and gives not in facts and needs <= facts:
                next_facts = facts | {gives}
                if next_facts not in seen:
                    seen.add(next_facts)
                    queue.append((next_facts, [*steps, name]))
    return None
