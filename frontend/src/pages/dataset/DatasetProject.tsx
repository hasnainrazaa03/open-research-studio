import { useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api } from "../../api";
import { displayTitle, useAppName, useCrumbs, useProjects } from "../../context";
import { Icon } from "../../components/Icon";
import { PlanStatus } from "../../components/PlanCommon";
import { ExportMenu, RunView, SandboxBadge, StatusBadge } from "../../components/RunView";
import { ConfirmDialog, Dropzone, EmptyState, ErrorBox, fmtBytes, fmtDate, Loading, Spinner, Tabs } from "../../components/ui";
import { useAsyncAction, useDocumentTitle, useResource } from "../../hooks";
import type { DatasetState, PlanRec, Run } from "../../types";
import AnalysisPlanEditor from "./AnalysisPlan";
import { ProfileView, RawDataView } from "./Profile";
import QuestionStep from "./Question";

type Step = "profile" | "data" | "question" | "plan" | "results";

function LatestRun({ runId }: { runId: string }) {
  const run = useResource<Run>(`/api/runs/${runId}`, (r) => r.status === "queued" || r.status === "running");
  if (run.error) return <ErrorBox error={run.error} />;
  if (!run.data) return <Loading />;
  const r = run.data;
  return (
    <div className="stack">
      <div className="row between wrap">
        <div><h2>{r.title}</h2><div className="row wrap" style={{ gap: 6, marginTop: 6 }}><StatusBadge run={r} /><SandboxBadge run={r} /><span className="small subtle">{fmtDate(r.created_at)}</span>
          <Link className="small" to={`/runs/${r.id}`}>Open full run page</Link></div></div>
        {r.status !== "queued" && r.status !== "running" && <ExportMenu run={r} />}
      </div>
      <RunView run={r} compact />
    </div>
  );
}

export default function DatasetProject() {
  const { id } = useParams();
  const [params, setParams] = useSearchParams();
  const nav = useNavigate();
  const { reload: reloadProjects } = useProjects();
  const st = useResource<DatasetState>(`/api/datasets/${id}`, (d) => d.project.state.processing?.status === "running" ||
    d.runs.some((r) => r.status === "queued" || r.status === "running"));
  useDocumentTitle(st.data?.project.title, useAppName());
  useCrumbs([{ label: "Datasets", to: "/datasets" }, { label: st.data ? displayTitle(st.data.project) : "Loading…" }]);
  const [deleting, setDeleting] = useState(false);
  const del = useAsyncAction();
  const up = useAsyncAction();
  const planId = params.get("plan");
  const plan = useResource<PlanRec>(planId ? `/api/plans/${planId}` : null);

  if (st.error) return <div className="page"><ErrorBox error={st.error} onRetry={st.reload} /></div>;
  if (!st.data) return <div className="page"><Loading label="Loading project…" /></div>;
  const s = st.data;
  const p = s.project;
  const proc = p.state.processing;
  const step = (params.get("step") as Step) || (planId ? "plan" : s.runs.length ? "results" : s.profile ? "profile" : "profile");
  const go = (k: Step, extra?: Record<string, string>) => setParams((q) => { q.set("step", k); for (const [a, b] of Object.entries(extra ?? {})) q.set(a, b); return q; });
  const activePlan = planId ? s.plans.find((x) => x.id === planId) : s.plans[0];
  const runForPlan = s.runs.find((r) => r.plan_id === (activePlan?.id ?? ""));
  const latestRun = runForPlan ?? s.runs[0];

  return (
    <div className="page dataset-ctx">
      {p.is_sample && <div className="sample-banner"><Icon name="flask" />Sample project — simulated data with deliberate quality problems. Analyses run for real on that sample; they are not findings about real districts.</div>}
      <div className="page-head">
        <div className="grow">
          <div className="eyebrow dataset"><Icon name="database" size={14} />Dataset exploration</div>
          <h1 title={p.title}>{displayTitle(p)}</h1>
          {p.description && <p className="lead">{p.description}</p>}
          {s.data_file && <div className="page-meta"><span><Icon name="table" size={13} />{s.data_file.name}</span><span>v{s.data_file.version} · {fmtBytes(s.data_file.size_bytes)}</span><span className="mono tiny" title={s.data_file.sha256}>sha256 {s.data_file.sha256.slice(0, 12)}…</span><span><Icon name="lock" size={13} />Stored unmodified</span></div>}
        </div>
        <div className="row">
          <a className="btn sm" href={`/api/projects/${p.id}/export`} download><Icon name="download" size={14} />Export project</a>
          <button className="btn sm danger" onClick={() => setDeleting(true)}><Icon name="trash" size={14} />Delete</button>
        </div>
      </div>

      {proc?.status === "running" && <div className="card card-pad row" style={{ marginBottom: 16 }}><Spinner /><strong>Profiling the data…</strong><span className="small muted">{proc.detail}. The file is read in an isolated worker.</span></div>}
      {proc?.status === "error" && (
        <div className="callout bad" style={{ marginBottom: 16 }} role="alert"><Icon name="alert" className="ic" /><div className="grow">
          <strong>{proc.error?.message}</strong><div className="small">{proc.error?.hint}</div>
          <div className="small" style={{ marginTop: 6 }}>Upload a corrected file below, or retry.</div>
          <div className="row" style={{ marginTop: 8 }}><button className="btn sm" onClick={() => up.run(async () => { await api.post(`/api/projects/${p.id}/process`); await st.reload(); })}><Icon name="refresh" size={14} />Retry</button></div>
        </div></div>
      )}

      <Tabs value={step} onChange={(k) => go(k)} tabs={[
        { key: "profile", label: "Profile", step: 1, done: !!s.profile },
        { key: "data", label: "Raw data", step: 2, done: !!s.profile },
        { key: "question", label: "Question", step: 3, done: s.assessments.length > 0 },
        { key: "plan", label: "Plan", step: 4, done: s.plans.some((x) => x.status === "approved") },
        { key: "results", label: "Results", step: 5, done: s.runs.some((r) => r.status === "succeeded") },
      ]} />

      {!s.profile && proc?.status !== "running" && (
        <div className="card card-pad stack">
          <EmptyState icon="upload" title={s.data_file ? "The profile is not available" : "Upload a dataset"}>CSV, Excel (.xlsx) or Parquet. The file is stored unchanged and profiled in an isolated worker.</EmptyState>
          <Dropzone accept=".csv,.tsv,.xlsx,.parquet" title={up.busy ? "Uploading…" : "Drop a data file here"} disabled={up.busy}
            onFiles={(f) => f[0] && up.run(async () => { await api.upload(p.id, "data", f[0]); await st.reload(); })} />
          <ErrorBox error={up.error} />
        </div>
      )}

      {s.profile && step === "profile" && (
        <div className="stack loose">
          <ProfileView profile={s.profile} />
          <div className="card card-pad row between wrap">
            <div><strong>Next: ask a question</strong><div className="small muted">Inspect the raw rows first if anything above looks surprising.</div></div>
            <div className="row"><button className="btn" onClick={() => go("data")}>View raw data</button><button className="btn dataset" onClick={() => go("question")}>Ask a question</button></div>
          </div>
        </div>
      )}
      {s.profile && step === "data" && <RawDataView profile={s.profile} />}
      {s.profile && step === "question" && (
        <QuestionStep state={s} onAssessed={st.reload} onOpenPlan={(pid) => go("plan", { plan: pid })} />
      )}
      {s.profile && step === "plan" && (
        s.plans.length === 0 ? <div className="card"><EmptyState icon="list" title="No analysis plan yet" action={<button className="btn dataset" onClick={() => go("question")}>Ask a question</button>}>A plan is drafted when you check a question. You review and approve it before anything runs.</EmptyState></div> : (
          <div className="stack">
            {s.plans.length > 1 && (
              <div className="row wrap" style={{ gap: 6 }}>
                <span className="small muted">Plans:</span>
                {s.plans.slice(0, 8).map((x) => (
                  <button key={x.id} className={`chip-toggle${(activePlan?.id === x.id) ? " on" : ""}`} onClick={() => go("plan", { plan: x.id })} title={x.title}>
                    {x.title.length > 48 ? x.title.slice(0, 47) + "…" : x.title} · v{x.version}
                  </button>
                ))}
              </div>
            )}
            {(() => {
              const pr = planId ? plan.data : undefined;
              if (planId && plan.error) return <ErrorBox error={plan.error} />;
              if (planId && !pr) return <Loading />;
              const target = pr ?? activePlan;
              if (!target) return null;
              return <PlanLoader key={target.id} planId={target.id} initial={pr} state={s}
                onChanged={(np) => { if (np.id !== planId) go("plan", { plan: np.id }); else plan.setData(np); void st.reload(); }} />;
            })()}
          </div>
        )
      )}
      {s.profile && step === "results" && (
        s.runs.length === 0 ? <div className="card"><EmptyState icon="play" title="No results yet" action={<button className="btn dataset" onClick={() => go(s.plans.length ? "plan" : "question")}>{s.plans.length ? "Review the plan" : "Ask a question"}</button>}>Approve and run an analysis plan to see charts, tables and a plain-language summary here.</EmptyState></div> : (
          <div className="stack loose">
            {latestRun && <LatestRun runId={latestRun.id} />}
            <div className="stack tight">
              <h3>All runs in this project</h3>
              <div className="table-wrap"><table className="table">
                <thead><tr><th>Run</th><th>Status</th><th>Plan</th><th>Started</th></tr></thead>
                <tbody>{s.runs.map((r) => {
                  const pl = s.plans.find((x) => x.id === r.plan_id);
                  return (<tr key={r.id} className="clickable" onClick={() => nav(`/runs/${r.id}`)}>
                    <td><Link to={`/runs/${r.id}`}>{r.title}</Link></td><td><StatusBadge run={r} /></td>
                    <td>{pl ? <PlanStatus plan={pl} /> : "—"}</td><td className="small subtle">{fmtDate(r.created_at)}</td></tr>);
                })}</tbody>
              </table></div>
            </div>
          </div>
        )
      )}

      {deleting && (
        <ConfirmDialog title="Delete this project?" danger confirmLabel="Delete project and files" busy={del.busy} onCancel={() => setDeleting(false)}
          onConfirm={() => del.run(async () => { await api.del(`/api/projects/${p.id}`); reloadProjects(); nav("/workspace"); })}>
          This permanently deletes <strong>{p.title}</strong>, its uploaded file, profile, plans and all run outputs from this machine.
          <ErrorBox error={del.error} />
        </ConfirmDialog>
      )}
    </div>
  );
}

function PlanLoader({ planId, initial, state, onChanged }: { planId: string; initial?: PlanRec; state: DatasetState; onChanged: (p: PlanRec) => void }) {
  const res = useResource<PlanRec>(initial ? null : `/api/plans/${planId}`);
  const p = initial ?? res.data;
  if (res.error) return <ErrorBox error={res.error} />;
  if (!p) return <Loading />;
  return <AnalysisPlanEditor initial={p} state={state} onChanged={onChanged} />;
}
