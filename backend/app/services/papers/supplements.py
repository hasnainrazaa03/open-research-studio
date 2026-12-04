"""Read supplementary text materials (codebooks, analysis code) for evidence.

This only *reads* text; uploaded code is never executed here.
"""
from __future__ import annotations

import json
import re

from ...models import StoredFile
from ...storage import read_text

CODE_PATTERNS: dict[str, list[str]] = {
    "filter": [r"\[\s*\(?\s*\w+\.\w+\s*(>=|<=|>|<|==|!=)", r"\.query\(", r"\.between\(", r"\bfilter\(",
               r"\bsubset\(", r"^\s*(keep|drop) if\b", r"\.dropna\(", r"na\.omit", r"complete\.cases"],
    "transform": [r"np\.log1?p?\(", r"\blog1?p?\(", r"\bln\(", r"\*\*\s*2", r"\^2", r"\bI\(\w+\s*\*\*",
                  r"standardi[sz]e", r"StandardScaler", r"winsor", r"\bgen(erate)?\b.*=", r"\bmutate\("],
    "model": [r"smf\.(ols|logit|probit|glm|wls)\(", r"sm\.(OLS|Logit|Probit|GLM|WLS)\(", r"\blm\(", r"\bglm\(",
              r"\bfeols\(", r"^\s*(reg|regress|logit|probit|xtreg|areg|reghdfe)\b", r"LogisticRegression",
              r"LinearRegression", r"RandomForest", r"KMeans", r"ttest", r"chi2_contingency"],
    "standard_errors": [r"cov_type\s*=\s*['\"](\w+)['\"]", r"vce\((\w+)", r"vcovHC", r"\brobust\b", r"cluster"],
    "weights": [r"weights?\s*=", r"\[(pw|aw|fw|iw)\s*=", r"\bwls\b", r"svydesign"],
    "seed": [r"seed\s*\(", r"random_state\s*=", r"set\.seed", r"^\s*set seed"],
    "software": [r"^\s*import\s+([\w.]+)", r"^\s*from\s+([\w.]+)\s+import", r"library\((\w+)\)", r"require\((\w+)\)"],
}


def scan_code(sf: StoredFile) -> list[dict]:
    text = read_text(sf, limit=400_000)
    if sf.original_name.lower().endswith(".ipynb"):
        try:
            nb = json.loads(text)
            text = "\n".join("".join(c.get("source", [])) for c in nb.get("cells", []) if c.get("cell_type") == "code")
        except json.JSONDecodeError:
            pass
    hits = []
    for i, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith(("#", "//", "*")) and not stripped.startswith("*!"):
            continue
        for kind, pats in CODE_PATTERNS.items():
            for pat in pats:
                if re.search(pat, line, flags=re.I if kind != "software" else 0):
                    hits.append({"kind": kind, "line": i, "code": stripped[:240], "file_id": sf.id,
                                 "file_name": sf.original_name})
                    break
    return hits


def parse_codebook(sf: StoredFile) -> list[dict]:
    """Extract variable definitions from a markdown table, 'name: description' lines, or a CSV codebook."""
    text = read_text(sf, limit=400_000)
    entries = []
    name = sf.original_name.lower()
    lines = text.splitlines()
    if name.endswith(".csv"):
        import csv
        import io

        rows = list(csv.reader(io.StringIO(text)))
        if rows:
            header = [h.strip().lower() for h in rows[0]]
            ni = next((i for i, h in enumerate(header) if h in {"variable", "name", "var", "column"}), 0)
            di = next((i for i, h in enumerate(header) if h in {"description", "label", "definition"}), 1)
            for ln, r in enumerate(rows[1:], start=2):
                if len(r) > max(ni, di):
                    entries.append({"name": r[ni].strip(), "definition": r[di].strip(), "line": ln,
                                    "values": ""})
    else:
        for ln, line in enumerate(lines, start=1):
            if line.strip().startswith("|"):
                cells = [c.strip() for c in line.strip().strip("|").split("|")]
                if len(cells) >= 2 and re.match(r"^`?[A-Za-z_][\w.]*`?$", cells[0]) and cells[0].lower() not in {
                        "variable", "name", "var"}:
                    entries.append({"name": cells[0].strip("`"), "definition": cells[1],
                                    "values": cells[2] if len(cells) > 2 else "", "line": ln})
            else:
                m = re.match(r"^\s*[-*]?\s*`?([A-Za-z_][\w.]*)`?\s*[:=\-–]\s+(.{5,})$", line)
                if m:
                    entries.append({"name": m.group(1), "definition": m.group(2).strip(), "values": "", "line": ln})
    for e in entries:
        e.update({"file_id": sf.id, "file_name": sf.original_name})
    return entries
