"""Explain this number (7.2): where a number on a run came from.

For a number on a run (a recorded value, a metric, or a cell of an output table) this gathers: where it is printed
(table and cell), the lines of the generated program that computed it (the program records, as it runs, which of its
lines produced each output; see codegen.PRELUDE), the same number computed a second way (7.1), the preparation steps
before it with the decisions and evidence written above each, and, in a reproduction, its comparison with the paper.

Everything comes from the run record; nothing is recomputed here.
"""
from __future__ import annotations

import re

from ..models import Run
from .execution import second_way

MAX_EXCERPT = 14


def _balance(text: str) -> int:
    """Open brackets minus closed ones, outside string literals (enough for the generated code)."""
    depth, quote, i = 0, None, 0
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == "\\":
                i += 1
            elif ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
        elif ch == "#":
            while i < len(text) and text[i] != "\n":
                i += 1
            continue
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        i += 1
    return depth


def excerpt(code_lines: list[str], line: int | None, purpose: str) -> dict | None:
    """The statement at ``line`` (counted from 1), its continuation lines, and the comment lines right above it (the
    decision and its evidence)."""
    if not line or line < 1 or line > len(code_lines):
        return None
    i = line - 1
    start = i
    while start > 0 and i - start < 6:
        prev = code_lines[start - 1].strip()
        if not prev.startswith("#") or prev.startswith("# %%") or prev.startswith("# #"):
            break
        start -= 1
    end = i
    while _balance("\n".join(code_lines[i:end + 1])) > 0 and end + 1 < len(code_lines) and end - i < MAX_EXCERPT:
        end += 1
    return {"start": start + 1, "end": end + 1, "line": line, "purpose": purpose,
            "text": "\n".join(code_lines[start:end + 1])}


def _fit_excerpt(run: Run, code_lines: list[str], model: str | None) -> dict | None:
    """The lines that fit the model a coefficient comes from (with the try/except around a logit fit)."""
    if run.kind == "reproduction" and model is not None:
        target = f"models[{model!r}] = fit"
        idx = next((i for i, ln in enumerate(code_lines) if ln.strip() == target), None)
        if idx is None:
            return None
        start = idx
        while start > 0 and idx - start < 10 and not code_lines[start - 1].strip().startswith("# Model") \
                and code_lines[start - 1].strip() and not code_lines[start - 1].startswith("models["):
            start -= 1
        if start > 0 and code_lines[start - 1].strip().startswith("# Model"):
            start -= 1
        fit_line = next((i for i in range(start, idx + 1) if re.match(r"\s*fit\s*=", code_lines[i])), idx)
        return {"start": start + 1, "end": idx + 1, "line": fit_line + 1, "purpose": f"Fits model {model}",
                "text": "\n".join(code_lines[start:idx + 1])}
    idx = next((i for i, ln in enumerate(code_lines) if re.match(r"\s*fit = (smf\.|_model\.fit|sm\.OLS)", ln)), None)
    if idx is None:
        return None
    start, end = idx, idx
    while start > 0 and code_lines[start - 1].strip() in {"try:"} | {ln for ln in [code_lines[start - 1].strip()]
                                                                     if ln.startswith("_model = ")}:
        start -= 1
    if end + 1 < len(code_lines) and code_lines[end + 1].startswith("except np.linalg.LinAlgError"):
        end += 2
    return {"start": start + 1, "end": end + 1, "line": idx + 1, "purpose": "Fits the model",
            "text": "\n".join(code_lines[start:end + 1])}


def _settings(code_lines: list[str], key: str) -> list[str]:
    """The program's own statements of choices a coefficient's standard error rests on ("# Standard errors: HC1
    [stated]", "# Weights: …")."""
    if key.split(":")[0] not in {"coef", "se", "p"}:
        return []
    out = []
    for ln in code_lines:
        s = ln.strip()
        if re.match(r"# (Outcome|Standard errors|Weights):", s) or re.match(r"# Option:", s):
            out.append(s[2:])
    return out


# ------------------------------------------------------------------------------------------------
# Output tables: which recorded value each cell is
# ------------------------------------------------------------------------------------------------

STAT_LABEL = {"mean": "mean", "sd": "standard deviation", "min": "minimum", "max": "maximum", "median": "median",
              "count": "count", "pct": "percent"}


def cell_keys(run: Run) -> dict[str, dict[str, str]]:
    """For each output table, the cells that are recorded values: {table_id: {"row:column": key}}."""
    out: dict[str, dict[str, str]] = {}
    tables = (run.outputs or {}).get("tables") or []
    snap = run.plan_snapshot or {}
    for t in tables:
        cols, rows, m = t.get("columns") or [], t.get("rows") or [], {}
        idx = {c: i for i, c in enumerate(cols)}

        def put(ri: int, col: str, key: str) -> None:
            if col in idx:
                m[f"{ri}:{col}"] = key
        tid = t.get("id")
        if tid == "coefficients" and run.kind == "reproduction" and {"model", "term"} <= set(idx):
            for ri, r in enumerate(rows):
                model, term = r[idx["model"]], r[idx["term"]]
                for col, kind in (("coef", "coef"), ("std_err", "se"), ("p_value", "p")):
                    put(ri, col, f"{kind}:{model}:{term}")
        elif tid == "coefficients" and "term" in idx:
            for ri, r in enumerate(rows):
                for col, kind in (("estimate", "coef"), ("std_err", "se"), ("p_value", "p")):
                    put(ri, col, f"{kind}:{r[idx['term']]}")
        elif tid == "summary" and run.kind == "reproduction" and "row" in idx:
            from .papers.reproduction import row_labels

            a = snap.get("analysis") or {}
            g = a.get("group")
            whole = not g and a.get("whole_sample")
            shown = row_labels(a)
            for ri, r in enumerate(rows):
                specs = [sp for sp, lab in zip(a.get("rows") or [], shown) if lab == r[idx["row"]]]
                if g and len(specs) != 1:
                    continue  # (a label the table cannot tell apart is not tied to one statistic)
                for spec in specs:
                    stat, var, level = spec.get("stat"), spec.get("variable"), spec.get("level")
                    base = f"stat:{stat}:{var or '_'}" + (f":{level}" if level else "")
                    if whole:
                        put(ri, STAT_LABEL.get(stat, stat), base)
                    else:
                        for col in cols[1:]:
                            put(ri, col, f"{base}|{g}={col}")
        elif tid == "group_means" and "group" in idx:
            for ri, r in enumerate(rows):
                put(ri, "mean", f"mean:{r[idx['group']]}")
        elif tid == "numeric_summary" and "variable" in idx:
            for ri, r in enumerate(rows):
                put(ri, "mean", f"mean:{r[idx['variable']]}")
                put(ri, "median", f"median:{r[idx['variable']]}")
        elif tid == "correlations" and {"variable_1", "variable_2"} <= set(idx):
            for ri, r in enumerate(rows):
                put(ri, "pearson_r", f"r:{r[idx['variable_1']]}:{r[idx['variable_2']]}")
        if m:
            out[tid] = m
    return out


def _row_name(row: list) -> str:
    """A row's name: its leading text cells ("(2) · broadband", "math · reading")."""
    texts = [str(x) for x in row[:3] if isinstance(x, str)]
    return " · ".join(texts[:2]) if texts else str(row[0])


def _printed_at(run: Run, key: str, keys: dict) -> dict | None:
    for tid, m in keys.items():
        for cell, k in m.items():
            if k == key:
                ri, col = cell.split(":", 1)
                t = next(x for x in (run.outputs or {}).get("tables") or [] if x.get("id") == tid)
                row = t["rows"][int(ri)]
                return {"table_id": tid, "title": t.get("title"), "note": t.get("note") or "", "row_index": int(ri),
                        "row_label": _row_name(row),
                        "column": col, "value": row[t["columns"].index(col)]}
    return None


# ------------------------------------------------------------------------------------------------

DECISION_COMMENT = re.compile(r"^(Decision|Filter|Choice|Option|Missing values)\b|\[(stated|supplement|inferred|user)\b")


def _steps(run: Run, code_lines: list[str]) -> list[dict]:
    """Each preparation step with the rows after it and the decisions written in its code (with their evidence)."""
    steps = (run.outputs or {}).get("steps") or []
    out, prev = [], 0
    for s in steps:
        line = s.get("line")
        notes = []
        if line:
            # Back to the previous step, or to the start of the section the step is in.
            start = max([prev] + [i + 1 for i in range(min(line - 1, len(code_lines))) if code_lines[i].startswith("# %%")])
            for ln in code_lines[start:line - 1]:
                t = ln.strip()[1:].strip() if ln.strip().startswith("#") else ""
                if t and DECISION_COMMENT.search(t):
                    notes.append(t)
            prev = line
        out.append({"step": s.get("step"), "rows": s.get("rows"), "line": line, "notes": notes[-4:]})
    return out


def _value_of(run: Run, key: str):
    v = ((run.outputs or {}).get("values") or {}).get(key)
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def explain(run: Run, ref: str) -> dict:
    """``ref`` is a recorded value's key, "metric:<name>", or "cell:<table id>:<row>:<column>"."""
    outputs = run.outputs or {}
    lines = outputs.get("lines") or {}
    code_lines = (run.code or "").splitlines()
    keys = cell_keys(run)
    out: dict = {"ref": ref, "run_id": run.id, "kind": run.kind, "tracked": bool(lines),
                 "uploaded": run.code_origin == "uploaded"}
    key = ref
    if ref.startswith("cell:"):
        tid, ri, col = (ref[5:].split(":", 2) + ["", ""])[:3]
        t = next((x for x in outputs.get("tables") or [] if x.get("id") == tid), None)
        if t is None or not ri.isdigit() or int(ri) >= len(t.get("rows") or []) or col not in (t.get("columns") or []):
            raise KeyError(ref)
        row = t["rows"][int(ri)]
        cell = row[t["columns"].index(col)]
        if not isinstance(cell, (int, float)) or isinstance(cell, bool):
            raise KeyError(ref)  # only numbers are explained
        out["printed"] = {"table_id": tid, "title": t.get("title"), "note": t.get("note") or "", "row_index": int(ri),
                          "row_label": _row_name(row), "column": col, "value": cell}
        key = keys.get(tid, {}).get(f"{ri}:{col}")
        out["label"] = f"{t.get('title')}: {_row_name(row)}, {col}"
        # The number as recorded (unrounded) when the cell is a recorded value; the table prints it rounded.
        out["value"] = _value_of(run, key) if key and _value_of(run, key) is not None else cell
        if not key:
            out["code"] = [x for x in [excerpt(code_lines, (lines.get("tables") or {}).get(tid),
                                               "Writes this table (the cell is computed in the lines above it)")] if x]
            out["steps"] = _steps(run, code_lines)
            return out
    elif ref.startswith("metric:"):
        name = ref[7:]
        m = next((x for x in outputs.get("metrics") or [] if x.get("name") == name), None)
        if m is None or not isinstance(m.get("value"), (int, float)):
            raise KeyError(ref)
        out.update({"label": name, "value": m.get("value"), "description": m.get("description") or ""})
        metric_line = excerpt(code_lines, (lines.get("metrics") or {}).get(name), "Shows it as a measure")
        mk = second_way.METRIC_KEYS.get(name) or next((v for pre, v in second_way.METRIC_PREFIX_KEYS
                                                         if name.startswith(pre)), None)
        if mk and mk in (outputs.get("values") or {}) and _value_of(run, mk) is not None:
            full = explain(run, mk)  # the value the tile shows: its fit, second computation and steps
            full.update({"ref": ref, "label": name, "description": out["description"]})
            full["code"] = full.get("code", []) + ([metric_line] if metric_line else [])
            return full
        out["code"] = [metric_line] if metric_line else []
        out["steps"] = _steps(run, code_lines)
        return out
    if key not in (outputs.get("values") or {}) or (not ref.startswith("cell:") and _value_of(run, key) is None
                                                     and (outputs.get("values") or {}).get(key) is not None):
        raise KeyError(ref)  # (a recorded text value, such as a group's name, is not a number)
    out["key"] = key
    out.setdefault("label", second_way.label(key))
    out.setdefault("value", _value_of(run, key))
    out.setdefault("printed", _printed_at(run, key, keys))
    kind, _, rest = key.partition(":")
    model = rest.split(":", 1)[0] if run.kind == "reproduction" and kind in {"coef", "se", "p", "n", "r2"} and rest else None
    code = []
    if kind in {"coef", "se", "p", "n", "r2"}:
        code.append(_fit_excerpt(run, code_lines, model))
    code.append(excerpt(code_lines, (lines.get("values") or {}).get(key), "Records the number"))
    out["code"] = [x for x in code if x]
    out["settings"] = _settings(code_lines, key)
    cc = next((r for r in (outputs.get("crosscheck") or {}).get("rows") or [] if r.get("key") == key), None)
    if cc:
        out["second"] = {**cc, "code": excerpt(code_lines, (lines.get("second") or {}).get(key),
                                                "Computes it a second way")}
    elif outputs.get("crosscheck"):
        un = next((u for u in outputs["crosscheck"].get("unchecked") or [] if u.get("key") == key), None)
        out["second"] = {"status": "skipped", "note": un["why"] if un else "Not computed a second way."}
    if run.kind == "reproduction":
        row = next((r for r in (run.comparison or {}).get("rows") or [] if r.get("key") == key), None)
        if row and not ref.startswith("cell:"):
            out["label"] = row.get("label") or out["label"]
        if row:
            out["paper"] = {k: row.get(k) for k in ("label", "reported", "reported_raw", "status", "reason", "tolerance",
                                                    "source", "difference", "disputed", "verified", "origin")}
    out["steps"] = _steps(run, code_lines)
    return out
