"""Shared helpers for generating readable, self-contained analysis scripts.

Safety rules for generated code (column names, file names and question text are untrusted):
- strings are embedded only as Python literals produced by ``lit()`` (repr / json), never spliced raw;
- comments are sanitized with ``comment()`` (no newlines or control characters);
- model formulas only use sanitized identifiers created by ``safe_idents()``; original names are
  mapped with an explicit rename dict that is itself a literal.
The generated script is exactly what runs in the sandbox and what users export.
"""
from __future__ import annotations

import hashlib
import json
import math
import re

TEMPLATE_VERSION = "1.0"


def _plain(value) -> bool:
    """Strings, finite numbers, booleans and None, in lists, tuples and string-keyed dicts: their repr is a literal."""
    if isinstance(value, (str, bool, int)) or value is None:
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, (list, tuple)):
        return all(_plain(v) for v in value)
    if isinstance(value, dict):
        return all(isinstance(k, str) and _plain(v) for k, v in value.items())
    return False


def lit(value) -> str:
    """A safe Python literal for strings, numbers, lists and dicts (written as plain Python where repr is exact)."""
    if isinstance(value, str):
        return repr(value)
    if isinstance(value, (int, float, bool)) or value is None:
        return repr(value)
    if _plain(value):
        return repr(list(value) if isinstance(value, tuple) else value)
    return "json.loads(" + repr(json.dumps(value, ensure_ascii=False)) + ")"


def comment(text: str, width: int = 110) -> str:
    clean = re.sub(r"[\x00-\x1f\x7f  ]+", " ", str(text)).strip()
    if len(clean) > width:
        clean = clean[: width - 1] + "…"
    return clean


def safe_idents(names: list[str]) -> dict[str, str]:
    used: set[str] = set()
    out: dict[str, str] = {}
    for n in names:
        base = re.sub(r"[^0-9a-zA-Z_]+", "_", n).strip("_").lower() or "col"
        if base[0].isdigit():
            base = "v_" + base
        if base in {"c", "q", "i", "np", "pd", "df", "smf", "sm", "json", "result"}:
            base = base + "_"
        cand = base
        k = 2
        while cand in used:
            cand = f"{base}_{k}"
            k += 1
        used.add(cand)
        out[n] = cand
    return out


def content_hash(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


PRELUDE = r'''
import csv
import json
import platform
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore", category=FutureWarning)
OUT = Path("outputs")
OUT.mkdir(exist_ok=True)
# Which line of this program produced each output, for "Explain this number" in the workbench.
LINES = {"values": {}, "tables": {}, "metrics": {}, "second": {}}


def where():
    """The line of the program's top level that is running (the call that led here); the statements of the second
    computation count as top level."""
    f = sys._getframe(1)
    while f.f_back is not None and f.f_code.co_name not in ("<module>", "second_computation"):
        f = f.f_back
    return f.f_lineno


class Recorded(dict):
    """A dict that notes the program line that set each key."""
    def __init__(self, book):
        super().__init__()
        self._book = book

    def __setitem__(self, key, value):
        self._book[key] = where()
        super().__setitem__(key, value)

    def update(self, *args, **kwargs):
        line = where()
        for key in dict(*args, **kwargs):
            self._book[key] = line
        super().update(*args, **kwargs)


RESULT = {"tables": [], "charts": [], "metrics": [], "values": Recorded(LINES["values"]), "warnings": [], "steps": [],
          "lines": LINES}


def fail(message, hint=""):
    """Stop with a message the workbench can show to the user."""
    (OUT / "error.json").write_text(json.dumps({"message": message, "hint": hint, "type": "analysis_error"}))
    print("ERROR:", message, file=sys.stderr)
    sys.exit(2)


def load_table(path):
    """Read CSV/TSV, Excel (.xlsx) or Parquet without modifying the source file."""
    p = Path(path)
    ext = p.suffix.lower()
    if ext in (".csv", ".tsv"):
        raw = p.read_bytes()[:65536]
        try:
            raw.decode("utf-8-sig")
            enc = "utf-8-sig"
        except UnicodeDecodeError:
            enc = "latin-1"
        sep = "\t" if ext == ".tsv" else ","
        if ext == ".csv":
            try:
                first = raw.decode(enc, errors="replace").split("\n", 1)[0] + "\n"
                sep = csv.Sniffer().sniff(first, delimiters=",;\t|").delimiter
            except csv.Error:
                sep = ","
        frame = pd.read_csv(p, sep=sep, encoding=enc, low_memory=False)
    elif ext == ".xlsx":
        frame = pd.read_excel(p, engine="openpyxl")
    elif ext == ".parquet":
        frame = pd.read_parquet(p)
    else:
        fail(f"Unsupported file type {ext}")
    frame.columns = [str(c).strip() for c in frame.columns]
    return frame


def to_number(series):
    """Convert numbers stored as text ('12,450', '$3', '45%') to floats; other values become missing, and so do
    infinite values ('Inf'), which no statistic or model can use."""
    if pd.api.types.is_numeric_dtype(series):
        return series.astype(float).replace([np.inf, -np.inf], np.nan)
    cleaned = series.astype(str).str.strip().str.replace(r"[,$%\s]", "", regex=True)
    return pd.to_numeric(cleaned, errors="coerce").replace([np.inf, -np.inf], np.nan)


def round_sig(frame, decimals=5, digits=4):
    """Round numbers to ``decimals`` places, but keep ``digits`` significant digits of small ones (a coefficient of
    3.66e-07 per dollar must not print as 0)."""
    def one(x):
        if isinstance(x, (bool, np.bool_, int, np.integer)) or not isinstance(x, (float, np.floating)):
            return x
        x = float(x)
        if x == 0 or not np.isfinite(x):
            return x
        return round(x, max(decimals, digits - 1 - int(np.floor(np.log10(abs(x))))))
    return frame.apply(lambda col: col.map(one) if col.dtype.kind == "f" else col)


def log_step(description, frame):
    RESULT["steps"].append({"step": description, "rows": int(len(frame)), "line": where()})
    print(f"[{len(frame):>8,} rows] {description}")


def jsonable(obj):
    if isinstance(obj, dict):
        return {str(k): jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [jsonable(v) for v in obj]
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating, float)):
        return None if not np.isfinite(obj) else float(obj)
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, (pd.Timestamp,)):
        return obj.isoformat()
    return obj


def add_table(table_id, title, frame, note=""):
    LINES["tables"][table_id] = where()
    frame = frame.copy()
    frame.to_csv(OUT / f"{table_id}.csv", index=False)
    RESULT["tables"].append({"id": table_id, "title": title, "note": note,
                             "columns": [str(c) for c in frame.columns],
                             "rows": jsonable(frame.astype(object).where(frame.notna(), None).values.tolist())})


def add_chart(spec):
    RESULT["charts"].append(jsonable(spec))


def add_metric(name, value, description=""):
    LINES["metrics"][name] = where()
    RESULT["metrics"].append({"name": name, "value": jsonable(value), "description": description})


def save():
    pkgs = {}
    for mod in ("pandas", "numpy", "scipy", "statsmodels", "sklearn"):
        try:
            pkgs[mod] = __import__(mod).__version__
        except Exception:
            pass
    env = {"python": platform.python_version(), "platform": platform.platform(terse=True), "packages": pkgs}
    (OUT / "environment.json").write_text(json.dumps(env, indent=1))
    (OUT / "result.json").write_text(json.dumps(jsonable(RESULT), indent=1))
    print("Saved outputs/result.json")
'''.strip("\n")


def header(title: str, lines: list[str]) -> list[str]:
    out = ["# %% [markdown]", f"# # {comment(title)}", "#"]
    out += [f"# {comment(l, 200)}" if l else "#" for l in lines]
    return out
