"""Sample-flow ledger: the paper's stated sample sizes beside a reproduction run's row counts after every step of
building the analytic sample, with the first step where they diverge and the decisions acting on it.

Replication guides ask people to trace this by hand ("the public extract contains 2,600 respondents … leaves 1,633
… the final analytic sample includes 1,500"). Here the run already logs its row count after each step (load, each
filter in order, dropping incomplete rows, dropping values a log cannot take, the analytic sample), and the paper's
sentences that state a count are read from its text.

Reading counts from prose is error-prone, so it is done conservatively and shown with its evidence: in each sentence
the count nearest the words that say what it is ("leaves 1,633", "1,251 remained", "the final sample includes
1,500") is taken, not subgroup counts in parentheses ("n = 785 with …"), percentages or counts of something else
("in 12 counties" is never the sample). Every stated count is shown with its quote; a count that cannot be tied to a
step is listed, not dropped, and one that looks like a restriction the plan lacks is named in the explanation.
"""
from __future__ import annotations

import re

UNITS = (r"respondents|observations|obs|participants|individuals|households|students|adults|children|people|persons|"
         r"cases|rows|firms|schools|districts|subjects|patients|women|men|workers|employees|records|units|countries|"
         r"counties|villages|youths|families|pupils|teachers|mothers|users")
NUM = r"(\d{1,3}(?:[,   ]\d{3})+|\d{2,7})"
N_UNIT = re.compile(r"(?<![\d.,])" + NUM + r"\s+((?:[A-Za-z\-]+\s+){0,3}?)(" + UNITS + r")\b", re.I)
N_EQ = re.compile(r"\b[Nn]\s*=\s*" + NUM + r"\b")
FINAL = re.compile(r"final (analytic |analysis |estimation )?sample|analytic sample|analysis sample|estimation sample|"
                   r"sample (used|for (the )?analysis)", re.I)
FORWARD = re.compile(r"\b(leaves|leaving|left with|resulting in|results in|reduc(es|ed|ing) (the sample )?to|"
                     r"yield(s|ing|ed)?)\b", re.I)
BACKWARD = re.compile(r"\b(remain(s|ing|ed)?|were left|was left|are left)\b", re.I)
FINAL_VERB = re.compile(r"\b(includes|included|comprises|comprised|covers|covered|contains|contained|consists of|"
                        r"consisted of|of|is|was|has|had|totals?)\b|=", re.I)
INITIAL = re.compile(r"\b(contains|extract|full (data|sample)|original (data|sample)|initial (data|sample)|"
                     r"raw data|public[- ]use|downloaded|survey (includes|covers)|dataset (has|includes|contains)|"
                     r"collected|a total of|in total|available|sampled|surveyed|interviewed|recruited|enrolled)\b",
                     re.I)
BARE_BEFORE = re.compile(r"(?<![\d.,])" + NUM + r"\s+(?:\w+\s+){0,1}?(remain|remained|remaining|were left)\b", re.I)
# "…, 1,425 form the final sample", "1,500 enter the analysis"
BARE_FINAL = re.compile(r"(?<![\d.,])" + NUM + r"\s+(?:\w+\s+){0,1}?(form|forms|formed|constitute|constitutes|"
                        r"constituted|make up|makes up|made up|comprise|comprises|enter|enters|entered|"
                        r"are retained|were retained|are kept|were kept)\b", re.I)
BARE_AFTER = re.compile(r"\b(leaves|leaving|left with|resulting in|reduced to)\s+(?:\w+\s+){0,2}?" + NUM + r"(?![\d.,]*\s*%)", re.I)
REMOVAL = re.compile(r"\b(exclud\w*|drop\w*|remov\w*|delet\w*|omit\w*|discard\w*)\b", re.I)
MISSING = re.compile(r"\bmissing|incomplete|complete case|listwise", re.I)
PERCENT = re.compile(r"\b(percent|per cent)\b|%", re.I)


def _n(text: str) -> int:
    return int(re.sub(r"[,   ]", "", text))


def _candidates(text: str) -> list[dict]:
    """Counts in a sentence with their positions, leaving out percentages and counts inside parentheses when the
    sentence also has a count outside them (subgroups: "1,425 respondents (n = 785 with …)")."""
    out = []
    for m in N_UNIT.finditer(text):
        if PERCENT.search(m.group(2) or ""):
            continue
        out.append({"n": _n(m.group(1)), "start": m.start(), "end": m.end(), "unit": m.group(3).lower()})
    for m in N_EQ.finditer(text):
        out.append({"n": _n(m.group(1)), "start": m.start(), "end": m.end(), "unit": "n"})
    # A bare count right before "remain" or right after "leaves" ("1,633 remain", "leaving 1,500") is a count too.
    for m in BARE_BEFORE.finditer(text):
        out.append({"n": _n(m.group(1)), "start": m.start(1), "end": m.end(1), "unit": "implied"})
    for m in BARE_AFTER.finditer(text):
        out.append({"n": _n(m.group(2)), "start": m.start(2), "end": m.end(2), "unit": "implied"})
    for m in BARE_FINAL.finditer(text):
        out.append({"n": _n(m.group(1)), "start": m.start(1), "end": m.end(1), "unit": "implied"})
    seen_at: set[int] = set()
    out = [c for c in sorted(out, key=lambda c: c["start"]) if not (c["start"] in seen_at or seen_at.add(c["start"]))]
    depth, inside = 0, []
    for ch in text:
        depth += ch == "("
        inside.append(depth > 0)
        depth -= ch == ")" and depth > 0
    outer = [c for c in out if not inside[c["start"]]]
    return sorted(outer or out, key=lambda c: c["start"])


def _nearest(cands: list[dict], pos: int, forward: bool) -> dict | None:
    pool = [c for c in cands if (c["start"] >= pos if forward else c["end"] <= pos)]
    if not pool:
        return None
    return min(pool, key=lambda c: (c["start"] - pos) if forward else (pos - c["end"]))


def stated_sizes(document: dict | None) -> list[dict]:
    """Sentences of the paper that state a sample size, each with its count and what kind of count it is:
    initial (the data as obtained), after (left after a restriction), final (the analytic sample), removed (a number
    of rows dropped) or mention."""
    out: list[dict] = []
    seen: set[tuple[int, str]] = set()
    for s in (document or {}).get("sentences", []):
        text = s.get("text") or ""
        cands = _candidates(text)
        if not cands:
            continue
        pick, stage = None, "mention"
        mb, mf = BACKWARD.search(text), FORWARD.search(text)
        if mb or mf:
            stage = "after"
            pick = (_nearest(cands, mb.start(), forward=False) if mb else None) or \
                   (_nearest(cands, mf.end(), forward=True) if mf else None)
        if pick is None and FINAL.search(text):
            stage = "final"
            m = FINAL.search(text)
            verb = FINAL_VERB.search(text, m.end())
            pick = _nearest(cands, verb.end() if verb else m.end(), forward=True) or _nearest(cands, m.start(), False)
        if pick is None and REMOVAL.search(text):
            stage, pick = "removed", cands[0]
        if pick is None:
            mi = INITIAL.search(text)
            # The count nearest the words that say what it is ("collected a total of 2,400 respondents"), not the
            # first number in the sentence ("From 1,204 villages, …").
            stage, pick = ("initial", _nearest(cands, mi.end(), True) or _nearest(cands, mi.start(), False)
                           or cands[0]) if mi else ("mention", cands[0])
        if pick["n"] < 10 or (pick["n"], stage) in seen:
            continue
        seen.add((pick["n"], stage))
        out.append({"n": pick["n"], "stage": stage, "quote": text, "page": s.get("page"),
                    "missing": bool(MISSING.search(text)), "words": set(re.findall(r"[a-z]+|\d+", text.lower()))})
    return out


def _value_words(v) -> list[str]:
    vals = v if isinstance(v, list) else [v]
    return [str(int(x)) if isinstance(x, (int, float)) and float(x).is_integer() else str(x).lower()
            for x in vals if x is not None]


def _filter_words(f: dict) -> set[str]:
    """The words a sentence about this filter would use: its values, and its column's words with their plurals
    ("student" also as "students")."""
    words = set(re.findall(r"[a-z]{3,}", str(f.get("column", "")).lower()))
    plurals = {w + "s" for w in words} | {w[:-1] + "ies" for w in words if w.endswith("y")}
    return set(_value_words(f.get("value"))) | words | plurals


def _filter_label(f: dict) -> tuple[str, bool]:
    """The step's label from the filter as it is now, and whether it was edited since it was drafted (its
    description no longer names its values)."""
    desc = f.get("description") or ""
    vals = _value_words(f.get("value"))
    edited = bool(vals) and not all(re.search(r"(?<![\d.])" + re.escape(v) + r"(?![\d.])", desc.lower()) for v in vals)
    if desc and not edited:
        return desc, False
    v, op = f.get("value"), f.get("op")
    if op == "between" and isinstance(v, list) and len(v) == 2:
        return f"Keep rows with {f.get('column')} between {v[0]} and {v[1]}", edited
    return f"Keep rows with {f.get('column')} {op} {v}", edited


def _choice_label(d: dict) -> str | None:
    return next((o.get("label") for o in d.get("options", []) if o.get("value") == d.get("choice")), d.get("choice"))


def sample_flow(plan: dict, outputs: dict | None, document: dict | None) -> dict | None:
    """The ledger for one reproduction run, or None when the run logged no steps."""
    steps = list((outputs or {}).get("steps") or [])
    if not steps:
        return None
    sample = plan.get("sample") or {}
    stated = stated_sizes(document)
    filters = list(sample.get("filters", []))
    transforms = sample.get("transforms", [])
    decisions = {d.get("id"): d for d in sample.get("decisions", [])}
    used: set[int] = set()

    def take(pred, score=lambda s: 0) -> dict | None:
        pool = [(i, st) for i, st in enumerate(stated) if i not in used and pred(st)]
        if not pool:
            return None
        i, st = max(pool, key=lambda x: (score(x[1]), -x[0]))
        used.add(i)
        return st

    rows = []
    filter_i = 0
    for k, step in enumerate(steps):
        label = step.get("step") or ""
        row = {"step": label, "rows": step.get("rows"), "stated": None, "source": None, "status": "none",
               "difference": None, "kind": "other", "decision": None}
        st = None
        if k == 0 and label == "Loaded data":
            row["kind"] = "load"
            st = take(lambda s: s["stage"] == "initial")
        elif label.startswith("Dropped rows with missing values"):
            dn = sample.get("dropna") or {}
            row["kind"], row["decision"] = "dropna", {"text": dn.get("description"), "evidence": dn.get("evidence"),
                                                     "quote": ((dn.get("sources") or [{}])[0] or {}).get("quote")}
            st = take(lambda s: s["stage"] == "after" and s["missing"])
        elif label.startswith("Kept rows with") and "required for log" in label:
            col = label[len("Kept rows with "):].split(" > 0")[0]
            d = decisions.get(f"zero_{col}") or {}
            row["kind"], row["decision"] = "transform", {
                "text": d.get("question") or label, "evidence": d.get("evidence"), "choice": _choice_label(d),
                "quote": None, "options": [o.get("label") for o in d.get("options", [])]}
        elif label == "Analytic sample":
            row["kind"] = "final"
            st = take(lambda s: s["stage"] == "final")
        elif filter_i < len(filters):
            # Filters are logged in plan order, right after loading: matched by position, not by their description
            # (which an edit may leave stale, and which two added filters can share).
            f = filters[filter_i]
            filter_i += 1
            text, edited = _filter_label(f)
            row["step"] = text
            row["kind"], row["decision"] = "filter", {
                "text": text, "evidence": "edited in the plan" if edited else f.get("evidence"),
                "quote": None if edited else ((f.get("sources") or [{}])[0] or {}).get("quote")}
            fw = _filter_words(f)
            st = take(lambda s: s["stage"] == "after" and bool(fw & s["words"]), score=lambda s: len(fw & s["words"]))
        if st is not None:
            row["stated"], row["source"] = st["n"], {"quote": st["quote"], "page": st["page"]}
        rows.append(row)

    final = next((r for r in rows if r["kind"] == "final"), None)
    tables = [c for c in plan.get("comparisons", []) if c.get("kind") == "n" and c.get("reported") is not None]
    if final is not None and final["stated"] is None and tables:
        try:  # the table's "Observations" row is a statement of the analytic sample too
            src = tables[0].get("source") or {}
            final["stated"] = int(float(tables[0]["reported"]))
            col = src.get("col")
            final["source"] = {"quote": f"{src.get('row') or 'Observations'} row of {src.get('label') or 'the table'}"
                                        + (f", column {col + 1}" if isinstance(col, int) else ""),
                               "page": src.get("page"), "table": True}
        except (TypeError, ValueError):
            pass
    table_n = None
    if tables:
        try:
            table_n = int(float(tables[0]["reported"]))
        except (TypeError, ValueError):
            table_n = None
    if final is not None and final["stated"] is not None and not (final["source"] or {}).get("table"):
        earlier = [r["stated"] for r in rows if r is not final and r["stated"] is not None and r["kind"] != "load"]
        quote_nums = {_n(x) for x in re.findall(NUM, (final["source"] or {}).get("quote") or "")}
        impossible = any(final["stated"] > e for e in earlier)
        if table_n is not None and table_n != final["stated"] and (table_n in quote_nums or impossible):
            # The text's count disagrees with the table's Observations row, which the same sentence also states (or
            # the text's count is larger than a count stated for an earlier step, which cannot be): use the table's.
            src = tables[0].get("source") or {}
            said = final["stated"]
            final["stated"] = table_n
            final["source"] = {"quote": f"{src.get('row') or 'Observations'} row of {src.get('label') or 'the table'} "
                                        f"(the text's {said:,} " + ("is larger than an earlier stated count"
                                                                    if impossible else "disagrees with the table")
                                        + ", so the table's count is used)",
                               "page": src.get("page"), "table": True}
        elif impossible:
            final["stated"], final["source"] = None, None  # it cannot be the analytic sample: not compared
    for r in rows:
        if r["stated"] is not None and r["rows"] is not None:
            r["difference"] = r["rows"] - r["stated"]
            r["status"] = "match" if r["difference"] == 0 else "mismatch"

    unplaced = [s for i, s in enumerate(stated) if i not in used and not any(r["stated"] == s["n"] for r in rows)]
    first = next((i for i, r in enumerate(rows) if r["status"] == "mismatch"), None)
    explanation = None
    if first is not None:
        diff = rows[first]["difference"]
        if rows[first]["kind"] == "load":
            explanation = {"step": rows[first]["step"], "difference": diff, "after": None, "acting": [], "load": True,
                           "direction": "a different number of rows in its data file than the paper's source data "
                                        "(check that this is the same file, wave or extract the paper used)",
                           "missing_restrictions": []}
        else:
            last_ok = max((i for i, r in enumerate(rows[:first]) if r["status"] == "match"), default=None)
            acting = []
            for i in range(last_ok + 1 if last_ok is not None else 0, first + 1):
                r = rows[i]
                if r["decision"]:
                    acting.append(r["decision"] | {"step": r["step"],
                                                   "removed": rows[i - 1]["rows"] - r["rows"] if i > 0 else None})
            for t in transforms:  # choices that change no row count of their own in the same stretch
                d = decisions.get(f"zero_{t.get('column')}")
                if d and not any(a.get("text") == d.get("question") for a in acting) and rows[first]["kind"] == "final":
                    acting.append({"text": d.get("question"), "evidence": d.get("evidence"), "choice": _choice_label(d),
                                   "quote": None, "step": None, "removed": 0,
                                   "options": [o.get("label") for o in d.get("options", [])]})
            explanation = {
                "step": rows[first]["step"], "difference": diff,
                "after": rows[last_ok]["step"] if last_ok is not None else None,
                "direction": ("more rows than the paper: a restriction may be missing, or too loose" if diff > 0 else
                              "fewer rows than the paper: a step drops more than the paper's did"),
                "acting": acting,
                # Restrictions the paper states that no step of the plan matched: perhaps missing from the plan.
                "missing_restrictions": list({s["quote"]: {"n": s["n"], "quote": s["quote"], "page": s["page"],
                                                           "stage": s["stage"]}
                                              for s in unplaced if s["stage"] in {"after", "removed"}}.values())
                if diff > 0 else [],
            }
    return {"rows": rows, "first_divergence": first, "explanation": explanation,
            "unplaced": [{"n": s["n"], "stage": s["stage"], "quote": s["quote"], "page": s["page"]} for s in unplaced],
            "n_stated": sum(1 for r in rows if r["stated"] is not None)}


def paper_of(db, run) -> dict | None:
    """The paper file a reproduction run was compared with, and whether the project still uses it."""
    from ..common import latest_artifact

    if run.kind != "reproduction":
        return None
    mat = ((run.plan_snapshot or {}).get("materials") or {}).get("paper") or {}
    fid = mat.get("file_id") or next((i.get("file_id") for i in run.inputs or [] if i.get("role") == "paper"), None)
    if not fid:
        return None
    doc = latest_artifact(db, run.project_id, "paper_document")
    cur = (doc.data if doc else {}) or {}
    return {"file_id": fid, "name": mat.get("name"), "current": cur.get("file_id") == fid,
            "current_name": cur.get("file_name")}


def ledger_for(db, run) -> dict | None:
    """The stored ledger, or one computed now for a run made before ledgers existed, but only against the paper the
    run was made with (a different paper uploaded since would compare it with counts it never had)."""
    from ..common import latest_artifact

    cmp = run.comparison or {}
    if "sample_flow" in cmp or run.kind != "reproduction" or run.code_origin == "uploaded":
        return cmp.get("sample_flow")
    doc = latest_artifact(db, run.project_id, "paper_document")
    if doc is None:
        return None
    paper_in_run = next((i.get("file_id") for i in run.inputs or [] if i.get("role") == "paper"), None)
    if paper_in_run and doc.data.get("file_id") and paper_in_run != doc.data.get("file_id"):
        return None
    return sample_flow(run.plan_snapshot or {}, run.outputs, doc.data)
