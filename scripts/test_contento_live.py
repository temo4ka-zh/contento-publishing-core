"""Run the opt-in two-application test using a disposable Core database."""

import os
import subprocess
import sys
import uuid

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url


def main():
    source = make_url(os.environ["CONTENTO_LIVE_DATABASE_URL"])
    if source.database != "gov09" or source.host not in {"127.0.0.1", "localhost"}:
        raise SystemExit("Only the isolated loopback gov09 test server is permitted.")
    name = "test_publishing_" + uuid.uuid4().hex
    url = source.set(drivername="postgresql+psycopg")
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as db:
        db.execute(text(f'CREATE DATABASE "{name}"'))
    os.environ["DATABASE_URL"] = url.set(database=name).render_as_string(hide_password=False)
    os.environ.setdefault("API_KEY_PEPPER", "synthetic-test-pepper-" * 3)
    os.environ.setdefault("S3_ACCESS_KEY", "unused")
    os.environ.setdefault("S3_SECRET_KEY", "unused")
    from cryptography.fernet import Fernet

    os.environ["COOKIE_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
    os.environ["IMPORT_FINGERPRINT_KEY"] = Fernet.generate_key().decode()
    try:
        command.upgrade(Config("alembic.ini"), "head")
        return subprocess.call(
            [sys.executable, "-m", "pytest", "-q", "tests/test_contento_live.py"]
        )
    finally:
        with admin.connect() as db:
            db.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        admin.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
