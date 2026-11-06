"""Local-only synthetic API walkthrough. Creates records; makes no platform requests."""

import json
import sys
import uuid
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

BASE = "http://127.0.0.1:8087"


def main():
    path = Path("secrets/stage1a-api-key.json")
    if not path.exists():
        raise SystemExit(
            "Create the separate local key: python3 scripts/bootstrap_key.py --stage1a"
        )
    token = json.loads(path.read_text())["api_key"]
    run = uuid.uuid4().hex[:12]

    def send(method, route, body=None):
        headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
        if body is not None:
            headers["Idempotency-Key"] = uuid.uuid4().hex
        request = Request(
            BASE + route,
            method=method,
            headers=headers,
            data=json.dumps(body).encode() if body is not None else None,
        )
        try:
            with urlopen(request, timeout=15) as response:
                return json.load(response)
        except HTTPError as error:
            # Server responses are sanitized; never display the token or request headers.
            message = json.load(error).get("error", {})
            raise SystemExit(
                f"HTTP {error.code}: {message.get('code')} — {message.get('message')}"
            ) from None

    persona = send("POST", "/v1/personas", {"name": f"Synthetic demo {run}", "is_virtual": True})
    account = send(
        "POST",
        "/v1/accounts",
        {
            "platform": "instagram",
            "external_id": f"synthetic-{run}",
            "display_name": f"Local test {run}",
            "persona_id": persona["id"],
        },
    )
    account_path = f"/v1/accounts/{account['id']}"
    account = send(
        "POST",
        account_path + "/confirm-persona",
        {
            "expected_version": account["version"],
            "persona_expected_version": persona["version"],
            "reason": "Synthetic local fixture confirmation",
        },
    )
    resource = send(
        "POST", "/v1/resources", {"protocol": "http", "host": f"{run}.example", "port": 8080}
    )
    account = send(
        "POST",
        account_path + "/resource",
        {
            "expected_version": account["version"],
            "resource_id": resource["id"],
            "reason": "Synthetic metadata only",
        },
    )
    for state in ("warmup", "active"):
        account = send(
            "POST",
            account_path + "/transitions",
            {
                "expected_version": account["version"],
                "target": state,
                "reason": "Local lifecycle simulation",
            },
        )
    policy = send(
        "POST",
        "/v1/budgets/policies",
        {
            "account_id": account["id"],
            "operation": "test",
            "channel": "local",
            "limit": 2,
            "expected_version": 0,
        },
    )
    reservation = send(
        "POST",
        "/v1/budgets/reservations",
        {
            "policy_id": policy["id"],
            "operation_key": f"demo-{run}",
            "units": 1,
        },
    )
    send(
        "POST",
        f"/v1/budgets/reservations/{reservation['id']}/settle",
        {
            "expected_version": reservation["version"],
            "result": "committed",
            "reason": "Completed local test operation",
        },
    )
    usage = send("GET", f"/v1/budgets/{policy['id']}/usage")
    print(
        json.dumps(
            {
                "account_id": account["id"],
                "lifecycle_state": account["lifecycle_state"],
                "connection_status": account["status"],
                "budget_committed": usage["committed"],
                "budget_available": usage["available"],
                "external_actions": 0,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
