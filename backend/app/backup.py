"""Backups of the data folder (README → "Backups").

    python -m app.backup create [ARCHIVE]        default: <data>/backups/ors-backup-<time>.tar.gz
    python -m app.backup verify ARCHIVE
    python -m app.backup restore ARCHIVE [--data-dir DIR]

An archive (.tar.gz) holds:
  studio.db      a consistent copy of the database (SQLite's online backup: safe while the app is running)
  projects/...   every project's uploaded files and run outputs (regular files only; links are never followed)
  manifest.json  written last: format, app version, schema revision, time, counts, and every file's size and SHA-256
Left out: jobs/ (runs in progress, temporary), backups/ (earlier archives and the copies made before schema upgrades),
and the sign-in secrets (.access-password, .secret-key), so an archive can be kept elsewhere without them. A restored
installation uses ORS_PASSWORD or generates a new password.

Uploaded files never change after upload and run outputs are written once, so files copied after the database
snapshot match it. A run still in progress when the backup starts is recorded in the backup as not finished (with a
note to run it again), without its partial outputs. Every file the database refers to must be in the archive: a file
that cannot be read makes the backup fail and names it, rather than leaving a hole.

Restoring writes only into a missing or empty data folder (never over a workspace), checks every file against the
manifest before anything is put in place, and upgrades the database if the archive came from an older version. An
archive from a newer version of the app is refused.
"""
from __future__ import annotations

import argparse
import errno
import hashlib
import io
import json
import os
import secrets
import shutil
import signal
import sqlite3
import stat
import sys
import tarfile
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from .config import settings

FORMAT = 1
APP_VERSION = "0.1.0"
CHUNK = 1 << 20


class BackupError(RuntimeError):
    """Something the person running the command can act on; the message says what."""


def _sha256_copy(src, dst=None) -> tuple[str, int]:
    h, n = hashlib.sha256(), 0
    while chunk := src.read(CHUNK):
        h.update(chunk)
        n += len(chunk)
        if dst is not None:
            dst.write(chunk)
    return h.hexdigest(), n


class _Hashing(io.RawIOBase):
    """Reads a file for tarfile while hashing what was read."""

    def __init__(self, f) -> None:
        self.f, self.h, self.n = f, hashlib.sha256(), 0

    def readable(self) -> bool:
        return True

    def read(self, size: int = -1) -> bytes:
        data = self.f.read(size)
        self.h.update(data)
        self.n += len(data)
        return data


def _info(name: str, size: int, mtime: float, mode: int = 0o600) -> tarfile.TarInfo:  # mode: kept on restore
    ti = tarfile.TarInfo(name)
    ti.size, ti.mtime, ti.mode = size, int(mtime), mode
    ti.uid = ti.gid = 0
    ti.uname = ti.gname = ""
    return ti


def _counts(db: Path) -> dict:
    con = sqlite3.connect(db)
    try:
        return {t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]  # noqa: S608 - fixed table names
                for t in ("projects", "files", "runs", "notes")}
    finally:
        con.close()


IN_PROGRESS = {"message": "This run was still in progress when the backup was made, so its results are not in it.",
               "hint": "Open the plan and run it again.", "type": "interrupted"}


def _settle_unfinished_runs(snapshot: Path) -> set[str]:
    """In the backup's copy of the database (never the live one): record runs that were queued or running as not
    finished. Returns their output folders (projects/<project>/runs/<run>), which are left out of the archive."""
    con = sqlite3.connect(snapshot)
    try:
        rows = con.execute("SELECT id, project_id FROM runs WHERE status IN ('queued', 'running')").fetchall()
        con.executemany("UPDATE runs SET status = 'failed', error = ?, finished_at = ? WHERE id = ?",
                        [(json.dumps(IN_PROGRESS), datetime.now(timezone.utc).isoformat(), rid) for rid, _ in rows])
        con.commit()
        return {f"projects/{pid}/runs/{rid}" for rid, pid in rows}
    finally:
        con.close()


def _referenced_files(snapshot: Path) -> set[str]:
    con = sqlite3.connect(snapshot)
    try:
        return {r[0] for r in con.execute("SELECT stored_path FROM files WHERE stored_path != ''")}
    finally:
        con.close()


def _needed_bytes(data_dir: Path) -> int:
    total = (data_dir / "studio.db").stat().st_size
    for here, _dirs, names in os.walk(data_dir / "projects", followlinks=False):
        for name in names:
            try:
                total += os.lstat(os.path.join(here, name)).st_size
            except OSError:
                pass
    return total


def create(dest: Path | None = None, data_dir: Path | None = None) -> dict:
    from .schema import backup_database, current_revision

    data_dir = (data_dir or settings.data_dir).resolve()
    db = data_dir / "studio.db"
    if not db.is_file():
        raise BackupError(f"There is no database in {data_dir}: nothing to back up.")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dest = (dest or data_dir / "backups" / f"ors-backup-{stamp}.tar.gz").resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        raise BackupError(f"{dest} already exists. Choose another name, so no backup is overwritten.")
    # Room for the database copy and (at most) every file uncompressed: refuse up front rather than fill the disk.
    need, free = _needed_bytes(data_dir) * 2, shutil.disk_usage(dest.parent).free
    if free < need:
        raise BackupError(f"Not enough free space in {dest.parent}: the backup may need up to {_size(need)} while "
                          f"writing, and {_size(free)} is free. Write it to another disk: python -m app.backup create "
                          "/path/on/another/disk/backup.tar.gz")
    partial = dest.with_name(f"{dest.name}.{os.getpid()}-{secrets.token_hex(3)}.partial")
    files: dict[str, dict] = {}
    try:
        with tempfile.TemporaryDirectory(prefix=".ors-backup-", dir=dest.parent) as tmp:
            snapshot = backup_database(db, Path(tmp), "snapshot")
            snapshot_time = datetime.now(timezone.utc).isoformat(timespec="seconds")
            skipped_runs = _settle_unfinished_runs(snapshot)
            referenced = _referenced_files(snapshot)
            revision = current_revision(snapshot)
            counts = _counts(snapshot)
            fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as raw, tarfile.open(fileobj=raw, mode="w:gz", compresslevel=6) as tar:
                with snapshot.open("rb") as f:
                    h = _Hashing(f)
                    tar.addfile(_info("studio.db", snapshot.stat().st_size, time.time()), h)
                    files["studio.db"] = {"size": h.n, "sha256": h.h.hexdigest()}
                root = data_dir / "projects"
                for here, dirs, names in os.walk(root, followlinks=False):
                    dirs.sort()
                    rel_dir = "projects/" + Path(here).relative_to(root).as_posix() if Path(here) != root else "projects"
                    if any(rel_dir == r or rel_dir.startswith(r + "/") for r in skipped_runs):
                        dirs[:] = []
                        continue
                    for name in sorted(names):
                        path = Path(here) / name
                        rel = "projects/" + path.relative_to(root).as_posix()
                        try:
                            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
                        except FileNotFoundError:
                            continue  # removed since the listing (a project deleted meanwhile; checked below)
                        except OSError as exc:
                            if exc.errno == errno.ELOOP:
                                continue  # a link: never followed, never kept
                            raise BackupError(f"{path} cannot be read ({exc.strerror}). Nothing was kept: fix its "
                                              "permissions (it must be readable by the app's user) and try again.") from exc
                        with os.fdopen(fd, "rb") as f:
                            st = os.fstat(f.fileno())
                            if not stat.S_ISREG(st.st_mode):
                                continue
                            h = _Hashing(f)
                            tar.addfile(_info(rel, st.st_size, st.st_mtime, st.st_mode & 0o777), h)
                            files[rel] = {"size": h.n, "sha256": h.h.hexdigest()}
                missing = sorted(referenced - set(files))
                if missing:
                    raise BackupError(f"{len(missing)} file(s) the database refers to are missing from the data folder "
                                      f"(e.g. {missing[0]}), so this backup would be incomplete. Nothing was kept. If "
                                      "a project was being deleted, try again; otherwise the data folder is damaged.")
                manifest = {"format": FORMAT, "app_version": APP_VERSION, "schema_revision": revision,
                            "created_at": snapshot_time, "counts": counts, "files": files,
                            "unfinished_runs": len(skipped_runs)}
                body = json.dumps(manifest, indent=1).encode()
                tar.addfile(_info("manifest.json", len(body), time.time()), io.BytesIO(body))
        os.replace(partial, dest)
    except BaseException:
        partial.unlink(missing_ok=True)  # never leave half an archive behind (disk full, Ctrl-C, termination)
        raise
    return {"archive": str(dest), "bytes": dest.stat().st_size, "schema_revision": revision, "counts": counts,
            "files": len(files) - 1, "unfinished_runs": len(skipped_runs)}


def _member_path(name: str) -> PurePosixPath:
    p = PurePosixPath(name)
    if (p.is_absolute() or ".." in p.parts or not p.parts
            or not (name in {"studio.db", "manifest.json"} or (p.parts[0] == "projects" and len(p.parts) > 1))):
        raise BackupError(f"The archive contains an unexpected entry ({name!r}); it was not made by this app's backup.")
    return p


def _read(archive: Path, staging: Path | None) -> tuple[dict, dict]:
    """Stream through the archive once: hash every file (and write it under ``staging`` if given). Returns the
    manifest and what was found."""
    found: dict[str, dict] = {}
    manifest = None
    try:
        with tarfile.open(archive, mode="r:gz") as tar:
            for m in tar:
                if m.isdir():
                    continue
                if not m.isreg():
                    raise BackupError(f"The archive contains a link or device ({m.name!r}); refusing to restore it.")
                rel = _member_path(m.name)
                src = tar.extractfile(m)
                if rel.as_posix() == "manifest.json":
                    manifest = json.loads(src.read(50_000_000))
                    continue
                if staging is None:
                    found[rel.as_posix()] = dict(zip(("sha256", "size"), _sha256_copy(src)))
                    continue
                out = staging.joinpath(*rel.parts)
                out.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
                with os.fdopen(fd, "wb") as dst:
                    found[rel.as_posix()] = dict(zip(("sha256", "size"), _sha256_copy(src, dst)))
                os.chmod(out, (m.mode & 0o755) | 0o400)  # e.g. uploaded originals stay read-only
    except PermissionError as exc:
        raise BackupError(f"The archive cannot be read by this user (uid {os.getuid()}): {exc.strerror}. Make it "
                          f"readable (chmod a+r {archive}) and try again.") from exc
    except (tarfile.TarError, EOFError, OSError, ValueError) as exc:
        if isinstance(exc, BackupError):
            raise
        raise BackupError(f"The archive could not be read ({exc}). It may be incomplete or damaged.") from exc
    if manifest is None or manifest.get("format") != FORMAT:
        raise BackupError("The archive has no manifest this version understands; it is incomplete, or not a backup "
                          "made by this app.")
    expected = manifest.get("files", {})
    missing = sorted(set(expected) - set(found))
    extra = sorted(set(found) - set(expected))
    changed = sorted(k for k in set(expected) & set(found) if expected[k]["sha256"] != found[k]["sha256"])
    if missing or extra or changed:
        raise BackupError(f"The archive does not match its manifest: {len(missing)} missing, {len(changed)} changed, "
                          f"{len(extra)} unexpected file(s){' (e.g. ' + (missing + changed + extra)[0] + ')'}. "
                          "Use another backup.")
    return manifest, found


def verify(archive: Path) -> dict:
    manifest, found = _read(archive, None)
    return {"archive": str(archive), "schema_revision": manifest.get("schema_revision"),
            "created_at": manifest.get("created_at"), "counts": manifest.get("counts"), "files": len(found) - 1}


IGNORABLE = {"lost+found", ".DS_Store"}  # what a new disk or Finder puts in an empty folder


def _undo_restore(data_dir: Path) -> None:
    """Remove what a restore put into the (previously empty) folder."""
    for name in ("studio.db", "studio.db-wal", "studio.db-shm"):
        (data_dir / name).unlink(missing_ok=True)
    for name in ("projects", "backups"):
        shutil.rmtree(data_dir / name, ignore_errors=True)


def restore(archive: Path, data_dir: Path | None = None) -> dict:
    from .schema import MIGRATIONS, SchemaError, upgrade_database
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    data_dir = (data_dir or settings.data_dir).resolve()
    if data_dir.exists() and not data_dir.is_dir():
        raise BackupError(f"{data_dir} is a file, not a folder. Restore into a new, empty folder.")
    if data_dir.exists() and any(p.name not in IGNORABLE for p in data_dir.iterdir()):
        raise BackupError(f"{data_dir} is not empty. Restore into a new, empty data folder (or an empty volume), so "
                          "nothing there is overwritten; then point ORS_DATA_DIR at it.")
    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    staging = Path(tempfile.mkdtemp(prefix=".restore-", dir=data_dir))
    try:
        manifest, _found = _read(archive, staging)
        revision = manifest.get("schema_revision")
        cfg = Config()
        cfg.set_main_option("script_location", str(MIGRATIONS))
        known = {r.revision for r in ScriptDirectory.from_config(cfg).walk_revisions()}
        if revision is not None and revision not in known:
            raise BackupError(f"The backup was made by a newer version of the app (schema {revision}). Restore it with "
                              "that version or later.")
        os.replace(staging / "studio.db", data_dir / "studio.db")
        if (staging / "projects").is_dir():
            os.replace(staging / "projects", data_dir / "projects")
        else:
            (data_dir / "projects").mkdir(mode=0o700)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    try:
        upgraded = upgrade_database(data_dir / "studio.db", backup_dir=data_dir / "backups")
    except SchemaError as exc:
        _undo_restore(data_dir)
        raise BackupError(f"The backup's database could not be brought up to this version ({exc}). The folder was "
                          "left empty again.") from exc
    return {"data_dir": str(data_dir), "schema_revision": upgraded["to"], "upgraded_from": upgraded["from"]
            if upgraded["from"] != upgraded["to"] else None, "counts": manifest.get("counts"),
            "created_at": manifest.get("created_at")}


def _size(n: int) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:,.0f} {unit}" if unit == "bytes" else f"{n:,.1f} {unit}"
        n /= 1024
    return str(n)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.backup", description="Back up or restore the app's data folder.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create", help="write a backup archive (the app may keep running)")
    c.add_argument("archive", nargs="?", type=Path, help="where to write it (default: <data>/backups/…)")
    v = sub.add_parser("verify", help="check an archive against its manifest without restoring it")
    v.add_argument("archive", type=Path)
    r = sub.add_parser("restore", help="restore an archive into an empty data folder")
    r.add_argument("archive", type=Path)
    r.add_argument("--data-dir", type=Path, help="the empty folder to restore into (default: ORS_DATA_DIR)")
    args = ap.parse_args(argv)
    # Termination (docker stop, kill) unwinds like Ctrl-C, so half-written archives and temporary copies are removed.
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    try:
        if args.cmd == "create":
            out = create(args.archive)
            c = out["counts"]
            unfinished = (f" {out['unfinished_runs']} run(s) still in progress are recorded as not finished."
                          if out["unfinished_runs"] else "")
            print(f"Backed up {c['projects']} projects, {c['runs']} runs and {out['files']} files to {out['archive']} "
                  f"({_size(out['bytes'])}, schema {out['schema_revision']}).{unfinished} Keep a copy somewhere other "
                  "than this server's disk.")
        elif args.cmd == "verify":
            out = verify(args.archive)
            c = out["counts"]
            print(f"OK: {out['files']} files match the manifest ({c['projects']} projects, {c['runs']} runs; made "
                  f"{out['created_at']}, schema {out['schema_revision']}).")
        else:
            out = restore(args.archive, args.data_dir)
            c = out["counts"]
            print(f"Restored {c['projects']} projects and {c['runs']} runs (backup of {out['created_at']}) into "
                  f"{out['data_dir']}" + (f"; database upgraded from schema {out['upgraded_from']}" if
                                         out["upgraded_from"] else "") + ". Start the app with ORS_DATA_DIR pointing "
                  "there. Sign-in secrets are not in backups: use ORS_PASSWORD, or read the newly generated password.")
    except BackupError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Stopped: nothing was kept (partial files were removed).", file=sys.stderr)
        return 130
    except OSError as exc:
        hint = {errno.ENOSPC: "The disk filled up; nothing was kept. Write the backup to another disk: python -m "
                              "app.backup create /path/on/another/disk/backup.tar.gz",
                errno.EACCES: "Permission denied. In the Docker Compose setup, run it as the app's user: docker "
                              "compose exec -u ors app python -m app.backup …"}.get(exc.errno, "")
        print(f"Error: {exc.strerror or exc}{': ' + str(exc.filename) if exc.filename else ''}. {hint}".rstrip(),
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
