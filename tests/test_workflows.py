import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from unittest.mock import Mock, patch

from redis.exceptions import ConnectionError

from tests.auth_helpers import sign_up
from src.app import create_app
from src.auth import SESSION_COOKIE
from src.cache import ReadCache
from src.database import connect
from src.planner import ROLE_PERMISSIONS, interpret_goal, shortest_plan
from src.schema import MIGRATIONS

CSV = b"month,successful_payments,revenue_usd\r\n2026-11,4,459.00\r\n"
BASE = "/api/reports"
GOAL = "Prepare last month’s sales report and export it."


def wait_for(predicate):
    deadline = monotonic() + 3
    while not predicate():
        if monotonic() >= deadline:
            raise AssertionError("Timed out waiting for Redis.")
        sleep(0.02)


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "workspace.sqlite"
        self.app = create_app({"DATABASE": self.path, "REDIS_URL": "", "TESTING": True})
        self.client = self.app.test_client()
        registration = sign_up(self.client)
        self.cookie = self.client.get_cookie(SESSION_COOKIE).value
        self.assertIn("HttpOnly", registration.headers["Set-Cookie"])
        self.assertIn("SameSite=Strict", registration.headers["Set-Cookie"])
        self.assertNotEqual(self.client.get(BASE).json["workspaceId"], self.cookie)

    def preview(self, goal=GOAL, client=None, **kwargs):
        return (client or self.client).post(BASE + "/plan", json={"goal": goal, **kwargs})

    def run_plan(self, plan_id, client=None, **kwargs):
        return (client or self.client).post(BASE + "/plan/run", json={"id": plan_id, **kwargs})

    def reports_count(self):
        db = connect(self.path)
        try:
            return db.execute("SELECT count(*) FROM sales_reports").fetchone()[0]
        finally:
            db.close()

    def client_for(self, app):
        client = app.test_client()
        client.set_cookie(SESSION_COOKIE, self.cookie)
        return client

    def test_workflow_and_permissions(self):
        self.assertEqual(self.client.get("/api/health").json, {"status": "ready", "database": "connected", "cache": "disabled"})
        self.assertEqual(self.preview("Generate the sales report").json["field"], "month")
        plan = self.preview().json["plan"]
        self.assertEqual(len(plan["steps"]), 3)
        self.assertEqual(self.reports_count(), 0)
        self.client.patch(BASE + "/session", json={"role": "analyst"})
        self.assertEqual(self.preview().status_code, 403)
        self.assertEqual(self.run_plan(plan["id"]).status_code, 403)
        self.assertEqual(len(self.preview("Prepare this report using last month's data.").json["plan"]["steps"]), 2)
        self.client.patch(BASE + "/session", json={"role": "operator"})
        result = self.run_plan(plan["id"]).json
        self.assertEqual(result["report"]["revenueCents"], 45900)
        self.assertEqual(result["report"]["paidCount"], 4)
        self.assertEqual(self.client.get(result["exportUrl"]).data, CSV)
        self.assertEqual(self.preview("Export my latest saved report").json["plan"]["steps"], ["Prepare the CSV download"])
        other = self.app.test_client()
        sign_up(other, "otheruser")
        self.assertEqual(other.get(result["exportUrl"]).status_code, 404)
        self.assertEqual(other.post(BASE + "/plan/run", json={"id": plan["id"]}).status_code, 404)
        events = self.client.get(BASE + "/audit").json["events"]
        self.assertTrue(any(event["outcome"] == "denied" and event["role"] == "analyst" for event in events))
        self.assertTrue(all(event["occurredAt"].endswith("Z") for event in events))
        self.assertEqual(self.client.get("/api/reports/audit").headers["Cache-Control"], "no-store")

    def test_read_only_goals_and_unknown_inputs(self):
        self.assertEqual(self.preview("Find why this payment failed.").json["field"], "reference")
        lookup = self.preview("Find why this payment failed.", answer="PAY-1042").json["plan"]
        payment = self.run_plan(lookup["id"]).json["result"]
        self.assertEqual(payment["payment"]["amountCents"], 12900)
        self.assertIn("available balance was too low", payment["explanation"])
        unknown = self.preview("Investigate PAY-9999").json["plan"]
        self.assertEqual(self.run_plan(unknown["id"]).status_code, 404)
        self.assertEqual(self.preview("Compare Starter, Growth and Enterprise").json["field"], "plans")
        choice = self.preview("I need to compare these three products.", answer="Starter, Growth, Scale").json["plan"]
        result = self.run_plan(choice["id"]).json
        self.assertEqual([p["priceCents"] for p in result["result"]["products"]], [1900, 4900, 9900])
        self.assertEqual(self.client.get(BASE).json["lastResult"], result)
        self.assertEqual(self.reports_count(), 0)

    def test_sales_comparison_clarifies_and_reads_actual_monthly_totals(self):
        self.client.patch(BASE + "/session", json={"role": "analyst"})
        goal = "Compare sales month to month."
        self.assertEqual(self.preview(goal).json["field"], "sales_months")
        preview = self.preview(goal, answer="October 2026 and November 2026").json["plan"]
        self.assertEqual(preview["label"], "Sales comparison")
        self.assertEqual(preview["steps"], ["Compare verified monthly sales"])
        result = self.run_plan(preview["id"]).json["result"]
        self.assertEqual(result["months"], [
            {"month": "2026-10", "paidCount": 1, "revenueCents": 6000},
            {"month": "2026-11", "paidCount": 4, "revenueCents": 45900},
        ])
        self.assertEqual((result["revenueChangeCents"], result["revenueChangePercent"], result["paymentChange"]),
                         (39900, 665.0, 3))
        self.assertEqual(self.reports_count(), 0)
        no_baseline = self.preview("Compare sales in 2026-09 and 2026-10").json["plan"]
        self.assertIsNone(self.run_plan(no_baseline["id"]).json["result"]["revenueChangePercent"])

    def test_report_library_filters_paginates_and_keeps_sessions_separate(self):
        self.assertEqual(self.app.test_client().get(BASE + "/library").status_code, 401)
        october = self.client.post(BASE, json={"month": "2026-10"}).json["report"]
        for _ in range(21):
            self.assertEqual(self.client.post(BASE, json={"month": "2026-11"}).status_code, 201)
        plan = self.preview(simulateTimeout=True).json["plan"]
        paused = self.run_plan(plan["id"]).json["retry"]["report"]
        library = self.client.get(BASE + "/library").json
        self.assertEqual(len(library["reports"]), 20)
        self.assertEqual(library["reports"][0]["id"], paused["id"])
        self.assertTrue(library["reports"][0]["exportPending"])
        page = self.client.get(BASE + "/library", query_string={"before": library["next"]}).json
        self.assertEqual(len(page["reports"]), 3)
        self.assertEqual(page["reports"][-1]["id"], october["id"])
        self.assertIsNone(page["next"])
        self.client.patch(BASE + "/session", json={"role": "analyst"})
        filtered = self.client.get(BASE + "/library", query_string={"month": "2026-10"}).json["reports"]
        self.assertEqual([report["id"] for report in filtered], [october["id"]])
        self.assertTrue(filtered[0]["savedAt"])
        self.assertEqual(self.client.get(BASE + f"/{october['id']}.csv").status_code, 403)
        other = self.app.test_client()
        sign_up(other, "otheruser")
        self.assertEqual(other.get(BASE + "/library").json["reports"], [])
        self.assertEqual(other.get(BASE + "/library", query_string={"before": library["next"]}).status_code, 404)
        self.assertEqual(self.client.get(BASE + "/library?month=2026-13").status_code, 400)

    def test_checkpoint_and_idempotent_concurrent_retry(self):
        plan = self.preview(simulateTimeout=True).json["plan"]
        paused = self.run_plan(plan["id"]).json["retry"]
        self.assertEqual(paused["completedSteps"], 2)
        self.assertEqual(paused["nextStep"], "export")
        self.assertEqual(self.client.get(BASE + f"/{paused['report']['id']}.csv").status_code, 409)
        after_restart = create_app({"DATABASE": self.path, "REDIS_URL": "", "TESTING": True})
        self.assertEqual(self.client_for(after_restart).get(BASE).json["retry"], paused)
        with ThreadPoolExecutor(max_workers=2) as pool:
            def retry(_index):
                return self.run_plan(plan["id"], self.client_for(after_restart), retry=True).json
            results = list(pool.map(retry, range(2)))
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0]["report"], paused["report"])
        self.assertEqual(self.reports_count(), 1)
        self.assertEqual(self.client_for(after_restart).get(results[0]["exportUrl"]).data, CSV)

    def test_mismatched_save_rolls_back_and_is_audited(self):
        db = connect(self.path)
        try:
            db.executescript("""
                CREATE TRIGGER change_total AFTER INSERT ON sales_reports
                BEGIN UPDATE sales_reports SET revenue_cents = NEW.revenue_cents + 1 WHERE id = NEW.id; END;
            """)
            plan = self.preview().json["plan"]
            self.assertEqual(self.run_plan(plan["id"]).status_code, 500)
            self.assertEqual(self.reports_count(), 0)
            events = self.client.get(BASE + "/audit").json["events"]
            self.assertEqual([(e["action"], e["outcome"]) for e in events],
                             [("report.save", "failed"), ("report.calculate", "verified"), ("workflow.preview", "verified")])
            db.execute("DROP TRIGGER change_total")
            self.assertEqual(self.run_plan(plan["id"]).status_code, 200)
            self.assertEqual(self.reports_count(), 1)
        finally:
            db.close()

    def test_writer_contention_returns_retriable_response(self):
        db = connect(self.path)
        try:
            db.execute("BEGIN IMMEDIATE")
            response = self.client.post(BASE, json={"month": "2026-11"})
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.headers["Retry-After"], "1")
            self.assertRegex(response.headers["Server-Timing"], r"^app;dur=\d+\.\d+$")
            self.assertEqual(self.reports_count(), 0)
        finally:
            db.close()
        self.assertEqual(self.client.post(BASE, json={"month": "2026-11"}).status_code, 201)

    def test_manual_validation_and_request_limits(self):
        self.assertEqual(self.client.post(BASE, json={"month": "2026-15"}).status_code, 400)
        self.assertEqual(self.client.post(BASE + "/plan", json={"goal": "x" * 2100}).status_code, 413)
        no_report = self.client.post(BASE, json={"month": "2026-09"})
        self.assertEqual(no_report.status_code, 201)
        self.assertEqual(no_report.json["report"]["revenueCents"], 0)
        for path in ("/", "/local-database.js", "/sw.js"):
            with self.client.get(path) as asset:
                self.assertEqual(asset.status_code, 200)


class PlatformTests(unittest.TestCase):
    def test_planner_returns_shortest_permitted_path(self):
        self.assertEqual(shortest_plan({"period"}, "csv", ROLE_PERMISSIONS["operator"]), ["calculate", "save", "export"])
        self.assertEqual(shortest_plan({"period", "report"}, "csv", ROLE_PERMISSIONS["operator"]), ["export"])
        self.assertIsNone(shortest_plan({"period"}, "csv", ROLE_PERMISSIONS["analyst"]))
        self.assertIn("unsupported", interpret_goal("Do not generate last month’s report", "", "", lambda: []))

    def test_legacy_database_migration_preserves_fixture_updates(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.sqlite"
            db = connect(path)
            db.executescript(MIGRATIONS[0])
            db.execute("UPDATE products SET support = 'Modified help desk' WHERE id = 'starter'")
            db.execute("PRAGMA user_version = 1")
            db.close()
            create_app({"DATABASE": path, "REDIS_URL": ""})
            db = connect(path)
            try:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], len(MIGRATIONS))
                self.assertEqual(db.execute("SELECT support FROM products WHERE id = 'starter'").fetchone()[0], "Modified help desk")
                self.assertEqual(db.execute("SELECT count(*) FROM payments").fetchone()[0], 10)
            finally:
                db.close()

    def test_redis_stall_stays_off_the_request_path(self):
        started, release = Event(), Event()
        redis = Mock()

        def stalled_ping():
            started.set()
            release.wait(2)
            raise ConnectionError("offline")

        redis.ping.side_effect = stalled_ping
        with patch("src.cache.Redis.from_url", return_value=redis):
            cache = ReadCache("redis://127.0.0.1", "fallback.sqlite")
        self.addCleanup(cache.close)
        self.addCleanup(release.set)
        self.assertTrue(started.wait(1))
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(cache.fetch, "catalog", 10, lambda: [{"id": "starter"}])
            self.assertEqual(result.result(timeout=0.5), [{"id": "starter"}])
        self.assertFalse(release.is_set())
        self.assertEqual(cache.status(), "unavailable")
        self.assertEqual(cache.fetch("catalog", 10, lambda: self.fail("Expected a local hit.")), [{"id": "starter"}])

    @unittest.skipUnless(os.environ.get("WEBINTENTOS_TEST_REDIS"), "set WEBINTENTOS_TEST_REDIS to verify a real Redis instance")
    def test_redis_stores_and_reads_catalog_and_payment_entries(self):
        with TemporaryDirectory() as directory:
            app = create_app({"DATABASE": Path(directory) / "demo.sqlite", "REDIS_URL": os.environ["WEBINTENTOS_TEST_REDIS"]})
            client = app.test_client()
            cache = app.extensions["read_cache"]
            self.addCleanup(cache.close)
            wait_for(lambda: client.get("/api/health").json["cache"] == "redis")
            sign_up(client)
            try:
                p = client.post(BASE + "/plan", json={"goal": "Compare Starter and Growth"}).json["plan"]
                client.post(BASE + "/plan/run", json={"id": p["id"]})
                p = client.post(BASE + "/plan", json={"goal": "Investigate PAY-1042"}).json["plan"]
                client.post(BASE + "/plan/run", json={"id": p["id"]})
                wait_for(lambda: cache.client.ttl(cache.prefix + ":catalog") > 0)
                wait_for(lambda: cache.client.ttl(cache.prefix + ":payment:PAY-1042") > 0)
                warm = ReadCache(os.environ["WEBINTENTOS_TEST_REDIS"], Path(directory) / "demo.sqlite")
                self.addCleanup(warm.close)
                wait_for(lambda: warm.status() == "redis")
                self.assertEqual(warm.fetch("catalog", 300, lambda: self.fail("Expected a Redis-warmed hit."))[0]["name"], "Starter")
                self.assertEqual(warm.fetch("payment:PAY-1042", 60, lambda: self.fail("Expected a Redis-warmed hit."))["reference"], "PAY-1042")
            finally:
                cache.client.delete(cache.prefix + ":catalog", cache.prefix + ":payment:PAY-1042")


if __name__ == "__main__":
    unittest.main()
