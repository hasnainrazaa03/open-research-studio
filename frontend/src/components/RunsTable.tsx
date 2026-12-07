import { Link, useNavigate } from "react-router-dom";
import type { RunLite } from "../types";
import { StatusBadge, VerdictBadge } from "./RunView";
import { fmtDate } from "./ui";

/** Runs across projects. Rows open the run record. */
export function RunsTable({ runs, showProject = true }: { runs: RunLite[]; showProject?: boolean }) {
  const nav = useNavigate();
  return (
    <div className="table-wrap">
      <table className="table" aria-label="Runs">
        <thead><tr><th>Run</th>{showProject && <th>Project</th>}<th>Status</th><th>Result</th><th>Sandbox</th><th className="num">Duration</th><th>Started</th></tr></thead>
        <tbody>
          {runs.map((r) => (
            <tr key={r.id} className="clickable" onClick={() => nav(`/runs/${r.id}`)}>
              <td><Link to={`/runs/${r.id}`} onClick={(e) => e.stopPropagation()}>{r.title}</Link></td>
              {showProject && <td className="small muted">{r.project_title}</td>}
              <td><StatusBadge run={r} /></td>
              <td>{r.verdict ? <VerdictBadge verdict={r.verdict} /> : r.kind === "analysis" && r.status === "succeeded" ? <span className="badge dataset">Analysis</span> : <span className="subtle">—</span>}</td>
              <td className="small muted">{r.status === "not_executed" ? "Not executed" : r.sandbox?.label ?? "—"}</td>
              <td className="num">{r.duration_s ? `${r.duration_s.toFixed(1)} s` : "—"}</td>
              <td className="nowrap small subtle">{fmtDate(r.created_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
