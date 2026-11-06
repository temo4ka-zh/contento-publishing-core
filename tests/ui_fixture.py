"""CLI fixtures for real-browser acceptance. Touch only a dedicated synthetic tenant."""

import argparse
import json
import uuid
from datetime import timedelta

from sqlalchemy import delete, insert, select
from sqlalchemy.orm import Session

from core.auth import SCOPES, generate_token, hash_token
from core.commands import now
from core.db import make_engine
from core.schema import api_keys, metadata, organizations

PREFIX = "Browser acceptance/"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["create", "remove"])
    parser.add_argument("--organization", type=uuid.UUID)
    args = parser.parse_args()
    with Session(make_engine()) as session, session.begin():
        if args.command == "create":
            org = uuid.uuid4()
            session.execute(insert(organizations).values(id=org, name=PREFIX + str(org)))
            tokens = {}
            for label, scopes in {
                "admin": SCOPES,
                "reader": {"identity:read", "accounts:read"},
            }.items():
                token = generate_token()
                session.execute(
                    insert(api_keys).values(
                        organization_id=org,
                        name="Synthetic browser test",
                        token_hash=hash_token(token),
                        scopes=sorted(scopes),
                        expires_at=now() + timedelta(minutes=30),
                    )
                )
                tokens[label] = token
            # Captured by the test runner; never logged or written to tracked files.
            print(json.dumps({"organization": str(org), **tokens}))
        else:
            org = args.organization
            if not org or session.scalar(
                select(organizations.c.name).where(organizations.c.id == org)
            ) != PREFIX + str(org):
                raise SystemExit("Refusing to remove a non-test tenant")
            for table in reversed(metadata.sorted_tables):
                if "organization_id" in table.c:
                    session.execute(delete(table).where(table.c.organization_id == org))
            session.execute(delete(organizations).where(organizations.c.id == org))
            print("Synthetic browser tenant removed.")


if __name__ == "__main__":
    main()
