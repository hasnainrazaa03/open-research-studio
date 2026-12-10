"""Computed two ways (7.1).

Every generated program ends with a second, independently written computation of its headline numbers: plain NumPy
formulas instead of the statsmodels, scipy.stats, scikit-learn and pandas calls of the main computation. Both start
from the same prepared rows; what the second part recomputes is the statistics, not the preparation. The server then
lines the two up (``compare``): a number whose two computations differ is flagged on the run and is never counted as
a match with the paper.

This module holds the code the program runs (``HELPERS`` plus generators of the calls) and the comparison the server
makes after the run.
"""
from __future__ import annotations

import math
import re

from .codegen import lit

# Agreement: a relative difference of one in a million (and a floor for numbers that are zero either way). Two correct
# implementations agree to about 1e-10; a different estimator (HC0 for HC1, a rounded value, another denominator)
# differs by far more than 1e-6.
REL_TOL = 1e-6
ABS_TOL = 1e-10

HELPERS = r'''
# The functions below recompute the headline numbers with plain NumPy formulas, written apart from the statsmodels,
# scipy.stats, scikit-learn and pandas calls above. They start from the same prepared rows. scipy.special is used only
# for tail areas of the normal, t, F and chi-square distributions.
import math
from scipy import special as cc_sp

SECOND = {"values": {}, "how": {}, "labels": {}, "skipped": {}, "notes": [], "unreliable": {}}


def cc_put(key, value, how, label=None):
    try:
        value = float(value)
    except (TypeError, ValueError):
        value = float("nan")
    SECOND["values"][key] = value if math.isfinite(value) else None
    SECOND["how"][key] = how
    if label:
        SECOND["labels"][key] = label
    LINES["second"][key] = where()


def cc_skip(key, why):
    SECOND["skipped"][key] = why


def cc_fail(exc):
    """One part of the check stopped; the parts after it still run."""
    SECOND["skipped"].setdefault("check", f"Part of the second computation stopped ({type(exc).__name__}: {exc}); "
                                          "the numbers it would have given are listed as not recomputed.")


def cc_arr(values):
    return np.asarray(values, dtype=float)


def cc_present(x):
    return x[~np.isnan(x)]


def cc_mean(x):
    return float(np.sum(x) / len(x)) if len(x) else float("nan")


def cc_sd(x):
    if len(x) < 2:
        return float("nan")
    m = cc_mean(x)
    return math.sqrt(float(np.sum((x - m) ** 2)) / (len(x) - 1))


def cc_median(x):
    s = np.sort(x)
    n = len(s)
    if not n:
        return float("nan")
    return float(s[n // 2]) if n % 2 else float((s[n // 2 - 1] + s[n // 2]) / 2)


def cc_ranks(x):
    """Ranks counted from 1; tied values share the average of their positions."""
    order = np.argsort(x, kind="mergesort")
    pos = np.empty(len(x))
    pos[order] = np.arange(1, len(x) + 1)
    _, inv, counts = np.unique(x, return_inverse=True, return_counts=True)
    return (np.bincount(inv, weights=pos) / counts)[inv], counts


def cc_pearson(a, b):
    da, db = a - a.mean(), b - b.mean()
    den = math.sqrt(float(da @ da) * float(db @ db))
    return float(da @ db) / den if den > 0 else float("nan")


def cc_p_t(t, dof):
    """Two-sided p-value of a t statistic."""
    return float(2 * cc_sp.stdtr(dof, -abs(t)))


def cc_p_z(z):
    """Two-sided p-value from the normal distribution."""
    return float(math.erfc(abs(z) / math.sqrt(2)))


def cc_levels(values):
    """Distinct values in sorted order, as a model formula orders a categorical's levels."""
    return sorted(set(values.tolist()))


def cc_design(frame, outcome, terms, numeric, weights=None, cluster=None, text=()):
    """The rows a model uses (every variable present) and its matrix: an intercept, then each term in order:
    ('num', col), ('sq', col) for its square, ('cat', col) for one 0/1 column per level after the first. Columns in
    ``numeric`` are read as numbers and columns in ``text`` as text, as the model above reads them."""
    terms = list(dict.fromkeys((kind, c) for kind, c in terms))  # a term named twice enters once, as in a formula
    need = list(dict.fromkeys([outcome] + [c for _, c in terms] + [x for x in (weights, cluster) if x]))
    sub = frame[need].copy()
    sub = sub[sub.notna().all(axis=1)]
    for c in need:
        if c in numeric:
            sub[c] = to_number(sub[c])
        elif c in text:
            sub[c] = sub[c].astype(str)
    sub = sub[sub.notna().all(axis=1)]
    cols, names = [np.ones(len(sub))], ["Intercept"]
    for kind, c in terms:
        if kind == "num":
            cols.append(cc_arr(sub[c]))
            names.append(c)
        elif kind == "sq":
            cols.append(cc_arr(sub[c]) ** 2)
            names.append(f"I({c} ** 2)")
        else:
            vals = sub[c].to_numpy()
            for lev in cc_levels(sub[c])[1:]:
                cols.append((vals == lev).astype(float))
                names.append(f"C({c})[T.{lev}]")
    w = cc_arr(sub[weights]) if weights else None
    g = np.unique(sub[cluster].to_numpy(), return_inverse=True)[1] if cluster else None
    return np.column_stack(cols), sub[outcome], names, w, g


def cc_dependent(X, names):
    """Columns that add nothing to those before them (constant after the intercept, or a combination)."""
    keep, out = [], []
    for j in range(X.shape[1]):
        trial = keep + [j]
        if np.linalg.matrix_rank(X[:, trial]) > len(keep):
            keep = trial
        else:
            out.append(names[j])
    return out

def cc_fit(X, y, model, se, w=None, groups=None, names=None):
    """Estimates, standard errors, p-values, N and R² (pseudo R² for logit), or the reason none could be computed.
    OLS/WLS: least squares from the singular value decomposition of the design; a column that adds nothing to the others is named, and degrees of freedom
    use the rank (n − rank for classical and HC1 errors, n − k for clustered ones, as statsmodels counts them).
    Logit: Newton's method with step halving; separation is told apart from a slow fit by fitted probabilities of
    0 or 1. Standard errors: classical, HC0-HC3 or clustered, each from its own sandwich formula. p-values from the
    t distribution for classical OLS/WLS standard errors and from the normal distribution otherwise."""
    n, k = X.shape
    sv_x = np.linalg.svd(X, compute_uv=False)
    rank = int(np.sum(sv_x > sv_x.max() * k * np.finfo(float).eps))  # (the rank as statsmodels counts it)
    dep = cc_dependent(X, names) if rank < k and names else []
    if n <= rank:
        return "fewer rows than coefficients"
    notes = []
    if model == "logit":
        if rank < k:
            return (", ".join(dep) or "a column") + " is constant or a combination of the other columns, so the logit estimates are not identified"
        beta = np.zeros(k)
        def ll_of(b):
            eta = X @ b
            return float(np.sum(y * eta - np.logaddexp(0, eta)))
        ll = ll_of(beta)
        converged = False
        for _ in range(100):
            p = cc_sp.expit(X @ beta)
            H = X.T @ (X * (p * (1 - p))[:, None])
            try:
                step = np.linalg.solve(H, X.T @ (y - p))
            except np.linalg.LinAlgError:
                break
            t = 1.0
            while t > 1e-6:
                new = beta + t * step
                ll_new = ll_of(new)
                if ll_new >= ll - 1e-12:
                    break
                t /= 2
            beta, ll = new, ll_new
            if np.max(np.abs(t * step)) <= 1e-10 * max(1.0, float(np.max(np.abs(beta)))):
                converged = True
                break
        p = cc_sp.expit(X @ beta)
        if not converged:
            if np.min(np.minimum(p, 1 - p)) < 1e-8:
                return ("some rows are predicted perfectly (separation): the logit estimates do not exist, and the main "
                        "computation's are not reliable either")
            return "Newton's method did not converge"
        bread = np.linalg.inv(X.T @ (X * (p * (1 - p))[:, None]))
        scores = X * (y - p)[:, None]
        if se == "nonrobust":
            cov = bread
        elif se in ("HC0", "HC1"):
            cov = bread @ (scores.T @ scores) @ bread * (n / (n - k) if se == "HC1" else 1.0)
        elif se != "cluster":
            return f"{se} is not defined here for logit models"
        ybar = float(np.mean(y))
        ll0 = n * (ybar * math.log(ybar) + (1 - ybar) * math.log(1 - ybar)) if 0 < ybar < 1 else float("nan")
        r2 = 1 - ll / ll0
        use_t, dof = False, n - k
        loglik = ll
    else:
        sw = np.sqrt(w) if w is not None else np.ones(n)
        Xw, yw = X * sw[:, None], y * sw
        # From the singular value decomposition of the design itself (never X'X, which squares its condition number)
        U, sv, Vt = np.linalg.svd(Xw, full_matrices=False)
        keep = sv > 1e-15 * sv.max()
        inv = np.where(keep, 1 / sv, 0.0)
        P = (Vt.T * inv) @ U.T  # the pseudo-inverse of the design (k × n)
        beta = P @ yw
        e = yw - Xw @ beta
        bread = (Vt.T * inv ** 2) @ Vt
        dof = n - rank
        # Robust and clustered errors from the pseudo-inverse itself: bread · meat · bread would square the design's
        # condition number and lose every digit in a nearly collinear model.
        if se == "nonrobust":
            cov = bread * float(e @ e) / dof
        elif se in ("HC0", "HC1", "HC2", "HC3"):
            h = np.sum(U[:, keep] ** 2, axis=1)  # leverage
            u = e ** 2 * {"HC0": np.ones(n), "HC1": np.full(n, n / dof), "HC2": 1 / (1 - h), "HC3": 1 / (1 - h) ** 2}[se]
            cov = (P * u) @ P.T
        elif se == "cluster":
            G = int(groups.max()) + 1
            B = np.zeros((G, k))
            np.add.at(B, groups, (P * e).T)
            cov = B.T @ B * (G / (G - 1)) * ((n - 1) / (n - k))
        else:
            return f"unknown standard-error type {se}"
        cond = float(sv.max() / sv[keep].min()) if keep.any() else float("inf")
        if not dep and cond > 1e6 and se in ("HC2", "HC3", "cluster"):
            notes.append(f"The model's columns are nearly collinear (condition number {cond:.1e}): {se} standard errors "
                         "computed the usual way (from the inverse of X'X) lose precision here, so a difference in them "
                         "is more likely the main computation's; the second works from the decomposition of the design")
        wt = w if w is not None else np.ones(n)
        ybar = float(np.sum(wt * y) / np.sum(wt))
        tss = float(np.sum(wt * (y - ybar) ** 2))
        r2 = 1 - float(e @ e) / tss if tss > 0 else float("nan")
        use_t = se == "nonrobust"
        ssr = float(e @ e)
        loglik = None if w is not None else -n / 2 * (math.log(2 * math.pi) + math.log(ssr / n) + 1) if ssr > 0 else None
        if dep:
            notes.append(", ".join(dep) + " is constant or a combination of the other columns: its coefficient is not "
                         "identified, and both computations report one arbitrary solution")
    if se == "cluster" and model == "logit":
        G = int(groups.max()) + 1
        S = np.zeros((G, k))
        np.add.at(S, groups, scores)
        cov = bread @ (S.T @ S) @ bread * (G / (G - 1)) * ((n - 1) / (n - k))
    ses = np.sqrt(np.maximum(np.diag(cov), 0))
    with np.errstate(divide="ignore", invalid="ignore"):
        stat = beta / ses
    pv = [cc_p_t(t, dof) if use_t else cc_p_z(t) for t in stat]
    return {"beta": beta, "se": ses, "p": pv, "n": n, "r2": r2, "notes": notes, "rank": rank, "ll": loglik,
            "dependent": dep}


def cc_regression(frame, outcome, terms, numeric, model, se, weights=None, cluster=None, prefix="", n_key="n",
                  r2_key="r2", binary=False, standardize=(), text=(), extra=False):
    X, y, names, w, g = cc_design(frame, outcome, terms, numeric, weights, cluster, text)
    if binary:  # the outcome as 0/1: 1 = the second of its two values in sorted order (as text)
        ys = y.astype(str).to_numpy()
        levels = sorted(set(ys.tolist()))
        if len(levels) != 2:
            cc_skip(prefix or "model", "Not recomputed: the outcome does not have exactly two values.")
            return
        y = (ys == levels[1]).astype(float)
    else:
        y = cc_arr(y)
    for j, nm in enumerate(names):
        if nm in standardize and X[:, j].std(ddof=1) > 0:  # (a column that does not vary is left as it is)
            X[:, j] = (X[:, j] - X[:, j].mean()) / X[:, j].std(ddof=1)
    fit = cc_fit(X, y, model, se, w, g, [pretty(nm) for nm in names])
    how = ("logit by Newton's method" if model == "logit" else "least squares (SVD)" + (", weighted" if w is not None
           else "")) + f"; {se} standard errors"
    labels = [pretty(nm) for nm in names]
    if isinstance(fit, str):
        cc_skip(prefix or "model", "Not recomputed: " + fit + ".")
        if "do not exist" in fit or "not identified" in fit:
            # The main computation's numbers for this model rest on estimates that do not exist: never judged.
            for lab in labels:
                for kind in ("coef", "se", "p"):
                    SECOND["unreliable"][f"{kind}:{prefix}{lab}"] = fit
            SECOND["unreliable"][r2_key] = fit
        return
    SECOND["notes"] += [(f"Model {prefix.rstrip(':')}: " if prefix else "") + x + "." for x in fit["notes"]]
    for lab in fit.get("dependent") or []:  # a column that is not identified: its own numbers are arbitrary
        for kind in ("coef", "se", "p"):
            SECOND["unreliable"][f"{kind}:{prefix}{lab}"] = (f"{lab} is constant or a combination of the other "
                                                              "columns, so its coefficient is not identified")
    for j, nm in enumerate(names):
        label = pretty(nm)
        cc_put(f"coef:{prefix}{label}", fit["beta"][j], how)
        cc_put(f"se:{prefix}{label}", fit["se"][j], how)
        cc_put(f"p:{prefix}{label}", fit["p"][j], how)
    cc_put(n_key, fit["n"], "rows with every model variable present")
    cc_put(r2_key, fit["r2"], "1 − log-likelihood / null log-likelihood" if model == "logit" else "1 − SSR / SST")
    if extra:  # the analysis's other model measures
        if model != "logit":
            cc_put("r2_adj", 1 - (fit["n"] - 1) / (fit["n"] - fit["rank"]) * (1 - fit["r2"]),
                   "1 − (n − 1) / (n − rank) × (1 − R²)")
        if fit.get("ll") is not None:
            cc_put("aic", 2 * fit["rank"] - 2 * fit["ll"], "2 × rank − 2 × log-likelihood")


def cc_stat(stat, x):
    x = cc_present(x)
    if stat == "pct":
        return 100 * cc_mean(x)
    if stat == "median":
        return cc_median(x)
    if stat == "sd":
        return cc_sd(x)
    if stat == "min":
        return float(np.min(x)) if len(x) else float("nan")
    if stat == "max":
        return float(np.max(x)) if len(x) else float("nan")
    return cc_mean(x)


def cc_summary(frame, key, stat, var, level, group=None, group_name=None):
    """One printed statistic, for the whole sample or per group. A count is the number of rows with the level, of
    rows where the variable is present, or of rows. Otherwise a level makes it a statistic of a 0/1 indicator of that
    value among all rows: on the whole sample a mean is a share and 'pct' a percentage; per group, the percentage."""
    if group is None:
        parts = [(None, frame)]
    else:
        gv = frame[group]
        parts = []
        for v in cc_levels(gv[gv.notna()]):
            parts.append((v, frame[(gv == v).to_numpy()]))
    for gval, part in parts:
        if stat == "count":
            if var and level is not None:
                val = int(np.sum(part[var].astype(str).to_numpy() == level))
            elif var:
                val = int(part[var].notna().sum())
            else:
                val = len(part)
        elif level is not None:
            val = cc_stat("pct" if gval is not None else stat,
                          (part[var].astype(str).to_numpy() == level).astype(float))
        else:
            val = cc_stat(stat, cc_arr(to_number(part[var])))
        if gval is None:
            cc_put(key, val, stat)
        else:
            gkey = int(gval) if isinstance(gval, (int, float)) and float(gval).is_integer() else gval
            cc_put(f"{key}|{group_name}={gkey}", val, stat)
'''.strip("\n")


def _statements(lines: list[str]) -> list[list[str]]:
    """Top-level statements (a line and the indented or else/elif lines that belong to it)."""
    out: list[list[str]] = []
    for ln in lines:
        if out and (ln.startswith((" ", "\t")) or not ln.strip() or re.match(r"(else|elif|except|finally)\b", ln)):
            out[-1].append(ln)
        else:
            out.append([ln])
    return out


def section(lines: list[str]) -> list[str]:
    """The program's last analysis section: what is recomputed (each statement guarded, so one failure keeps the
    rest), then the plain NumPy helpers it uses, then the call."""
    body = []
    for st in _statements(lines):
        body += ["    try:"] + ["        " + ln if ln else "" for ln in st] + [
            "    except Exception as _exc:  # the check must never stop the analysis itself", "        cc_fail(_exc)"]
    return (["", "# %% [markdown]", "# ## Computed a second way (independent check)",
             "# The headline numbers again, from the same prepared rows, with plain NumPy formulas written apart from",
             "# the code above (the helpers are below the list of what is recomputed). The workbench compares the two;",
             "# a number that differs is flagged and never judged.",
             "# %%", "def second_computation():"] + (body or ["    pass"])
            + ["", "", HELPERS, "", "", "second_computation()", "RESULT['second'] = SECOND", ""])


# ------------------------------------------------------------------------------------------------
# Server side: line the two computations up
# ------------------------------------------------------------------------------------------------

def _num(x):
    if isinstance(x, bool) or x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def agree(a, b, scale: float | None = None) -> bool:
    """Equal to one part in a million, or (for a coefficient) to a millionth of its standard error: noise in a
    coefficient that is zero either way is not a disagreement."""
    floor = max(ABS_TOL, REL_TOL * abs(scale)) if scale else ABS_TOL
    return abs(a - b) <= REL_TOL * max(abs(a), abs(b)) + floor


FIXED_LABELS = {
    "n": "Observations", "r2": "R²", "r2_adj": "Adjusted R²", "aic": "AIC", "diff": "Difference in means",
    "diff_ci_low": "Difference, 95% CI low", "diff_ci_high": "Difference, 95% CI high", "p": "p-value",
    "p_kw": "Kruskal–Wallis p-value", "effect_size": "Effect size", "top_mean": "Highest group value",
    "bottom_mean": "Lowest group value", "top_r": "Strongest correlation", "top_rho": "Its Spearman correlation",
    "top_p": "Its p-value", "top_n": "Its rows", "slope": "Average change per period", "slope_ci_low": "Change, 95% CI low",
    "slope_ci_high": "Change, 95% CI high", "first_value": "First period's value", "last_value": "Last period's value",
    "pct_change": "Change in %", "n_periods": "Periods", "accuracy": "Accuracy (test set)",
    "balanced_accuracy": "Balanced accuracy (test set)", "baseline": "Baseline accuracy", "auc": "ROC AUC (test set)",
    "macro_f1": "Macro F1 (test set)", "rmse": "RMSE (test set)", "mae": "MAE (test set)",
    "baseline_rmse": "Baseline RMSE", "silhouette": "Silhouette score"}
HEADLINE_PREFIXES = ("coef:", "se:", "p:", "n:", "r2:", "stat:", "mean:", "median:", "r:")
NOT_HEADLINE = {"n:sample"}
# Metrics shown on a run and the recorded value each one is (a metric with none is listed as not recomputed).
METRIC_KEYS = {"R²": "r2", "Adjusted R²": "r2_adj", "AIC": "aic", "Observations": "n", "Pseudo R² (McFadden)": "r2",
               "Accuracy (test set)": "accuracy", "Balanced accuracy (test set)": "balanced_accuracy",
               "Baseline accuracy": "baseline", "Macro F1 (test set)": "macro_f1", "ROC AUC (test set)": "auc",
               "R² (test set)": "r2", "RMSE (test set)": "rmse", "MAE (test set)": "mae", "Baseline RMSE": "baseline_rmse",
               "Welch t-test p-value": "p", "ANOVA p-value": "p", "Kruskal–Wallis p-value": "p_kw",
               "Cohen's d": "effect_size", "Eta squared": "effect_size", "Chi-square p-value": "p",
               "Cramér's V": "effect_size", "Periods": "n_periods"}
METRIC_PREFIX_KEYS = (("Difference in means", "diff"), ("Average change per", "slope"), ("Change from", "pct_change"))
NOT_RECOMPUTED_WHY = (("Cross-validated", "a refit on resampled training rows"),)


def label(key: str, kind: str | None = None) -> str:
    """A reader's name for an output key: 'coef:(2):educ' in a reproduction → 'Coefficient on educ, model (2)';
    'coef:Q1: score' in an analysis → 'Coefficient on Q1: score' (analysis keys have no model part)."""
    head, _, rest = key.partition(":")
    names = {"coef": "Coefficient on", "se": "Standard error of", "p": "p-value of", "mean": "Mean of",
             "median": "Median of"}
    if head in {"coef", "se", "p"} and rest:
        if kind == "reproduction" or (kind is None and ":" in rest):
            model, _, term = rest.partition(":")
            return f"{names[head]} {term}, model {model}"
        return f"{names[head]} {rest}"
    if head in {"n", "r2"} and rest:
        return ("Observations" if head == "n" else "R²") + f", model {rest}"
    if head == "r" and rest:
        a, _, b = rest.partition(":")
        return f"Correlation of {a} and {b}"
    if head == "stat":
        stat, _, var = rest.partition(":")
        var, _, grp = var.partition("|")
        words = {"count": "Count", "pct": "Percent", "mean": "Mean", "median": "Median", "sd": "SD", "min": "Minimum",
                 "max": "Maximum"}.get(stat, stat)
        return (words if var in {"", "_"} else f"{words} of {var.replace(':', ' = ')}") + (f" ({grp})" if grp else "")
    if head in {"mean", "median"} and rest:
        return f"{names[head]} {rest}"
    return FIXED_LABELS.get(key, key)


def _skip_label(key: str, kind: str | None) -> str:
    if key in {"check", "model"}:
        return ""
    if key.endswith(":"):
        return f"Model {key[:-1]}"
    return label(key, kind)


def _is_headline(key: str, value) -> bool:
    return (_num(value) is not None or value is None) and key not in NOT_HEADLINE and (
        key.startswith(HEADLINE_PREFIXES) or key in FIXED_LABELS)


def _bare(why: str) -> str:
    """A reason without its "Not recomputed:" prefix, for a sentence that already says so."""
    return re.sub(r"(?i)^not recomputed:\s*", "", why).strip() or why


def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def compare(outputs: dict | None, kind: str | None = None) -> dict | None:
    """Each recomputed number beside the first computation's, with whether they agree, and every headline number
    that was not recomputed (with why). None when the program had no second computation (an older run, or the
    authors' own code)."""
    second = (outputs or {}).get("second")
    if not isinstance(second, dict):
        return None
    values = (outputs or {}).get("values") or {}
    how = second.get("how") or {}
    given = second.get("labels") or {}
    sv = second.get("values") or {}
    skipped_raw = second.get("skipped") or {}
    rows = []
    for key, v2 in sv.items():
        v1 = values.get(key)
        a, b = _num(v1), _num(v2)
        scale = _num(values.get("se:" + key.partition(":")[2])) if key.startswith("coef:") else None
        if key not in values:
            status, note = "unpaired", "The main computation did not report this number."
        elif a is None and b is None:
            status, note = "agree", "Not defined either way."
        elif a is None or b is None:
            status, note = "differ", ("Only the second computation" if a is None else "Only the main computation") + \
                " gives a number."
        elif (key.startswith("p:") or key in {"p", "p_kw", "top_p"}) and max(a, b) < 1e-12:
            status, note = "agree", ""  # both far below any significance level (and at the edge of float precision)
        elif agree(a, b, scale):
            status, note = "agree", ""
        else:
            status, note = "differ", ""
        rows.append({"key": key, "label": given.get(key) or label(key, kind), "first": a, "second": b,
                     "status": status, "note": note, "how": how.get(key, "")})
    # Headline numbers of the main computation with no second computation, and why.
    unchecked = []
    for key, v in values.items():
        if key in sv or not _is_headline(key, v):
            continue
        why = skipped_raw.get(key)
        if why is None:
            rest = key.partition(":")[2]
            why = next((w for k, w in skipped_raw.items() if k.endswith(":") and (rest.startswith(k) or rest + ":" == k)),
                       None)
        if why is None and kind != "reproduction":
            why = skipped_raw.get("model") if key.startswith(("coef:", "se:", "p:")) or key in {"n", "r2", "r2_adj",
                                                                                               "aic"} else None
        why = why or skipped_raw.get("check") or "Not computed a second way."
        unchecked.append({"key": key, "label": label(key, kind), "why": why})
    skipped = [{"key": k, "label": _skip_label(k, kind), "why": str(w)} for k, w in skipped_raw.items()]
    shown_only = []
    for m in (outputs or {}).get("metrics") or []:
        name = m.get("name") or ""
        k = METRIC_KEYS.get(name) or next((v for pre, v in METRIC_PREFIX_KEYS if name.startswith(pre)), None)
        if k and k in sv:
            continue
        why = next((w for pre, w in NOT_RECOMPUTED_WHY if name.startswith(pre)), None)
        shown_only.append({"name": name, "why": why or ""})
    unreliable = [{"key": k, "label": given.get(k) or label(k, kind), "why": str(w)}
                  for k, w in (second.get("unreliable") or {}).items() if k in values]
    differ = [r for r in rows if r["status"] == "differ"]
    agreed = [r for r in rows if r["status"] == "agree"]
    n_done = len(differ) + len(agreed)
    if differ:
        summary = (f"{len(differ)} of {n_done} headline numbers came out differently when computed a second way. Do "
                   "not rely on them until the difference is understood.")
    elif agreed:
        summary = ("The one headline number recomputed came out the same when computed a second way." if n_done == 1
                   else f"All {n_done} headline numbers came out the same when computed a second way.")
    else:
        summary = ""
    if unchecked:
        reasons = sorted({_bare(u["why"]) for u in unchecked})
        why = (f": {reasons[0][0].lower() + reasons[0][1:]}" if len(reasons) == 1 else " (reasons listed)").rstrip(".")
        summary += (f" {_plural(len(unchecked), 'other headline number')} could not be computed a second way{why}."
                    if summary else f"No headline number could be computed a second way{why}.")
    summary = summary.strip() or "No headline number could be computed a second way."
    if unreliable:
        summary += (f" {_plural(len(unreliable), 'number')} of the main computation rest on estimates that are not "
                    "reliable and are not judged (see below).")
    notes = list(second.get("notes") or [])
    return {"rows": rows, "skipped": skipped, "unchecked": unchecked, "notes": notes, "shown_only": shown_only,
            "unreliable": unreliable, "unreliable_keys": [u["key"] for u in unreliable],
            "n_agree": len(agreed), "n_differ": len(differ), "n_unchecked": len(unchecked),
            "differ_keys": [r["key"] for r in differ], "unchecked_keys": [u["key"] for u in unchecked],
            "summary": summary, "tolerance": f"relative difference up to {REL_TOL:g} (for a coefficient, also up to "
                                              f"{REL_TOL:g} of its standard error)"}


def call(fn: str, frame: str, *args, **kwargs) -> str:
    """A helper call in the generated program: ``frame`` is code (a variable name); the rest are written as literals."""
    parts = [frame] + [lit(a) for a in args] + [f"{k}={lit(v)}" for k, v in kwargs.items()]
    return f"{fn}({', '.join(parts)})"
