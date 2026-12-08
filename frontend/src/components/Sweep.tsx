import { Link } from "react-router-dom";
import { api } from "../api";
import { useAsyncAction, useResource } from "../hooks";
import type { Run, RunLite } from "../types";
import { Icon } from "./Icon";
import { Callout, ErrorBox, fmtNum, Spinner } from "./ui";

interface Choice { id: string; label: string; primary: string; variant: string }
interface Vals { [name: string]: { value: number | null; p: number | null } }
interface SweepRec {
  primary: { plan_id: string; run: RunLite | null; running: boolean; n_used: number | null; values: Vals };
  variants: { plan_id: string; choice: Choice; run: RunLite | null; running: boolean; n_used: number | null; values: Vals; holds: Record<string, boolean | null> }[];
  proposed: Choice[]; max: number; rule: string;
}

function show(vals: Vals, names: string[]) {
  const parts = names.filter((k) => vals[k]).map((k) => `${k}: ${fmtNum(vals[k].value ?? NaN, 3)}${vals[k].p != null ? ` (p ${vals[k].p! < 0.001 ? "< 0.001" : fmtNum(vals[k].p!, 2)})` : ""}`);
  return parts.length ? parts.join("; ") : "—";
}

/** A dataset analysis beside the variants of the choices its plan settled (exploratory; services/datasets/sweep.py). */
export function SweepPanel({ run }: { run: Run }) {
  const snap = run.plan_snapshot ?? {};
  const variantOf: string | undefined = snap.variant_of;
  const planId = variantOf ?? run.plan_id;
  const sw = useResource<SweepRec>(planId ? `/api/plans/${planId}/sweep` : null,
    (d) => d.primary.running || d.variants.some((v) => v.running), 2500);
  const act = useAsyncAction();
  if (variantOf && snap.sweep_choice) {
    const c = snap.sweep_choice as Choice;
    const primaryRun = sw.data?.primary.run;
    return (
      <Callout tone="warn" icon="layers" title={`Exploratory variant: ${c.label} ${c.variant}`}>
        <div className="small">The plan as approved has them {c.primary}. This run changes only that choice, to show how much the result depends on it; it is not the planned analysis.
          {primaryRun && <> <Link to={`/runs/${primaryRun.id}`}>Open the primary result</Link>.</>}</div>
      </Callout>
    );
  }
  const d = sw.data;
  if (!d || (!d.variants.length && !d.proposed.length)) return null;
  const names = Object.keys(d.primary.values).slice(0, 3);
  const start = () => act.run(async () => { await api.post<{ run_ids: string[] }>(`/api/plans/${planId}/sweep`); await sw.reload(); });
  return (
    <section className="card card-pad stack tight" aria-labelledby={`sweep-${planId}`}>
      <div className="row between wrap">
        <h3 id={`sweep-${planId}`} style={{ margin: 0 }}>Robustness sweep <span className="badge">exploratory</span></h3>
        {d.proposed.length > 0 && <button className="btn sm" aria-disabled={act.busy} onClick={() => { if (!act.busy) void start(); }}>
          {act.busy && <Spinner />}<Icon name="layers" size={13} />{d.variants.length ? `Run the remaining ${d.proposed.length}` : `Run ${d.proposed.length} variant${d.proposed.length === 1 ? "" : "s"}`}</button>}
      </div>
      <div className="small muted">The plan settled {d.variants.length + d.proposed.length} choice{d.variants.length + d.proposed.length === 1 ? "" : "s"} that could reasonably have gone another way. Each variant changes one of them and runs as its own approved plan; all are shown, none is preferred, and none replaces the planned result.</div>
      <ErrorBox error={act.error} />
      {d.variants.length > 0 ? (
        <div className="table-wrap"><table className="table compact">
          <caption className="sr-only">The planned result beside each variant</caption>
          <thead><tr><th scope="col">Analysis</th><th scope="col">As planned</th><th scope="col" className="num">Rows used</th><th scope="col">Result</th><th scope="col">Same conclusion</th></tr></thead>
          <tbody>
            <tr><th scope="row">Primary (as planned)</th><td className="small">—</td><td className="num">{d.primary.n_used?.toLocaleString() ?? "—"}</td><td className="small">{show(d.primary.values, names)}</td><td className="small subtle">—</td></tr>
            {d.variants.map((v) => {
              const held = Object.values(v.holds).filter((x) => x !== null) as boolean[];
              return (
                <tr key={v.plan_id}>
                  <th scope="row">{v.choice.label}: {v.choice.variant}{v.run && <div className="tiny"><Link to={`/runs/${v.run.id}`}>run {v.run.id}</Link></div>}</th>
                  <td className="small">{v.choice.primary}</td>
                  <td className="num">{v.running ? <Spinner /> : v.n_used?.toLocaleString() ?? "—"}</td>
                  <td className="small">{v.running ? "running…" : v.run?.status === "failed" ? "the run failed" : show(v.values, names)}</td>
                  <td className="small">{v.running ? "" : held.length ? (held.every(Boolean) ? <span className="badge ok">yes</span> : <span className="badge warn">no ({held.filter((x) => !x).length} of {held.length})</span>) : <span className="subtle">not judged</span>}</td>
                </tr>
              );
            })}
          </tbody>
        </table></div>
      ) : (
        <ul className="clean small">{d.proposed.map((c) => <li key={c.id}><strong>{c.label}</strong>: as planned, {c.primary}; the variant would have them {c.variant}.</li>)}</ul>
      )}
      <div className="tiny subtle">{d.rule}</div>
    </section>
  );
}
