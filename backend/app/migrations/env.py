"""Alembic environment. The server runs upgrades itself on start (app/schema.py), passing its connection in
``config.attributes["connection"]``; the ``alembic`` command (backend/alembic.ini) connects to ORS_DATA_DIR's
database. Batch mode lets SQLite alter tables (it copies them), and the models' metadata is the target that
``alembic revision --autogenerate`` compares the database with."""
from __future__ import annotations

from alembic import context
from app import models  # noqa: F401  (registers the tables)
from app.config import settings
from app.db import Base

config = context.config
target_metadata = Base.metadata


def _configure(**kw) -> None:
    # transactional_ddl: every migration of one run in a single transaction (see app/schema.py: migration_engine).
    context.configure(target_metadata=target_metadata, render_as_batch=True, compare_type=True,
                      transactional_ddl=True, **kw)


def run_offline() -> None:
    _configure(url=f"sqlite:///{settings.db_path}", literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_online() -> None:
    connection = config.attributes.get("connection")
    if connection is not None:
        _configure(connection=connection)
        with context.begin_transaction():
            context.run_migrations()
        return
    # From the command line: foreign keys stay off while batch mode copies tables, and DDL is transactional.
    from app.schema import migration_engine

    engine = migration_engine(settings.db_path)
    with engine.connect() as conn:
        _configure(connection=conn)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_offline()
else:
    run_online()
