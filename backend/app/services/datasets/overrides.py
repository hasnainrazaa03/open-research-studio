"""Column-type corrections made by the user.

The profiler infers a type for every column (numeric, categorical, ...). Inference is a guess: a 1-5 rating
looks numeric, a numeric region code looks numeric, a year stored as text looks categorical. The user can
correct a column's type; corrections are stored on the project (``state["column_overrides"]``) and applied
on top of the stored profile, so the original inference is never lost and every consumer (question checks,
plan options, validation and code generation) sees the same corrected profile.
"""
from __future__ import annotations

import re

import copy

KINDS = {
    "numeric": "Numbers",
    "categorical": "Categories",
    "binary": "Two values (yes/no, 0/1)",
    "identifier": "Identifier (unique codes)",
    "datetime": "Dates",
    "year": "Year",
    "text": "Free text",
}


def column_overrides(project) -> dict[str, str]:
    raw = (project.state or {}).get("column_overrides") or {}
    return {str(k): str(v) for k, v in raw.items() if v in KINDS}


def override_notes(project) -> dict[str, str]:
    """Type changes the app made itself (an extension keeping its reproduction's estimator), with why; a change the
    researcher makes to that column replaces the note."""
    return dict((project.state or {}).get("column_override_notes") or {})


def check_override(profile: dict, column: str, kind: str | None) -> str | None:
    """Return an error message, or None if the override is acceptable."""
    col = next((c for c in profile.get("columns", []) if c["name"] == column), None)
    if col is None:
        return f"There is no column named '{column}' in this dataset."
    if kind is None:
        return None
    if kind not in KINDS:
        return f"Unknown type '{kind}'. Choose one of: {', '.join(KINDS)}."
    if kind == "binary" and col.get("n_unique", 0) > 2:
        return (f"'{column}' has {col['n_unique']} distinct values, so it cannot be treated as a two-value "
                f"column. Use 'categorical' instead.")
    if kind == "numeric" and col.get("kind") not in {"numeric", "year", "binary"}:
        share = (col.get("notes") or {}).get("numeric_share")
        examples = [str(e) for e in col.get("examples", [])]
        if share is None:  # profiles made before the share was recorded: judge from the examples
            share = sum(1 for e in examples if _reads_as_number(e)) / len(examples) if examples else 1.0
        if share < 0.5:
            bad = next((e for e in examples if not _reads_as_number(e)), None)
            return (f"Only {share:.0%} of the values in '{column}' can be read as numbers"
                    + (f" (for example '{bad}')" if bad else "") + ", so it cannot be treated as numeric: the "
                    "other values would all become missing. Fix the values in the file, or keep it as "
                    f"{col.get('kind', 'it is')}.")
    return None


def _reads_as_number(text: str) -> bool:
    try:
        float(re.sub(r"[,$%\s]", "", text))
        return True
    except ValueError:
        return False


def _roles(col: dict, kind: str, original_roles: list[str]) -> list[str]:
    roles: list[str] = []
    if kind == "identifier":
        roles.append("identifier")
    if kind in {"datetime", "year"}:
        roles.append("time")
    if kind in {"categorical", "binary"} and 2 <= col.get("n_unique", 0) <= 30:
        roles.append("group")
    if kind in {"numeric", "binary"} and "possible_target" in original_roles:
        roles.append("possible_target")
    return roles


def effective_profile(profile: dict | None, overrides: dict[str, str], notes: dict[str, str] | None = None) -> dict | None:
    """The stored profile with the user's type corrections applied (a copy; the stored one is untouched). ``notes``
    marks the changes the app made itself (``kind_note``: why)."""
    if profile is None or not overrides:
        return profile
    out = copy.deepcopy(profile)
    ignored = []
    names = {c["name"] for c in out.get("columns", [])}
    for name, kind in overrides.items():
        if name not in names:
            ignored.append({"column": name, "kind": kind, "reason": "This column is not in the current data file."})
    for col in out.get("columns", []):
        kind = overrides.get(col["name"])
        if not kind or kind == col.get("kind"):
            continue
        problem = check_override(profile, col["name"], kind)
        if problem:  # a correction made on an earlier data version that no longer fits this one
            ignored.append({"column": col["name"], "kind": kind, "reason": problem})
            continue
        col["kind_inferred"] = col["kind"]
        col["kind"] = kind
        col["kind_source"] = "user"
        if (notes or {}).get(col["name"]):
            col["kind_note"] = notes[col["name"]]
        col["roles"] = _roles(col, kind, col.get("roles") or [])
    kinds: dict[str, int] = {}
    for col in out.get("columns", []):
        kinds[col["kind"]] = kinds.get(col["kind"], 0) + 1
    if "overview" in out:
        out["overview"]["kinds"] = dict(sorted(kinds.items()))
    out["column_overrides"] = dict(overrides)
    out["ignored_overrides"] = ignored
    return out
