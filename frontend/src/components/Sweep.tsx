import { Link } from "react-router-dom";
import { api } from "../api";
import { useAsyncAction, useResource } from "../hooks";
import type { Run, RunLite } from "../types";
import { Icon } from "./Icon";
import { Callout, ErrorBox, fmtNum, keepWhole, Spinner } from "./ui";

interface Choice { id: string; label: string; primary: string; variant: string }
interface Vals { [name: string]: { value: number | null; p: number | null } }
interface SweepRec {
  primary: { plan_id: string; run: RunLite | null; running: boolean; n_used: number | null; values: Vals };
  variants: { plan_id: string; choice: Choice; run: RunLite | null; running: boolean; n_used: number | null; error?: string | null; values: Vals; holds: Record<string, boolean | null>; unchanged?: boolean; change: Record<string, { diff: number; relative: number | null } | null> }[];
  proposed: Choice[]; max: number; rule: string;
}

function show(vals: Vals, names: string[]) {
  const parts = names.filter((k) => vals[k]).map((k) => `${k}: ${minus(fmtNum(vals[k].value ?? NaN, 3))}${vals[k].p != null ? ` (p ${vals[k].p! < 0.001 ? "< 0.001" : `= ${vals[k].p!.toFixed(3)}`})` : ""}`);
  return parts.length ? keepWhole(parts.join("; ")) : "—";
}

/** Typographic minus signs in a number, the exponent's included. */
const minus = (t: string) => t.replace(/-/g, "−");

/** How a variant moved the primary's value, in words: "sign reversed" when it crossed zero, a plain relative change
 *  for fit statistics (R², accuracy), otherwise the change in magnitude (−0.190 → −0.173 is 9% weaker, not "+9%"). */
export function changeWords(key: string, a: number | null | undefined, b: number | null | undefined): string | null {
  if (a == null || b == null || a === 0) return null;
  const fit = /R²|accuracy|AUC|R2\b/i.test(key);
  if (a * b < 0 && !fit) return "sign reversed";  // (a fit statistic below 0 is worse, not reversed)
  const r = fit ? (b - a) / Math.abs(a) : (Math.abs(b) - Math.abs(a)) / Math.abs(a);
  const pct = Math.round(r * 100);
  return `${fit ? "relative change" : "magnitude"} ${pct === 0 ? "0" : `${pct > 0 ? "+" : "−"}${Math.abs(pct)}`}%`;
}

/** On a variant's run: what it changes, at the top of the results. */
export function SweepVariantCallout({ run }: { run: Run }) {
  const snap = run.plan_snapshot ?? {};
  const c = snap.sweep_choice as Choice | undefined;
  const sw = useResource<SweepRec>(snap.variant_of ? `/api/plans/${snap.variant_of}/sweep` : null);
  if (!snap.variant_of || !c) return null;
  const primaryRun = sw.data?.primary.run;
  return (
    <Callout tone="warn" icon="layers" title={`Exploratory variant: ${c.label}: ${c.variant}`}>
      <div className="small">As approved, the plan has {c.label.charAt(0).toLowerCase() + c.label.slice(1)}: {c.primary}. This run changes only that choice, to show how much the result depends on it; it is not the planned analysis.
        {primaryRun && <> <Link to={`/runs/${primaryRun.id}`}>Open the planned result</Link>.</>}</div>
    </Callout>
  );
}

/** A dataset analysis beside the variants of the choices its plan settled (exploratory; services/datasets/sweep.py). */
export function SweepPanel({ run }: { run: Run }) {
  const snap = run.plan_snapshot ?? {};
  const variantOf: string | undefined = snap.variant_of;
  const planId = variantOf ?? run.plan_id;
  const sw = useResource<SweepRec>(planId ? `/api/plans/${planId}/sweep` : null,
    (d) => d.primary.running || d.variants.some((v) => v.running), 2500);
  const act = useAsyncAction();
  if (variantOf) return null;  // (SweepVariantCallout, at the top of the results)
  const d = sw.data;
  if (!d || (!d.variants.length && !d.proposed.length)) return null;
  const names = Object.keys(d.primary.values).slice(0, 3);
  const allUnchanged = d.variants.length > 0 && d.variants.every((v) => v.unchanged);
  const start = () => act.run(async () => {
    await api.post<{ run_ids: string[] }>(`/api/plans/${planId}/sweep`); await sw.reload();
    requestAnimationFrame(() => document.getElementById(`sweep-${planId}`)?.focus());
  });
  return (
    <section className="card card-pad stack tight" aria-labelledby={`sweep-${planId}`}>
      <div className="row between wrap">
        <h3 id={`sweep-${planId}`} tabIndex={-1} style={{ margin: 0 }}>Robustness sweep <span className="badge">exploratory</span></h3>
        {d.proposed.length > 0 && <button className="btn sm" aria-disabled={act.busy} onClick={() => { if (!act.busy) void start(); }}>
          {act.busy && <Spinner />}<Icon name="layers" size={13} />{d.variants.length ? `Run the remaining ${d.proposed.length}` : `Run ${d.proposed.length} variant${d.proposed.length === 1 ? "" : "s"}`}</button>}
      </div>
      <div className="small muted">The plan settled {d.variants.length + d.proposed.length} choice{d.variants.length + d.proposed.length === 1 ? "" : "s"} that could reasonably have gone another way. Each variant changes one of them and runs as its own approved plan; all are shown, none is preferred, and none replaces the planned result.</div>
      <ErrorBox error={act.error} />
      {allUnchanged && <div className="small" role="note"><strong>No variant changed the data or the result</strong>, so this sweep says nothing about how robust the result is.</div>}
      {d.variants.length > 0 ? (
        <div className="table-wrap"><table className="table compact sweep-table">
          <caption className="sr-only">The planned result beside each variant</caption>
          <thead><tr><th scope="col">Analysis</th><th scope="col">As planned</th><th scope="col" className="num">Rows used</th><th scope="col">Result</th><th scope="col">Same conclusion</th></tr></thead>
          <tbody>
            <tr><th scope="row">Primary (as planned)</th><td className="small" data-label="As planned">—</td><td className="num" data-label="Rows used">{d.primary.n_used?.toLocaleString() ?? "—"}</td><td className="small" data-label="Result">{show(d.primary.values, names)}</td><td className="small subtle" data-label="Same conclusion">—</td></tr>
            {d.variants.map((v) => {
              const held = Object.values(v.holds).filter((x) => x !== null) as boolean[];
              return (
                <tr key={v.plan_id}>
                  <th scope="row">{keepWhole(`${v.choice.label}: ${v.choice.variant}`)}{v.run && <div className="tiny"><Link to={`/runs/${v.run.id}`}>run {v.run.id}</Link></div>}</th>
                  <td className="small" data-label="As planned">{v.choice.primary}</td>
                  <td className="num" data-label="Rows used">{v.running ? <Spinner /> : v.n_used?.toLocaleString() ?? "—"}</td>
                  <td className="small" data-label="Result">{v.running ? "running…" : v.run?.status === "failed" ? `the run failed${v.error ? `: ${v.error}` : ""}` : show(v.values, names)}</td>
                  <td className="small" data-label="Same conclusion">{v.running ? "" : held.length ? (held.every(Boolean) ? <span className="badge ok">yes</span> : <span className="badge warn">no ({held.filter((x) => !x).length} of {held.length})</span>) : <span className="subtle">not judged</span>}
                    {!v.running && Object.values(v.change ?? {}).some((ch) => ch && ch.relative != null && Math.abs(ch.relative) >= 0.5) && <> <span className="badge warn">large change</span></>}
                    {!v.running && (() => {
                      const changes = Object.entries(v.change ?? {}).filter(([, c]) => c);
                      if (v.unchanged) return <div className="tiny subtle">{allUnchanged ? "changed nothing" : "changed nothing: the same rows, estimates and p-values, so it says nothing about robustness"}</div>;
                      if (changes.length && changes.every(([, c]) => c!.diff === 0)) return <div className="tiny subtle">estimates unchanged (only the standard errors differ)</div>;
                      // The largest change, named, in words.
                      const [key, ch] = changes.sort(([, a], [, b]) => Math.abs(b!.relative ?? 0) - Math.abs(a!.relative ?? 0))[0] ?? [];
                      if (!ch || !key) return null;
                      const words = changeWords(key, d.primary.values[key]?.value, v.values[key]?.value);
                      return <div className="tiny subtle">{keepWhole(`${changes.length > 1 ? `${key}: ` : ""}change ${minus(fmtNum(ch.diff, 3))}${words ? ` (${words})` : ""}`)}</div>;
                    })()}</td>
                </tr>
              );
            })}
          </tbody>
        </table></div>
      ) : (
        <ul className="clean small">{d.proposed.map((c) => <li key={c.id}><strong>{c.label}</strong>: {keepWhole(`as planned, ${c.primary}; the variant would have them ${c.variant}.`)}</li>)}</ul>
      )}
      <div className="tiny subtle">{keepWhole(d.rule)}</div>
    </section>
  );
}
