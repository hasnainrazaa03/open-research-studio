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

import hashlib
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
from sqlalchemy import Engine, create_engine, event, inspect
from sqlalchemy.exc import DBAPIError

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


def migration_engine(db_path: Path) -> Engine:
    """An engine for changing the schema. Foreign keys stay OFF (SQLite batch mode rebuilds a table by copying it and
    dropping the old one; with foreign keys on, that drop would delete every row that refers to it). And schema
    changes are transactional: Python's sqlite3 driver commits before DDL on its own, so it is told to leave
    transactions alone and BEGIN is issued explicitly (SQLAlchemy's documented pysqlite recipe). A migration that
    fails partway is then rolled back completely."""
    engine = create_engine(f"sqlite:///{db_path}")

    @event.listens_for(engine, "connect")
    def _no_driver_transactions(dbapi_connection, _record):  # pragma: no cover - trivial
        dbapi_connection.isolation_level = None

    @event.listens_for(engine, "begin")
    def _begin(conn):  # pragma: no cover - trivial
        conn.exec_driver_sql("BEGIN")

    return engine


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


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _backup_once(db_path: Path, dest_dir: Path, label: str) -> Path:
    """A copy before changing the schema, unless the newest copy with the same label is identical (a start that was
    refused, or an upgrade that failed and was rolled back, must not pile up copies at every restart)."""
    try:
        fresh = backup_database(db_path, dest_dir, label)
        same = [p for p in sorted(dest_dir.glob(f"studio-*-{label}.db")) if p != fresh]
        if same and _file_sha256(same[-1]) == _file_sha256(fresh):
            fresh.unlink()
            return same[-1]
        return fresh
    except (OSError, sqlite3.Error) as exc:
        raise SchemaError(f"Could not save a copy of the database in {dest_dir} before changing it ({exc}). Nothing "
                          "was changed. Free some disk space or make that folder writable, then start again.") from exc


def _prune_automatic_backups(dest_dir: Path) -> None:
    for old in sorted(dest_dir.glob("studio-*-before-*.db"))[:-KEEP_AUTOMATIC_BACKUPS]:
        old.unlink(missing_ok=True)


def _orphans(conn) -> int:
    return len(conn.exec_driver_sql("PRAGMA foreign_key_check").fetchall())


def _upgrade(engine: Engine, cfg: Config, target: str, orphans_before: int | None = None) -> None:
    """Run the migrations up to ``target`` in one transaction. With ``orphans_before``, also refuse (and roll back)
    an upgrade that leaves more rows pointing at rows that do not exist than there were before it."""
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        try:
            command.upgrade(cfg, target)
        finally:
            cfg.attributes.pop("connection", None)
        if orphans_before is not None and (after := _orphans(conn)) > orphans_before:
            raise SchemaError(f"The upgrade would leave {after - orphans_before} rows referring to rows that do not "
                              "exist, so it was rolled back.")


def _adopt_unversioned(engine: Engine, cfg: Config) -> list[str]:
    """Record a database made before migrations as the baseline. Its tables must have every baseline column; any
    baseline table it lacks is created exactly as the baseline migration creates it. Returns the tables added."""
    with tempfile.TemporaryDirectory(prefix="ors-baseline-") as tmp:
        ref = migration_engine(Path(tmp) / "baseline.db")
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
        cfg.attributes["connection"] = conn  # recorded in the same transaction as the tables it adds
        try:
            command.stamp(cfg, BASELINE)
        finally:
            cfg.attributes.pop("connection", None)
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
    engine = migration_engine(db_path)
    try:
        try:
            with engine.connect() as conn:
                current = MigrationContext.configure(conn).get_current_revision()
                tables = set(inspect(conn).get_table_names()) - {"alembic_version"}
                orphans = _orphans(conn) if tables else 0
        except DBAPIError as exc:
            raise SchemaError(f"The database file {db_path} cannot be read ({exc.orig}). It may be damaged: restore a "
                              "backup into a new data folder (README → Backups). Nothing was changed.") from exc
        if orphans:
            log.warning("The database has %d rows that refer to rows that do not exist (from before this start).",
                        orphans)
        result = {"from": current, "to": head, "adopted": False, "added_tables": [], "backup": None}
        if current is not None and current not in known:
            raise SchemaError(
                f"The database was last used by a newer version of the app (schema {current}; this version knows up "
                f"to {head}). Update the app to that version or later, or restore a backup made with this version. "
                "Nothing was changed.")
        if current is None and tables:
            result["backup"] = str(_backup_once(db_path, backup_dir, "before-migrations"))
            result["added_tables"] = _adopt_unversioned(engine, cfg)
            result["adopted"] = True
            current = BASELINE
            log.info("Recorded the existing database as schema %s%s", BASELINE,
                     f" (added tables: {', '.join(result['added_tables'])})" if result["added_tables"] else "")
        if current != head:
            if current is not None and result["backup"] is None:
                result["backup"] = str(_backup_once(db_path, backup_dir, f"before-{head}"))
            try:
                _upgrade(engine, cfg, "head", orphans_before=orphans)
            except Exception as exc:  # noqa: BLE001 - every failure becomes an explanation, and nothing is changed
                why = str(exc) if isinstance(exc, SchemaError) else f"{type(exc).__name__}: {exc}"
                raise SchemaError(
                    f"Upgrading the database from schema {current or 'empty'} to {head} failed ({why}). Nothing was "
                    "changed: the upgrade was rolled back." + (f" A copy of the database from before is at "
                    f"{result['backup']}." if result["backup"] else "") + " Start the previous version of the app, "
                    "or report the problem.") from exc
            log.info("Upgraded the database schema from %s to %s", current or "empty", head)
        if result["backup"]:
            _prune_automatic_backups(backup_dir)
        return result
    finally:
        engine.dispose()
