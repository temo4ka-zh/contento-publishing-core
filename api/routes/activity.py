"""Read workspace activity records without starting work on a platform."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select

from api.dependencies import Db, require_scope
from core import commands
from core.auth import Principal
from core.schema import account_job_records, social_accounts

router = APIRouter(tags=["account-activity"])


class ActivityRecord(BaseModel):
    id: UUID
    account_id: UUID
    task_id: UUID
    plan_day_id: UUID | None
    activity: str
    outcome: Literal["pending", "completed", "skipped", "failed"]
    resolved_at: datetime | None
    created_at: datetime


@router.get("/v1/accounts/{account_id}/activity-records", response_model=list[ActivityRecord])
def activity_records(
    account_id: UUID,
    session: Db,
    principal: Annotated[Principal, Depends(require_scope("accounts:read"))],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    org = principal.organization_id
    commands.get(session, social_accounts, org, account_id)
    return (
        session.execute(
            select(account_job_records)
            .where(
                account_job_records.c.organization_id == org,
                account_job_records.c.account_id == account_id,
            )
            .order_by(account_job_records.c.created_at.desc(), account_job_records.c.id)
            .limit(limit)
            .offset(offset)
        )
        .mappings()
        .all()
    )
