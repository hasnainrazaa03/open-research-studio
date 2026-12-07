import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { useAsyncAction, useResource } from "../hooks";
import type { Run, RunLite } from "../types";
import { Icon } from "./Icon";
import { ConfirmDialog, ErrorBox } from "./ui";

type Effect = "no_change" | "within_rounding" | "worse" | "better" | "mixed" | "changes_unchecked" | "untested";

interface Variants {
  base_id: string; base_title: string; mode: "all" | "one_at_a_time" | "none"; max: number;
  decision_sources: Record<string, number>;
  decisions: { id: string; short: string; question: string; options: { value: string; label: string }[]; choice: string }[];
  rows: { plan_id: string; title: string; is_base: boolean; choices: Record<string, string>; changed: string[];
    run: RunLite | null; n_matched: number | null; n_checked: number | null; n_runs: number; running: boolean }[];
  sensitivity: { id: string; short: string; effect: Effect }[];
  best: { n_matched: number; n_checked: number; n_combinations: number } | null;
  proposed: { choices: Record<string, string>; changed: string[] }[];
}

const EFFECT: Record<Effect, string> = {
  no_change: "makes no difference: the computed values are identical with every option tried.",
  within_rounding: "moves the computed values slightly, but they still round to the same printed numbers.",
  worse: "matters: switching away from the base plan's choice matches fewer printed values.",
  better: "matters: another option matches more printed values than the base plan's choice.",
  mixed: "matters: some options match more printed values, others fewer.",
  changes_unchecked: "changes the computed values, but nothing is compared with the paper yet.",
  untested: "",
};

const SOURCE: Record<string, string> = { supplement: "settled by the authors' code", stated: "stated in the paper", inferred: "inferred (the paper is silent)", user: "chosen by you" };

/** Run a reproduction once per alternative researcher decision, and show how each choice affects the result. */
export function DecisionVariants({ run }: { run: Run }) {
  const eligible = run.kind === "reproduction" && run.code_origin === "template" && !!run.plan_id && run.status !== "queued" && run.status !== "running";
  const v = useResource<Variants>(eligible ? `/api/plans/${run.plan_id}/variants` : null, (d) => d.rows.some((r) => r.running));
  const [confirming, setConfirming] = useState(false);
  const act = useAsyncAction();
  if (!eligible || !v.data || v.data.decisions.length === 0) return null;
  const d = v.data;
  const baseRun = d.rows.find((r) => r.is_base)?.run;
  const running = d.rows.filter((r) => r.running).length;
  const nDec = d.decisions.length;
  const nothingChecked = !d.rows.some((r) => r.n_checked);
  const describe = (r: Variants["rows"][number]) => r.changed.length
    ? r.changed.map((id) => `${d.decisions.find((x) => x.id === id)?.short}: ${r.choices[id]}`).join("; ")
    : "the base plan's choices";

  return (
    <section className="card variants" id="variants" aria-labelledby="variants-title">
      <div className="card-head">
        <div className="grow">
          <div className="kicker">Researcher decisions</div>
          <h3 id="variants-title" style={{ marginTop: 2 }}>Try the other options</h3>
        </div>
        {d.proposed.length > 0 && !nothingChecked && (
          <button className="btn paper sm" disabled={act.busy || running > 0} onClick={() => setConfirming(true)}>
            <Icon name="play" size={13} />Run {d.proposed.length} variant{d.proposed.length > 1 ? "s" : ""}
          </button>
        )}
      </div>
      <div className="card-body stack">
        <p className="small muted" style={{ margin: 0 }}>
          This plan has {nDec} researcher decision{nDec > 1 ? "s" : ""} ({Object.entries(d.decision_sources).map(([k, n]) => `${n} ${SOURCE[k] ?? k}`).join(", ")}).
          Running the plan with the other options shows how much the result depends on them.
          {d.mode === "one_at_a_time" ? " Options are changed one at a time, so combinations of changes are not tested." : ""}
          {" "}Each variant is its own recorded run with its own code.
        </p>
        {nothingChecked && <div className="callout warn small"><Icon name="alert" className="ic" /><div>This plan compares no values with the paper, so variants could not show which options match it. Add the paper's reported values to the plan first.</div></div>}
        {d.best && d.rows.length > 1 && running === 0 && (
          <div className="small"><strong>{d.best.n_combinations > 1 ? `${d.best.n_combinations} combinations` : "One combination"}</strong> match{d.best.n_combinations > 1 ? "" : "es"} the most printed values ({d.best.n_matched} of {d.best.n_checked}).
            {d.best.n_combinations > 1 ? " Matching the printed numbers does not tell them apart." : ""}</div>
        )}
        {d.sensitivity.some((x) => x.effect !== "untested") && running === 0 && (
          <ul className="sens-list" aria-label="How each decision affects the result">
            {d.sensitivity.filter((x) => x.effect !== "untested").map((x) => (
              <li key={x.id} className={`sens-${x.effect}`}><span><strong>{x.short}</strong> {EFFECT[x.effect]}</span></li>
            ))}
          </ul>
        )}
        {running > 0 && <div className="small" role="status"><span className="pulse" /> {running} run{running > 1 ? "s" : ""} in progress…</div>}
        <ErrorBox error={act.error} />
        {d.rows.length > 1 ? (
          <div className="table-wrap"><table className="table compact">
            <thead><tr><th>Run</th>{d.decisions.map((x) => <th key={x.id} title={x.question}>{x.short}</th>)}<th className="num">Matched</th><th><span className="sr-only">Actions</span></th></tr></thead>
            <tbody>{d.rows.map((r) => {
              const name = r.is_base ? "Base plan" : "Variant";
              return (
                <tr key={r.plan_id} className={r.run?.id === run.id ? "selected" : undefined}>
                  <td className="nowrap">
                    {r.run ? <Link to={`/runs/${r.run.id}`} aria-label={`Open ${name.toLowerCase()} run: ${describe(r)}`}>{name}</Link> : name}
                    {r.run?.id === run.id && <span className="tiny subtle"> · this run</span>}
                    {r.n_runs > 1 && <span className="tiny subtle"> · {r.n_runs} runs</span>}
                  </td>
                  {d.decisions.map((x) => <td key={x.id} className={r.changed.includes(x.id) ? "var-changed" : "muted"}>{r.choices[x.id]}</td>)}
                  <td className="num nowrap">{r.running && !r.run ? <span className="badge info"><span className="pulse" />Running</span> : r.n_checked ? <span className={`badge ${r.n_matched === r.n_checked ? "ok" : r.n_matched ? "warn" : "bad"}`}>{r.n_matched} / {r.n_checked}</span> : <span className="subtle small">—</span>}</td>
                  <td className="nowrap">{baseRun && r.run && r.run.id !== baseRun.id && <Link className="btn xs ghost" to={`/runs/compare?a=${baseRun.id}&b=${r.run.id}`} aria-label={`Compare the base plan with the variant: ${describe(r)}`}>Compare</Link>}</td>
                </tr>
              );
            })}</tbody>
          </table></div>
        ) : d.proposed.length > 0 && !nothingChecked ? <div className="small subtle">No variants have run yet.</div> : null}
        {d.rows.length > 1 && <p className="tiny subtle scroll-hint">Scroll the table sideways to see every column.</p>}
        {d.rows.length > 1 && d.proposed.length === 0 && running === 0 && <div className="tiny subtle">Every proposed variant has run. Changed choices are in bold. “Base plan” is the plan as drafted from the paper.</div>}
      </div>
      {confirming && (
        <ConfirmDialog title={`Approve and run ${d.proposed.length} variant${d.proposed.length > 1 ? "s" : ""}?`} confirmLabel="Approve and run" busy={act.busy}
          onCancel={() => setConfirming(false)}
          onConfirm={() => act.run(async () => { await api.post(`/api/plans/${run.plan_id}/variants`); setConfirming(false); await v.reload(); })}>
          <p className="small" style={{ marginTop: 0 }}>Each variant copies the base plan “{d.base_title}” and changes only the decisions listed. Its filters, model terms and compared values stay the same, though a decision can still change the sample (keeping zeros keeps more rows, for example).
            {d.mode === "one_at_a_time" ? ` Trying every combination would need more than ${d.max} runs, so one decision is changed at a time.` : " Every combination of the options is covered."}</p>
          <ol className="clean small variant-list">
            {d.proposed.map((p, i) => (
              <li key={i}>{p.changed.map((id) => { const x = d.decisions.find((y) => y.id === id)!; return <div key={id}><span className="subtle">{x.short}:</span> <strong>{p.choices[id]}</strong></div>; })}</li>
            ))}
          </ol>
          <p className="tiny subtle" style={{ marginBottom: 0 }}>They run in the same sandbox as the original, with no network access. Variant choices are recorded as sensitivity tests, not as the paper's or the authors' choices.</p>
        </ConfirmDialog>
      )}
    </section>
  );
}
