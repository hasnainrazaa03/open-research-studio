"""Data repairs: each data-quality finding that has a standard fix comes with a proposed repair, decided once for the
dataset and then used by every question check and new analysis plan (Profile → Data repairs).

Repairs (one per column, or for the whole file):
  missing_codes   values that look like missing-data codes (999, -1, …) → missing          applied unless declined
  placeholders    text placeholders ('NA', 'N/A', '-', blanks) → missing                  applied unless declined
  spellings       spellings of one category that differ only in case or spacing → merged   applied unless declined
  duplicates      fully duplicated rows → dropped                                         applied unless declined
  out_of_range    a percentage outside 0–100, or a negative count → missing                applied only when approved
The first four are what plans already did by default; the last changes values that are present, so it waits for a
person to approve it.

Decisions live on the project (state["data_repairs"]): {"version": n, "decisions": {id: {"decision", "sig", "at"}}}.
"version" goes up with every decision, so a plan records the repair set it was drafted with and can say when the
decisions changed since. A decision applies to its repair as proposed at the time ("sig"): if a new data version
proposes different values for the same repair (other codes, other spellings), it is proposed again rather than
carried over silently.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone

PLACEHOLDERS = ["NA", "N/A", "na", "n/a", "null", "NULL", "None", "-", "."]  # and blanks; as the profiler reads them
PCT_NAME = re.compile(r"(pct|percent|share|rate|_prop$|proportion)", re.I)
COUNT_NAME = re.compile(r"(count|^n_|num_|number_of|enrollment|population|age$|^age|students|teachers|hours|"
                        r"spending|income|size)", re.I)
APPLY_BY_DEFAULT = {"missing_codes", "placeholders", "spellings", "duplicates"}


def _num(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else str(v)


def _finding_rows(profile: dict, column: str | None, needle: str) -> int | None:
    for w in profile.get("warnings", []):
        if w.get("column") == column and needle in w.get("message", ""):
            return w.get("n_rows_matched") or (len(w.get("rows") or []) or None)
    return None


def _visible(form: str) -> str:
    """A spelling with its spaces shown (␣) when spacing is what differs: 'Big␣␣City', '␣Rural'."""
    return form.replace(" ", "␣") if form != " ".join(form.split()) else form


def _sig(params: dict) -> str:
    return hashlib.sha256(json.dumps(params, sort_keys=True, default=str).encode()).hexdigest()[:12]


def proposals(profile: dict) -> list[dict]:
    """The repairs this data version calls for, in a stable order (whole-file first, then by column)."""
    out: list[dict] = []
    n_dup = (profile.get("overview") or {}).get("n_duplicate_rows") or 0
    if n_dup:
        out.append({"id": "duplicates", "kind": "duplicates", "column": None, "params": {"n": n_dup},
                    "label": f"Drop {n_dup:,} fully duplicated row{'s' if n_dup != 1 else ''}",
                    "why": "Identical rows usually come from a repeated export or merge and would count twice.",
                    "rows": n_dup})
    for c in profile.get("columns", []):
        name = c["name"]
        st = c.get("stats") or {}
        codes = st.get("sentinel_values") or []
        if codes:
            vals = [v["value"] for v in codes]
            shown = ", ".join(f"{_num(v['value'])} (×{v['count']:,})" for v in codes)
            out.append({"id": f"missing_codes:{name}", "kind": "missing_codes", "column": name,
                        "params": {"values": vals},
                        "label": f"Treat {shown} in {name} as missing",
                        "why": "Codes such as 999 or -1 usually mean 'unknown'; as numbers they distort means and "
                               "models. Check the codebook.", "rows": sum(int(v["count"]) for v in codes)})
        if c.get("n_blank_strings") and c.get("kind") not in {"numeric", "year"}:
            # (in a numeric column they cannot be read as numbers and become missing anyway, and the run says so)
            out.append({"id": f"placeholders:{name}", "kind": "placeholders", "column": name,
                        "params": {"values": PLACEHOLDERS, "n": int(c["n_blank_strings"])},
                        "label": f"Treat placeholder text ('NA', '-', blanks …) in {name} as missing",
                        "why": "Stored as text, they are not recognised as missing and are counted as values.",
                        "rows": int(c["n_blank_strings"])})
        variants = (c.get("categories") or {}).get("inconsistent_variants") or []
        if variants:
            ex = "; ".join(" / ".join(f"'{_visible(f)}'" for f in v["forms"][:3]) for v in variants[:3])
            out.append({"id": f"spellings:{name}", "kind": "spellings", "column": name,
                        "params": {"groups": [sorted(v["forms"]) for v in variants]},
                        "label": f"Merge spellings in {name} that differ only in case or spacing ({ex})",
                        "why": "Otherwise they are counted as different groups.",
                        "rows": _finding_rows(profile, name, "inconsistent spellings")})
        if st and st.get("max") is not None and PCT_NAME.search(name) and (st["max"] > 100 or (st.get("min") or 0) < 0):
            n_out = _finding_rows(profile, name, "outside 0–100")
            out.append({"id": f"out_of_range:{name}", "kind": "out_of_range", "column": name,
                        "params": {"low": 0, "high": 100, "n": n_out},
                        "label": f"Treat values of {name} outside 0–100 as missing",
                        "why": "A percentage or rate outside 0–100 is impossible: usually a data-entry error or an "
                               "unlisted code. This changes values that are present, so it is applied only once you "
                               "approve it.", "rows": n_out})
        elif st and st.get("n_negative") and COUNT_NAME.search(name):
            out.append({"id": f"out_of_range:{name}", "kind": "out_of_range", "column": name,
                        "params": {"low": 0, "high": None, "n": int(st["n_negative"])},
                        "label": f"Treat negative values of {name} as missing",
                        "why": "A count or amount cannot be negative: usually an error or an unlisted code. This "
                               "changes values that are present, so it is applied only once you approve it.",
                        "rows": int(st["n_negative"])})
    for p in out:
        p["sig"] = _sig(p["params"])
        p["default"] = "apply" if p["kind"] in APPLY_BY_DEFAULT else "keep"
    return out


def stored(project) -> dict:
    raw = (project.state or {}).get("data_repairs") or {}
    return {"version": int(raw.get("version") or 0), "decisions": dict(raw.get("decisions") or {})}


def repair_state(project, profile: dict | None) -> dict:
    """Every proposed repair with its status: approved | declined | proposed (not decided yet)."""
    st = stored(project)
    items = []
    for p in proposals(profile or {}):
        d = st["decisions"].get(p["id"])
        if d and d.get("sig") == p["sig"]:
            status, at, changed = d["decision"], d.get("at"), False
        else:
            status, at, changed = "proposed", None, bool(d)  # decided for other values (an earlier data version)
        applied = status == "approved" or (status == "proposed" and p["default"] == "apply")
        items.append({**p, "status": status, "decided_at": at, "changed_since_decision": changed, "applied": applied})
    return {"version": st["version"], "items": items}


def decide(project, profile: dict, repair_id: str, decision: str | None) -> dict:
    """Record a decision (approved | declined, or None to go back to the proposal). Returns the new state dict."""
    p = next((x for x in proposals(profile) if x["id"] == repair_id), None)
    if p is None:
        raise ValueError(f"There is no proposed repair '{repair_id}' for this data version.")
    if decision not in {"approved", "declined", None}:
        raise ValueError("A repair can be approved or declined.")
    st = stored(project)
    if decision is None:
        st["decisions"].pop(repair_id, None)
    else:
        st["decisions"][repair_id] = {"decision": decision, "sig": p["sig"],
                                      "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    st["version"] += 1
    return st


REPAIR_FIELDS = ("drop_duplicates", "sentinels", "placeholders", "normalize_categories", "out_of_range")


def _fields(state: dict, used: list[str]) -> dict:
    applied = [i for i in state["items"] if i["applied"] and (i["column"] is None or i["column"] in used)]
    by = {k: [i for i in applied if i["kind"] == k] for k in ("missing_codes", "placeholders", "spellings",
                                                              "out_of_range", "duplicates")}
    return {
        "drop_duplicates": bool(by["duplicates"]),
        "sentinels": {i["column"]: list(i["params"]["values"]) for i in by["missing_codes"]},
        "placeholders": sorted(i["column"] for i in by["placeholders"]),
        "normalize_categories": sorted(i["column"] for i in by["spellings"]),
        "out_of_range": {i["column"]: {"low": i["params"]["low"], "high": i["params"]["high"]}
                         for i in by["out_of_range"]},
    }


def plan_preprocessing(state: dict, used: list[str]) -> dict:
    """The repairs a plan applies to the columns it uses (and to the whole file), and a record of the set: its
    number, every relevant repair with its status, and "basis", what the dataset's decisions gave the plan. Later
    differences between the plan and its basis are the person's own edits; between its basis and what the
    decisions give now, changes to the dataset's repairs (or to its data version or columns)."""
    fields = _fields(state, used)
    return {**fields,
            "repairs": {"version": state["version"], "basis": fields,
                        "items": [{"id": i["id"], "label": i["label"], "status": i["status"], "applied": i["applied"],
                                   "kind": i["kind"], "column": i["column"]}
                                  for i in state["items"] if i["column"] is None or i["column"] in used]}}


def applied_items(pre: dict) -> list[dict]:
    """The repairs a plan's preparation actually applies (its own fields, after any edit), with their labels."""
    record = {i["id"]: i for i in (pre.get("repairs") or {}).get("items", [])}
    ids = (["duplicates"] if pre.get("drop_duplicates") else []) \
        + [f"missing_codes:{c}" for c in (pre.get("sentinels") or {})] \
        + [f"placeholders:{c}" for c in (pre.get("placeholders") or [])] \
        + [f"spellings:{c}" for c in (pre.get("normalize_categories") or [])] \
        + [f"out_of_range:{c}" for c in (pre.get("out_of_range") or {})]
    return [{"id": i, "label": record.get(i, {}).get("label", i), "status": record.get(i, {}).get("status", "plan")}
            for i in ids]


def resync(pre: dict, state: dict, old_used: list[str], new_used: list[str]) -> dict:
    """A plan whose columns changed: keep its preparation for the columns it still uses (with any edits), take the
    dataset's current repairs for columns it now uses, and drop those for columns it no longer uses."""
    cur = plan_preprocessing(state, new_used)
    added = set(new_used) - set(old_used)
    out = dict(pre)
    out["drop_duplicates"] = pre.get("drop_duplicates", cur["drop_duplicates"])
    for f in ("sentinels", "out_of_range"):
        keep = {c: v for c, v in (pre.get(f) or {}).items() if c in new_used}
        out[f] = {**keep, **{c: v for c, v in cur[f].items() if c in added}}
    for f in ("placeholders", "normalize_categories"):
        out[f] = sorted({c for c in (pre.get(f) or []) if c in new_used} | {c for c in cur[f] if c in added})
    out["repairs"] = dict(cur["repairs"])
    # The basis follows the dataset for the added columns and keeps the old basis for the others.
    old_basis = (pre.get("repairs") or {}).get("basis")
    if old_basis:
        b = dict(cur["repairs"]["basis"])
        for f in ("sentinels", "out_of_range"):
            b[f] = {**{c: v for c, v in (old_basis.get(f) or {}).items() if c in new_used},
                    **{c: v for c, v in cur["repairs"]["basis"][f].items() if c in added}}
        for f in ("placeholders", "normalize_categories"):
            b[f] = sorted({c for c in (old_basis.get(f) or []) if c in new_used}
                          | {c for c in cur["repairs"]["basis"][f] if c in added})
        b["drop_duplicates"] = old_basis.get("drop_duplicates", b["drop_duplicates"])
        out["repairs"]["basis"] = b
    return out



def differences(pre: dict, current: dict) -> list[str]:
    """How two sets of repair fields differ, in plain words."""
    out = []
    labels = {"drop_duplicates": "dropping duplicate rows", "sentinels": "missing-data codes",
              "placeholders": "placeholder text", "normalize_categories": "merged spellings",
              "out_of_range": "out-of-range values"}
    for f in REPAIR_FIELDS:
        a, b = pre.get(f), current.get(f)
        if f == "drop_duplicates":
            a, b = bool(a), bool(b)
        elif isinstance(b, list):
            a, b = sorted(a or []), sorted(b)
        else:
            a, b = a or {}, b or {}
        if a != b:
            out.append(labels[f])
    return out
