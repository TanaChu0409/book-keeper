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
