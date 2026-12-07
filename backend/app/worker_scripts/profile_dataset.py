"""Profile a tabular dataset. Runs inside the sandbox; never modifies the input file.

Writes outputs/result.json with: overview, columns, warnings, preview rows, correlations.
"""
from __future__ import annotations

import re
import sys

sys.path.insert(0, "code")

from _common import environment, fail, read_args, read_table, write_json  # noqa: E402

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

ID_NAME = re.compile(r"(^id$|_id$|^id_|identifier|uuid|^key$|_key$|code$|^fips|^geoid|number$|_no$)", re.I)
DATE_NAME = re.compile(r"(date|time|timestamp|_at$|^dt_|month|day|period|week)", re.I)
YEAR_NAME = re.compile(r"(^year$|_year$|^year_|^yr$|fiscal_year|school_year|^yyyy$)", re.I)
TARGET_NAME = re.compile(r"(outcome|target|label|result|^y$|status|rate$|_rate|score|employed|grad|passed|"
                         r"success|default|churn|income|wage|earnings|price|cost)", re.I)
PCT_NAME = re.compile(r"(pct|percent|share|rate|_prop$|proportion)", re.I)
COUNT_NAME = re.compile(r"(count|^n_|num_|number_of|enrollment|population|age$|^age|students|teachers|hours|"
                        r"spending|income|size)", re.I)
BOOL_STRINGS = {"yes", "no", "true", "false", "y", "n", "t", "f", "0", "1"}
SENTINELS = {-999, -99, -9, -1, 99, 999, 9999, 99999, -9999}
# Negative values surveys use for "refused", "don't know", "not asked"...: several can appear in one column.
NEGATIVE_CODES = {-1, -2, -3, -4, -5, -6, -7, -8, -9, -77, -88, -97, -98, -99, -777, -888, -999, -9999}
SIGNED_NAME = re.compile(r"change|diff|delta|growth|net_|_net|balance|temp|lat|lon|score_z|z_score|_z$|gap|margin",
                         re.I)
PLACEHOLDERS = {"", "NA", "N/A", "na", "n/a", "null", "NULL", "None", "-", "."}


def _numeric_from_text(s: pd.Series) -> tuple[pd.Series, float]:
    cleaned = s.astype(str).str.strip().str.replace(r"[,$%\s]", "", regex=True)
    num = pd.to_numeric(cleaned, errors="coerce")
    nn = s.notna().sum()
    return num, (num.notna().sum() / nn) if nn else 0.0


def _date_from_text(s: pd.Series) -> tuple[pd.Series, float]:
    sample = s.dropna().astype(str)
    if sample.empty or not sample.str.contains(r"\d", regex=True).mean() > 0.9:
        return s, 0.0
    if sample.str.len().median() < 6:
        return s, 0.0
    parsed = pd.to_datetime(s.where(s.notna(), None), errors="coerce", format="mixed")
    return parsed, parsed.notna().sum() / max(1, s.notna().sum())


def infer_kind(name: str, s: pd.Series) -> tuple[str, dict]:
    notes: dict = {}
    nn = s.dropna()
    n_unique = nn.nunique()
    n = len(nn)
    if n == 0:
        return "empty", notes
    if pd.api.types.is_bool_dtype(s):
        return "binary", notes
    if pd.api.types.is_datetime64_any_dtype(s):
        return "datetime", notes
    if pd.api.types.is_numeric_dtype(s):
        is_int = bool(np.all(np.mod(nn.astype(float), 1) == 0))
        if YEAR_NAME.search(name) and is_int and nn.between(1800, 2100).all():
            return "year", notes
        if n_unique == 2:
            return "binary", notes
        if is_int and ID_NAME.search(name) and n_unique / n > 0.5:
            return "identifier", notes
        if is_int and n_unique <= 12 and n > 50 and not COUNT_NAME.search(name):
            notes["low_cardinality_numeric"] = True
        return "numeric", notes
    # object / string columns
    lowered = nn.astype(str).str.strip().str.lower()
    if n_unique <= 2 and set(lowered.unique()) <= BOOL_STRINGS:
        return "binary", notes
    real = nn[~nn.astype(str).str.strip().isin(PLACEHOLDERS)]  # "-" or "NA" says nothing about the type
    num, rate = _numeric_from_text(real) if len(real) else (nn, 0.0)
    notes["numeric_share"] = round(float(rate), 3)  # lets a "treat as numeric" correction be checked later
    if rate >= 0.95 and real.nunique() > 2:
        notes["numbers_stored_as_text"] = True
        notes["non_numeric_examples"] = real[num.isna()].astype(str).unique()[:5].tolist()
        return "numeric", notes
    if DATE_NAME.search(name) or nn.astype(str).str.match(r"^\d{4}-\d{1,2}(-\d{1,2})?").mean() > 0.8:
        parsed, drate = _date_from_text(nn)
        if drate >= 0.9:
            notes["parsed_as_date"] = True
            notes["date_parse_failures"] = int(n - parsed.notna().sum())
            return "datetime", notes
    avg_len = lowered.str.len().mean()
    code_like = nn.astype(str).str.fullmatch(r"[A-Za-z]{0,4}[-_]?\d{2,}").mean() > 0.9
    if ID_NAME.search(name) and (n_unique / n > 0.5 or (code_like and n_unique > 20)):
        return "identifier", notes
    if n_unique / n > 0.95 and n > 50 and avg_len < 40:
        return "identifier", notes
    if avg_len > 40 and n_unique / n > 0.5:
        return "text", notes
    return "categorical", notes


def _is_text(s: pd.Series) -> bool:
    """Text column, whatever pandas calls it (object in pandas 2, the str dtype in pandas 3)."""
    return s.dtype == object or pd.api.types.is_string_dtype(s.dtype)


def numeric_series(s: pd.Series, notes: dict) -> pd.Series:
    if notes.get("numbers_stored_as_text"):
        return _numeric_from_text(s)[0]
    return pd.to_numeric(s, errors="coerce")


def profile_numeric(name: str, x: pd.Series) -> dict:
    """Statistics of a numeric column. Values that look like missing-data codes (999, -1, ...) are detected first
    and excluded from the statistics, so a mean or maximum is not computed from codes."""
    first = _numeric_stats(x.dropna().astype(float), signed=bool(SIGNED_NAME.search(name)))
    hits = first.get("sentinel_values") or []
    if not hits:
        return first
    codes = [h["value"] for h in hits]
    clean = x.dropna().astype(float)
    st = _numeric_stats(clean[~clean.isin(codes)], detect=False)
    if not st:
        return first
    st["sentinel_values"] = hits
    st["codes_excluded"] = codes
    st["n_coded"] = int(sum(h["count"] for h in hits))
    return st


def _numeric_stats(x: pd.Series, detect: bool = True, signed: bool = False) -> dict:
    if x.empty:
        return {}
    q = x.quantile([0.0, 0.005, 0.05, 0.25, 0.5, 0.75, 0.95, 0.995, 1.0]).tolist()
    iqr = q[5] - q[3]
    lo, hi = q[3] - 3 * iqr, q[5] + 3 * iqr
    outliers = x[(x < lo) | (x > hi)] if iqr > 0 else x.iloc[0:0]
    rng_lo, rng_hi = (q[1], q[7]) if len(outliers) else (q[0], q[8])
    if rng_hi <= rng_lo:
        rng_lo, rng_hi = q[0], q[8] if q[8] > q[0] else q[0] + 1
    counts, edges = np.histogram(x.clip(rng_lo, rng_hi), bins=24 if x.nunique() > 24 else max(1, x.nunique()),
                                 range=(rng_lo, rng_hi))
    vc = x.value_counts()
    # Negative codes (-1 refused, -9 not asked ...) are codes together when every negative value in the column is
    # one of a few such codes and everything else is non-negative. Columns whose name says they can be negative
    # (changes, differences, temperatures) keep their negative values.
    negs = [float(v) for v in vc.index if v < 0]
    neg_codes = (not signed and 0 < len(negs) <= 4 and all(v in NEGATIVE_CODES for v in negs)
                 and float((x >= 0).mean()) >= 0.5)

    def _is_code(v: float, c: int) -> bool:
        if v < 0:
            return neg_codes and c >= 3
        if v not in SENTINELS or c < 3:
            return False
        return v > hi or v < lo  # 99, 999, 9999 ... far outside the bulk of the data
    sentinel_hits = [{"value": float(v), "count": int(c)} for v, c in vc.items() if _is_code(float(v), int(c))] \
        if detect else []
    return {
        "mean": x.mean(), "std": x.std(), "min": q[0], "p5": q[2], "q1": q[3], "median": q[4], "q3": q[5],
        "p95": q[6], "max": q[8], "skew": float(x.skew()) if len(x) > 2 else None,
        "n_zero": int((x == 0).sum()), "n_negative": int((x < 0).sum()),
        "is_integer": bool(np.all(np.mod(x, 1) == 0)),
        "outliers": {"rule": "beyond 3×IQR from the quartiles", "count": int(len(outliers)),
                     "low_fence": lo if iqr > 0 else None, "high_fence": hi if iqr > 0 else None,
                     "examples": sorted(outliers.unique().tolist())[:8]},
        "histogram": {"counts": counts.tolist(), "edges": edges.tolist(),
                      "clipped_to_percentiles": bool(len(outliers))},
        "sentinel_values": sentinel_hits,
    }


def profile_categorical(s: pd.Series) -> dict:
    nn = s.dropna().astype(str)
    vc = nn.value_counts()
    top = [{"value": v, "count": int(c)} for v, c in vc.head(12).items()]
    other = int(vc.iloc[12:].sum()) if len(vc) > 12 else 0
    norm = nn.str.strip().str.lower().str.replace(r"\s+", " ", regex=True)
    variants = []
    for key, grp in nn.groupby(norm):
        forms = grp.unique().tolist()
        if len(forms) > 1:
            variants.append({"normalized": key, "forms": forms[:6], "count": int(len(grp))})
    return {"top_values": top, "other_count": other, "n_categories": int(len(vc)),
            "inconsistent_variants": variants[:10], "rare_categories": int((vc < 5).sum())}


def main() -> None:
    args = read_args()
    path = args.get("path")
    if not path:
        fail("No input file was provided.")
    df, read_info = read_table(path, args.get("max_rows", 1_000_000), args.get("max_cols", 300), args.get("sheet"))
    n_rows, n_cols = df.shape
    if n_rows == 0:
        fail("The file has column names but no data rows.",
             "Add the data rows to the file (or export it again from its source) and upload it again.", "no_rows")
    warnings: list[dict] = []
    # Infinite values ("Inf" from R, "inf" from Python) cannot be summarised or modelled: they are missing here.
    infinite: dict[str, pd.Series] = {}
    for name in df.columns:
        if pd.api.types.is_float_dtype(df[name]):
            mask = pd.Series(np.isinf(df[name].to_numpy()), index=df.index)
            if mask.any():
                infinite[name] = mask
                df[name] = df[name].where(~mask)

    def warn(severity: str, message: str, why: str, suggestion: str = "", column: str | None = None,
             mask: pd.Series | None = None) -> None:
        w = {"severity": severity, "message": message, "why": why, "suggestion": suggestion, "column": column}
        if mask is not None:
            w["_mask"] = mask  # replaced by the matching rows (first 20) before writing
        warnings.append(w)

    for w in read_info.get("warnings", []):
        warn("warning", w, "Reading problems can silently change the data you analyse.", "Inspect the raw data.")

    columns = []
    kinds: dict[str, str] = {}
    numeric_cols = []
    for name in df.columns:
        s = df[name]
        kind, notes = infer_kind(name, s)
        kinds[name] = kind
        n_missing = int(s.isna().sum())
        if _is_text(s):
            blank = s.astype(str).str.strip().isin(PLACEHOLDERS)
            blank &= s.notna()
            n_blank = int(blank.sum())
        else:
            n_blank = 0
        xnum = numeric_series(s, notes) if kind in {"numeric", "year", "binary"} else None
        xreal = xnum  # numbers without the missing-data codes (set below once codes are known)
        col = {
            "name": name, "kind": kind, "dtype": str(s.dtype), "n_missing": n_missing,
            "pct_missing": round(100 * n_missing / n_rows, 2) if n_rows else 0.0,
            "n_blank_strings": n_blank, "n_unique": int(s.nunique(dropna=True)),
            "examples": s.dropna().astype(str).unique()[:5].tolist(), "notes": notes, "roles": [],
        }
        if kind in {"numeric", "year", "binary"} and (pd.api.types.is_numeric_dtype(s) or
                                                     notes.get("numbers_stored_as_text")):
            x = xnum
            col["stats"] = profile_numeric(name, x)
            if col["stats"].get("n_coded"):
                col["n_coded_missing"] = col["stats"]["n_coded"]
                xreal = xnum.where(~xnum.isin(col["stats"]["codes_excluded"]))
            if kind in {"numeric", "year"}:
                numeric_cols.append(name)
        if kind in {"categorical", "binary"} or (kind == "numeric" and col["n_unique"] <= 12):
            col["categories"] = profile_categorical(s)
        if kind == "datetime":
            parsed = pd.to_datetime(s, errors="coerce", format="mixed") if _is_text(s) else s
            ok = parsed.dropna()
            if not ok.empty:
                span_days = (ok.max() - ok.min()).days
                col["dates"] = {"min": ok.min(), "max": ok.max(), "n_unique": int(ok.nunique()),
                                "span_days": span_days,
                                "suggested_period": "year" if span_days > 3 * 365 else
                                ("month" if span_days > 90 else "day")}
        if kind == "text":
            col["text"] = {"avg_length": float(s.dropna().astype(str).str.len().mean())}

        # Role hints
        if kind == "identifier" or (ID_NAME.search(name) and col["n_unique"] > 0.5 * max(1, n_rows - n_missing)):
            col["roles"].append("identifier")
        if kind in {"datetime", "year"}:
            col["roles"].append("time")
        if kind in {"categorical", "binary"} and 2 <= col["n_unique"] <= 30:
            col["roles"].append("group")
        if kind in {"numeric", "binary"} and TARGET_NAME.search(name) and "identifier" not in col["roles"]:
            col["roles"].append("possible_target")

        # Column-level warnings
        pct = col["pct_missing"]
        if pct >= 50:
            warn("critical", f"'{name}' is {pct:.0f}% missing.",
                 "Analyses that use this column will drop most rows or rely heavily on imputation.",
                 "Avoid using it as an outcome; consider whether missingness is informative.", name)
        elif pct >= 15:
            warn("warning", f"'{name}' is {pct:.0f}% missing.",
                 "Dropping incomplete rows may bias results if values are not missing at random.",
                 "Check which rows are missing before relying on this column.", name)
        if name in infinite:
            n_inf = int(infinite[name].sum())
            warn("warning", f"'{name}' has {n_inf} infinite value{'s' if n_inf != 1 else ''} (Inf).",
                 "Infinite values usually come from a division by zero or a log of zero before export.",
                 "They are treated as missing here and in analyses. Fix them at the source if they should be "
                 "numbers.", name, infinite[name])
        if n_blank:
            warn("warning", f"'{name}' has {n_blank} placeholder values such as 'NA' or blanks stored as text.",
                 "They are not recognized as missing and can distort counts.", "Treat them as missing.", name, blank)
        if col["n_unique"] == 1 and n_rows > 1:
            warn("info", f"'{name}' has a single value.", "A constant column carries no information for analysis.",
                 "Exclude it from analyses.", name)
        if notes.get("numbers_stored_as_text"):
            # Placeholders ("-", "NA") are reported above; this is about formatted numbers ("1,200", "$5").
            fmt = s.notna() & s.astype(str).str.contains(r"[^0-9.\-]", regex=True) & \
                ~s.astype(str).str.strip().isin(PLACEHOLDERS)
            if fmt.any():
                ex = ", ".join(map(str, notes.get("non_numeric_examples", [])))
                warn("warning", f"'{name}' contains numbers stored as text" + (f" (e.g. {ex})" if ex else "") + ".",
                     "Formatting like thousands separators or symbols must be removed before analysis.",
                     "The analysis will convert these values to numbers; unconvertible values become missing.",
                     name, fmt)
        st = col.get("stats") or {}
        if st.get("sentinel_values"):
            vals = ", ".join(f"{int(v['value']) if float(v['value']).is_integer() else v['value']} (×{v['count']})"
                             for v in st["sentinel_values"])
            warn("critical", f"'{name}' contains values that look like missing-data codes: {vals}.",
                 "Codes such as 999 or -1 are often used for 'unknown' and will distort means and models.",
                 "Confirm the coding in the codebook; treat them as missing if appropriate.", name,
                 xnum.isin([v["value"] for v in st["sentinel_values"]]) if xnum is not None else None)
        elif st.get("outliers", {}).get("count"):
            oc = st["outliers"]["count"]
            warn("info", f"'{name}' has {oc} extreme value{'s' if oc != 1 else ''} (beyond 3×IQR).",
                 "Extreme values can dominate means, correlations and regressions.",
                 "Check whether they are errors; consider medians or robustness checks.", name,
                 ((xreal < st["outliers"]["low_fence"]) | (xreal > st["outliers"]["high_fence"]))
                 if xreal is not None and st["outliers"].get("low_fence") is not None else None)
        if st and PCT_NAME.search(name) and st.get("max") is not None:
            if st["max"] > 100 or (st.get("min") is not None and st["min"] < 0):
                warn("warning", f"'{name}' looks like a percentage or rate but has values outside 0–100.",
                     "Impossible values usually indicate data-entry errors or missing-data codes.",
                     "Inspect these rows.", name, ((xreal > 100) | (xreal < 0)) if xreal is not None else None)
        if st and COUNT_NAME.search(name) and st.get("n_negative"):
            warn("warning", f"'{name}' has {st['n_negative']} negative values but looks like a count or amount.",
                 "Negative values may be errors or missing-data codes.", "Inspect these rows.", name,
                 (xreal < 0) if xreal is not None else None)
        cats = col.get("categories") or {}
        if cats.get("inconsistent_variants"):
            ex = "; ".join(" / ".join(f"'{f}'" for f in v["forms"][:3]) for v in cats["inconsistent_variants"][:3])
            counts = s.astype(str).value_counts()
            forms = [f for v in cats["inconsistent_variants"]
                     for f in sorted(v["forms"], key=lambda f: -int(counts.get(f, 0)))[1:]]  # not the majority form
            warn("warning", f"'{name}' has inconsistent spellings of the same category: {ex}.",
                 "They will be counted as different groups.", "Standardize capitalization and spacing.", name,
                 s.astype(str).isin(forms))
        if notes.get("date_parse_failures"):
            warn("warning", f"'{name}': {notes['date_parse_failures']} values could not be read as dates.",
                 "Unreadable dates become missing in time-based analyses.", "Check the date format.", name)
        columns.append(col)

    # Dataset-level checks
    dup_rows = int(df.duplicated().sum())
    if dup_rows:
        warn("warning", f"{dup_rows} fully duplicated row{'s' if dup_rows != 1 else ''} "
                        f"({100 * dup_rows / n_rows:.1f}%).",
             "Duplicates over-weight some observations.", "Check whether they are genuine repeats.", None,
             df.duplicated(keep=False))
    id_cols = [c["name"] for c in columns if "identifier" in c["roles"]]
    time_cols = [c["name"] for c in columns if "time" in c["roles"]]
    structure = {"type": "cross-section", "unit_column": id_cols[0] if id_cols else None,
                 "time_column": time_cols[0] if time_cols else None}
    dup_ids = {}
    dfu = df.drop_duplicates()
    for idc in id_cols[:3]:
        keys = [idc] + ([time_cols[0]] if time_cols else [])
        d = int(df.duplicated(subset=keys).sum())
        if time_cols and d <= 0.05 * n_rows:
            periods = dfu.groupby(idc, dropna=True)[time_cols[0]].nunique()
            if len(periods) and (periods > 1).mean() >= 0.2:  # a real share of units observed in several periods
                structure["type"] = "panel"
                structure["unit_column"] = idc
        if d and not (time_cols and d == int(df.duplicated().sum())):
            dup_ids[idc] = d
            label = f"'{idc}'" + (f" + '{time_cols[0]}'" if time_cols else "")
            warn("warning", f"{d} rows repeat an identifier ({label}).",
                 "Repeated identifiers can mean duplicate records or a different unit of observation than expected.",
                 "Confirm what one row represents.", idc, df.duplicated(subset=keys, keep=False))
    if n_rows < 30:
        warn("critical", f"Only {n_rows} rows.", "Statistical estimates from very small samples are unreliable.",
             "Treat any analysis as descriptive only.")
    complete = int(df.dropna().shape[0])

    # Correlations (quick look; numeric non-identifier columns)
    corr_pairs = []
    num_for_corr = [c for c in numeric_cols if kinds.get(c) == "numeric"][:30]
    if len(num_for_corr) >= 2:
        num_df = pd.DataFrame({c: numeric_series(df[c], next(x for x in columns if x["name"] == c)["notes"])
                               for c in num_for_corr})
        cm = num_df.corr(min_periods=20)
        for i, a in enumerate(num_for_corr):
            for b in num_for_corr[i + 1:]:
                r = cm.loc[a, b]
                if pd.notna(r):
                    corr_pairs.append({"a": a, "b": b, "r": float(r),
                                       "n": int(num_df[[a, b]].dropna().shape[0])})
        corr_pairs.sort(key=lambda p: -abs(p["r"]))

    # Preview rows: first rows and a reproducible random sample
    def rows(frame: pd.DataFrame) -> list[dict]:
        return [{"_row": int(i) + 1, **{c: v for c, v in r.items()}} for i, r in frame.iterrows()]

    def as_read(v) -> str | None:
        """A value as it appears in the file: whole numbers without the ".0" a float column adds."""
        if pd.isna(v):
            return None
        if isinstance(v, (float, np.floating)) and float(v).is_integer() and abs(v) < 1e15:
            return str(int(v))
        return str(v)

    # The text of the rows shown as evidence, exactly as written in the file ("18.0", "Inf", "NA"). Read with the
    # same parser as the data (so row numbers line up), as plain strings, in chunks; typed values are the fallback.
    masks = {id(w): w["_mask"].fillna(False).astype(bool) for w in warnings if w.get("_mask") is not None}
    needed = sorted({int(i) for m in masks.values() for i in m[m].index[:20]})
    raw_text = None
    if needed and read_info.get("delimiter"):
        try:
            skip_bad = any("malformed" in x for x in read_info.get("warnings", []))
            parts = []
            for chunk in pd.read_csv(path, sep=read_info["delimiter"], encoding=read_info["encoding"], dtype=str,
                                     keep_default_na=False, chunksize=200_000, nrows=n_rows,
                                     on_bad_lines="skip" if skip_bad else "error"):
                hit = chunk.index.intersection(needed)
                if len(hit):
                    parts.append(chunk.loc[hit])
            if parts and list(parts[0].columns) == list(df.columns):
                raw_text = pd.concat(parts)
        except Exception:  # noqa: BLE001 - evidence falls back to the typed values
            raw_text = None

    def evidence_rows(frame: pd.DataFrame) -> list[dict]:
        # Values as text; the data-row number (header not counted) under a key no column can use.
        out = []
        for i, r in frame.iterrows():
            if raw_text is not None and i in raw_text.index:
                cells = {c: (v if v != "" else None) for c, v in raw_text.loc[i].items()}
            else:
                cells = {c: as_read(v) for c, v in r.items()}
            out.append({"\u27e8row\u27e9": int(i) + 1, **cells})
        return out

    head = df.head(100)
    sample = df.sample(n=min(100, n_rows), random_state=0).sort_index() if n_rows else df

    for w in warnings:
        mask = w.pop("_mask", None)
        if mask is not None:
            mask = masks.get(id(w), mask.fillna(False).astype(bool))
            w["n_rows_matched"] = int(mask.sum())
            w["rows"] = evidence_rows(df[mask].head(20))

    severity_order = {"critical": 0, "warning": 1, "info": 2}
    warnings.sort(key=lambda w: severity_order.get(w["severity"], 3))

    write_json("result.json", {
        "overview": {
            "n_rows": n_rows, "n_columns": n_cols, "n_complete_rows": complete,
            "n_duplicate_rows": dup_rows, "duplicate_identifiers": dup_ids,
            "memory_mb": round(df.memory_usage(deep=True).sum() / 1e6, 2), "structure": structure,
            "kinds": {k: sum(1 for c in columns if c["kind"] == k) for k in sorted(set(kinds.values()))},
        },
        "read_info": read_info,
        "columns": columns,
        "warnings": warnings,
        "correlations": corr_pairs[:15],
        "preview": {"columns": list(df.columns), "head": rows(head), "sample": rows(sample),
                    "sample_note": "Random sample of up to 100 rows (seed 0), shown in file order."},
        "environment": environment(),
    })


if __name__ == "__main__":
    main()
