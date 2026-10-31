"""Initial authorized-publishing foundation. Immutable schema snapshot."""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

UP_SQL = [
    "CREATE TABLE organizations (\n\tid UUID NOT NULL, \n\tname VARCHAR(200) NOT NULL, \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tCONSTRAINT pk_organizations PRIMARY KEY (id)\n)",
    "CREATE TABLE api_keys (\n\tid UUID NOT NULL, \n\torganization_id UUID NOT NULL, \n\tname VARCHAR(200) NOT NULL, \n\ttoken_hash VARCHAR(64) NOT NULL, \n\tscopes VARCHAR(80)[] NOT NULL, \n\texpires_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\trevoked_at TIMESTAMP WITH TIME ZONE, \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tCONSTRAINT pk_api_keys PRIMARY KEY (id), \n\tCONSTRAINT uq_api_keys_organization_id_id UNIQUE (organization_id, id), \n\tCONSTRAINT fk_api_keys_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id), \n\tCONSTRAINT uq_api_keys_token_hash UNIQUE (token_hash)\n)",
    "CREATE INDEX ix_api_keys_organization_id ON api_keys (organization_id)",
    "CREATE TABLE assets (\n\tid UUID NOT NULL, \n\torganization_id UUID NOT NULL, \n\tobject_key VARCHAR(500) NOT NULL, \n\tsha256 VARCHAR(64) NOT NULL, \n\tmime_type VARCHAR(100) NOT NULL, \n\tbyte_size BIGINT NOT NULL, \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tCONSTRAINT pk_assets PRIMARY KEY (id), \n\tCONSTRAINT uq_assets_organization_id_id UNIQUE (organization_id, id), \n\tCONSTRAINT uq_assets_organization_id_object_key UNIQUE (organization_id, object_key), \n\tCONSTRAINT ck_assets_positive_size CHECK (byte_size > 0), \n\tCONSTRAINT ck_assets_sha256 CHECK (sha256 ~ '^[a-f0-9]{64}$'), \n\tCONSTRAINT fk_assets_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id)\n)",
    "CREATE INDEX ix_assets_organization_id ON assets (organization_id)",
    "CREATE TABLE outbox_events (\n\tid UUID NOT NULL, \n\torganization_id UUID NOT NULL, \n\tevent_type VARCHAR(100) NOT NULL, \n\taggregate_id UUID NOT NULL, \n\tpayload JSONB NOT NULL, \n\tdelivered_at TIMESTAMP WITH TIME ZONE, \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tCONSTRAINT pk_outbox_events PRIMARY KEY (id), \n\tCONSTRAINT fk_outbox_events_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id)\n)",
    "CREATE INDEX ix_outbox_events_organization_id ON outbox_events (organization_id)",
    "CREATE INDEX ix_outbox_undelivered ON outbox_events (created_at) WHERE delivered_at IS NULL",
    "CREATE TABLE personas (\n\tid UUID NOT NULL, \n\torganization_id UUID NOT NULL, \n\tname VARCHAR(200) NOT NULL, \n\tdescription TEXT DEFAULT '' NOT NULL, \n\tis_virtual BOOLEAN DEFAULT true NOT NULL, \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tCONSTRAINT pk_personas PRIMARY KEY (id), \n\tCONSTRAINT uq_personas_organization_id_id UNIQUE (organization_id, id), \n\tCONSTRAINT fk_personas_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id)\n)",
    "CREATE INDEX ix_personas_organization_id ON personas (organization_id)",
    "CREATE TABLE secret_references (\n\tid UUID NOT NULL, \n\torganization_id UUID NOT NULL, \n\tprovider VARCHAR(40) NOT NULL, \n\treference VARCHAR(500) NOT NULL, \n\tpurpose VARCHAR(80) NOT NULL, \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tCONSTRAINT pk_secret_references PRIMARY KEY (id), \n\tCONSTRAINT uq_secret_references_organization_id_id UNIQUE (organization_id, id), \n\tCONSTRAINT uq_secret_references_organization_id_provider_reference UNIQUE (organization_id, provider, reference), \n\tCONSTRAINT fk_secret_references_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id)\n)",
    "CREATE INDEX ix_secret_references_organization_id ON secret_references (organization_id)",
    "CREATE TABLE audit_events (\n\tid UUID NOT NULL, \n\torganization_id UUID NOT NULL, \n\tapi_key_id UUID, \n\trequest_id VARCHAR(36) NOT NULL, \n\taction VARCHAR(100) NOT NULL, \n\tentity_id UUID, \n\tdetails JSONB DEFAULT '{}' NOT NULL, \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tCONSTRAINT pk_audit_events PRIMARY KEY (id), \n\tCONSTRAINT fk_audit_events_organization_id_api_keys FOREIGN KEY(organization_id, api_key_id) REFERENCES api_keys (organization_id, id), \n\tCONSTRAINT fk_audit_events_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id)\n)",
    "CREATE INDEX ix_audit_events_organization_id ON audit_events (organization_id)",
    "CREATE TABLE idempotency_requests (\n\tid UUID NOT NULL, \n\torganization_id UUID NOT NULL, \n\tapi_key_id UUID NOT NULL, \n\tkey VARCHAR(128) NOT NULL, \n\trequest_hash VARCHAR(64) NOT NULL, \n\tstatus_code INTEGER NOT NULL, \n\tresponse JSONB NOT NULL, \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tCONSTRAINT pk_idempotency_requests PRIMARY KEY (id), \n\tCONSTRAINT fk_idempotency_requests_organization_id_api_keys FOREIGN KEY(organization_id, api_key_id) REFERENCES api_keys (organization_id, id), \n\tCONSTRAINT uq_idempotency_requests_organization_id_api_key_id_key UNIQUE (organization_id, api_key_id, key), \n\tCONSTRAINT fk_idempotency_requests_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id)\n)",
    "CREATE INDEX ix_idempotency_requests_organization_id ON idempotency_requests (organization_id)",
    "CREATE TABLE social_accounts (\n\tid UUID NOT NULL, \n\torganization_id UUID NOT NULL, \n\tpersona_id UUID, \n\tcredential_ref_id UUID, \n\tplatform VARCHAR(30) NOT NULL, \n\texternal_id VARCHAR(200) NOT NULL, \n\tdisplay_name VARCHAR(200) NOT NULL, \n\tstatus VARCHAR(30) DEFAULT 'disconnected' NOT NULL, \n\tauthorization_confirmed_at TIMESTAMP WITH TIME ZONE, \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tCONSTRAINT pk_social_accounts PRIMARY KEY (id), \n\tCONSTRAINT uq_social_accounts_organization_id_id UNIQUE (organization_id, id), \n\tCONSTRAINT fk_social_accounts_organization_id_personas FOREIGN KEY(organization_id, persona_id) REFERENCES personas (organization_id, id), \n\tCONSTRAINT fk_social_accounts_organization_id_secret_references FOREIGN KEY(organization_id, credential_ref_id) REFERENCES secret_references (organization_id, id), \n\tCONSTRAINT uq_social_accounts_organization_id_platform_external_id UNIQUE (organization_id, platform, external_id), \n\tCONSTRAINT ck_social_accounts_platform CHECK (platform IN ('instagram','youtube','tiktok')), \n\tCONSTRAINT ck_social_accounts_status CHECK (status IN ('disconnected','connected','needs_attention','disabled')), \n\tCONSTRAINT ck_social_accounts_connected_authorized CHECK (status <> 'connected' OR (authorization_confirmed_at IS NOT NULL AND credential_ref_id IS NOT NULL)), \n\tCONSTRAINT fk_social_accounts_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id)\n)",
    "CREATE INDEX ix_social_accounts_organization_id ON social_accounts (organization_id)",
    "CREATE TABLE webhook_endpoints (\n\tid UUID NOT NULL, \n\torganization_id UUID NOT NULL, \n\turl VARCHAR(1000) NOT NULL, \n\tsecret_ref_id UUID NOT NULL, \n\tenabled BOOLEAN DEFAULT false NOT NULL, \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tCONSTRAINT pk_webhook_endpoints PRIMARY KEY (id), \n\tCONSTRAINT uq_webhook_endpoints_organization_id_id UNIQUE (organization_id, id), \n\tCONSTRAINT fk_webhook_endpoints_organization_id_secret_references FOREIGN KEY(organization_id, secret_ref_id) REFERENCES secret_references (organization_id, id), \n\tCONSTRAINT ck_webhook_endpoints_https CHECK (url LIKE 'https://%%'), \n\tCONSTRAINT fk_webhook_endpoints_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id)\n)",
    "CREATE INDEX ix_webhook_endpoints_organization_id ON webhook_endpoints (organization_id)",
    "CREATE TABLE publications (\n\tid UUID NOT NULL, \n\torganization_id UUID NOT NULL, \n\taccount_id UUID NOT NULL, \n\tasset_id UUID NOT NULL, \n\tcaption TEXT DEFAULT '' NOT NULL, \n\tscheduled_at TIMESTAMP WITH TIME ZONE, \n\tstatus VARCHAR(30) DEFAULT 'draft' NOT NULL, \n\texternal_post_id VARCHAR(200), \n\tverified_at TIMESTAMP WITH TIME ZONE, \n\terror_code VARCHAR(100), \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tCONSTRAINT pk_publications PRIMARY KEY (id), \n\tCONSTRAINT uq_publications_organization_id_id UNIQUE (organization_id, id), \n\tCONSTRAINT fk_publications_organization_id_social_accounts FOREIGN KEY(organization_id, account_id) REFERENCES social_accounts (organization_id, id), \n\tCONSTRAINT fk_publications_organization_id_assets FOREIGN KEY(organization_id, asset_id) REFERENCES assets (organization_id, id), \n\tCONSTRAINT ck_publications_status CHECK (status IN ('draft','scheduled','processing','unknown','published','failed','cancelled')), \n\tCONSTRAINT ck_publications_verified_result CHECK (status <> 'published' OR (external_post_id IS NOT NULL AND verified_at IS NOT NULL)), \n\tCONSTRAINT uq_publications_organization_id_account_id_external_post_id UNIQUE (organization_id, account_id, external_post_id), \n\tCONSTRAINT fk_publications_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id)\n)",
    "CREATE INDEX ix_publications_organization_id ON publications (organization_id)",
    "CREATE INDEX ix_publications_schedule ON publications (status, scheduled_at)",
    "CREATE TABLE metric_snapshots (\n\tid UUID NOT NULL, \n\torganization_id UUID NOT NULL, \n\tpublication_id UUID NOT NULL, \n\tobserved_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\tmetrics JSONB NOT NULL, \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tCONSTRAINT pk_metric_snapshots PRIMARY KEY (id), \n\tCONSTRAINT fk_metric_snapshots_organization_id_publications FOREIGN KEY(organization_id, publication_id) REFERENCES publications (organization_id, id), \n\tCONSTRAINT uq_metric_snapshots_organization_id_publication_id_observed_at UNIQUE (organization_id, publication_id, observed_at), \n\tCONSTRAINT fk_metric_snapshots_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id)\n)",
    "CREATE INDEX ix_metric_snapshots_organization_id ON metric_snapshots (organization_id)",
    "CREATE TABLE tasks (\n\tid UUID NOT NULL, \n\torganization_id UUID NOT NULL, \n\tpublication_id UUID, \n\tkind VARCHAR(40) NOT NULL, \n\tstatus VARCHAR(30) DEFAULT 'queued' NOT NULL, \n\tattempts INTEGER DEFAULT '0' NOT NULL, \n\tavailable_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tlease_until TIMESTAMP WITH TIME ZONE, \n\tpayload JSONB DEFAULT '{}' NOT NULL, \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tCONSTRAINT pk_tasks PRIMARY KEY (id), \n\tCONSTRAINT uq_tasks_organization_id_id UNIQUE (organization_id, id), \n\tCONSTRAINT fk_tasks_organization_id_publications FOREIGN KEY(organization_id, publication_id) REFERENCES publications (organization_id, id), \n\tCONSTRAINT ck_tasks_kind CHECK (kind IN ('publish','reconcile','collect_metrics','manual_review')), \n\tCONSTRAINT ck_tasks_status CHECK (status IN ('queued','running','completed','failed','cancelled')), \n\tCONSTRAINT ck_tasks_attempts CHECK (attempts >= 0), \n\tCONSTRAINT fk_tasks_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id)\n)",
    "CREATE INDEX ix_tasks_dispatch ON tasks (status, available_at)",
    "CREATE INDEX ix_tasks_organization_id ON tasks (organization_id)",
]

DOWN_SQL = [
    "DROP TABLE tasks",
    "DROP TABLE metric_snapshots",
    "DROP TABLE publications",
    "DROP TABLE webhook_endpoints",
    "DROP TABLE social_accounts",
    "DROP TABLE idempotency_requests",
    "DROP TABLE audit_events",
    "DROP TABLE secret_references",
    "DROP TABLE personas",
    "DROP TABLE outbox_events",
    "DROP TABLE assets",
    "DROP TABLE api_keys",
    "DROP TABLE organizations",
]


def upgrade():
    for statement in UP_SQL:
        op.execute(statement)


def downgrade():
    for statement in DOWN_SQL:
        op.execute(statement)
