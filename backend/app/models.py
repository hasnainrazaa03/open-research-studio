"""ORM models shared by both offerings.

- Project: a paper project or a dataset project.
- StoredFile: an immutable uploaded file (never modified after upload; re-uploads create a new version).
- Artifact: derived, versioned JSON (paper text, walkthrough, guide, data profile, ...).
- Plan: a reviewable analysis or reproduction plan. Must be approved before it can run.
- Run: the shared run record (inputs, plan snapshot, code, environment, logs, outputs, comparison).
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def _uuid() -> str:
    return uuid.uuid4().hex[:12]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    kind: Mapped[str] = mapped_column(String(16))  # "paper" | "dataset"
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text, default="")
    is_sample: Mapped[bool] = mapped_column(Boolean, default=False)
    state: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    files: Mapped[list["StoredFile"]] = relationship(back_populates="project", cascade="all, delete-orphan")
    artifacts: Mapped[list["Artifact"]] = relationship(back_populates="project", cascade="all, delete-orphan")
    plans: Mapped[list["Plan"]] = relationship(back_populates="project", cascade="all, delete-orphan")
    runs: Mapped[list["Run"]] = relationship(back_populates="project", cascade="all, delete-orphan")
    notes: Mapped[list["Note"]] = relationship(back_populates="project", cascade="all, delete-orphan")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "title": self.title,
            "description": self.description,
            "is_sample": self.is_sample,
            "state": self.state or {},
            "created_at": iso(self.created_at),
            "updated_at": iso(self.updated_at),
        }


class StoredFile(Base):
    __tablename__ = "files"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(32))  # paper | supplement | data | code | codebook | link
    original_name: Mapped[str] = mapped_column(String(300))
    stored_path: Mapped[str] = mapped_column(String(600), default="")
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    sha256: Mapped[str] = mapped_column(String(64), default="")
    media_type: Mapped[str] = mapped_column(String(100), default="application/octet-stream")
    version: Mapped[int] = mapped_column(Integer, default=1)
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    project: Mapped[Project] = relationship(back_populates="files")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "project_id": self.project_id,
            "role": self.role,
            "name": self.original_name,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "media_type": self.media_type,
            "version": self.version,
            "meta": self.meta or {},
            "created_at": iso(self.created_at),
        }


class Artifact(Base):
    __tablename__ = "artifacts"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(40), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    provider: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    project: Mapped[Project] = relationship(back_populates="artifacts")

    def to_dict(self, include_data: bool = True) -> dict:
        out = {
            "id": self.id,
            "project_id": self.project_id,
            "kind": self.kind,
            "version": self.version,
            "provider": self.provider or {},
            "created_at": iso(self.created_at),
        }
        if include_data:
            out["data"] = self.data
        return out


class Plan(Base):
    __tablename__ = "plans"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # analysis | reproduction
    title: Mapped[str] = mapped_column(String(300))
    version: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft | approved | superseded
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    content_hash: Mapped[str] = mapped_column(String(64), default="")
    parent_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    project: Mapped[Project] = relationship(back_populates="plans")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "project_id": self.project_id,
            "kind": self.kind,
            "title": self.title,
            "version": self.version,
            "status": self.status,
            "data": self.data,
            "content_hash": self.content_hash,
            "parent_id": self.parent_id,
            "created_at": iso(self.created_at),
            "approved_at": iso(self.approved_at),
        }


class Run(Base):
    __tablename__ = "runs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    plan_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    kind: Mapped[str] = mapped_column(String(20))  # analysis | reproduction
    title: Mapped[str] = mapped_column(String(300))
    # queued | running | succeeded | failed | not_executed
    status: Mapped[str] = mapped_column(String(20), default="queued")
    mode: Mapped[str] = mapped_column(String(20), default="executed")  # executed | demo
    code_origin: Mapped[str] = mapped_column(String(20), default="template")  # template | uploaded
    sandbox: Mapped[dict] = mapped_column(JSON, default=dict)
    inputs: Mapped[list] = mapped_column(JSON, default=list)
    plan_snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    plan_hash: Mapped[str] = mapped_column(String(64), default="")
    code: Mapped[str] = mapped_column(Text, default="")
    command: Mapped[str] = mapped_column(String(300), default="")
    environment: Mapped[dict] = mapped_column(JSON, default=dict)
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    logs: Mapped[str] = mapped_column(Text, default="")
    outputs: Mapped[dict] = mapped_column(JSON, default=dict)
    interpretation: Mapped[dict] = mapped_column(JSON, default=dict)
    comparison: Mapped[dict] = mapped_column(JSON, default=dict)
    provider: Mapped[dict] = mapped_column(JSON, default=dict)
    citations: Mapped[list] = mapped_column(JSON, default=list)
    limitations: Mapped[list] = mapped_column(JSON, default=list)
    error: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_s: Mapped[float | None] = mapped_column(Float, nullable=True)

    project: Mapped[Project] = relationship(back_populates="runs")

    def to_dict(self, full: bool = True) -> dict:
        out = {
            "id": self.id,
            "project_id": self.project_id,
            "plan_id": self.plan_id,
            "kind": self.kind,
            "title": self.title,
            "status": self.status,
            "mode": self.mode,
            "code_origin": self.code_origin,
            "sandbox": self.sandbox or {},
            "created_at": iso(self.created_at),
            "started_at": iso(self.started_at),
            "finished_at": iso(self.finished_at),
            "duration_s": self.duration_s,
            "error": self.error or {},
            "verdict": (self.comparison or {}).get("verdict"),
            # What the run attempted, from its recorded plan: lets lists tell runs apart and pair comparable runs.
            "plan_version": ((self.plan_snapshot or {}).get("_plan") or {}).get("version"),
            "target_id": ((self.plan_snapshot or {}).get("target") or {}).get("id"),
            "target_label": ((self.plan_snapshot or {}).get("target") or {}).get("label"),
            "data_file_id": next((i.get("file_id") for i in self.inputs or [] if i.get("role") == "data"), None),
            "data_version": next((i.get("version") for i in self.inputs or [] if i.get("role") == "data"), None),
            "is_variant": bool((self.plan_snapshot or {}).get("variant_of")),
        }
        if full:
            out.update(
                {
                    "inputs": self.inputs or [],
                    "plan_snapshot": self.plan_snapshot or {},
                    "plan_hash": self.plan_hash,
                    "code": self.code,
                    "command": self.command,
                    "environment": self.environment or {},
                    "params": self.params or {},
                    "logs": self.logs,
                    "outputs": self.outputs or {},
                    "interpretation": self.interpretation or {},
                    "comparison": self.comparison or {},
                    "provider": self.provider or {},
                    "citations": self.citations or [],
                    "limitations": self.limitations or [],
                }
            )
        return out


class Note(Base):
    """A researcher's own dated note on a project, optionally about one plan or run. Never sent to a model."""
    __tablename__ = "notes"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    body: Mapped[str] = mapped_column(Text, default="")
    ref_kind: Mapped[str | None] = mapped_column(String(16), nullable=True)  # plan | run
    ref_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    ref_label: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    project: Mapped[Project] = relationship(back_populates="notes")

    def to_dict(self) -> dict:
        return {"id": self.id, "project_id": self.project_id, "body": self.body, "ref_kind": self.ref_kind,
                "ref_id": self.ref_id, "ref_label": self.ref_label, "created_at": iso(self.created_at),
                "updated_at": iso(self.updated_at)}
