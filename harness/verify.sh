#!/usr/bin/env bash
set -euo pipefail

usage() {
    printf '%s\n' 'Usage: harness/verify.sh {quick|smoke}' \
        '  quick  Restore, build, and run the solution tests in Release mode.' \
        '  smoke  Test the built API against disposable local PostgreSQL (set BOOKKEEPER_SMOKE_DB_PORT).'
}

die() {
    printf 'verify: %s\n' "$*" >&2
    exit 1
}

case "${1:-}" in
    -h|--help) usage; exit 0 ;;
    quick|smoke) ;;
    *) usage >&2; exit 2 ;;
esac
[[ $# -eq 1 ]] || { usage >&2; exit 2; }

repo_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
cd -- "$repo_root/BookKeeper/BookKeeper"
command -v dotnet >/dev/null || die '.NET 8 SDK (dotnet) is required.'

if [[ "$1" == quick ]]; then
    printf '%s\n' '==> Restore'
    dotnet restore BookKeeper.sln
    printf '%s\n' '==> Build (Release)'
    dotnet build BookKeeper.sln --configuration Release --no-restore
    printf '%s\n' '==> Test (Release)'
    dotnet test BookKeeper.sln --configuration Release --no-restore --no-build
    exit 0
fi

db_port="${BOOKKEEPER_SMOKE_DB_PORT:-}"
[[ "$db_port" =~ ^[1-9][0-9]{0,4}$ ]] && (( db_port <= 65535 )) \
    || die 'Set BOOKKEEPER_SMOKE_DB_PORT to a valid port for the disposable PostgreSQL database.'
command -v python3 >/dev/null || die 'Python 3 is required for the API smoke test.'
[[ -f BookKeeper.Api/bin/Release/net8.0/BookKeeper.Api.dll ]] \
    || die 'Release API build is missing; run harness/verify.sh quick first.'

# Refuse to run the smoke client against an already-running local API.
python3 - <<'PY'
import socket
import sys

with socket.socket() as listener:
    listener.settimeout(1)
    try:
        listener.connect(("127.0.0.1", 5088))
    except ConnectionRefusedError:
        pass
    except OSError as error:
        sys.exit(f"verify: could not check API port 127.0.0.1:5088: {error}")
    else:
        sys.exit("verify: API port 127.0.0.1:5088 is unavailable; stop the other listener first.")
PY

api_log="$(mktemp "${TMPDIR:-/tmp}/bookkeeper-api.XXXXXX")"
api_pid=
cleanup() {
    status=$?
    trap - EXIT
    if [[ -n "$api_pid" ]]; then
        kill "$api_pid" 2>/dev/null || true
        wait "$api_pid" 2>/dev/null || true
    fi
    if (( status != 0 )); then
        printf '%s\n' '==> API log' >&2
        cat -- "$api_log" >&2 || true
    fi
    rm -f -- "$api_log" || true
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

printf '%s\n' '==> Expenditure API smoke test (PostgreSQL)'
(
    cd BookKeeper.Api
    export DOTNET_ENVIRONMENT=Development ASPNETCORE_ENVIRONMENT=Development
    export ASPNETCORE_URLS=http://127.0.0.1:5088
    # Never pass through an inherited or production database connection string.
    export ConnectionStrings__Database="Host=127.0.0.1;Port=$db_port;Database=bookkeeper_smoke;Username=bookkeeper_smoke;Password=ci-smoke-only"
    exec dotnet bin/Release/net8.0/BookKeeper.Api.dll
) >"$api_log" 2>&1 &
api_pid=$!

NO_PROXY=127.0.0.1 no_proxy=127.0.0.1 python3 tests/expenditure_smoke.py
kill -0 "$api_pid" 2>/dev/null || die 'The smoke API process exited before verification completed.'
