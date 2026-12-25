"""Report current public advisory findings; never treats a failed scanner as clean."""
import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from uuid import uuid4

from verify import ROOT
from disaster_recovery import ROLLBACK_RUNTIME, ROLLBACK_SDK_VERSION
HISTORICAL_SDK_IMAGE = f"mcr.microsoft.com/dotnet/sdk:{ROLLBACK_SDK_VERSION}"

TRIVY = "ghcr.io/aquasecurity/trivy:0.77.0"
# Runtime images derived only from same-distro upstream images; keep the build inputs
# in the inventory but do not count their duplicated findings as final runtime exposure.
DERIVED = {
    "bookkeeper-local/grafana:12.4.17-alpine-security1": ("grafana/grafana:12.4.17", "grafana", {"busybox", "busybox-binsh", "ssl_client", "libcrypto3", "libssl3"}),
    "bookkeeper-local/python:3.12.16-alpine3.25-security1": ("python:3.12.16-alpine3.25", "python", {"busybox", "busybox-binsh", "ssl_client", "sqlite-libs"}),
}


def scan_image(ref, cache):
    common = ["docker", "run", "--rm", "-v", f"{cache}:/root/.cache/trivy"]
    options = ["image", "--scanners", "vuln", "--severity", "HIGH,CRITICAL", "--format", "json", "--timeout", "3m"]
    if ref not in DERIVED:
        return call(common + [TRIVY] + options + ["--image-src", "remote", ref]), None
    _, directory, _ = DERIVED[ref]
    # Rebuild from the checked-out Dockerfile (using normal cache). No local Docker socket
    # is mounted in Trivy; export only the selected image, never application/user volumes.
    build = call(["docker", "build", "-t", ref, str(ROOT / "monitoring/images" / directory)])
    if build.returncode:
        raise ValueError(f"Patched image build failed (exit {build.returncode})")
    inspection = call(["docker", "image", "inspect", ref])
    if inspection.returncode:
        raise ValueError("Patched image inspection failed")
    inspected = json.loads(inspection.stdout)[0]
    image_id = inspected["Id"]
    layers = inspected.get("RootFS", {}).get("Layers")
    if not image_id.startswith("sha256:") or not layers or not all(re.fullmatch(r"sha256:[0-9a-f]{64}", layer) for layer in layers):
        raise ValueError("Patched image has no valid filesystem layer identity")
    with tempfile.TemporaryDirectory(prefix="bookkeeper-audit-") as folder:
        image_tar = Path(folder) / "image.tar"
        save = call(["docker", "save", "-o", str(image_tar), image_id])
        if save.returncode:
            raise ValueError(f"Patched image export failed (exit {save.returncode})")
        scanned = call(common + ["--mount", f"type=bind,src={image_tar},dst=/scan/image.tar,readonly", TRIVY] + options + ["--input", "/scan/image.tar"])
    if scanned.returncode:
        # Docker/Trivy infrastructure diagnostics only; do not print scanner findings JSON.
        print(f"Patched image archive scan failed (exit {scanned.returncode}): {scanned.stderr[-500:]}", flush=True)
        raise ValueError("Patched image archive scan failed")
    report = json.loads(scanned.stdout)
    metadata = report.get("Metadata", {})
    scanned_id = metadata.get("ImageID")
    scanned_layers = metadata.get("DiffIDs") or metadata.get("ImageConfig", {}).get("rootfs", {}).get("diff_ids")
    # Docker archive transport can normalize config metadata. Vulnerability inventory must
    # match the exact ordered, uncompressed root filesystem layer digests (not merely tags).
    if not scanned_layers or scanned_layers != layers:
        print(f"Patched image filesystem mismatch: built ID={image_id}, scanned ID={scanned_id}, layer counts={len(layers)}/{len(scanned_layers or [])}", flush=True)
        raise ValueError("Patched image scan did not match built filesystem layers")
    return scanned, {"local_image_id":image_id, "scanner_image_id":scanned_id,
                     "filesystem_layer_count":len(layers), "filesystem_layers_verified":True}


def call(args, timeout=240):
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)


def run():
    output = ROOT / "artifacts/security"
    output.mkdir(parents=True, exist_ok=True)
    summary = {"checked_at_utc":datetime.datetime.now(datetime.timezone.utc).isoformat(),
               "nuget":{}, "images":{}, "policy":"inventory/report-only findings; scanner failures or known targeted OS patch regressions fail CI"}
    unavailable = False
    patch_regression = False
    findings = []
    project_results = {}
    for name in ("BookKeeper.Api","BookKeeper.Api.Tests"):
        project = ROOT / "BookKeeper/BookKeeper" / name / (name+".csproj")
        try:
            # The solution also includes a Docker Compose dcproj; audit each actual NuGet project.
            inventory = call(["dotnet","list",str(project),"package","--include-transitive","--format","json","--output-version","1"])
            result = call(["dotnet","list",str(project),"package","--vulnerable","--include-transitive","--format","json","--output-version","1"])
            for scanned in (inventory,result):
                diagnostics = scanned.stderr + scanned.stdout
                if scanned.returncode or "NU1900" in diagnostics or "NU1905" in diagnostics:
                    print(f"NuGet {name}: command/feed unavailable (returncode {scanned.returncode})",flush=True)
                    raise ValueError("NuGet advisory/inventory unavailable")
            graph = json.loads(inventory.stdout)
            report = json.loads(result.stdout)
            if not graph.get("projects") or str(report.get("version"))!="1" or not isinstance(report.get("projects"),list):
                raise ValueError("Invalid NuGet JSON report")
            for item in report["projects"]:
                for framework in item.get("frameworks",[]):
                    for group in ("topLevelPackages","transitivePackages"):
                        for package in framework.get(group,[]):
                            for vuln in package.get("vulnerabilities",[]):
                                findings.append({"project":name,"kind":group,"package":package.get("id"),
                                                 "version":package.get("resolvedVersion"),"severity":vuln.get("severity"),
                                                 "advisory":vuln.get("advisoryurl") or vuln.get("advisoryUrl")})
            (output/(name+"-nuget.json")).write_text(json.dumps(report,indent=2))
            project_findings = [row for row in findings if row["project"]==name]
            project_results[name]={"status":"findings" if project_findings else "no_findings",
                                    "advisory_entries":len(project_findings)}
        except (ValueError,OSError,subprocess.TimeoutExpired) as error:
            project_results[name]={"status":"unavailable","reason":type(error).__name__}
            unavailable=True
    (output/"nuget-findings.json").write_text(json.dumps(findings,indent=2))
    summary["nuget"]={"status":"unavailable" if any(x["status"]=="unavailable" for x in project_results.values()) else
                      ("findings" if findings else "no_findings"),
                      "advisory_entries":len(findings),"projects":project_results}
    print("SECURITY NUGET "+json.dumps(summary["nuget"]),flush=True)

    # Actual image references, including both default/dev and optional monitoring compose,
    # and Dockerfile base/build images. Locally built API is covered by base + NuGet inventory.
    references=set()
    for path in ("monitoring/compose.yml","harness/compose.smoke.yml",".github/workflows/dotnet.yml",
                 "BookKeeper/BookKeeper/docker-compose.yml",
                 "BookKeeper/BookKeeper/BookKeeper.Api/Dockerfile",
                 *(f"monitoring/images/{directory}/Dockerfile" for _,directory,_ in DERIVED.values())):
        source=(ROOT/path).read_text(encoding="utf-8-sig")
        references.update(re.findall(r"^\s*image:\s*([^\s#]+)",source,re.M))
        references.update(re.findall(r"^FROM\s+([^\s]+)",source,re.M))
    references={ref for ref in references if ":" in ref and "$" not in ref}
    references.update((ROLLBACK_RUNTIME, HISTORICAL_SDK_IMAGE))
    cache = "bookkeeper-trivy-" + uuid4().hex[:16]
    subprocess.run(["docker","volume","create","--label","bookkeeper.security.synthetic=true",cache],check=True,capture_output=True,timeout=30)
    try:
        for ref in sorted(references):
            ident=re.sub(r"[^a-zA-Z0-9._-]","_",ref)
            try:
                result,identity=scan_image(ref, cache)
                if result.returncode:
                    raise ValueError("Image scan failed")
                report=json.loads(result.stdout)
                if "SchemaVersion" not in report or "Metadata" not in report or not report.get("Results"):
                    raise ValueError("Incomplete image inventory")
                entries=[v for row in report["Results"] for v in row.get("Vulnerabilities") or []]
                findings=len(entries)
                (output/(ident+".json")).write_text(json.dumps(report,indent=2))
                role = ("historical_reference" if ref == HISTORICAL_SDK_IMAGE else "rollback_only" if ref == ROLLBACK_RUNTIME else "derived_runtime" if ref in DERIVED else "derived_build_input" if ref in {base for base,_,_ in DERIVED.values()}
                        else "build_only" if "/dotnet/sdk:" in ref else "runtime")
                summary["images"][ref]={"status":"findings" if findings else "no_findings",
                                        "role":role,
                                        "high_critical_entries":findings,
                                        "critical_entries":sum(v.get("Severity")=="CRITICAL" for v in entries),
                                        "with_fixed_version":sum(bool(v.get("FixedVersion")) for v in entries),
                                        "unique_advisories":len({v.get("VulnerabilityID") for v in entries}),
                                        "image_id":report["Metadata"].get("ImageID"),
                                        "repo_digests":report["Metadata"].get("RepoDigests",[])}
                if ref in DERIVED:
                    summary["images"][ref].update(identity)
                    # Known patched packages should have no remaining fixable HIGH/CRITICAL OS advisory.
                    # Keep any residual binary/package findings in the full unfiltered scan and report.
                    targeted = [v for row in report["Results"] if row.get("Class") == "os-pkgs"
                                for v in row.get("Vulnerabilities") or []
                                if v.get("PkgName") in DERIVED[ref][2] and v.get("FixedVersion")]
                    summary["images"][ref]["targeted_os_fixable_entries"] = len(targeted)
                    if targeted:
                        patch_regression = True
            except (ValueError,OSError,subprocess.TimeoutExpired) as error:
                summary["images"][ref]={"status":"unavailable", "reason":str(error) if type(error) is ValueError else type(error).__name__}
                unavailable=True
            print("SECURITY IMAGE "+ref+" "+json.dumps(summary["images"][ref]),flush=True)
    finally:
        # The scanner owns files as its container UID; a disposable Docker volume avoids
        # host-user cleanup permissions and never mounts any checkout or user storage.
        removed = call(["docker","volume","rm",cache],timeout=30)
        if removed.returncode:
            summary["cache_cleanup"]="failed"
            unavailable=True
    (output/"summary.json").write_text(json.dumps(summary,indent=2))
    print("SECURITY AUDIT "+json.dumps(summary),flush=True)
    if unavailable:
        raise SystemExit("One or more advisory sources/scans unavailable; inventory incomplete, not a clean result.")
    if patch_regression:
        raise SystemExit("Targeted Alpine security packages still have fixed-version HIGH/CRITICAL entries.")


if __name__=="__main__":
    run()
