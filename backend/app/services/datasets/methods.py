"""The small, dependable set of analysis methods offered in the MVP.

Each method states what kind of result it produces, why it would be chosen, its assumptions and its
limitations. Nothing here produces causal claims.
"""
from __future__ import annotations

METHODS: dict[str, dict] = {
    "descriptive": {
        "label": "Descriptive summary",
        "result_type": "descriptive",
        "when": "You want to know what the data look like: distributions, typical values and counts.",
        "assumptions": ["The rows represent the population you care about (or you only describe this sample)."],
        "limitations": ["Describes this dataset only; says nothing about why values differ."],
        "options": {},
    },
    "group_comparison": {
        "label": "Group comparison",
        "result_type": "descriptive",
        "when": "You want to compare an outcome across categories (e.g. regions, programs, locale types).",
        "assumptions": [
            "Observations are independent of each other (repeated rows of the same unit violate this).",
            "For the tests: group means are reasonably estimated (large groups, or not extremely skewed data).",
        ],
        "limitations": [
            "Differences between groups are descriptive: groups can differ in many other ways that also affect the "
            "outcome.",
            "With very large samples, tiny differences become 'statistically significant'; look at the size of the "
            "difference.",
        ],
        "options": {},
    },
    "correlation": {
        "label": "Correlation analysis",
        "result_type": "associational",
        "when": "You want to know whether two or more numeric variables move together.",
        "assumptions": ["Pearson correlation measures linear association; Spearman measures monotonic association.",
                        "Observations are independent."],
        "limitations": ["Correlation is not causation: a third variable may drive both.",
                        "Outliers can create or hide correlations.",
                        "A correlation near zero does not rule out a non-linear relationship."],
        "options": {},
    },
    "regression": {
        "label": "Regression (OLS / logistic)",
        "result_type": "associational",
        "when": "You want the association between an outcome and several variables at once, holding the others "
                "constant.",
        "assumptions": [
            "The relationship is approximately linear in the predictors (on the log-odds scale for logistic).",
            "Observations are independent (repeated units call for clustered standard errors).",
            "No predictor is a near-perfect combination of the others.",
            "Robust (HC1) standard errors are used, so constant error variance is not required.",
        ],
        "limitations": [
            "Coefficients are adjusted associations, not causal effects, unless the design rules out confounding.",
            "Only the variables included are held constant; omitted factors can bias the estimates.",
        ],
        "options": {"standardize": False},
    },
    "prediction": {
        "label": "Prediction / classification",
        "result_type": "predictive",
        "when": "You want to know how well a target can be predicted from other columns, evaluated on held-out "
                "data.",
        "assumptions": [
            "Future cases resemble the rows used here.",
            "No column leaks the answer (e.g. a variable recorded after the outcome).",
        ],
        "limitations": [
            "Good predictive accuracy does not mean the predictors cause the target.",
            "Feature importance shows what the model relies on, not what drives the outcome in reality.",
            "Accuracy should be compared with the simple baseline shown.",
        ],
        "options": {"model": "random_forest", "test_size": 0.25, "seed": 42},
    },
    "clustering": {
        "label": "Clustering (exploratory)",
        "result_type": "exploratory",
        "when": "You want to see whether rows fall into groups with similar profiles.",
        "assumptions": ["Variables are standardized so each counts equally.",
                        "k-means looks for compact, roughly spherical groups."],
        "limitations": [
            "Clusters are not automatically meaningful: k-means always returns the number of groups you ask for, "
            "even in data with no real group structure.",
            "Results change with the variables chosen, the number of clusters and scaling.",
            "Treat clusters as a starting point for description, not as discovered types.",
        ],
        "options": {"k": None, "k_min": 2, "k_max": 6, "seed": 42},
    },
    "time_trend": {
        "label": "Trend over time",
        "result_type": "descriptive",
        "when": "You want to see how a numeric measure changes across years, quarters or months.",
        "assumptions": ["Values are comparable across periods (same definitions and coverage).",
                        "A linear trend line summarizes the average change per period."],
        "limitations": ["A trend does not explain why values changed.",
                        "Changes in which units are measured each period can create artificial trends.",
                        "Few periods give an unreliable trend estimate."],
        "options": {"period": "year", "agg": "mean"},
    },
}


def method_catalog() -> list[dict]:
    return [{"key": k, **{f: v[f] for f in ("label", "result_type", "when", "assumptions", "limitations")}}
            for k, v in METHODS.items()]
