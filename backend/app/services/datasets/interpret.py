"""Plain-language summaries of analysis outputs.

Generated deterministically from the numbers in result.json, so every sentence can be traced to a value.
Wording never claims causation; each summary ends with what the result does not show.
"""
from __future__ import annotations

import math

from .methods import METHODS


def _f(x, d=2) -> str:
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "n/a"
    if isinstance(x, (int,)) or (isinstance(x, float) and float(x).is_integer() and abs(x) >= 100):
        return f"{x:,.0f}"
    if abs(x) >= 1000:
        return f"{x:,.0f}"
    if abs(x) < 0.001 and x != 0:
        return f"{x:.2e}"
    return f"{x:,.{d}f}"


def _p(p) -> str:
    if p is None:
        return "n/a"
    return "p < 0.001" if p < 0.001 else f"p = {p:.3f}"


def interpret(plan: dict, result: dict | None) -> dict:
    if not result:
        return {}
    v = result.get("values", {}) or {}
    m = plan["method"]
    findings: list[str] = []
    headline = ""
    not_shown: list[str] = []
    n = v.get("n_used")
    if m == "group_comparison":
        if v.get("test") == "chi2":
            headline = (f"The share with {v['outcome']} = {v['level']} ranges from {_f(v['bottom_mean'], 1)}% "
                        f"({v['bottom_group']}) to {_f(v['top_mean'], 1)}% ({v['top_group']}).")
            findings.append(f"Chi-square test: {_p(v.get('p'))}; Cramér's V = {_f(v.get('effect_size'))} "
                            "(0 = no association, 1 = perfect).")
        else:
            headline = (f"Average {v['outcome']} is highest in {v['top_group']} ({_f(v['top_mean'])}) and lowest in "
                        f"{v['bottom_group']} ({_f(v['bottom_mean'])}).")
            if v.get("test") == "none":
                findings.append(f"Difference in means ({v['groups'][0]} − {v['groups'][1]}): {_f(v.get('diff'))}. Neither "
                                "group varies, so no test or effect size is possible.")
            elif v.get("test") == "welch_t":
                findings.append(f"Difference in means ({v['groups'][0]} − {v['groups'][1]}): {_f(v['diff'])} "
                                f"(95% CI {_f(v['diff_ci_low'])} to {_f(v['diff_ci_high'])}); Welch t-test "
                                f"{_p(v.get('p'))}; Cohen's d = {_f(v.get('effect_size'))}.")
            else:
                findings.append(f"Across {v['n_groups']} groups, ANOVA {_p(v.get('p'))} and Kruskal–Wallis "
                                f"{_p(v.get('p_kw'))}; the groups account for {_f(100 * (v.get('effect_size') or 0), 1)}% "
                                "of the variation (eta squared).")
        not_shown.append(f"Why the groups differ. Groups of {v.get('group')} can differ in many other ways that also "
                         f"relate to {v.get('outcome')}.")
    elif m == "correlation":
        r = v.get("top_r")
        strength = "weak" if abs(r or 0) < 0.3 else "moderate" if abs(r or 0) < 0.6 else "strong"
        direction = "positive" if (r or 0) > 0 else "negative"
        if abs(r or 0) < 0.1:
            headline = (f"{v['top_a']} and {v['top_b']} show little or no linear correlation "
                        f"(r = {_f(r)}, n = {_f(v.get('top_n'))}).")
        else:
            headline = (f"{v['top_a']} and {v['top_b']} have a {strength} {direction} correlation "
                        f"(r = {_f(r)}, n = {_f(v.get('top_n'))}).")
        findings.append(f"Spearman's rho = {_f(v.get('top_rho'))}, which is less sensitive to outliers; "
                        f"{_p(v.get('top_p'))}.")
        if abs((r or 0) - (v.get("top_rho") or 0)) > 0.15:
            findings.append("Pearson and Spearman differ noticeably: the relationship may be non-linear or "
                            "driven by extreme values. Look at the scatter plot.")
        not_shown.append("Which variable influences the other, or whether a third variable drives both.")
    elif m == "regression":
        coefs = {k[5:]: val for k, val in v.items() if k.startswith("coef:") and k != "coef:Intercept"}
        pvals = {k[2:]: val for k, val in v.items() if k.startswith("p:")}
        model = v.get("model")
        cluster = (plan.get("options") or {}).get("cluster")

        def of_cluster(term: str) -> bool:  # a term of the variable the standard errors are clustered by
            return bool(cluster) and (term == cluster or term.replace("C(", "").startswith(cluster + "[")
                                      or term.replace("C(", "").startswith(cluster + ")["))
        # Significant terms, the cluster variable's last: its own standard errors rest on very few clusters.
        pvals = {t: (pv if pv is not None else 1.0) for t, pv in pvals.items()}  # (no p: not identified)
        sig = sorted(((t, c) for t, c in coefs.items() if pvals.get(t, 1) < 0.05),
                     key=lambda x: (of_cluster(x[0]), pvals.get(x[0], 1)))
        counted = [t for t in coefs if not of_cluster(t)]
        n_sig = sum(1 for t, _ in sig if not of_cluster(t))
        r2 = v.get("r2") or 0.0
        fit = f"R² = {r2:.3f}" if model == "ols" else f"pseudo R² = {r2:.3f}"
        if counted:
            headline = (f"{n_sig} of {len(counted)} model terms are statistically distinguishable from zero (p < 0.05"
                        + (f"; not counting the terms of {cluster}, the variable the errors are clustered by"
                           if len(counted) < len(coefs) else "")
                        + f"); the model explains {fit} ({_f(v.get('n'))} rows).")
        else:
            headline = (f"The only predictor, {cluster}, is also the variable the standard errors are clustered by, so "
                        f"its p-values are not reliable; the model explains {fit} ({_f(v.get('n'))} rows).")
        hold = ", holding the other variables constant" if len(plan["variables"].get("predictors", [])) > 1 else ""
        lpm = model == "ols" and v.get("outcome_01")  # a linear probability model: changes in a probability
        unit = "log-odds of " + v.get("outcome", "the outcome") + (
            f" = {v['outcome_level']}" if v.get("outcome_level") else "") if model == "logit" else v.get("outcome")
        def _pc(p, t):  # the cluster variable's own terms: say their p-value is not reliable
            return _p(p) + ("; not reliable: its standard error rests on very few clusters" if of_cluster(t) else "")
        for t, c in sig[:4]:
            pp = f"{_f(abs(c) * 100, 3)} percentage-point"
            if "[T." in t:
                base, lvl = t.split("[T.", 1)
                base = base.replace("C(", "").rstrip(")")
                if lpm:
                    findings.append(f"Rows with {base} = {lvl.rstrip(']')} have a {pp} {'higher' if c > 0 else 'lower'} "
                                    f"probability that {v.get('outcome')} is 1 than the reference category{hold} "
                                    f"({_pc(pvals.get(t), t)}).")
                else:
                    findings.append(f"Rows with {base} = {lvl.rstrip(']')} have {unit} that is {_f(abs(c), 3)} "
                                    f"{'higher' if c > 0 else 'lower'} than the reference category{hold} "
                                    f"({_pc(pvals.get(t), t)}).")
            else:
                step = ("A one-standard-deviation higher" if (plan.get("options") or {}).get("standardize")
                        else "A one-unit higher")
                if lpm:
                    findings.append(f"{step} {t} is associated with a {pp} {'higher' if c > 0 else 'lower'} "
                                    f"probability that {v.get('outcome')} is 1{hold} ({_pc(pvals.get(t), t)}).")
                else:
                    findings.append(f"{step} {t} is associated with {_f(abs(c), 3)} "
                                    f"{'higher' if c > 0 else 'lower'} {unit}{hold} "
                                    f"({_pc(pvals.get(t), t)}).")
        not_shown.append("Causal effects. Coefficients are adjusted associations; variables not in the model can "
                         "still explain them.")
    elif m == "prediction":
        if v.get("task") == "classification":
            headline = (f"The {v.get('model_name', 'model').lower()} predicts {v.get('target')} with balanced accuracy "
                        f"{_f(v.get('balanced_accuracy'))} on {_f(v.get('n_test'))} held-out rows "
                        f"(accuracy {_f(v.get('accuracy'))} vs. {_f(v.get('baseline'))} for always guessing the most "
                        "common class).")
            if v.get("auc") is not None:
                findings.append(f"ROC AUC = {_f(v['auc'])} (0.5 = chance).")
            if (v.get("accuracy") or 0) - (v.get("baseline") or 0) < 0.02:
                findings.append("The model barely beats the baseline: the features carry little predictive "
                                "information about the target.")
        else:
            headline = (f"The {v.get('model_name', 'model').lower()} explains R² = {_f(v.get('r2'))} of the variation in "
                        f"{v.get('target')} on held-out rows (RMSE {_f(v.get('rmse'))} vs. "
                        f"{_f(v.get('baseline_rmse'))} for predicting the average).")
        findings.append(f"Cross-validation on the training rows gives {_f(v.get('cv_mean'))}, a check that the "
                        "held-out score is not a lucky split.")
        findings.append(f"The model relies most on {v.get('top_feature')} (permutation importance).")
        not_shown.append("That the important features cause the target. Importance reflects what the model uses "
                         "for prediction.")
    elif m == "clustering":
        if v.get("k_fixed"):
            why = "(chosen by you)."
        elif v.get("top_k") is not None and v.get("top_k") != v.get("k"):
            why = (f"(the smallest k within sampling noise of the best score: k = {v.get('top_k')} scored "
                   f"{_f(v.get('top_silhouette'))}, a difference the samples cannot tell apart).")
        else:
            why = "(the best of the k values tried)."
        headline = f"k-means with k = {v.get('k')} clusters gives a silhouette score of {_f(v.get('silhouette'))} " + why
        s = v.get("silhouette") or 0
        findings.append("This indicates " + ("weak or no real group structure — the clusters may simply split a "
                                             "continuous cloud of points." if s < 0.25 else
                                             "moderate structure." if s < 0.5 else "clear separation between groups.")
                        + " See the profile table for how clusters differ.")
        not_shown.append("That these groups are real types. k-means always returns the number of clusters requested.")
    elif m == "time_trend":
        headline = (f"{v.get('agg', 'mean').title()} {v.get('value_label')} went from {_f(v.get('first_value'))} in "
                    f"{v.get('first_period')} to {_f(v.get('last_value'))} in {v.get('last_period')} "
                    f"({_f(v.get('pct_change'), 1)}% change).")
        findings.append(f"Average change per {v.get('period')}: {_f(v.get('slope'), 3)} (95% CI "
                        f"{_f(v.get('slope_ci_low'), 3)} to {_f(v.get('slope_ci_high'), 3)}), over "
                        f"{v.get('n_periods')} periods.")
        findings.append(f"Lowest period: {v.get('min_period')}; highest: {v.get('max_period')}. A straight line can "
                        "hide dips and recoveries — check the chart.")
        not_shown.append("Why the values changed.")
    else:
        headline = f"Summary statistics for {', '.join(plan['variables'].get('variables', []))}."
        not_shown.append("Relationships between variables or explanations for the patterns.")
    caveats = list(result.get("warnings") or [])
    if plan.get("causal_language"):
        caveats.insert(0, "Your question used causal language. These results describe associations in observational "
                          "data and cannot establish cause and effect.")
    used = set(plan.get("variables", {}).get("variables") or []) | {v for k, v in plan.get("variables", {}).items()
                                                                     if isinstance(v, str)}
    for k in ("predictors", "features"):
        used |= set(plan.get("variables", {}).get(k) or [])
    left_out = [c for c in plan.get("unused_columns") or [] if c not in used]
    if left_out:
        caveats.insert(0, f"Your question seems to also refer to {', '.join(left_out)} (matched from its wording), which "
                          "this analysis does not use; this result may answer only part of the question.")
    from .questions import subset_words, unapplied_suggestions

    pending, set_aside = unapplied_suggestions(plan)
    if pending or set_aside:
        caveats.insert(0, "Your question names a subset that this analysis did not apply ("
                       + "; ".join(subset_words(f) for f in pending + set_aside) + "): the result uses every row"
                       + (", as you chose (the suggestion was set aside, or its filter removed)." if set_aside and not pending else
                          ". To answer the question as asked, add the suggested filter in the plan and run it again."))
    pre = plan.get("preprocessing") or {}
    record = (pre.get("repairs") or {}).get("items") or []
    if record:
        from .repairs import applied_items

        applied = {i["id"] for i in applied_items(pre)}
        waiting = [i for i in record if i["id"] not in applied and i.get("kind") == "out_of_range"
                   and i.get("status") == "proposed"]
        skipped = [i for i in record if i["id"] not in applied and i not in waiting]
        if waiting:
            caveats.append("Not applied, waiting for your approval in Data repairs: "
                           + "; ".join(i["label"] for i in waiting) + ". Those values are analysed as they are.")
        if skipped:
            caveats.append("Data repairs not applied in this analysis: " + "; ".join(i["label"] for i in skipped)
                           + ".")
    filters = pre.get("filters") or []
    if filters:
        # The subset the result is about, stated with the result (it may come straight from the question's wording).
        def _desc(f: dict) -> str:
            v = f.get("value")
            if f.get("op") == "in" and isinstance(v, list):
                return f"{f['column']} is {' or '.join(map(str, v))}"
            if f.get("op") == "between" and isinstance(v, list) and len(v) == 2:
                return f"{f['column']} is from {v[0]} to {v[1]}"
            return f"{f['column']} {({'==': 'is', '!=': 'is not'}).get(f.get('op'), f.get('op'))} {v}"
        caveats.insert(0, "This result is only about the rows where " + " and ".join(_desc(f) for f in filters)
                       + (" (a filter added from the question's wording)." if any(f.get("source") for f in filters) else "."))
    steps = result.get("steps") or []
    if steps and n is not None:
        start = steps[0]["rows"]
        if start and n < 0.8 * start:
            caveats.append(f"Only {n:,} of {start:,} rows ({100 * n / start:.0f}%) were used after data preparation"
                           + (", including the row filters above" if filters else "")
                           + "; the dropped rows may differ from those kept.")
    cc = result.get("crosscheck") or {}
    gone = sorted({u["why"] for u in cc.get("unreliable") or [] if "do not exist" in u["why"] or "estimates are not "
                   "identified" in u["why"]})
    if gone:
        # The second computation found the model's estimates do not exist (separation) or are not identified: the
        # numbers above would describe nothing, so they are not read out.
        headline = "The model's estimates are not reliable: " + gone[0][0].lower() + gone[0][1:].rstrip(".") + "."
        findings = []
    if cc.get("n_differ"):
        # 7.1: a number the summary may quote came out differently when computed a second way.
        names = [r["label"] for r in cc.get("rows", []) if r.get("status") == "differ"]
        caveats.insert(0, f"{cc['n_differ']} headline number{'s' if cc['n_differ'] != 1 else ''} came out differently "
                          "when computed a second way (" + "; ".join(names[:4]) + ("…" if len(names) > 4 else "") +
                          "). Do not rely on this summary until the difference is understood: see Computed two ways.")
    if cc.get("n_unchecked"):
        why = sorted({u["why"] for u in cc.get("unchecked") or []})
        caveats.insert(0, f"{cc['n_unchecked']} headline number{'s' if cc['n_unchecked'] != 1 else ''} could not be "
                          "computed a second way" + (f": {why[0][0].lower() + why[0][1:]}" if len(why) == 1 else
                                                     " (see Computed two ways)").rstrip(".") + ".")
    for note in cc.get("notes") or []:
        caveats.insert(0, note)
    return {"headline": headline, "findings": findings, "caveats": caveats, "not_shown": not_shown,
            "result_type": METHODS[m]["result_type"], "generated_by": "deterministic templates from result values"}
