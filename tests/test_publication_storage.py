"""Storage and fail-closed scaffold acceptance, separate from the synthetic publisher."""

import importlib
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, func, insert, select
from sqlalchemy.exc import IntegrityError

from core.schema import (
    budget_entries,
    budget_policies,
    contento_account_links,
    contento_media_references,
    contento_publication_references,
)
from core.schema import (
    publication_admissions as admissions,
)
from core.schema import (
    publication_result_receipts as receipts,
)
from core.schema import (
    publication_signing_keys as signing_keys,
)
from fixtures.publishing.mock import World
from tests.stage1_helpers import account, mutate
from tests.test_observation_api import observed_tenant as observed_tenant
from tests.test_observation_api import send


@pytest.fixture
def publication_row(client, observed_tenant, engine):
    def create():
        t = observed_tenant()
        assert send(client, t).status_code == 201
        secret = mutate(
            client,
            t.headers,
            "/v1/secrets",
            {"purpose": "integration_token", "value": "synthetic-signing-key-material"},
        )
        assert secret.status_code == 201
        with engine.begin() as conn:

            def add(table, **values):
                return dict(
                    conn.execute(
                        insert(table).values(organization_id=t.org, **values).returning(table)
                    )
                    .mappings()
                    .one()
                )

            link = add(
                contento_account_links,
                account_id=UUID(t.account["id"]),
                contento_account_id="synthetic-social",
            )
            media = add(
                contento_media_references, script_id="s", source_kind="video_job", source_job_id="v"
            )
            publication = add(
                contento_publication_references,
                contento_publication_id="synthetic-publication",
                account_link_id=link["id"],
                media_reference_id=media["id"],
            )
            policy = add(
                budget_policies,
                account_id=UUID(t.account["id"]),
                operation="publish",
                channel="api",
                limit=10,
            )
            entry = add(budget_entries, policy_id=policy["id"], operation_key=uuid4().hex, units=1)
            signer = add(signing_keys, secret_ref_id=UUID(secret.json()["id"]), secret_version=1)
            row = add(
                admissions,
                publication_ref_id=publication["id"],
                account_id=UUID(t.account["id"]),
                executor_id=UUID(t.source["id"]),
                observation_id=UUID(t.report["observation_id"]),
                budget_entry_id=entry["id"],
                request_hash="0" * 64,
                resource_binding=t.report["binding"],
            )
        return t, row, signer

    return create


def test_new_storage_preserves_reference_and_does_not_settle_budget(publication_row, engine):
    t, row, _ = publication_row()
    assert row["phase"] == "reserved" and row["latest_result_revision"] == 0
    with engine.connect() as conn:
        assert (
            conn.scalar(
                select(budget_entries.c.status).where(budget_entries.c.id == row["budget_entry_id"])
            )
            == "reserved"
        )


@pytest.mark.parametrize(
    "column",
    ["publication_ref_id", "account_id", "executor_id", "observation_id", "budget_entry_id"],
)
def test_admission_cannot_borrow_another_workspace_relation(publication_row, engine, column):
    _, row, _ = publication_row()
    _, other, _ = publication_row()
    with engine.begin() as conn:
        conn.execute(delete(admissions).where(admissions.c.id == other["id"]))
    with pytest.raises(IntegrityError) as error, engine.begin() as conn:
        conn.execute(
            admissions.update()
            .where(admissions.c.id == row["id"])
            .values(**{column: other[column]})
        )
    assert error.value.orig.diag.constraint_name.startswith("fk_")


def test_observation_binding_is_to_exact_account_even_inside_workspace(
    publication_row, client, engine
):
    t, row, _ = publication_row()
    another = account(client, t.headers)
    with pytest.raises(IntegrityError) as error, engine.begin() as conn:
        conn.execute(
            admissions.update()
            .where(admissions.c.id == row["id"])
            .values(account_id=UUID(another["id"]))
        )
    assert error.value.orig.diag.constraint_name == "fk_admission_observation_binding"


def test_publication_and_budget_can_each_have_only_one_admission(publication_row, engine):
    _, row, _ = publication_row()
    with engine.begin() as conn:
        entry = (
            conn.execute(
                select(budget_entries).where(budget_entries.c.id == row["budget_entry_id"])
            )
            .mappings()
            .one()
        )
        second_entry = conn.scalar(
            insert(budget_entries)
            .values(
                organization_id=row["organization_id"],
                policy_id=entry["policy_id"],
                operation_key=uuid4().hex,
                units=1,
            )
            .returning(budget_entries.c.id)
        )
        publication = (
            conn.execute(
                select(contento_publication_references).where(
                    contento_publication_references.c.id == row["publication_ref_id"]
                )
            )
            .mappings()
            .one()
        )
        second_publication = conn.scalar(
            insert(contento_publication_references)
            .values(
                organization_id=row["organization_id"],
                contento_publication_id=uuid4().hex,
                account_link_id=publication["account_link_id"],
                media_reference_id=publication["media_reference_id"],
            )
            .returning(contento_publication_references.c.id)
        )
    for changes, constraint in [
        ({"budget_entry_id": second_entry}, "uq_publication_admissions_publication_ref_id"),
        ({"publication_ref_id": second_publication}, "uq_publication_admissions_budget_entry_id"),
    ]:
        with pytest.raises(IntegrityError) as error, engine.begin() as conn:
            conn.execute(insert(admissions).values(**{**row, "id": uuid4(), **changes}))
        assert error.value.orig.diag.constraint_name == constraint


@pytest.mark.parametrize(
    "phase,extra",
    [
        ("confirmed", {}),
        ("awaiting_result", {}),
        ("revoked", {}),
        (
            "revoked",
            {
                "dispatch_id": uuid4(),
                "dispatch_authorized_at": datetime.now(UTC),
                "revoked_at": datetime.now(UTC),
            },
        ),
    ],
)
def test_invalid_execution_phase_is_rejected_in_database(publication_row, engine, phase, extra):
    _, row, _ = publication_row()
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(
            admissions.update().where(admissions.c.id == row["id"]).values(phase=phase, **extra)
        )


def test_result_signer_and_event_revision_are_bound_to_workspace(publication_row, engine):
    t, row, signer = publication_row()
    _, _, other_signer = publication_row()
    values = dict(
        id=uuid4(),
        organization_id=t.org,
        admission_id=row["id"],
        signing_key_id=signer["id"],
        revision=1,
        outcome="unknown",
        disposition="applied",
        body="{}",
        body_sha256="0" * 64,
        occurred_at=datetime.now(UTC),
    )
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(insert(receipts).values(**{**values, "signing_key_id": other_signer["id"]}))
    with engine.begin() as conn:
        conn.execute(insert(receipts).values(**values))
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(insert(receipts).values(**{**values, "id": uuid4()}))


def test_downgrade_refuses_to_destroy_publication_receipts(publication_row, engine, monkeypatch):
    publication_row()
    migration = importlib.import_module("infra.migrations.versions.0009_publication_contract")
    with engine.connect() as conn:
        monkeypatch.setattr(migration.op, "get_bind", lambda: conn)
        with pytest.raises(RuntimeError, match="reviewed backup"):
            migration.downgrade()


def test_gateway_contract_scaffold_never_grants_or_reserves(client, tenant_factory, engine):
    org, _, headers = tenant_factory()
    body = World().template()
    body["reference"]["organization_id"] = str(org)
    path = "/v1/integrations/contento/admissions"
    assert client.post(path, json=body).status_code == 401
    r = mutate(client, headers, path, body)
    assert r.status_code == 503 and r.json()["error"]["code"] == "E_INTEGRATION_NOT_READY"
    with engine.connect() as conn:
        for table in [admissions, budget_entries, receipts]:
            assert (
                conn.scalar(
                    select(func.count()).select_from(table).where(table.c.organization_id == org)
                )
                == 0
            )
