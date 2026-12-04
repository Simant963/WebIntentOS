"""Run with python -m tests.benchmark_latency."""
import argparse
import socket
import threading
from collections import defaultdict
from contextlib import contextmanager
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from uuid import uuid4

from tests.auth_helpers import sign_up
from src.app import create_app
from src.database import connect, transaction

BASE = "/api/reports"
REPORT = "Prepare last month's sales report and export it."


@contextmanager
def stalled_redis():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        connections = []
        stopped = threading.Event()
        listener.settimeout(0.1)

        def accept_connections():
            while not stopped.is_set():
                try:
                    connection, _ = listener.accept()
                    connections.append(connection)
                except TimeoutError:
                    continue

        worker = threading.Thread(target=accept_connections, daemon=True)
        worker.start()
        try:
            yield f"redis://127.0.0.1:{listener.getsockname()[1]}/0"
        finally:
            stopped.set()
            worker.join()
            for connection in connections:
                connection.close()


def seed_history(path, owner, repeat):
    db = connect(path)
    try:
        with transaction(db):
            for index in range(repeat):
                report_id = str(uuid4())
                month = "2026-11" if index % 2 else "2026-10"
                db.execute(
                    "INSERT INTO sales_reports (id, session_id, month, paid_count, revenue_cents) VALUES (?, ?, ?, 4, 45900)",
                    (report_id, owner, month),
                )
                db.execute("""
                    INSERT INTO audit_events(session_id, role, action, outcome, detail, report_id, occurred_at)
                    VALUES(?, 'operator', 'report.save', 'verified', 'Benchmark', ?, '2026-12-03T00:00:00Z')
                """, (owner, report_id))
    finally:
        db.close()


def percentile(values, fraction):
    ordered = sorted(values)
    return ordered[max(0, ceil(len(ordered) * fraction) - 1)]


def benchmark(path, redis_url, samples, history):
    app = create_app({"DATABASE": path, "REDIS_URL": redis_url})
    client = app.test_client()
    measurements = defaultdict(list)

    def timed(label, request, expected=200):
        before = perf_counter_ns()
        response = request()
        elapsed = (perf_counter_ns() - before) / 1_000_000
        if response.status_code != expected:
            raise RuntimeError(f"{label}: expected {expected}, got {response.status_code}: {response.get_data(as_text=True)}")
        measurements[label].append(elapsed)
        return response

    def preview(label, goal, **inputs):
        return timed(label, lambda: client.post(BASE + "/plan", json={"goal": goal, **inputs}))

    def run(label, plan_id, **options):
        return timed(label, lambda: client.post(BASE + "/plan/run", json={"id": plan_id, **options}))

    def role(value):
        return timed("change role", lambda: client.patch(BASE + "/session", json={"role": value}))

    try:
        sign_up(client)
        db = connect(path)
        try:
            owner = db.execute("SELECT workspace_id FROM username_nodes WHERE username = 'sampleuser'").fetchone()[0]
        finally:
            db.close()
        seed_history(path, owner, history)
        for _ in range(samples):
            timed("load sign-in HTML", lambda: app.test_client().get("/"))
            for asset in ("/", "/style.css", "/app.js", "/local-database.js", "/sw.js"):
                with timed("load " + ("workspace HTML" if asset == "/" else asset[1:]), lambda: client.get(asset)):
                    pass
            timed("load workspace", lambda: client.get(BASE))
            timed("health", lambda: client.get("/api/health"))
            library = timed("filter saved reports", lambda: client.get(BASE + "/library?month=2026-10")).json
            if library["next"]:
                timed("show older reports", lambda: client.get(BASE + "/library", query_string={"before": library["next"]}))
            timed("activity history", lambda: client.get(BASE + "/audit"))
            timed("generate manual report", lambda: client.post(BASE, json={"month": "2026-11"}), 201)
            preview("ask for missing month", "Generate a sales report")
            preview("clarify report month", "Generate a sales report", month="2026-11")
            for title, goal in (
                ("report and export", REPORT),
                ("payment investigation", "Why did payment PAY-1042 fail?"),
                ("catalog comparison", "Compare Starter and Growth"),
                ("monthly sales comparison", "Compare sales in October 2026 and November 2026"),
            ):
                plan = preview("preview " + title, goal).json["plan"]
                result = run("run " + title, plan["id"]).json
                if result.get("exportUrl"):
                    timed("download CSV", lambda: client.get(result["exportUrl"]))
            plan = preview("preview paused export", REPORT, simulateTimeout=True).json["plan"]
            run("pause export", plan["id"])
            run("retry export", plan["id"], retry=True)
            reuse = preview("preview saved report export", "Export my latest saved report").json["plan"]
            run("export saved report", reuse["id"])
            role("analyst")
            timed("deny unauthorized export", lambda: client.post(BASE + "/plan", json={"goal": REPORT}), 403)
            role("operator")

        locked = connect(path)
        try:
            locked.execute("BEGIN IMMEDIATE")
            timed("respond to locked database", lambda: client.post(BASE, json={"month": "2026-11"}), 503)
        finally:
            locked.close()
        return measurements
    finally:
        app.extensions["read_cache"].close()


def main():
    parser = argparse.ArgumentParser(description="Measure local Flask event dispatch and check an optional strict maximum.")
    parser.add_argument("--samples", type=int, default=40)
    parser.add_argument("--history", type=int, default=5000)
    parser.add_argument("--budget-ms", type=float)
    parser.add_argument("--redis-url", default="off")
    parser.add_argument("--stalled-redis", action="store_true")
    options = parser.parse_args()
    if options.samples < 1 or options.history < 0:
        parser.error("Use at least one sample and a nonnegative history size.")

    with TemporaryDirectory() as directory:
        path = Path(directory) / "benchmark.sqlite"
        if options.stalled_redis:
            with stalled_redis() as url:
                measurements = benchmark(path, url, options.samples, options.history)
        else:
            measurements = benchmark(path, options.redis_url, options.samples, options.history)

    print(f"{'Event':32} {'Runs':>6} {'p95 ms':>9} {'Max ms':>9}")
    misses = 0
    for label, values in measurements.items():
        maximum = max(values)
        misses += sum(value >= options.budget_ms for value in values) if options.budget_ms is not None else 0
        print(f"{label:32} {len(values):6} {percentile(values, .95):9.2f} {maximum:9.2f}")
    total = sum(map(len, measurements.values()))
    print(f"Measured {total} local requests.")
    if options.budget_ms is not None:
        print(f"{misses} requests at or above {options.budget_ms:g} ms.")
    return int(misses > 0)


if __name__ == "__main__":
    raise SystemExit(main())
