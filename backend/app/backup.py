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
snapshot match it; a run still in progress is simply not in the backup yet.

Restoring writes only into a missing or empty data folder (never over a workspace), checks every file against the
manifest before anything is put in place, and upgrades the database if the archive came from an older version. An
archive from a newer version of the app is refused.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shutil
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


def _info(name: str, size: int, mtime: float, mode: int = 0o600) -> tarfile.TarInfo:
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


def create(dest: Path | None = None, data_dir: Path | None = None) -> dict:
    from .schema import backup_database, current_revision

    data_dir = (data_dir or settings.data_dir).resolve()
    db = data_dir / "studio.db"
    if not db.is_file():
        raise BackupError(f"There is no database in {data_dir}: nothing to back up.")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dest = (dest or data_dir / "backups" / f"ors-backup-{stamp}.tar.gz").resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.with_name(dest.name + ".partial")
    files: dict[str, dict] = {}
    with tempfile.TemporaryDirectory(prefix="ors-backup-", dir=dest.parent) as tmp:
        snapshot = backup_database(db, Path(tmp), "snapshot")
        revision = current_revision(snapshot)
        counts = _counts(snapshot)
        fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as raw, tarfile.open(fileobj=raw, mode="w:gz", compresslevel=6) as tar:
            with snapshot.open("rb") as f:
                h = _Hashing(f)
                tar.addfile(_info("studio.db", snapshot.stat().st_size, time.time()), h)
                files["studio.db"] = {"size": h.n, "sha256": h.h.hexdigest()}
            root = data_dir / "projects"
            for here, dirs, names in os.walk(root, followlinks=False):
                dirs.sort()
                for name in sorted(names):
                    path = Path(here) / name
                    try:
                        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
                    except OSError:
                        continue  # a link, or removed since the listing (a project deleted meanwhile)
                    with os.fdopen(fd, "rb") as f:
                        st = os.fstat(f.fileno())
                        if not stat.S_ISREG(st.st_mode):
                            continue
                        rel = "projects/" + path.relative_to(root).as_posix()
                        h = _Hashing(f)
                        tar.addfile(_info(rel, st.st_size, st.st_mtime), h)
                        files[rel] = {"size": h.n, "sha256": h.h.hexdigest()}
            manifest = {"format": FORMAT, "app_version": APP_VERSION, "schema_revision": revision,
                        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "counts": counts,
                        "files": files}
            body = json.dumps(manifest, indent=1).encode()
            tar.addfile(_info("manifest.json", len(body), time.time()), io.BytesIO(body))
    os.replace(partial, dest)
    return {"archive": str(dest), "bytes": dest.stat().st_size, "schema_revision": revision, "counts": counts,
            "files": len(files) - 1}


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


def restore(archive: Path, data_dir: Path | None = None) -> dict:
    from .schema import MIGRATIONS, upgrade_database
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    data_dir = (data_dir or settings.data_dir).resolve()
    if data_dir.exists() and any(p.name not in {"lost+found"} for p in data_dir.iterdir()):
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
    upgraded = upgrade_database(data_dir / "studio.db", backup_dir=data_dir / "backups")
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
    try:
        if args.cmd == "create":
            out = create(args.archive)
            c = out["counts"]
            print(f"Backed up {c['projects']} projects, {c['runs']} runs and {out['files']} files to {out['archive']} "
                  f"({_size(out['bytes'])}, schema {out['schema_revision']}). Keep a copy somewhere other than this "
                  "server's disk.")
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
    return 0


if __name__ == "__main__":
    sys.exit(main())
