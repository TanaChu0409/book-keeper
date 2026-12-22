"""Prove that the real BookKeeper harness and coverage gate fail closed."""

import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
VERIFY = ROOT / "harness" / "verify.sh"


def run(command, env=None, timeout=120):
    # Deliberately retain diagnostic output only in memory. Never print raw logs.
    return subprocess.run(
        command, cwd=ROOT, env=env, text=True, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, timeout=timeout, check=False,
    )


def require_failure(result, expected, description):
    if result.returncode <= 0 or any(marker not in result.stdout for marker in expected):
        raise AssertionError(
            f"{description}: wrong exit code or diagnostic (exit {result.returncode}; output withheld)"
        )


def coverage_gate():
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "coverage.cobertura.xml"
        for covered, expected_ok in ((8000, True), (7999, False)):
            path.write_text(
                '<coverage lines-covered="' + str(covered) +
                '" lines-valid="10000" branches-covered="80" branches-valid="100">'
                '<packages><package name="BookKeeper.Api"/></packages></coverage>',
                encoding="utf-8",
            )
            outcome = run([sys.executable, str(ROOT / "harness" / "check_coverage.py"), str(path)])
            if expected_ok:
                if outcome.returncode != 0 or "80.00%" not in outcome.stdout:
                    raise AssertionError("Coverage boundary control did not pass.")
            else:
                require_failure(
                    outcome, ["79.99%", "did not reach 80% line coverage"], "Coverage gate"
                )
        print("PASS: real coverage verifier accepts 80.00% and rejects 79.99% (exit nonzero).", flush=True)


def isolated_env(db_port):
    env = {
        key: value for key, value in os.environ.items()
        if not key.upper().startswith("OTEL_") and key != "BOOKKEEPER_HARNESS_TEST_WITHHOLD_METRICS"
    }
    env.update(
        BOOKKEEPER_SMOKE_DB_PORT=str(db_port),
        OTEL_SDK_DISABLED="true",
        OTEL_EXPORTER_OTLP_ENDPOINT=f"http://127.0.0.1:{db_port}",
        OTEL_EXPORTER_OTLP_PROTOCOL="http/protobuf",
        NO_PROXY="127.0.0.1", no_proxy="127.0.0.1",
    )
    return env


def unavailable_database():
    # Bind and retain ownership of a fresh loopback TCP port without listening.
    # Connections are refused; no shared PostgreSQL service is interrupted and no
    # other process can claim the port during this check.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as closed:
        closed.bind(("127.0.0.1", 0))
        port = closed.getsockname()[1]
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.settimeout(2)
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                raise AssertionError("Fault port unexpectedly accepted a connection.")
        outcome = run(["bash", str(VERIFY), "smoke"], env=isolated_env(port))
        require_failure(
            outcome,
            ["The smoke API process exited during startup.", f"127.0.0.1:{port}", "Connection refused"],
            "PostgreSQL unavailable",
        )
    print("PASS: real API smoke test fails on a reserved non-listening PostgreSQL port.", flush=True)


def missing_metrics(db_port):
    env = isolated_env(db_port)
    # The observability entry point removes inherited OTEL_* configuration.
    env["BOOKKEEPER_HARNESS_TEST_WITHHOLD_METRICS"] = "1"
    outcome = run(["bash", str(VERIFY), "observability"], env=env)
    require_failure(
        outcome,
        [
            "PASS: created an expenditure and read the persisted data through the API.",
            "Controlled fault: withheld a valid OTLP metrics export.",
            "Missing OTLP evidence: POST HTTP duration metric, GET HTTP duration metric",
        ],
        "OTLP missing metrics",
    )
    # Do not accept any other missing signal, unrelated crash, or apparent success.
    diagnostics = [
        line for line in outcome.stdout.splitlines() if line.startswith("AssertionError: Missing OTLP evidence:")
    ]
    if diagnostics != ["AssertionError: Missing OTLP evidence: POST HTTP duration metric, GET HTTP duration metric"]:
        raise AssertionError("Unexpected additional missing telemetry evidence.")
    if "PASS: correlated OTLP" in outcome.stdout:
        raise AssertionError("Observability falsely reported success with metrics withheld.")
    print("PASS: real observability smoke fails when valid OTLP metrics are withheld; HTTP, PostgreSQL and logs were present.", flush=True)


def main():
    db_port = int(sys.argv[1])
    if not 1 <= db_port <= 65535:
        raise ValueError("invalid disposable database port")
    coverage_gate()
    unavailable_database()
    missing_metrics(db_port)


if __name__ == "__main__":
    main()
