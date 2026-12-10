import { useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api";
import { useAsyncAction } from "../hooks";
import type { Run, RunLite, SampleFlow, Verdict } from "../types";
import { Chart } from "./charts/Charts";
import { CodeView } from "./CodeView";
import { DataTable } from "./DataTable";
import { ExplainContext, ExplainDrawer, Explainable, type Excerpt } from "./Explain";
import { EvidenceBadge, Sources } from "./Evidence";
import { Icon } from "./Icon";
import { SweepPanel, SweepVariantCallout } from "./Sweep";
import { Callout, Disclosure, ErrorBox, fmtDate, fmtDateTime, fmtNum, keepWhole, Spinner, Tabs, utcTitle } from "./ui";

export const VERDICT: Record<Verdict, { label: string; cls: string; icon: string; help: string }> = {
  matched: { label: "Matched", cls: "ok", icon: "check", help: "Every compared value matches the paper within the stated tolerance." },
  partial: { label: "Partially matched", cls: "warn", icon: "alert", help: "Some compared values match; others do not." },
  not_matched: { label: "Did not match", cls: "bad", icon: "x", help: "None of the compared values match within tolerance." },
  could_not_check: { label: "Could not be checked", cls: "", icon: "help", help: "There was nothing to compare, or the run did not complete." },
};

export function StatusBadge({ run }: { run: Pick<RunLite, "status" | "mode"> }) {
  switch (run.status) {
    case "queued": return <span className="badge"><span className="pulse" />Queued</span>;
    case "running": return <span className="badge info"><span className="pulse" />Running</span>;
    case "succeeded": return <span className="badge ok"><Icon name="check" size={12} stroke={2.6} />Completed</span>;
    case "failed": return <span className="badge bad"><Icon name="x" size={12} stroke={2.6} />Failed</span>;
    case "not_executed": return <span className="badge outline"><Icon name="lock" size={12} />Not executed</span>;
  }
}

export function VerdictBadge({ verdict }: { verdict: Verdict | null | undefined }) {
  if (!verdict) return null;
  const v = VERDICT[verdict];
  return <span className={`badge ${v.cls}`} title={v.help}><Icon name={v.icon} size={12} stroke={2.4} />{v.label}</span>;
}

export function SandboxBadge({ run }: { run: Pick<RunLite, "sandbox" | "mode" | "status"> }) {
  if (run.mode === "demo" || run.status === "not_executed") return <span className="badge outline" title="Nothing was executed">Not executed</span>;
  if (!run.sandbox?.name) return null;
  return (
    <span className="badge outline" title={run.sandbox.description}>
      <Icon name="shield" size={12} />{run.sandbox.label}{run.sandbox.network_blocked ? " · no network" : ""}
    </span>
  );
}

const EXPORTS = [
  { fmt: "notebook", label: "Notebook (.ipynb)", icon: "book" },
  { fmt: "script", label: "Python script", icon: "code" },
  { fmt: "summary", label: "Run summary (.md)", icon: "paper" },
  { fmt: "results", label: "Results (.json)", icon: "table" },
  { fmt: "zip", label: "Everything (.zip)", icon: "download" },
  { fmt: "explorable", label: "Explorable report (.html)", icon: "layers" },
];

export function ExportMenu({ run }: { run: Run }) {
  return (
    <div className="row wrap" style={{ gap: 6 }}>
      {EXPORTS.filter((e) => run.code_origin !== "uploaded" || !["notebook", "script", "explorable"].includes(e.fmt)).map((e) => (
        <a key={e.fmt} className="btn sm" href={`/api/runs/${run.id}/export/${e.fmt}`}>
          <Icon name={e.icon} size={14} />{e.label}
        </a>
      ))}
    </div>
  );
}

const EV_WORD: Record<string, string> = { stated: "stated in the paper", supplement: "from supplementary material", user: "your decision", inferred: "inferred (not confirmed)" };

function Quote({ text, page }: { text: string; page?: number | null }) {
  const long = text.length > 160;
  return long
    ? <details className="tiny subtle flow-quote"><summary>“{text.slice(0, 150)}…”{page ? `, p. ${page}` : ""}</summary>“{text}”</details>
    : <div className="tiny subtle">“{text}”{page ? `, p. ${page}` : ""}</div>;
}

/** The paper's stated sample sizes beside this run's row counts after each step, and where they first diverge. */
function SampleFlowPanel({ flow }: { flow: SampleFlow }) {
  const e = flow.explanation;
  const signed = (d: number) => `${d > 0 ? "+" : "−"}${Math.abs(d).toLocaleString()}`;
  return (
    <section className="card card-pad stack" role="region" aria-labelledby="sample-flow-title">
      <div className="row between wrap"><h3 id="sample-flow-title">Sample flow</h3>
        <span className="small subtle">{flow.n_stated ? `${flow.n_stated} step${flow.n_stated === 1 ? "" : "s"} with a count stated in the paper` : "The paper states no count for these steps"}</span></div>
      <div className="tiny subtle phone-only">The table scrolls sideways: the paper's counts and the differences are on the right.</div>
      <div className="table-wrap" style={{ boxShadow: "none" }}>
        <table className="table flow-table" aria-label="Rows after each step of building the analytic sample, beside the paper's stated counts">
          <thead><tr><th scope="col">Step</th><th scope="col" className="num">This run</th><th scope="col" className="num">Paper states</th><th scope="col" className="num">Difference</th></tr></thead>
          <tbody>{flow.rows.map((r, i) => (
            <tr key={i} className={i === flow.first_divergence ? "flow-first" : undefined}>
              <th scope="row" style={{ fontWeight: 400, textAlign: "left" }}>{r.step}{i === flow.first_divergence && <span className="badge bad" style={{ marginLeft: 6 }}>first difference</span>}
                {r.source && <Quote text={r.source.quote} page={r.source.page} />}</th>
              <td className="num">{r.rows == null ? "—" : r.rows.toLocaleString()}</td>
              <td className="num">{r.stated == null ? <span className="subtle">—<span className="sr-only"> no count stated</span></span> : r.stated.toLocaleString()}</td>
              <td className="num">{r.status === "match" ? <span className="badge ok"><Icon name="check" size={11} stroke={2.6} />same</span> : r.status === "mismatch" ? <strong style={{ color: "var(--bad)" }}>{signed(r.difference!)}</strong> : <span className="subtle">—<span className="sr-only"> nothing to compare</span></span>}</td>
            </tr>))}</tbody>
        </table>
      </div>
      {e ? (
        <Callout tone="warn" title={`The counts first differ at “${e.step}”: ${signed(e.difference)} rows`}>
          {e.load ? <div className="small">This run has {e.direction}. Every later count is affected, so compare the data first.</div> : <>
            <div className="small">This run has {e.direction}.{e.after ? ` Up to “${e.after}” the counts agree, so the difference arises in the steps after it:` : " The steps up to this point:"}</div>
            {e.acting.length > 0 && <ul className="clean small" style={{ marginTop: 6 }}>
              {e.acting.map((a, i) => (
                <li key={i}><strong>{a.text}</strong>{a.removed ? ` (removed ${a.removed.toLocaleString()} rows)` : a.removed === 0 && a.choice ? " (changes no row count here)" : ""}
                  {a.evidence && <span className="muted"> — {EV_WORD[a.evidence] ?? a.evidence}</span>}
                  {a.choice && <span className="muted">; current choice: {a.choice}{a.options?.length ? ` (options: ${a.options.join(" · ")})` : ""}</span>}
                  {a.quote && <Quote text={a.quote} />}</li>))}
            </ul>}
            {!!e.missing_restrictions?.length && <div className="small" style={{ marginTop: 6 }}>The paper also states {e.missing_restrictions.length === 1 ? "a restriction" : "restrictions"} that no step of the plan matched, perhaps missing from the plan:
              <ul className="clean small">{e.missing_restrictions.map((m, i) => <li key={i}><Quote text={m.quote} page={m.page} /> <span className="muted">(the paper's count: {m.n.toLocaleString()})</span></li>)}</ul></div>}
            <div className="small muted" style={{ marginTop: 6 }}>{e.difference > 0 ? "Change the step in the plan (add the restriction, or tighten the filter) and compare the counts again." : "Change the step in the plan (loosen or edit the filter, or the choice that drops rows) and compare the counts again."}
              {e.acting.some((a) => a.options?.length) ? " “Try the other decisions” also runs the alternatives of the choices listed above." : ""}</div>
          </>}
        </Callout>
      ) : flow.n_stated > 0 ? (
        <div className="small" style={{ color: "var(--ok)" }}><Icon name="check" size={13} /> The row counts match every count the paper states.</div>
      ) : null}
      {flow.unplaced.length > 0 && (
        <div className="small muted">Other counts the paper states, not tied to a step:
          <ul className="clean small">{flow.unplaced.map((u, i) => <li key={i}>{u.n.toLocaleString()} <Quote text={u.quote} page={u.page} /></li>)}</ul></div>
      )}
    </section>
  );
}

const stars = (n: number | null) => (n == null ? "?" : n === 0.5 ? "†" : n ? "*".repeat(n) : "none");

type Legend = NonNullable<Run["comparison"]["legend"]>;
function LegendText({ l }: { l?: Legend }) {
  if (!l) return null;
  if (l.table_has_stars === false) return <> The table prints no significance stars, so only the sign and the size are compared.</>;
  const levels = l.levels.filter((x) => x.stars > 0).map((x) => `${stars(x.stars)} p<${x.p}`).join(", ");
  if (l.assumed) return <> Significance bands use the conventional {levels}: no legend was found in the paper.</>;
  return <> Significance bands use the legend from {l.where_text ?? "the paper"} ({levels}).
    {l.source && <details className="flow-quote"><summary>Show the legend as printed</summary><q>{l.source}</q></details>}</>;
}

function robustText(r: NonNullable<Run["comparison"]["robustness"]>) {
  // Only the runs where a coefficient's conclusion could be judged count (services/papers/verdicts.py).
  const rows = Object.values(r.rows);
  if (!rows.length) return "";
  const nj = (x: (typeof rows)[number]) => x.n_judged ?? x.n;
  const judged = rows.filter((x) => nj(x) > 0);
  const tail = (r.n_running ? ` ${r.n_running} more still running.` : "") + (r.n_failed ? ` ${r.n_failed} failed and ${r.n_failed === 1 ? "is" : "are"} not counted.` : "");
  if (!judged.length) {
    return `Across ${r.n_runs} runs with different choices for the open decisions, the conclusion could not be judged (${rows.map((x) => `${x.label}: the sign agrees with the paper in ${x.same_sign} of ${x.n}`).join("; ")}).` + tail;
  }
  const held = judged.filter((x) => x.same_conclusion === nj(x));
  const not = judged.filter((x) => x.same_conclusion < nj(x)).map((x) => `${x.label} (${x.same_conclusion} of ${nj(x)})`);
  const partial = judged.filter((x) => nj(x) < x.n).length;
  return `Across ${r.n_runs} runs of this result with different choices for the open decisions (the base plan and its variants), `
    + `the conclusion holds in every run where it could be judged for ${held.length} of ${judged.length} coefficient${judged.length === 1 ? "" : "s"}`
    + (not.length ? `; not for ${not.join(", ")}` : "") + "."
    + (partial ? ` ${partial} could not be judged in every run.` : "")
    + (judged.length < rows.length ? ` Not judged in any run: ${rows.filter((x) => !judged.includes(x)).map((x) => x.label).join(", ")}.` : "") + tail;
}

/** The second verdict for one coefficient: sign, significance band, relative size, and how often it holds across
 *  the runs of the open decisions' variants. */
function ConclusionCell({ ck, rob }: { ck: NonNullable<import("../types").ComparisonRow["checks"]>; rob?: { n: number; n_judged?: number; same_sign: number; same_band: number; same_conclusion: number; min: number | null; max: number | null } }) {
  const range = rob && rob.min != null && rob.max != null ? (fmtNum(rob.min, 3) === fmtNum(rob.max, 3) ? `estimate ${fmtNum(rob.min, 3)} in every run` : `estimates ${fmtNum(rob.min, 3)} to ${fmtNum(rob.max, 3)}`) : "";
  return (
    <div className="stack tight concl-cell" style={{ gap: 2 }}>
      <span className={`badge ${ck.conclusion === "same" ? "ok" : ck.conclusion === "different" ? "bad" : ""}`} style={{ alignSelf: "flex-start" }}>{ck.conclusion === "same" ? "Same" : ck.conclusion === "different" ? "Different" : "Unclear"}</span>
      <span className="tiny">sign {ck.sign === "same" ? "same" : ck.sign === "opposite" ? <strong style={{ color: ck.conclusion === "different" ? "var(--bad)" : undefined }}>reversed</strong> : "n/a"}
        {ck.band !== "n/a" || ck.reported_stars != null ? <> · stars: paper {stars(ck.reported_stars)}, run {stars(ck.computed_stars)}</> : null}
        {ck.p != null ? ` (p = ${ck.p < 0.001 ? ck.p.toExponential(1) : ck.p.toFixed(3)})` : ""}</span>
      {ck.ratio != null && <span className="tiny subtle">{(ck.ratio).toFixed(2)}× the paper's estimate</span>}
      {(ck.unclear ?? []).length > 0 && <span className="tiny subtle">Not judged: {ck.unclear!.join("; ")}</span>}
      {(ck.notes ?? []).filter((n) => !n.includes("× the paper's")).map((n, i) => <span key={i} className="tiny subtle">{n.charAt(0).toUpperCase() + n.slice(1)}</span>)}
      {rob && rob.n > 1 && <span className="tiny subtle">{(rob.n_judged ?? rob.n) > 0 ? `holds in ${rob.same_conclusion} of ${rob.n_judged ?? rob.n} runs where it could be judged` : `not judged in any of ${rob.n} runs; sign same in ${rob.same_sign}`}{range ? `; ${range}` : ""}</span>}
    </div>
  );
}

/** How a run stands against the project's pre-commitments (not proof of time). */
function CommitmentStandingView({ s }: { s: NonNullable<Run["commitment"]> }) {
  const c = s.commitment;
  const when = c ? fmtDateTime(c.committed_at) : "";
  const At = () => c ? <span className="nowrap" title={utcTitle(c.committed_at)}>{when}</span> : null;
  if (s.status === "pre_committed" && c) {
    return <Callout tone="ok" icon="lock" title={<>{keepWhole(`Pre-committed: this run follows “${c.plan_title}” (v${c.plan_version}) as committed on`)} <At /></>}>
      <div className="small">Fingerprint <span className="mono">{c.fingerprint.slice(0, 16)}…</span>{c.intact ? "" : " (the record changed since it was committed)"}. The commitment is kept on this computer with its clock: it shows what was planned, not when.</div></Callout>;
  }
  if (s.status === "before" && c) {
    return <Callout tone="neutral" icon="history" title="Made before the commitment">
      <div className="small">This run existed when plan v{c.plan_version} was committed on <At />, and is listed in that commitment's record of what had been seen.</div></Callout>;
  }
  if (!c) return <div className="small muted"><Icon name="info" size={13} /> Exploratory: no pre-commitment covers this analysis.</div>;
  return (
    <Callout tone="warn" icon="lock" title={`Exploratory: ${s.note ? s.note.charAt(0).toLowerCase() + s.note.slice(1) : "differs from the commitment"}`}>
      <div className="small">The committed plan (v{c.plan_version}, <At />) is the pre-committed analysis; this run is reported as exploratory beside it.</div>
      {s.deviations.length > 0 && (
        <div className="table-wrap" style={{ marginTop: 6 }}><table className="table compact sweep-table">
          <caption className="sr-only">How this run's plan deviates from the commitment</caption>
          <thead><tr><th scope="col">Field</th><th scope="col">Committed</th><th scope="col">This run</th></tr></thead>
          <tbody>{s.deviations.map((d, i) => <tr key={i}><th scope="row">{d.label}</th><td className="small" data-label="Committed">{d.a == null ? "—" : String(d.a)}</td><td className="small" data-label="This run">{d.b == null ? "—" : String(d.b)}</td></tr>)}</tbody>
        </table></div>
      )}
    </Callout>
  );
}

function ComparisonPanel({ run }: { run: Run }) {
  const c = run.comparison;
  if (!c?.verdict) return null;
  const v = VERDICT[c.verdict];
  return (
    <div className="stack">
      <div className={`verdict-hero ${c.verdict}`}>
        <Icon name={v.icon} size={26} stroke={2.2} />
        <div className="grow">
          <div className="big">{v.label}</div>
          <div>{c.summary}</div>
        </div>
        {c.n_checked !== undefined && c.n_checked > 0 && <div className="num" style={{ fontSize: 22, fontWeight: 650 }}>{c.n_matched}/{c.n_checked}</div>}
      </div>
      {c.conclusion && (
        <div className={`callout ${c.conclusion.verdict === "same" ? "ok" : c.conclusion.verdict === "different" ? "bad" : "neutral"}`} role="note">
          <Icon name={c.conclusion.verdict === "same" ? "check" : "alert"} className="ic" />
          <div className="grow"><strong>Second verdict: {c.conclusion.verdict === "same" ? "same conclusion" : c.conclusion.verdict === "different" ? "a different conclusion" : "conclusion unclear"}</strong>
            <div className="small">{c.conclusion.text}<LegendText l={c.legend} /></div>
            {c.robustness && <div className="small muted" style={{ marginTop: 4 }}>{robustText(c.robustness)}</div>}</div>
        </div>
      )}
      {c.scope && <Callout tone="neutral" icon="target">{c.scope}</Callout>}
      {!!c.rows?.length && (
        <div className="table-wrap">
          <table className="table cmp-table">
            <thead><tr><th>Reported result</th><th className="num">Paper</th><th className="num">Reproduced</th><th className="num">Difference</th><th>Tolerance</th><th>Status</th>{c.rows.some((r) => r.checks || r.checks_withheld) && <th>Conclusion</th>}</tr></thead>
            <tbody>
              {c.rows.map((r) => (
                <tr key={r.id}>
                  <td>{r.label}{r.source?.page && <div className="tiny subtle">{r.source.label}, p. {r.source.page}</div>}</td>
                  <td className="num">{r.verified && <span className="verified-mark" title="You checked this value against the PDF before approving"><Icon name="check" size={11} stroke={2.6} /><span className="sr-only">checked against the PDF</span></span>}{r.reported_raw ?? fmtNum(r.reported, 4)}{r.origin === "entered" && <div className="tiny subtle">entered by you</div>}</td>
                  <td className="num">{r.computed === null ? "—" : <Explainable refKey={r.key} label={`reproduced ${r.label}`} text={fmtNum(r.computed, 5)}>{fmtNum(r.computed, 5)}</Explainable>}</td>
                  <td className="num">{r.difference === null ? "—" : (r.difference > 0 ? "+" : "") + (Math.abs(r.difference) < 1 ? r.difference.toFixed(5) : fmtNum(r.difference, 3))}</td>
                  <td className="small muted">{r.tolerance?.label ?? `±${r.tolerance?.value}`}</td>
                  <td className="status">
                    {r.status === "match" && <span className="badge ok"><Icon name="check" size={12} stroke={2.6} />Match</span>}
                    {r.status === "mismatch" && <span className="badge bad"><Icon name="x" size={12} stroke={2.6} />Mismatch</span>}
                    {r.status === "not_checked" && (r.unreliable
                      ? <span className="badge bad" title={r.reason}><Icon name="alert" size={12} stroke={2.4} />Not reliable</span>
                      : r.disputed
                      ? <span className="badge bad" title={r.reason}><Icon name="alert" size={12} stroke={2.4} />Computations differ</span>
                      : <span className="badge" title={r.reason}>Not checked</span>)}
                    {r.status === "not_checked" && r.reason && <div className="tiny subtle wrap-reason">{r.reason}</div>}
                    {r.not_recomputed && <div className="tiny subtle wrap-reason">Not computed a second way</div>}
                  </td>
                  {c.rows!.some((x) => x.checks || x.checks_withheld) && <td className="small">{r.checks ? <ConclusionCell ck={r.checks} rob={c.robustness?.rows?.[r.key]} /> : r.checks_withheld ? <span className="subtle wrap-reason">{r.checks_withheld}</span> : <span className="subtle">—</span>}</td>}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {c.provenance && <div className="small muted">{c.provenance}{c.n_verified ? " Checked values are marked ✓." : ""}</div>}
      {c.sample_flow && <SampleFlowPanel flow={c.sample_flow} />}
      {!!c.causes?.length && (
        <div className="card card-pad">
          <div className="row between" style={{ marginBottom: 8 }}>
            <h3>Likely causes of the differences</h3>
            <EvidenceBadge ev="inferred" compact />
          </div>
          <ul className="clean">
            {c.causes.map((x, i) => <li key={i}><strong>{x.title}.</strong> <span className="muted">{x.detail}</span></li>)}
          </ul>
        </div>
      )}
      <p className="footnote">A run that completes without errors does not by itself reproduce a result. Only values compared above, within the listed tolerance, count as matched.</p>
    </div>
  );
}

function InterpretationPanel({ run }: { run: Run }) {
  const it = run.interpretation;
  if (!it?.headline) return it?.error ? <Callout tone="warn">{it.error}</Callout> : null;
  const rt = it.result_type;
  return (
    <div className="card card-pad stack">
      <div className="row between wrap">
        <span className="kicker">Plain-language summary</span>
        <span className="row" style={{ gap: 6 }}>
          {rt && <span className={`badge ${rt === "associational" ? "warn" : rt === "predictive" ? "info" : ""}`}>
            {rt === "associational" ? "Association — not a causal effect" : rt === "predictive" ? "Predictive" : rt === "exploratory" ? "Exploratory" : "Descriptive"}</span>}
        </span>
      </div>
      <div className="headline">{keepWhole(it.headline)}</div>
      {!!it.findings?.length && <ul className="clean">{it.findings.map((f, i) => <li key={i}>{keepWhole(f)}</li>)}</ul>}
      {!!it.not_shown?.length && (
        <div className="callout neutral"><Icon name="info" className="ic" /><div><strong>What this does not show: </strong>{it.not_shown.join(" ")}</div></div>
      )}
      {!!it.caveats?.length && (
        <div className="callout warn"><Icon name="alert" className="ic" /><div><strong>Caveats</strong><ul className="clean small" style={{ marginTop: 4 }}>{it.caveats.map((c, i) => <li key={i}>{c}</li>)}</ul></div></div>
      )}
      <div className="footnote">Written by {it.generated_by ?? "templates"} — every number above comes from the tables and metrics below.</div>
    </div>
  );
}

function focusTitle() {
  const h = document.querySelector<HTMLElement>("main h1, .page h1");
  if (h) { if (!h.hasAttribute("tabindex")) h.setAttribute("tabindex", "-1"); h.focus(); }
}

/** Columns that name a row (a period, a cluster, a k) rather than hold a computed number. */
const IDENTIFIER_COLUMN = /^(period|year|k|cluster|group|row|id)$|_id$/i;

/** A result table whose numbers open where they came from. */
function ExplainTable({ t }: { runId: string; t: NonNullable<Run["outputs"]["tables"]>[number] }) {
  const ctx = useContext(ExplainContext);
  return <DataTable columns={t.columns} rows={t.rows} maxHeight={360} explainable={(col) => !IDENTIFIER_COLUMN.test(col)}
    onExplain={ctx ? (ri, col) => ctx.open(`cell:${t.id}:${ri}:${col}`) : undefined} />;
}

/** A number with enough significant digits to see where two computations part. */
function sig(v: number | null, digits: number): string {
  if (v === null || v === undefined) return "—";
  const a = Math.abs(v);
  if (a !== 0 && (a < 1e-4 || a >= 1e7)) return v.toExponential(Math.max(digits - 1, 1));  // 1.5e-142, not 150 digits
  return Number(v.toPrecision(digits)).toLocaleString(undefined, { maximumSignificantDigits: digits });
}

/** 7.1: the headline numbers computed a second way, beside the main computation. */
function CrosscheckPanel({ run }: { run: Run }) {
  const cc = run.outputs?.crosscheck;
  if (!cc || run.code_origin === "uploaded") return null;
  const differ = cc.rows.filter((r) => r.status === "differ");
  const id = `crosscheck-${run.id}`;
  const table = (rows: typeof cc.rows, digits: number) => (
    <div className="table-wrap">
      <table className="table compact sweep-table cc-table">
        <caption className="sr-only">Headline numbers from the main and the second computation</caption>
        <thead><tr><th scope="col">Number</th><th className="num" scope="col">Main computation</th><th className="num" scope="col">Second computation</th><th scope="col">How the second was computed</th></tr></thead>
        <tbody>{rows.map((r) => (
          <tr key={r.key}>
            <th scope="row">{r.label}{r.note && <div className="tiny subtle">{r.note}</div>}</th>
            <td className="num" data-label="Main">{r.status === "unpaired" ? sig(r.first, digits) : <Explainable refKey={r.key} label={r.label} text={sig(r.first, digits)}>{sig(r.first, digits)}</Explainable>}</td>
            <td className="num" data-label="Second">{sig(r.second, digits)}</td>
            <td className="small muted" data-label="How">{r.status === "differ" ? <span className="badge bad">Differs</span> : r.status === "unpaired" ? <span className="badge">Not paired</span> : null} {r.how}</td>
          </tr>))}
        </tbody>
      </table>
    </div>
  );
  const unchecked = cc.unchecked ?? [];
  const byWhy = new Map<string, string[]>();
  unchecked.forEach((u) => byWhy.set(u.why, [...(byWhy.get(u.why) ?? []), u.label]));
  return (
    <section className="card card-pad stack tight" aria-labelledby={id}>
      <div className="row between wrap">
        <h3 id={id}>Computed two ways</h3>
        {differ.length ? <span className="badge bad"><Icon name="alert" size={12} stroke={2.4} />{differ.length} differ</span>
          : cc.n_agree ? <span className="badge ok"><Icon name="check" size={12} stroke={2.6} />{cc.n_agree} agree</span> : null}
      </div>
      <div className="small">{cc.summary}</div>
      {differ.length > 0 && table(differ, 10)}
      {!!cc.notes?.length && <ul className="clean small">{cc.notes.map((n, i) => <li key={i}><Icon name="alert" size={13} /> {n}</li>)}</ul>}
      {byWhy.size > 0 && (
        <div className="small">
          <strong>Not computed a second way</strong>
          <ul className="clean muted" style={{ marginTop: 4 }}>{[...byWhy].map(([why, labels]) => (
            <li key={why}>{why} <span className="subtle">({labels.length === 1 ? labels[0] : `${labels.length} numbers: ${labels.slice(0, 4).join("; ")}${labels.length > 4 ? "…" : ""}`})</span></li>))}
          </ul>
        </div>
      )}
      {!!cc.unreliable?.length && (
        <div className="callout bad small"><Icon name="alert" className="ic" /><div className="grow">
          <strong>Not reliable, so not judged</strong>
          <ul className="clean" style={{ marginTop: 4 }}>{[...new Set(cc.unreliable.map((u) => u.why))].map((why) => {
            const labels = cc.unreliable!.filter((u) => u.why === why).map((u) => u.label);
            return <li key={why}>{why.charAt(0).toUpperCase() + why.slice(1)} <span className="subtle">({labels.length === 1 ? labels[0] : `${labels.length} numbers: ${labels.slice(0, 4).join("; ")}${labels.length > 4 ? "…" : ""}`})</span></li>;
          })}</ul>
        </div></div>
      )}
      {!!cc.shown_only?.length && (
        <div className="small muted">Also shown on this run but not computed a second way: {cc.shown_only.map((m) => m.why ? `${m.name} (${m.why})` : m.name).join("; ")}.</div>
      )}
      {cc.rows.length > 0 && <Disclosure summary={cc.rows.length === 1 ? "Show the number side by side" : `Show all ${cc.rows.length} numbers side by side`}>{table(cc.rows, 7)}</Disclosure>}
      <div className="footnote">The second computation is plain NumPy arithmetic written apart from the main code (it is at the end of the Code tab). It starts from the same prepared rows, so it checks the statistics, not the preparation. Two numbers agree when they differ by at most one part in a million.</div>
    </section>
  );
}

function ResultsBody({ run }: { run: Run }) {
  const o = run.outputs ?? {};
  return (
    <div className="stack loose">
      {run.kind === "reproduction" ? <ComparisonPanel run={run} /> : <InterpretationPanel run={run} />}
      <CrosscheckPanel run={run} />
      {!!o.metrics?.length && (
        <div className="grid-4">
          {o.metrics.map((m) => (
            <div key={m.name} className="metric">
              <div className="k">{m.name}</div>
              <div className="v num">{(() => {
                const shown = /p-value/i.test(m.name) && typeof m.value === "number" && m.value < 0.001 ? "< 0.001" : fmtNum(m.value as number, 3);
                return typeof m.value === "number" ? <Explainable refKey={`metric:${m.name}`} label={m.name} text={shown}>{shown}</Explainable> : shown;
              })()}</div>
              {m.description && <div className="d">{m.description}</div>}
            </div>
          ))}
        </div>
      )}
      {!!o.charts?.length && <div className="grid-2">{o.charts.map((c) => <Chart key={c.id} spec={c} />)}</div>}
      {o.tables?.map((t) => (
        <div key={t.id} className="stack tight">
          <div className="row between"><h3>{t.title}</h3><a className="linklike" href={`/api/runs/${run.id}/export/zip`}>CSV in bundle</a></div>
          <ExplainTable runId={run.id} t={t} />
          {t.note && <div className="footnote">{t.note}</div>}
        </div>
      ))}
      {!!o.steps?.length && (
        <div className="card card-pad">
          <h3 style={{ marginBottom: 8 }}>Data preparation</h3>
          <div className="table-wrap"><table className="table compact"><thead><tr><th>Step</th><th className="num">Rows after</th></tr></thead>
            <tbody>{o.steps.map((s, i) => <tr key={i}><td>{s.step}</td><td className="num">{s.rows.toLocaleString()}</td></tr>)}</tbody></table></div>
        </div>
      )}
      {!!o.warnings?.length && run.kind === "reproduction" && (
        <Callout tone="warn" title="Warnings from the run"><ul className="clean small">{o.warnings.map((w, i) => <li key={i}>{w}</li>)}</ul></Callout>
      )}
    </div>
  );
}

/** What to do after a finished run, so each result leads somewhere. */
function NextActions({ run, showLogs }: { run: Run; showLogs: () => void }) {
  const p = run.project;
  if (!p || run.status !== "succeeded") return null;
  const planLink = run.kind === "analysis" ? `/datasets/${p.id}?step=plan&plan=${run.plan_id}` : `/papers/${p.id}?tab=reproduce&plan=${run.plan_id}`;
  let title: string, detail: string, actions: { to: string; label: string; icon: string }[];
  if (run.kind === "analysis") {
    title = "Take it further";
    detail = "Ask a follow-up question, or change a variable, filter or option and run the plan again. Each run is kept, so you can compare them.";
    actions = [{ to: `/datasets/${p.id}?step=question`, label: "Ask a follow-up question", icon: "question" }, { to: planLink, label: "Edit the plan and rerun", icon: "edit" }];
  } else if (run.code_origin === "uploaded") {
    title = "Compare the printed output with the paper";
    detail = "The authors' code ran, but its output is not parsed automatically. Check the logs against the paper, or rebuild the analysis from the paper's description to get an automatic comparison.";
    actions = [{ to: "#logs", label: "Open the logs", icon: "list" }, { to: `/papers/${p.id}?tab=reproduce`, label: "Rebuild it from the paper", icon: "target" }];
  } else if (run.verdict === "matched") {
    title = "This result matched";
    detail = "Reproduce another table or figure to cover more of the paper. Only results checked like this one count as reproduced.";
    actions = [{ to: `/papers/${p.id}?tab=reproduce`, label: "Reproduce another result", icon: "target" }];
  } else if (run.verdict === "partial" || run.verdict === "not_matched") {
    title = "Find what explains the difference";
    detail = "Read the likely causes above. Run the plan's other decision options to see which choice explains it, or change a filter or the model terms and run the plan again.";
    actions = [{ to: planLink, label: "Change a decision and rerun", icon: "edit" }, { to: `/papers/${p.id}?tab=reproduce`, label: "Reproduce another result", icon: "target" }];
  } else {
    title = "Add the paper's values to check this result";
    detail = "Nothing was compared. Add the reported values from the paper to the plan's comparison table, then run it again.";
    actions = [{ to: planLink, label: "Add reported values", icon: "edit" }];
  }
  return (
    <div className="card card-pad next-actions-card">
      <div className="grow"><div className="kicker">What next</div><div className="next-title">{title}</div><div className="small muted">{detail}</div></div>
      <div className="row wrap">
        {actions.map((a, i) => {
          const cls = `btn ${i === 0 ? (run.kind === "analysis" ? "dataset" : "paper") : ""}`;
          return a.to === "#logs" ? <button key={a.label} className={cls} onClick={showLogs}><Icon name={a.icon} size={14} />{a.label}</button>
            : <Link key={a.to + a.label} to={a.to} className={cls}><Icon name={a.icon} size={14} />{a.label}</Link>;
        })}
        {run.kind === "reproduction" && run.code_origin === "template" && (run.verdict === "matched" || run.verdict === "partial") && <ExtendButton run={run} />}
      </div>
      {!!run.extensions?.length && <div className="small muted" style={{ flexBasis: "100%" }}>Extended in: {run.extensions.map((e, i) => <span key={e.project_id}>{i ? ", " : ""}<Link to={`/datasets/${e.project_id}`}>{e.title}</Link>{e.created_at ? <span className="subtle"> ({fmtDate(e.created_at)})</span> : null}</span>)} (not part of the reproduction).</div>}
    </div>
  );
}

/** Replicate, then extend: a new dataset project starting from this reproduction (services/extensions.py). */
function ExtendButton({ run }: { run: Run }) {
  const act = useAsyncAction();
  const nav = useNavigate();
  const has = !!run.extensions?.length;
  const go = (again: boolean) => { if (!act.busy) void act.run(async () => { const r = await api.post<{ project_id: string }>(`/api/runs/${run.id}/extend${again ? "?again=true" : ""}`); nav(`/datasets/${r.project_id}`); }); };
  return (
    <>
      <button className="btn" aria-disabled={act.busy} title="A new Explore a Dataset project that starts from this reproduced plan; its results are an extension, not part of the reproduction"
        onClick={() => go(false)}>
        {act.busy && <Spinner />}<Icon name="explore" size={14} />{has ? "Open the extension" : "Extend in Explore a Dataset"}</button>
      {has && <button className="btn ghost" aria-disabled={act.busy} onClick={() => go(true)}>Start another extension</button>}
      {act.error && <div style={{ flexBasis: "100%" }}><ErrorBox error={act.error} /></div>}
    </>
  );
}

function Provenance({ run }: { run: Run }) {
  const snap = run.plan_snapshot?._plan ?? {};
  const env = run.environment ?? {};
  return (
    <div className="stack loose">
      <div className="grid-2">
        <div className="card card-pad">
          <h3 style={{ marginBottom: 10 }}>Execution</h3>
          <dl className="kv">
            <dt>Status</dt><dd><StatusBadge run={run} /></dd>
            <dt>Sandbox</dt><dd>{run.sandbox?.label ?? "—"}<div className="small muted">{run.sandbox?.description}</div>
              {run.sandbox?.image_id && <div className="small subtle">Image id <span className="mono">{run.sandbox.image_id}</span></div>}</dd>
            <dt>Code origin</dt><dd>{run.code_origin === "template" ? "Generated from a vetted template (shown in Code)" : "Supplied with the paper (uploaded)"}</dd>
            <dt>Command</dt><dd className="mono">{run.command}</dd>
            <dt>Started</dt><dd>{fmtDate(run.started_at)}</dd>
            <dt>Duration</dt><dd>{run.duration_s ? `${run.duration_s.toFixed(1)} s` : "—"}</dd>
            {run.sandbox?.limits && <><dt>Limits</dt><dd className="small">{run.sandbox.limits.timeout_s}s wall clock · {run.sandbox.limits.memory_mb} MB memory · {run.sandbox.limits.cpu_s}s CPU{run.sandbox.limits.cpus ? ` · ${run.sandbox.limits.cpus} CPU · at most ${run.sandbox.limits.processes} processes` : ""}</dd></>}
          </dl>
        </div>
        <div className="card card-pad">
          <h3 style={{ marginBottom: 10 }}>Plan & parameters</h3>
          <dl className="kv">
            <dt>Plan</dt><dd>{snap.title} <span className="subtle">v{snap.version}</span>
              {typeof run.params?.variant_of === "string" && <div className="small muted">Sensitivity variant of plan <span className="mono">{run.params.variant_of}</span>: its changed decisions are tests, not the paper's or the authors' choices.</div>}</dd>
            <dt>Plan hash</dt><dd className="mono small" title={run.plan_hash}>{run.plan_hash?.slice(0, 20)}…</dd>
            <dt>Seed</dt><dd>{String(run.params?.seed ?? (run.params?.options as Record<string, unknown> | undefined)?.seed ?? "not applicable (deterministic)")}</dd>
            <dt>Language model</dt><dd>{run.provider?.name ? `${run.provider.name} / ${run.provider.model}` : "none"}</dd>
            <dt>Environment</dt><dd className="small">Python {env.python} · {env.platform}<div className="muted">{Object.entries(env.packages ?? {}).map(([k, v]) => `${k === "sklearn" ? "scikit-learn" : k} ${v}`).join(" · ")}</div></dd>
          </dl>
        </div>
      </div>
      <div className="stack tight">
        <h3>Inputs</h3>
        <div className="table-wrap"><table className="table compact">
          <thead><tr><th>File</th><th>Role</th><th>Version</th><th className="num">Size</th><th>SHA-256</th></tr></thead>
          <tbody>{run.inputs.map((i) => <tr key={i.file_id + i.path}><td className="mono">{i.path}</td><td>{i.role}</td><td>v{i.version}</td><td className="num">{i.size_bytes.toLocaleString()} B</td><td className="mono small" title={i.sha256}>{i.sha256.slice(0, 24)}…</td></tr>)}</tbody>
        </table></div>
      </div>
      {!!run.citations?.length && (
        <div className="stack tight">
          <h3>Sources</h3>
          <div className="row wrap"><Sources sources={run.citations} max={8} /></div>
        </div>
      )}
      {!!run.limitations?.length && (
        <div className="stack tight">
          <h3>Known limitations</h3>
          <ul className="clean">{run.limitations.map((l, i) => <li key={i}>{l}</li>)}</ul>
        </div>
      )}
    </div>
  );
}

export function RunView({ run, compact = false, extra, explain: initialExplain, onExplainClosed }: { run: Run; compact?: boolean; extra?: ReactNode; explain?: string | null; onExplainClosed?: () => void }) {
  const [tab, setTab] = useState<"results" | "code" | "logs" | "provenance">("results");
  // 7.2: the number whose origin is open, and the lines it pointed to in the Code tab.
  const [explain, setExplain] = useState<string | null>(initialExplain ?? null);
  const [codeFocus, setCodeFocus] = useState<Excerpt | null>(null);
  const codeStatusRef = useRef<HTMLDivElement>(null);
  const explainCtx = useMemo(() => (run.status === "succeeded" && run.code_origin !== "uploaded"
    ? { open: (ref: string) => setExplain(ref) } : null), [run.status, run.code_origin]);
  const active = run.status === "queued" || run.status === "running";
  const used = run.inputs?.find((i) => i.role === "data");
  const current = (run as Run & { current_data?: { file_id: string; name: string; version: number } | null }).current_data;
  // Announce when a run that was in progress on this page finishes (screen readers; sighted users see the badge).
  const wasActive = useRef(active);
  const [announce, setAnnounce] = useState("");
  useEffect(() => {
    if (wasActive.current && !active) {
      setAnnounce(run.status === "succeeded" ? "The run has finished. Results are below." : run.status === "failed"
        ? "The run failed. The error and what to do next are shown below." : "The run has stopped.");
    }
    wasActive.current = active;
  }, [active, run.status]);
  return (
    <ExplainContext.Provider value={explainCtx}>
    <div className="stack loose">
      <div className="sr-only" role="status" aria-live="polite">{announce}</div>
      {explain && explainCtx && <ExplainDrawer runId={run.id} refKey={explain}
        onClose={() => {
          setExplain(null);
          onExplainClosed?.();
          // Opened from a link, there is no number to return to: the page title takes the focus.
          requestAnimationFrame(() => { if (!document.activeElement || document.activeElement === document.body) focusTitle(); });
        }}
        onShowCode={(ex) => { setExplain(null); onExplainClosed?.(); setCodeFocus(ex); setTab("code"); requestAnimationFrame(() => codeStatusRef.current?.focus()); }} />}
      {used && current && used.file_id !== current.file_id && (
        <Callout tone="warn" title="This run used an earlier data file">
          It ran on {used.name} (version {used.version}); the project now uses {current.name} (version {current.version}). Its results describe the earlier file.
        </Callout>
      )}
      {run.commitment && <CommitmentStandingView s={run.commitment} />}
      {run.paper_compared && !run.paper_compared.current && (
        <Callout tone="warn" title="This run was compared with an earlier paper file">
          Its values were checked against {run.paper_compared.name ?? "an earlier PDF"}; the project's paper is now {run.paper_compared.current_name ?? "another file"}. The comparison, verdicts and sample counts below are those of the earlier file.
        </Callout>
      )}
      {active && (
        <div className="card card-pad row" style={{ gap: 14 }}>
          <Spinner large />
          <div className="grow">
            <strong>{run.status === "queued" ? "Waiting for a free worker…" : "Running in the sandbox…"}</strong>
            <div className="small muted">The approved code runs in an isolated process with no network access and time and memory limits. This page updates automatically.</div>
          </div>
        </div>
      )}
      {run.status === "failed" && (
        <div className="callout bad" role="alert"><Icon name="alert" className="ic" /><div className="grow">
          <strong>{run.error?.message || "The run failed."}</strong>
          {run.error?.hint && <div className="small" style={{ marginTop: 2 }}>{run.error.hint}</div>}
          <div className="row" style={{ marginTop: 8 }}>
            <button className="btn sm" onClick={() => setTab("logs")}><Icon name="list" size={14} />View logs</button>
            {run.plan_id && run.project && <Link className="btn sm" to={`/${run.project.kind === "paper" ? "papers" : "datasets"}/${run.project_id}?plan=${run.plan_id}`}><Icon name="edit" size={14} />Edit the plan</Link>}
          </div>
        </div></div>
      )}
      {run.status === "not_executed" && (
        <Callout tone="neutral" icon="lock" title={run.code_origin === "uploaded" ? "This run was not executed: the authors' code runs only in a Docker container" : "This run was not executed"}>
          <div className="small">{run.error?.hint}</div>
          <div className="small" style={{ marginTop: 4 }}>The plan and the exact code that would run are recorded below. No results are shown because nothing ran.</div>
        </Callout>
      )}
      {!active && (
        <>
          <Tabs value={tab} onChange={setTab} tabs={[
            { key: "results", label: "Results", icon: "layers" },
            { key: "code", label: "Code", icon: "code" },
            { key: "logs", label: "Logs", icon: "list" },
            { key: "provenance", label: "Provenance", icon: "shield" },
          ]} />
          {tab === "results" && run.kind === "analysis" && <SweepVariantCallout run={run} />}
          {tab === "results" && run.kind === "analysis" && run.plan_snapshot?.extension_of && (
            <Callout tone="warn" icon="explore" title={`An extension of the reproduction of ${run.plan_snapshot.extension_of.target_label ?? "a result"} in “${run.plan_snapshot.extension_of.paper_title ?? "the paper"}”`}>
              <div className="small">It starts from reproduction run {run.extension_source_exists === false
                ? <><span className="mono">{run.plan_snapshot.extension_of.run_id}</span> (its paper project has since been deleted)</>
                : <Link to={`/runs/${run.plan_snapshot.extension_of.run_id}`}>{run.plan_snapshot.extension_of.run_id}</Link>}. Its results go beyond the paper and are not part of the reproduction.</div>
            </Callout>
          )}
          {tab === "results" && (run.status === "succeeded" ? <ResultsBody run={run} /> : run.kind === "reproduction" ? <ComparisonPanel run={run} /> :
            <div className="small muted">No results: the run did not complete.</div>)}
          {tab === "results" && run.kind === "analysis" && run.status === "succeeded" && <SweepPanel run={run} />}
          {tab === "results" && extra}
          {tab === "results" && <NextActions run={run} showLogs={() => setTab("logs")} />}
          {tab === "code" && (
            <div className="stack tight">
              <div className="row between wrap small muted">
                <span>{run.code_origin === "template" ? "This is the exact script that ran. Comments in [brackets] show the evidence behind each step." : "Code supplied with the paper (read-only)."}</span>
                <button className="btn xs" onClick={() => navigator.clipboard?.writeText(run.code)}>Copy</button>
              </div>
              {codeFocus && <div className="small muted" tabIndex={-1} ref={codeStatusRef}>Lines {codeFocus.start}–{codeFocus.end} are highlighted: {codeFocus.purpose.toLowerCase()}.</div>}
              <CodeView code={run.code} maxHeight={compact ? 420 : 640} label="Code that ran" highlightLine={codeFocus?.line} highlightRange={codeFocus ? [codeFocus.start, codeFocus.end] : undefined} />
            </div>
          )}
          {tab === "logs" && <pre className="logs">{run.logs || "(no output)"}</pre>}
          {tab === "provenance" && <Provenance run={run} />}
        </>
      )}
    </div>
    </ExplainContext.Provider>
  );
}
