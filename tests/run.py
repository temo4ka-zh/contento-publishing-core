"""Run migrations and integration tests in a disposable database, never the dev DB."""

import os
import subprocess
import sys
import uuid

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url


def main():
    original = make_url(os.environ["DATABASE_URL"])
    admin = create_engine(original.set(database="postgres"), isolation_level="AUTOCOMMIT")
    name = "test_publishing_" + uuid.uuid4().hex
    with admin.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    os.environ["DATABASE_URL"] = original.set(database=name).render_as_string(hide_password=False)
    from core.config import settings

    settings.cache_clear()
    try:
        config = Config("alembic.ini")
        from tests.legacy_migration import seed_v3, verify_upgrade

        engine = create_engine(os.environ["DATABASE_URL"])
        command.upgrade(config, "0003")
        seed_v3(engine)
        command.upgrade(config, "head")
        verify_upgrade(engine)
        command.check(config)
        engine.dispose()
        command.downgrade(config, "base")
        engine = create_engine(os.environ["DATABASE_URL"])
        assert set(inspect(engine).get_table_names()) <= {"alembic_version"}
        engine.dispose()
        command.upgrade(config, "0003")
        engine = create_engine(os.environ["DATABASE_URL"])
        seed_v3(engine)
        command.upgrade(config, "head")
        verify_upgrade(engine)
        engine.dispose()
        return subprocess.call([sys.executable, "-m", "pytest", "-q"])
    finally:
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        admin.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
