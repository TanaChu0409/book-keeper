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

TRIVY = "ghcr.io/aquasecurity/trivy:0.77.0"


def call(args, timeout=240):
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)


def run():
    output = ROOT / "artifacts/security"
    output.mkdir(parents=True, exist_ok=True)
    summary = {"checked_at_utc":datetime.datetime.now(datetime.timezone.utc).isoformat(),
               "nuget":{}, "images":{}, "policy":"initial inventory/report-only findings; scanner failures fail CI"}
    unavailable = False
    solution = ROOT / "BookKeeper/BookKeeper/BookKeeper.sln"
    try:
        result = call(["dotnet","list",str(solution),"package","--vulnerable","--include-transitive","--format","json"])
        if result.returncode or "NU1900" in result.stderr or "NU1900" in result.stdout:
            raise ValueError("NuGet advisory feed unavailable")
        report = json.loads(result.stdout)
        if not report.get("projects") or not isinstance(report.get("version"),int):
            raise ValueError("Invalid NuGet report")
        count=0
        for project in report["projects"]:
            for framework in project.get("frameworks",[]):
                for group in ("topLevelPackages","transitivePackages"):
                    for package in framework.get(group,[]):
                        count += len(package.get("vulnerabilities",[]))
        (output/"nuget.json").write_text(json.dumps(report,indent=2))
        summary["nuget"]={"status":"findings" if count else "no_findings","advisory_entries":count}
    except (ValueError, OSError, subprocess.TimeoutExpired):
        summary["nuget"]={"status":"unavailable"}
        unavailable=True

    # Actual image references, including both default/dev and optional monitoring compose,
    # and Dockerfile base/build images. Locally built API is covered by base + NuGet inventory.
    references=set()
    for path in ("monitoring/compose.yml","BookKeeper/BookKeeper/docker-compose.yml",
                 "BookKeeper/BookKeeper/BookKeeper.Api/Dockerfile"):
        source=(ROOT/path).read_text(encoding="utf-8-sig")
        references.update(re.findall(r"^\s*image:\s*([^\s#]+)",source,re.M))
        references.update(re.findall(r"^FROM\s+([^\s]+)",source,re.M))
    references={ref for ref in references if ":" in ref and "$" not in ref}
    with tempfile.TemporaryDirectory(prefix="bookkeeper-trivy-") as cache:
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
                findings=sum(len(row.get("Vulnerabilities") or []) for row in report["Results"])
                (output/(ident+".json")).write_text(json.dumps(report,indent=2))
                summary["images"][ref]={"status":"findings" if findings else "no_findings",
                                        "high_critical_entries":findings,
                                        "image_id":report["Metadata"].get("ImageID"),
                                        "repo_digests":report["Metadata"].get("RepoDigests",[])}
            except (ValueError,OSError,subprocess.TimeoutExpired):
                summary["images"][ref]={"status":"unavailable"}
                unavailable=True
            print("SECURITY IMAGE "+ref+" "+json.dumps(summary["images"][ref]),flush=True)
    (output/"summary.json").write_text(json.dumps(summary,indent=2))
    print("SECURITY AUDIT "+json.dumps(summary),flush=True)
    if unavailable:
        raise SystemExit("One or more advisory sources/scans unavailable; inventory incomplete, not a clean result.")


if __name__=="__main__":
    run()
