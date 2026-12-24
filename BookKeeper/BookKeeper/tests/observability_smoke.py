"""Black-box OTLP acceptance test; captures only ephemeral synthetic data in memory."""

import argparse
import os
import re
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4

from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import ExportMetricsServiceRequest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

from expenditure_smoke import run_flow


REQUESTS = {
    "/v1/traces": ExportTraceServiceRequest,
    "/v1/metrics": ExportMetricsServiceRequest,
    "/v1/logs": ExportLogsServiceRequest,
}
MAX_BODY = 16 * 1024 * 1024


class Receiver(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, withhold_metrics=False):
        self.withhold_metrics = withhold_metrics
        self.withheld_valid_metrics = False
        super().__init__(("127.0.0.1", 0), Handler)
        self.messages = {path: [] for path in REQUESTS}
        self.lock = threading.Lock()
        self.errors = 0

    def snapshot(self):
        with self.lock:
            if self.errors:
                raise AssertionError("OTLP receiver rejected an invalid export.")
            return {path: list(messages) for path, messages in self.messages.items()}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        # Never emit telemetry contents to the console or an artifact.
        pass

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_BODY or self.path not in REQUESTS:
                raise ValueError
            if self.headers.get_content_type() != "application/x-protobuf":
                raise ValueError
            message = REQUESTS[self.path]()
            message.ParseFromString(self.rfile.read(length))
            with self.server.lock:
                if self.path == "/v1/metrics" and self.server.withhold_metrics:
                    has_http_metric = any(
                        metric.name == "http.server.request.duration" and metric.HasField("histogram")
                        for scope in scopes([message], "resource_metrics", "scope_metrics")
                        for metric in scope.metrics
                    )
                    if has_http_metric and not self.server.withheld_valid_metrics:
                        self.server.withheld_valid_metrics = True
                        print("Controlled fault: withheld a valid OTLP metrics export.", flush=True)
                else:
                    self.server.messages[self.path].append(message)
        except Exception:
            with self.server.lock:
                self.server.errors += 1
            self.send_error(400)
            return

        # An empty protobuf Export*ServiceResponse represents full success.
        self.send_response(200)
        self.send_header("Content-Type", "application/x-protobuf")
        self.send_header("Content-Length", "0")
        self.end_headers()


def attrs(items):
    return {item.key: item.value.string_value for item in items}


def scopes(messages, resource_field, scope_field):
    for message in messages:
        for resource in getattr(message, resource_field):
            if attrs(resource.resource.attributes).get("service.name") == "BookKeeper.Api":
                yield from getattr(resource, scope_field)


def missing_checks(snapshot, trace_ids):
    spans = [
        (scope.scope.name, span)
        for scope in scopes(snapshot["/v1/traces"], "resource_spans", "scope_spans")
        for span in scope.spans
    ]
    logs = [
        (scope.scope.name, record)
        for scope in scopes(snapshot["/v1/logs"], "resource_logs", "scope_logs")
        for record in scope.log_records
    ]
    metrics = [
        metric
        for scope in scopes(snapshot["/v1/metrics"], "resource_metrics", "scope_metrics")
        for metric in scope.metrics
        if metric.name == "http.server.request.duration" and metric.HasField("histogram")
    ]
    missing = []
    for method, trace_id in trace_ids.items():
        trace = bytes.fromhex(trace_id)
        server_spans = [
            span for _, span in spans
            if span.trace_id == trace and span.kind == 2
            and attrs(span.attributes).get("http.request.method") == method
            and attrs(span.attributes).get("http.route", "").lstrip("/").startswith("api/expenditures")
        ]
        if len(server_spans) != 1:
            missing.append(f"{method} HTTP server span")
            continue
        server = server_spans[0]
        ids = {server.span_id}
        # Allow intermediate instrumented activities, but require actual ancestry.
        while True:
            children = {
                span.span_id for _, span in spans
                if span.trace_id == trace and span.parent_span_id in ids
            }
            if children <= ids:
                break
            ids |= children
        if not any(
            scope.startswith("Npgsql") and span.trace_id == trace and span.kind == 3
            and span.span_id in ids - {server.span_id}
            for scope, span in spans
        ):
            missing.append(f"{method} PostgreSQL child span")
        if not any(
            record.trace_id == trace and record.span_id == server.span_id
            and scope == "Microsoft.AspNetCore.Routing.EndpointMiddleware"
            and "Executed endpoint" in record.body.string_value
            for scope, record in logs
        ):
            missing.append(f"{method} correlated endpoint completion log")
        route = attrs(server.attributes)["http.route"]
        if not any(
            point.count > 0 and attrs(point.attributes).get("http.route") == route
            and attrs(point.attributes).get("http.request.method") == method
            for metric in metrics for point in metric.histogram.data_points
        ):
            missing.append(f"{method} HTTP duration metric")
    return missing


def any_values(message):
    # AnyValue can carry structured numeric business data as well as strings.
    if message.DESCRIPTOR.full_name == "opentelemetry.proto.common.v1.AnyValue":
        field = message.WhichOneof("value")
        if field in {"int_value", "double_value"}:
            yield getattr(message, field)
    for field, value in message.ListFields():
        if field.message_type:
            children = value if field.label == field.LABEL_REPEATED else [value]
            for child in children:
                yield from any_values(child)


def assert_private(snapshot, markers):
    # Serialized protobuf retains UTF-8 string values. Check *all* three signals,
    # including resource/scope attributes, events and logs from startup and auth.
    markers = [value.encode() for value in markers if value]
    for path, messages in snapshot.items():
        for message in messages:
            raw = message.SerializeToString()
            if any(marker in raw for marker in markers) or 876543219 in any_values(message):
                raise AssertionError(f"Unexpected synthetic private data in {path}; payload withheld.")


def wait_for_binding(process, api_log):
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("BookKeeper exited during startup (API log withheld).")
        with open(api_log.name, "rb") as reader:
            match = re.search(rb"Now listening on: http://127\.0\.0\.1:([0-9]+)", reader.read())
        if match:
            return int(match.group(1))
        time.sleep(0.2)
    raise RuntimeError("BookKeeper did not bind a loopback port in 45 seconds.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("db_port", type=int)
    parser.add_argument("--withhold-metrics", action="store_true",
                        help="Negative-test fault: acknowledge but withhold metrics from validation")
    args = parser.parse_args()
    if not 1 <= args.db_port <= 65535:
        parser.error("invalid test DB port")
    receiver = Receiver(withhold_metrics=args.withhold_metrics)
    worker = threading.Thread(target=receiver.serve_forever, daemon=True)
    worker.start()
    # Never inherit external OTLP destinations, credentials, sampling or resource overrides.
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("OTEL_")}
    signing_key = uuid4().hex + uuid4().hex
    env.update(
        DOTNET_ENVIRONMENT="Development", ASPNETCORE_ENVIRONMENT="Development",
        ConnectionStrings__Database=f"Host=127.0.0.1;Port={args.db_port};Database=bookkeeper_smoke;Username=bookkeeper_smoke;Password=ci-smoke-only",
        Jwt__Key=signing_key,
        OTEL_EXPORTER_OTLP_ENDPOINT=f"http://127.0.0.1:{receiver.server_port}",
        OTEL_EXPORTER_OTLP_PROTOCOL="http/protobuf",
        OTEL_TRACES_SAMPLER="always_on",
        OTEL_BSP_SCHEDULE_DELAY="100",
        OTEL_BLRP_SCHEDULE_DELAY="100",
        OTEL_METRIC_EXPORT_INTERVAL="1000",
        NO_PROXY="127.0.0.1", no_proxy="127.0.0.1",
    )
    trace_ids = {method: uuid4().hex for method in ("POST", "GET")}
    try:
        with tempfile.NamedTemporaryFile() as api_log:
            process = subprocess.Popen(
                ["dotnet", "bin/Release/net10.0/BookKeeper.Api.dll",
                 "--urls=http://127.0.0.1:0", "--Logging:LogLevel:Microsoft.Hosting.Lifetime=Information"],
                cwd="BookKeeper.Api", env=env, stdout=api_log, stderr=subprocess.STDOUT,
            )
            try:
                port = wait_for_binding(process, api_log)
                markers = run_flow(f"http://127.0.0.1:{port}", trace_ids)
                deadline = time.monotonic() + (10 if args.withhold_metrics else 30)
                while True:
                    snapshot = receiver.snapshot()
                    assert_private(snapshot, [*markers, signing_key])
                    missing = missing_checks(snapshot, trace_ids)
                    if not missing:
                        break
                    if process.poll() is not None or time.monotonic() >= deadline:
                        raise AssertionError("Missing OTLP evidence: " + ", ".join(missing))
                    time.sleep(0.25)
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                        raise RuntimeError("BookKeeper failed to shut down cleanly.")
            # Include the final exporter flush, not only the first successful snapshot.
            assert_private(receiver.snapshot(), [*markers, signing_key])
        print("PASS: correlated OTLP HTTP/PostgreSQL spans, HTTP metrics and endpoint logs; no synthetic private sentinels found.")
    finally:
        receiver.shutdown()
        receiver.server_close()
        worker.join(timeout=2)


if __name__ == "__main__":
    main()
