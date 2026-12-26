#!/usr/bin/env bash
set -euo pipefail

usage() {
    printf '%s\n' 'Usage: harness/verify.sh {quick|frontend|coverage|smoke|observability|negative|health|monitoring|disaster-recovery|performance|security|security-audit}' \
        '  quick  Restore, build, and run the solution tests in Release mode.' \
        '  frontend  Install locked dependencies, lint, build, test and audit the UI.' \
        '  coverage  Run unit and PostgreSQL tests and enforce 80% API line coverage.' \
        '  smoke  Test the built API against disposable PostgreSQL (Compose by default).' \
        '  observability  Verify real OTLP traces, metrics and logs with disposable PostgreSQL.' \
        '  negative  Prove the coverage, database and observability gates fail closed.' \
        '  health  Verify liveness, PostgreSQL readiness and dependency timeout.' \
        '  monitoring  Verify the isolated self-hosted dashboards and real metric queries.' \
        '  disaster-recovery  Restore synthetic backups into fresh storage and rehearse version rollback.' \
        '  performance  Measure bounded concurrent synthetic load and monitored faults.' \
        '  security  Exercise authorization, tenant isolation, malicious inputs and local runtime security.' \
        '  security-audit  Audit NuGet dependencies and referenced container images.'
}

die() {
    printf 'verify: %s\n' "$*" >&2
    exit 1
}

case "${1:-}" in
    -h|--help) usage; exit 0 ;;
    quick|frontend|coverage|smoke|observability|negative|health|monitoring|disaster-recovery|performance|security|security-audit) ;;
    *) usage >&2; exit 2 ;;
esac
[[ $# -eq 1 ]] || { usage >&2; exit 2; }

repo_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"

if [[ "$1" == frontend ]]; then
    command -v node >/dev/null || die 'Node.js 24 (see frontend/.node-version) is required.'
    command -v npm >/dev/null || die 'npm is required.'
    cd -- "$repo_root/frontend"
    npm ci --no-audit --engine-strict
    npm run lint
    npm run build
    npm test
    npm audit --audit-level=high
    exit 0
fi

cd -- "$repo_root/BookKeeper/BookKeeper"
command -v dotnet >/dev/null || die '.NET 10 SDK (dotnet) is required.'

if [[ "$1" == quick ]]; then
    printf '%s\n' '==> Restore'
    dotnet restore BookKeeper.sln
    printf '%s\n' '==> Build (Release)'
    dotnet build BookKeeper.sln --configuration Release --no-restore
    printf '%s\n' '==> Test (Release)'
    dotnet test BookKeeper.sln --configuration Release --no-restore --no-build \
        --filter "Category!=PostgreSql"
    exit 0
fi

valid_port() {
    [[ "$1" =~ ^[1-9][0-9]{0,4}$ ]] && (( $1 <= 65535 ))
}

command -v python3 >/dev/null || die 'Python 3 is required for coverage and smoke checks.'
[[ -f BookKeeper.Api/bin/Release/net10.0/BookKeeper.Api.dll ]] \
    || die 'Release API build is missing; run harness/verify.sh quick first.'

if [[ "$1" == security-audit ]]; then
    python3 "$repo_root/monitoring/security_audit.py"
    exit 0
fi

if [[ "$1" == monitoring || "$1" == disaster-recovery || "$1" == performance || "$1" == security ]]; then
    command -v docker >/dev/null || die 'Docker with Compose v2 is required for monitoring validation.'
    docker compose version >/dev/null || die 'Docker Compose v2 is required for monitoring validation.'
    if [[ "$1" == disaster-recovery ]]; then
        PYTHONDONTWRITEBYTECODE=1 python3 "$repo_root/monitoring/disaster_recovery.py"
    elif [[ "$1" == performance ]]; then
        PYTHONDONTWRITEBYTECODE=1 python3 "$repo_root/monitoring/performance.py"
    elif [[ "$1" == security ]]; then
        PYTHONDONTWRITEBYTECODE=1 python3 "$repo_root/monitoring/security.py"
    else
        PYTHONDONTWRITEBYTECODE=1 python3 "$repo_root/monitoring/verify.py"
    fi
    exit 0
fi

# CI already provides PostgreSQL. Otherwise Compose owns a fresh database for this run.
use_managed_db=true
db_port="${BOOKKEEPER_SMOKE_DB_PORT:-}"
if [[ "${BOOKKEEPER_SMOKE_DB_PORT+x}" == x ]]; then
    valid_port "$db_port" || die 'BOOKKEEPER_SMOKE_DB_PORT must be a valid localhost test database port.'
    use_managed_db=false
fi

compose_file="$repo_root/harness/compose.smoke.yml"
compose_project=
compose() {
    docker compose --project-name "$compose_project" --file "$compose_file" "$@"
}

api_log="$(mktemp "${TMPDIR:-/tmp}/bookkeeper-api.XXXXXX")"
api_pid=
observability_venv=
cleanup() {
    status=$?
    trap - EXIT
    if [[ -n "$api_pid" ]]; then
        kill "$api_pid" 2>/dev/null || true
        wait "$api_pid" 2>/dev/null || true
    fi
    if (( status != 0 )) && [[ -s "$api_log" ]]; then
        printf '%s\n' '==> API log' >&2
        cat -- "$api_log" >&2 || true
    fi
    if [[ -n "$compose_project" ]]; then
        if (( status != 0 )); then
            compose logs --no-color postgres >&2 || true
        fi
        if ! compose down --volumes --timeout 10; then
            printf 'verify: could not clean up Compose project %s\n' "$compose_project" >&2
            if (( status == 0 )); then status=1; fi
        fi
    fi
    if [[ -n "$observability_venv" ]]; then
        rm -rf -- "$observability_venv" || true
    fi
    rm -f -- "$api_log" || true
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

if [[ "$use_managed_db" == true ]]; then
    command -v docker >/dev/null || die 'Docker with Compose v2 is required for local smoke testing.'
    docker compose version >/dev/null || die 'Docker Compose v2 is required for local smoke testing.'
    # The physical checkout path distinguishes worktrees; the nonce distinguishes
    # concurrent (or interrupted) runs in the same worktree.
    compose_project="$(python3 - "$repo_root" <<'PY'
from hashlib import sha256
from secrets import token_hex
import sys

print(f"bookkeeper-smoke-{sha256(sys.argv[1].encode()).hexdigest()[:12]}-{token_hex(6)}")
PY
)"
    printf '==> Starting disposable PostgreSQL: %s\n' "$compose_project"
    compose up --detach --wait --wait-timeout 60
    db_binding="$(compose port postgres 5432)"
    [[ "$db_binding" == 127.0.0.1:* ]] || die "Unexpected PostgreSQL port binding: $db_binding"
    db_port="${db_binding#127.0.0.1:}"
    valid_port "$db_port" || die "Unexpected PostgreSQL port binding: $db_binding"
fi

if [[ "$1" == coverage ]]; then
    results_root="$repo_root/artifacts/test-results"
    mkdir -p "$results_root"
    results_dir="$(mktemp -d "$results_root/coverage.XXXXXX")"
    Jwt__Key="$(python3 -c 'import secrets; print(secrets.token_hex(32))')" BOOKKEEPER_SMOKE_DB_PORT="$db_port" dotnet test BookKeeper.sln --configuration Release \
        --no-restore --no-build --settings coverage.runsettings --collect "XPlat Code Coverage" \
        --results-directory "$results_dir"
    shopt -s nullglob
    reports=("$results_dir"/*/coverage.cobertura.xml)
    [[ ${#reports[@]} -eq 1 ]] || die "Expected one API coverage report in $results_dir."
    python3 "$repo_root/harness/check_coverage.py" "${reports[0]}"
    exit 0
fi

if [[ "$1" == health ]]; then
    NO_PROXY=127.0.0.1 no_proxy=127.0.0.1 python3 tests/health_smoke.py "$db_port"
    exit 0
fi

if [[ "$1" == negative ]]; then
    python3 "$repo_root/harness/negative_checks.py" "$db_port"
    exit 0
fi

if [[ "$1" == observability ]]; then
    observability_args=()
    case "${BOOKKEEPER_HARNESS_TEST_WITHHOLD_METRICS:-0}" in
        0) ;;
        1) observability_args+=(--withhold-metrics) ;;
        *) die 'Invalid observability fault injection setting.' ;;
    esac
    observability_venv="$(mktemp -d "${TMPDIR:-/tmp}/bookkeeper-otlp.XXXXXX")"
    python3 -m venv "$observability_venv"
    "$observability_venv/bin/python" -m pip install --disable-pip-version-check -r "$repo_root/harness/observability-requirements.txt"
    PYTHONDONTWRITEBYTECODE=1 NO_PROXY=127.0.0.1 no_proxy=127.0.0.1 "$observability_venv/bin/python" tests/observability_smoke.py "$db_port" "${observability_args[@]}"
    exit 0
fi

printf '==> Expenditure API smoke test (PostgreSQL 127.0.0.1:%s)\n' "$db_port"
(
    cd BookKeeper.Api
    export DOTNET_ENVIRONMENT=Development ASPNETCORE_ENVIRONMENT=Development
    export Jwt__Key="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
    # Never pass through an inherited or production database connection string.
    export ConnectionStrings__Database="Host=127.0.0.1;Port=$db_port;Database=bookkeeper_smoke;Username=bookkeeper_smoke;Password=ci-smoke-only"
    # Configuration keys containing dots are passed as arguments, not shell variable names.
    exec dotnet bin/Release/net10.0/BookKeeper.Api.dll \
        --urls=http://127.0.0.1:0 \
        --Logging:LogLevel:Microsoft.Hosting.Lifetime=Information
) >"$api_log" 2>&1 &
api_pid=$!

# Kestrel binds port 0 atomically; parse the binding from this process's own log.
api_endpoint_pattern='Now listening on: http://127\.0\.0\.1:([0-9]+)'
api_deadline=$(( SECONDS + 45 ))
api_port=
while (( SECONDS < api_deadline )); do
    kill -0 "$api_pid" 2>/dev/null || die 'The smoke API process exited during startup.'
    listening_line="$(grep -m 1 -E "$api_endpoint_pattern" "$api_log" || true)"
    if [[ "$listening_line" =~ $api_endpoint_pattern ]]; then
        api_port="${BASH_REMATCH[1]}"
        break
    fi
    sleep 0.2
done
valid_port "$api_port" || die 'The smoke API did not report a localhost listening port within 45 seconds.'
printf '==> Smoke API: http://127.0.0.1:%s\n' "$api_port"

NO_PROXY=127.0.0.1 no_proxy=127.0.0.1 python3 tests/expenditure_smoke.py "$api_port"
kill -0 "$api_pid" 2>/dev/null || die 'The smoke API process exited before verification completed.'
