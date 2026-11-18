"""Create an isolated synthetic workspace for manual observation API acceptance.

JSON output contains temporary keys: capture it to a private file, never a log.
Does not connect to Contento, resolve a proxy, or call a social platform.
"""

import json
from datetime import timedelta
from uuid import uuid4

from sqlalchemy import insert
from sqlalchemy.orm import Session

from core.auth import generate_token, hash_token
from core.commands import now
from core.db import make_engine
from core.schema import (
    api_keys,
    audit_events,
    execution_sources,
    organizations,
    resource_assignments,
    resources,
    social_accounts,
    workspace_bindings,
)


def main():
    org, source_id, account_id, resource_id, assignment_id = (uuid4() for _ in range(5))
    expires_at = now() + timedelta(days=1)
    tokens, keys = {}, {}
    with Session(make_engine()) as session, session.begin():
        session.execute(insert(organizations).values(id=org, name="Synthetic observation review"))
        session.execute(
            insert(workspace_bindings).values(
                organization_id=org,
                workspace_id="synthetic-observation-" + org.hex,
                issuer="https://synthetic-contento.invalid",
                name="Synthetic observation review",
            )
        )
        for label, scopes in {
            "admin": {
                "identity:read",
                "accounts:read",
                "resources:read",
                "observations:read",
                "observations:admin",
            },
            "writer": {"observations:write"},
            "reader": {"identity:read", "accounts:read", "observations:read"},
        }.items():
            tokens[label], keys[label] = generate_token(), uuid4()
            session.execute(
                insert(api_keys).values(
                    id=keys[label],
                    organization_id=org,
                    name="Synthetic observation " + label,
                    token_hash=hash_token(tokens[label]),
                    scopes=sorted(scopes),
                    expires_at=expires_at,
                )
            )
        session.execute(
            insert(social_accounts).values(
                id=account_id,
                organization_id=org,
                platform="instagram",
                display_name="Synthetic observation account",
                external_id="synthetic-" + account_id.hex,
            )
        )
        session.execute(
            insert(resources).values(
                id=resource_id,
                organization_id=org,
                protocol="http",
                host="synthetic-" + resource_id.hex + ".example",
                port=8080,
                owner_account_id=account_id,
            )
        )
        session.execute(
            insert(resource_assignments).values(
                id=assignment_id,
                organization_id=org,
                account_id=account_id,
                resource_id=resource_id,
            )
        )
        session.execute(
            insert(execution_sources).values(
                id=source_id,
                organization_id=org,
                api_key_id=keys["writer"],
                kind="contento_container",
                name="Synthetic review source",
                mode="synthetic",
            )
        )
        session.execute(
            insert(audit_events).values(
                organization_id=org,
                request_id=str(uuid4()),
                action="observation_fixture.created",
                entity_id=source_id,
                details={"actor": "local_fixture_cli", "synthetic": True},
            )
        )
    report = {
        "observation_id": str(uuid4()),
        "source_kind": "contento_container",
        "binding": {
            "organization_id": str(org),
            "account_id": str(account_id),
            "executor_id": str(source_id),
            "resource_id": str(resource_id),
            "assignment_id": str(assignment_id),
            "credential_ref_id": None,
            "credential_version": None,
        },
        "observed_at": (now() - timedelta(seconds=2)).isoformat(),
        "status": "success",
        "network": {
            "exit_ip": "192.0.2.41",
            "country": "DE",
            "asn": 64512,
            "source": "synthetic-fixture",
        },
        "container": {"timezone": "UTC", "locale": "en-US"},
    }
    print(
        json.dumps(
            {
                "organization_id": str(org),
                "source_id": str(source_id),
                "account_id": str(account_id),
                "expires_at": expires_at.isoformat(),
                "key_ids": {k: str(v) for k, v in keys.items()},
                **tokens,
                "report": report,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
