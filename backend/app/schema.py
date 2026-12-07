"""Database schema versions (Alembic, app/migrations). On every start the server brings the database to the schema
this version of the app expects, so an upgrade keeps every project:

- a new database gets every migration in order;
- a database made before the app had migrations (it created its tables directly) is checked against the baseline
  revision, given any baseline table it lacks (the notes table arrived that way), and recorded as the baseline;
- a database at an older revision is upgraded, after a consistent copy of it is saved in <data>/backups/;
- a database written by a newer version of the app is refused with an explanation, never altered.

To change the schema, see README → "Changing the database schema".
"""
from __future__ import annotations

import logging
import os
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, create_engine, inspect

from .config import settings

log = logging.getLogger("ors.schema")
logging.getLogger("alembic").setLevel(logging.WARNING)  # one summary line below instead of Alembic's step-by-step log
MIGRATIONS = Path(__file__).resolve().parent / "migrations"
BASELINE = "0001"
KEEP_AUTOMATIC_BACKUPS = 5


class SchemaError(RuntimeError):
    """The database cannot be used by this version of the app; the message says why and what to do."""


def alembic_config(script_location: Path = MIGRATIONS) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(script_location))
    return cfg


def head_revision(script_location: Path = MIGRATIONS) -> str:
    return ScriptDirectory.from_config(alembic_config(script_location)).get_current_head()


def current_revision(db_path: Path | None = None) -> str | None:
    engine = create_engine(f"sqlite:///{db_path or settings.db_path}")
    try:
        with engine.connect() as conn:
            return MigrationContext.configure(conn).get_current_revision()
    finally:
        engine.dispose()


def backup_database(db_path: Path, dest_dir: Path, label: str) -> Path:
    """A consistent copy of the SQLite database (SQLite's online backup, safe while the app has it open)."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dest = dest_dir / f"studio-{stamp}-{label}.db"
    src, dst = sqlite3.connect(db_path), sqlite3.connect(dest)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    os.chmod(dest, 0o600)
    return dest


def _prune_automatic_backups(dest_dir: Path) -> None:
    for old in sorted(dest_dir.glob("studio-*-before-*.db"))[:-KEEP_AUTOMATIC_BACKUPS]:
        old.unlink(missing_ok=True)


def _upgrade(engine: Engine, cfg: Config, target: str) -> None:
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        try:
            command.upgrade(cfg, target)
        finally:
            cfg.attributes.pop("connection", None)


def _stamp(engine: Engine, cfg: Config, revision: str) -> None:
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        try:
            command.stamp(cfg, revision)
        finally:
            cfg.attributes.pop("connection", None)


def _adopt_unversioned(engine: Engine, cfg: Config) -> list[str]:
    """Record a database made before migrations as the baseline. Its tables must have every baseline column; any
    baseline table it lacks is created exactly as the baseline migration creates it. Returns the tables added."""
    with tempfile.TemporaryDirectory(prefix="ors-baseline-") as tmp:
        ref = create_engine(f"sqlite:///{tmp}/baseline.db")
        try:
            _upgrade(ref, cfg, BASELINE)
            with ref.connect() as rc:
                ri = inspect(rc)
                expected = {t: {c["name"] for c in ri.get_columns(t)} for t in ri.get_table_names()
                            if t != "alembic_version"}
                ddl = rc.exec_driver_sql("SELECT tbl_name, sql FROM sqlite_master WHERE sql IS NOT NULL "
                                         "ORDER BY rowid").fetchall()
        finally:
            ref.dispose()
    with engine.begin() as conn:
        di = inspect(conn)
        have = set(di.get_table_names())
        for table, cols in expected.items():
            if table in have:
                missing = cols - {c["name"] for c in di.get_columns(table)}
                if missing:
                    raise SchemaError(
                        f"The database's {table} table lacks columns this version needs ({', '.join(sorted(missing))}), "
                        "so it cannot be upgraded automatically. Restore a backup made by a released version of the "
                        "app, or start with a new data folder.")
        added = [t for t in expected if t not in have]
        for table, sql in ddl:
            if table in added:
                conn.exec_driver_sql(sql)
    _stamp(engine, cfg, BASELINE)
    return added


def upgrade_database(db_path: Path | None = None, script_location: Path = MIGRATIONS,
                     backup_dir: Path | None = None) -> dict:
    """Bring the database to the newest revision. Returns what was done:
    {"from": revision or None, "to": head, "adopted": bool, "added_tables": [...], "backup": path or None}."""
    db_path = db_path or settings.db_path
    backup_dir = backup_dir or (settings.data_dir / "backups")
    cfg = alembic_config(script_location)
    script = ScriptDirectory.from_config(cfg)
    head = script.get_current_head()
    known = {rev.revision for rev in script.walk_revisions()}
    # A plain connection: foreign keys stay OFF while migrations run. SQLite batch mode rebuilds a table by copying
    # it and dropping the old one; with foreign keys on, that drop would delete every row that refers to it.
    engine = create_engine(f"sqlite:///{db_path}")
    try:
        with engine.connect() as conn:
            current = MigrationContext.configure(conn).get_current_revision()
            tables = set(inspect(conn).get_table_names()) - {"alembic_version"}
        result = {"from": current, "to": head, "adopted": False, "added_tables": [], "backup": None}
        if current is not None and current not in known:
            raise SchemaError(
                f"The database was last used by a newer version of the app (schema {current}; this version knows up "
                f"to {head}). Update the app to that version or later, or restore a backup made with this version. "
                "Nothing was changed.")
        if current is None and tables:
            result["backup"] = str(backup_database(db_path, backup_dir, "before-migrations"))
            result["added_tables"] = _adopt_unversioned(engine, cfg)
            result["adopted"] = True
            current = BASELINE
            log.info("Recorded the existing database as schema %s%s", BASELINE,
                     f" (added tables: {', '.join(result['added_tables'])})" if result["added_tables"] else "")
        if current != head:
            if current is not None and result["backup"] is None:
                result["backup"] = str(backup_database(db_path, backup_dir, f"before-{head}"))
            _upgrade(engine, cfg, "head")
            with engine.connect() as conn:
                broken = conn.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
            if broken:
                raise SchemaError(f"After upgrading, {len(broken)} rows refer to rows that do not exist. The database "
                                  f"before the upgrade is saved at {result['backup']}.")
            log.info("Upgraded the database schema from %s to %s", current or "empty", head)
        if result["backup"]:
            _prune_automatic_backups(backup_dir)
        return result
    finally:
        engine.dispose()
