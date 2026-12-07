"""Run lifecycle: stage inputs -> execute in sandbox -> collect outputs -> post-process.

User-facing runs (analysis / reproduction) are persisted as ``Run`` records and executed in a
small background thread pool. System jobs (data profiling, PDF text extraction) use the same
sandbox but are tracked on the project's state instead of the run history.
"""
from __future__ import annotations

import json
import re
import shutil
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...config import settings
from ...db import session_scope
from ...models import Run, StoredFile, utcnow
from ...storage import file_path, project_dir
from .sandbox import (BACKENDS, WORKER_DIR, WORKER_SCRIPTS_DIR, Backend, ExecResult, Limits, Selection,
                      select_backend)

_executor = ThreadPoolExecutor(max_workers=max(1, settings.max_parallel_runs), thread_name_prefix="ors-run")

# Post-processors by run kind, registered by the offering services (keeps this module generic).
POSTPROCESSORS: dict[str, Callable[[Session, Run], None]] = {}

SECRET_PATTERNS = [re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}"), re.compile(r"(?i)(api[_-]?key\s*[=:]\s*)\S+")]


def scrub(text: str) -> str:
    for pat in SECRET_PATTERNS:
        text = pat.sub(lambda m: (m.group(1) if m.groups() else "") + "[redacted]", text)
    return text


def new_job_dir(prefix: str = "job") -> Path:
    d = settings.jobs_dir / f"{prefix}-{uuid.uuid4().hex[:10]}"
    for sub in ("inputs", "code", "outputs", "tmp"):
        (d / sub).mkdir(parents=True, exist_ok=True)
    return d


def input_record(sf: StoredFile) -> dict:
    return {
        "file_id": sf.id, "name": sf.original_name, "role": sf.role, "version": sf.version,
        "sha256": sf.sha256, "size_bytes": sf.size_bytes, "path": f"inputs/{sf.original_name}",
    }


def stage_files(job_dir: Path, files: list[StoredFile]) -> list[dict]:
    records = []
    for sf in files:
        if sf.role == "link" or not sf.stored_path:
            continue
        dest = job_dir / "inputs" / sf.original_name
        shutil.copyfile(file_path(sf), dest)
        records.append(input_record(sf))
    return records


def execute(job_dir: Path, code_origin: str, argv: list[str] | None = None, limits: Limits | None = None,
            backend: Backend | None = None) -> tuple[Selection, ExecResult | None]:
    sel = Selection(backend, "") if backend is not None else select_backend(code_origin)
    if sel.backend is None:
        return sel, None
    res = sel.backend.run(job_dir, argv or ["code/main.py"], limits or Limits())
    if res.setup_error and backend is None and code_origin != "uploaded":
        # The sandbox could not start (for example Docker was stopped after it was last checked). Nothing ran, so
        # run once more in the strongest option still available; the run records which one it used.
        retry = select_backend(code_origin)
        if retry.backend is not None and retry.backend is not sel.backend:
            return retry, retry.backend.run(job_dir, argv or ["code/main.py"], limits or Limits())
    return sel, res


def _read_json(path: Path, max_bytes: int = 20_000_000) -> dict | None:
    if not path.is_file() or path.stat().st_size > max_bytes:
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None


ERROR_HINTS: list[tuple[str, str, str]] = [
    (r"KeyError: ['\"]?([^'\"\n]+)", "A column used by the plan was not found in the data ({0}).",
     "Check that the plan uses columns that exist in the uploaded file, then edit and re-approve the plan."),
    (r"MemoryError", "The run ran out of memory.", "Use fewer columns or a smaller extract of the data."),
    (r"(?i)singular matrix|perfect separation|PerfectSeparation",
     "The model could not be estimated (perfect collinearity or separation).",
     "Remove predictors that duplicate each other or that perfectly predict the outcome."),
    (r"UnicodeDecodeError", "The file's text encoding could not be read.", "Re-save the file as UTF-8 CSV."),
    (r"ModuleNotFoundError: No module named '([^']+)'", "A required package ({0}) is not installed in the sandbox.",
     "This workbench's sandbox includes pandas, numpy, scipy, statsmodels and scikit-learn only."),
    (r"EmptyDataError|No columns to parse", "The data file has no rows or columns to read.",
     "Upload a file that contains a header row and data, then update the plan to the new data version."),
    (r"Expected (\d+) fields in line (\d+), saw (\d+)", "Line {1} of the file has {2} values, but the header has {0} "
     "columns.", "This is usually a comma inside a value that is not in quotes. Fix that line in a spreadsheet or "
     "text editor, save it as CSV, and upload it again."),
    (r"ParserError|Error tokenizing data", "The file could not be read as a table (inconsistent columns or quoting).",
     "Open the file in a spreadsheet, check that every row has the same columns and that values containing commas "
     "are in quotes, then re-save it as CSV and upload it again."),
    (r"could not convert string to float: ['\"]?([^'\"\n]*)", "A column used as a number contains text ({0}).",
     "Correct the column's type in the profile, or treat such values as missing in the plan."),
    (r"(?i)Input (X|y) contains NaN|contains NaN, infinity", "Missing or infinite values reached the model.",
     "Check the plan's data-preparation steps; drop or treat missing values in the columns used."),
    (r"(?i)least populated class in y has only 1 member|should be greater than or equal to 2",
     "A category has too few rows for the chosen split.", "Choose a target with more rows per class, or merge rare categories."),
    (r"Network is unreachable|Temporary failure in name resolution|Name or service not known|nodename nor servname|"
     r"Failed to establish a new connection",
     "The code tried to use the internet, which runs cannot do.",
     "Runs have no network access. Upload any file the code downloads to the project instead."),
    (r"File too large|Errno 27", "An output file grew beyond the size limit for one file.",
     "Write smaller outputs (summary tables or a sample rather than a full copy of the data), or raise the limit "
     "for local use."),
    (r"PermissionError", "The code tried to access something outside its sandbox.",
     "Runs can only read their own inputs and write to their outputs folder; network access is disabled."),
]

# Failures of code uploaded with a paper: the fix is in the authors' script or the project's files, not in a plan.
UPLOADED_HINTS: list[tuple[str, str, str]] = [
    (r"Read-only file system: ['\"]?([^'\"\n]+)", "The authors' code tried to write a file outside the outputs "
     "folder ({0}).", "In the container only outputs/ is writable; the code and inputs folders are read-only. Edit "
     "the script to save its files under outputs/, upload it again, and rerun."),
    (r"(?:FileNotFoundError|No such file or directory)[^'\"\n]*['\"]([^'\"\n]+)",
     "The authors' code looked for a file that is not part of this run ({0}).",
     "The run has the project's data file in inputs/ (also passed as the script's first argument) and the uploaded "
     "code files in code/. Upload the other files the script needs, or edit its paths."),
    (r"ModuleNotFoundError: No module named '([^']+)'", "The authors' code needs a package that is not in the worker "
     "image ({0}).", "The image has pandas, numpy, scipy, statsmodels, scikit-learn, pyarrow, openpyxl and "
     "pdfplumber, and nothing can be installed during a run because it has no network. Rebuild the analysis from "
     "the paper's description instead (the other approach on the Reproduce tab)."),
]


def explain_failure(res: ExecResult, outputs_dir: Path, system: bool = False, uploaded: bool = False) -> dict:
    """What went wrong, in words the user can act on. ``system`` jobs (profiling, PDF extraction) have no plan or
    Logs tab, so their fallback hint points at the file instead. ``uploaded`` runs are the authors' own code."""
    if res.setup_error:
        return {"message": res.setup_error, "hint": "Nothing was executed. Open Settings & privacy and press Check "
                "again: it says whether Docker is running and whether the worker image needs building.",
                "type": "sandbox_unavailable"}
    err = None if uploaded else _read_json(outputs_dir / "error.json")
    if err and err.get("message"):
        return {"message": str(err["message"])[:1000], "hint": str(err.get("hint", ""))[:1000],
                "type": err.get("type", "analysis_error")}
    if res.killed_reason:
        return {"message": f"The run was stopped: {res.killed_reason}.",
                "hint": "Use a smaller dataset or a simpler plan, or raise the limit in .env for local use.",
                "type": "resource_limit"}
    tail = (res.stderr or "").strip().splitlines()[-30:]
    blob = "\n".join(tail)
    for pattern, message, hint in (UPLOADED_HINTS if uploaded else []) + ERROR_HINTS:
        m = re.search(pattern, blob)
        if m:
            return {"message": message.format(*(g for g in m.groups() if g)), "hint": hint, "type": "runtime_error"}
    last = tail[-1] if tail else "The process exited without producing results."
    if uploaded:
        code = f" (exit code {res.exit_code})" if res.exit_code not in (None, 0) else ""
        return {"message": f"The authors' code stopped with an error{code}: {scrub(last)[:400]}",
                "hint": "Open the Logs tab for the full error output. Problems inside the authors' script are fixed by "
                        "editing it and uploading it again.", "type": "runtime_error"}
    if system:
        return {"message": f"The file could not be processed ({scrub(last)[:300]}).",
                "hint": "Check that the file opens correctly in another program, then upload it again. If it keeps "
                        "failing, the details are in the server log.", "type": "runtime_error"}
    return {"message": scrub(last)[:500], "hint": "Open the Logs tab for details. Edit the plan and run again.",
            "type": "runtime_error"}


def collect_outputs(job_dir: Path, dest_dir: Path) -> dict:
    """Copy produced files to the project's run folder and return parsed result/env."""
    out_dir = job_dir / "outputs"
    dest_dir.mkdir(parents=True, exist_ok=True)
    files = []
    for p in sorted(out_dir.rglob("*")):
        if p.is_file() and p.stat().st_size < 100_000_000:
            rel = p.relative_to(out_dir)
            target = dest_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, target)
            files.append({"name": str(rel), "size_bytes": p.stat().st_size})
    return {
        "result": _read_json(out_dir / "result.json"),
        "environment": _read_json(out_dir / "environment.json") or {},
        "files": files,
    }


def container_environment(sandbox: dict) -> dict:
    """For code that records no environment of its own (the authors' scripts): the container image and the library
    versions pinned in it, which are the ones in worker/requirements.txt."""
    if not sandbox.get("image"):
        return {}
    pins = dict(re.findall(r"^([A-Za-z0-9_.\-]+)==(\S+)", (WORKER_DIR / "requirements.txt").read_text(), re.M))
    shown = ["pandas", "numpy", "scipy", "statsmodels", "scikit-learn", "pyarrow", "openpyxl", "pdfplumber"]
    py = BACKENDS["docker"].status().get("python", "")
    return {"python": py or "3.12", "platform": f"Linux container ({sandbox['image']})",
            "packages": {k: pins[k] for k in shown if k in pins}, "source": "pinned in the worker image"}


def run_output_dir(project_id: str, run_id: str) -> Path:
    return project_dir(project_id) / "runs" / run_id


# --------------------------------------------------------------------------------------
# System jobs (synchronous helper, call from a background thread)
# --------------------------------------------------------------------------------------

def run_system_script(script: str, files: list[StoredFile], args: dict, timeout_s: int = 120,
                      backend: Backend | None = None) -> dict:
    job_dir = new_job_dir("sys")
    try:
        stage_files(job_dir, files)
        (job_dir / "inputs" / "args.json").write_text(json.dumps(args))
        shutil.copyfile(WORKER_SCRIPTS_DIR / script, job_dir / "code" / "main.py")
        shutil.copyfile(WORKER_SCRIPTS_DIR / "_common.py", job_dir / "code" / "_common.py")
        sel, res = execute(job_dir, "system", limits=Limits(timeout_s=timeout_s), backend=backend)
        assert sel.backend is not None and res is not None
        result = _read_json(job_dir / "outputs" / "result.json")
        info = sel.backend.info(Limits(timeout_s=timeout_s)).to_dict()
        if res.exit_code == 0 and result is not None:
            return {"ok": True, "result": result, "sandbox": info}
        return {"ok": False, "error": explain_failure(res, job_dir / "outputs", system=True), "sandbox": info,
                "logs": scrub((res.stderr or "")[-4000:])}
    finally:
        shutil.rmtree(job_dir, ignore_errors=True)


# --------------------------------------------------------------------------------------
# User-facing runs
# --------------------------------------------------------------------------------------

def enqueue_run(run_id: str) -> None:
    _executor.submit(_execute_run_safe, run_id)


def _execute_run_safe(run_id: str) -> None:
    try:
        _execute_run(run_id)
    except Exception as exc:  # last-resort guard: never leave a run stuck in "running"
        with session_scope() as db:
            run = db.get(Run, run_id)
            if run:
                run.status = "failed"
                run.error = {"message": f"Internal error while running: {exc}",
                             "hint": "Try again. If it keeps failing, check the server log.", "type": "internal"}
                run.logs = (run.logs or "") + "\n" + scrub(traceback.format_exc()[-4000:])
                run.finished_at = utcnow()


def _execute_run(run_id: str) -> None:
    with session_scope() as db:
        run = db.get(Run, run_id)
        if run is None:
            return
        run.status = "running"
        run.started_at = utcnow()
        project_id = run.project_id
        code_origin = run.code_origin
        code = run.code
        input_ids = [i["file_id"] for i in run.inputs or []]
        files = list(db.scalars(select(StoredFile).where(StoredFile.id.in_(input_ids)))) if input_ids else []
        extra_code_files = (run.params or {}).get("code_files", [])
        argv = (run.params or {}).get("argv") or ["code/main.py"]

    job_dir = new_job_dir("run")
    try:
        stage_files(job_dir, files)
        if code_origin == "uploaded":
            with session_scope() as db:
                for fid in extra_code_files:
                    sf = db.get(StoredFile, fid)
                    if sf:
                        shutil.copyfile(file_path(sf), job_dir / "code" / sf.original_name)
        else:
            (job_dir / "code" / "main.py").write_text(code, encoding="utf-8")

        sel, res = execute(job_dir, code_origin, argv=argv)

        with session_scope() as db:
            run = db.get(Run, run_id)
            if run is None:
                return
            if sel.backend is None or res is None:
                run.status = "not_executed"
                run.mode = "demo"
                run.sandbox = {"name": "none", "label": "Not executed", "isolation": "none",
                               "network_blocked": True, "description": sel.reason}
                run.error = {"message": "This run was not executed.", "hint": sel.reason, "type": "not_executed"}
                run.logs = "No code was executed. " + sel.reason
            else:
                run.sandbox = sel.backend.info(Limits()).to_dict()
                collected = collect_outputs(job_dir, run_output_dir(project_id, run_id))
                run.environment = collected["environment"] or container_environment(run.sandbox)
                run.logs = scrub(
                    (f"$ {run.command or 'python code/main.py'}\n" + (res.stdout or "") +
                     ("\n--- stderr ---\n" + res.stderr if res.stderr.strip() else "")).strip()
                )
                result = collected["result"]
                outputs = {"files": collected["files"]}
                if result is not None:
                    outputs.update(result)
                run.outputs = outputs
                uploaded = code_origin == "uploaded"
                if res.exit_code == 0 and (result is not None or uploaded) and not res.killed_reason:
                    run.status = "succeeded"
                    run.error = {}
                else:
                    run.status = "failed"
                    run.error = explain_failure(res, job_dir / "outputs", uploaded=uploaded)
                run.duration_s = res.duration_s
            run.finished_at = utcnow()
            post = POSTPROCESSORS.get(run.kind)
            if post:
                try:
                    post(db, run)
                except Exception as exc:  # post-processing must not lose the run record
                    run.interpretation = {"error": f"Could not summarize the results: {exc}"}
    finally:
        shutil.rmtree(job_dir, ignore_errors=True)


def recover_interrupted_runs() -> None:
    """On startup, runs left 'queued'/'running' by a previous process are marked as interrupted."""
    with session_scope() as db:
        for run in db.scalars(select(Run).where(Run.status.in_(["queued", "running"]))):
            run.status = "failed"
            run.error = {"message": "The run was interrupted because the server stopped.",
                         "hint": "Open the plan and run it again.", "type": "interrupted"}
            run.finished_at = utcnow()
