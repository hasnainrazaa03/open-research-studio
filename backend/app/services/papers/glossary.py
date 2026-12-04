"""Plain-language explanations of common quantitative methods.

These are general background, not claims about any particular paper, and are labeled that way in the UI.
"""
from __future__ import annotations

import re

GLOSSARY: list[dict] = [
    {"key": "ols", "title": "Ordinary least squares (OLS) regression",
     "pattern": r"\bOLS\b|ordinary least squares|linear regression|least squares",
     "explain": "OLS fits a straight-line relationship between an outcome and one or more explanatory variables by "
                "choosing coefficients that minimize the squared prediction errors. Each coefficient is the expected "
                "difference in the outcome for a one-unit difference in that variable, holding the other variables "
                "in the model constant.",
     "check": "Confirm the exact outcome, the list of predictors, how categorical variables were encoded, and the "
              "sample used. Coefficients and the number of observations should match the paper."},
    {"key": "lpm", "title": "Linear probability model",
     "pattern": r"linear probability model",
     "explain": "A linear probability model is OLS applied to a yes/no (0/1) outcome. A coefficient of 0.05 means "
                "the probability of the outcome is 5 percentage points higher for a one-unit difference in the "
                "predictor. It is easy to interpret but can predict probabilities below 0 or above 1.",
     "check": "Make sure the outcome is coded 0/1 exactly as described; report coefficients as percentage points."},
    {"key": "logit", "title": "Logistic regression (logit)",
     "pattern": r"\blogit\b|logistic regression|\bprobit\b",
     "explain": "Logistic regression models the probability of a yes/no outcome. Coefficients are on the log-odds "
                "scale, so papers often report odds ratios or average marginal effects instead.",
     "check": "Check whether the paper reports raw coefficients, odds ratios, or marginal effects before comparing."},
    {"key": "robust_se", "title": "Robust (heteroskedasticity-consistent) standard errors",
     "pattern": r"robust standard errors?|heteroskedasticity-robust|heteroscedasticity|huber|white standard|\bHC[0-3]\b",
     "explain": "Robust standard errors remain valid when the spread of the errors differs across observations. "
                "There are several versions (HC0–HC3); they change the standard errors and stars, not the "
                "coefficients. Stata's 'robust' option corresponds to HC1.",
     "check": "If the estimator is not stated, try HC1 first and note the choice as an assumption."},
    {"key": "cluster_se", "title": "Clustered standard errors",
     "pattern": r"cluster(ed)? (standard errors|by|at the)",
     "explain": "Clustered standard errors allow observations within the same group (e.g. a county or school) to be "
                "correlated. They are usually larger than unclustered ones.",
     "check": "Identify the clustering variable and confirm it exists in the data."},
    {"key": "fixed_effects", "title": "Fixed effects",
     "pattern": r"fixed effects?",
     "explain": "Fixed effects are indicator variables for groups (such as regions or years). They remove "
                "differences between those groups, so the remaining comparison happens within groups.",
     "check": "Add one indicator per group (minus a reference group) and confirm which grouping the paper uses."},
    {"key": "controls", "title": "Control variables",
     "pattern": r"control variables?|controls (for|are|include)|adjust(ed|ment)",
     "explain": "Controls are added to a model so that the comparison of interest is made between observations that "
                "are similar on those characteristics. Controls reduce, but do not eliminate, confounding: anything "
                "unmeasured is still uncontrolled.",
     "check": "List every control and how it was coded (e.g. squared terms, categories, log transformations)."},
    {"key": "log", "title": "Log transformation",
     "pattern": r"log-?transform|logarithm|\blog of\b|\blog\(|\bln\b",
     "explain": "Taking the logarithm compresses large values, so a model describes proportional rather than absolute "
                "differences. The log of zero is undefined, so zeros must be dropped or shifted (e.g. log(x+1)).",
     "check": "Check how zero or negative values were handled; it changes the sample size."},
    {"key": "ci", "title": "Confidence interval",
     "pattern": r"confidence intervals?|\bCI\b",
     "explain": "A 95% confidence interval is a range constructed so that, across repeated samples, 95% of such ranges "
                "would contain the true value. Narrow intervals mean more precise estimates.",
     "check": "Check whether intervals use normal approximations (±1.96 SE) or another method."},
    {"key": "pvalue", "title": "Statistical significance and p-values",
     "pattern": r"p\s*[<=]|p-value|statistically significant|significance",
     "explain": "A p-value is the probability of seeing an estimate at least this large if the true effect were zero. "
                "Stars in tables mark p-value thresholds. Significance is not the same as size or importance.",
     "check": "Stars depend on standard errors, so reproduce standard errors before comparing stars."},
    {"key": "cross_section", "title": "Cross-sectional design",
     "pattern": r"cross-sectional|single wave",
     "explain": "Cross-sectional data observe each unit once. They show how variables are related at one point in "
                "time but cannot show which came first, which limits causal interpretation.",
     "check": "Treat estimates as associations unless the paper has a credible identification strategy."},
    {"key": "panel", "title": "Panel (longitudinal) data",
     "pattern": r"\bpanel data\b|longitudinal",
     "explain": "Panel data follow the same units over time. They allow within-unit comparisons that remove stable "
                "unobserved differences between units.",
     "check": "Confirm the unit and time identifiers and whether the panel is balanced."},
    {"key": "did", "title": "Difference-in-differences",
     "pattern": r"difference-in-differences|diff-in-diff|\bDiD\b",
     "explain": "Difference-in-differences compares the change over time in a group exposed to a policy with the "
                "change in an unexposed group. It relies on the assumption that both groups would have followed "
                "parallel trends without the policy.",
     "check": "Identify treatment timing and groups; check pre-treatment trends."},
    {"key": "rd", "title": "Regression discontinuity",
     "pattern": r"regression discontinuity",
     "explain": "Regression discontinuity compares units just above and just below a cutoff that determines "
                "treatment, assuming they are otherwise similar.",
     "check": "Confirm the cutoff, bandwidth and functional form."},
    {"key": "iv", "title": "Instrumental variables",
     "pattern": r"instrumental variables?|\b2SLS\b|two-stage least squares",
     "explain": "An instrument shifts the treatment but affects the outcome only through the treatment. IV estimates "
                "depend heavily on that assumption.",
     "check": "Identify the instrument and first-stage strength."},
    {"key": "rct", "title": "Randomized experiment",
     "pattern": r"randomi[sz]ed|random assignment|\bRCT\b",
     "explain": "When treatment is randomly assigned, treated and control groups are comparable on average, so "
                "differences in outcomes can be attributed to the treatment.",
     "check": "Check the randomization unit, attrition and balance tables."},
    {"key": "ttest", "title": "t-test / difference in means",
     "pattern": r"t-test|difference in means|compare (mean|average)s?",
     "explain": "A t-test checks whether the difference between two group means is larger than expected from "
                "sampling variation alone. Welch's version does not assume equal variances.",
     "check": "Check group definitions and whether a paired or unpaired test was used."},
    {"key": "chi2", "title": "Chi-square test",
     "pattern": r"chi-?square|χ2",
     "explain": "A chi-square test of independence checks whether two categorical variables are related, by comparing "
                "observed counts in a cross-tabulation with the counts expected if they were unrelated.",
     "check": "Check category definitions and whether any cells have very small expected counts."},
    {"key": "weights", "title": "Survey weights",
     "pattern": r"sampling weights?|survey weights?|weighted",
     "explain": "Survey weights correct for unequal chances of being sampled so that estimates represent the target "
                "population. Weighted and unweighted estimates can differ noticeably.",
     "check": "Confirm whether the reported estimates use weights and which weight variable."},
    {"key": "bootstrap", "title": "Bootstrap",
     "pattern": r"bootstrap",
     "explain": "The bootstrap re-estimates a statistic on many resampled versions of the data to measure its "
                "uncertainty. Results vary slightly with the random seed and number of replications.",
     "check": "Record the number of replications and the random seed."},
    {"key": "cv", "title": "Cross-validation and train/test splits",
     "pattern": r"cross-validation|train(ing)?[ /-]test|held-out|holdout",
     "explain": "Predictive models are evaluated on data not used to fit them, so the reported accuracy reflects "
                "performance on new data rather than memorization.",
     "check": "Record the split proportions, the seed and the evaluation metric."},
    {"key": "missing", "title": "Missing-data handling",
     "pattern": r"missing values?|listwise|complete cases?|imput",
     "explain": "Dropping incomplete rows (listwise deletion) is simple but can bias results when missingness is "
                "related to the outcome. Imputation fills in values using a model.",
     "check": "Note exactly which variables define a complete case; it determines the sample size."},
]


def find_terms(text: str, limit: int = 4) -> list[dict]:
    out = []
    for g in GLOSSARY:
        if re.search(g["pattern"], text, re.I):
            out.append(g)
        if len(out) >= limit:
            break
    return out
