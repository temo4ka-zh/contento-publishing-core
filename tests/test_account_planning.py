import importlib
from datetime import UTC, date, datetime
from uuid import UUID

import pytest
from sqlalchemy import insert
from sqlalchemy.exc import IntegrityError

from core.schema import (
    account_job_records,
    account_pair_assessments,
    account_plan_days,
    account_plans,
    account_profiles,
    profile_sessions,
    tasks,
)
from tests.test_contento_reference_schema import linked_tenant  # noqa: F401


def test_planning_storage_and_activity_readout(client, linked_tenant, engine):  # noqa: F811
    org, h, card, _, _ = linked_tenant()
    other, other_h, other_card, _, _ = linked_tenant()
    a, b = UUID(card["id"]), UUID(other_card["id"])
    base = dict(organization_id=org, account_id=a)
    with engine.begin() as db:

        def add(table, **values):
            return db.scalar(insert(table).values(**values).returning(table.c.id))

        def refused(table, **values):
            with pytest.raises(IntegrityError), db.begin_nested():
                add(table, **values)

        prof = add(account_profiles, **base, profile_ref="inventory-A")
        add(profile_sessions, **base, profile_id=prof)
        refused(profile_sessions, **base, profile_id=prof)
        refused(profile_sessions, organization_id=other, account_id=b, profile_id=prof)
        plan = add(account_plans, **base, starts_on=date(2026, 1, 1), ends_on=date(2026, 1, 14))
        day = add(account_plan_days, **base, plan_id=plan, day_number=1, unit_limit=2)
        refused(
            account_plan_days,
            organization_id=other,
            account_id=b,
            plan_id=plan,
            day_number=2,
            unit_limit=1,
        )
        refused(account_plan_days, **base, plan_id=plan, day_number=15, unit_limit=1)
        task = add(tasks, organization_id=org, kind="manual_review")
        args = dict(**base, task_id=task, plan_day_id=day, activity="editorial_review")
        refused(account_job_records, **args, outcome="completed")
        j = add(account_job_records, **args)
        refused(account_job_records, **args)
        first, second = sorted([a, b])
        refused(
            account_pair_assessments,
            organization_id=org,
            first_account_id=first,
            second_account_id=second,
            score=12,
            assessed_at=datetime.now(UTC),
        )
    path = f"/v1/accounts/{a}/activity-records"
    r = client.get(path, headers=h)
    assert r.status_code == 200 and [(x["id"], x["outcome"]) for x in r.json()] == [
        (str(j), "pending")
    ]
    assert client.get(path, headers=other_h).status_code == 404
    assert client.get(path).status_code == 401
    migration = importlib.import_module("infra.migrations.versions.0010_account_planning")
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    with (
        engine.begin() as db,
        Operations.context(MigrationContext.configure(db)),
        pytest.raises(RuntimeError, match="planning records"),
    ):
        migration.downgrade()


def test_pair_history_preserves_order_and_valid_score(client, linked_tenant, engine):  # noqa: F811
    from tests.stage1_helpers import account

    org, h, card, _, _ = linked_tenant()
    a, b = sorted([UUID(card["id"]), UUID(account(client, h)["id"])])
    stamp = datetime.now(UTC)
    with engine.begin() as db:

        def record(x, y, score):
            db.execute(
                insert(account_pair_assessments).values(
                    organization_id=org,
                    first_account_id=x,
                    second_account_id=y,
                    score=score,
                    assessed_at=stamp,
                )
            )

        for x, y, score in ((a, a, 0), (b, a, 20), (a, b, 101)):
            with pytest.raises(IntegrityError), db.begin_nested():
                record(x, y, score)
        record(a, b, 20)
        with pytest.raises(IntegrityError), db.begin_nested():
            record(a, b, 30)
