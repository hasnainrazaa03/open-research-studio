"""Generate the bundled sample materials (run once; outputs are committed).

Creates, under app/samples/assets/:
  rural_broadband_paper.pdf    fictional demonstration paper (clearly labeled as such)
  rural_broadband_survey.csv   simulated survey data used by the paper
  rural_broadband_codebook.md  variable definitions
  rural_broadband_analysis.py  the fictional authors' analysis script
  district_indicators.csv      simulated school-district panel for the "Explore a Dataset" sample

All numbers reported in the PDF are computed here from the simulated data using the authors'
pipeline, so a faithful reproduction can match them. Nothing here describes real people or places.

Usage:  uv run python scripts/make_samples.py
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import statsmodels.formula.api as smf

ASSETS = Path(__file__).resolve().parents[1] / "app" / "samples" / "assets"
ASSETS.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------------------------
# 1. Simulated survey for the sample paper
# ---------------------------------------------------------------------------------------------

def make_survey(seed: int = 20240611, n: int = 2600) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    region = rng.choice(["Northeast", "Midwest", "South", "West"], size=n, p=[0.17, 0.29, 0.36, 0.18])
    age = rng.integers(18, 81, size=n)
    female = rng.binomial(1, 0.52, size=n)
    edu_levels = ["Less than high school", "High school", "Some college", "Bachelor's or higher"]
    education = rng.choice(edu_levels, size=n, p=[0.12, 0.37, 0.30, 0.21])
    edu_rank = pd.Series(education).map({k: i for i, k in enumerate(edu_levels)}).to_numpy()
    base_inc = np.exp(10.35 + 0.22 * edu_rank + 0.012 * np.clip(age - 18, 0, 40) + rng.normal(0, 0.55, n))
    income = np.round(base_inc / 100) * 100
    zero = rng.random(n) < 0.045
    income[zero] = 0
    region_bb = pd.Series(region).map({"Northeast": 0.25, "Midwest": 0.05, "South": -0.20, "West": 0.10}).to_numpy()
    logit_bb = -0.9 + 0.55 * edu_rank + 0.75 * (np.log1p(income) - 10.6) + region_bb - 0.012 * (age - 45)
    broadband = rng.binomial(1, 1 / (1 + np.exp(-logit_bb)))
    p_emp = (0.52 + 0.062 * broadband + 0.045 * edu_rank + 0.012 * (age - 45) - 0.00055 * (age - 45) ** 2
             - 0.035 * female + 0.035 * (np.log1p(income) - 10.6)
             + pd.Series(region).map({"Northeast": 0.01, "Midwest": 0.02, "South": -0.02, "West": 0.0}).to_numpy())
    employed = rng.binomial(1, np.clip(p_emp, 0.03, 0.97))
    search_hours = np.clip(rng.gamma(2.0, 1.15 + 0.38 * broadband) * (1 - 0.35 * employed), 0, 30).round(1)
    remote_any = rng.binomial(1, np.clip(0.06 + 0.16 * broadband * employed + 0.05 * edu_rank, 0, 1))
    weight = np.round(rng.lognormal(0, 0.35, n), 3)
    df = pd.DataFrame({
        "respondent_id": [f"R{i:05d}" for i in range(1, n + 1)],
        "region": region, "age": age, "female": female, "education": education,
        "household_income": income, "broadband": broadband, "employed": employed,
        "search_hours": search_hours, "remote_any": remote_any, "survey_weight": weight,
    })
    miss = rng.random(n) < 0.03
    df.loc[miss, "household_income"] = np.nan
    return df


def authors_pipeline(df: pd.DataFrame) -> dict:
    d = df[(df.age >= 25) & (df.age <= 64)].copy()
    n_age = len(d)
    d = d.dropna(subset=["household_income", "education", "region", "female"])
    d = d[d.household_income > 0].copy()  # not stated in the paper: zero incomes dropped before logging
    d["log_income"] = np.log(d.household_income)
    m1 = smf.ols("employed ~ broadband", data=d).fit(cov_type="HC1")
    m2 = smf.ols("employed ~ broadband + age + I(age**2) + female + C(education) + log_income + C(region)",
                 data=d).fit(cov_type="HC1")
    g = d.groupby("broadband")
    desc = {
        "n": g.size().to_dict(),
        "employed": g.employed.mean().to_dict(),
        "search_hours": g.search_hours.mean().to_dict(),
        "age": g.age.mean().to_dict(),
        "female": g.female.mean().to_dict(),
        "ba_plus": g.education.apply(lambda s: (s == "Bachelor's or higher").mean()).to_dict(),
        "median_income": g.household_income.median().to_dict(),
    }
    ci = {}
    for k, grp in g:
        se = grp.search_hours.std(ddof=1) / np.sqrt(len(grp))
        ci[k] = (grp.search_hours.mean() - 1.96 * se, grp.search_hours.mean() + 1.96 * se)
    return {"n_age": n_age, "n": len(d), "m1": m1, "m2": m2, "desc": desc, "ci": ci}


# ---------------------------------------------------------------------------------------------
# 2. PDF of the fictional paper
# ---------------------------------------------------------------------------------------------

def stars(p: float) -> str:
    return "***" if p < 0.01 else "**" if p < 0.05 else "*" if p < 0.1 else ""


def make_pdf(res: dict, path: Path) -> None:
    from reportlab.graphics.charts.barcharts import VerticalBarChart
    from reportlab.graphics.shapes import Drawing, Line, String
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import inch
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    ss = getSampleStyleSheet()
    body = ParagraphStyle("body", parent=ss["BodyText"], fontName="Times-Roman", fontSize=10.5, leading=14)
    h1 = ParagraphStyle("h1", parent=ss["Heading2"], fontName="Times-Bold", fontSize=12.5, spaceBefore=10,
                        spaceAfter=4)
    h2 = ParagraphStyle("h2", parent=ss["Heading3"], fontName="Times-Bold", fontSize=11, spaceBefore=6,
                        spaceAfter=2)
    title = ParagraphStyle("title", parent=ss["Title"], fontName="Times-Bold", fontSize=16, leading=20)
    center = ParagraphStyle("center", parent=body, alignment=TA_CENTER)
    banner = ParagraphStyle("banner", parent=body, fontName="Helvetica-Bold", fontSize=8.5, leading=11,
                            textColor=colors.HexColor("#8a4b00"), alignment=TA_CENTER)
    caption = ParagraphStyle("caption", parent=body, fontName="Times-Bold", fontSize=10, spaceBefore=8)
    note = ParagraphStyle("note", parent=body, fontSize=8.5, leading=11)

    m1, m2, desc, ci = res["m1"], res["m2"], res["desc"], res["ci"]
    b1, se1, p1 = m1.params["broadband"], m1.bse["broadband"], m1.pvalues["broadband"]
    b2, se2, p2 = m2.params["broadband"], m2.bse["broadband"], m2.pvalues["broadband"]
    n = res["n"]
    sh0, sh1 = desc["search_hours"][0], desc["search_hours"][1]
    emp0, emp1 = desc["employed"][0], desc["employed"][1]

    s = []
    P = lambda t, st=body: s.append(Paragraph(t, st))  # noqa: E731
    P("SAMPLE DOCUMENT — fictional paper created to demonstrate Open Research Studio. The authors, survey and "
      "data are simulated. The findings are not real research results.", banner)
    s.append(Spacer(1, 6))
    P("Broadband Access and Employment Among Rural Adults: Evidence from a Household Survey", title)
    P("A. Example and B. Placeholder (fictional authors) — Working paper, sample edition", center)
    s.append(Spacer(1, 8))
    P("Abstract", h2)
    P(f"Does home broadband access help rural adults find and keep work? This paper examines whether household "
      f"broadband access is associated with employment among working-age adults in rural areas. Using a household "
      f"survey of {n:,} rural respondents aged 25 to 64, we estimate linear probability models of employment on "
      f"broadband access with demographic and economic controls. We find that adults with home broadband are "
      f"{100 * b2:.1f} percentage points more likely to be employed after adjustment (Table 2). Respondents with "
      f"broadband also report more time searching for jobs online. Because the data are cross-sectional, these "
      f"estimates should not be interpreted as causal effects.")
    P("1 Introduction", h1)
    P("Many rural communities still lack reliable high-speed internet. Job postings, applications and interviews "
      "have moved online, so limited connectivity may make it harder to search for work. Understanding this link "
      "matters for public policy because governments are investing heavily in rural broadband expansion.")
    P("The research question of this paper is whether household broadband access is associated with a higher "
      "probability of employment among rural working-age adults, and whether broadband users search for jobs "
      "online more intensively. Little is known about this relationship outside urban labor markets.")
    P("2 Background and Hypotheses", h1)
    P("Prior work suggests that internet access lowers search costs and widens the set of jobs a person can find. "
      "Based on this literature we test two hypotheses. H1: Adults in households with broadband access are more "
      "likely to be employed than otherwise similar adults without access. H2: Adults with broadband access spend "
      "more hours per week searching for jobs online.")
    P("3 Data", h1)
    P("3.1 Sample", h2)
    P("The data come from the Rural Connectivity and Work Survey, a household survey of adults living in rural "
      "counties in four census regions. The survey was fielded in a single wave, so the design is "
      "cross-sectional. The public extract contains 2,600 respondents. We restrict the analytic sample to "
      f"respondents aged 25 to 64, which leaves {res['n_age']:,} respondents. We exclude observations with missing "
      f"values on any covariate. The final analytic sample includes {n:,} respondents.")
    P("3.2 Measures", h2)
    P("Employment status (employed) is coded 1 if the respondent worked for pay in the reference week and 0 "
      "otherwise. Broadband access (broadband) equals 1 if the household has a fixed or mobile broadband "
      "subscription. Online job search (search_hours) is the self-reported number of hours spent searching for "
      "jobs online in a typical week.")
    P("Control variables include age (age) and its square, an indicator for female respondents (female), "
      "educational attainment in four categories (education), household income (household_income), and census "
      "region (region). Household income is log-transformed. The survey also provides a sampling weight "
      "(survey_weight).")
    P("4 Methods", h1)
    P("We estimate linear probability models of employment by ordinary least squares (OLS). The first "
      "specification regresses employed on broadband alone. The second specification adds the controls described "
      "above, including region fixed effects. We report heteroskedasticity-robust standard errors. We compare mean "
      "online job-search hours by broadband status and report 95% confidence intervals. Analyses were conducted "
      "in Python using statsmodels.")
    P("5 Results", h1)
    P(f"Table 1 describes the analytic sample by broadband status. Employment is higher among respondents with "
      f"broadband ({100 * emp1:.1f}% versus {100 * emp0:.1f}%). Respondents with broadband are also younger on "
      f"average and more likely to hold a bachelor's degree, which motivates the adjusted models.")

    def pct(x):
        return f"{100 * x:.1f}"

    t1 = [
        ["", "No broadband", "Broadband"],
        ["Respondents (N)", f"{desc['n'][0]:,}", f"{desc['n'][1]:,}"],
        ["Employed (%)", pct(emp0), pct(emp1)],
        ["Weekly online job-search hours (mean)", f"{sh0:.2f}", f"{sh1:.2f}"],
        ["Age (mean, years)", f"{desc['age'][0]:.1f}", f"{desc['age'][1]:.1f}"],
        ["Female (%)", pct(desc['female'][0]), pct(desc['female'][1])],
        ["Bachelor's degree or higher (%)", pct(desc['ba_plus'][0]), pct(desc['ba_plus'][1])],
        ["Household income (median, $)", f"{desc['median_income'][0]:,.0f}", f"{desc['median_income'][1]:,.0f}"],
    ]
    P("Table 1. Descriptive statistics by household broadband access", caption)
    tbl = Table(t1, colWidths=[3.1 * inch, 1.3 * inch, 1.3 * inch])
    tbl.setStyle(TableStyle([
        ("FONT", (0, 0), (-1, -1), "Times-Roman", 9.5), ("FONT", (0, 0), (-1, 0), "Times-Bold", 9.5),
        ("LINEABOVE", (0, 0), (-1, 0), 0.8, colors.black), ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.black),
        ("LINEBELOW", (0, -1), (-1, -1), 0.8, colors.black), ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
    ]))
    s.append(tbl)
    P("Note: Analytic sample of respondents aged 25 to 64 with complete covariates.", note)

    P(f"Table 2 presents the regression estimates. Without controls, broadband access is associated with a "
      f"{100 * b1:.1f} percentage point higher probability of employment (column 1). After adding demographic, "
      f"economic and regional controls, the estimate falls to {100 * b2:.1f} percentage points but remains "
      f"statistically significant (column 2). These results support H1.")
    t2 = [
        ["", "(1)", "(2)"],
        ["Broadband access", f"{b1:.3f}{stars(p1)}", f"{b2:.3f}{stars(p2)}"],
        ["", f"({se1:.3f})", f"({se2:.3f})"],
        ["Controls", "No", "Yes"],
        ["Region fixed effects", "No", "Yes"],
        ["Observations", f"{int(m1.nobs):,}", f"{int(m2.nobs):,}"],
        ["R-squared", f"{m1.rsquared:.3f}", f"{m2.rsquared:.3f}"],
    ]
    P("Table 2. Linear probability models of employment on broadband access", caption)
    tbl2 = Table(t2, colWidths=[3.1 * inch, 1.3 * inch, 1.3 * inch])
    tbl2.setStyle(TableStyle([
        ("FONT", (0, 0), (-1, -1), "Times-Roman", 9.5), ("FONT", (0, 0), (-1, 0), "Times-Bold", 9.5),
        ("LINEABOVE", (0, 0), (-1, 0), 0.8, colors.black), ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.black),
        ("LINEBELOW", (0, -1), (-1, -1), 0.8, colors.black), ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
    ]))
    s.append(tbl2)
    P("Note: Dependent variable is employed (1 = worked for pay in the reference week). Robust standard errors "
      "in parentheses. Controls are age, age squared, female, education categories and log household income. "
      "*** p<0.01, ** p<0.05, * p<0.1.", note)

    P(f"Figure 1 compares online job-search time. Respondents with broadband report {sh1:.1f} hours per week on "
      f"average, compared with {sh0:.1f} hours among those without broadband, consistent with H2.")
    d = Drawing(5.6 * inch, 2.3 * inch)
    bc = VerticalBarChart()
    bc.x, bc.y, bc.height, bc.width = 70, 30, 120, 260
    bc.data = [[sh0, sh1]]
    bc.categoryAxis.categoryNames = ["No broadband", "Broadband"]
    bc.valueAxis.valueMin, bc.valueAxis.valueMax, bc.valueAxis.valueStep = 0, 4, 1
    bc.bars[0].fillColor = colors.HexColor("#4a6fa5")
    bc.barWidth = 30
    d.add(bc)
    for i, k in enumerate([0, 1]):
        lo, hi = ci[k]
        x = bc.x + bc.width * (i + 0.5) / 2
        y_lo = bc.y + bc.height * lo / 4
        y_hi = bc.y + bc.height * hi / 4
        d.add(Line(x, y_lo, x, y_hi, strokeWidth=1))
        d.add(Line(x - 5, y_hi, x + 5, y_hi, strokeWidth=1))
        d.add(Line(x - 5, y_lo, x + 5, y_lo, strokeWidth=1))
    d.add(String(10, 90, "Hours", fontSize=8))
    s.append(d)
    P("Figure 1. Mean weekly hours spent searching for jobs online, by household broadband access, with 95% "
      "confidence intervals", caption)

    P("6 Discussion and Limitations", h1)
    P("Broadband access is associated with higher employment among rural adults, and with more intensive online "
      "job search. Several limitations apply. First, the data are cross-sectional, so we cannot rule out that "
      "employment leads households to subscribe to broadband rather than the reverse. Second, unobserved factors "
      "such as local labor demand may influence both broadband adoption and employment, which could bias the "
      "estimates. Third, job-search time is self-reported and may be measured with error. The results should be "
      "interpreted as associations rather than causal effects. Future research should use panel data or the "
      "staggered rollout of broadband infrastructure.")
    P("7 Data and Code Availability", h1)
    P("The survey extract (rural_broadband_survey.csv), a codebook and the analysis script are provided as "
      "supplementary materials with this sample paper.")
    P("References", h1)
    P("Example, A. (2021). Search costs and rural labor markets. Journal of Illustrative Studies, 4(2), 1–20. "
      "[fictional reference]", note)
    P("Placeholder, B. (2022). Connectivity and opportunity. Sample Policy Review, 9(1), 33–51. "
      "[fictional reference]", note)

    doc = SimpleDocTemplate(str(path), pagesize=letter, leftMargin=0.9 * inch, rightMargin=0.9 * inch,
                            topMargin=0.8 * inch, bottomMargin=0.8 * inch,
                            title="Broadband Access and Employment Among Rural Adults (SAMPLE, fictional)",
                            author="Open Research Studio sample (fictional authors)")
    doc.build(s)


CODEBOOK = """# Codebook — Rural Connectivity and Work Survey (SIMULATED sample data)

These data are simulated for demonstration. They do not describe real people.

| Variable | Description | Values |
|---|---|---|
| respondent_id | Respondent identifier | R00001 ... |
| region | Census region of residence | Northeast, Midwest, South, West |
| age | Age in years at interview | 18-80 |
| female | Respondent is female | 1 = yes, 0 = no |
| education | Highest educational attainment | Less than high school; High school; Some college; Bachelor's or higher |
| household_income | Annual household income in US dollars | 0 or more; blank = not reported |
| broadband | Household has a fixed or mobile broadband subscription | 1 = yes, 0 = no |
| employed | Worked for pay in the reference week | 1 = yes, 0 = no |
| search_hours | Hours per week spent searching for jobs online (self-reported) | 0-30 |
| remote_any | Worked remotely at least one day in the past month | 1 = yes, 0 = no |
| survey_weight | Sampling weight | positive number |
"""

AUTHORS_SCRIPT = '''"""Analysis script for the SAMPLE paper (fictional authors). Reproduces Tables 1-2.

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
'''


# ---------------------------------------------------------------------------------------------
# 3. Simulated school-district panel for "Explore a Dataset"
# ---------------------------------------------------------------------------------------------

def make_districts(seed: int = 7, n_districts: int = 420) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    years = list(range(2015, 2023))
    region = rng.choice(["Northeast", "Midwest", "South", "West"], size=n_districts, p=[0.18, 0.27, 0.35, 0.20])
    locale = rng.choice(["City", "Suburb", "Town", "Rural"], size=n_districts, p=[0.16, 0.27, 0.2, 0.37])
    base_low_income = np.clip(rng.normal(45, 17, n_districts) + pd.Series(locale).map(
        {"City": 12, "Suburb": -10, "Town": 3, "Rural": 2}).to_numpy(), 3, 97)
    enroll_base = np.exp(rng.normal(7.6, 1.0, n_districts) + pd.Series(locale).map(
        {"City": 1.4, "Suburb": 0.7, "Town": -0.2, "Rural": -0.8}).to_numpy())
    spend_base = rng.normal(12500, 2200, n_districts) + pd.Series(region).map(
        {"Northeast": 3500, "Midwest": 0, "South": -1600, "West": 300}).to_numpy()
    dist_effect = rng.normal(0, 3.0, n_districts)
    rows = []
    for i in range(n_districts):
        for y in years:
            t = y - 2015
            covid = 1 if y in (2020, 2021) else 0
            low_inc = float(np.clip(base_low_income[i] + rng.normal(0, 2.5) + 0.4 * t, 1, 99))
            enroll = int(max(80, enroll_base[i] * (1 + rng.normal(0, 0.03)) * (1 - 0.006 * t)))
            spend = spend_base[i] * (1.025 ** t) + rng.normal(0, 400)
            str_ratio = float(np.clip(rng.normal(16 - 0.00008 * (spend - 12000), 1.6), 9, 28))
            absence = float(np.clip(9 + 0.17 * low_inc + 9 * covid + 3 * (y == 2022) + rng.normal(0, 3), 1, 60))
            grad = float(np.clip(92 - 0.16 * low_inc - 0.22 * (absence - 15) + 0.00035 * (spend - 12000)
                                 + dist_effect[i] + 0.35 * t - 1.2 * covid + rng.normal(0, 2.2), 45, 100))
            math = float(np.clip(68 - 0.42 * low_inc - 9 * covid - 4 * (y == 2022) + 0.5 * dist_effect[i]
                                 + rng.normal(0, 4.5), 3, 98))
            rows.append({
                "district_id": f"D{i + 1:04d}", "year": y, "region": region[i], "locale": locale[i],
                "enrollment": enroll, "pct_low_income": round(low_inc, 1),
                "per_pupil_spending": round(spend, 0), "student_teacher_ratio": round(str_ratio, 1),
                "chronic_absence_pct": round(absence, 1), "math_proficiency_pct": round(math, 1),
                "grad_rate": round(grad, 1), "title1": "Yes" if low_inc > 40 else "No",
            })
    df = pd.DataFrame(rows)
    # Realistic data-quality problems (documented in the sample project description):
    idx = rng.choice(len(df), size=14, replace=False)
    df.loc[idx, "grad_rate"] = 999.0  # missing-data code
    early = df.year.isin([2015, 2016]).to_numpy()
    df.loc[early & (rng.random(len(df)) < 0.55), "chronic_absence_pct"] = np.nan  # not collected early on
    df.loc[rng.random(len(df)) < 0.02, "math_proficiency_pct"] = np.nan
    rural_rows = df.index[df.locale == "Rural"]
    bad = rng.choice(rural_rows, size=60, replace=False)
    df.loc[bad[:40], "locale"] = "rural"
    df.loc[bad[40:], "locale"] = "Rural "
    df["per_pupil_spending"] = df["per_pupil_spending"].map(lambda v: f"{v:.0f}")
    txt = rng.choice(len(df), size=25, replace=False)
    df.loc[txt, "per_pupil_spending"] = df.loc[txt, "per_pupil_spending"].map(lambda v: f"{int(v):,}")
    dups = df.sample(8, random_state=3)
    df = pd.concat([df, dups]).sort_values(["district_id", "year"]).reset_index(drop=True)
    return df


def main() -> None:
    survey = make_survey()
    survey.to_csv(ASSETS / "rural_broadband_survey.csv", index=False)
    res = authors_pipeline(survey)
    make_pdf(res, ASSETS / "rural_broadband_paper.pdf")
    (ASSETS / "rural_broadband_codebook.md").write_text(CODEBOOK)
    (ASSETS / "rural_broadband_analysis.py").write_text(AUTHORS_SCRIPT)
    districts = make_districts()
    districts.to_csv(ASSETS / "district_indicators.csv", index=False)
    m1, m2 = res["m1"], res["m2"]
    print("survey rows", len(survey), "analytic N", res["n"])
    print("m1 broadband", round(m1.params["broadband"], 4), round(m1.bse["broadband"], 4), round(m1.rsquared, 4))
    print("m2 broadband", round(m2.params["broadband"], 4), round(m2.bse["broadband"], 4), round(m2.rsquared, 4))
    print("districts rows", len(districts))


if __name__ == "__main__":
    main()
