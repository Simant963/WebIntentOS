import io
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from tests.auth_helpers import sign_up
from src.app import create_app


BASE = "/api/reports"
PAYMENTS = (
    "reference,occurred_on,customer,amount_cents,status,processor_code,currency\n"
    "PAY-1042,2026-10-03,Custom A,5000,paid,,INR\n"
    "order-2,2026-11-01,Custom B,12000,succeeded,,INR\n"
    "ch_ABC123,2026-11-02,Custom C,6000,failed,card_declined,INR\n"
)
FINANCES = (
    "month,net_sales_cents,cost_of_goods_cents,operating_expenses_cents\n"
    "2026-11,10000,4000,2500\n"
)
PLANS = (
    "id,name,monthly_price_cents,included_seats,monthly_order_limit,support\n"
    "solo,Solo,1000,1,100,Email\n"
    "team,Team,2500,5,400,Chat\n"
)


class SetupTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app = create_app({
            "DATABASE": Path(folder.name) / "workspace.sqlite",
            "REDIS_URL": "off",
            "TESTING": True,
            "STRIPE_CLIENT_ID": "ca_test",
            "STRIPE_APP_SECRET_KEY": "test-placeholder",
            "STRIPE_REDIRECT_URI": "https://app.example/",
        })
        self.client = self.app.test_client()
        sign_up(self.client)

    def upload(self, kind, content, currency="INR"):
        return self.client.post(f"{BASE}/setup/import/{kind}", data={
            "file": (io.BytesIO(content.encode()), "records.csv"),
            "currency": currency,
        }, headers={"X-Workspace-Setup": "import"})

    def plan(self, goal, client=None, **arguments):
        browser = client or self.client
        response = browser.post(f"{BASE}/plan", json={"goal": goal, **arguments})
        self.assertEqual(response.status_code, 200, response.json)
        self.assertIn("plan", response.json, response.json)
        return response.json["plan"]["id"]

    def run_plan(self, goal, client=None, **arguments):
        browser = client or self.client
        response = browser.post(f"{BASE}/plan/run", json={"id": self.plan(goal, browser, **arguments)})
        self.assertEqual(response.status_code, 200, response.json)
        return response.json

    def test_private_import_powers_each_workflow_and_csv(self):
        stale_plan = self.plan("Prepare the November 2026 sales report")
        response = self.upload("payments", PAYMENTS)
        self.assertEqual(response.status_code, 201, response.json)
        self.assertEqual(response.json["counts"]["payments"], 3)
        self.assertEqual(self.client.post(f"{BASE}/plan/run", json={"id": stale_plan}).status_code, 409)

        response = self.upload("plans", PLANS)
        self.assertEqual(response.status_code, 201, response.json)
        response = self.upload("profit-loss", FINANCES)
        self.assertEqual(response.status_code, 201, response.json)
        result = self.run_plan("Prepare the November 2026 sales report and export it")
        self.assertEqual(result["report"]["revenueCents"], 12000)
        self.assertEqual(result["report"]["currency"], "INR")
        self.assertEqual(self.client.get(result["exportUrl"]).data, b"month,successful_payments,revenue_inr\r\n2026-11,1,120.00\r\n")
        comparison = self.run_plan("Compare sales in October 2026 and November 2026")["result"]
        self.assertEqual(comparison["revenueChangeCents"], 7000)
        payment = self.run_plan("Why did ch_ABC123 fail?")["result"]
        self.assertEqual(payment["payment"]["status"], "declined")
        self.assertEqual(payment["payment"]["customer"], "Custom C")
        actual = self.run_plan("Why did this payment fail?", answer="order-2")["result"]
        self.assertEqual(actual["payment"]["customer"], "Custom B")
        plans = self.run_plan("Compare all plans")["result"]["products"]
        self.assertEqual([p["name"] for p in plans], ["Solo", "Team"])
        insight = self.run_plan("Show profit and loss for November 2026")["result"]["insight"]
        self.assertEqual(insight["profitLoss"]["netProfitCents"], 3500)
        self.assertEqual(insight["payments"]["declined"], 1)

        other = self.app.test_client()
        sign_up(other, "otheruser")
        self.assertEqual(other.get(f"{BASE}/setup").json["counts"]["payments"], 0)
        denied = other.get(result["exportUrl"])
        self.assertEqual(denied.status_code, 404)
        demo = self.run_plan("Why did PAY-1042 fail?", other)["result"]["payment"]
        self.assertEqual(demo["customer"], "Harbor Goods")
        custom = self.run_plan("Look up payment PAY-1042")["result"]["payment"]
        self.assertEqual(custom["customer"], "Custom A")
        self.assertEqual(self.upload("profit-loss", FINANCES).status_code, 201)
        self.assertEqual(self.client.get(f"{BASE}/library").json["reports"][0]["id"], result["report"]["id"])
        self.assertEqual(self.client.get(result["exportUrl"]).status_code, 200)

    def test_bad_upload_leaves_existing_records_and_business_never_uses_demo(self):
        self.assertEqual(self.upload("profit-loss", FINANCES).status_code, 201)
        plan = self.plan("Generate November 2026 sales report")
        self.assertEqual(self.client.post(f"{BASE}/plan/run", json={"id": plan}).status_code, 409)
        self.assertEqual(self.upload("payments", PAYMENTS).status_code, 201)
        bad = self.upload("payments", PAYMENTS + "order-2,2026-11-01,Duplicate,10500,paid,,INR\n")
        self.assertEqual(bad.status_code, 400)
        self.assertIn("duplicate", bad.json["error"])
        self.assertEqual(self.client.get(f"{BASE}/setup").json["counts"]["payments"], 3)
        self.assertEqual(self.upload("plans", PLANS, "USD").status_code, 409)

    def test_stripe_auth_bound_to_browser_paginated_and_one_use(self):
        response = self.client.post(f"{BASE}/setup/stripe/start", json={})
        self.assertEqual(response.status_code, 200, response.json)
        authorization = urlsplit(response.json["url"])
        self.assertEqual(authorization.netloc, "marketplace.stripe.com")
        state = parse_qs(authorization.query)["state"][0]
        other = self.app.test_client()
        sign_up(other, "otheruser")
        payload = {"state": state, "code": "fake-code"}
        self.assertEqual(other.post(f"{BASE}/setup/stripe/finish", json=payload).status_code, 400)
        charge = {
            "id": "ch_MyCharge",
            "created": int(datetime.now(timezone.utc).timestamp()),
            "currency": "usd",
            "status": "succeeded",
            "amount": 10000,
            "amount_captured": 7500,
        }
        unauthorized_charge = dict(charge, id="ch_Pending", amount_captured=0)
        responses = [{"access_token": "fake-token"},
                     {"data": [charge], "has_more": True},
                     {"data": [unauthorized_charge], "has_more": False}]
        with patch("src.stripe_source.stripe_request", side_effect=responses) as stripe:
            imported = self.client.post(f"{BASE}/setup/stripe/finish", json=payload)
            self.assertEqual(imported.status_code, 201, imported.json)
            self.assertEqual(imported.json["counts"]["payments"], 2)
            self.assertEqual(imported.json["paymentSource"], "Stripe")
            self.assertEqual(stripe.call_args.kwargs["parameters"]["starting_after"], charge["id"])
            self.assertEqual(self.client.post(f"{BASE}/setup/stripe/finish", json=payload).status_code, 400)
            self.assertEqual(stripe.call_count, 3)
        payment = self.run_plan("Look up payment ch_MyCharge")["result"]["payment"]
        self.assertEqual(payment["amountCents"], 7500)
        pending = self.run_plan("Look up payment ch_Pending")["result"]["payment"]
        self.assertEqual(pending["status"], "pending")



    def test_razorpay_import_normalizes_refunds_failures_and_authorizations(self):
        def payment(reference, status, amount, **fields):
            return {
                "id": reference, "status": status, "amount": amount, "currency": "INR",
                "created_at": 1793836800, **fields,
            }

        rows = [payment("pay_Complete", "captured", 5000),
                payment("pay_Failed", "failed", 1500, error_reason="insufficient_funds"),
                payment("pay_Pending", "authorized", 2000),
                payment("pay_Refunded", "refunded", 3500, amount_refunded=3500)]
        payload = {"key": "rzp_test_TestKey", "secret": "razoSecretTest"}
        with patch("src.payment_sources.request_json", return_value={"items": rows}) as request:
            imported = self.client.post(f"{BASE}/setup/providers/razorpay/import", json=payload)
        self.assertEqual(imported.status_code, 201, imported.json)
        self.assertEqual(imported.json["paymentSource"], "Razorpay test")
        self.assertEqual(imported.json["currency"], "INR")
        self.assertEqual(imported.json["counts"]["payments"], 4)
        self.assertEqual(request.call_args.args[1], "https://api.razorpay.com/v1/payments")
        self.assertEqual(request.call_args.kwargs["query"]["skip"], 0)
        self.assertNotIn("razoSecretTest", imported.get_data(as_text=True))
        failed = self.run_plan("Why did pay_Failed fail?")["result"]
        self.assertIn("available balance was too low", failed["explanation"])
        refunded = self.run_plan("Check pay_Refunded")["result"]
        self.assertIn("full refund", refunded["explanation"])
        result = self.run_plan("Show November 2026 insights")["result"]["insight"]
        self.assertEqual(result["payments"], {"attempts": 4, "paid": 2, "declined": 1, "pending": 1, "grossRevenueCents": 8500})

    def test_paypal_import_reads_received_payments_without_double_counting(self):
        def entry(reference, event, status, amount, updated="2026-11-07T00:00:00Z"):
            return {"transaction_info": {
                "transaction_id": reference, "transaction_event_code": event, "transaction_status": status,
                "transaction_amount": {"currency_code": "USD", "value": amount},
                "transaction_initiation_date": "2026-11-06T12:00:00Z", "transaction_updated_date": updated,
            }}

        reference = "1AB34567XY8912345"
        payment = entry(reference, "T0006", "S", "99.50")
        refund = entry(reference, "T0006", "V", "99.50", "2026-11-08T00:00:00Z")
        outbound = entry("OUTGOING123456789", "T0007", "S", "-9.25")
        transfer = entry("TRANSFER123456789", "T9701", "S", "200")
        pending = entry("PENDING0012345678", "T0002", "P", "20")
        start = datetime(2026, 11, 1, tzinfo=timezone.utc)
        end = datetime(2026, 12, 2, tzinfo=timezone.utc)
        responses = [
            {"access_token": "fake-paypal-token"},
            {"transaction_details": [payment, outbound], "total_pages": 2},
            {"transaction_details": [refund, transfer, pending], "total_pages": 2},
            {"transaction_details": [], "total_pages": 0},
        ]
        payload = {"key": "test-client", "secret": "test-secret", "mode": "sandbox"}
        with (patch("src.payment_sources.import_window", return_value=(start, end)),
              patch("src.payment_sources.request_json", side_effect=responses) as request):
            imported = self.client.post(f"{BASE}/setup/providers/paypal/import", json=payload)
        self.assertEqual(imported.status_code, 201, imported.json)
        self.assertEqual(imported.json["paymentSource"], "PayPal sandbox")
        self.assertEqual(imported.json["counts"]["payments"], 2)
        self.assertEqual(request.call_args_list[0].args[1], "https://api-m.sandbox.paypal.com/v1/oauth2/token")
        pages = [call.kwargs["query"] for call in request.call_args_list[1:]]
        self.assertEqual([page["page"] for page in pages], [1, 2, 1])
        self.assertEqual(pages[2]["start_date"], "2026-12-01T00:00:00+00:00")
        lookup = self.run_plan(f"Check PayPal transaction {reference}")["result"]
        self.assertEqual(lookup["payment"]["amountCents"], 9950)
        self.assertIn("full refund", lookup["explanation"])
        result = self.run_plan("Generate the November 2026 sales report")
        self.assertEqual(result["report"]["revenueCents"], 9950)

    def test_failed_provider_import_preserves_dataset_and_rejects_plain_http(self):
        self.assertEqual(self.upload("payments", PAYMENTS).status_code, 201)
        payload = {"key": "rzp_live_TestKey", "secret": "test-secret"}
        target = f"{BASE}/setup/providers/razorpay/import"
        with patch("src.payment_sources.request_json", return_value={"items": []}) as request:
            insecure = self.client.post(target, json=payload, environ_overrides={"REMOTE_ADDR": "192.0.2.30"})
            self.assertEqual(insecure.status_code, 403)
            self.assertFalse(request.called)
            empty = self.client.post(target, json=payload)
            self.assertEqual(empty.status_code, 422)
        self.assertEqual(self.client.get(f"{BASE}/setup").json["paymentSource"], "CSV")
        self.assertEqual(self.client.get(f"{BASE}/setup").json["counts"]["payments"], 3)


    def test_original_wording_routes_custom_sales_insights_and_plan_comparison(self):
        self.assertEqual(self.upload("payments", PAYMENTS).status_code, 201)
        self.assertEqual(self.upload("profit-loss", FINANCES).status_code, 201)
        self.assertEqual(self.upload("plans", PLANS).status_code, 201)
        report = self.run_plan("How much did we make in Nov 2026?")["report"]
        self.assertEqual((report["month"], report["revenueCents"]), ("2026-11", 12000))
        comparison = self.run_plan("How did our sales change from Oct to Nov 2026?")["result"]
        self.assertEqual(comparison["revenueChangeCents"], 7000)
        profit = self.run_plan("Were we profitable in Nov 2026?")["result"]["insight"]["profitLoss"]
        self.assertEqual(profit["netProfitCents"], 3500)
        plans = self.run_plan("What's the difference between Solo and Team?")["result"]["products"]
        self.assertEqual([p["name"] for p in plans], ["Solo", "Team"])
        lookup = self.run_plan("Where is payment order-2?")["result"]["payment"]
        self.assertEqual(lookup["reference"], "order-2")

    def test_custom_payment_search_applies_customer_date_amount_and_rank(self):
        self.assertEqual(self.upload("payments", PAYMENTS).status_code, 201)
        goal = "List declined payments for Custom C from 2026-11-01 to 2026-11-30 over INR 50."
        preview = self.client.post(f"{BASE}/plan", json={"goal": goal}).json["plan"]
        self.assertEqual(preview["label"], "Payment search")
        self.assertEqual(preview["filters"]["customer"], "Custom C")
        self.assertEqual(preview["filters"]["amounts"], [{"operator": "gt", "currency": "INR", "cents": 5000}])
        search = self.run_plan(goal)["result"]["search"]
        self.assertEqual(search["matchedCount"], 1)
        self.assertEqual(search["rows"][0]["reference"], "ch_ABC123")
        self.assertEqual(search["grossPaidCents"], 0)
        ranked = self.run_plan("Show the top 1 payments in 2026")["result"]["search"]
        self.assertEqual(ranked["matchedCount"], 3)
        self.assertEqual([p["reference"] for p in ranked["rows"]], ["order-2"])
        sales = self.run_plan("How much revenue came in from October to November 2026?")["result"]["search"]
        self.assertEqual(sales["grossPaidCents"], 17000)
        empty = self.run_plan("Show pending payments in Nov 2026")["result"]["search"]
        self.assertEqual(empty["matchedCount"], 0)
        malformed = self.client.post(f"{BASE}/plan", json={"goal": "List payments on 2026-02-31"})
        self.assertIn("unsupported", malformed.json)
        self.assertIn("unsupported", self.client.post(f"{BASE}/plan", json={"goal": "Please refund payment order-2"}).json)
        other = self.app.test_client()
        sign_up(other, "otheruser")
        same_filter = self.run_plan(goal.replace("INR", "USD"), other)["result"]["search"]
        self.assertEqual(same_filter["matchedCount"], 0)
