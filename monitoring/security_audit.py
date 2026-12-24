"""Report current public advisory findings; never treats a failed scanner as clean."""
import datetime
import json
import os
from pathlib import Path
import re
import subprocess
from uuid import uuid4

from verify import ROOT

TRIVY = "ghcr.io/aquasecurity/trivy:0.77.0"


def call(args, timeout=240):
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)


def run():
    output = ROOT / "artifacts/security"
    output.mkdir(parents=True, exist_ok=True)
    summary = {"checked_at_utc":datetime.datetime.now(datetime.timezone.utc).isoformat(),
               "nuget":{}, "images":{}, "policy":"initial inventory/report-only findings; scanner failures fail CI"}
    unavailable = False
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
                 "BookKeeper/BookKeeper/BookKeeper.Api/Dockerfile"):
        source=(ROOT/path).read_text(encoding="utf-8-sig")
        references.update(re.findall(r"^\s*image:\s*([^\s#]+)",source,re.M))
        references.update(re.findall(r"^FROM\s+([^\s]+)",source,re.M))
    references={ref for ref in references if ":" in ref and "$" not in ref}
    cache = "bookkeeper-trivy-" + uuid4().hex[:16]
    subprocess.run(["docker","volume","create","--label","bookkeeper.security.synthetic=true",cache],check=True,capture_output=True,timeout=30)
    try:
        for ref in sorted(references):
            ident=re.sub(r"[^a-zA-Z0-9._-]","_",ref)
            try:
                result=call(["docker","run","--rm","-v",f"{cache}:/root/.cache/trivy",
                             TRIVY,"image","--image-src","remote","--scanners","vuln",
                             "--severity","HIGH,CRITICAL","--format","json","--timeout","3m",ref],timeout=240)
                if result.returncode:
                    raise ValueError("Image scan failed")
                report=json.loads(result.stdout)
                if "SchemaVersion" not in report or "Metadata" not in report or not report.get("Results"):
                    raise ValueError("Incomplete image inventory")
                entries=[v for row in report["Results"] for v in row.get("Vulnerabilities") or []]
                findings=len(entries)
                (output/(ident+".json")).write_text(json.dumps(report,indent=2))
                summary["images"][ref]={"status":"findings" if findings else "no_findings",
                                        "high_critical_entries":findings,
                                        "critical_entries":sum(v.get("Severity")=="CRITICAL" for v in entries),
                                        "with_fixed_version":sum(bool(v.get("FixedVersion")) for v in entries),
                                        "unique_advisories":len({v.get("VulnerabilityID") for v in entries}),
                                        "image_id":report["Metadata"].get("ImageID"),
                                        "repo_digests":report["Metadata"].get("RepoDigests",[])}
            except (ValueError,OSError,subprocess.TimeoutExpired):
                summary["images"][ref]={"status":"unavailable"}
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


if __name__=="__main__":
    run()
