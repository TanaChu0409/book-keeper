"""Exercise the real HTTP API against the disposable PostgreSQL test database."""

import argparse
import json
import time
from decimal import Decimal
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4


def wait_for_api(base_url):
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        try:
            with urlopen(f"{base_url}/swagger/index.html", timeout=2):
                return
        except (URLError, TimeoutError):
            time.sleep(0.5)
    raise RuntimeError("BookKeeper did not start within 45 seconds; check the API log.")


def request_json(base_url, method, path, *, payload=None, token=None):
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload).encode("utf-8")

    request = Request(f"{base_url}{path}", data=body, headers=headers, method=method)
    try:
        with urlopen(request, timeout=10) as response:
            if response.status != 200:
                raise AssertionError(f"{method} {path}: expected 200, got {response.status}")
            return json.load(response, parse_float=Decimal)
    except HTTPError as error:
        raise AssertionError(f"{method} {path}: expected 200, got {error.code}") from error


def require_id(value, resource):
    if not isinstance(value, str) or not value.strip():
        raise AssertionError(f"Expected a non-empty {resource} ID.")
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("port", type=int, help="Port of the local BookKeeper API")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    base_url = f"http://127.0.0.1:{args.port}"
    wait_for_api(base_url)
    test_id = uuid4().hex
    password = f"Smoke1!{test_id}"
    registration = request_json(
        base_url,
        "POST",
        "/api/auth/register",
        payload={
            "email": f"bookkeeper-smoke-{test_id}@example.test",
            "name": "BookKeeper smoke test",
            "password": password,
            "confirmPassword": password,
        },
    )
    token = require_id(registration.get("accessToken"), "access token")
    label_name = "Smoke test expense"
    label_id = require_id(
        request_json(
            base_url, "POST", "/api/labels", payload={"name": label_name, "isIncome": False}, token=token
        ),
        "label",
    )
    payment_name = f"Smoke test expenditure {test_id}"
    payment_date = "2026-01-15"
    # The current PostgreSQL amount column is numeric(18,0).
    payment_amount = 42
    expenditure_id = require_id(
        request_json(
            base_url,
            "POST",
            "/api/expenditures",
            payload={
                "paymentName": payment_name,
                "amount": payment_amount,
                "paymentDateOnUtc": payment_date,
                "labelId": label_id,
            },
            token=token,
        ),
        "expenditure",
    )

    # The GET executes a separate API request and reads the persisted row.
    expenditure = request_json(base_url, "GET", f"/api/expenditures/{expenditure_id}", token=token)
    expected = {
        "id": expenditure_id,
        "paymentName": payment_name,
        "amount": payment_amount,
        "paymentDateOnLocal": payment_date,
        "label": {"id": label_id, "name": label_name},
    }
    for key, value in expected.items():
        if expenditure.get(key) != value:
            raise AssertionError(
                f"Expenditure {key}: expected {value!r}, got {expenditure.get(key)!r}"
            )
    print("PASS: created an expenditure and read the persisted data through the API.")


if __name__ == "__main__":
    main()
