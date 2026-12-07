"""File storage and upload validation.

Uploaded files are treated as untrusted input:
- extension allowlist per role, plus magic-byte checks;
- streamed to disk with a hard size limit;
- stored once and never modified (a re-upload with the same name creates a new version);
- parsing happens later inside the sandboxed worker, not in this process.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import zipfile
from pathlib import Path
from typing import BinaryIO

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .config import settings
from .models import Project, StoredFile

DATA_EXT = {".csv", ".tsv", ".xlsx", ".parquet"}
PAPER_EXT = {".pdf"}
CODE_EXT = {".py", ".r", ".do", ".ipynb", ".sas", ".jl", ".m", ".sh", ".sql", ".zip"}
DOC_EXT = {".txt", ".md", ".pdf", ".json", ".yaml", ".yml"}

ROLE_EXT: dict[str, set[str]] = {
    "paper": PAPER_EXT,
    "data": DATA_EXT,
    "code": CODE_EXT | {".txt", ".md"},
    "codebook": DOC_EXT | DATA_EXT,
    "supplement": DOC_EXT | DATA_EXT | CODE_EXT,
}

MEDIA_TYPES = {
    ".pdf": "application/pdf",
    ".csv": "text/csv",
    ".tsv": "text/tab-separated-values",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".parquet": "application/vnd.apache.parquet",
    ".zip": "application/zip",
    ".json": "application/json",
    ".ipynb": "application/x-ipynb+json",
}

TEXT_EXT = {".csv", ".tsv", ".txt", ".md", ".py", ".r", ".do", ".sas", ".jl", ".m", ".sh", ".sql", ".json",
            ".yaml", ".yml", ".ipynb"}


class UploadError(ValueError):
    """Raised for uploads that fail validation. The message is shown to the user."""

    def __init__(self, message: str, hint: str = ""):
        super().__init__(message)
        self.hint = hint


_SAFE_NAME = re.compile(r"[^A-Za-z0-9._ -]+")


def safe_filename(name: str) -> str:
    base = Path(name or "upload").name
    base = _SAFE_NAME.sub("_", base).strip(" .") or "upload"
    return base[:150]


def project_dir(project_id: str) -> Path:
    return settings.projects_dir / project_id


def _check_magic(ext: str, head: bytes, tail: bytes) -> None:
    if ext == ".pdf" and not head.startswith(b"%PDF-"):
        raise UploadError("This file does not look like a PDF.", "Export the paper as a PDF and upload it again.")
    if ext in {".xlsx", ".zip"} and not head.startswith(b"PK\x03\x04"):
        raise UploadError(f"This {ext} file appears to be corrupt or mislabeled.",
                          "Re-save the file and try again.")
    if ext == ".parquet" and not (head.startswith(b"PAR1") and tail.endswith(b"PAR1")):
        raise UploadError("This file does not look like a Parquet file.", "Check the export settings and try again.")
    if ext in TEXT_EXT and b"\x00" in head[:8192]:
        raise UploadError("This text file contains binary data.",
                          "Upload a plain-text (UTF-8) file. Excel workbooks should use the .xlsx extension.")


def _zip_listing(path: Path) -> dict:
    """List a zip archive without extracting it. Rejects suspicious archives."""
    try:
        with zipfile.ZipFile(path) as zf:
            infos = zf.infolist()
            if len(infos) > 2000:
                raise UploadError("The archive contains too many files (limit 2,000).")
            total = sum(i.file_size for i in infos)
            if total > 500 * 1024 * 1024:
                raise UploadError("The archive expands to more than 500 MB.", "Upload only the files you need.")
            members = []
            for i in infos:
                name = i.filename
                if name.startswith("/") or ".." in Path(name).parts:
                    raise UploadError("The archive contains unsafe paths (files outside its own folder).",
                                      "Re-create the zip from the project folder itself and upload it again.")
                if not i.is_dir():
                    members.append({"name": name, "size": i.file_size})
            return {"archive_members": members[:500], "archive_total_bytes": total}
    except zipfile.BadZipFile as exc:
        raise UploadError("The zip archive could not be read.",
                          "It may be damaged or not really a zip. Re-create it, or upload the files one by one.") from exc


def save_upload(db: Session, project: Project, role: str, filename: str, stream: BinaryIO,
                meta: dict | None = None) -> StoredFile:
    if role not in ROLE_EXT:
        raise UploadError(f"Unknown file role '{role}'.")
    name = safe_filename(filename)
    ext = Path(name).suffix.lower()
    if ext not in ROLE_EXT[role]:
        allowed = ", ".join(sorted(ROLE_EXT[role]))
        raise UploadError(f"'{ext or name}' files are not supported here.", f"Supported types: {allowed}.")
    if role == "data" and ext == ".xls":
        raise UploadError("Legacy .xls workbooks are not supported.", "Save the workbook as .xlsx or CSV.")

    sf = StoredFile(project_id=project.id, role=role, original_name=name,
                    media_type=MEDIA_TYPES.get(ext, "text/plain" if ext in TEXT_EXT else "application/octet-stream"))
    db.add(sf)
    db.flush()  # assign id

    dest_dir = project_dir(project.id) / "files" / sf.id
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / name
    hasher = hashlib.sha256()
    size = 0
    head = b""
    try:
        with dest.open("wb") as out:
            while True:
                chunk = stream.read(1024 * 1024)
                if not chunk:
                    break
                if not head:
                    head = chunk[:8192]
                size += len(chunk)
                if size > settings.max_upload_bytes:
                    raise UploadError(
                        f"File is larger than the {settings.max_upload_mb} MB limit.",
                        "Upload a smaller extract, or raise ORS_MAX_UPLOAD_MB for local use.",
                    )
                hasher.update(chunk)
                out.write(chunk)
        if size == 0:
            raise UploadError("The file is empty.", "Choose the file again: it may not have finished saving or downloading.")
        with dest.open("rb") as f:
            f.seek(max(0, size - 8))
            tail = f.read()
        _check_magic(ext, head, tail)
        extra: dict = dict(meta or {})
        if ext == ".zip":
            extra.update(_zip_listing(dest))
    except Exception:
        shutil.rmtree(dest_dir, ignore_errors=True)
        db.delete(sf)
        db.flush()
        raise

    prev = db.scalar(
        select(func.max(StoredFile.version)).where(
            StoredFile.project_id == project.id,
            StoredFile.original_name == name,
            StoredFile.role == role,
            StoredFile.id != sf.id,
        )
    )
    sf.version = (prev or 0) + 1
    sf.stored_path = str(dest.relative_to(settings.data_dir))
    sf.size_bytes = size
    sf.sha256 = hasher.hexdigest()
    sf.meta = extra
    dest.chmod(0o444)  # originals are read-only on disk
    db.flush()
    return sf


def add_link(db: Session, project: Project, url: str, label: str = "") -> StoredFile:
    url = (url or "").strip()
    if not re.match(r"^https?://[^\s/$.?#].[^\s]*$", url) or len(url) > 500:
        raise UploadError("Enter a valid http(s) link.", "Example: https://github.com/org/replication-repo")
    sf = StoredFile(project_id=project.id, role="link", original_name=label.strip()[:300] or url[:300],
                    media_type="text/uri-list", meta={"url": url, "fetched": False})
    db.add(sf)
    db.flush()
    return sf


def file_path(sf: StoredFile) -> Path:
    return settings.data_dir / sf.stored_path


def read_text(sf: StoredFile, limit: int = 2_000_000) -> str:
    p = file_path(sf)
    data = p.read_bytes()[:limit]
    for enc in ("utf-8", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def delete_file(db: Session, sf: StoredFile) -> None:
    if sf.stored_path:
        d = file_path(sf).parent
        if d.exists():
            for p in d.iterdir():
                p.chmod(0o644)
            shutil.rmtree(d, ignore_errors=True)
    db.delete(sf)


def delete_project_files(project_id: str) -> None:
    d = project_dir(project_id)
    if d.exists():
        for p in d.rglob("*"):
            if p.is_symlink():  # chmod would follow it and change the link's target instead
                continue
            try:
                p.chmod(0o755 if p.is_dir() else 0o644)
            except OSError:
                pass
        shutil.rmtree(d, ignore_errors=True)


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
