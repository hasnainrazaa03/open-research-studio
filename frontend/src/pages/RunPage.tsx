import { Link, useParams } from "react-router-dom";
import { useAppName } from "../App";
import { SourceProvider } from "../components/Evidence";
import { Icon } from "../components/Icon";
import { ExportMenu, RunView, SandboxBadge, StatusBadge, VerdictBadge } from "../components/RunView";
import { ErrorBox, fmtDate, Loading } from "../components/ui";
import { useDocumentTitle, useResource } from "../hooks";
import type { Run } from "../types";

export default function RunPage() {
  const { id } = useParams();
  const run = useResource<Run>(`/api/runs/${id}`, (r) => r.status === "queued" || r.status === "running");
  useDocumentTitle(run.data?.title, useAppName());
  if (run.error) return <div className="page"><ErrorBox error={run.error} onRetry={run.reload} /></div>;
  if (!run.data) return <div className="page"><Loading /></div>;
  const r = run.data;
  const p = r.project;
  const base = p ? `/${p.kind === "paper" ? "papers" : "datasets"}/${p.id}` : "/workspace";
  return (
    <SourceProvider projectId={r.project_id}>
      <div className="page">
        {p?.is_sample && <div className="sample-banner"><Icon name="flask" />Sample project — simulated data{p.kind === "paper" ? " and a fictional paper" : ""}. Results are real computations on that sample, not research findings.</div>}
        <div className="page-head">
          <div className="grow">
            <div className="eyebrow"><Link to="/workspace">Workspace</Link><Icon name="chevron" size={12} />{p && <><Link to={base} title={p.title}>{p.title.length > 60 ? p.title.slice(0, 59) + "…" : p.title}</Link><Icon name="chevron" size={12} /></>}<span className="nowrap">Run {r.id}</span></div>
            <h1>{r.title}</h1>
            <div className="row wrap" style={{ marginTop: 8, gap: 6 }}>
              <StatusBadge run={r} /><VerdictBadge verdict={r.verdict} /><SandboxBadge run={r} />
              <span className={`badge ${r.kind === "reproduction" ? "paper" : "dataset"}`}>{r.kind === "reproduction" ? "Reproduction" : "Analysis"}</span>
              <span className="small subtle">· {fmtDate(r.created_at)}</span>
            </div>
            {r.status !== "queued" && r.status !== "running" && <div style={{ marginTop: 14 }}><ExportMenu run={r} /></div>}
          </div>
        </div>
        <RunView run={r} />
      </div>
    </SourceProvider>
  );
}
