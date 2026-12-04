import json
import re
from functools import wraps
from hashlib import sha256
from uuid import uuid4

from flask import Blueprint, Response, current_app, jsonify, request
from werkzeug.exceptions import BadRequest

from .auth import require_session
from .database import database, is_busy_error, many, one, request_transaction
from .planner import ACTIONS, MONTH_PATTERN, ROLE_PERMISSIONS, interpret_goal, reporting_months, shortest_plan
from .records import (
    MAX_SAFE_INTEGER, PAYMENT_OUTCOMES, ApiError, calculate_totals, catalog_plans,
    format_csv, latest_report, lookup_payment, monthly_insight, report_library, require_report, save_report, search_payments, write_audit,
)

reports = Blueprint("reports", __name__)
ID_PATTERN = re.compile(r"[0-9a-f-]{36}")
TIMEOUT_MESSAGE = "Simulated export timeout. The report is saved. Retry to resume at the CSV export."
LABELS = {"payment": "Payment investigation", "comparison": "Plan comparison", "report": "Sales report"}


def require_permission(actor, permission, message):
    if permission not in ROLE_PERMISSIONS[actor["role"]]:
        raise ApiError(403, message)


def read_json():
    if request.mimetype != "application/json":
        raise ApiError(415, "Send application/json.")
    try:
        body = request.get_json()
    except BadRequest as error:
        raise ApiError(400, "Send a JSON object.") from error
    if not isinstance(body, dict):
        raise ApiError(400, "Send a JSON object.")
    return body


def audited(action, *, json_body=True, atomic=True):
    def decorate(handler):
        @wraps(handler)
        def invoke(**parameters):
            db = database()
            actor = require_session(db)
            event = {"owner": actor["id"], "role": actor["role"], "action": action}
            try:
                body = read_json() if json_body else {}
                if not atomic:
                    return handler(db, actor, event, body, **parameters)
                with request_transaction(db):
                    actor = require_session(db)
                    event["role"] = actor["role"]
                    return handler(db, actor, event, body, **parameters)
            except Exception as error:
                if is_busy_error(error):
                    raise
                try:
                    detail = error.detail if isinstance(error, ApiError) else "The report action failed on the server."
                    outcome = "denied" if isinstance(error, ApiError) and error.status == 403 else "failed"
                    with request_transaction(db):
                        write_audit(db, event, outcome, detail)
                except Exception:
                    current_app.logger.exception("Could not record audit event")
                raise
        return invoke
    return decorate


def prepared_csv(db, owner, report_id):
    prepared = one(db, """
        SELECT steps, next_step, source_report_id, export_csv FROM report_plans
        WHERE session_id = ? AND result_report_id = ?
        ORDER BY (source_report_id IS NULL) DESC, rowid DESC LIMIT 1
    """, (owner, report_id))
    if not prepared:
        return None
    if not prepared["source_report_id"]:
        steps = json.loads(prepared["steps"])
        if "export" in steps and prepared["next_step"] < len(steps):
            raise ApiError(409, "Resume the report workflow to finish preparing its CSV.")
    return prepared["export_csv"]


def run_step(db, actor, step, state, event):
    previous = event["action"]
    event["action"] = f"{state['kind']}.{step}"
    title, _, _, permission = ACTIONS[step]
    require_permission(actor, permission, "Your current role cannot run this action.")
    owner = actor["id"]
    month = state["month"]
    live_owner = owner if actor["revision"] else None

    if step == "calculate":
        state["totals"] = calculate_totals(db, month, live_owner)
    elif step == "save":
        state["report"] = save_report(db, owner, month, state["totals"],
                                      revision=actor["revision"], currency=actor["currency"])
    elif step == "export":
        report = require_report(db, owner, state["report"]["id"])
        if report["month"] != month:
            raise ApiError(500, "The export does not match the workflow month.")
        state["report"] = report
        state["csv"] = format_csv(report)
    elif step == "search_payments":
        state["output"] = {"search": search_payments(db, live_owner, state["inputs"], actor["currency"]),
                           "currency": actor["currency"]}
    elif step == "lookup":
        reference = state["inputs"]["reference"]
        payment = lookup_payment(db, reference, live_owner)
        if not payment:
            raise ApiError(404, f"Payment {reference} was not found. Check the reference and preview a new workflow.")
        if payment["reference"] != reference or type(payment["amountCents"]) is not int or not 0 < payment["amountCents"] <= MAX_SAFE_INTEGER:
            raise ApiError(500, "The payment could not be verified.")
        state["output"] = {"payment": payment}
    elif step == "explain":
        payment = state["output"]["payment"]
        outcome = PAYMENT_OUTCOMES.get(payment["processorCode"] or payment["status"])
        if not outcome and payment["status"] == "declined":
            outcome = ("The processor recorded a decline.",
                       "Check the provider dashboard for details before retrying.")
        elif not outcome:
            outcome = PAYMENT_OUTCOMES[payment["status"]]
        state["output"] = {"payment": payment, "explanation": outcome[0], "nextAction": outcome[1],
                           "currency": actor["currency"]}
    elif step == "compare":
        catalog = {plan["id"]: plan for plan in catalog_plans(db, live_owner)}
        products = [catalog.get(key) for key in state["inputs"]["productIds"]]
        if len(products) < 2 or not all(products):
            raise ApiError(409, "One or more selected plans are no longer available. Preview a new comparison.")
        state["output"] = {"products": products, "currency": actor["currency"]}
    elif step == "insight":
        state["output"] = {"insight": monthly_insight(db, month, live_owner), "currency": actor["currency"]}
    elif step == "compare_sales":
        months = [{"month": month, **calculate_totals(db, month, live_owner)} for month in state["inputs"]["months"]]
        earlier, later = months
        change = later["revenueCents"] - earlier["revenueCents"]
        baseline = earlier["revenueCents"]
        state["output"] = {
            "months": months, "revenueChangeCents": change, "currency": actor["currency"],
            "revenueChangePercent": round(change * 100 / baseline, 1) if baseline else None,
            "paymentChange": later["paidCount"] - earlier["paidCount"],
        }

    detail = f" for {month}" if month else ""
    write_audit(db, event, "verified", f"{title} completed{detail}.", (state.get("report") or {}).get("id"))
    event["action"] = previous


def describe_plan(plan, steps):
    description = {
        "id": plan["id"], "kind": plan["kind"], "month": plan["month"],
        "label": "Monthly insight" if "insight" in steps else
                 "Sales comparison" if "compare_sales" in steps else
                 "Payment search" if "search_payments" in steps else LABELS[plan["kind"]],
        "reusesReport": bool(plan["source_report_id"]), "includesExport": "export" in steps,
        "simulatesExportTimeout": plan["timeout_state"] == "armed",
        "steps": [ACTIONS[step][0] for step in steps],
    }
    if "search_payments" in steps:
        description["filters"] = json.loads(plan["input_json"])
        description["currency"] = plan.get("currency", "USD")
    return description


def paused_workflow(db, plan, steps=None):
    steps = steps if steps is not None else json.loads(plan["steps"])
    report_id = plan["result_report_id"] or plan["source_report_id"]
    return {
        "plan": describe_plan(plan, steps),
        "completedSteps": plan["next_step"],
        "nextStep": steps[plan["next_step"]],
        "report": require_report(db, plan["session_id"], report_id) if report_id else None,
        "message": TIMEOUT_MESSAGE if plan["timeout_state"] == "triggered" else "Workflow interrupted. Resume from the last verified action.",
    }


def result_for(state, steps):
    if state["kind"] != "report":
        return {"kind": state["kind"], "result": state["output"]}
    report = state["report"]
    return {"report": report, "exportUrl": f"/api/reports/{report['id']}.csv" if "export" in steps else None}


@reports.get("")
def workspace():
    db = database()
    actor = require_session(db)
    owner = actor["id"]
    revision = actor["revision"]
    body = {"role": actor["role"], "workspaceId": sha256(owner.encode()).hexdigest(),
            "account": {field: actor[field] for field in ("name", "company", "username")},
            "defaultMonth": reporting_months(bool(revision))[0], "customData": bool(revision),
            "report": latest_report(db, owner, revision=revision)}
    paused = one(db, """
        SELECT * FROM report_plans WHERE session_id = ? AND data_version = ?
          AND next_step < json_array_length(steps) AND (next_step > 0 OR timeout_state = 'triggered')
        ORDER BY rowid DESC LIMIT 1
    """, (owner, revision))
    if paused:
        body["retry"] = paused_workflow(db, paused)
    last = one(db, """
        SELECT p.kind, p.output_json FROM audit_events e LEFT JOIN report_plans p ON p.id = e.plan_id
        WHERE e.session_id = ? AND p.data_version = ? AND e.action IN ('report.save', 'workflow.run') AND e.outcome = 'verified'
        ORDER BY e.id DESC LIMIT 1
    """, (owner, revision))
    if last and last["output_json"]:
        body["lastResult"] = {"kind": last["kind"], "result": json.loads(last["output_json"])}
    return jsonify(body)


@reports.post("/plan")
@audited("workflow.preview")
def preview(db, actor, event, body):
    goal = body.get("goal")
    month, answer = body.get("month", ""), body.get("answer", "")
    if not isinstance(goal, str) or not goal.strip() or len(goal) > 300:
        raise ApiError(400, "Enter a goal of up to 300 characters.")
    if not isinstance(month, str) or (month and not MONTH_PATTERN.fullmatch(month)):
        raise ApiError(400, "Choose a valid reporting month.")
    if not isinstance(answer, str) or len(answer) > 120:
        raise ApiError(400, "Enter a clarification answer of up to 120 characters.")

    owner = actor["id"]
    revision = actor["revision"]
    live_owner = owner if revision else None

    def recent_references():
        return [row["reference"] for row in many(db, """
            SELECT reference FROM workspace_payments WHERE session_id = ?
            ORDER BY occurred_on DESC, reference LIMIT 2
        """, (owner,))]

    intent = interpret_goal(goal, month, answer, lambda: catalog_plans(db, live_owner),
                            live=bool(revision), payment_examples=recent_references)
    if "question" in intent or "unsupported" in intent:
        return jsonify(intent)
    if intent["target"] == "csv":
        require_permission(actor, "reports:export", "CSV export requires the Operator demo role. You can ask for a report without export.")
    existing = latest_report(db, owner, intent.get("month", ""), revision=revision) if intent.get("may_reuse") else None
    if intent.get("saved_only") and not existing:
        raise ApiError(409, "There is no saved report for that request. Ask to generate a report and export it.")
    if existing:
        prepared_csv(db, actor["id"], existing["id"])
    facts = intent.get("facts") or (["period", "report"] if existing else ["period"])
    steps = shortest_plan(facts, intent["target"], ROLE_PERMISSIONS[actor["role"]])
    if not steps:
        raise ApiError(403, "This role cannot run the requested workflow.")

    plan = {
        "id": str(uuid4()), "kind": intent["kind"], "month": existing["month"] if existing else intent.get("month", ""),
        "source_report_id": existing["id"] if existing else None,
        "input_json": json.dumps(intent["inputs"]) if "inputs" in intent else None,
        "currency": actor["currency"],
        "timeout_state": "armed" if body.get("simulateTimeout") is True and "export" in steps else "off",
    }
    db.execute("""
        INSERT INTO report_plans (id, session_id, month, steps, source_report_id, timeout_state, kind, input_json, data_version)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (plan["id"], actor["id"], plan["month"], json.dumps(steps), plan["source_report_id"],
          plan["timeout_state"], plan["kind"], plan["input_json"], revision))
    event["plan"] = plan["id"]
    preview = describe_plan(plan, steps)
    label = plan["month"] or preview["label"].lower()
    write_audit(db, event, "verified", f"Planned {len(steps)} permitted actions for {label}.")
    return jsonify(plan=preview)


@reports.post("/plan/run")
@audited("workflow.run", atomic=False)
def execute(db, _actor, event, body):
    plan_id = body.get("id")
    if not isinstance(plan_id, str) or not ID_PATTERN.fullmatch(plan_id):
        raise ApiError(400, "Review a workflow before running it.")
    while True:
        with request_transaction(db):
            actor = require_session(db)
            event["role"] = actor["role"]
            plan = one(db, "SELECT * FROM report_plans WHERE id = ? AND session_id = ?", (plan_id, actor["id"]))
            if not plan:
                raise ApiError(404, "Workflow not found in this workspace. Preview a new workflow.")
            if actor["revision"] != plan["data_version"]:
                raise ApiError(409, "The workspace data has changed. Preview a new workflow.")
            event["plan"] = plan_id
            steps = json.loads(plan["steps"])
            for step in steps:
                require_permission(actor, ACTIONS[step][3], "Your current role cannot run this workflow. Preview a new workflow.")
            report_id = plan["result_report_id"] or plan["source_report_id"]
            report = require_report(db, actor["id"], report_id) if report_id else None
            if report and report["month"] != plan["month"]:
                raise ApiError(500, "The saved report does not match the workflow month.")

            state = {
                "kind": plan["kind"], "month": plan["month"], "report": report, "csv": plan["export_csv"],
                "totals": json.loads(plan["calculated_totals"]) if plan["calculated_totals"] else None,
                "inputs": json.loads(plan["input_json"]) if plan["input_json"] else None,
                "output": json.loads(plan["output_json"]) if plan["output_json"] else None,
            }
            if plan["next_step"] == len(steps):
                write_audit(db, event, "verified", "Returned the previously verified workflow result.", report_id)
                return jsonify(result_for(state, steps))

            step = steps[plan["next_step"]]
            if step == "export" and plan["timeout_state"] == "armed":
                db.execute("UPDATE report_plans SET timeout_state = 'triggered' WHERE id = ?", (plan_id,))
                write_audit(db, {**event, "action": "report.export"}, "failed", TIMEOUT_MESSAGE, report_id)
                plan["timeout_state"] = "triggered"
                return jsonify(retry=paused_workflow(db, plan, steps))
            if step == "export" and plan["timeout_state"] == "triggered" and body.get("retry") is not True:
                return jsonify(retry=paused_workflow(db, plan, steps))

            run_step(db, actor, step, state, event)
            cursor = plan["next_step"] + 1
            saved_id = (state["report"] or {}).get("id")
            db.execute("""
                UPDATE report_plans SET next_step = ?, calculated_totals = ?, result_report_id = ?, export_csv = ?, output_json = ?
                WHERE id = ?
            """, (cursor, json.dumps(state["totals"]) if state["totals"] else None, saved_id, state["csv"],
                  json.dumps(state["output"]) if state["output"] else None, plan_id))
            if cursor == len(steps):
                write_audit(db, event, "verified", "Workflow completed.", saved_id)
                return jsonify(result_for(state, steps))


@reports.post("")
@audited("report.generate")
def generate(db, actor, event, body):
    state = {"kind": "report", "month": body.get("month")}
    run_step(db, actor, "calculate", state, event)
    run_step(db, actor, "save", state, event)
    return jsonify(report=state["report"]), 201


@reports.patch("/session")
@audited("role.change")
def change_role(db, actor, event, body):
    if actor["revision"]:
        raise ApiError(403, "Role switching is available in demo workspaces.")
    role = body.get("role")
    if not isinstance(role, str) or role not in ROLE_PERMISSIONS:
        raise ApiError(400, "Choose a valid demo role.")
    db.execute("UPDATE demo_sessions SET role = ? WHERE id = ?", (role, actor["id"]))
    write_audit(db, event, "verified", f"Changed the active demo role to {role}.")
    return jsonify(role=role)


@reports.get("/library")
def library():
    db = database()
    actor = require_session(db)
    require_permission(actor, "reports:read", "Your role cannot view saved reports.")
    month = request.args.get("month", "")
    before = request.args.get("before", "")
    if month and not MONTH_PATTERN.fullmatch(month):
        raise ApiError(400, "Choose a valid reporting month.")
    if before and not ID_PATTERN.fullmatch(before):
        raise ApiError(400, "The saved reports page is invalid.")
    entries, next_cursor = report_library(db, actor["id"], month, before, revision=actor["revision"])
    return jsonify(reports=entries, next=next_cursor)


@reports.get("/audit")
def audit():
    db = database()
    actor = require_session(db)
    return jsonify(events=many(db, """
        SELECT id, role, action, outcome, detail, plan_id AS planId, report_id AS reportId, occurred_at AS occurredAt
        FROM audit_events WHERE session_id = ? ORDER BY id DESC LIMIT 100
    """, (actor["id"],)))


@reports.get("/<uuid:report_id>.csv")
@audited("report.download", json_body=False)
def download(db, actor, event, _body, report_id):
    require_permission(actor, "reports:export", "CSV export requires the Operator demo role.")
    report = require_report(db, actor["id"], str(report_id))
    saved = prepared_csv(db, actor["id"], report["id"])
    csv = format_csv(report)
    if saved is not None and saved != csv:
        raise ApiError(500, "The prepared CSV does not match the saved report.")
    write_audit(db, event, "verified", f"Served the CSV for {report['month']}.", report["id"])
    return Response(csv if saved is None else saved, mimetype="text/csv", headers={
        "Content-Disposition": f"attachment; filename=\"sales-{report['month']}.csv\"",
    })
