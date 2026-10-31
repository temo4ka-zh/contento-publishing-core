from alembic import context

from core.db import make_engine
from core.schema import metadata

with make_engine().connect() as connection:
    context.configure(connection=connection, target_metadata=metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()
