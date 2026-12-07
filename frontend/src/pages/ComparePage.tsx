import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { displayTitle, projPath, useAppName, useCrumbs } from "../context";
import { comparableRuns, CompareWith, runOption } from "../components/CompareWith";
import { Icon } from "../components/Icon";
import { StatusBadge, VerdictBadge } from "../components/RunView";
import { Callout, EmptyState, fmtDate, fmtNum, Loading } from "../components/ui";
import { useDocumentTitle, useResource } from "../hooks";
import type { ApiError } from "../api";
import type { CompareSide, Run, RunComparison, RunLite } from "../types";

const STATUS: Record<string, { label: string; cls: string }> = {
  match: { label: "Match", cls: "ok" }, mismatch: { label: "Mismatch", cls: "bad" }, not_checked: { label: "Not checked", cls: "" },
};

function Side({ s, letter, options, onPick }: { s: CompareSide; letter: "A" | "B"; options: RunLite[]; onPick: (id: string) => void }) {
  return (
    <div className="card card-pad cmp-side">
      <div className="row" style={{ gap: 8 }}>
        <span className="cmp-letter" aria-hidden="true">{letter}</span>
        <span className="small subtle">{letter === "A" ? "Earlier run" : "Later run"} · {fmtDate(s.created_at)} · #{s.id.slice(0, 6)}</span>
      </div>
      <h3 style={{ margin: "10px 0 6px" }}><Link to={`/runs/${s.id}`}>{s.title}</Link></h3>
      <div className="row wrap" style={{ gap: 6 }}>
        <StatusBadge run={{ status: s.status, mode: "executed" }} /><VerdictBadge verdict={s.verdict} />
        {s.plan_version && <span className="badge outline">Plan v{s.plan_version}</span>}
        {s.data_version && <span className="badge outline">Data v{s.data_version}</span>}
      </div>
      {s.error ? <p className="small" style={{ margin: "8px 0 0", color: "var(--bad)" }}><Icon name="alert" size={13} /> {s.error}</p>
        : s.summary && <p className="small muted" style={{ margin: "8px 0 0" }}>{s.summary}</p>}
      {options.length > 0 && (
        <label className="cmp-pick">
          <span className="tiny subtle">Compare a different run as {letter}</span>
          <select className="select" value={s.id} onChange={(e) => onPick(e.target.value)}>
            {!options.some((r) => r.id === s.id) && <option value={s.id}>{s.title.slice(0, 56)} (this run)</option>}
            {options.map((r) => <option key={r.id} value={r.id}>{runOption(r)}</option>)}
          </select>
        </label>
      )}
    </div>
  );
}

const fmtChange = (v: number | null) => {
  if (v === null) return "—";
  if (v === 0) return "0";
  const sign = v > 0 ? "+" : "−";
  const a = Math.abs(v);
  return sign + (a < 1e-4 ? a.toExponential(2) : a < 1 ? a.toFixed(5) : fmtNum(a, 4));
};

/** Explains why two runs cannot be compared and offers a way on, instead of a useless retry. */
function CannotCompare({ a, message }: { a: string | null; message: string }) {
  const run = useResource<Run>(a ? `/api/runs/${a}` : null);
  return (
    <div className="page">
      <div className="card"><EmptyState icon="history" title="These runs cannot be compared"
        action={<div className="row wrap" style={{ justifyContent: "center" }}>
          {run.data && <Link className="btn" to={`/runs/${run.data.id}`}>Back to the run</Link>}
          <Link className="btn" to="/runs">Run history</Link>
        </div>}>
        {message}
        {run.data && <div style={{ marginTop: 12 }}><CompareWith run={run.data} /></div>}
      </EmptyState></div>
    </div>
  );
}

export default function ComparePage() {
  const [params] = useSearchParams();
  const nav = useNavigate();
  const a = params.get("a"), b = params.get("b");
  const ok = !!a && !!b && a !== b;
  const res = useResource<RunComparison>(ok ? `/api/runs/compare?a=${a}&b=${b}` : null);
  const c = res.data;
  const runs = useResource<RunLite[]>(c?.project ? `/api/runs?project_id=${c.project.id}` : null);
  useDocumentTitle("Compare runs", useAppName());
  useCrumbs(c?.project ? [
    { label: c.project.kind === "paper" ? "Paper studies" : "Datasets", to: c.project.kind === "paper" ? "/papers" : "/datasets" },
    { label: displayTitle(c.project), to: projPath(c.project.kind, c.project.id) },
    { label: "Compare runs" },
  ] : [{ label: "Run history", to: "/runs" }, { label: "Compare runs" }]);

  if (!a && !b) return <div className="page"><div className="card"><EmptyState icon="history" title="Choose two runs to compare" action={<Link className="btn primary" to="/runs">Open run history</Link>}>Open a run and use “Compare with” to pick a second run of the same result.</EmptyState></div></div>;
  if (!a || !b) return <CannotCompare a={a ?? b} message="Pick a second run of the same result to compare with." />;
  if (a === b) return <CannotCompare a={a} message="Both sides are the same run. Pick a different run to compare with." />;
  if (res.error) return <CannotCompare a={a} message={(res.error as ApiError).message} />;
  if (!c) return <div className="page"><Loading label="Comparing runs…" /></div>;

  const runA = runs.data?.find((r) => r.id === c.a.id);
  const pick = (which: "a" | "b", id: string) => nav(`/runs/compare?a=${which === "a" ? id : c.a.id}&b=${which === "b" ? id : c.b.id}`, { replace: true });
  const choices = runA ? comparableRuns({ ...runA, id: "" }, runs.data ?? []) : [];
  const repro = c.kind === "reproduction";
  const bothOk = c.a.status === "succeeded" && c.b.status === "succeeded";
  const flipped = bothOk ? c.values.filter((v) => v.status_a !== v.status_b).length : 0;

  return (
    <div className={`page ${repro ? "paper" : "dataset"}-ctx`}>
      {c.project?.is_sample && <div className="sample-banner"><Icon name="flask" />Sample project — the runs are real computations on simulated data, not research findings.</div>}
      <div className="page-head">
        <div className="grow">
          <div className={`eyebrow ${repro ? "paper" : "dataset"}`}><Icon name="history" size={14} />Compare runs</div>
          <h1>What changed between two runs</h1>
          <p className="lead">{c.summary}</p>
        </div>
      </div>

      <div className="grid-2" style={{ marginBottom: 20 }}>
        <Side s={c.a} letter="A" options={choices.filter((r) => r.id !== c.b.id)} onPick={(id) => pick("a", id)} />
        <Side s={c.b} letter="B" options={choices.filter((r) => r.id !== c.a.id)} onPick={(id) => pick("b", id)} />
      </div>

      <div className="stack loose">
        <section className="stack tight" aria-labelledby="cmp-plan">
          <div className="row between wrap"><h2 id="cmp-plan" style={{ fontSize: 17 }}>Plan settings that differ</h2>
            <span className="small subtle">{c.same_data ? "Both runs used the same data file." : `Different data versions: v${c.a.data_version ?? "?"} and v${c.b.data_version ?? "?"}.`}</span></div>
          {c.plan_diff.length === 0 ? <Callout tone="neutral" icon="check">Both runs used the same plan settings{c.same_data && bothOk ? " and the same data, so their results should be identical" : ""}.</Callout> : (
            <div className="table-wrap"><table className="table cmp-diff">
              <thead><tr><th>Setting</th><th>Run A</th><th>Run B</th></tr></thead>
              <tbody>{c.plan_diff.map((d) => <tr key={d.path}><td>{d.label}</td><td className="cmp-old">{d.a}</td><td className="cmp-new">{d.b}</td></tr>)}</tbody>
            </table></div>
          )}
        </section>

        <section className="stack tight" aria-labelledby="cmp-values">
          <div className="row between wrap"><h2 id="cmp-values" style={{ fontSize: 17 }}>{repro ? "Compared values" : "Results"}</h2>
            {repro && bothOk && <span className="small subtle">{flipped ? `${flipped} value${flipped > 1 ? "s" : ""} changed status (highlighted)` : "No value changed status"}</span>}</div>
          {!bothOk && <Callout tone="warn">{c.a.status !== "succeeded" ? "Run A" : "Run B"} has no results, so only the plan settings can be compared.</Callout>}
          {c.values.length === 0 ? <div className="small muted">Neither run produced values to compare.</div> : (
            <div className="table-wrap"><table className="table">
              <thead><tr><th>{repro ? "Value" : "Measure"}</th>{repro && <th className="num">Paper</th>}{repro && <th className="num">Tolerance</th>}<th className="num">Run A</th><th className="num">Run B</th><th className="num">Change</th></tr></thead>
              <tbody>{c.values.map((v) => {
                const changed = repro && bothOk && v.status_a !== v.status_b;
                const repDiff = repro && v.reported_a !== undefined && v.reported_b !== undefined && v.reported_a !== null && v.reported_b !== null && String(v.reported_a) !== String(v.reported_b);
                const tolDiff = repro && v.tolerance_a && v.tolerance_b && v.tolerance_a !== v.tolerance_b;
                return (
                  <tr key={v.key} className={changed ? "cmp-flip" : undefined}>
                    <td>{v.label}</td>
                    {repro && <td className="num">{repDiff ? <span title="The reported value was changed between the runs">A: {v.reported_a}<br />B: <strong>{v.reported_b}</strong></span> : v.reported ?? "—"}</td>}
                    {repro && <td className="num small">{tolDiff ? <span title="The tolerance was changed between the runs">A: {v.tolerance_a}<br />B: <strong>{v.tolerance_b}</strong></span> : v.tolerance_b ?? v.tolerance_a ?? "—"}</td>}
                    <td className="num">{fmtNum(v.a, 5)}{repro && v.status_a && <div><span className={`badge ${STATUS[v.status_a]?.cls ?? ""}`}>{STATUS[v.status_a]?.label ?? v.status_a}</span></div>}</td>
                    <td className="num">{fmtNum(v.b, 5)}{repro && v.status_b && <div><span className={`badge ${STATUS[v.status_b]?.cls ?? ""}`}>{STATUS[v.status_b]?.label ?? v.status_b}</span></div>}</td>
                    <td className="num">{fmtChange(v.change)}</td>
                  </tr>
                );
              })}</tbody>
            </table></div>
          )}
          <p className="tiny subtle scroll-hint">Scroll the table sideways to see every column.</p>
          <p className="footnote">Compared from what each run recorded: the plan as approved for that run and its stored outputs. Later edits to a plan do not change this comparison. A status can also flip because a reported value or its tolerance changed, shown in the Paper and Tolerance columns.</p>
        </section>
      </div>
    </div>
  );
}
