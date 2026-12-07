"""Schema migrations: upgrades keep every project, older databases are adopted, newer ones are refused, and the
models never drift from the migrations (a model change without a migration fails here)."""
from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import create_engine

from app import models  # noqa: F401
from app.db import Base
from app.schema import (BASELINE, MIGRATIONS, SchemaError, _prune_automatic_backups, current_revision, head_revision,
                        upgrade_database)


def _rows(db: Path, sql: str) -> list[tuple]:
    con = sqlite3.connect(db)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def _legacy_db(path: Path, without: set[str] = frozenset()) -> None:
    """A database as earlier versions made it: tables created directly from the models, no version record."""
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine, tables=[t for name, t in Base.metadata.tables.items() if name not in without])
    engine.dispose()
    con = sqlite3.connect(path)
    con.execute("INSERT INTO projects (id, kind, title, description, is_sample, state, created_at, updated_at) "
                "VALUES ('p1', 'paper', 'My study', '', 0, '{}', '2026-12-01', '2026-12-01')")
    con.execute("INSERT INTO files (id, project_id, role, original_name, stored_path, size_bytes, sha256, media_type, "
                "version, meta, created_at) VALUES ('f1', 'p1', 'paper', 'a.pdf', 'x', 1, '', 'application/pdf', 1, "
                "'{}', '2026-12-01')")
    con.commit()
    con.close()


def test_models_match_the_migrations(tmp_path):
    db = tmp_path / "fresh.db"
    result = upgrade_database(db, backup_dir=tmp_path / "backups")
    assert result["from"] is None and result["to"] == head_revision() and result["backup"] is None
    engine = create_engine(f"sqlite:///{db}")
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), Base.metadata)
    engine.dispose()
    assert diff == [], ("The models and the migrations differ. Add a migration: cd backend && .venv/bin/alembic "
                        f"revision --autogenerate -m '...'. Differences: {diff}")


def test_a_database_from_before_migrations_is_adopted_and_keeps_its_projects(tmp_path):
    db = tmp_path / "studio.db"
    _legacy_db(db, without={"notes"})  # Phase 1 databases had no notes table
    result = upgrade_database(db, backup_dir=tmp_path / "backups")
    assert result["adopted"] and result["added_tables"] == ["notes"]
    assert current_revision(db) == head_revision()
    assert _rows(db, "SELECT title FROM projects") == [("My study",)]
    assert _rows(db, "SELECT id FROM files") == [("f1",)]
    assert _rows(db, "SELECT count(*) FROM notes") == [(0,)]
    backup = Path(result["backup"])
    assert backup.is_file() and _rows(backup, "SELECT title FROM projects") == [("My study",)]
    # Starting again changes nothing.
    again = upgrade_database(db, backup_dir=tmp_path / "backups")
    assert not again["adopted"] and again["backup"] is None


def test_a_database_missing_columns_is_refused_unchanged(tmp_path):
    db = tmp_path / "studio.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE projects (id VARCHAR(32) PRIMARY KEY, title VARCHAR(300))")
    con.commit()
    con.close()
    with pytest.raises(SchemaError, match="lacks columns"):
        upgrade_database(db, backup_dir=tmp_path / "backups")
    assert current_revision(db) is None
    assert _rows(db, "SELECT name FROM sqlite_master WHERE type='table'") == [("projects",)]


def test_a_database_from_a_newer_version_is_refused_unchanged(tmp_path):
    db = tmp_path / "studio.db"
    upgrade_database(db, backup_dir=tmp_path / "backups")
    con = sqlite3.connect(db)
    con.execute("UPDATE alembic_version SET version_num = '9999'")
    con.commit()
    con.close()
    with pytest.raises(SchemaError, match="newer version of the app"):
        upgrade_database(db, backup_dir=tmp_path / "backups")
    assert current_revision(db) == "9999"


NEXT_REVISION = '''"""Test only: rebuild the projects table with a new column."""
from alembic import op
import sqlalchemy as sa

revision = "0099"
down_revision = "{head}"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("projects", recreate="always") as batch:
        batch.add_column(sa.Column("pinned", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade():
    with op.batch_alter_table("projects") as batch:
        batch.drop_column("pinned")
'''


def test_an_upgrade_keeps_every_row_and_saves_a_copy_first(tmp_path):
    # A copy of the real migrations plus one that rebuilds the table every other table refers to (the riskiest kind
    # of change in SQLite: with foreign keys on, dropping the old table would delete the rows that refer to it).
    scripts = tmp_path / "migrations"
    shutil.copytree(MIGRATIONS, scripts, ignore=shutil.ignore_patterns("__pycache__"))
    (scripts / "versions" / "0099_test.py").write_text(NEXT_REVISION.format(head=head_revision()))
    db = tmp_path / "studio.db"
    upgrade_database(db, backup_dir=tmp_path / "backups")
    con = sqlite3.connect(db)
    con.execute("INSERT INTO projects (id, kind, title, description, is_sample, state, created_at, updated_at) "
                "VALUES ('p1', 'dataset', 'Survey', '', 0, '{}', '2026-12-01', '2026-12-01')")
    con.execute("INSERT INTO notes (id, project_id, body, ref_label, created_at, updated_at) "
                "VALUES ('n1', 'p1', 'why I chose log(1+x)', '', '2026-12-01', '2026-12-01')")
    con.execute("INSERT INTO runs (id, project_id, kind, title, status, mode, code_origin, sandbox, inputs, "
                "plan_snapshot, plan_hash, code, command, environment, params, logs, outputs, interpretation, "
                "comparison, provider, citations, limitations, error, created_at) VALUES ('r1', 'p1', 'analysis', "
                "'Run', 'succeeded', 'executed', 'template', '{}', '[]', '{}', '', '', '', '{}', '{}', '', '{}', "
                "'{}', '{}', '{}', '[]', '[]', '{}', '2026-12-01')")
    con.commit()
    con.close()

    result = upgrade_database(db, script_location=scripts, backup_dir=tmp_path / "backups")
    assert result["from"] == head_revision() and result["to"] == "0099"
    assert current_revision(db) == "0099"
    assert _rows(db, "SELECT id, title, pinned FROM projects") == [("p1", "Survey", 0)]
    assert _rows(db, "SELECT body FROM notes") == [("why I chose log(1+x)",)]
    assert _rows(db, "SELECT id FROM runs") == [("r1",)]
    backup = Path(result["backup"])
    assert backup.name.endswith("-before-0099.db")
    assert _rows(backup, "SELECT version_num FROM alembic_version") == [(head_revision(),)]
    assert _rows(backup, "SELECT count(*) FROM runs") == [(1,)]


def test_only_the_newest_automatic_copies_are_kept(tmp_path):
    for i in range(8):
        (tmp_path / f"studio-2026120{i}T000000Z-before-000{i}.db").write_text("")
    (tmp_path / "my-own-backup.db").write_text("")
    _prune_automatic_backups(tmp_path)
    left = sorted(p.name for p in tmp_path.iterdir())
    assert len([n for n in left if "-before-" in n]) == 5 and "my-own-backup.db" in left
    assert "studio-20261207T000000Z-before-0007.db" in left


def test_the_baseline_is_the_first_revision():
    assert BASELINE == "0001" and (MIGRATIONS / "versions" / "0001_baseline.py").is_file()


def _scripts_with(tmp_path: Path, upgrade_body: str) -> Path:
    scripts = tmp_path / "migrations"
    shutil.copytree(MIGRATIONS, scripts, ignore=shutil.ignore_patterns("__pycache__"))
    (scripts / "versions" / "0099_test.py").write_text(
        f'from alembic import op\nimport sqlalchemy as sa\nrevision = "0099"\ndown_revision = "{head_revision()}"\n'
        f"branch_labels = None\ndepends_on = None\n\ndef upgrade():\n{upgrade_body}\n\ndef downgrade():\n    pass\n")
    return scripts


def _with_project(db: Path, tmp_path: Path) -> None:
    upgrade_database(db, backup_dir=tmp_path / "backups")
    con = sqlite3.connect(db)
    con.execute("INSERT INTO projects (id, kind, title, description, is_sample, state, created_at, updated_at) "
                "VALUES ('p1', 'dataset', 'Survey', '', 0, '{}', '2026-12-01', '2026-12-01')")
    con.commit()
    con.close()


def test_a_migration_that_fails_partway_changes_nothing_and_can_be_retried(tmp_path):
    scripts = _scripts_with(tmp_path, '    op.add_column("notes", sa.Column("archived", sa.Boolean(), nullable=True))\n'
                                      '    op.execute("UPDATE projects SET title = \'changed\'")\n'
                                      '    op.execute("SELECT no_such_function()")')
    db = tmp_path / "studio.db"
    _with_project(db, tmp_path)
    for attempt in (1, 2):  # the second start must fail the same way, not on a half-applied change
        with pytest.raises(SchemaError, match="rolled back") as err:
            upgrade_database(db, script_location=scripts, backup_dir=tmp_path / "backups")
        assert "no_such_function" in str(err.value) and "before-0099.db" in str(err.value), attempt
    assert current_revision(db) == head_revision()
    assert "archived" not in [r[1] for r in _rows(db, "PRAGMA table_info(notes)")]
    assert _rows(db, "SELECT title FROM projects") == [("Survey",)]
    assert len(list((tmp_path / "backups").glob("*before-0099.db"))) == 1  # not one more copy per start


def test_a_refused_start_does_not_pile_up_copies(tmp_path):
    db = tmp_path / "studio.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE projects (id VARCHAR(32) PRIMARY KEY, title VARCHAR(300))")
    con.commit()
    con.close()
    for _ in range(3):
        with pytest.raises(SchemaError):
            upgrade_database(db, backup_dir=tmp_path / "backups")
    assert len(list((tmp_path / "backups").iterdir())) == 1


def test_rows_left_dangling_by_an_upgrade_roll_it_back_but_old_ones_do_not_block(tmp_path):
    db = tmp_path / "studio.db"
    _with_project(db, tmp_path)
    con = sqlite3.connect(db)  # an orphan from before (foreign keys are off in plain sqlite3)
    con.execute("INSERT INTO notes (id, project_id, body, ref_label, created_at, updated_at) "
                "VALUES ('n0', 'gone', 'old', '', '2026-12-01', '2026-12-01')")
    con.commit()
    con.close()
    dangling = _scripts_with(tmp_path / "a", '    op.execute("INSERT INTO notes (id, project_id, body, ref_label, '
                                             'created_at, updated_at) VALUES (\'n1\', \'nope\', \'x\', \'\', '
                                             '\'2026-12-01\', \'2026-12-01\')")')
    with pytest.raises(SchemaError, match="referring to rows that do not exist"):
        upgrade_database(db, script_location=dangling, backup_dir=tmp_path / "backups")
    assert current_revision(db) == head_revision() and _rows(db, "SELECT id FROM notes") == [("n0",)]
    harmless = _scripts_with(tmp_path / "b", "    pass")
    assert upgrade_database(db, script_location=harmless, backup_dir=tmp_path / "backups")["to"] == "0099"


def test_a_damaged_database_or_an_unwritable_backups_folder_is_explained(tmp_path):
    bad = tmp_path / "studio.db"
    bad.write_bytes(b"this is not a database at all" * 100)
    with pytest.raises(SchemaError, match="cannot be read"):
        upgrade_database(bad, backup_dir=tmp_path / "backups")
    db = tmp_path / "ok" / "studio.db"
    db.parent.mkdir()
    _legacy_db(db)
    not_a_folder = tmp_path / "a-file"
    not_a_folder.write_text("")  # the backups folder cannot be made under a file (as when the disk refuses it)
    with pytest.raises(SchemaError, match="Could not save a copy"):
        upgrade_database(db, backup_dir=not_a_folder / "backups")
    assert current_revision(db) is None  # nothing was changed
