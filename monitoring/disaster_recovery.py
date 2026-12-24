"""Destructive rehearsal ONLY on randomly named, synthetic Compose projects."""
import base64
from hashlib import sha256
import json
import os
import re
from pathlib import Path
import subprocess
import tempfile
import tarfile
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

from verify import ROOT, compose, eventually, http, json_get, port, run_flow, DATASOURCE_UID, DASHBOARD_UID

PREVIOUS = "1ef0d4ecc45cbd009b8d0b6f083e7fee24915dad"
ROLLBACK_SDK = "mcr.microsoft.com/dotnet/sdk:8.0.428"
ROLLBACK_RUNTIME = "mcr.microsoft.com/dotnet/aspnet:8.0.34"
ARCHIVER = "bookkeeper-local/python:3.12.16-alpine3.25-security1"
VOLUMES = ("prometheus_data", "grafana_data")


def docker(*args, **kwargs):
    return subprocess.run(["docker", *args], check=True, timeout=120, **kwargs)


def volume(project, name):
    expected = f"{project}_{name}"
    labels = json.loads(docker("volume", "inspect", "--format", "{{json .Labels}}", expected,
                               capture_output=True, text=True).stdout)
    if labels.get("com.docker.compose.project") != project or labels.get("com.docker.compose.volume") != name:
        raise AssertionError("Unexpected volume ownership")
    return expected


def archive(project, name, path, restore=False):
    mount = f"type=volume,source={volume(project, name)},target=/data"
    if restore:
        with path.open("rb") as stream:
            docker("run", "--rm", "-i", "--network", "none", "--mount", mount, ARCHIVER,
                   "tar", "-xpf", "-", "-C", "/data", stdin=stream, stdout=subprocess.DEVNULL)
    else:
        with path.open("wb") as stream:
            docker("run", "--rm", "--network", "none", "--mount", mount + ",readonly", ARCHIVER,
                   "tar", "-cpf", "-", "-C", "/data", ".", stdout=stream)


def digest(path):
    with path.open("rb") as stream:
        return sha256(stream.read()).hexdigest()


def exec_binary(project, env, *args, **kwargs):
    # Keep binary backup and credentials out of command logs.
    return subprocess.run(
        ["docker", "compose", "-p", project, "-f", str(ROOT / "monitoring/compose.yml"), "exec", "-T", "postgres", *args],
        env=env, check=True, timeout=120, **kwargs)


def count(project, env):
    return int(compose(project, env, "exec", "-T", "postgres", "psql", "-U", "bookkeeper_smoke",
                       "-d", "bookkeeper_smoke", "-v", "ON_ERROR_STOP=1", "-Atc",
                       "SELECT count(*) FROM bookkeeper.expenditures").stdout.strip())


def check_compatible_previous():
    # Real earlier Git revision, not a fabricated rollback configuration.
    # Require identical schema migrations/DB configuration and mounted monitoring configs.
    paths = ["BookKeeper/BookKeeper/BookKeeper.Api/Migrations", "BookKeeper/BookKeeper/BookKeeper.Api/Database", "monitoring/collector.yml", "monitoring/prometheus.yml",
             "monitoring/alerts.yml", "monitoring/alerts.test.yml", "monitoring/blackbox.yml",
             "monitoring/alertmanager.yml", "monitoring/alert_receiver.py", "monitoring/grafana"]
    subprocess.run(["git", "diff", "--quiet", PREVIOUS, "HEAD", "--", *paths], cwd=ROOT, check=True)
    previous = subprocess.run(["git", "show", f"{PREVIOUS}:monitoring/compose.yml"],
                              cwd=ROOT, check=True, capture_output=True, text=True).stdout
    # The exact previous .NET 8 application requires its original runtime. Only the
    # API runtime and its output mount may differ; keep every persistent engine unchanged.
    current = (ROOT / "monitoring/compose.yml").read_text(encoding="utf-8")
    expected = previous.replace(ROLLBACK_RUNTIME, "mcr.microsoft.com/dotnet/aspnet:10.0.16").replace(
        "/bin/Release/net8.0:", "/bin/Release/net10.0:")
    if current != expected:
        raise AssertionError("Unexpected Compose change; review rollback compatibility explicitly")
    return previous


def previous_up(project, env, old_path):
    subprocess.run(["docker", "compose", "-p", project, "--project-directory", str(ROOT / "monitoring"),
                    "-f", str(old_path), "up", "-d", "--force-recreate"],
                   env=env, check=True, timeout=360, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def schema_digest(project, env):
    schema = compose(project, env, "exec", "-T", "postgres", "pg_dump", "-U", "bookkeeper_smoke",
                     "--schema-only", "--no-owner", "--no-privileges", "bookkeeper_smoke").stdout
    lines = [line for line in schema.splitlines() if not line.startswith(("\\restrict ", "\\unrestrict "))]
    if not any("CREATE TABLE" in line for line in lines):
        raise AssertionError("Expected nonempty database schema dump")
    return sha256("\n".join(lines).encode()).hexdigest()


def run():
    previous = check_compatible_previous()
    nonce = uuid4().hex[:16]
    source, target = f"bookkeeper-dr-src-{nonce}", f"bookkeeper-dr-dst-{nonce}"
    password = uuid4().hex + uuid4().hex
    env = dict(os.environ, BOOKKEEPER_MONITOR_GRAFANA_PASSWORD=password,
               BOOKKEEPER_MONITOR_JWT_KEY=uuid4().hex + uuid4().hex,
               NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")
    os.environ.update(NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")
    auth = {"Authorization": "Basic " + base64.b64encode(f"admin:{password}".encode()).decode()}
    extra_uid = "dr-recovery-" + nonce
    try:
        with tempfile.TemporaryDirectory(prefix="bookkeeper-dr-") as folder:
            directory = Path(folder)
            # Build actual previous application revision, rather than running new code under old config.
            archive_path = directory / "previous-source.tar"
            subprocess.run(["git", "archive", "--format=tar", "-o", str(archive_path), PREVIOUS, "BookKeeper"],
                           cwd=ROOT, check=True, timeout=60)
            with tarfile.open(archive_path) as archive_file:
                archive_file.extractall(directory, filter="data")
            old_api = directory / "BookKeeper/BookKeeper/BookKeeper.Api"
            build = subprocess.run(["docker", "run", "--rm", "--user", f"{os.getuid()}:{os.getgid()}",
                            "--mount", f"type=bind,source={directory},target=/source",
                            "-e", "HOME=/tmp", "-e", "DOTNET_CLI_HOME=/tmp", "-e", "NUGET_PACKAGES=/tmp/nuget",
                            "-e", "XDG_DATA_HOME=/tmp", "-e", "DOTNET_NOLOGO=1",
                            "-w", "/source/BookKeeper/BookKeeper/BookKeeper.Api", ROLLBACK_SDK,
                            "dotnet", "build", "BookKeeper.Api.csproj", "-c", "Release"],
                           timeout=360, capture_output=True, text=True)
            if build.returncode:
                # Only categorical build diagnostics, never print environment, sources or credentials.
                diagnostics = build.stdout + build.stderr
                codes = sorted(set(re.findall(r"\\b(?:NU|MSB|NETSDK|CS|IDE|CA|S)\\d{4,5}\\b", diagnostics)))
                categories = [label for label in ("Permission denied", "Access to the path", "Unable to load the service index",
                                                   "No such file", "UnauthorizedAccessException", "not found", "not supported") if label in diagnostics]
                raise RuntimeError(f"Previous SDK build failed: exit={build.returncode}, diagnostics={codes}, categories={categories}")
            old_artifact = old_api / "bin/Release/net8.0"
            if not (old_artifact / "BookKeeper.Api.dll").is_file():
                raise AssertionError("Previous application artifact missing")
            previous = previous.replace(
                "../BookKeeper/BookKeeper/BookKeeper.Api/bin/Release/net8.0:/app:ro",
                json.dumps(str(old_artifact) + ":/app:ro"))
            old_path = directory / "previous-compose.yml"
            old_path.write_text(previous)
            previous_up(source, env, old_path)
            source_api = port(source, env, "api", 8080)
            source_grafana = port(source, env, "grafana", 3000)
            # Kestrel may reset early connections while the fresh API initializes.
            eventually("source API ready for synthetic writes", lambda: http(source_api + "/health/ready")[0] == 200)
            first = run_flow(source_api)
            bearer = {"Authorization": "Bearer " + first[4]}
            path = "/api/expenditures?page=1&pageSize=10"
            expected = json_get(source_api + path, bearer)
            if first[3] not in json.dumps(expected) or count(source, env) != 1:
                raise AssertionError("Synthetic baseline expenditure absent")
            before_schema = schema_digest(source, env)
            compose(source, env, "up", "-d", "--force-recreate", timeout=360)
            source_api = port(source, env, "api", 8080)
            source_grafana = port(source, env, "grafana", 3000)
            eventually("upgraded API ready", lambda: http(source_api + "/health/ready")[0] == 200)
            eventually("old expenditure readable after upgrade", lambda: json_get(source_api + path, bearer) == expected)
            if count(source, env) != 1 or schema_digest(source, env) != before_schema:
                raise AssertionError("Database schema/data unexpectedly changed by framework upgrade")
            print("PASS: existing .NET 8 database and authenticated expenditure survive actual .NET 10 upgrade without schema changes.", flush=True)
            eventually("initial Grafana configuration",
                       lambda: json_get(source_grafana + "/api/dashboards/uid/" + DASHBOARD_UID, auth).get("dashboard"))
            body = json.dumps({"dashboard": {"id": None, "uid": extra_uid, "title": "Synthetic DR persistent dashboard",
                                             "schemaVersion": 39, "panels": []}, "overwrite": False}).encode()
            request = Request(source_grafana + "/api/dashboards/db", data=body,
                              headers={**auth, "Content-Type": "application/json"}, method="POST")
            with urlopen(request, timeout=10) as response:
                if response.status != 200:
                    raise AssertionError("Could not create persistent synthetic dashboard")
            def history(grafana, timestamp=None):
                params = {"query": "count(up == 1)"}
                if timestamp is not None:
                    params["time"] = timestamp
                result = json_get(f"{grafana}/api/datasources/proxy/uid/{DATASOURCE_UID}/api/v1/query?{urlencode(params)}", auth)
                return result["data"]["result"]

            eventually("source monitoring scrape history", lambda: history(source_grafana)
                       and float(history(source_grafana)[0]["value"][1]) == 5)
            eventually("settled monitoring history", lambda: history(source_grafana, time.time() - 15)
                       and float(history(source_grafana, time.time() - 15)[0]["value"][1]) == 5)
            history_at = time.time() - 15
            historical = history(source_grafana, history_at)
            if not historical or float(historical[0]["value"][1]) != 5:
                raise AssertionError("Expected persisted healthy historical sample")
            # Freeze writers before archiving Prometheus and Grafana files; PostgreSQL uses a consistent logical snapshot.
            compose(source, env, "stop", "grafana", "prometheus")
            dump = directory / "database.dump"
            with dump.open("wb") as stream:
                exec_binary(source, env, "pg_dump", "-U", "bookkeeper_smoke", "-Fc", "bookkeeper_smoke", stdout=stream)
            backup_at = time.monotonic()
            archives = {name: directory / (name + ".tar") for name in VOLUMES}
            for name, file in archives.items():
                archive(source, name, file)
            hashes = {file: digest(file) for file in [dump, *archives.values()]}
            # Commit another real expenditure after the snapshot to verify expected RPO data loss.
            second = run_flow(source_api)
            if count(source, env) != 2:
                raise AssertionError("Post-backup expenditure was not persisted")
            source_volumes = [volume(source, name) for name in ("monitoring_db", *VOLUMES)]
            fault_at = time.monotonic()
            compose(source, env, "down", "--volumes", "--timeout", "10")
            for name in source_volumes:
                result = subprocess.run(["docker", "volume", "inspect", name], capture_output=True)
                if result.returncode == 0:
                    raise AssertionError("Source storage survived simulated complete loss")
            print("PASS: original synthetic environment and source data volumes removed; archived backup remains.", flush=True)

            # Fresh project storage must not share volumes with the removed source.
            compose(target, env, "create", timeout=180)
            for name in ("monitoring_db", *VOLUMES):
                if volume(target, name) in source_volumes:
                    raise AssertionError("Recovery storage is not independent")
            if any(digest(file) != expected_hash for file, expected_hash in hashes.items()):
                raise AssertionError("Backup checksum mismatch")
            for name, file in archives.items():
                archive(target, name, file, restore=True)
            compose(target, env, "up", "-d", "--wait", "--wait-timeout", "60", "postgres")
            with dump.open("rb") as stream:
                exec_binary(target, env, "pg_restore", "-U", "bookkeeper_smoke", "--exit-on-error",
                            "--no-owner", "--no-privileges", "-d", "bookkeeper_smoke", stdin=stream)
            compose(target, env, "up", "-d", timeout=360)

            def validate_recovery():
                api = port(target, env, "api", 8080)
                grafana = port(target, env, "grafana", 3000)
                eventually("restored business readback", lambda: json_get(api + path, bearer) == expected)
                dashboard = grafana + "/api/dashboards/uid/" + extra_uid
                eventually("restored persisted Grafana dashboard",
                           lambda: json_get(dashboard, auth)["dashboard"]["title"] == "Synthetic DR persistent dashboard")
                if http(dashboard)[0] != 401:
                    raise AssertionError("Restored Grafana permits anonymous dashboard")
                eventually("restored provisioned Grafana configuration",
                           lambda: json_get(grafana + "/api/dashboards/uid/" + DASHBOARD_UID, auth).get("dashboard"))
                eventually("restored Prometheus historical sample", lambda: history(grafana, history_at) == historical)
                if schema_digest(target, env) != before_schema:
                    raise AssertionError("Recovered/rolled-back database schema changed")
                if count(target, env) != 1 or second[3] in json.dumps(json_get(api + path, bearer)):
                    raise AssertionError("Unexpected recovered record count or post-backup expenditure")
                eventually("current restored monitoring operational", lambda: history(grafana)
                           and float(history(grafana)[0]["value"][1]) == 5)

            validate_recovery()
            print(f"PASS: fresh independent storage restored PostgreSQL, persisted Grafana config/login and historical Prometheus samples; RTO {time.monotonic()-fault_at:.2f}s, backup age at loss {fault_at-backup_at:.2f}s, RPO one post-backup synthetic expenditure lost (2 -> 1).", flush=True)

            # Rollback actual previous compatible compose revision against the recovered volumes.
            # --project-directory fixes relative bind paths to the existing monitoring directory.
            previous_up(target, env, old_path)
            validate_recovery()
            print(f"PASS: real prior .NET 8 API build and runtime with unchanged persistent engines; revision {PREVIOUS[:12]} rollback retains recovered data and monitoring.", flush=True)
            compose(target, env, "up", "-d", "--force-recreate", timeout=240)
            validate_recovery()
            print("PASS: reapply current Compose revision after rollback; restored state still readable.", flush=True)
    finally:
        try:
            compose(source, env, "down", "--volumes", "--timeout", "10")
        finally:
            compose(target, env, "down", "--volumes", "--timeout", "10")


if __name__ == "__main__":
    run()
