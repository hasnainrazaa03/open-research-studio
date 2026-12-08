"""Sample-flow ledger: the paper's stated sample sizes beside a reproduction run's row counts after every step of
building the analytic sample, with the first step where they diverge and the decisions acting on it.

Replication guides ask people to trace this by hand ("the public extract contains 2,600 respondents … leaves 1,633
… the final analytic sample includes 1,500"). Here the run already logs its row count after each step (load, each
filter, dropping incomplete rows, dropping values a log cannot take, the analytic sample), and the paper's sentences
that state a count are read from its text. Every stated count is shown with its quote; a count that cannot be tied
to a step is listed, not dropped.
"""
from __future__ import annotations

import re

UNITS = (r"respondents|observations|obs|participants|individuals|households|students|adults|children|people|persons|"
         r"cases|rows|firms|schools|districts|subjects|patients|women|men|workers|employees|records|units|countries|"
         r"counties|villages|youths|families|pupils|teachers|mothers|users")
N_UNIT = re.compile(r"(?<![\d.,])(\d{1,3}(?:,\d{3})+|\d{2,7})\s+(?:[A-Za-z\-]+\s+){0,3}?(" + UNITS + r")\b", re.I)
N_EQ = re.compile(r"\b[Nn]\s*=\s*(\d{1,3}(?:,\d{3})+|\d{2,7})\b")
FINAL = re.compile(r"final (analytic |analysis |estimation )?sample|analytic sample|analysis sample|estimation sample|"
                   r"sample (used|for (the )?analysis)", re.I)
AFTER = re.compile(r"\b(leaves|leaving|left|remain(s|ing|ed)?|resulting in|reduc(es|ed|ing) (the sample )?to|"
                   r"after (excluding|dropping|removing|restricting|deleting))\b", re.I)
INITIAL = re.compile(r"\b(contains|extract|full (data|sample)|original (data|sample)|initial (data|sample)|"
                     r"raw data|total of|in total|public[- ]use|downloaded|survey (includes|covers))\b", re.I)
MISSING = re.compile(r"\bmissing|incomplete|complete case|listwise", re.I)


def _n(text: str) -> int:
    return int(text.replace(",", ""))


def stated_sizes(document: dict | None) -> list[dict]:
    """Sentences of the paper that state a sample size, each with its count and what kind of count it is:
    initial (the data as obtained), after (left after a restriction), final (the analytic sample) or mention."""
    out: list[dict] = []
    seen: set[tuple[int, str]] = set()
    for s in (document or {}).get("sentences", []):
        text = s.get("text") or ""
        counts = [m.group(1) for m in N_UNIT.finditer(text)] + [m.group(1) for m in N_EQ.finditer(text)]
        counts = [c for c in counts if not (len(c) == 4 and c.isdigit() and 1800 <= int(c) <= 2100)]  # years
        if not counts:
            continue
        # "… restrict the analytic sample to …, which leaves 1,633" is a step on the way, not the final count.
        stage = ("after" if AFTER.search(text) else "final" if FINAL.search(text)
                 else "initial" if INITIAL.search(text) else "mention")
        n = _n(counts[-1] if stage in {"after", "final"} else counts[0])
        if n < 10 or (n, stage) in seen:
            continue
        seen.add((n, stage))
        out.append({"n": n, "stage": stage, "quote": text, "page": s.get("page"), "missing": bool(MISSING.search(text))})
    return out


def _filter_tokens(f: dict) -> set[str]:
    vals = f.get("value")
    vals = vals if isinstance(vals, list) else [vals]
    out = {str(int(v)) if isinstance(v, (int, float)) and float(v).is_integer() else str(v) for v in vals if v is not None}
    out |= {w for w in re.findall(r"[a-z]{3,}", str(f.get("column", "")).lower())}
    return out


def sample_flow(plan: dict, outputs: dict | None, document: dict | None) -> dict | None:
    """The ledger for one reproduction run, or None when the run logged no steps (it did not run, or the authors' code
    ran and logs its own way)."""
    steps = list((outputs or {}).get("steps") or [])
    if not steps:
        return None
    sample = plan.get("sample") or {}
    stated = stated_sizes(document)
    filters = {f.get("description"): f for f in sample.get("filters", [])}
    transforms = sample.get("transforms", [])
    decisions = {d.get("id"): d for d in sample.get("decisions", [])}
    used: set[int] = set()

    def take(pred) -> dict | None:
        for i, st in enumerate(stated):
            if i not in used and pred(st):
                used.add(i)
                return st
        return None

    rows = []
    for step in steps:
        label = step.get("step") or ""
        row = {"step": label, "rows": step.get("rows"), "stated": None, "source": None, "status": "none",
               "difference": None, "kind": "other", "decision": None}
        f = filters.get(label)
        if label == "Loaded data":
            row["kind"] = "load"
            st = take(lambda s: s["stage"] == "initial")
        elif f is not None:
            row["kind"], row["decision"] = "filter", {"text": f.get("description"), "evidence": f.get("evidence"),
                                                     "quote": ((f.get("sources") or [{}])[0] or {}).get("quote")}
            toks = _filter_tokens(f)
            st = take(lambda s: s["stage"] == "after" and any(t.lower() in s["quote"].lower() for t in toks))
        elif label.startswith("Dropped rows with missing values"):
            dn = sample.get("dropna") or {}
            row["kind"], row["decision"] = "dropna", {"text": dn.get("description"), "evidence": dn.get("evidence"),
                                                     "quote": ((dn.get("sources") or [{}])[0] or {}).get("quote")}
            st = take(lambda s: s["stage"] == "after" and s["missing"])
        elif label.startswith("Kept rows with") and "required for log" in label:
            col = label[len("Kept rows with "):].split(" > 0")[0]
            d = decisions.get(f"zero_{col}") or {}
            row["kind"], row["decision"] = "transform", {"text": d.get("question") or label, "evidence": d.get("evidence"),
                                                        "choice": d.get("choice"), "quote": None}
            st = None
        elif label == "Analytic sample":
            row["kind"] = "final"
            st = take(lambda s: s["stage"] == "final")
        else:
            st = None
        if st is not None:
            row["stated"], row["source"] = st["n"], {"quote": st["quote"], "page": st["page"]}
        rows.append(row)

    final = next((r for r in rows if r["kind"] == "final"), None)
    tables = [c for c in plan.get("comparisons", []) if c.get("kind") == "n" and c.get("reported") is not None]
    if final is not None and final["stated"] is None and tables:
        # The table's "Observations" row is a statement of the analytic sample too.
        try:
            final["stated"] = int(float(tables[0]["reported"]))
            final["source"] = {"quote": f"{tables[0].get('label') or 'Observations'} in the reproduced table", "page": None}
        except (TypeError, ValueError):
            pass
    for r in rows:
        if r["stated"] is not None and r["rows"] is not None:
            r["difference"] = r["rows"] - r["stated"]
            r["status"] = "match" if r["difference"] == 0 else "mismatch"

    first = next((i for i, r in enumerate(rows) if r["status"] == "mismatch"), None)
    explanation = None
    if first is not None:
        last_ok = max((i for i, r in enumerate(rows[:first]) if r["status"] == "match"), default=None)
        between = rows[(last_ok + 1 if last_ok is not None else 0):first + 1]
        acting = [r["decision"] | {"step": r["step"], "removed": (rows[rows.index(r) - 1]["rows"] - r["rows"])
                                   if rows.index(r) > 0 else None}
                  for r in between if r["decision"]]
        # Choices that change no row count of their own but act in the same stretch (e.g. zeros kept with log(1+x)).
        for t in transforms:
            d = decisions.get(f"zero_{t.get('column')}")
            if d and not any(a.get("text") == d.get("question") for a in acting) and rows[first]["kind"] == "final":
                chosen = next((o.get("label") for o in d.get("options", []) if o.get("value") == d.get("choice")),
                              d.get("choice"))
                acting.append({"text": d.get("question"), "evidence": d.get("evidence"), "choice": chosen,
                               "quote": None, "step": None, "removed": 0,
                               "options": [o.get("label") for o in d.get("options", [])]})
        diff = rows[first]["difference"]
        explanation = {
            "step": rows[first]["step"], "difference": diff,
            "after": rows[last_ok]["step"] if last_ok is not None else None,
            "direction": ("more rows than the paper: a restriction may be missing, or too loose" if diff > 0 else
                          "fewer rows than the paper: a step drops more than the paper's did"),
            "acting": acting,
        }
    unplaced = [{"n": s["n"], "stage": s["stage"], "quote": s["quote"], "page": s["page"]}
                for i, s in enumerate(stated) if i not in used
                and not any(r["stated"] == s["n"] for r in rows)]
    return {"rows": rows, "first_divergence": first, "explanation": explanation, "unplaced": unplaced,
            "n_stated": sum(1 for r in rows if r["stated"] is not None)}
