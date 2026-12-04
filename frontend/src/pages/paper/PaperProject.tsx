import { useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api } from "../../api";
import { displayTitle, useAppName, useCrumbs, useProjects } from "../../context";
import { SourceProvider } from "../../components/Evidence";
import { Icon } from "../../components/Icon";
import { StatusBadge, VerdictBadge } from "../../components/RunView";
import { ConfirmDialog, EmptyState, ErrorBox, fmtBytes, fmtDate, Loading, Tabs } from "../../components/ui";
import { useAsyncAction, useDocumentTitle, useResource } from "../../hooks";
import type { PaperState } from "../../types";
import GuideTab from "./Guide";
import MaterialsTab from "./Materials";
import ReproduceTab from "./Reproduce";
import WalkthroughTab from "./Walkthrough";

type Tab = "materials" | "walkthrough" | "guide" | "reproduce" | "runs";

const STAGES = [
  { key: "extract", label: "Extract text from the PDF (sandboxed)" },
  { key: "profile", label: "Profile the attached dataset (sandboxed)" },
  { key: "walkthrough", label: "Build the source-linked walkthrough" },
  { key: "guide", label: "Draft the replication guide" },
];

export function ProcessingPanel({ state, onRetry }: { state: PaperState; onRetry: () => void }) {
  const proc = state.project.state.processing;
  if (!proc) return null;
  if (proc.status === "error") {
    return (
      <div className="callout bad" role="alert"><Icon name="alert" className="ic" /><div className="grow">
        <strong>{proc.error?.message ?? "Processing failed."}</strong>
        {proc.error?.hint && <div className="small">{proc.error.hint}</div>}
        <div className="row" style={{ marginTop: 8 }}><button className="btn sm" onClick={onRetry}><Icon name="refresh" size={14} />Try again</button></div>
      </div></div>
    );
  }
  if (proc.status !== "running") return null;
  const stages = STAGES.filter((s) => s.key !== "profile" || state.materials.has_data);
  const idx = stages.findIndex((s) => s.key === proc.stage);
  return (
    <div className="card card-pad stack">
      <div className="row"><span className="spinner" /><strong>Preparing your project…</strong><span className="small muted">{proc.detail}</span></div>
      <div className="progress-steps">
        {stages.map((s, i) => (
          <div key={s.key} className={`progress-step${i < idx ? " done" : i === idx ? " current" : ""}`}>
            <span className="mark">{i < idx ? <Icon name="check" size={11} stroke={3} /> : i === idx ? <span className="spinner" style={{ width: 10, height: 10, borderWidth: 1.5 }} /> : null}</span>{s.label}
          </div>
        ))}
      </div>
    </div>
  );
}

export default function PaperProject() {
  const { id } = useParams();
  const [params, setParams] = useSearchParams();
  const nav = useNavigate();
  const { reload: reloadProjects } = useProjects();
  const st = useResource<PaperState>(`/api/papers/${id}`, (d) => d.project.state.processing?.status === "running" ||
    d.runs.some((r) => r.status === "queued" || r.status === "running"));
  useDocumentTitle(st.data?.project.title, useAppName());
  useCrumbs([{ label: "Paper studies", to: "/papers" }, { label: st.data ? displayTitle(st.data.project) : "Loading…" }]);
  const tab = (params.get("tab") as Tab) || (params.get("plan") ? "reproduce" : "walkthrough");
  const setTab = (t: Tab) => setParams((p) => { p.set("tab", t); if (t !== "reproduce") p.delete("plan"); return p; });
  const [deleting, setDeleting] = useState(false);
  const del = useAsyncAction();
  const retry = useAsyncAction();

  if (st.error) return <div className="page"><ErrorBox error={st.error} onRetry={st.reload} /></div>;
  if (!st.data) return <div className="page"><Loading label="Loading project…" /></div>;
  const s = st.data;
  const p = s.project;
  const ready = !!s.walkthrough;
  const proc = p.state.processing;
  const g = s.guide?.summary;

  return (
    <SourceProvider projectId={p.id}>
      <div className="page paper-ctx">
        {p.is_sample && <div className="sample-banner"><Icon name="flask" />Sample project — a fictional paper with simulated data. Everything here runs for real, but the "findings" are not research results.</div>}
        <div className="page-head">
          <div className="grow">
            <div className="eyebrow paper"><Icon name="paperCheck" size={14} />Paper study</div>
            <h1 title={p.title}>{displayTitle(p)}</h1>
            {p.description && <p className="lead">{p.description}</p>}
            <div className="page-meta">
              {s.document && <span><Icon name="paper" size={13} /> {s.document.file_name} · {s.document.n_pages} pages</span>}
              {s.materials.data && <span><Icon name="table" size={13} /> {s.materials.data.name}</span>}
              {s.materials.code.length > 0 && <span><Icon name="code" size={13} /> {s.materials.code.length} code file{s.materials.code.length > 1 ? "s" : ""}</span>}
              <span>Created {fmtDate(p.created_at)}</span>
            </div>
          </div>
          <div className="row">
            <a className="btn sm" href={`/api/projects/${p.id}/export`} download><Icon name="download" size={14} />Export project</a>
            <button className="btn sm danger" onClick={() => setDeleting(true)}><Icon name="trash" size={14} />Delete</button>
          </div>
        </div>

        <ProcessingPanel state={s} onRetry={() => retry.run(async () => { await api.post(`/api/projects/${p.id}/process`); await st.reload(); })} />
        <ErrorBox error={retry.error} />

        <div style={{ marginTop: proc?.status === "running" || proc?.status === "error" ? 18 : 0 }}>
          <Tabs value={tab} onChange={setTab} tabs={[
            { key: "walkthrough", label: "Walkthrough", step: 1, done: ready },
            { key: "guide", label: "Replication guide", step: 2, done: !!g && g.reviewed > 0 },
            { key: "reproduce", label: "Reproduce", step: 3, done: s.runs.some((r) => r.verdict === "matched") },
            { key: "runs", label: "Runs", count: s.runs.length },
            { key: "materials", label: "Materials", count: s.files.length },
          ]} />
        </div>

        {tab === "materials" && <MaterialsTab state={s} reload={st.reload} />}
        {tab !== "materials" && tab !== "runs" && !ready && proc?.status !== "running" && (
          <div className="card"><EmptyState icon="paper" title={s.files.some((f) => f.role === "paper") ? "The walkthrough is not ready" : "Add the paper to begin"}
            action={<button className="btn paper" onClick={() => setTab("materials")}>Go to materials</button>}>
            {s.files.some((f) => f.role === "paper") ? "Processing did not finish. Check the message above or re-run processing from Materials." : "Upload the paper PDF under Materials. Supplementary data, code and codebooks are optional but improve the guide."}
          </EmptyState></div>
        )}
        {tab !== "materials" && tab !== "runs" && !ready && proc?.status === "running" && <Loading label="The walkthrough will appear here when processing finishes…" />}
        {tab === "walkthrough" && ready && <WalkthroughTab state={s} onGoTo={(t) => setTab(t as Tab)} />}
        {tab === "guide" && ready && <GuideTab state={s} reload={st.reload} />}
        {tab === "reproduce" && ready && <ReproduceTab state={s} reload={st.reload} planId={params.get("plan")}
          setPlanId={(pid) => setParams((q) => { q.set("tab", "reproduce"); if (pid) q.set("plan", pid); else q.delete("plan"); return q; })} />}
        {tab === "runs" && (
          s.runs.length === 0 ? <div className="card"><EmptyState icon="play" title="No runs yet" action={ready ? <button className="btn paper" onClick={() => setTab("reproduce")}>Choose a result to reproduce</button> : undefined}>Reproduction runs appear here after you approve a plan.</EmptyState></div> : (
            <div className="table-wrap">
              <table className="table">
                <thead><tr><th>Run</th><th>Status</th><th>Comparison</th><th>Sandbox</th><th>Started</th></tr></thead>
                <tbody>{s.runs.map((r) => (
                  <tr key={r.id} className="clickable" onClick={() => nav(`/runs/${r.id}`)}>
                    <td><Link to={`/runs/${r.id}`}>{r.title}</Link></td><td><StatusBadge run={r} /></td><td><VerdictBadge verdict={r.verdict} /></td>
                    <td className="small muted">{r.status === "not_executed" ? "Not executed" : r.sandbox?.label}</td><td className="small subtle">{fmtDate(r.created_at)}</td>
                  </tr>))}</tbody>
              </table>
            </div>
          )
        )}

        {deleting && (
          <ConfirmDialog title="Delete this project?" danger confirmLabel="Delete project and files" busy={del.busy} onCancel={() => setDeleting(false)}
            onConfirm={() => del.run(async () => { await api.del(`/api/projects/${p.id}`); reloadProjects(); nav("/workspace"); })}>
            This permanently deletes <strong>{p.title}</strong>, its {s.files.length} files ({fmtBytes(s.files.reduce((a, f) => a + f.size_bytes, 0))}), walkthrough, guide, plans and all run outputs from this machine.
            <ErrorBox error={del.error} />
          </ConfirmDialog>
        )}
      </div>
    </SourceProvider>
  );
}
