import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { displayTitle, projPath, useAppName, useCrumbs } from "../context";
import { Icon } from "../components/Icon";
import { StatusBadge, VerdictBadge } from "../components/RunView";
import { Callout, EmptyState, ErrorBox, fmtDate, fmtNum, Loading } from "../components/ui";
import { useDocumentTitle, useResource } from "../hooks";
import type { CompareSide, RunComparison, RunLite } from "../types";

const STATUS: Record<string, { label: string; cls: string }> = {
  match: { label: "Match", cls: "ok" }, mismatch: { label: "Mismatch", cls: "bad" }, not_checked: { label: "Not checked", cls: "" },
};

function Side({ s, letter, runs, other, onPick }: { s: CompareSide; letter: "A" | "B"; runs: RunLite[]; other: string; onPick: (id: string) => void }) {
  return (
    <div className="card card-pad cmp-side">
      <div className="row" style={{ gap: 8 }}>
        <span className="cmp-letter" aria-hidden="true">{letter}</span>
        <span className="small subtle">{letter === "A" ? "Earlier run" : "Later run"} · {fmtDate(s.created_at)}</span>
      </div>
      <h3 style={{ margin: "10px 0 6px" }}><Link to={`/runs/${s.id}`}>{s.title}</Link></h3>
      <div className="row wrap" style={{ gap: 6 }}>
        <StatusBadge run={{ status: s.status, mode: "executed" }} /><VerdictBadge verdict={s.verdict} />
        {s.plan_version && <span className="badge outline">Plan v{s.plan_version}</span>}
      </div>
      {s.summary && <p className="small muted" style={{ margin: "8px 0 0" }}>{s.summary}</p>}
      {runs.length > 2 && (
        <label className="cmp-pick">
          <span className="tiny subtle">Compare a different run as {letter}</span>
          <select className="select" value={s.id} onChange={(e) => onPick(e.target.value)}>
            {runs.filter((r) => r.id === s.id || r.id !== other).map((r) => <option key={r.id} value={r.id}>{r.title.slice(0, 60)} · {fmtDate(r.created_at)}</option>)}
          </select>
        </label>
      )}
    </div>
  );
}

const fmtChange = (v: number | null) => (v === null ? "—" : `${v > 0 ? "+" : ""}${Math.abs(v) < 1 && v !== 0 ? v.toFixed(5) : fmtNum(v, 4)}`);

export default function ComparePage() {
  const [params] = useSearchParams();
  const nav = useNavigate();
  const a = params.get("a"), b = params.get("b");
  const res = useResource<RunComparison>(a && b ? `/api/runs/compare?a=${a}&b=${b}` : null);
  const c = res.data;
  const runs = useResource<RunLite[]>(c?.project ? `/api/runs?project_id=${c.project.id}` : null);
  useDocumentTitle("Compare runs", useAppName());
  useCrumbs(c?.project ? [
    { label: c.project.kind === "paper" ? "Paper studies" : "Datasets", to: c.project.kind === "paper" ? "/papers" : "/datasets" },
    { label: displayTitle(c.project), to: projPath(c.project.kind, c.project.id) },
    { label: "Compare runs" },
  ] : [{ label: "Run history", to: "/runs" }, { label: "Compare runs" }]);

  if (!a || !b) return <div className="page"><div className="card"><EmptyState icon="history" title="Choose two runs to compare" action={<Link className="btn primary" to="/runs">Open run history</Link>}>Open a run and use “Compare with” to pick a second run from the same project.</EmptyState></div></div>;
  if (res.error) return <div className="page"><ErrorBox error={res.error} onRetry={res.reload} /></div>;
  if (!c) return <div className="page"><Loading label="Comparing runs…" /></div>;
  const pick = (which: "a" | "b", id: string) => nav(`/runs/compare?a=${which === "a" ? id : c.a.id}&b=${which === "b" ? id : c.b.id}`, { replace: true });
  const choices = (runs.data ?? []).filter((r) => r.kind === c.kind && r.status !== "queued" && r.status !== "running");
  const repro = c.kind === "reproduction";
  const flipped = c.values.filter((v) => v.status_a !== v.status_b).length;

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
        <Side s={c.a} letter="A" runs={choices} other={c.b.id} onPick={(id) => pick("a", id)} />
        <Side s={c.b} letter="B" runs={choices} other={c.a.id} onPick={(id) => pick("b", id)} />
      </div>

      <div className="stack loose">
        <section className="stack tight" aria-labelledby="cmp-plan">
          <div className="row between wrap"><h2 id="cmp-plan" style={{ fontSize: 17 }}>Plan settings that differ</h2>
            <span className="small subtle">{c.same_data ? "Both runs used the same data file." : "The runs used different versions of the data file."}</span></div>
          {c.plan_diff.length === 0 ? <Callout tone="neutral" icon="check">Both runs used the same plan settings{c.same_data ? " and the same data, so their results should be identical" : ""}.</Callout> : (
            <div className="table-wrap"><table className="table cmp-diff">
              <thead><tr><th>Setting</th><th>Run A</th><th>Run B</th></tr></thead>
              <tbody>{c.plan_diff.map((d) => <tr key={d.path}><td>{d.label}</td><td className="cmp-old">{d.a}</td><td className="cmp-new">{d.b}</td></tr>)}</tbody>
            </table></div>
          )}
        </section>

        <section className="stack tight" aria-labelledby="cmp-values">
          <div className="row between wrap"><h2 id="cmp-values" style={{ fontSize: 17 }}>{repro ? "Compared values" : "Results"}</h2>
            {repro && <span className="small subtle">{flipped ? `${flipped} value${flipped > 1 ? "s" : ""} changed status (highlighted)` : "No value changed status"}</span>}</div>
          {c.values.length === 0 ? <div className="small muted">Neither run produced values to compare.</div> : (
            <div className="table-wrap"><table className="table">
              <thead><tr><th>{repro ? "Value" : "Measure"}</th>{repro && <th className="num">Paper</th>}<th className="num">Run A</th><th className="num">Run B</th><th className="num">Change</th></tr></thead>
              <tbody>{c.values.map((v) => {
                const changed = repro && v.status_a !== v.status_b;
                return (
                  <tr key={v.key} className={changed ? "cmp-flip" : undefined}>
                    <td>{v.label}</td>
                    {repro && <td className="num">{v.reported ?? "—"}</td>}
                    <td className="num">{fmtNum(v.a, 5)}{repro && v.status_a && <div><span className={`badge ${STATUS[v.status_a]?.cls ?? ""}`}>{STATUS[v.status_a]?.label ?? v.status_a}</span></div>}</td>
                    <td className="num">{fmtNum(v.b, 5)}{repro && v.status_b && <div><span className={`badge ${STATUS[v.status_b]?.cls ?? ""}`}>{STATUS[v.status_b]?.label ?? v.status_b}</span></div>}</td>
                    <td className="num">{fmtChange(v.change)}</td>
                  </tr>
                );
              })}</tbody>
            </table></div>
          )}
          <p className="footnote">Compared from what each run recorded: the plan as approved for that run and its stored outputs. Later edits to a plan do not change this comparison.</p>
        </section>
      </div>
    </div>
  );
}
