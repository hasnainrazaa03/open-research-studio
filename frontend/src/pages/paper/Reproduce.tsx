import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api";
import { EvidenceBadge, SourceChip, Sources } from "../../components/Evidence";
import { Icon } from "../../components/Icon";
import { locatedMessage, PagePane, type Located, type PageFocus } from "../../components/PagePane";
import { CodePreview, NewDataBanner, PlanActions, PlanStatus, Validation } from "../../components/PlanCommon";
import { StatusBadge, VerdictBadge } from "../../components/RunView";
import { Callout, ErrorBox, Loading, Spinner } from "../../components/ui";
import { useAsyncAction, useHealth, useResource } from "../../hooks";
import type { Consistency, Evidence, PaperState, PlanRec, Target } from "../../types";

const TARGET_KIND: Record<string, string> = {
  regression: "Regression table", descriptive: "Descriptive table", summary: "Summary statistics table",
  correlation: "Correlation matrix", model_output: "Model estimates", figure: "Figure",
};

const CHECK_WORD: Record<string, string> = { percent: "Percentage", grim: "GRIM", range: "Range", stars: "Stars" };

/** Consistency flags on a table's printed numbers: arithmetic, shown before anything runs; never a verdict. */
function ConsistencyPanel({ c, label, projectId, targetId, onChanged }: { c: Consistency; label: string; projectId: string; targetId: string; onChanged: () => void }) {
  const notes = c.n_notes;
  const act = useAsyncAction();
  const mark = (f: Consistency["flags"][number], dismissed: boolean) => act.run(async () => {
    await api.post(`/api/papers/${projectId}/consistency/dismiss`, { target_id: targetId, row_index: f.row_index, col_index: f.col_index, kind: f.kind, severity: f.severity, dismissed });
    onChanged();
  });
  if (!c.n_checked) {
    return <div className="small muted">Consistency checks: nothing could be checked in this table.{c.skipped.length ? ` ${c.skipped.join(" ")}` : ""}</div>;
  }
  if (!c.flags.length) {
    return (
      <div className="small cons-ok"><Icon name="check" size={13} /> Consistency checks: no flags on {c.n_checked} printed value{c.n_checked === 1 ? "" : "s"} ({c.checks.join("; ")}).
        {c.skipped.length > 0 && <span className="muted"> Not checked: {c.skipped.join(" ")}</span>}</div>
    );
  }
  // Names that tell findings apart for screen readers: the row's group, its cell and the printed value.
  const where = (f: Consistency["flags"][number]) => `${CHECK_WORD[f.kind] ?? f.kind} ${f.severity}, ${f.group ? `${f.group}: ` : ""}${f.row}, ${f.column}, ${f.raw}`;
  return (
    <section className={`cons-panel${c.n_flags ? "" : " quiet"}`} aria-label={`Consistency checks on ${label}`}>
      <div className="small"><strong>Consistency checks: {[c.n_flags ? `${c.n_flags} flag${c.n_flags === 1 ? "" : "s"}` : "", notes ? `${notes} note${notes === 1 ? "" : "s"}` : "", c.n_dismissed ? `${c.n_dismissed} marked not applicable` : ""].filter(Boolean).join(", ")}</strong>
        <span className="muted"> on {c.n_checked} printed value{c.n_checked === 1 ? "" : "s"}. Arithmetic on the numbers as printed, before anything runs: a flag is something to check, not a verdict on the paper. Mark one “not applicable” if it does not fit this table; the report keeps that on the record.</span></div>
      <ErrorBox error={act.error} />
      <ul className="clean small cons-list">
        {c.flags.map((f, i) => (
          <li key={i} className={f.dismissed ? "cons-dismissed" : undefined}>
            <span className={`badge ${f.severity === "flag" && !f.dismissed ? "warn" : ""}`}>{CHECK_WORD[f.kind] ?? f.kind}{f.severity === "note" ? " · note" : ""}{f.dismissed ? " · not applicable" : ""}</span>{" "}
            <strong>{f.group ? `${f.group}: ` : ""}{f.row}, {f.column}</strong> ({f.raw}): {f.text}{" "}
            <button className="btn xs ghost" aria-disabled={act.busy} onClick={() => { if (!act.busy) void mark(f, !f.dismissed); }}
              aria-label={`${f.dismissed ? "Undo not applicable" : "Mark not applicable"}: ${where(f)}`}>{f.dismissed ? "Undo" : "Not applicable"}</button>
            {f.arithmetic && <details className="flow-quote"><summary aria-label={`Show the arithmetic: ${where(f)}`}>Show the arithmetic</summary><span className="mono tiny">{f.arithmetic}</span></details>}
          </li>))}
      </ul>
      <div className="tiny muted">Checked: {c.checks.join("; ")}.{c.skipped.length > 0 ? ` Not checked: ${c.skipped.join(" ")}` : ""}</div>
    </section>
  );
}

function TargetCard({ t, state, onPlan, busy, onChanged }: { t: Target; state: PaperState; onPlan: (approach: "template" | "authors_code") => void; busy: boolean; onChanged: () => void }) {
  const runs = state.runs.filter((r) => state.plans.find((p) => p.id === r.plan_id)?.data?.target?.id === t.id);
  const status = state.results?.[t.id];
  // Same rule as the report: your best own attempt; sensitivity variants never count as the reproduction.
  const best = status?.run_id ? runs.find((r) => r.id === status.run_id) : undefined;
  const hasPy = state.materials.code.some((c) => c?.name?.toLowerCase().endsWith(".py"));
  const cons = state.consistency?.[t.id];
  // The first rows, plus any row with a consistency flag (in table order), with their positions in the table.
  const flaggedRows = new Set(cons?.flags.map((f) => f.row_index) ?? []);
  const rows = (t.table?.rows ?? []).map((r, i) => ({ ...r, _i: i })).filter((r) => r._i < 6 || flaggedRows.has(r._i));
  const flagAt = (ri: number, ci: number) => cons?.flags.find((f) => f.row_index === ri && f.col_index === ci);
  return (
    <div className="card">
      <div className="card-head">
        <div className="row wrap" style={{ gap: 8 }}>
          <h3>{t.label}</h3>
          <span className="badge">{TARGET_KIND[t.table?.layout === "statistics_in_columns" ? "summary" : t.classification] ?? "Unrecognized layout"}</span>
          {!!t.continued_on?.length && <span className="badge outline">Continues on p. {t.continued_on.join(", ")}</span>}
          {t.n_reported_values > 0 && <span className="badge info">{t.n_reported_values} reported values</span>}
        </div>
        {best && <span className="row wrap" style={{ gap: 4 }}><StatusBadge run={best} /><VerdictBadge verdict={best.verdict} />
          {state.materials.data && best.data_file_id && best.data_file_id !== state.materials.data.file_id &&
            <span className="badge warn" title="This result was checked on an earlier version of the data">on data v{best.data_version ?? "?"}</span>}</span>}
      </div>
      <div className="card-body stack">
        <div className="quote">{t.title}</div>
        <div className="row"><SourceChip source={{ kind: "paper", page: t.page, quote: `${t.label}. ${t.title}`.slice(0, 120), section: "" }} /></div>
        {rows.length > 0 && (
          <div className="table-wrap"><table className="table compact">
            <thead><tr><th>Row (as printed)</th>{t.table!.columns.map((c, j) => <th key={j} className="num">{c}</th>)}</tr></thead>
            <tbody>{rows.map((r, i) => {
              const under = r.se ?? r.sd ?? r.stat;
              const beside = (col: string) => Object.entries(r.printed_alongside ?? {}).filter(([k]) => k.endsWith(`:${col}`)).map(([, v]) => v).join("  ");
              return <tr key={i}><td>{r.group && <div className="tiny subtle">{r.group}</div>}{r.label}{r.unplaced && <div className="tiny t-warn-text" title={r.printed}>values not lined up: see the page</div>}</td>{t.table!.columns.map((c, j) => { const fl = flagAt(r._i, j); const live = fl && !fl.dismissed; return <td key={j} className={`num${live ? (fl.severity === "flag" ? " cell-flag" : " cell-note") : ""}`}>{r.values[j]?.raw ?? ""}{fl && <span className={!live ? "cell-na-mark" : fl.severity === "flag" ? "cell-flag-mark" : "cell-note-mark"} title={fl.dismissed ? `Marked not applicable: ${fl.text}` : fl.text}><Icon name={!live ? "check" : fl.severity === "flag" ? "alert" : "info"} size={11} /><span className="sr-only">{fl.dismissed ? `consistency ${fl.severity} marked not applicable: ${fl.text}` : `consistency ${fl.severity}: ${fl.text}`}</span></span>}{under?.[j]?.raw ? <div className="tiny subtle">{under[j].raw}</div> : null}{beside(c) ? <div className="tiny subtle" title="Printed beside the coefficient; not compared">{beside(c)}</div> : null}</td>; })}</tr>;
            })}</tbody>
          </table></div>
        )}
        {(t.table?.rows.length ?? 0) > rows.length && <div className="tiny subtle">Showing {rows.length} of {t.table!.rows.length} rows{rows.some((r) => r._i >= 6) ? " (the first six and any with a consistency flag)" : ""}; the plan includes all of them.</div>}
        {(t.table?.notes ?? []).map((n, i) => <div key={i} className="small table-note"><Icon name="alert" size={13} />{n}</div>)}
        {cons && <ConsistencyPanel c={cons} label={t.label} projectId={state.project.id} targetId={t.id} onChanged={onChanged} />}
        <div className="small muted">{t.support_note}</div>
        <div className="row wrap">
          <button className="btn paper" disabled={!t.supported || busy} onClick={() => onPlan("template")}><Icon name="target" size={15} />Plan reproduction</button>
          {hasPy && <button className="btn" disabled={busy} onClick={() => onPlan("authors_code")} title="Runs the authors' script; requires Docker"><Icon name="code" size={15} />Use the authors' code</button>}
          {runs.length > 0 && <span className="small subtle">{runs.length} previous run{runs.length > 1 ? "s" : ""}</span>}
        </div>
      </div>
    </div>
  );
}

function cols(state: PaperState) {
  return state.data_profile?.columns.map((c) => c.name) ?? [];
}

function ReproPlanEditor({ initial, state, onChanged, onBack }: { initial: PlanRec; state: PaperState; onChanged: (p: PlanRec) => void; onBack: () => void }) {
  const [plan, setPlan] = useState(initial);
  const [data, setData] = useState<any>(structuredClone(initial.data));
  const [dirty, setDirty] = useState(false);
  const health = useHealth();
  useEffect(() => { setPlan(initial); setData(structuredClone(initial.data)); setDirty(false); }, [initial]);
  const change = (fn: (d: any) => void) => { const d = structuredClone(data); fn(d); setData(d); setDirty(true); };
  const columns = cols(state);
  const a = data.analysis ?? {};
  const sample = data.sample ?? {};
  const authors = data.approach === "authors_code";
  const [showPage, setShowPage] = useState(initial.status === "draft");
  const [sel, setSel] = useState<string | null>(null);
  const comps: any[] = data.comparisons ?? [];
  const nComp = comps.length;
  const nVerified = comps.filter((c) => c.verified).length;
  const selected = comps.find((c) => c.id === sel);
  const [editRow, setEditRow] = useState<string | null>(null);
  const [located, setLocated] = useState<{ located: Located; line: string } | null>(null);
  const addRef = useRef<HTMLButtonElement>(null);
  const printedOf = (c: any) => String(c.printed_raw ?? c.reported_raw ?? c.reported ?? "").trim();
  const enteredOf = (c: any) => c.evidence === "user" || !c.source;
  const focus: PageFocus | null = useMemo(() => selected ? {
    label: selected.label, row: selected.source?.row ?? selected.label, printed: printedOf(selected),
    value: typeof selected.reported === "number" ? selected.reported : null, col: selected.source?.col,
    se: selected.source?.line === "se" || selected.kind === "se", entered: enteredOf(selected),
  } : null, [selected]);
  const save = async () => {
    const p = await api.put<PlanRec>(`/api/plans/${plan.id}`, { data, if_match: plan.etag });
    setDirty(false);
    onChanged(p);
    return p;
  };
  const keys = useMemo(() => {
    const out: string[] = ["n:sample"];
    if (a.type === "regression") for (const m of a.models ?? []) {
      out.push(`n:${m.name}`, `r2:${m.name}`);
      for (const t of m.terms ?? []) out.push(`coef:${m.name}:${t}`, `se:${m.name}:${t}`);
    }
    return out;
  }, [a]);

  return (
    <div className="stack">
      <div className="row between wrap">
        <button className="btn sm ghost" onClick={onBack}>← All results</button>
        <PlanStatus plan={plan} />
      </div>
      <div className="card">
        <div className="plan-section">
          <div className="row between wrap"><h2>{plan.title}</h2><span className="small subtle">Plan {plan.id}</span></div>
          <p className="muted" style={{ marginTop: 6 }}>{data.scope_statement}</p>
          <dl className="kv" style={{ marginTop: 10 }}>
            <dt>Result</dt><dd>{data.target.label}: {data.target.title} <SourceChip source={{ kind: "paper", page: data.target.page, quote: data.target.title, section: "" }} /></dd>
            <dt>Approach</dt><dd>{authors ? <>Run the authors' code <span className="small muted">— executes only in a disposable Docker container with no network{health?.sandbox.uploaded.backend ? ", which is available here." : <>. It cannot run here, so the run will be recorded as not executed. {health?.sandbox.uploaded.reason.replace(/^Code supplied with the paper is only executed inside a Docker container\. /, "").replace(/ Nothing was executed\.$/, "")} <Link to="/settings">Settings & privacy</Link> shows the details.</>}</span></>
              : <>Rebuild the analysis from the paper's description <span className="small muted">— code generated from vetted templates, run in the {health?.sandbox.template.backend ? health.sandbox.backends[health.sandbox.template.backend].label : "sandbox"}.</span></>}</dd>
            <dt>Data</dt><dd>{data.materials?.data ? <>{data.materials.data.name} <span className="small subtle">version {data.materials.data.version ?? "?"}</span> <span className="tiny subtle mono">sha256 {data.materials.data.sha256?.slice(0, 12)}…</span></> : <span className="badge bad">No dataset attached</span>}</dd>
            <dt>Code</dt><dd>{data.materials?.code?.length ? data.materials.code.map((c: any) => c.name).join(", ") : <span className="subtle">none supplied</span>}</dd>
          </dl>
          <NewDataBanner plan={plan} planFile={data.materials?.data} current={state.materials.data} onChanged={(p) => { setPlan(p); onChanged(p); }} />
          {!!data.blockers?.length && <div style={{ marginTop: 10 }}><Callout tone="bad" title="Blocked">{data.blockers.join(" ")}</Callout></div>}
          {!!data.notes?.length && <div style={{ marginTop: 10 }}><Callout tone="info">{data.notes.join(" ")}</Callout></div>}
        </div>

        {authors ? (
          <div className="plan-section">
            <h3>Authors' code</h3>
            <div className="field" style={{ maxWidth: 420 }}><label htmlFor="authors-script">Script to run</label>
              <select id="authors-script" className="select" value={data.authors_code?.file_id ?? ""} onChange={(e) => change((d) => {
                const c = d.materials.code.find((x: any) => x.file_id === e.target.value);
                d.authors_code = { file_id: c?.file_id, entry_name: c?.name, entrypoint: c?.name };
              })}>{data.materials.code.filter((c: any) => c.name.toLowerCase().endsWith(".py") || c.file_id === data.authors_code?.file_id)
                .map((c: any) => <option key={c.file_id} value={c.file_id}>{c.name}</option>)}</select>
              <span className="small subtle">Only Python scripts (.py) can run. Other uploaded files stay available as documentation.</span></div>
            <p className="small muted" style={{ marginTop: 8 }}>It runs from a folder holding <code>code/</code> (all uploaded code files, read-only) and <code>inputs/</code> (the data, read-only), with the data file's path as its first argument; only <code>outputs/</code> is writable, and there is no network. The image has pandas, numpy, scipy, statsmodels, scikit-learn, pyarrow, openpyxl and pdfplumber. What it prints is shown in the logs; it is not compared with the paper automatically.</p>
          </div>
        ) : (
          <>
            <div className="plan-section">
              <h3>1. Construct the analytic sample</h3>
              <div className="stack tight">
                {(sample.filters ?? []).map((f: any, i: number) => (
                  <div key={f.id} className="row wrap" style={{ gap: 8 }}>
                    <EvidenceBadge ev={f.evidence} compact />
                    <span>Keep rows where</span>
                    <select className="select" aria-label={`Filter ${i + 1} column`} style={{ width: 170 }} value={f.column} onChange={(e) => change((d) => { relabel(d.sample.filters[i], (fl) => { fl.column = e.target.value; }); })}>{columns.map((c) => <option key={c}>{c}</option>)}</select>
                    <span>is between</span>
                    <input className="input" aria-label={`Filter ${i + 1}: lowest value kept`} style={{ width: 80 }} type="number" value={f.value[0]} onChange={(e) => change((d) => { relabel(d.sample.filters[i], (fl) => { fl.value[0] = Number(e.target.value); }); })} />
                    <span>and</span>
                    <input className="input" aria-label={`Filter ${i + 1}: highest value kept`} style={{ width: 80 }} type="number" value={f.value[1]} onChange={(e) => change((d) => { relabel(d.sample.filters[i], (fl) => { fl.value[1] = Number(e.target.value); }); })} />
                    <Sources sources={f.sources} max={1} />
                    <button className="icon-btn" aria-label={`Remove filter ${i + 1}`} onClick={() => { change((d) => { d.sample.filters.splice(i, 1); }); requestAnimationFrame(() => document.getElementById("repro-add-filter")?.focus()); }}><Icon name="x" size={14} /></button>
                  </div>
                ))}
                <div><button id="repro-add-filter" className="btn xs" onClick={() => change((d) => { d.sample.filters.push({ id: `f${Date.now()}`, column: columns[0], op: "between", value: [0, 100], description: `Keep rows with ${columns[0]} between 0 and 100`, evidence: "user", sources: [] }); })}><Icon name="plus" size={12} />Add filter</button></div>
                <label className="checkbox"><input type="checkbox" checked={sample.dropna?.enabled ?? true} onChange={(e) => change((d) => { d.sample.dropna.enabled = e.target.checked; })} />
                  {sample.dropna?.description} <EvidenceBadge ev={sample.dropna?.evidence ?? "inferred"} compact /><Sources sources={sample.dropna?.sources} max={1} /></label>
                {(sample.transforms ?? []).map((t: any) => (
                  <div key={t.id} className="row wrap" style={{ gap: 8 }}><EvidenceBadge ev={t.evidence} compact /><span>{t.description} → <code>{t.new_column}</code></span><Sources sources={t.sources} max={1} /></div>
                ))}
              </div>
            </div>

            {(sample.decisions ?? []).length > 0 && (
              <div className="plan-section">
                <h3>2. Researcher decisions</h3>
                <p className="small muted" style={{ marginBottom: 10 }}>Choices the paper does not settle on its own. Each shows where the current choice comes from. Changing one marks it as your decision.</p>
                {sample.decisions.map((dcs: any, i: number) => (
                  <div key={dcs.id} className="decision">
                    <div className="row between wrap"><strong>{dcs.question}</strong><span className="row" style={{ gap: 6 }}>{dcs.from_guide && <span className="badge outline" title="You chose this in the replication guide">From your guide</span>}<EvidenceBadge ev={dcs.evidence as Evidence} compact /></span></div>
                    <div className="row wrap" style={{ gap: 14, margin: "8px 0" }}>
                      {dcs.options.map((o: any) => (
                        <label key={o.value} className="checkbox"><input type="radio" name={dcs.id} checked={dcs.choice === o.value}
                          onChange={() => change((d) => { d.sample.decisions[i].choice = o.value; })} />{o.label}</label>
                      ))}
                    </div>
                    <div className="small muted">{dcs.rationale}</div>
                    {!!dcs.sources?.length && <div className="row wrap" style={{ gap: 6, marginTop: 6 }}><Sources sources={dcs.sources} max={2} /></div>}
                  </div>
                ))}
              </div>
            )}

            <div className="plan-section">
              <h3>3. {a.type === "regression" ? "Models" : "Summary statistics"}</h3>
              {a.type === "regression" && (
                <div className="stack">
                  <div className="row wrap" style={{ gap: 12 }}>
                    <div className="field" style={{ width: 220 }}><label htmlFor="repro-outcome">Outcome <EvidenceBadge ev={a.outcome_evidence ?? "inferred"} compact /></label>
                      <select id="repro-outcome" className="select" value={a.outcome ?? ""} onChange={(e) => change((d) => { d.analysis.outcome = e.target.value; })}>
                        <option value="">Choose…</option>{columns.map((c) => <option key={c}>{c}</option>)}</select></div>
                    <div className="field" style={{ width: 220 }}><label htmlFor="repro-model">Estimator</label>
                      <select id="repro-model" className="select" value={a.model} onChange={(e) => change((d) => { d.analysis.model = e.target.value; })}>
                        <option value="ols">OLS (linear / linear probability)</option><option value="logit">Logistic regression</option></select></div>
                  </div>
                  {(a.models ?? []).map((m: any, mi: number) => (
                    <div key={mi} className="panel-sunken stack tight">
                      <div className="row between"><strong>Model {m.name}</strong><span className="small muted">{m.description}</span></div>
                      <div className="chips">
                        {columns.filter((c) => c !== a.outcome).map((c) => {
                          const on = m.terms.includes(c);
                          return <button key={c} className={`chip-toggle${on ? " on" : ""}`} aria-pressed={on} onClick={() => change((d) => {
                            const mm = d.analysis.models[mi];
                            mm.terms = on ? mm.terms.filter((x: string) => x !== c) : [...mm.terms, c];
                            mm.squared = (mm.squared ?? []).filter((x: string) => mm.terms.includes(x));
                            mm.categorical = (mm.categorical ?? []).filter((x: string) => mm.terms.includes(x));
                          })}>{c}{m.categorical?.includes(c) ? " (categories)" : ""}{m.squared?.includes(c) ? " + squared" : ""}</button>;
                        })}
                      </div>
                    </div>
                  ))}
                  <div className="small muted">Key variable(s) from the table: {(a.key_terms ?? []).map((k: any) => `${k.row_label} → ${k.variable}`).join("; ") || "none matched"}. Controls come from <Sources sources={a.controls_source} max={1} /></div>
                </div>
              )}
              {a.type === "group_summary" && (
                <div className="stack">
                  <div className="field" style={{ width: 240 }}><label htmlFor="repro-group">Group columns by</label>
                    <select id="repro-group" className="select" value={a.group ?? ""} onChange={(e) => change((d) => { d.analysis.group = e.target.value || null; })}>
                      <option value="">{a.whole_sample ? "Whole sample (no grouping)" : "Choose…"}</option>{columns.map((c) => <option key={c}>{c}</option>)}</select></div>
                  <div className="table-wrap"><table className="table compact">
                    <thead><tr><th>Row in the paper</th><th>Statistic</th><th>Variable</th><th>Category</th></tr></thead>
                    <tbody>{(a.rows ?? []).map((r: any, i: number) => (
                      <tr key={i}><td>{r.label}</td>
                        <td><select className="select" style={{ height: 28 }} aria-label={`Statistic for ${r.label}`} value={r.stat} onChange={(e) => change((d) => { d.analysis.rows[i].stat = e.target.value; })}>
                          <option value="count">count</option><option value="mean">mean</option><option value="median">median</option><option value="pct">percent (mean × 100)</option><option value="sd">standard deviation</option><option value="min">minimum</option><option value="max">maximum</option></select></td>
                        <td>{r.stat === "count" && !r.variable ? <span className="subtle">— (all rows)</span> : <select className="select" style={{ height: 28 }} aria-label={`Variable for ${r.label}`} value={r.variable ?? ""} onChange={(e) => change((d) => { d.analysis.rows[i].variable = e.target.value; })}>{columns.map((c) => <option key={c}>{c}</option>)}</select>}</td>
                        <td className="small">{r.level ?? "—"}</td></tr>))}</tbody>
                  </table></div>
                </div>
              )}
            </div>

            <div className="plan-section">
              <div className="row between wrap">
                <h3>4. Compare with the paper</h3>
                {nComp > 0 && <button className={`btn sm${showPage ? "" : " paper"}`} onClick={() => setShowPage(!showPage)}>
                  <Icon name="paper" size={14} />{showPage ? "Hide the page" : "Check against the paper"}</button>}
              </div>
              <p className="small muted" style={{ margin: "6px 0 10px" }}>Reported values were read automatically from the PDF text, so check them before you approve. Select a row to see where its number is printed, and tick <strong>Checked</strong> once it agrees with the paper. A reproduced value matches when it is within the tolerance (by default: it rounds to the printed value).</p>
              {nComp > 0 && (
                <div className="row wrap" style={{ gap: 8, marginBottom: 10 }}>
                  <span className={`badge ${nVerified === nComp ? "ok" : nVerified ? "info" : "warn"}`}>{nVerified === nComp ? <Icon name="check" size={12} stroke={2.6} /> : null}{nVerified} of {nComp} values checked against the paper</span>
                  {nVerified < nComp && <span className="tiny subtle">Unchecked values are still compared, and the run record says they were not checked.</span>}
                </div>
              )}
              <div className={showPage && nComp > 0 ? "verify-grid" : ""}>
                <div style={{ minWidth: 0 }}>
                  {nComp === 0 ? <Callout tone="warn">No reported values to compare. Without them the result will be marked “could not be checked”. Add values you read from the paper below.</Callout> : (
                    <div className="table-wrap"><table className="table compact verify-table">
                      <thead><tr><th style={{ width: 70 }}>Checked</th><th>Value</th>{!showPage && <th>Output key</th>}<th className="num">Reported</th><th className="num">Tolerance (±)</th><th><span className="sr-only">Actions</span></th></tr></thead>
                      <tbody>{data.comparisons.map((c: any, i: number) => {
                        const editing = !showPage || editRow === c.id;
                        const printed = printedOf(c);
                        const edited = !enteredOf(c) && c.printed_raw !== undefined && String(c.printed_raw) !== String(c.reported_raw);
                        const preview = showPage && sel === c.id && focus && located ? locatedMessage(located.located, focus) : null;
                        return (
                          <Fragment key={c.id}>
                            <tr className={sel === c.id ? "selected" : undefined} onClick={() => setSel(c.id)} onFocusCapture={() => setSel(c.id)}>
                              <td><input type="checkbox" checked={!!c.verified} aria-label={`Checked ${c.label} against the paper`}
                                onChange={(e) => change((d) => { d.comparisons[i].verified = e.target.checked; })} /></td>
                              {editing ? (
                                <td className={showPage ? "stack tight" : undefined}>
                                  <input className="input" style={{ height: 28 }} value={c.label} aria-label="Value label" onChange={(e) => change((d) => { d.comparisons[i].label = e.target.value; })} />
                                  {showPage && <input className="input mono" style={{ height: 28 }} list="keys" value={c.key} aria-label={`Output key for ${c.label}`} onChange={(e) => change((d) => { d.comparisons[i].key = e.target.value; })} />}
                                  {showPage && <button className="btn xs ghost" onClick={(e) => { e.stopPropagation(); setEditRow(null); }}>Done</button>}
                                </td>
                              ) : (
                                <td>
                                  <div className="row" style={{ gap: 4, alignItems: "flex-start" }}>
                                    <div className="grow"><div className="small">{c.label}</div><div className="tiny subtle mono">{c.key}</div></div>
                                    <button className="icon-btn" aria-label={`Edit the label and output key of ${c.label}`} onClick={(e) => { e.stopPropagation(); setEditRow(c.id); }}><Icon name="edit" size={13} /></button>
                                  </div>
                                </td>
                              )}
                              {!showPage && <td><input className="input mono" style={{ height: 28, minWidth: 180 }} list="keys" value={c.key} aria-label={`Output key for ${c.label}`} onChange={(e) => change((d) => { d.comparisons[i].key = e.target.value; })} /></td>}
                              <td className="num">
                                <input className="input" style={{ height: 28, width: 100, textAlign: "right" }} type="number" step="any" value={c.reported ?? ""} aria-label={`Reported value for ${c.label}`}
                                  onChange={(e) => change((d) => {
                                    const x = d.comparisons[i];
                                    if (x.source && x.printed_raw === undefined) x.printed_raw = x.reported_raw; // keep the printed form once
                                    x.reported = e.target.value === "" ? null : Number(e.target.value);
                                    x.reported_raw = e.target.value;
                                    x.verified = false; // a changed value has to be checked again
                                  })} />
                                <div className="tiny subtle">{enteredOf(c) ? "entered by you" : edited ? <span style={{ color: "var(--warn)" }}>edited · printed {printed}</span> : printed && printed !== String(c.reported) ? `printed ${printed}` : null}</div>
                              </td>
                              <td className="num"><input className="input" style={{ height: 28, width: 90, textAlign: "right" }} type="number" step="any" value={c.tolerance?.value ?? 0} aria-label={`Tolerance for ${c.label}`} onChange={(e) => change((d) => { d.comparisons[i].tolerance = { type: "abs", value: Number(e.target.value), label: `±${e.target.value}` }; })} /></td>
                              <td><button className="icon-btn" aria-label={`Remove ${c.label}`} onClick={(e) => { e.stopPropagation(); if (sel === c.id) setSel(null); change((d) => { d.comparisons.splice(i, 1); }); requestAnimationFrame(() => addRef.current?.focus()); }}><Icon name="x" size={14} /></button></td>
                            </tr>
                            {preview && (
                              <tr className="pp-preview" aria-live="polite">
                                <td colSpan={5}>
                                  <div className={`small ${preview.tone === "warn" ? "t-warn" : "muted"}`}>{preview.text}</div>
                                  {located?.line && "span" in located.located && <code className="pp-preview-line">{located.line.slice(0, located.located.span[0])}<mark>{located.line.slice(located.located.span[0], located.located.span[1])}</mark>{located.line.slice(located.located.span[1])}</code>}
                                </td>
                              </tr>
                            )}
                          </Fragment>
                        );
                      })}</tbody>
                    </table></div>
                  )}
                  <datalist id="keys">{keys.map((k) => <option key={k} value={k} />)}</datalist>
                  <div style={{ marginTop: 8 }}><button ref={addRef} className="btn xs" onClick={() => { const id = `c${Date.now()}`; change((d) => { d.comparisons = [...(d.comparisons ?? []), { id, label: "New value", key: keys[0], kind: "value", reported: null, tolerance: { type: "abs", value: 0.001, label: "±0.001" }, evidence: "user" }]; }); setEditRow(id); setSel(id); }}><Icon name="plus" size={12} />Add a value to compare</button></div>
                </div>
                {showPage && nComp > 0 && <PagePane projectId={state.project.id} page={selected?.source?.page ?? data.target.page} anchor={data.target.label} focus={focus} onLocate={setLocated} />}
              </div>
            </div>
          </>
        )}

        <div className="plan-section stack">
          <Validation plan={plan} />
          {dirty && <div className="small" style={{ color: "var(--warn)" }}>Save your changes to re-validate the plan and refresh the code preview.</div>}
          <CodePreview plan={plan} label={authors ? "Authors' code (read-only)" : "Generated reproduction code"} />
        </div>
        <PlanActions plan={plan} dirty={dirty} onSave={save} onChanged={(p) => { setPlan(p); onChanged(p); }} runs={state.runs} tone="paper" />
      </div>
    </div>
  );
}

/** A filter edited in the plan: its description follows its values, and it is your decision from then on (the
 *  sample-flow ledger and the run log show the description). */
function relabel(f: any, edit: (f: any) => void) {
  edit(f);
  f.description = `Keep rows with ${f.column} between ${f.value?.[0]} and ${f.value?.[1]}`;
  if (f.evidence !== "user") { f.evidence_original = f.evidence_original ?? f.evidence; f.evidence = "user"; }
}

export default function ReproduceTab({ state, reload, planId, setPlanId }: { state: PaperState; reload: () => Promise<void>; planId: string | null; setPlanId: (id: string | null) => void }) {
  const create = useAsyncAction();
  const plan = useResource<PlanRec>(planId ? `/api/plans/${planId}` : null);
  const statuses = Object.values(state.results ?? {});
  const targetsChecked = { size: statuses.filter((x) => x.verdict && x.verdict !== "could_not_check").length };
  const matched = { size: statuses.filter((x) => x.verdict === "matched").length };

  if (planId) {
    if (plan.error) {
      const gone = (plan.error as { status?: number }).status === 404;
      return <div className="stack">
        <ErrorBox error={plan.error} onRetry={gone ? undefined : plan.reload} />
        <div><button className="btn" onClick={() => setPlanId(null)}><Icon name="chevleft" size={14} />Back to the results</button></div>
      </div>;
    }
    if (!plan.data) return <Loading label="Loading plan…" />;
    return <ReproPlanEditor initial={plan.data} state={state} onBack={() => setPlanId(null)}
      onChanged={(p) => { plan.setData(p); if (p.id !== planId) setPlanId(p.id); void reload(); }} />;
  }
  return (
    <div className="stack loose">
      <div className="card card-pad stack">
        <div className="row between wrap">
          <div><h2>Choose a result to reproduce</h2><div className="small muted">One result per plan. To cover more of the paper, reproduce each result as its own plan; runs are kept together in this project.</div></div>
        </div>
        <div className="row wrap" style={{ gap: 8 }}>
          <span className="badge">{state.targets.length} results detected</span>
          <span className="badge info">{targetsChecked.size} checked against the paper</span>
          <span className="badge ok">{matched.size} matched</span>
        </div>
        <Callout tone="neutral" icon="info">
          <span className="small">Coverage so far: {matched.size} of {state.targets.length} detected results matched by one of your own plans (runs that test other researcher decisions are not counted). {matched.size < state.targets.length || state.targets.length === 0
            ? "The paper as a whole has not been reproduced — only the results listed as matched have been checked."
            : "All detected tables and figures matched; claims in the text and results not detected as tables or figures have not been checked."}</span>
        </Callout>
        {!state.materials.has_data && <Callout tone="warn" title="No dataset attached">Reproductions need the data the paper used. Add it under Materials; until then, plans can be drafted but not run.</Callout>}
        <ErrorBox error={create.error} />
      </div>
      {state.targets.length === 0 && <Callout tone="warn">No tables or figures were detected in the PDF text. Automatic reproduction needs a table with printed values; the replication guide still lists the steps to follow manually.</Callout>}
      {(() => {
        const flagged = state.targets.filter((t) => state.consistency?.[t.id]?.n_flags);
        return flagged.length > 0 && (
          <div className="small cons-summary" role="note"><Icon name="alert" size={13} /> Consistency checks found flags in {flagged.map((t) => t.label).join(", ")}: see each table below. They are arithmetic on the printed numbers, not verdicts on the paper.</div>
        );
      })()}
      <div className="stack">
        {state.targets.map((t) => (
          <TargetCard key={t.id} t={t} state={state} busy={create.busy} onChanged={() => { void reload(); }}
            onPlan={(approach) => create.run(async () => { const p = await api.post<PlanRec>(`/api/papers/${state.project.id}/plans`, { target_id: t.id, approach }); await reload(); setPlanId(p.id); })} />
        ))}
      </div>
      {create.busy && <div className="row small"><Spinner />Drafting the plan from the paper, the data and the supplementary code…</div>}
      {state.plans.length > 0 && (
        <div className="stack tight">
          <h3>Existing plans</h3>
          <div className="table-wrap"><table className="table">
            <thead><tr><th>Plan</th><th>Status</th><th>Latest run</th><th><span className="sr-only">Actions</span></th></tr></thead>
            <tbody>{state.plans.map((p) => {
              const r = state.runs.find((x) => x.plan_id === p.id);
              return (
                <tr key={p.id}>
                  <td><button className="linklike" style={{ fontSize: 13, fontWeight: 560, textDecoration: "none", color: "var(--ink)" }} onClick={() => setPlanId(p.id)}>{p.title}</button></td>
                  <td><PlanStatus plan={p} /></td>
                  <td>{r ? <Link to={`/runs/${r.id}`} className="row" style={{ gap: 4 }}><StatusBadge run={r} /><VerdictBadge verdict={r.verdict} /></Link> : <span className="subtle small">not run</span>}</td>
                  <td><button className="btn xs" onClick={() => setPlanId(p.id)}>Open</button></td>
                </tr>
              );
            })}</tbody>
          </table></div>
        </div>
      )}
    </div>
  );
}
