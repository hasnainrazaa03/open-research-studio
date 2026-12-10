import { useParams, useSearchParams } from "react-router-dom";
import { displayTitle, useAppName, useCrumbs } from "../context";
import { SourceProvider } from "../components/Evidence";
import { Icon } from "../components/Icon";
import { ExportMenu, RunView, SandboxBadge, StatusBadge, VerdictBadge } from "../components/RunView";
import { CompareWith } from "../components/CompareWith";
import { DecisionVariants } from "../components/DecisionVariants";
import { RunNotes } from "../components/Notes";
import { LoadError, fmtDate, Loading } from "../components/ui";
import { useDocumentTitle, useResource } from "../hooks";
import type { Run } from "../types";

export default function RunPage() {
  const { id } = useParams();
  const [params, setParams] = useSearchParams();
  const run = useResource<Run>(`/api/runs/${id}`, (r) => r.status === "queued" || r.status === "running");
  useDocumentTitle(run.data?.title, useAppName());
  const rp = run.data?.project;
  useCrumbs(run.data ? [
    { label: rp?.kind === "paper" ? "Paper studies" : rp ? "Datasets" : "Run history", to: rp?.kind === "paper" ? "/papers" : rp ? "/datasets" : "/runs" },
    ...(rp ? [{ label: displayTitle(rp), to: `/${rp.kind === "paper" ? "papers" : "datasets"}/${rp.id}` }] : []),
    { label: `Run ${run.data.id}` },
  ] : [{ label: "Run history", to: "/runs" }, { label: run.error ? "Not available" : "Loading…" }]);
  if (run.error) return <div className="page"><LoadError error={run.error} onRetry={run.reload} back={{ to: "/runs", label: "Back to run history" }} /></div>;
  if (!run.data) return <div className="page"><Loading /></div>;
  const r = run.data;
  const p = r.project;
  return (
    <SourceProvider projectId={r.project_id}>
      <div className={`page ${r.kind === "reproduction" ? "paper" : "dataset"}-ctx`}>
        {p?.is_sample && <div className="sample-banner"><Icon name="flask" />Sample project — simulated data{p.kind === "paper" ? " and a fictional paper" : ""}. Results are real computations on that sample, not research findings.</div>}
        <div className="page-head">
          <div className="grow">
            <div className={`eyebrow ${r.kind === "reproduction" ? "paper" : "dataset"}`}><Icon name="history" size={14} />{r.kind === "reproduction" ? "Reproduction run" : "Analysis run"}</div>
            <h1>{r.title}</h1>
            <div className="row wrap" style={{ marginTop: 8, gap: 6 }}>
              <StatusBadge run={r} /><VerdictBadge verdict={r.verdict} /><SandboxBadge run={r} />
              <span className={`badge ${r.kind === "reproduction" ? "paper" : "dataset"}`}>{r.kind === "reproduction" ? "Reproduction" : "Analysis"}</span>
              <span className="small subtle">· {fmtDate(r.created_at)}</span>
            </div>
            {r.status !== "queued" && r.status !== "running" && <div className="row wrap between" style={{ marginTop: 14, gap: 10 }}><ExportMenu run={r} /><CompareWith run={r} /></div>}
          </div>
        </div>
        <RunView run={r} extra={<DecisionVariants run={r} />} explain={params.get("explain")}
          onExplainClosed={() => { if (params.has("explain")) { const next = new URLSearchParams(params); next.delete("explain"); setParams(next, { replace: true }); } }} />
        {p && <div style={{ marginTop: 20 }}><RunNotes projectId={p.id} kind={p.kind} run={r} /></div>}
      </div>
    </SourceProvider>
  );
}
