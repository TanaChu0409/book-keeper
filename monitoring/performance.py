"""Bounded synthetic multi-user load; never accepts a remote URL or database."""
import base64
from concurrent.futures import ThreadPoolExecutor
import json
import math
import os
import platform
import statistics
import subprocess
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

from verify import ROOT, compose, eventually, http, json_get, port, DATASOURCE_UID, DASHBOARD_UID

USERS, CYCLES, PACE = 4, 30, .20
FIXTURE_DATE, LOAD_DATE = "2026-01-15", "2026-01-16"
LIST = "/api/expenditures?page=1&pageSize=100"
STATS = f"/api/statistics/daily?date={FIXTURE_DATE}&page=1&pageSize=10"


def call(api, method, path, token=None, payload=None):
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode()
    start = time.perf_counter()
    try:
        with urlopen(Request(api + path, data=data, headers=headers, method=method), timeout=10) as response:
            result = json.load(response)
            return response.status, (time.perf_counter()-start)*1000, result
    except HTTPError as error:
        error.close()
        return error.code, (time.perf_counter()-start)*1000, None
    except (OSError, URLError, ValueError):
        return 0, (time.perf_counter()-start)*1000, None


def success(api, method, path, token=None, payload=None):
    status, _, value = call(api, method, path, token, payload)
    if status != 200:
        raise AssertionError(f"Synthetic setup {method} failed ({status}); body withheld")
    return value


def expense(label, name, amount, date=LOAD_DATE):
    return {"paymentName": name, "amount": amount, "paymentDateOnUtc": date, "labelId": label}


def setup_user(api, index):
    nonce = uuid4().hex
    password = "Perf1!" + nonce
    registration = success(api, "POST", "/api/auth/register", payload={
        "email": f"perf-{nonce}@example.test", "name": "Synthetic load", "password": password,
        "confirmPassword": password})
    token = registration["accessToken"]
    label = success(api, "POST", "/api/labels", token, {"name": "Synthetic label", "isIncome": False})
    amount = 100 + index
    seed = success(api, "POST", "/api/expenditures", token,
                   expense(label, f"fixture-{nonce}", amount, FIXTURE_DATE))
    return token, label, seed, amount, nonce


def percentile(values, pct):
    return sorted(values)[math.ceil(pct * len(values))-1]


def summary(rows, elapsed):
    result = {}
    for name in sorted({row[0] for row in rows}):
        matching = [row for row in rows if row[0] == name]
        times = [row[2] for row in matching]
        errors = sum(row[1] != 200 for row in matching)
        result[name] = {"attempts": len(times), "errors": errors, "error_rate": errors/len(times),
                        "throughput_attempts_per_s": len(times)/elapsed, "p50_ms": statistics.median(times),
                        "p95_ms": percentile(times,.95), "p99_ms": percentile(times,.99)}
    return result


def run():
    project = "bookkeeper-perf-" + uuid4().hex[:16]
    password = uuid4().hex + uuid4().hex
    env = dict(os.environ, BOOKKEEPER_MONITOR_JWT_KEY=uuid4().hex + uuid4().hex,
               BOOKKEEPER_MONITOR_GRAFANA_PASSWORD=password, NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")
    os.environ.update(NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")
    auth = {"Authorization": "Basic " + base64.b64encode(f"admin:{password}".encode()).decode()}
    directory = ROOT / "artifacts/performance"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (project + ".json")
    try:
        compose(project, env, "up", "-d", timeout=360)
        api = port(project, env, "api", 8080)
        grafana = port(project, env, "grafana", 3000)
        eventually("synthetic API ready", lambda: http(api + "/health/ready")[0] == 200)
        dashboard = eventually("Grafana dashboard", lambda: json_get(
            f"{grafana}/api/dashboards/uid/{DASHBOARD_UID}", auth).get("dashboard"))
        expressions = {p["title"]: p["targets"][0]["expr"] for p in dashboard["panels"]}
        proxy = f"{grafana}/api/datasources/proxy/uid/{DATASOURCE_UID}/api/v1"
        def number(expr):
            result = json_get(f"{proxy}/query?{urlencode({'query': expr})}", auth)["data"]["result"]
            return float(result[0]["value"][1]) if len(result) == 1 else None
        def panel(name):
            return number(expressions[name])
        def events():
            raw = compose(project, env, "exec", "-T", "alert-receiver", "python", "-c",
                          "from urllib.request import urlopen; print(urlopen('http://127.0.0.1:8080/events', timeout=4).read().decode())",
                          check=False, timeout=10)
            if raw.returncode:
                raise RuntimeError("Local alert sink unavailable")
            return json.loads(raw.stdout)
        def delta_event(name, previous):
            return events().get(name, 0) > previous.get(name, 0)
        def sql(expression):
            return compose(project, env, "exec", "-T", "postgres", "psql", "-U", "bookkeeper_smoke",
                           "-d", "bookkeeper_smoke", "-v", "ON_ERROR_STOP=1", "-Atc", expression).stdout.strip()
        def db_snapshot():
            return json.loads(sql("""SELECT json_build_object('transactions', xact_commit+xact_rollback,
                'blocks_read', blks_read, 'blocks_hit', blks_hit, 'temp_bytes', temp_bytes,
                'deadlocks', deadlocks, 'connections', numbackends)
                FROM pg_stat_database WHERE datname=current_database()"""))

        users = [setup_user(api, i) for i in range(USERS)]
        # Quartz materializes historical statistics asynchronously. Seed only this synthetic DB
        # directly from real warm-up expenditure records; benchmark actual read queries.
        sql("""INSERT INTO bookkeeper.statistics_of_dates
             (id,date_on_utc,total_expend_amount,total_income_amount,sum_amount,user_id)
             SELECT md5(user_id || payment_date_on_utc::text),payment_date_on_utc,sum(amount),0,-sum(amount),user_id
             FROM bookkeeper.expenditures WHERE payment_date_on_utc='2026-01-15'
             GROUP BY user_id,payment_date_on_utc""")
        for token, _, _, amount, _ in users:
            items = success(api, "GET", STATS, token)["items"]
            if len(items) != 1 or items[0]["totalExpendAmount"] != amount:
                raise AssertionError("Expected non-empty isolated statistics fixture")
        eventually("healthy health panels", lambda: panel("API liveness") == panel("PostgreSQL readiness") == 1)
        metric = 'sum(http_server_request_duration_seconds_count{job="bookkeeper-api"})'
        eventually("warm-up metric exported", lambda: (number(metric) or 0) >= USERS*4)
        before_metric = number(metric)
        before_db = db_snapshot()
        before_events = events()

        cid = compose(project, env, "ps", "-q", "postgres").stdout.strip()
        stop_sampling = threading.Event()
        samples = []
        def sample():
            while not stop_sampling.is_set():
                raw = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{json .}}", cid],
                                     text=True, capture_output=True, check=True, timeout=15)
                value = json.loads(raw.stdout)
                samples.append({"cpu_percent": float(value["CPUPerc"].rstrip("%")),
                                "memory_usage": value["MemUsage"],
                                "connections": db_snapshot()["connections"]})
                stop_sampling.wait(.5)
        barrier = threading.Barrier(USERS)
        def worker(user):
            token, label, seed, amount, nonce = user
            results, ids = [], {seed}
            barrier.wait(timeout=20)
            for index in range(CYCLES):
                status, ms, created = call(api, "POST", "/api/expenditures", token, expense(label, f"load-{nonce}-{index}", amount))
                results.append(("create", status, ms))
                if status == 200:
                    if not isinstance(created, str) or created in ids:
                        raise AssertionError("Invalid or duplicate expense ID")
                    ids.add(created)
                status, ms, listed = call(api, "GET", LIST, token)
                results.append(("query", status, ms))
                if status == 200 and {item["id"] for item in listed["items"]} != ids:
                    raise AssertionError("List readback missing/extra/cross-user expense")
                status, ms, stats = call(api, "GET", STATS, token)
                results.append(("daily_statistics", status, ms))
                if status == 200:
                    items = stats["items"]
                    if len(items) != 1 or items[0]["totalExpendAmount"] != amount:
                        raise AssertionError("Daily statistics returned incorrect per-user historical fixture")
                time.sleep(PACE)
            return results

        with ThreadPoolExecutor(max_workers=USERS+1) as pool:
            sampling = pool.submit(sample)
            start = time.perf_counter()
            try:
                tasks = [pool.submit(worker, user) for user in users]
                rows = [row for task in tasks for row in task.result()]
                elapsed = time.perf_counter()-start
            finally:
                stop_sampling.set()
                sampling.result()
        if len(rows) != USERS*CYCLES*3 or not samples:
            raise AssertionError("Insufficient load or PostgreSQL samples")
        after_db = db_snapshot()
        report = {"scenario": {"users": USERS, "cycles_per_user": CYCLES, "pace_seconds": PACE,
                               "elapsed_s": elapsed, "attempts": len(rows), "total_attempts_per_s": len(rows)/elapsed,
                               "error_rate": sum(row[1] != 200 for row in rows)/len(rows)},
                  "runner": {"machine": platform.machine(), "logical_cpus": os.cpu_count(),
                             "postgres_cpu_limit": 1.0, "postgres_mem_limit_mib": 768},
                  "endpoints": summary(rows, elapsed), "postgres": {
                      "sample_count": len(samples), "peak_cpu_percent": max(s["cpu_percent"] for s in samples),
                      "peak_sampled_connections": max(s["connections"] for s in samples),
                      "samples": samples, "database_counter_deltas": {
                          k: after_db[k]-before_db[k] for k in before_db if k != "connections"}}}
        path.write_text(json.dumps(report, indent=2))
        print("PERFORMANCE BASELINE " + json.dumps(report), flush=True)
        if any(row[1] != 200 for row in rows):
            raise AssertionError("Unexpected healthy request errors (see aggregate report)")
        if int(sql("SELECT count(*) FROM bookkeeper.expenditures")) != USERS*(CYCLES+1):
            raise AssertionError("Persisted expenditure count mismatch")
        eventually("real exported request count increased by measured attempts",
                   lambda: (number(metric) or 0)-before_metric >= len(rows))
        eventually("live request rate, latency and zero 5xx under healthy load",
                   lambda: (panel("API request rate") or 0)>0 and (panel("API P95 latency") or 0)>0
                   and panel("API 5xx error ratio")==0)
        report["healthy_monitoring"] = {name: panel(name) for name in
                                         ("API request rate","API 5xx error ratio","API P95 latency")}
        if any(delta_event(f"{name}:firing", before_events) for name in
               ("BookKeeperDatabaseNotReady","BookKeeperApiUnreachable","BookKeeperHighErrorRatio")):
            raise AssertionError("Unexpected error/availability notification under healthy load")
        print("PASS: healthy workload persisted all expenses, isolated readbacks, real non-empty statistics and monitoring; no error/availability notification.", flush=True)

        # Fault only this disposable PG. Concurrent authenticated GETs form separate measurements.
        before_fault = events()
        compose(project, env, "stop", "postgres")
        eventually("dependency fault while API live", lambda: panel("API liveness")==1 and panel("PostgreSQL readiness")==0)
        fault_rows = []
        fault_start = time.perf_counter()
        with ThreadPoolExecutor(max_workers=USERS) as pool:
            while time.perf_counter()-fault_start < 40:
                outcomes = list(pool.map(lambda u: call(api,"GET",LIST,u[0]), users))
                fault_rows.extend(("query", status, ms) for status, ms, _ in outcomes)
                time.sleep(.3)
        if not fault_rows or any(row[1] != 500 for row in fault_rows):
            raise AssertionError("Expected HTTP 500 during isolated DB fault")
        eventually("real 5xx metric shows fault", lambda: (panel("API 5xx error ratio") or 0)>0)
        eventually("DB readiness firing delivered under load", lambda: delta_event("BookKeeperDatabaseNotReady:firing",before_fault))
        if delta_event("BookKeeperApiUnreachable:firing",before_fault):
            raise AssertionError("DB fault incorrectly treated as API unreachable")
        report["fault"] = {"elapsed_s": time.perf_counter()-fault_start,"attempts": len(fault_rows),
                           "http_500": len(fault_rows),"five_xx_ratio": panel("API 5xx error ratio"),
                           "db_readiness_firing": True}
        before_recovery = events()
        compose(project, env, "start", "postgres")
        eventually("real DB recovery", lambda: panel("API liveness")==panel("PostgreSQL readiness")==1)
        eventually("resolved DB notification", lambda: delta_event("BookKeeperDatabaseNotReady:resolved",before_recovery))
        for token, _, _, _, _ in users:
            if len(success(api,"GET",LIST,token)["items"]) != CYCLES+1:
                raise AssertionError("Post-fault persistence mismatch")
        report["fault"]["db_readiness_resolved"] = True
        path.write_text(json.dumps(report, indent=2))
        print("PERFORMANCE MONITORING " + json.dumps(report["healthy_monitoring"]), flush=True)
        print("PERFORMANCE FAULT " + json.dumps(report["fault"]), flush=True)
        print("PASS: concurrent failure traffic, real 5xx metrics, local DB alert firing/resolved and persistence recovery.", flush=True)
    finally:
        compose(project, env, "down", "--volumes", "--timeout", "10")


if __name__ == "__main__":
    run()
