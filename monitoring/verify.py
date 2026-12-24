"""End-to-end validation of the optional monitoring Compose project.

All services/volumes and secrets belong to this synthetic run. The normal
BookKeeper Compose project and production resources are never used.
"""

import base64
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "BookKeeper/BookKeeper/tests"))
from expenditure_smoke import run_flow

DASHBOARD_UID = "bookkeeper-monitoring"
DATASOURCE_UID = "bookkeeper-prometheus"
PANEL_TITLES = [
    "API request rate", "API 5xx error ratio", "API P95 latency",
    "API liveness", "PostgreSQL readiness",
]


def compose(project, env, *args, timeout=120, check=True):
    return subprocess.run(
        ["docker", "compose", "--project-name", project, "--file", str(ROOT / "monitoring/compose.yml"), *args],
        cwd=ROOT, env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        timeout=timeout, check=check,
    )


def port(project, env, service, target):
    binding = compose(project, env, "port", service, str(target)).stdout.strip()
    host, actual = binding.rsplit(":", 1)
    if host != "127.0.0.1" or not 1 <= int(actual) <= 65535:
        raise AssertionError(f"{service}: expected private loopback port")
    return f"http://{binding}"


def http(url, *, headers=None):
    request = Request(url, headers=headers or {})
    try:
        with urlopen(request, timeout=8) as response:
            return response.status, response.read()
    except HTTPError as error:
        with error:
            return error.code, error.read()


def json_get(url, auth):
    status, body = http(url, headers=auth)
    if status != 200:
        raise RuntimeError(f"Expected JSON response HTTP 200, got {status}; payload withheld.")
    return json.loads(body)


def eventually(description, condition, seconds=90):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            result = condition()
            if result:
                return result
        except (URLError, TimeoutError, OSError, RuntimeError, json.JSONDecodeError):
            pass
        time.sleep(1)
    raise AssertionError(f"Timed out: {description}")


def run():
    project = f"bookkeeper-monitor-{uuid4().hex[:16]}"
    password = uuid4().hex + uuid4().hex
    env = dict(os.environ)
    env.update(
        BOOKKEEPER_MONITOR_JWT_KEY=uuid4().hex + uuid4().hex,
        BOOKKEEPER_MONITOR_GRAFANA_PASSWORD=password,
        NO_PROXY="127.0.0.1", no_proxy="127.0.0.1",
    )
    os.environ["NO_PROXY"] = "127.0.0.1"
    os.environ["no_proxy"] = "127.0.0.1"
    auth = {"Authorization": "Basic " + base64.b64encode(f"admin:{password}".encode()).decode()}
    traffic_started = False
    try:
        rules_test = compose(project, env, "run", "--rm", "--no-deps", "--entrypoint", "/bin/promtool",
                             "prometheus", "test", "rules", "/etc/prometheus/alerts.test.yml", timeout=180, check=False)
        if rules_test.returncode != 0:
            print(rules_test.stdout)
            raise AssertionError("promtool alert rule tests failed.")
        print("PASS: promtool rule tests: healthy/no data, low traffic, API down, DB 503, recovery, 5xx, P95 and scrape missing.", flush=True)
        compose(project, env, "up", "-d", timeout=360)
        # Verify that the locally patched images, not their unpatched upstream inputs, are actually running.
        for service, image, expected_user in (("grafana", "bookkeeper-local/grafana:12.4.17-alpine-security1", "472"),
                                               ("alert-receiver", "bookkeeper-local/python:3.12.16-alpine3.25-security1", "65534")):
            cid = compose(project, env, "ps", "-q", service).stdout.strip()
            actual = json.loads(subprocess.run(["docker", "inspect", cid], check=True,
                                               capture_output=True, text=True, timeout=15).stdout)[0]
            expected_id = subprocess.run(["docker", "image", "inspect", "--format", "{{.Id}}", image],
                                         check=True, capture_output=True, text=True, timeout=15).stdout.strip()
            if actual["Image"] != expected_id or actual["Config"]["User"] != expected_user:
                raise AssertionError(f"{service}: expected patched image and original effective user")
        print("PASS: monitoring stack uses local patched images, retaining Grafana and Python receiver non-root users.", flush=True)
        # Check actual runtime settings, not only YAML declarations.
        for service in ("postgres", "api", "collector", "aspire", "blackbox", "prometheus",
                        "alertmanager", "alert-receiver", "grafana"):
            cid = compose(project, env, "ps", "-q", service).stdout.strip()
            inspected = subprocess.run(
                ["docker", "inspect", "--format", "{{json .HostConfig}}", cid],
                check=True, capture_output=True, text=True, timeout=15)
            settings = json.loads(inspected.stdout)
            if not (settings["Memory"] > 0 and settings["NanoCpus"] > 0
                    and settings["RestartPolicy"]["Name"] == "unless-stopped"
                    and settings["LogConfig"]["Type"] == "json-file"
                    and settings["LogConfig"]["Config"] == {"max-size": "10m", "max-file": "3"}
                    and "no-new-privileges:true" in settings["SecurityOpt"]):
                raise AssertionError(f"{service}: required runtime limits missing")
            bindings = settings.get("PortBindings") or {}
            for targets in bindings.values():
                if service not in {"api", "grafana", "aspire"} or any(
                        target["HostIp"] != "127.0.0.1" for target in targets):
                    raise AssertionError(f"{service}: unexpected exposed host port")
        print("PASS: all nine actual containers have resource/restart/log limits and private port bindings.", flush=True)
        api = port(project, env, "api", 8080)
        grafana = port(project, env, "grafana", 3000)
        port(project, env, "aspire", 18888)

        dashboard_url = f"{grafana}/api/dashboards/uid/{DASHBOARD_UID}"
        dashboard = eventually("authenticated provisioned Grafana dashboard",
                               lambda: json_get(dashboard_url, auth).get("dashboard"))
        if http(dashboard_url)[0] != 401:
            raise AssertionError("Grafana dashboard must require authentication.")
        panels = dashboard["panels"]
        if [panel["title"] for panel in panels] != PANEL_TITLES:
            raise AssertionError("Provisioned dashboard panels differ from the contract.")
        expressions = {panel["title"]: panel["targets"][0]["expr"] for panel in panels}
        if any(panel["datasource"]["uid"] != DATASOURCE_UID for panel in panels):
            raise AssertionError("Incorrect dashboard datasource.")

        proxy = f"{grafana}/api/datasources/proxy/uid/{DATASOURCE_UID}/api/v1"

        def prom(path, params):
            result = json_get(f"{proxy}/{path}?{urlencode(params)}", auth)
            if result.get("status") != "success":
                raise RuntimeError("Prometheus query failed; payload withheld.")
            return result["data"]

        def query(expr):
            return prom("query", {"query": expr})["result"]

        def number(expr):
            result = query(expr)
            return float(result[0]["value"][1]) if len(result) == 1 else None

        def panel(name):
            return number(expressions[name])

        def events():
            result = compose(project, env, "exec", "-T", "alert-receiver", "python", "-c",
                             "from urllib.request import urlopen; print(urlopen('http://127.0.0.1:8080/events', timeout=4).read().decode())",
                             timeout=10, check=False)
            if result.returncode:
                raise RuntimeError("Local alert receiver unavailable.")
            return json.loads(result.stdout)

        def active_alerts():
            return {alert["labels"]["alertname"] for alert in prom("alerts", {})["alerts"]}

        def notification(name, status, before):
            key = f"{name}:{status}"
            return events().get(key, 0) > before.get(key, 0)

        def alert_cycle(name, fault, restore, fault_check, recovery_check):
            before = events()
            fault()
            eventually(f"{name} fault observed", fault_check)
            eventually(f"{name} firing delivered by Alertmanager",
                       lambda: notification(name, "firing", before), seconds=100)
            if name not in active_alerts():
                raise AssertionError(f"{name} delivered but not active in Prometheus.")
            print(f"PASS: {name} firing delivered to local receiver.", flush=True)
            before = events()
            restore()
            eventually(f"{name} recovery observed", recovery_check)
            eventually(f"{name} resolved delivered by Alertmanager",
                       lambda: notification(name, "resolved", before), seconds=100)
            if name in active_alerts():
                raise AssertionError(f"{name} resolved but still active in Prometheus.")
            print(f"PASS: {name} resolved delivered to local receiver.", flush=True)

        health_names = PANEL_TITLES[-2:]
        eventually("real healthy API and DB probe samples",
                   lambda: all(panel(name) == 1 for name in health_names))
        # There are healthy blackbox scrapes but no application requests yet.
        if any(query(expressions[name]) for name in PANEL_TITLES[:3]):
            raise AssertionError("Business panels must return no data before API traffic (health probes excluded).")
        print("PASS: authenticated Grafana provisioned five panels; healthy probes visible, no business data before traffic.", flush=True)

        # Allow the full health-alert dwell time with healthy probes and no traffic.
        eventually("local notification sink ready", lambda: isinstance(events(), dict))
        eventually("monitoring scrape targets healthy", lambda: number('count(up == 1)') == 5)
        # Check the Grafana provisioned Alertmanager data source via the authenticated proxy.
        alertmanager_url = f"{grafana}/api/datasources/proxy/uid/bookkeeper-alertmanager/api/v2/alerts"
        eventually("authenticated Alertmanager data source", lambda: isinstance(json_get(alertmanager_url, auth), list))
        if http(alertmanager_url)[0] != 401:
            raise AssertionError("Alertmanager data source proxy must require login.")
        before_idle = events()
        time.sleep(35)
        if active_alerts() or events() != before_idle:
            raise AssertionError("Healthy idle monitoring unexpectedly alerted.")
        print("PASS: healthy idle/no-business-data window emits no alerts; Alertmanager proxy requires login.", flush=True)

        traffic_started = True
        markers = run_flow(api)
        bearer = {"Authorization": "Bearer " + markers[4]}
        route = f"{api}/api/expenditures?page=1&pageSize=10"

        def get_expenses(expected):
            status, _ = http(route, headers=bearer)
            if status != expected:
                raise AssertionError(f"Business HTTP test expected {expected}, got {status}; body withheld.")

        # Establish a time series, then add further requests after a scrape.
        for _ in range(4):
            get_expenses(200)
        eventually("translated cumulative HTTP histogram",
                   lambda: bool(query('http_server_request_duration_seconds_count{job="bookkeeper-api",http_response_status_code="200"}')))
        time.sleep(3)
        for _ in range(6):
            get_expenses(200)

        def positive_panels():
            request_rate, errors, p95 = (panel(name) for name in PANEL_TITLES[:3])
            return (request_rate is not None and request_rate > 0 and errors == 0
                    and p95 is not None and math.isfinite(p95) and p95 > 0)

        eventually("positive rate, zero 5xx ratio and finite P95 from actual panel expressions", positive_panels)
        print("PASS: real HTTP histogram translates to Prometheus; request rate, 5xx ratio and P95 panel queries return valid values.", flush=True)

        # Ensure neither synthetic payload identifiers nor arbitrary labels are stored.
        series = prom("series", {"match[]": '{job="bookkeeper-api",__name__=~"http_server_request_duration_seconds_.*"}'})
        if not series:
            raise AssertionError("No stored histogram labels to inspect.")
        allowed = {"__name__", "job", "instance", "http_request_method", "http_response_status_code", "le",
                   "otel_scope_name", "otel_scope_version", "otel_scope_schema_url", "exported_job", "exported_instance"}
        for labels in series:
            if set(labels) - allowed:
                raise AssertionError("Unexpected application metric label names: " + ", ".join(sorted(set(labels) - allowed)))
            if labels.get("http_response_status_code") not in {"200", "201", "204", "400", "401", "403", "404", "500", "503"}:
                raise AssertionError("Unexpected HTTP status label value.")
        encoded = json.dumps(series)
        if any(marker and len(str(marker)) >= 8 and str(marker) in encoded for marker in [*markers, env["BOOKKEEPER_MONITOR_JWT_KEY"], password]):
            raise AssertionError("Unexpected synthetic private data in Prometheus labels.")
        print("PASS: application metric label allowlist and synthetic privacy sentinel checks.", flush=True)

        # Collector forwards local logs and traces to the authenticated Aspire frontend's
        # internal OTLP receiver; no raw telemetry is dumped or sent externally.
        for signal in ("spans", "log_records"):
            expr = f'sum({{job="collector-health",__name__=~"otelcol_exporter_sent_{signal}(_total)?",exporter="otlp/aspire"}})'
            eventually(f"successful {signal} forwarding to local Aspire", lambda: (number(expr) or 0) > 0)
        print("PASS: Collector sent spans and log records to local Aspire OTLP receiver.", flush=True)

        # Stop ONLY the disposable project's DB. The API process must remain live.
        api_id = compose(project, env, "ps", "-q", "api").stdout.strip()
        before_db_fault = events()
        compose(project, env, "stop", "postgres")
        eventually("dependency fault reported independently of liveness",
                   lambda: panel("API liveness") == 1 and panel("PostgreSQL readiness") == 0)
        for _ in range(3):
            get_expenses(500)
            time.sleep(3)
        eventually("real failed application traffic produces nonzero 5xx panel", lambda: (panel("API 5xx error ratio") or 0) > 0)
        print("PASS: isolated PostgreSQL outage gives ready=0, live=1 and real positive HTTP 5xx ratio.", flush=True)

        eventually("DB readiness firing delivered by Alertmanager",
                   lambda: notification("BookKeeperDatabaseNotReady", "firing", before_db_fault), seconds=100)
        if "BookKeeperApiUnreachable" in active_alerts() or notification("BookKeeperApiUnreachable", "firing", before_db_fault):
            raise AssertionError("Database outage incorrectly generated API unreachable alert.")
        print("PASS: BookKeeperDatabaseNotReady firing delivered to local receiver, API unreachable not raised.", flush=True)
        before_db_recovery = events()
        compose(project, env, "start", "postgres")
        eventually("readiness recovery", lambda: panel("API liveness") == 1 and panel("PostgreSQL readiness") == 1)
        get_expenses(200)
        if compose(project, env, "ps", "-q", "api").stdout.strip() != api_id:
            raise AssertionError("API container changed during DB outage/recovery.")
        print("PASS: PostgreSQL readiness and application request recover without API container replacement.", flush=True)
        eventually("DB readiness resolved delivered by Alertmanager",
                   lambda: notification("BookKeeperDatabaseNotReady", "resolved", before_db_recovery), seconds=100)
        print("PASS: BookKeeperDatabaseNotReady resolved delivered to local receiver.", flush=True)

        alert_cycle("BookKeeperApiUnreachable",
                    lambda: compose(project, env, "stop", "api"),
                    lambda: compose(project, env, "start", "api"),
                    lambda: panel("API liveness") == 0,
                    lambda: all(panel(name) == 1 for name in health_names))
        # Docker may assign a different host port when an API container is restarted.
        api = port(project, env, "api", 8080)
        route = f"{api}/api/expenditures?page=1&pageSize=10"
        eventually("business readback on rebound private API port",
                   lambda: http(route, headers=bearer)[0] == 200)
        alert_cycle("BookKeeperMonitoringDataMissing",
                    lambda: compose(project, env, "stop", "blackbox"),
                    lambda: compose(project, env, "start", "blackbox"),
                    lambda: number('sum(up{job="bookkeeper-health"})') == 0,
                    lambda: all(panel(name) == 1 for name in health_names))
        # Business alerts have unit-test proof, not live high-load/P95 fault injection.
        # This run's alert events contain only predefined name/status counters.
        known = {"BookKeeperApiUnreachable", "BookKeeperDatabaseNotReady", "BookKeeperHighErrorRatio",
                 "BookKeeperHighLatency", "BookKeeperMonitoringDataMissing"}
        if any(key.rsplit(":", 1)[0] not in known or key.rsplit(":", 1)[1] not in {"firing", "resolved"}
               for key in events()):
            raise AssertionError("Unexpected local receiver event key.")
        print("PASS: local receiver retains only allowlisted alert names/status, no business payload.", flush=True)

        # Back up only the synthetic database, restore into a separate fresh database.
        # File stays inside the disposable postgres container and is removed with cleanup.
        compose(project, env, "exec", "-T", "postgres", "pg_dump", "-U", "bookkeeper_smoke",
                "-Fc", "-f", "/tmp/bookkeeper-harness.dump", "bookkeeper_smoke")
        compose(project, env, "exec", "-T", "postgres", "createdb", "-U", "bookkeeper_smoke", "bookkeeper_restore")
        compose(project, env, "exec", "-T", "postgres", "pg_restore", "-U", "bookkeeper_smoke",
                "--exit-on-error", "--no-owner", "--no-privileges", "-d", "bookkeeper_restore",
                "/tmp/bookkeeper-harness.dump")
        def fingerprint(database):
            return compose(project, env, "exec", "-T", "postgres", "psql", "-U", "bookkeeper_smoke",
                           "-d", database, "-v", "ON_ERROR_STOP=1", "-Atc",
                           "SELECT count(*) || ':' || md5(string_agg(to_jsonb(e)::text, ',' ORDER BY to_jsonb(e)::text)) FROM bookkeeper.expenditures e").stdout.strip()
        original = fingerprint("bookkeeper_smoke")
        if not original.startswith("1:") or fingerprint("bookkeeper_restore") != original:
            raise AssertionError("Restored synthetic expenditure does not match source")
        compose(project, env, "exec", "-T", "postgres", "rm", "-f", "/tmp/bookkeeper-harness.dump")
        print("PASS: PostgreSQL custom backup restored into separate DB; synthetic expenditure fingerprint matches.", flush=True)

        # Watchdog runs outside Compose, independently of Prometheus/Alertmanager.
        def watchdog():
            return subprocess.run([sys.executable, str(ROOT / "monitoring/watchdog.py"), "--project", project],
                                  cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
        eventually("host watchdog healthy baseline", lambda: watchdog().returncode == 0)
        # Use an already settled scrape window; a scrape timestamped just before
        # now can finish ingestion after the first query, causing an artificial mismatch.
        historical_time = time.time() - 15
        before = prom("query", {"query": "count(up == 1)", "time": historical_time})["result"]
        if not before:
            raise AssertionError("Missing pre-restart Prometheus history")
        monitoring = ("grafana", "prometheus", "alertmanager", "alert-receiver", "blackbox", "collector", "aspire")
        compose(project, env, "stop", *monitoring)
        failed = watchdog()
        if failed.returncode != 1 or not all(name in failed.stdout for name in monitoring):
            raise AssertionError("Independent host watchdog did not detect entire monitoring outage")
        print("PASS: entire monitoring stack stopped; host watchdog independently exits nonzero.", flush=True)
        compose(project, env, "start", *reversed(monitoring))
        eventually("host watchdog detects monitoring recovery", lambda: watchdog().returncode == 0)
        grafana = port(project, env, "grafana", 3000)
        proxy = f"{grafana}/api/datasources/proxy/uid/{DATASOURCE_UID}/api/v1"
        dashboard_url = f"{grafana}/api/dashboards/uid/{DASHBOARD_UID}"
        eventually("Grafana authenticated dashboard after restart", lambda: json_get(dashboard_url, auth).get("dashboard"))
        historical = prom("query", {"query": "count(up == 1)", "time": historical_time})["result"]
        if not historical or historical[0]["value"][1] != before[0]["value"][1]:
            raise AssertionError("Prometheus history not preserved after stop/start")
        eventually("readback after monitoring stack recovery", lambda: http(route, headers=bearer)[0] == 200)
        print("PASS: monitoring recovery, authenticated Grafana, persisted Prometheus history and API readback.", flush=True)
    except Exception:
        # Service states aid diagnosis without exposing app or telemetry payloads.
        print(compose(project, env, "ps", "-a", check=False).stdout)
        if not traffic_started:
            # Only infrastructure startup diagnostics, never raw application logs.
            diagnostics = compose(project, env, "logs", "--tail", "30", "collector", "prometheus", "grafana", "blackbox", check=False).stdout
            print(diagnostics.replace(password, "[redacted]").replace(env["BOOKKEEPER_MONITOR_JWT_KEY"], "[redacted]"))
        raise
    finally:
        compose(project, env, "down", "--volumes", "--timeout", "10", check=True)


if __name__ == "__main__":
    run()
