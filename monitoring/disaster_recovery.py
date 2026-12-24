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

PREVIOUS = "7415210375791d01b49c314baa8e67a0f2c7b230"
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
    # Roll back application/configuration, not security-patched or persistent storage engines.
    # Use the current exact image for each original service; never mount upgraded data in older engines.
    pattern = re.compile(r"^(    image: )([^\s#]+)$", re.MULTILINE)
    current = (ROOT / "monitoring/compose.yml").read_text(encoding="utf-8")
    # Derived images preserve the same application and distro, with OS fixes only.
    local_repositories = {"bookkeeper-local/python": "python", "bookkeeper-local/grafana": "grafana/grafana"}
    current_images = {local_repositories.get(image.rsplit(":",1)[0], image.rsplit(":",1)[0]): image
                      for _,image in pattern.findall(current)}
    old_images = {image.rsplit(":",1)[0] for _,image in pattern.findall(previous)}
    if not old_images or old_images != set(current_images):
        raise AssertionError("Rollback service images differ; review compatibility explicitly")
    def patched_image(match):
        image = current_images[match[2].rsplit(":",1)[0]]
        # Current project has already built these; never pull a similarly named registry image.
        return match[1] + image + ("\n    pull_policy: never" if image.startswith("bookkeeper-local/") else "")
    return pattern.sub(patched_image, previous)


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
            subprocess.run(["dotnet", "build", str(old_api / "BookKeeper.Api.csproj"), "-c", "Release"],
                           cwd=old_api, check=True, timeout=180, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            old_artifact = old_api / "bin/Release/net8.0"
            if not (old_artifact / "BookKeeper.Api.dll").is_file():
                raise AssertionError("Previous application artifact missing")
            previous = previous.replace(
                "../BookKeeper/BookKeeper/BookKeeper.Api/bin/Release/net8.0:/app:ro",
                json.dumps(str(old_artifact) + ":/app:ro"))
            compose(source, env, "up", "-d", timeout=360)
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
            history_at = time.time()
            historical = history(source_grafana, history_at)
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
                if count(target, env) != 1 or second[3] in json.dumps(json_get(api + path, bearer)):
                    raise AssertionError("Unexpected recovered record count or post-backup expenditure")
                eventually("current restored monitoring operational", lambda: history(grafana)
                           and float(history(grafana)[0]["value"][1]) == 5)

            validate_recovery()
            print(f"PASS: fresh independent storage restored PostgreSQL, persisted Grafana config/login and historical Prometheus samples; RTO {time.monotonic()-fault_at:.2f}s, backup age at loss {fault_at-backup_at:.2f}s, RPO one post-backup synthetic expenditure lost (2 -> 1).", flush=True)

            # Rollback actual previous compatible compose revision against the recovered volumes.
            # --project-directory fixes relative bind paths to the existing monitoring directory.
            old_path = directory / "previous-compose.yml"
            old_path.write_text(previous)
            subprocess.run(["docker", "compose", "-p", target, "--project-directory", str(ROOT / "monitoring"),
                            "-f", str(old_path), "up", "-d", "--force-recreate"],
                           env=env, check=True, timeout=240, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            validate_recovery()
            print(f"PASS: real prior compatible API build and Compose settings on current patched images; revision {PREVIOUS[:12]} rollback retains recovered data and monitoring.", flush=True)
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
