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

SECOND = {"values": {}, "how": {}, "skipped": {}}


def cc_put(key, value, how):
    try:
        value = float(value)
    except (TypeError, ValueError):
        value = float("nan")
    SECOND["values"][key] = value if math.isfinite(value) else None
    SECOND["how"][key] = how
    LINES["second"][key] = where()


def cc_skip(key, why):
    SECOND["skipped"][key] = why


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


def cc_fit(X, y, model, se, w=None, groups=None):
    """Estimates, standard errors, p-values, N and R² (pseudo R² for logit), or the reason none could be computed.
    OLS/WLS: least squares solved by SVD. Logit: Newton's method. Standard errors: classical, HC0-HC3 or clustered,
    each from its own sandwich formula. p-values from the t distribution for classical OLS/WLS standard errors and
    from the normal distribution otherwise (the convention statsmodels follows)."""
    n, k = X.shape
    if n <= k:
        return "fewer rows than coefficients"
    if model == "logit":
        beta = np.zeros(k)
        separated = ("the predictors predict the outcome perfectly for some rows (separation), so the logit "
                     "estimates do not exist and the main computation's are not reliable either")
        for it in range(200):
            p = cc_sp.expit(X @ beta)
            H = X.T @ (X * (p * (1 - p))[:, None])
            try:
                step = np.linalg.solve(H, X.T @ (y - p))
            except np.linalg.LinAlgError:
                return separated if it else "a variable is constant or a combination of the others"
            beta = beta + step
            if np.max(np.abs(X @ beta)) > 30:
                return separated
            if np.max(np.abs(step)) <= 1e-11 * max(1.0, float(np.max(np.abs(beta)))):
                break
        else:
            return "Newton's method did not converge"
        p = cc_sp.expit(X @ beta)
        bread = np.linalg.inv(X.T @ (X * (p * (1 - p))[:, None]))
        scores = X * (y - p)[:, None]
        if se == "nonrobust":
            cov = bread
        elif se in ("HC0", "HC1"):
            cov = bread @ (scores.T @ scores) @ bread * (n / (n - k) if se == "HC1" else 1.0)
        elif se != "cluster":
            return f"{se} is not defined here for logit models"
        ll = float(np.sum(y * np.log(p) + (1 - y) * np.log(1 - p)))
        ybar = float(np.mean(y))
        ll0 = n * (ybar * math.log(ybar) + (1 - ybar) * math.log(1 - ybar)) if 0 < ybar < 1 else float("nan")
        r2 = 1 - ll / ll0
        use_t = False
    else:
        sw = np.sqrt(w) if w is not None else np.ones(n)
        Xw, yw = X * sw[:, None], y * sw
        beta = np.linalg.lstsq(Xw, yw, rcond=None)[0]
        e = yw - Xw @ beta
        bread = np.linalg.pinv(Xw.T @ Xw)
        scores = Xw * e[:, None]
        if se == "nonrobust":
            cov = bread * float(e @ e) / (n - k)
        elif se in ("HC0", "HC1", "HC2", "HC3"):
            h = np.einsum("ij,jk,ik->i", Xw, bread, Xw)
            u = e ** 2 * {"HC0": np.ones(n), "HC1": np.full(n, n / (n - k)), "HC2": 1 / (1 - h),
                          "HC3": 1 / (1 - h) ** 2}[se]
            cov = bread @ (Xw.T @ (Xw * u[:, None])) @ bread
        elif se != "cluster":
            return f"unknown standard-error type {se}"
        wt = w if w is not None else np.ones(n)
        ybar = float(np.sum(wt * y) / np.sum(wt))
        tss = float(np.sum(wt * (y - ybar) ** 2))
        r2 = 1 - float(e @ e) / tss if tss > 0 else float("nan")
        use_t = se == "nonrobust"
    if se == "cluster":
        G = int(groups.max()) + 1
        S = np.zeros((G, k))
        np.add.at(S, groups, scores)
        cov = bread @ (S.T @ S) @ bread * (G / (G - 1)) * ((n - 1) / (n - k))
    ses = np.sqrt(np.diag(cov))
    stat = beta / ses
    pv = [cc_p_t(t, n - k) if use_t else cc_p_z(t) for t in stat]
    return {"beta": beta, "se": ses, "p": pv, "n": n, "r2": r2}


def cc_regression(frame, outcome, terms, numeric, model, se, weights=None, cluster=None, prefix="", n_key="n",
                  r2_key="r2", binary=False, standardize=(), text=()):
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
        if nm in standardize:
            X[:, j] = (X[:, j] - X[:, j].mean()) / X[:, j].std(ddof=1)
    fit = cc_fit(X, y, model, se, w, g)
    how = ("logit by Newton's method" if model == "logit" else "least squares (SVD)" + (", weighted" if w is not None
           else "")) + f"; {se} standard errors"
    if isinstance(fit, str):
        cc_skip(prefix or "model", "Not recomputed: " + fit + ".")
        return
    for j, nm in enumerate(names):
        label = pretty(nm)
        cc_put(f"coef:{prefix}{label}", fit["beta"][j], how)
        cc_put(f"se:{prefix}{label}", fit["se"][j], how)
        cc_put(f"p:{prefix}{label}", fit["p"][j], how)
    cc_put(n_key, fit["n"], "rows with every model variable present")
    cc_put(r2_key, fit["r2"], "1 − log-likelihood / null log-likelihood" if model == "logit" else "1 − SSR / SST")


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


def section(lines: list[str]) -> list[str]:
    """The program's last analysis section: the helpers, the given calls, and the result recorded beside the first."""
    return (["", "# %% [markdown]", "# ## Computed a second way (independent check)",
             "# The headline numbers again, from the same prepared rows, with plain NumPy formulas written apart from",
             "# the code above. The workbench compares the two; a number that differs is flagged and never judged.",
             "# %%", HELPERS, ""]
            + ["try:"] + ["    " + ln if ln else "" for ln in lines]
            + ["except Exception as _exc:  # the check must never stop the analysis itself",
               "    cc_skip('check', f'The second computation stopped: {type(_exc).__name__}: {_exc}')",
               "RESULT['second'] = SECOND", ""])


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


def agree(a, b) -> bool:
    return abs(a - b) <= REL_TOL * max(abs(a), abs(b)) + ABS_TOL


def label(key: str) -> str:
    """A reader's name for an output key ('coef:Model 1:educ' → 'Coefficient on educ (Model 1)')."""
    kind, _, rest = key.partition(":")
    names = {"coef": "Coefficient on", "se": "Standard error of", "p": "p-value of", "mean": "Mean of",
             "median": "Median of", "r": "Correlation of"}
    if kind in {"coef", "se", "p"}:
        model, sep, term = rest.rpartition(":")
        return f"{names[kind]} {term}" + (f" ({model})" if sep and model else "")
    if kind in {"n", "r2"} and rest:
        return ("Observations" if kind == "n" else "R²") + f" ({rest})"
    if kind == "r":
        a, _, b = rest.partition(":")
        return f"Correlation of {a} and {b}"
    if kind == "stat":
        stat, _, var = rest.partition(":")
        var, _, grp = var.partition("|")
        words = {"count": "Count", "pct": "Percent", "mean": "Mean", "median": "Median", "sd": "SD", "min": "Minimum",
                 "max": "Maximum"}.get(stat, stat)
        return (words if var in {"", "_"} else f"{words} of {var.replace(':', ' = ')}") + (f" ({grp})" if grp else "")
    if kind in {"mean", "median"} and rest:
        return f"{names[kind]} {rest}"
    fixed = {"n": "Observations", "r2": "R²", "diff": "Difference in means", "diff_ci_low": "Difference, 95% CI low",
             "diff_ci_high": "Difference, 95% CI high", "p": "p-value", "p_kw": "Kruskal–Wallis p-value",
             "effect_size": "Effect size", "top_mean": "Highest group value", "bottom_mean": "Lowest group value",
             "top_r": "Strongest correlation", "top_rho": "Its Spearman correlation", "top_p": "Its p-value",
             "top_n": "Its rows", "slope": "Average change per period", "slope_ci_low": "Change, 95% CI low",
             "slope_ci_high": "Change, 95% CI high", "first_value": "First period's value",
             "last_value": "Last period's value", "pct_change": "Change in %", "n_periods": "Periods",
             "accuracy": "Accuracy (test set)", "balanced_accuracy": "Balanced accuracy (test set)",
             "baseline": "Baseline accuracy", "auc": "ROC AUC (test set)", "rmse": "RMSE (test set)",
             "baseline_rmse": "Baseline RMSE", "silhouette": "Silhouette score"}
    if key == "r2" or key.startswith("r2"):
        return "R²"
    return fixed.get(key, key)


def compare(outputs: dict | None) -> dict | None:
    """Each recomputed number beside the first computation's, with whether they agree. None when the program had no
    second computation (an older run, or the authors' own code)."""
    second = (outputs or {}).get("second")
    if not isinstance(second, dict):
        return None
    values = (outputs or {}).get("values") or {}
    how = second.get("how") or {}
    rows = []
    for key, v2 in (second.get("values") or {}).items():
        v1 = values.get(key)
        a, b = _num(v1), _num(v2)
        if key not in values:
            status, note = "unpaired", "The main computation did not report this number."
        elif a is None and b is None:
            status, note = "agree", "Not defined either way."
        elif a is None or b is None:
            status, note = "differ", ("Only the second computation" if a is None else "Only the main computation") + \
                " gives a number."
        elif agree(a, b):
            status, note = "agree", ""
        else:
            status, note = "differ", ""
        rows.append({"key": key, "label": label(key), "first": a, "second": b, "status": status, "note": note,
                     "how": how.get(key, "")})
    skipped = [{"key": k, "label": label(k) if k not in {"check", "model"} else "", "why": str(w)}
               for k, w in (second.get("skipped") or {}).items()]
    differ = [r for r in rows if r["status"] == "differ"]
    agreed = [r for r in rows if r["status"] == "agree"]
    if differ:
        summary = (f"{len(differ)} of {len(differ) + len(agreed)} headline numbers came out differently when computed a "
                   "second way. Do not rely on them until the difference is understood.")
    elif agreed:
        summary = f"All {len(agreed)} headline numbers came out the same when computed a second way."
    else:
        summary = "No headline number could be computed a second way."
    if skipped:
        summary += f" {len(skipped)} could not be recomputed (reasons listed)."
    return {"rows": rows, "skipped": skipped, "n_agree": len(agreed), "n_differ": len(differ),
            "differ_keys": [r["key"] for r in differ], "summary": summary,
            "tolerance": f"relative difference up to {REL_TOL:g}"}


def call(fn: str, frame: str, *args, **kwargs) -> str:
    """A helper call in the generated program: ``frame`` is code (a variable name); the rest are written as literals."""
    parts = [frame] + [lit(a) for a in args] + [f"{k}={lit(v)}" for k, v in kwargs.items()]
    return f"{fn}({', '.join(parts)})"
