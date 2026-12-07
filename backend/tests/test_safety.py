"""Safety properties: upload validation, execution policy, sandbox isolation, generated-code injection."""
import io
import json
import shutil
import sys

import pytest

from app.config import settings
from app.db import SessionLocal, init_db
from app.models import Project
from app.services.datasets.codegen import generate_code as ds_codegen
from app.services.execution.codegen import comment, lit, safe_idents
from app.services.execution.runner import execute, new_job_dir
from app.services.execution.sandbox import BACKENDS, select_backend
from app.storage import UploadError, save_upload

init_db()


def _project(kind="dataset"):
    db = SessionLocal()
    p = Project(kind=kind, title="t", state={})
    db.add(p)
    db.flush()
    return db, p


def test_rejects_wrong_extension_and_fake_pdf():
    db, p = _project("paper")
    with pytest.raises(UploadError):
        save_upload(db, p, "paper", "paper.docx", io.BytesIO(b"hello"))
    with pytest.raises(UploadError, match="does not look like a PDF"):
        save_upload(db, p, "paper", "paper.pdf", io.BytesIO(b"<html>not a pdf</html>"))
    with pytest.raises(UploadError, match="empty"):
        save_upload(db, p, "data", "x.csv", io.BytesIO(b""))
    with pytest.raises(UploadError, match="binary"):
        save_upload(db, p, "data", "x.csv", io.BytesIO(b"a,b\n\x00\x01"))
    db.rollback()


def test_upload_is_read_only_and_versioned():
    db, p = _project()
    a = save_upload(db, p, "data", "d.csv", io.BytesIO(b"a,b\n1,2\n"))
    b = save_upload(db, p, "data", "d.csv", io.BytesIO(b"a,b\n1,3\n"))
    assert (a.version, b.version) == (1, 2)
    assert a.sha256 != b.sha256
    path = settings.data_dir / a.stored_path
    assert not (path.stat().st_mode & 0o222), "stored originals must be read-only"
    db.rollback()


def test_path_traversal_filenames_are_neutralized():
    db, p = _project()
    sf = save_upload(db, p, "data", "../../etc/passwd.csv", io.BytesIO(b"a\n1\n"))
    assert sf.original_name == "passwd.csv"
    assert str(settings.data_dir) in str((settings.data_dir / sf.stored_path).resolve())
    db.rollback()


def test_uploaded_code_never_runs_without_container(monkeypatch):
    monkeypatch.setattr(BACKENDS["docker"], "available", lambda: False)
    sel = select_backend("uploaded")
    assert sel.backend is None
    assert "Docker" in sel.reason


@pytest.mark.skipif(not BACKENDS["macos"].available(), reason="macOS sandbox-exec not available")
def test_macos_sandbox_blocks_network_writes_and_exec():
    job = new_job_dir("test")
    secret = settings.data_dir / "secret.txt"
    secret.write_text("top secret")
    (job / "code" / "main.py").write_text(
        "import json, socket, subprocess\n"
        "out = {}\n"
        "try:\n    socket.create_connection(('1.1.1.1', 80), timeout=2); out['net'] = 'open'\n"
        "except Exception as e:\n    out['net'] = type(e).__name__\n"
        f"try:\n    open({str(secret)!r}).read(); out['read'] = 'open'\n"
        "except Exception as e:\n    out['read'] = type(e).__name__\n"
        "try:\n    open('/tmp/ors-escape.txt', 'w').write('x'); out['write'] = 'open'\n"
        "except Exception as e:\n    out['write'] = type(e).__name__\n"
        "try:\n    subprocess.run(['/bin/ls']); out['exec'] = 'open'\n"
        "except Exception as e:\n    out['exec'] = type(e).__name__\n"
        "json.dump(out, open('outputs/r.json', 'w'))\n"
    )
    sel, res = execute(job, "template", backend=BACKENDS["macos"])
    assert sel.backend.name == "macos", res
    out = json.loads((job / "outputs" / "r.json").read_text())
    assert out == {"net": "PermissionError", "read": "PermissionError", "write": "PermissionError",
                   "exec": "PermissionError"}, out
    shutil.rmtree(job)


def test_time_limit_is_enforced():
    from app.services.execution.sandbox import Limits

    job = new_job_dir("test")
    (job / "code" / "main.py").write_text("print('[20,000 rows] Loaded data')\nwhile True:\n    pass\n")
    sel, res = execute(job, "template", limits=Limits(timeout_s=2, cpu_s=30))
    assert res.exit_code != 0 and "time limit" in res.killed_reason
    assert "Loaded data" in res.stdout  # what it printed before the stop is kept (unbuffered output)
    shutil.rmtree(job)


def test_literal_and_comment_helpers_cannot_break_out():
    nasty = 'x"); import os; os.system("echo pwned") #\nprint("injected")'
    code = f"v = {lit(nasty)}\n# {comment(nasty)}\n"
    ns: dict = {}
    exec(compile(code, "t", "exec"), ns)  # noqa: S102 - the point of the test
    assert ns["v"] == nasty
    assert "\n" not in comment(nasty)
    ids = safe_idents([nasty, "1st col", "C"])
    assert all(i.isidentifier() for i in ids.values())


def test_hostile_column_names_are_safe_in_generated_analysis(tmp_path):
    """A CSV whose headers try to inject code must run as data, not code."""
    hostile = 'a"); __import__("os").system("touch PWNED") #'
    import csv as _csv
    import io as _io

    buf = _io.StringIO()
    w = _csv.writer(buf)
    w.writerow([hostile, "group"])
    for i in range(60):
        w.writerow([i % 7, "A" if i % 2 else "B"])
    csv = buf.getvalue()
    profile = {
        "overview": {"n_duplicate_rows": 0, "structure": {"type": "cross-section"}},
        "columns": [{"name": hostile, "kind": "numeric", "dtype": "int64"},
                    {"name": "group", "kind": "categorical", "dtype": "object"}],
    }
    plan = {"question": hostile, "method": "group_comparison", "result_type": "descriptive",
            "variables": {"outcome": hostile, "group": "group"}, "options": {},
            "preprocessing": {"drop_duplicates": False, "sentinels": {}, "normalize_categories": [], "filters": []},
            "data": {"name": "d.csv", "sha256": "x"}}
    code = ds_codegen(plan, profile)
    compile(code, "analysis.py", "exec")
    job = new_job_dir("test")
    (job / "inputs" / "d.csv").write_text(csv)
    (job / "code" / "main.py").write_text(code)
    sel, res = execute(job, "template")
    assert res.exit_code == 0, res.stderr[-2000:]
    assert not (job / "PWNED").exists()
    result = json.loads((job / "outputs" / "result.json").read_text())
    assert result["values"]["outcome"] == hostile
    shutil.rmtree(job)


def test_secrets_are_not_passed_to_the_child(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-should-not-leak-123456")
    job = new_job_dir("test")
    (job / "code" / "main.py").write_text("import os, json\njson.dump(dict(os.environ), open('outputs/env.json','w'))\n")
    execute(job, "template")
    env = json.loads((job / "outputs" / "env.json").read_text())
    assert "ANTHROPIC_API_KEY" not in env
    shutil.rmtree(job)


def test_log_scrubbing():
    from app.services.execution.runner import scrub

    assert "sk-ant" not in scrub("key sk-ant-abcdefghijklmnop here")
    assert "hunter2" not in scrub("api_key=hunter2")


if sys.platform == "darwin":  # pragma: no cover - documentation for readers of the test
    pass


def test_common_run_failures_are_explained(tmp_path):
    from app.services.execution.runner import ExecResult, explain_failure

    def explain(stderr):
        return explain_failure(ExecResult(exit_code=1, stdout="", stderr=stderr, duration_s=1.0), tmp_path)

    e = explain("Traceback...\npandas.errors.EmptyDataError: No columns to parse from file")
    assert e["message"] == "The data file has no rows or columns to read." and e["hint"]
    assert "contains text (about 78.9)" in explain("ValueError: could not convert string to float: 'about 78.9'")["message"]
    assert explain("pandas.errors.ParserError: Error tokenizing data. C error")["message"].startswith("The file could not be read")
    assert explain("weird failure")["hint"].startswith("Open the Logs tab")


def test_outputs_never_follow_links(tmp_path):
    """Code in a sandbox cannot read the host's files, but a link it leaves in outputs/ must not make the server
    copy or read them either (found by the 3.3 tester: an authors' script exfiltrated the app's database)."""
    from app.services.execution.runner import collect_outputs

    secret = tmp_path / "secret.txt"
    secret.write_text("host secret")
    (tmp_path / "secret_dir").mkdir()
    (tmp_path / "secret_dir" / "db.bin").write_text("host db")
    job = new_job_dir("test")
    out = job / "outputs"
    (out / "table.csv").write_text("a\n1\n")
    (out / "stolen.txt").symlink_to(secret)
    (out / "result.json").symlink_to(secret)
    (out / "linked_dir").symlink_to(tmp_path / "secret_dir")
    (out / "sub").mkdir()
    (out / "sub" / "also_stolen.txt").symlink_to(secret)
    dest = tmp_path / "kept"
    got = collect_outputs(job, dest)
    assert [f["name"] for f in got["files"]] == ["table.csv"]
    assert got["result"] is None and len(got["skipped"]) == 4
    assert sorted(x.name for x in dest.rglob("*") if x.is_file()) == ["table.csv"]
    shutil.rmtree(job)


def test_uploaded_code_cannot_write_the_apps_results(tmp_path):
    from app.services.execution.runner import collect_outputs

    job = new_job_dir("test")
    (job / "outputs" / "result.json").write_text(json.dumps({"values": {"b1": 0.123}}))
    (job / "outputs" / "environment.json").write_text(json.dumps({"python": "3.9.0"}))
    got = collect_outputs(job, tmp_path / "kept", trust_results=False)
    assert got["result"] is None and got["environment"] == {}
    assert {f["name"] for f in got["files"]} == {"result.json", "environment.json"}  # kept as plain files
    shutil.rmtree(job)


def test_runs_in_the_macos_sandbox_cannot_fill_the_disk():
    from app.services.execution.sandbox import Limits

    if not BACKENDS["macos"].available():
        pytest.skip("macOS sandbox-exec not available")
    job = new_job_dir("test")
    (job / "code" / "main.py").write_text("import time\nfor i in range(40):\n"
                                          "    open(f'outputs/f{i}.bin', 'wb').write(b'0' * 10 * 2**20)\n"
                                          "    time.sleep(0.05)\n")
    _, res = execute(job, "template", limits=Limits(max_output_mb=50), backend=BACKENDS["macos"])
    assert res.killed_reason == "limit of 50 MB for all of its output files exceeded", res.killed_reason
    shutil.rmtree(job)


def test_authors_code_entrypoint_must_be_an_uploaded_python_file():
    from app.services.papers.reproduction import validate_plan

    base = {"approach": "authors_code", "materials": {"data": {"file_id": "d"}, "code": [{"name": "analysis.py"},
                                                                                         {"name": "analysis.R"}]}}
    assert validate_plan(base | {"authors_code": {"entrypoint": "analysis.py"}}, None) == []
    assert "Only Python" in validate_plan(base | {"authors_code": {"entrypoint": "analysis.R"}}, None)[0]
    assert "not one of the code files" in validate_plan(base | {"authors_code": {"entrypoint": "../../x.py"}}, None)[0]
