"""Browser run-through of both workflows. Prints each step; exits non-zero on the first failure.

Run it through scripts/e2e.sh, which serves an isolated snapshot of a commit with an empty workspace.
Environment: ORS_BASE (server URL), ORS_SHOTS (screenshot folder). Needs Python Playwright and Google Chrome.
"""
import os
import re
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

import signin  # e2e/signin.py: signs in first when ORS_E2E_PASSWORD is set

B = os.environ.get("ORS_BASE", "http://127.0.0.1:8765")
OUT = os.environ.get("ORS_SHOTS", "/tmp/ors-shots") + "/"
Path(OUT).mkdir(parents=True, exist_ok=True)
A = str(Path(__file__).resolve().parents[1] / "backend" / "app" / "samples" / "assets") + "/"
with sync_playwright() as pw:
    br = pw.chromium.launch(channel="chrome", headless=True)
    pg = br.new_page(viewport={"width": 1400, "height": 950})
    COOKIE = signin.session_cookie(B)
    signin.add_to(pg.context, B, COOKIE)
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)

    # ---------- dataset flow
    pg.goto(B + "/"); pg.get_by_role("link", name="Explore your data").click()
    pg.get_by_label("Project name").fill("My district data")
    pg.set_input_files("input[type=file]", A + "district_indicators.csv")
    pg.get_by_role("button", name="Create project & profile data").click()
    pg.wait_for_url("**/datasets/**"); print("1 dataset project created")
    expect(pg.get_by_text("Data-quality checks")).to_be_visible(timeout=30000)
    expect(pg.locator(".next-step")).to_contain_text("Ask your first question"); print("2 profile + next step: ask your first question")
    expect(pg.get_by_role("tab")).to_have_count(5)
    expect(pg.get_by_role("tab", name=re.compile("Notes"))).to_be_visible(); print("3 four dataset steps + notes")
    pg.get_by_role("button", name="Raw rows").click(); expect(pg.get_by_text("Random sample (100)")).to_be_visible(); print("4 raw rows inside the profile")
    pg.get_by_role("button", name="Summary & columns").click()
    pg.locator("tr.col-row").filter(has_text="year").first.click()
    pg.get_by_label("Type").select_option("categorical")
    expect(pg.get_by_text("Corrected by you", exact=True)).to_be_visible(timeout=10000)
    pg.screenshot(path=OUT + "e2e_type_fix.png")
    pg.get_by_role("button", name=re.compile("Reset to inferred")).click()
    expect(pg.get_by_text("Corrected by you", exact=True)).to_have_count(0, timeout=10000); print("5 column type corrected, then reset")
    pg.keyboard.press("Escape")
    pg.get_by_label("Rename project or edit its description").click()
    pg.get_by_label("Project name").fill("Renamed district data"); pg.get_by_role("button", name="Save", exact=True).click()
    expect(pg.get_by_role("heading", level=1)).to_have_text("Renamed district data")
    expect(pg.locator(".crumbs")).to_contain_text("Renamed district data"); print("6 project renamed (title + breadcrumb)")
    pg.get_by_role("tab", name="Question").click()
    pg.get_by_label("Research question").fill("Does chronic absence reduce graduation rates?")
    pg.get_by_role("button", name="Check question").click()
    expect(pg.get_by_text("This question asks about cause and effect")).to_be_visible(timeout=15000); print("7 causal warning shown")
    expect(pg.locator(".next-step")).to_contain_text("Review and approve the analysis plan")
    pg.locator(".next-step").get_by_role("button", name="Review the plan").click()
    expect(pg.get_by_text("Generated analysis code")).to_be_visible(timeout=15000); print("8 next step opens the plan")
    pg.get_by_text("I reviewed the variables").click()
    pg.get_by_role("button", name="Approve plan").click()
    pg.get_by_role("button", name="Run in sandbox").click(timeout=15000)
    # The results' own heading (exact: the empty state's sentence also mentions a plain-language summary).
    expect(pg.get_by_text("Plain-language summary", exact=True)).to_be_visible(timeout=60000)
    assert "/datasets/" in pg.url and "step=results" in pg.url, pg.url
    print("9 run results shown inside the project:", pg.url.split("8765")[-1][:60])
    card = pg.locator(".next-actions-card")
    expect(card).to_contain_text("Take it further")
    pg.screenshot(path=OUT + "e2e_ds_results.png", full_page=True)
    card.get_by_role("link", name="Edit the plan and rerun").click()
    expect(pg.get_by_text("Generated analysis code")).to_be_visible(timeout=15000); print("10 'What next' leads back to the plan")
    pg.goto(pg.url.split("?")[0] + "?step=data"); expect(pg.get_by_text("Random sample (100)")).to_be_visible(); print("11 old ?step=data link opens raw rows")

    # ---------- paper flow
    pg.goto(B + "/papers/new")
    pg.set_input_files("input[type=file]", [A + "rural_broadband_paper.pdf", A + "rural_broadband_survey.csv"])
    pg.get_by_role("button", name="Create project & build walkthrough").click()
    # The new project's own page (not /papers/new, where the form is), so the clean-up below deletes the right one.
    pg.wait_for_url(re.compile(r"/papers/(?!new\b)[0-9a-f]+")); print("12 paper project created")
    paper_id = pg.url.split("/papers/")[1].split("?")[0]
    expect(pg.get_by_role("heading", name="At a glance")).to_be_visible(timeout=60000)
    expect(pg.locator(".next-step")).to_contain_text("Choose a result to reproduce", timeout=10000)
    print("13 next step:", pg.locator(".next-step .next-title").inner_text())
    pg.get_by_role("tab", name="Replication guide").click()
    step = pg.locator(".step").filter(has_text="How should they be handled before taking logs").first
    step.get_by_text("Use log(1 + x) and keep zeros").click()
    pg.get_by_role("button", name="Save guide").click()
    expect(pg.get_by_text("You have unsaved changes to the guide.")).to_have_count(0, timeout=10000); print("14 decision made in the guide and saved")
    pg.get_by_role("tab", name="Reproduce").click()
    pg.get_by_role("button", name="Plan reproduction").nth(1).click()
    expect(pg.get_by_role("heading", name=re.compile("Researcher decisions"))).to_be_visible(timeout=15000)
    expect(pg.get_by_text("From your guide")).to_be_visible()
    expect(pg.get_by_label("Use log(1 + x) and keep zeros")).to_be_checked(); print("15 plan pre-filled with the guide's decision")
    pg.screenshot(path=OUT + "e2e_repro_prefill.png", full_page=True)
    pg.get_by_text("I reviewed the variables").click()
    pg.get_by_role("button", name="Approve plan").click()
    pg.get_by_role("button", name="Run in sandbox").click(timeout=15000)
    pg.wait_for_url("**/runs/**")
    expect(pg.locator(".verdict-hero")).to_be_visible(timeout=60000)
    verdict = pg.locator(".verdict-hero .big").inner_text()
    print("16 verdict with log(1+x):", verdict)
    expect(pg.locator(".next-actions-card")).to_be_visible()
    print("17 run 'What next':", pg.locator(".next-actions-card .next-title").inner_text())
    pg.locator(".crumbs").get_by_role("link").nth(2).click()
    expect(pg.locator(".next-step")).to_be_visible(timeout=10000)
    print("18 project next step after the run:", pg.locator(".next-step .next-title").inner_text())

    # ---------- regression checks from earlier phases
    pg.goto(B + "/workspace"); pg.wait_for_timeout(800)
    before = pg.get_by_role("button", name="Delete Renamed district data").count()
    pg.get_by_role("button", name="Delete Renamed district data").first.click()
    pg.get_by_role("button", name="Delete project and files").click()
    expect(pg.get_by_role("button", name="Delete Renamed district data")).to_have_count(before - 1, timeout=10000); print("19 project deleted")
    pg.goto(B + "/"); pg.wait_for_load_state("networkidle"); pg.keyboard.press("/"); pg.keyboard.type("broadband"); expect(pg.get_by_role("option").first).to_be_visible(); pg.keyboard.press("Enter")
    pg.wait_for_url("**/papers/**"); print("20 search + Enter navigates")
    pg.goto(B + "/nope"); expect(pg.get_by_role("heading", name="Page not found")).to_be_visible(); print("21 404 page")
    m = br.new_page(viewport={"width": 390, "height": 844}); signin.add_to(m.context, B, COOKIE); m.goto(B + "/"); m.get_by_label("Open menu").click()
    m.locator(".sidebar").get_by_role("link", name="Run history").click(); m.wait_for_url("**/runs")
    expect(m.locator(".sidebar.open")).to_have_count(0); print("22 mobile menu navigates and closes")
    pg.request.delete(f"{B}/api/projects/{paper_id}")  # leave the workspace as we found it
    br.close()
    print("Console errors:", errs or "none")
    if errs:
        raise SystemExit(1)
