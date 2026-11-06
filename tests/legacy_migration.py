"""Seed actual 0003-shaped data and verify additive upgrade compatibility."""

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import MetaData, Table, insert, select
from sqlalchemy.orm import Session

from core.account_import import AccountImport, cookie_cipher, import_payload
from core.auth import SCOPES, hash_token
from core.secrets import provider

ORG = uuid.UUID("79c01991-dc9a-4837-b163-7715177855fd")
KEY_ID = uuid.UUID("35505973-9f3e-4b10-982b-b49110db1215")
REF = uuid.UUID("082a229b-185b-4998-bd41-6a65920898c9")
ACCOUNT = uuid.UUID("70455f57-e2f7-4f61-9f3a-37edb14b71be")
PERSONA = uuid.UUID("cf9f903a-f039-4fdf-8f12-c282c63732c2")
TOKEN = "pub_synthetic-migration-test-token-only"
IDEM = "pre-0004-import-key"
BODY = {
    "items": [
        {
            "platform": "instagram",
            "external_id": "legacy-synthetic",
            "login": "legacy-synthetic",
            "persona_id": str(PERSONA),
            "cookies": [
                {
                    "name": "sessionid",
                    "value": "legacy-synthetic-cookie",
                    "domain": ".instagram.com",
                }
            ],
        }
    ]
}
RESPONSE = {
    "items": [
        {
            "id": str(ACCOUNT),
            "platform": "instagram",
            "login": "legacy-synthetic",
            "status": "disconnected",
            "has_cookies": True,
        }
    ]
}


def seed_v3(engine):
    metadata = MetaData()
    tables = {
        name: Table(name, metadata, autoload_with=engine)
        for name in (
            "organizations",
            "api_keys",
            "personas",
            "secret_references",
            "encrypted_cookies",
            "social_accounts",
            "idempotency_requests",
        )
    }
    cipher, digest_key = cookie_cipher()
    model = AccountImport.model_validate(BODY)
    digest = hashlib.sha256(
        json.dumps(
            ["POST", "/v1/accounts/import", import_payload(model, digest_key)],
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    ciphertext = cipher.encrypt(
        json.dumps(
            {
                "organization_id": str(ORG),
                "reference_id": str(REF),
                "cookies": [{"name": "sessionid", "value": "legacy-synthetic-cookie"}],
            }
        ).encode()
    )
    with engine.begin() as c:
        c.execute(insert(tables["organizations"]).values(id=ORG, name="Migration fixture"))
        c.execute(
            insert(tables["api_keys"]).values(
                id=KEY_ID,
                organization_id=ORG,
                name="Legacy key",
                token_hash=hash_token(TOKEN),
                scopes=list(SCOPES),
                expires_at=datetime.now(UTC) + timedelta(days=1),
            )
        )
        c.execute(
            insert(tables["personas"]).values(
                id=PERSONA, organization_id=ORG, name="Legacy persona"
            )
        )
        c.execute(
            insert(tables["secret_references"]).values(
                id=REF,
                organization_id=ORG,
                provider="encrypted_postgres",
                reference=str(REF),
                purpose="account_cookies",
            )
        )
        c.execute(
            insert(tables["encrypted_cookies"]).values(
                id=uuid.uuid4(), organization_id=ORG, secret_ref_id=REF, ciphertext=ciphertext
            )
        )
        c.execute(
            insert(tables["social_accounts"]).values(
                id=ACCOUNT,
                organization_id=ORG,
                persona_id=PERSONA,
                credential_ref_id=REF,
                platform="instagram",
                external_id="legacy-synthetic",
                login="legacy-synthetic",
                display_name="Legacy",
                status="needs_attention",
            )
        )
        c.execute(
            insert(tables["idempotency_requests"]).values(
                id=uuid.uuid4(),
                organization_id=ORG,
                api_key_id=KEY_ID,
                key=IDEM,
                request_hash=digest,
                status_code=201,
                response=RESPONSE,
            )
        )


def verify_upgrade(engine):
    from core.schema import idempotency_requests, social_accounts

    with Session(engine) as session:
        assert (
            provider.read(session, ORG, REF, "account_cookies")[0]["value"]
            == "legacy-synthetic-cookie"
        )
        a = (
            session.execute(select(social_accounts).where(social_accounts.c.id == ACCOUNT))
            .mappings()
            .one()
        )
        assert (
            a["status"] == "needs_attention"
            and a["credential_ref_id"] == REF
            and a["persona_id"] == PERSONA
        )
        assert (
            a["registered_at"] is None and a["persona_confirmed_at"] is None and a["version"] == 1
        )
        r = (
            session.execute(select(idempotency_requests).where(idempotency_requests.c.key == IDEM))
            .mappings()
            .one()
        )
        assert r["fingerprint_version"] == "legacy-v1" and r["response"] == RESPONSE
