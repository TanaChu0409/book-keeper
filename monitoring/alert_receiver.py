"""Local-only synthetic notification sink; never forwards or logs raw payloads."""
from collections import Counter
from http.server import BaseHTTPRequestHandler, HTTPServer
import json

NAMES = {
    "BookKeeperApiUnreachable", "BookKeeperDatabaseNotReady",
    "BookKeeperHighErrorRatio", "BookKeeperHighLatency", "BookKeeperMonitoringDataMissing",
}
events = Counter()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def respond(self, code, data):
        content = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        if self.path != "/events":
            self.respond(404, {})
            return
        self.respond(200, dict(events))

    def do_POST(self):
        if self.path != "/alerts":
            self.respond(404, {})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 65536:
                raise ValueError()
            alerts = json.loads(self.rfile.read(length))["alerts"]
            validated = []
            for alert in alerts:
                name, status = alert["labels"]["alertname"], alert["status"]
                if name not in NAMES or status not in {"firing", "resolved"}:
                    raise ValueError()
                validated.append((name, status))
            for name, status in validated:
                # Store only a bounded set of known alert/status counters.
                events[f"{name}:{status}"] += 1
            self.respond(200, {})
        except (ValueError, KeyError, TypeError):
            self.respond(400, {})


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
