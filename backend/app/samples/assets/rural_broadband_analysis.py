"""Analysis script for the SAMPLE paper (fictional authors). Reproduces Tables 1-2.

Run:  python rural_broadband_analysis.py rural_broadband_survey.csv
"""
import sys

import numpy as np
import pandas as pd
import statsmodels.formula.api as smf

path = sys.argv[1] if len(sys.argv) > 1 else "rural_broadband_survey.csv"
df = pd.read_csv(path)
d = df[(df.age >= 25) & (df.age <= 64)].copy()
d = d.dropna(subset=["household_income", "education", "region", "female"])
d = d[d.household_income > 0].copy()
d["log_income"] = np.log(d.household_income)

m1 = smf.ols("employed ~ broadband", data=d).fit(cov_type="HC1")
m2 = smf.ols("employed ~ broadband + age + I(age**2) + female + C(education) + log_income + C(region)",
             data=d).fit(cov_type="HC1")
for name, m in [("(1)", m1), ("(2)", m2)]:
    print(name, "broadband", round(m.params["broadband"], 3), "se", round(m.bse["broadband"], 3),
          "N", int(m.nobs), "R2", round(m.rsquared, 3))
print(d.groupby("broadband")[["employed", "search_hours", "age", "female"]].mean().round(3))
