"""Host-side monitoring check: no container, receiver, or external notification required."""
import argparse
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.request import Request, build_opener, ProxyHandler

MONITORING = ("collector", "aspire", "blackbox", "prometheus", "alertmanager", "alert-receiver", "grafana")
COMPOSE_FILE = Path(__file__).resolve().with_name("compose.yml")


def check(project):
    # Do not print Docker configuration or exception payloads containing credentials.
    def compose(*args):
        return subprocess.run(
            ["docker", "compose", "-f", str(COMPOSE_FILE), "-p", project, *args],
            check=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15,
        ).stdout.strip()

    try:
        running = set(compose("ps", "--status", "running", "--services").splitlines())
        missing = sorted(set(MONITORING) - running)
        if missing:
            return "DOWN: stopped/missing monitoring services: " + ", ".join(missing)
        binding = compose("port", "grafana", "3000")
        host, port = binding.rsplit(":", 1)
        if host != "127.0.0.1" or not 1 <= int(port) <= 65535:
            return "DOWN: unsafe Grafana binding"
        password = os.environ["BOOKKEEPER_MONITOR_GRAFANA_PASSWORD"]
        auth = "Basic " + base64.b64encode(f"admin:{password}".encode()).decode()
        opener = build_opener(ProxyHandler({}))

        def get(path):
            req = Request(f"http://{binding}{path}", headers={"Authorization": auth})
            with opener.open(req, timeout=5) as response:
                return json.load(response)

        prom = get("/api/datasources/proxy/uid/bookkeeper-prometheus/api/v1/query?query=count(up%20%3D%3D%201)")
        series = prom["data"]["result"]
        if prom["status"] != "success" or len(series) != 1 or float(series[0]["value"][1]) != 5:
            return "DOWN: required Prometheus scrape targets missing or unhealthy"
        if not isinstance(get("/api/datasources/proxy/uid/bookkeeper-alertmanager/api/v2/alerts"), list):
            return "DOWN: Alertmanager response invalid"
        return None
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return "DOWN: cannot verify Docker or authenticated monitoring endpoints"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, help="Local monitoring Compose project")
    args = parser.parse_args()
    failure = check(args.project)
    print(failure or "OK: monitoring services and authenticated endpoints available")
    return 1 if failure else 0


if __name__ == "__main__":
    sys.exit(main())
