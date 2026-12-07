import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { useAsyncAction, useResource } from "../hooks";
import type { Run, RunLite } from "../types";
import { Icon } from "./Icon";
import { StatusBadge } from "./RunView";
import { ConfirmDialog, ErrorBox } from "./ui";

interface Variants {
  root_id: string; root_title: string; mode: "all" | "one_at_a_time" | "none"; max: number;
  decisions: { id: string; short: string; question: string; options: { value: string; label: string }[]; choice: string }[];
  rows: { plan_id: string; title: string; is_root: boolean; choices: Record<string, string>; changed: string[];
    run: RunLite | null; n_matched: number | null; n_checked: number | null; n_runs: number }[];
  sensitivity: { id: string; short: string; effect: "none" | "worse" | "better" | "mixed" | "untested" }[];
  proposed: { choices: Record<string, string>; changed: string[] }[];
}

const active = (r: RunLite | null) => !!r && (r.status === "queued" || r.status === "running");

/** Run a reproduction once per alternative researcher decision, and show which combination matches the paper. */
export function DecisionVariants({ run }: { run: Run }) {
  const eligible = run.kind === "reproduction" && run.code_origin === "template" && !!run.plan_id && run.status !== "queued" && run.status !== "running";
  const v = useResource<Variants>(eligible ? `/api/plans/${run.plan_id}/variants` : null, (d) => d.rows.some((r) => active(r.run)));
  const [confirming, setConfirming] = useState(false);
  const act = useAsyncAction();
  if (!eligible || !v.data || v.data.decisions.length === 0) return null;
  const d = v.data;
  const rootRun = d.rows.find((r) => r.is_root)?.run;
  const running = d.rows.filter((r) => active(r.run)).length;
  const best = d.rows.filter((r) => r.n_checked).sort((a, b) => (b.n_matched ?? 0) - (a.n_matched ?? 0))[0];
  const nDec = d.decisions.length;

  return (
    <section className="card variants" id="variants" aria-labelledby="variants-title">
      <div className="card-head">
        <div className="grow">
          <div className="kicker">Researcher decisions</div>
          <h3 id="variants-title" style={{ marginTop: 2 }}>Try the other options</h3>
        </div>
        {d.proposed.length > 0 && (
          <button className="btn paper sm" disabled={act.busy || running > 0} onClick={() => setConfirming(true)}>
            <Icon name="play" size={13} />Run {d.proposed.length} variant{d.proposed.length > 1 ? "s" : ""}
          </button>
        )}
      </div>
      <div className="card-body stack">
        <p className="small muted" style={{ margin: 0 }}>
          The paper leaves {nDec} choice{nDec > 1 ? "s" : ""} open. Running the plan once per alternative shows which choice explains a
          difference from the paper. Each variant is its own recorded run with its own code.
          {d.rows.length > 1 && best && ` Best so far: ${best.n_matched} of ${best.n_checked} values matched${best.is_root ? " with your plan's choices" : ""}.`}
        </p>
        {d.sensitivity.some((x) => x.effect !== "untested") && running === 0 && (
          <ul className="sens-list" aria-label="Which decisions matter">
            {d.sensitivity.filter((x) => x.effect !== "untested").map((x) => (
              <li key={x.id} className={`sens-${x.effect}`}>
                <strong>{x.short}</strong>{" "}
                {{ none: "does not change the match: every option gives the same result.",
                   worse: "matters: changing it from your plan's choice matches fewer values.",
                   better: "matters: another option matches more values than your plan's choice.",
                   mixed: "matters: some options match more values, others fewer.", untested: "" }[x.effect]}
              </li>
            ))}
          </ul>
        )}
        {running > 0 && <div className="small" role="status"><span className="pulse" /> {running} variant{running > 1 ? "s" : ""} running…</div>}
        <ErrorBox error={act.error} />
        {d.rows.length > 1 ? (
          <div className="table-wrap"><table className="table compact">
            <thead><tr><th>Run</th>{d.decisions.map((x) => <th key={x.id} title={x.question}>{x.short}</th>)}<th className="num">Matched</th><th /></tr></thead>
            <tbody>{d.rows.map((r) => (
              <tr key={r.plan_id} className={r.run?.id === run.id ? "selected" : undefined}>
                <td className="nowrap">{r.run ? <Link to={`/runs/${r.run.id}`}>{r.is_root ? "Your plan" : "Variant"}</Link> : (r.is_root ? "Your plan" : "Variant")}{r.run?.id === run.id && <span className="tiny subtle"> · this run</span>}{r.n_runs > 1 && <span className="tiny subtle"> · {r.n_runs} runs</span>}</td>
                {d.decisions.map((x) => <td key={x.id} className={r.changed.includes(x.id) ? "var-changed" : "muted"}>{r.choices[x.id]}</td>)}
                <td className="num nowrap">{active(r.run) ? <StatusBadge run={r.run!} /> : r.n_checked ? <span className={`badge ${r.n_matched === r.n_checked ? "ok" : r.n_matched ? "warn" : "bad"}`}>{r.n_matched} / {r.n_checked}</span> : <span className="subtle small">—</span>}</td>
                <td className="nowrap">{rootRun && r.run && r.run.id !== rootRun.id && !active(r.run) && <Link className="btn xs ghost" to={`/runs/compare?a=${rootRun.id}&b=${r.run.id}`}>Compare</Link>}</td>
              </tr>
            ))}</tbody>
          </table></div>
        ) : d.proposed.length > 0 ? <div className="small subtle">No variants have run yet.</div> : null}
        {d.rows.length > 1 && d.proposed.length === 0 && running === 0 && <div className="tiny subtle">Every proposed variant has run. Changed choices are shown in bold.</div>}
      </div>
      {confirming && (
        <ConfirmDialog title={`Approve and run ${d.proposed.length} variant${d.proposed.length > 1 ? "s" : ""}?`} confirmLabel="Approve and run" busy={act.busy}
          onCancel={() => setConfirming(false)}
          onConfirm={() => act.run(async () => { await api.post(`/api/plans/${run.plan_id}/variants`); setConfirming(false); await v.reload(); })}>
          <p className="small" style={{ marginTop: 0 }}>Each variant copies the approved plan “{d.root_title}” and changes only the choices listed. Everything else stays the same: the sample, the models and the values compared.
            {d.mode === "one_at_a_time" ? ` Trying every combination would need more than ${d.max} runs, so one decision is changed at a time.` : " Every combination of the open choices is covered."}</p>
          <ol className="clean small variant-list">
            {d.proposed.map((p, i) => (
              <li key={i}>{p.changed.map((id) => { const x = d.decisions.find((y) => y.id === id)!; return <div key={id}><span className="subtle">{x.short}:</span> <strong>{p.choices[id]}</strong></div>; })}</li>
            ))}
          </ol>
          <p className="tiny subtle" style={{ marginBottom: 0 }}>They run in the same sandbox as the original, with no network access.</p>
        </ConfirmDialog>
      )}
    </section>
  );
}
