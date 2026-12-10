"""Explorable report (7.3): one self-contained HTML file in which a reader switches a decision to its alternative and
sees that variant's precomputed result.

Built from runs that already exist: a reproduction's decision variants ("Try the other decisions") or a dataset
analysis's robustness sweep. Only aggregate values go in the file (the numbers the runs recorded), never rows of data.
The page needs no network: its styles and its one script are inline, and its Content-Security-Policy allows only that
script (by hash) and nothing else to load.
"""
from __future__ import annotations

import base64
import hashlib
import html
import json
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Plan, Project, Run
from .execution import second_way

FINISHED = {"succeeded", "failed", "not_executed"}


def _latest(db: Session, plan: Plan) -> Run | None:
    runs = db.scalars(select(Run).where(Run.plan_id == plan.id).order_by(Run.created_at.desc())).all()
    return next((r for r in runs if r.status in FINISHED), None)


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _cc(run: Run) -> str:
    cc = (run.outputs or {}).get("crosscheck") or {}
    return cc.get("summary") or ""


def _reproduction(db: Session, run: Run, plan: Plan) -> dict:
    from .variants import _choices, _label, _open_decisions, _short_label, base_of, proposed_specs

    base, members = base_of(db, plan)
    decs = _open_decisions(base.data)
    base_run = _latest(db, base)
    variants: dict[str, dict] = {}
    for p in members:
        r = _latest(db, p)
        if r is None:
            continue
        ch = {k: str(v) for k, v in _choices(p, decs).items()}
        key = json.dumps(sorted(ch.items()))
        if key in variants and not (p.id == base.id or (not variants[key]["is_base"]
                                                         and r.created_at > variants[key]["_at"])):
            continue
        cmp = r.comparison or {}
        rows = cmp.get("rows") or []
        variants[key] = {
            "choices": ch, "is_base": p.id == base.id, "run_id": r.id, "run_status": r.status, "_at": r.created_at,
            "plan": f"{p.title} (v{p.version})", "verdict": cmp.get("verdict"), "summary": cmp.get("summary") or "",
            "n_matched": cmp.get("n_matched"), "n_checked": cmp.get("n_checked"),
            "values": {x["key"]: _num(x.get("computed")) for x in rows},
            "status": {x["key"]: ("disputed" if x.get("disputed") else x.get("status")) for x in rows},
            "crosscheck": _cc(r)}
    ref = base_run or run
    values = [{"key": x["key"], "label": x.get("label") or second_way.label(x["key"], "reproduction"),
               "reference": x.get("reported_raw") if x.get("reported_raw") is not None else x.get("reported"),
               "tolerance": (x.get("tolerance") or {}).get("label") or "",
               "where": ((f"{(x.get('source') or {}).get('label')}, p. {(x.get('source') or {}).get('page')}")
                         if (x.get("source") or {}).get("page") else "")}
              for x in (ref.comparison or {}).get("rows") or []]
    target = (plan.data.get("target") or {})
    mode = proposed_specs(base.data)[0]
    return {
        "kind": "reproduction", "title": f"{target.get('label', 'Result')}: {target.get('title', '')}".strip(": "),
        "reference_name": "Paper",
        "decisions": [{"id": d["id"], "short": _short_label(d), "question": d.get("question", ""),
                       "evidence": d.get("evidence_original", d.get("evidence")) or "",
                       "options": [{"value": str(o["value"]), "label": o.get("label") or _label(d, o["value"])}
                                   for o in d.get("options") or []],
                       "base": str(d["choice"])} for d in decs],
        "mode": "every combination" if mode == "all" else "one decision at a time",
        "values": values,
        "variants": [{k: v for k, v in x.items() if k != "_at"} for x in variants.values()],
        "start": {k: str(v) for k, v in _choices(plan, decs).items()},
    }


def _analysis(db: Session, run: Run, plan: Plan) -> dict:
    from .datasets import sweep

    primary = db.get(Plan, plan.data["variant_of"]) if (plan.data or {}).get("variant_of") else plan
    s = sweep.summary(db, primary, None)
    prun = _latest(db, primary)
    rows = [r for r in s["variants"] if r.get("choice") and r.get("run")]
    decisions = [{"id": r["choice"]["id"], "short": r["choice"]["label"], "question": "", "evidence": "",
                  "options": [{"value": "primary", "label": r["choice"]["primary"] + " (as planned)"},
                              {"value": "variant", "label": r["choice"]["variant"]}],
                  "base": "primary"} for r in rows]
    ids = [d["id"] for d in decisions]

    def vals(values: dict, n_used) -> dict:
        out = {k: _num(v.get("value")) for k, v in values.items()}
        out["Rows used"] = _num(n_used)
        return out
    variants = []
    if prun is not None:
        variants.append({"choices": {i: "primary" for i in ids}, "is_base": True, "run_id": prun.id,
                         "run_status": prun.status, "plan": f"{primary.title} (v{primary.version})",
                         "values": vals(s["primary"]["values"], s["primary"]["n_used"]), "status": {},
                         "crosscheck": _cc(prun), "summary": "The analysis as planned."})
    for r in rows:
        rr = db.get(Run, r["run"]["id"])
        holds = r.get("holds") or {}
        variants.append({
            "choices": {i: ("variant" if i == r["choice"]["id"] else "primary") for i in ids}, "is_base": False,
            "run_id": r["run"]["id"], "run_status": r["run"]["status"],
            "plan": f"{r['choice']['label']}: {r['choice']['variant']}", "values": vals(r["values"], r["n_used"]),
            "status": {k: ("holds" if h else "does not hold" if h is False else "") for k, h in holds.items()},
            "crosscheck": _cc(rr) if rr else "", "error": r.get("error"),
            "summary": ("Changed nothing: the same rows, estimates and p-values." if r.get("unchanged") else "")})
    keys = list(s["primary"]["values"]) + ["Rows used"]
    return {
        "kind": "analysis", "title": primary.title, "reference_name": "As planned",
        "decisions": decisions, "mode": "one choice at a time", "rule": s.get("rule", ""),
        "values": [{"key": k, "label": k, "reference": None, "tolerance": "", "where": ""} for k in keys],
        "variants": variants,
        # From a variant's own run, the file opens on that variant.
        "start": {i: ("variant" if i == ((plan.data or {}).get("sweep_choice") or {}).get("id") and plan.id != primary.id
                      else "primary") for i in ids},
    }


def data_for(db: Session, run: Run) -> dict:
    plan = db.get(Plan, run.plan_id) if run.plan_id else None
    if plan is None or run.code_origin == "uploaded":
        raise ValueError("An explorable report is made from the workbench's own runs of a plan.")
    data = _reproduction(db, run, plan) if run.kind == "reproduction" else _analysis(db, run, plan)
    project = db.get(Project, run.project_id)
    data.update({"project": project.title if project else "", "run_id": run.id,
                 "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")})
    return data


SCRIPT = r"""
(function () {
  "use strict";
  var D = JSON.parse(document.getElementById("data").textContent);
  var state = Object.assign({}, D.start);
  function el(tag, attrs, kids) {
    var e = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) { if (k === "text") e.textContent = attrs[k]; else e.setAttribute(k, attrs[k]); });
    (kids || []).forEach(function (c) { if (c) e.appendChild(c); });
    return e;
  }
  function fmt(v) {
    if (v === null || v === undefined) return "—";
    if (typeof v !== "number") return String(v);
    var a = Math.abs(v);
    if (a !== 0 && (a < 1e-4 || a >= 1e7)) return v.toExponential(3);
    if (Number.isInteger(v)) return v.toLocaleString("en-US");
    return Number(v.toPrecision(5)).toString();
  }
  function same(a, b) { return Object.keys(a).every(function (k) { return a[k] === b[k]; }); }
  function current() { return D.variants.filter(function (v) { return same(v.choices, state); })[0] || null; }
  function base() { return D.variants.filter(function (v) { return v.is_base; })[0] || null; }
  document.getElementById("interactive").hidden = false;
  var form = document.getElementById("decisions");
  form.addEventListener("submit", function (e) { e.preventDefault(); });
  D.decisions.forEach(function (d) {
    var fs = el("fieldset", {}, [el("legend", { text: d.short })]);
    if (d.question) fs.appendChild(el("p", { class: "q", text: d.question + (d.evidence ? " (" + d.evidence + ")" : "") }));
    d.options.forEach(function (o) {
      var id = "o-" + d.id + "-" + o.value;
      var input = el("input", { type: "radio", name: d.id, id: id, value: o.value });
      if (state[d.id] === o.value) input.checked = true;
      input.addEventListener("change", function () { state[d.id] = o.value; render(); });
      var note = el("span", { class: "muted small", "data-dec": d.id, "data-val": o.value });
      fs.appendChild(el("div", { class: "opt" }, [input, el("label", { for: id, text: o.label + (o.value === d.base ? " — as planned" : "") }), note]));
    });
    form.appendChild(fs);
  });
  if (!D.decisions.length) form.appendChild(el("p", { class: "muted", text: "No variants were run for this result, so there is nothing to switch." }));
  function marks() {  // which options lead to a combination that was not run, given the other choices
    Array.prototype.forEach.call(document.querySelectorAll("span[data-dec]"), function (n) {
      var t = Object.assign({}, state); t[n.getAttribute("data-dec")] = n.getAttribute("data-val");
      n.textContent = D.variants.some(function (v) { return same(v.choices, t); }) ? "" : " (not run with the other choices)";
    });
  }
  function render() {
    marks();
    var v = current(), b = base();
    var head = document.getElementById("current");
    head.textContent = "";
    if (!v) {
      head.appendChild(el("p", { class: "missing", text: "This combination was not computed. The workbench ran " + D.mode + "; choose another combination." }));
    } else {
      head.appendChild(el("p", {}, [el("strong", { text: v.is_base ? "As planned" : "Exploratory variant" }), document.createTextNode(" — " + v.plan + " (run " + v.run_id + ")")]));
      if (v.summary) head.appendChild(el("p", { text: v.summary }));
      if (v.run_status !== "succeeded") head.appendChild(el("p", { class: "missing", text: "This run did not complete" + (v.error ? ": " + v.error : ".") }));
      if (v.crosscheck) head.appendChild(el("p", { class: "muted", text: "Computed two ways: " + v.crosscheck }));
    }
    var tb = document.getElementById("rows");
    tb.textContent = "";
    D.values.forEach(function (x) {
      var ref = D.kind === "reproduction" ? x.reference : (b ? b.values[x.key] : null);
      var cur = v ? v.values[x.key] : undefined;
      var st = v && v.status ? (v.status[x.key] || "") : "";
      var stText = { match: "match", mismatch: "mismatch", not_checked: "not checked", disputed: "computations differ" }[st] || st;
      tb.appendChild(el("tr", {}, [
        el("th", { scope: "row", text: x.label }, x.where ? [el("div", { class: "muted small", text: x.where })] : []),
        el("td", { class: "num", text: fmt(ref) }),
        el("td", { class: "num", text: v ? fmt(cur) : "—" }),
        el("td", { text: stText + (x.tolerance && D.kind === "reproduction" && v ? " (" + x.tolerance + ")" : "") })]));
    });
    document.getElementById("live").textContent = v ? ("Showing " + (v.is_base ? "the result as planned" : "an exploratory variant") + ".") : "This combination was not computed.";
  }
  render();
})();
"""

STYLE = """
:root { color-scheme: light; --ink: #1d2433; --muted: #5b6474; --line: #e3e7ef; --accent: #6d4fe0; --warn: #8a5a10; }
body { font: 15px/1.55 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; color: var(--ink); background: #f5f7fb;
       margin: 0; padding: 24px; }
main { max-width: 980px; margin: 0 auto; background: #fff; border-radius: 18px; padding: 24px 28px; border: 1px solid var(--line); }
h1 { font-size: 22px; margin: 0 0 4px; } h2 { font-size: 16px; margin: 24px 0 8px; }
.badge { display: inline-block; background: #fff4e0; color: var(--warn); border-radius: 999px; padding: 2px 10px; font-size: 12px; font-weight: 600; }
.muted { color: var(--muted); } .small { font-size: 12.5px; } .q { margin: 2px 0 6px; color: var(--muted); font-size: 13px; }
fieldset { border: 1px solid var(--line); border-radius: 12px; padding: 10px 14px; margin: 0 0 10px; }
legend { font-weight: 650; padding: 0 4px; } .opt { margin: 3px 0; } .opt input { margin-right: 8px; accent-color: var(--accent); }
table { border-collapse: collapse; width: 100%; } th, td { text-align: left; padding: 7px 10px; border-bottom: 1px solid var(--line); vertical-align: top; }
thead th { font-size: 12px; color: var(--muted); } td.num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
.missing { color: var(--warn); font-weight: 600; } .wrap { overflow-x: auto; }
.callout { background: #f7f8fa; border: 1px solid var(--line); border-radius: 12px; padding: 10px 14px; margin: 12px 0; }
@media (max-width: 600px) { body { padding: 8px; } main { padding: 16px; } }
"""


def render(data: dict) -> str:
    """The HTML file. All text is escaped; the data travels as JSON in a non-executable script element."""
    payload = json.dumps(data, ensure_ascii=False, default=str).replace("</", "<\\/").replace("<!--", "<\\!--")
    digest = base64.b64encode(hashlib.sha256(SCRIPT.encode()).digest()).decode()
    esc = html.escape
    title = esc(data.get("title") or "Result")
    is_rep = data["kind"] == "reproduction"
    # Without the script: every precomputed variant in one static table.
    static_rows = []
    if is_rep:
        static_rows.append("<tr><th scope=row>Printed in the paper</th>" + "".join(
            f"<td class=num>{esc(str(x['reference'])) if x['reference'] is not None else '—'}</td>"
            for x in data["values"]) + "</tr>")
    for v in data["variants"]:
        picks = "; ".join(f"{d['short']}: " + next((o["label"] for o in d["options"] if o["value"] == v["choices"].get(d["id"])),
                                                   v["choices"].get(d["id"], "")) for d in data["decisions"])
        cells = "".join(f"<td class=num>{esc(str(v['values'].get(x['key'])) if v['values'].get(x['key']) is not None else '—')}</td>"
                        for x in data["values"])
        static_rows.append(f"<tr><th scope=row>{'As planned' if v['is_base'] else 'Variant'}: {esc(picks) or '—'}</th>{cells}</tr>")
    static = (f"<div class=wrap><table><thead><tr><th>Combination</th>"
              + "".join(f"<th>{esc(x['label'])}</th>" for x in data["values"]) + "</tr></thead><tbody>"
              + "".join(static_rows) + "</tbody></table></div>")
    ref_head = esc(data.get("reference_name") or "Reference")
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'sha256-{digest}'; img-src 'none'; connect-src 'none'; form-action 'none'; base-uri 'none'">
<title>Explorable report — {title}</title>
<style>{STYLE}</style></head>
<body><main>
<p class="muted small">{esc(data.get('project') or '')} · Open Research Studio · generated {esc(data['generated_at'])} from run {esc(data['run_id'])}</p>
<h1>{title}</h1>
<p><span class="badge">Exploratory</span> Every result in this file was computed in advance by the workbench; switching
a {'decision' if is_rep else 'choice'} shows that run's result. The variants were not planned, so they show how much the
result depends on these choices, not a better analysis. {'Values are compared with the paper within the tolerance shown.' if is_rep else esc(data.get('rule') or '')}</p>
<div class="callout small">This file holds only the numbers the runs recorded, never rows of data, and it loads nothing
from the internet. Variants were run {esc(data['mode'])}; combinations not run say so.</div>
<div id="interactive" hidden>
<h2>{'Decisions' if is_rep else 'Choices the plan settled'}</h2>
<form id="decisions"></form>
<h2>Result</h2>
<div id="current" aria-live="polite"></div>
<div class="wrap"><table><caption class="muted small" style="text-align:left;caption-side:top">The selected combination beside {'the paper' if is_rep else 'the result as planned'}</caption>
<thead><tr><th>Value</th><th class="num">{ref_head}</th><th class="num">This combination</th><th>{'Against the paper' if is_rep else 'Conclusion'}</th></tr></thead>
<tbody id="rows"></tbody></table></div>
<p id="live" class="muted small" role="status"></p>
</div>
<noscript><h2>Every precomputed combination</h2>{static}</noscript>
</main>
<script type="application/json" id="data">{payload}</script>
<script>{SCRIPT}</script>
</body></html>
"""


def explorable_html(db: Session, run: Run) -> str:
    return render(data_for(db, run))
