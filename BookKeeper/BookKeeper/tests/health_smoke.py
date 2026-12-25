"""Probe the real Production-mode API with isolated PostgreSQL endpoints."""

import argparse
from contextlib import contextmanager
import os
import re
import socket
import subprocess
import tempfile
import time
from urllib.error import HTTPError
from urllib.request import urlopen
from uuid import uuid4


@contextmanager
def api(db_port, otlp_port):
    env = {
        key: value for key, value in os.environ.items()
        if not key.upper().startswith("OTEL_")
    }
    env.update(
        DOTNET_ENVIRONMENT="Production",
        ASPNETCORE_ENVIRONMENT="Production",
        ConnectionStrings__Database=(
            f"Host=127.0.0.1;Port={db_port};Database=bookkeeper_smoke;"
            "Username=bookkeeper_smoke;Password=ci-smoke-only"
        ),
        Jwt__Key=uuid4().hex + uuid4().hex,
        OTEL_SDK_DISABLED="true",
        OTEL_EXPORTER_OTLP_ENDPOINT=f"http://127.0.0.1:{otlp_port}",
        OTEL_EXPORTER_OTLP_PROTOCOL="http/protobuf",
        NO_PROXY="127.0.0.1", no_proxy="127.0.0.1",
    )
    # Production does not run the Development migrations on startup, so an
    # unavailable dependency cannot prevent probing the running HTTP process.
    with tempfile.NamedTemporaryFile() as log:
        process = subprocess.Popen(
            ["dotnet", "bin/Release/net10.0/BookKeeper.Api.dll",
             "--urls=http://127.0.0.1:0", "--Logging:LogLevel:Microsoft.Hosting.Lifetime=Information"],
            cwd="BookKeeper.Api", env=env, stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline and process.poll() is None:
                with open(log.name, "rb") as reader:
                    match = re.search(rb"Now listening on: http://127\.0\.0\.1:([0-9]+)", reader.read())
                if match:
                    break
                time.sleep(0.1)
            else:
                raise AssertionError("API failed to bind loopback in Production mode; diagnostic contents withheld.")
            yield f"http://127.0.0.1:{int(match.group(1))}"
            if process.poll() is not None:
                raise AssertionError("API exited after a health probe.")
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                    raise RuntimeError("API did not shut down cleanly.")


def probe(base_url, route, status, body):
    started = time.monotonic()
    try:
        response = urlopen(f"{base_url}{route}", timeout=7)
    except HTTPError as error:
        response = error
    with response:
        actual_body = response.read()
        if response.code != status or actual_body != body:
            raise AssertionError(f"{route}: expected {status} and minimal status body, got {response.code}; body withheld.")
        if "no-store" not in response.headers.get("Cache-Control", "").lower():
            raise AssertionError(f"{route}: health result must not be cached.")
    return time.monotonic() - started


def assert_unavailable(port, otlp_port):
    with api(port, otlp_port) as url:
        probe(url, "/health/live", 200, b"Healthy")
        elapsed = probe(url, "/health/ready", 503, b"Unhealthy")
        # Leave plenty of room for scheduling jitter while ensuring the HTTP
        # response beats the client timeout and the provider's default 30s budget.
        if elapsed >= 6:
            raise AssertionError("Readiness did not return the dependency failure within 6 seconds.")
        probe(url, "/health/live", 200, b"Healthy")
        return elapsed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("db_port", type=int)
    args = parser.parse_args()
    if not 1 <= args.db_port <= 65535:
        parser.error("invalid disposable database port")
    with socket.socket() as no_export, socket.socket() as refused, socket.socket() as stalled:
        # Hold each ephemeral port throughout the test, so another process cannot
        # claim it. No test stops or reconfigures the actual PostgreSQL service.
        for server in (no_export, refused, stalled):
            server.bind(("127.0.0.1", 0))
        otlp_port = no_export.getsockname()[1]
        with api(args.db_port, otlp_port) as url:
            probe(url, "/health/live", 200, b"Healthy")
            probe(url, "/health/ready", 200, b"Healthy")
        print("PASS: live and ready are both HTTP 200 against real PostgreSQL.")

        elapsed = assert_unavailable(refused.getsockname()[1], otlp_port)
        print(f"PASS: refused database -> ready HTTP 503 in {elapsed:.2f}s, live remains HTTP 200.")

        # TCP connection can succeed but no PostgreSQL handshake is ever sent.
        stalled.listen(4)
        elapsed = assert_unavailable(stalled.getsockname()[1], otlp_port)
        print(f"PASS: stalled database handshake -> ready HTTP 503 in {elapsed:.2f}s, live remains HTTP 200.")


if __name__ == "__main__":
    main()
