"""Helpers shared by the system worker scripts. Runs inside the sandbox."""
from __future__ import annotations

import csv
import datetime as _dt
import io
import json
import math
import platform
import sys
from pathlib import Path

OUT = Path("outputs")


def to_jsonable(obj):
    import numpy as np
    import pandas as pd

    if isinstance(obj, dict):
        return {str(k): to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_jsonable(v) for v in obj]
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating, float)):
        f = float(obj)
        return None if math.isnan(f) or math.isinf(f) else f
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, (pd.Timestamp, _dt.datetime, _dt.date)):
        return obj.isoformat()
    if obj is pd.NaT:
        return None
    try:
        if pd.isna(obj):
            return None
    except (TypeError, ValueError):
        pass
    return obj


def write_json(name: str, data) -> None:
    OUT.mkdir(exist_ok=True)
    (OUT / name).write_text(json.dumps(to_jsonable(data), indent=1, default=str), encoding="utf-8")


def fail(message: str, hint: str = "", kind: str = "input_error") -> None:
    write_json("error.json", {"message": message, "hint": hint, "type": kind})
    sys.exit(2)


def environment() -> dict:
    pkgs = {}
    for mod in ("pandas", "numpy", "scipy", "statsmodels", "sklearn", "pyarrow", "openpyxl", "pdfplumber"):
        try:
            m = __import__(mod)
            pkgs[mod] = getattr(m, "__version__", "unknown")
        except Exception:
            pass
    return {"python": platform.python_version(), "platform": platform.platform(terse=True),
            "implementation": platform.python_implementation(), "packages": pkgs}


def read_args() -> dict:
    p = Path("inputs/args.json")
    return json.loads(p.read_text()) if p.exists() else {}


def read_table(path: str, max_rows: int = 1_000_000, max_cols: int = 300, sheet=None):
    """Read CSV/TSV/XLSX/Parquet into a DataFrame. Returns (df, info)."""
    import pandas as pd

    p = Path(path)
    ext = p.suffix.lower()
    info: dict = {"format": ext.lstrip("."), "warnings": []}
    if ext in {".csv", ".tsv"}:
        raw = p.read_bytes()[:65536]
        encoding = "utf-8-sig"
        try:
            sample = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            encoding = "latin-1"
            sample = raw.decode("latin-1")
            info["warnings"].append("The file is not valid UTF-8; it was read as Latin-1. Check accented characters.")
        delim = "\t" if ext == ".tsv" else ","
        if ext == ".csv":
            try:
                delim = csv.Sniffer().sniff(sample.split("\n", 50)[0] + "\n", delimiters=",;\t|").delimiter
            except csv.Error:
                delim = ","
        info.update({"encoding": encoding, "delimiter": delim})
        try:
            df = pd.read_csv(p, sep=delim, encoding=encoding, low_memory=False, nrows=max_rows + 1)
        except pd.errors.ParserError:
            df = pd.read_csv(p, sep=delim, encoding=encoding, low_memory=False, nrows=max_rows + 1,
                             on_bad_lines="skip")
            info["warnings"].append("Some malformed lines (wrong number of fields) were skipped while reading.")
        except pd.errors.EmptyDataError:
            fail("The file has no rows or columns.", "Check that the file contains a header row and data.")
    elif ext == ".xlsx":
        import openpyxl  # uses defusedxml when installed

        wb = openpyxl.load_workbook(p, read_only=True)
        info["sheets"] = list(wb.sheetnames)
        wb.close()
        use = sheet if sheet in info["sheets"] else info["sheets"][0]
        info["sheet"] = use
        if len(info["sheets"]) > 1:
            info["warnings"].append(f"The workbook has {len(info['sheets'])} sheets; only '{use}' was read.")
        df = pd.read_excel(p, sheet_name=use, engine="openpyxl", nrows=max_rows + 1)
    elif ext == ".parquet":
        df = pd.read_parquet(p)
    else:
        fail(f"Unsupported file type '{ext}'.", "Upload CSV, Excel (.xlsx) or Parquet.")
    if len(df) > max_rows:
        fail(f"The dataset has more than {max_rows:,} rows.", "Upload a sample or raise ORS_MAX_ROWS for local use.")
    if df.shape[1] > max_cols:
        fail(f"The dataset has {df.shape[1]} columns (limit {max_cols}).",
             "Select the columns you need before uploading, or raise ORS_MAX_COLUMNS.")
    if df.shape[1] == 0:
        fail("No columns were found in the file.", "Check the delimiter and header row.")
    df.columns = [str(c).strip() or f"column_{i + 1}" for i, c in enumerate(df.columns)]
    if df.columns.duplicated().any():
        seen: dict[str, int] = {}
        cols = []
        for c in df.columns:
            seen[c] = seen.get(c, 0) + 1
            cols.append(c if seen[c] == 1 else f"{c}_{seen[c]}")
        df.columns = cols
        info["warnings"].append("Some column names were duplicated and have been suffixed (_2, _3 ...).")
    return df, info


def capture_stdout():
    return io.StringIO()
