"""Operator-only provisioning; no public endpoint can mint API keys."""

import argparse
import json
import uuid
from datetime import UTC, datetime, timedelta

import boto3
from botocore.exceptions import ClientError
from sqlalchemy import insert, select, update
from sqlalchemy.orm import Session

from core.auth import SCOPES, generate_token, hash_token
from core.config import settings
from core.db import make_engine
from core.schema import api_keys, audit_events, organizations, personas

DEV_ORG_ID = uuid.UUID("0b95d51a-dac9-43ee-8b07-73f168b05484")
DEV_PERSONA_ID = uuid.UUID("d4e80f20-3e1e-46b6-8ac5-5f8f09ed3698")


def seed():
    """Only synthetic fixtures; no platform credentials or real social accounts."""
    with Session(make_engine()) as session, session.begin():
        if not session.scalar(select(organizations.c.id).where(organizations.c.id == DEV_ORG_ID)):
            session.execute(insert(organizations).values(id=DEV_ORG_ID, name="Local development"))
        if not session.scalar(select(personas.c.id).where(personas.c.id == DEV_PERSONA_ID)):
            session.execute(
                insert(personas).values(
                    id=DEV_PERSONA_ID,
                    organization_id=DEV_ORG_ID,
                    name="Demo virtual author",
                    description="Synthetic development fixture.",
                    is_virtual=True,
                )
            )
    config = settings()
    s3 = boto3.client(
        "s3",
        endpoint_url=config.s3_endpoint,
        aws_access_key_id=config.s3_access_key.get_secret_value(),
        aws_secret_access_key=config.s3_secret_key.get_secret_value(),
        region_name="us-east-1",
    )
    try:
        s3.head_bucket(Bucket=config.s3_bucket)
    except ClientError as error:
        if error.response["Error"]["Code"] not in {"404", "NoSuchBucket"}:
            raise
        s3.create_bucket(Bucket=config.s3_bucket)
    print("Development organization, persona and test bucket ready; no API keys created.")


def create_key(org_id, name, scopes, days):
    if not scopes or set(scopes) - SCOPES:
        raise SystemExit("Unknown or empty scopes.")
    if not 1 <= days <= 365:
        raise SystemExit("Key expiry must be between 1 and 365 days.")
    token, key_id = generate_token(), uuid.uuid4()
    with Session(make_engine()) as session, session.begin():
        if not session.scalar(select(organizations.c.id).where(organizations.c.id == org_id)):
            raise SystemExit("Organization does not exist.")
        session.execute(
            insert(api_keys).values(
                id=key_id,
                organization_id=org_id,
                name=name,
                token_hash=hash_token(token),
                scopes=sorted(set(scopes)),
                expires_at=datetime.now(UTC) + timedelta(days=days),
            )
        )
        session.execute(
            insert(audit_events).values(
                organization_id=org_id,
                request_id=str(uuid.uuid4()),
                action="api_key.created",
                entity_id=key_id,
                details={"actor": "operator_cli"},
            )
        )
    # This is the sole display of the plaintext key. Redirect into a private file.
    print(json.dumps({"key_id": str(key_id), "organization_id": str(org_id), "api_key": token}))


def revoke_key(key_id):
    with Session(make_engine()) as session, session.begin():
        row = (
            session.execute(select(api_keys).where(api_keys.c.id == key_id).with_for_update())
            .mappings()
            .first()
        )
        if not row:
            raise SystemExit("Key not found.")
        if not row["revoked_at"]:
            session.execute(
                update(api_keys).where(api_keys.c.id == key_id).values(revoked_at=datetime.now(UTC))
            )
            session.execute(
                insert(audit_events).values(
                    organization_id=row["organization_id"],
                    request_id=str(uuid.uuid4()),
                    action="api_key.revoked",
                    entity_id=key_id,
                    details={"actor": "operator_cli"},
                )
            )
    print("API key revoked.")


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("seed")
    rotate = sub.add_parser("rotate-secrets")
    rotate.add_argument("--organization", type=uuid.UUID, required=True)
    create = sub.add_parser("create-key")
    create.add_argument("--organization", type=uuid.UUID, default=DEV_ORG_ID)
    create.add_argument("--name", required=True)
    create.add_argument("--scopes", nargs="+", required=True, choices=sorted(SCOPES))
    create.add_argument("--days", type=int, default=30)
    revoke = sub.add_parser("revoke-key")
    revoke.add_argument("key_id", type=uuid.UUID)
    bind = sub.add_parser("bind-workspace")
    bind.add_argument("--workspace", required=True)
    bind.add_argument("--name", required=True)
    grant = sub.add_parser("grant-user")
    grant.add_argument("--workspace", required=True)
    grant.add_argument("--user", required=True)
    grant.add_argument("--scopes", nargs="+", required=True, choices=sorted(SCOPES))
    ungrant = sub.add_parser("revoke-user")
    ungrant.add_argument("user_id", type=uuid.UUID)
    args = parser.parse_args()
    if args.command in {"bind-workspace", "grant-user", "revoke-user"}:
        from core.access_admin import create_workspace, grant_user, revoke_user

        with Session(make_engine()) as session, session.begin():
            if args.command == "bind-workspace":
                result = create_workspace(session, args.workspace, args.name)
            elif args.command == "grant-user":
                result = grant_user(session, args.workspace, args.user, args.scopes)
            else:
                revoke_user(session, args.user_id)
                result = args.user_id
        print(json.dumps({"id": str(result), "action": args.command}))
        return
    if args.command == "rotate-secrets":
        from core.secrets import rotate

        with Session(make_engine()) as session, session.begin():
            if not session.scalar(
                select(organizations.c.id)
                .where(organizations.c.id == args.organization)
                .with_for_update()
            ):
                raise SystemExit("Organization does not exist.")
            count = rotate(session, args.organization)
            session.execute(
                insert(audit_events).values(
                    organization_id=args.organization,
                    request_id=str(uuid.uuid4()),
                    action="secrets.rotated",
                    details={"actor": "operator_cli", "count": count},
                )
            )
        print(f"Re-encrypted {count} secrets. Keep old keys for legacy idempotency records.")
    elif args.command == "seed":
        seed()
    elif args.command == "create-key":
        create_key(args.organization, args.name, args.scopes, args.days)
    else:
        revoke_key(args.key_id)


if __name__ == "__main__":
    main()
