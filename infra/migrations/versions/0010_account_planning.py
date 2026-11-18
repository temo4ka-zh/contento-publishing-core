"""Workspace-scoped planning and observation records. Frozen PostgreSQL DDL."""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

TABLES = (
    "account_profiles",
    "profile_sessions",
    "account_plans",
    "account_plan_days",
    "account_job_records",
    "account_pair_assessments",
)

DDL = (
    """CREATE TABLE account_profiles (
    id UUID NOT NULL,
    organization_id UUID NOT NULL,
    account_id UUID NOT NULL,
    profile_ref VARCHAR(200) NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    CONSTRAINT pk_account_profiles PRIMARY KEY (id),
    CONSTRAINT fk_account_profiles_organization_id_workspace_bindings FOREIGN KEY(organization_id) REFERENCES workspace_bindings (organization_id),
    CONSTRAINT fk_account_profiles_organization_id_social_accounts FOREIGN KEY(organization_id, account_id) REFERENCES social_accounts (organization_id, id),
    CONSTRAINT uq_account_profiles_organization_id_account_id UNIQUE (organization_id, account_id),
    CONSTRAINT uq_account_profiles_organization_id_profile_ref UNIQUE (organization_id, profile_ref),
    CONSTRAINT uq_account_profiles_organization_id_account_id_id UNIQUE (organization_id, account_id, id),
    CONSTRAINT ck_account_profiles_nonempty_profile_ref CHECK (length(trim(profile_ref)) > 0),
    CONSTRAINT fk_account_profiles_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id)
)""",
    """CREATE INDEX ix_account_profiles_organization_id ON account_profiles (organization_id)""",
    """CREATE TABLE profile_sessions (
    id UUID NOT NULL,
    organization_id UUID NOT NULL,
    account_id UUID NOT NULL,
    profile_id UUID NOT NULL,
    ended_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    CONSTRAINT pk_profile_sessions PRIMARY KEY (id),
    CONSTRAINT fk_profile_sessions_organization_id_account_profiles FOREIGN KEY(organization_id, account_id, profile_id) REFERENCES account_profiles (organization_id, account_id, id),
    CONSTRAINT ck_profile_sessions_session_time CHECK (ended_at IS NULL OR ended_at >= created_at),
    CONSTRAINT fk_profile_sessions_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id)
)""",
    """CREATE INDEX ix_profile_sessions_organization_id ON profile_sessions (organization_id)""",
    """CREATE UNIQUE INDEX uq_profile_session_open ON profile_sessions (organization_id, profile_id) WHERE ended_at IS NULL""",
    """CREATE TABLE account_plans (
    id UUID NOT NULL,
    organization_id UUID NOT NULL,
    account_id UUID NOT NULL,
    starts_on DATE NOT NULL,
    ends_on DATE NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    CONSTRAINT pk_account_plans PRIMARY KEY (id),
    CONSTRAINT fk_account_plans_organization_id_workspace_bindings FOREIGN KEY(organization_id) REFERENCES workspace_bindings (organization_id),
    CONSTRAINT fk_account_plans_organization_id_social_accounts FOREIGN KEY(organization_id, account_id) REFERENCES social_accounts (organization_id, id),
    CONSTRAINT uq_account_plans_organization_id_account_id_id UNIQUE (organization_id, account_id, id),
    CONSTRAINT ck_account_plans_plan_dates CHECK (ends_on >= starts_on),
    CONSTRAINT fk_account_plans_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id)
)""",
    """CREATE INDEX ix_account_plans_organization_id ON account_plans (organization_id)""",
    """CREATE TABLE account_plan_days (
    id UUID NOT NULL,
    organization_id UUID NOT NULL,
    account_id UUID NOT NULL,
    plan_id UUID NOT NULL,
    day_number SMALLINT NOT NULL,
    unit_limit INTEGER NOT NULL,
    CONSTRAINT pk_account_plan_days PRIMARY KEY (id),
    CONSTRAINT fk_account_plan_days_organization_id_account_plans FOREIGN KEY(organization_id, account_id, plan_id) REFERENCES account_plans (organization_id, account_id, id),
    CONSTRAINT uq_account_plan_days_organization_id_plan_id_day_number UNIQUE (organization_id, plan_id, day_number),
    CONSTRAINT uq_account_plan_days_organization_id_account_id_id UNIQUE (organization_id, account_id, id),
    CONSTRAINT ck_account_plan_days_day_budget CHECK (day_number BETWEEN 1 AND 14 AND unit_limit >= 0),
    CONSTRAINT fk_account_plan_days_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id)
)""",
    """CREATE INDEX ix_account_plan_days_organization_id ON account_plan_days (organization_id)""",
    """CREATE TABLE account_job_records (
    id UUID NOT NULL,
    organization_id UUID NOT NULL,
    account_id UUID NOT NULL,
    plan_day_id UUID,
    task_id UUID NOT NULL,
    activity VARCHAR(80) NOT NULL,
    outcome VARCHAR(20) DEFAULT 'pending' NOT NULL,
    resolved_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    CONSTRAINT pk_account_job_records PRIMARY KEY (id),
    CONSTRAINT fk_account_job_records_organization_id_workspace_bindings FOREIGN KEY(organization_id) REFERENCES workspace_bindings (organization_id),
    CONSTRAINT fk_account_job_records_organization_id_social_accounts FOREIGN KEY(organization_id, account_id) REFERENCES social_accounts (organization_id, id),
    CONSTRAINT fk_account_job_records_organization_id_tasks FOREIGN KEY(organization_id, task_id) REFERENCES tasks (organization_id, id),
    CONSTRAINT fk_account_job_records_organization_id_account_plan_days FOREIGN KEY(organization_id, account_id, plan_day_id) REFERENCES account_plan_days (organization_id, account_id, id),
    CONSTRAINT uq_account_job_records_organization_id_task_id UNIQUE (organization_id, task_id),
    CONSTRAINT ck_account_job_records_activity_required CHECK (length(trim(activity)) > 0),
    CONSTRAINT ck_account_job_records_resolved_outcome CHECK (outcome IN ('pending','completed','skipped','failed') AND ((outcome = 'pending') = (resolved_at IS NULL))),
    CONSTRAINT fk_account_job_records_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id)
)""",
    """CREATE INDEX ix_account_job_records_organization_id ON account_job_records (organization_id)""",
    """CREATE TABLE account_pair_assessments (
    id UUID NOT NULL,
    organization_id UUID NOT NULL,
    first_account_id UUID NOT NULL,
    second_account_id UUID NOT NULL,
    score SMALLINT NOT NULL,
    assessed_at TIMESTAMP WITH TIME ZONE NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    CONSTRAINT pk_account_pair_assessments PRIMARY KEY (id),
    CONSTRAINT fk_account_pair_assessments_organization_id_workspace_bindings FOREIGN KEY(organization_id) REFERENCES workspace_bindings (organization_id),
    CONSTRAINT fk_pair_first_account_id FOREIGN KEY(organization_id, first_account_id) REFERENCES social_accounts (organization_id, id),
    CONSTRAINT fk_pair_second_account_id FOREIGN KEY(organization_id, second_account_id) REFERENCES social_accounts (organization_id, id),
    CONSTRAINT uq_account_pair_assessments_organization_id_first_accou_71a4 UNIQUE (organization_id, first_account_id, second_account_id, assessed_at),
    CONSTRAINT ck_account_pair_assessments_canonical_pair CHECK (first_account_id < second_account_id),
    CONSTRAINT ck_account_pair_assessments_score_range CHECK (score BETWEEN 0 AND 100),
    CONSTRAINT fk_account_pair_assessments_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id)
)""",
    """CREATE INDEX ix_account_pair_assessments_organization_id ON account_pair_assessments (organization_id)""",
)


def upgrade():
    for statement in DDL:
        op.execute(statement)


def downgrade():
    conn = op.get_bind()
    for table in TABLES:
        if conn.scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {table})")):
            raise RuntimeError("Cannot downgrade 0010 while planning records exist")
    for table in reversed(TABLES):
        op.drop_table(table)
