"""PostgreSQL invariants for additive links to Contento-owned data."""

import importlib
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError

from core.schema import (
    contento_account_links as links,
)
from core.schema import (
    contento_media_references as media,
)
from core.schema import (
    contento_publication_references as publications,
)
from core.schema import (
    networks,
    workspace_bindings,
)
from tests.stage1_helpers import account


@pytest.fixture
def linked_tenant(client, tenant_factory, engine):
    def create():
        org, _, headers = tenant_factory()
        with engine.begin() as conn:
            conn.execute(
                insert(workspace_bindings).values(
                    organization_id=org,
                    workspace_id="fixture-" + uuid.uuid4().hex,
                    issuer="https://contento.example",
                    name="Synthetic workspace",
                )
            )
        acc = account(client, headers)
        with engine.begin() as conn:
            link = (
                conn.execute(
                    insert(links)
                    .values(
                        organization_id=org,
                        account_id=uuid.UUID(acc["id"]),
                        contento_account_id="remote-account-" + uuid.uuid4().hex,
                    )
                    .returning(links)
                )
                .mappings()
                .one()
            )
            asset = (
                conn.execute(
                    insert(media)
                    .values(
                        organization_id=org,
                        script_id="remote-script",
                        source_kind="video_job",
                        source_job_id="remote-job-" + uuid.uuid4().hex,
                    )
                    .returning(media)
                )
                .mappings()
                .one()
            )
        return org, headers, acc, dict(link), dict(asset)

    return create


def test_reference_preserves_external_strings_and_does_not_create_publisher_jobs(
    linked_tenant, engine
):
    org, _, _, link, asset = linked_tenant()
    with engine.begin() as conn:
        row = (
            conn.execute(
                insert(publications)
                .values(
                    organization_id=org,
                    contento_publication_id="opaque-contento-publication:not-a-uuid",
                    account_link_id=link["id"],
                    media_reference_id=asset["id"],
                )
                .returning(publications)
            )
            .mappings()
            .one()
        )
        assert row["contento_publication_id"] == "opaque-contento-publication:not-a-uuid"
        assert row["account_link_id"] == link["id"]
        assert row["media_reference_id"] == asset["id"]


@pytest.mark.parametrize("foreign", ["account_link_id", "media_reference_id"])
def test_publication_cannot_reference_another_workspace(linked_tenant, engine, foreign):
    org, _, _, link, asset = linked_tenant()
    _, _, _, other_link, other_asset = linked_tenant()
    values = dict(
        organization_id=org,
        contento_publication_id=uuid.uuid4().hex,
        account_link_id=link["id"],
        media_reference_id=asset["id"],
    )
    values[foreign] = other_link["id"] if foreign == "account_link_id" else other_asset["id"]
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(insert(publications).values(**values))


def test_link_requires_bound_workspace_and_same_tenant_account(
    linked_tenant, tenant_factory, client, engine
):
    org, _, _, _, _ = linked_tenant()
    unbound, _, headers = tenant_factory()
    acc = account(client, headers)
    for target in (unbound, org):
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(
                insert(links).values(
                    organization_id=target,
                    account_id=uuid.UUID(acc["id"]),
                    contento_account_id="unverified-remote",
                )
            )


@pytest.mark.parametrize("collision", ["account_id", "contento_account_id"])
def test_active_link_uniqueness(linked_tenant, client, engine, collision):
    org, headers, acc, link, _ = linked_tenant()
    other = account(client, headers)
    values = dict(
        organization_id=org,
        account_id=uuid.UUID(other["id"]),
        contento_account_id=uuid.uuid4().hex,
    )
    values[collision] = uuid.UUID(acc["id"]) if collision == "account_id" else link[collision]
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(insert(links).values(**values))


def test_revoked_link_remains_in_publication_history(linked_tenant, engine):
    org, _, acc, link, asset = linked_tenant()
    with engine.begin() as conn:
        pub_id = conn.scalar(
            insert(publications)
            .values(
                organization_id=org,
                contento_publication_id=uuid.uuid4().hex,
                account_link_id=link["id"],
                media_reference_id=asset["id"],
            )
            .returning(publications.c.id)
        )
        conn.execute(
            update(links).where(links.c.id == link["id"]).values(revoked_at=datetime.now(UTC))
        )
        new_id = conn.scalar(
            insert(links)
            .values(
                organization_id=org,
                account_id=uuid.UUID(acc["id"]),
                contento_account_id=link["contento_account_id"],
            )
            .returning(links.c.id)
        )
        assert new_id != link["id"]
        assert (
            conn.scalar(select(publications.c.account_link_id).where(publications.c.id == pub_id))
            == link["id"]
        )


def test_media_job_cannot_acquire_a_second_script_identity(linked_tenant, engine):
    org, _, _, _, asset = linked_tenant()
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(
            insert(media).values(
                organization_id=org,
                script_id="different-script",
                source_kind=asset["source_kind"],
                source_job_id=asset["source_job_id"],
            )
        )


def test_one_contento_publication_id_has_one_reference(linked_tenant, engine):
    org, _, _, link, asset = linked_tenant()
    values = dict(
        organization_id=org,
        contento_publication_id=uuid.uuid4().hex,
        account_link_id=link["id"],
        media_reference_id=asset["id"],
    )
    with engine.begin() as conn:
        conn.execute(insert(publications).values(**values))
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(insert(publications).values(**values))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("script_id", ""),
        ("source_job_id", " "),
        ("source_job_id", "embedded whitespace"),
        ("source_kind", "unapproved_source"),
    ],
)
def test_external_media_reference_shape(linked_tenant, engine, field, value):
    org, _, _, _, _ = linked_tenant()
    values = dict(
        organization_id=org,
        script_id="script",
        source_kind="render_job",
        source_job_id=uuid.uuid4().hex,
    )
    values[field] = value
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(insert(media).values(**values))


@pytest.mark.parametrize(
    "values",
    [
        {"planned_size": 0},
        {"planned_size": -1},
        {"degraded_below_percent": 0},
        {"degraded_below_percent": 101},
    ],
)
def test_network_dimensions_are_bounded(tenant_factory, engine, values):
    org, _, _ = tenant_factory()
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(insert(networks).values(organization_id=org, **values))


def test_old_network_does_not_receive_an_invented_target(tenant_factory, engine):
    org, _, _ = tenant_factory()
    with engine.begin() as conn:
        row = (
            conn.execute(insert(networks).values(organization_id=org).returning(networks))
            .mappings()
            .one()
        )
        assert row["planned_size"] is None
        assert row["degraded_below_percent"] == 60


def test_downgrade_guard_does_not_silently_erase_links(linked_tenant, engine, monkeypatch):
    linked_tenant()
    migration = importlib.import_module("infra.migrations.versions.0007_contento_references")
    with engine.connect() as conn:
        monkeypatch.setattr(migration.op, "get_bind", lambda: conn)
        with pytest.raises(RuntimeError, match="Contento references or network settings exist"):
            migration.downgrade()
        assert conn.scalar(select(links.c.id).limit(1)) is not None
