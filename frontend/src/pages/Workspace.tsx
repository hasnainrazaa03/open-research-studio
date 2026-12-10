import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api } from "../api";
import { Icon } from "../components/Icon";
import { StatusLine } from "../components/ProjectRow";
import { StatusBadge, VerdictBadge } from "../components/RunView";
import { RunsTable } from "../components/RunsTable";
import { ConfirmDialog, EmptyState, ErrorBox, fmtBytes, fmtDate, Loading, Spinner, Tabs, timeAgo } from "../components/ui";
import { attentionPath, displayTitle, projPath, useAppName, useWorkspace } from "../context";
import { useAsyncAction, useDocumentTitle } from "../hooks";
import type { Kind, Project } from "../types";

type Tab = "projects" | "attention" | "runs" | "plans" | "files";
const TABS: Tab[] = ["projects", "attention", "runs", "plans", "files"];

export default function Workspace() {
  useDocumentTitle("Workspace overview", useAppName());
  const { ws, reload } = useWorkspace();
  const [params, setParams] = useSearchParams();
  const tab: Tab = TABS.includes(params.get("tab") as Tab) ? (params.get("tab") as Tab) : "projects";
  const setTab = (t: Tab) => setParams((q) => { if (t === "projects") q.delete("tab"); else q.set("tab", t); return q; }, { replace: true });
  const [filter, setFilter] = useState<"all" | Kind>("all");
  const [toDelete, setToDelete] = useState<Project | null>(null);
  const del = useAsyncAction();
  const restore = useAsyncAction();

  if (!ws) return <div className="page"><Loading label="Loading workspace…" /></div>;
  const d = ws;
  const projects = d.projects.filter((p) => filter === "all" || p.kind === filter);
  const errors = d.attention.filter((a) => a.severity === "error").length;

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <div className="eyebrow"><Icon name="folder" size={14} />Manage</div>
          <h1>Workspace overview</h1>
          <p className="lead">Everything across both workflows: projects, uploaded files, plans, runs and anything that needs your attention.</p>
        </div>
        <div className="row wrap">
          <Link to="/papers/new" className="btn"><span className="kind-dot" style={{ background: "var(--paper)" }} />New paper study</Link>
          <Link to="/datasets/new" className="btn"><span className="kind-dot" style={{ background: "var(--dataset-bright)" }} />New dataset project</Link>
        </div>
      </div>

      <div className="grid-4" style={{ marginBottom: 20 }}>
        <div className="card stat-tile"><div className="k">Projects</div><div className="v">{d.projects.length}</div><div className="s">{d.projects.filter((p) => p.kind === "paper").length} paper · {d.projects.filter((p) => p.kind === "dataset").length} dataset</div></div>
        <div className="card stat-tile"><div className="k">Runs</div><div className="v">{d.runs.length}</div><div className="s">{d.runs.filter((r) => r.status === "succeeded").length} completed · {d.runs.filter((r) => r.status === "failed").length} failed</div></div>
        <div className="card stat-tile"><div className="k">Plans</div><div className="v">{d.plans.length}</div><div className="s">{d.plans.filter((p) => p.status === "approved").length} approved · {d.plans.filter((p) => p.status === "draft").length} draft{d.plans.filter((p) => p.status === "draft").length === 1 ? "" : "s"}</div></div>
        <div className="card stat-tile"><div className="k">Needs attention</div><div className="v" style={{ color: errors ? "var(--bad)" : undefined }}>{d.attention.length}</div><div className="s">{errors} error{errors === 1 ? "" : "s"}</div></div>
      </div>

      <Tabs value={tab} onChange={setTab} tabs={[
        { key: "projects", label: "Projects", count: d.projects.length },
        { key: "attention", label: "Needs attention", count: d.attention.length },
        { key: "runs", label: "Runs", count: d.runs.length },
        { key: "plans", label: "Plans", count: d.plans.length },
        { key: "files", label: "Files", count: d.files.length },
      ]} />

      {tab === "projects" && (
        <div className="stack">
          <div className="row">
            {(["all", "paper", "dataset"] as const).map((k) => (
              <button key={k} className={`chip-toggle${filter === k ? " on" : ""}`} onClick={() => setFilter(k)} aria-pressed={filter === k}>
                {k === "all" ? "All" : k === "paper" ? "Paper projects" : "Dataset projects"}
              </button>
            ))}
          </div>
          {projects.length === 0 ? (
            <div className="card"><EmptyState title="No projects" icon="grid" action={
              <button className="btn" disabled={restore.busy} onClick={() => restore.run(async () => { await api.post("/api/samples"); reload(); })}>{restore.busy && <Spinner />}Restore sample projects</button>}>
              Start a paper or dataset project, or restore the samples to see a complete example.</EmptyState></div>
          ) : (
            <div className="table-wrap">
              <table className="table" aria-label="Projects">
                <thead><tr><th>Project</th><th>Type</th><th>Status</th><th>Last run</th><th className="num">Files</th><th className="num">Runs</th><th>Updated</th><th><span className="sr-only">Actions</span></th></tr></thead>
                <tbody>
                  {projects.map((p) => {
                    const proc = p.state?.processing;
                    return (
                      <tr key={p.id}>
                        <td><Link to={projPath(p.kind, p.id)} title={p.title}>{displayTitle(p)}</Link>{p.is_sample && <span className="badge sample" style={{ marginLeft: 6, height: 20, fontSize: 11 }}>Sample</span>}</td>
                        <td><span className={`badge ${p.kind}`}>{p.kind === "paper" ? "Paper" : "Dataset"}</span></td>
                        <td>{proc?.status === "running" ? <span className="badge info"><span className="pulse" />{proc.stage === "queued" ? "waiting to start" : proc.stage}</span> : <StatusLine p={p} />}</td>
                        <td>{p.last_run ? <span className="row" style={{ gap: 4 }}><StatusBadge run={p.last_run} /><VerdictBadge verdict={p.last_run.verdict} /></span> : <span className="subtle">—</span>}</td>
                        <td className="num">{p.n_files} <span className="subtle tiny">({fmtBytes(p.storage_bytes)})</span></td>
                        <td className="num">{p.n_runs}</td>
                        <td className="nowrap subtle">{timeAgo(p.updated_at)}</td>
                        <td><button className="icon-btn" aria-label={`Delete ${p.title}`} title="Delete project and files" onClick={() => setToDelete(p)}><Icon name="trash" size={15} /></button></td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {tab === "attention" && (
        d.attention.length === 0 ? <div className="card"><EmptyState icon="check" title="Nothing needs attention">Failed runs, discrepancies, blocked guide steps and plans awaiting approval appear here.</EmptyState></div> : (
          <div className="card">
            {d.attention.map((a, i) => (
              <div key={i} className="attention-item">
                <span className={`badge ${a.severity === "error" ? "bad" : a.severity === "warning" ? "warn" : "info"}`} style={{ marginTop: 1 }}>
                  <Icon name={a.severity === "info" ? "info" : "alert"} size={12} />{a.severity === "error" ? "Error" : a.severity === "warning" ? "Review" : "To do"}</span>
                <div className="grow">
                  <div style={{ fontWeight: 600 }}>{a.title}</div>
                  {a.message && <div className="small muted">{a.message}</div>}
                  {a.hint && <div className="small">{a.hint}</div>}
                  <div className="tiny subtle">{a.project_title}</div>
                </div>
                <Link className="btn sm" to={attentionPath(a)}>Open</Link>
              </div>
            ))}
          </div>
        )
      )}

      {tab === "runs" && (
        d.runs.length === 0 ? <div className="card"><EmptyState icon="play" title="No runs yet">Runs appear after you approve and run a plan in either workflow.</EmptyState></div> : <RunsTable runs={d.runs} />
      )}

      {tab === "plans" && (
        d.plans.length === 0 ? <div className="card"><EmptyState icon="list" title="No plans yet">Analysis and reproduction plans are created from a question or a selected paper result.</EmptyState></div> : (
          <div className="table-wrap">
            <table className="table" aria-label="Plans">
              <thead><tr><th>Plan</th><th>Project</th><th>Kind</th><th>Status</th><th>Version</th><th>Created</th></tr></thead>
              <tbody>
                {d.plans.map((p) => (
                  <tr key={p.id}>
                    <td><Link to={projPath(p.project_kind, p.project_id) + `?plan=${p.id}`}>{p.title}</Link></td>
                    <td className="small">{p.project_title}</td>
                    <td><span className={`badge ${p.kind === "reproduction" ? "paper" : "dataset"}`}>{p.kind === "reproduction" ? "Reproduction" : "Analysis"}</span></td>
                    <td>{p.status === "approved" ? <span className="badge ok"><Icon name="check" size={12} />Approved</span> : p.status === "draft" ? <span className="badge warn">Draft — needs review</span> : <span className="badge">Superseded</span>}</td>
                    <td>v{p.version}</td>
                    <td className="nowrap small subtle">{fmtDate(p.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )
      )}

      {tab === "files" && (
        d.files.length === 0 ? <div className="card"><EmptyState icon="upload" title="No files uploaded">Files you upload to any project are listed here, with their size, version and checksum.</EmptyState></div> : (
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th>File</th><th>Role</th><th>Project</th><th>Version</th><th className="num">Size</th><th>SHA-256</th><th>Uploaded</th></tr></thead>
              <tbody>
                {d.files.map((f) => (
                  <tr key={f.id}>
                    <td>{f.role === "link" ? <a href={f.meta.url} target="_blank" rel="noreferrer noopener">{f.name}</a> : <a href={`/api/files/${f.id}/content`} target="_blank" rel="noreferrer">{f.name}</a>}</td>
                    <td><span className="badge sq">{f.role}</span></td>
                    <td className="small"><Link to={projPath(f.project_kind, f.project_id)}>{f.project_title}</Link></td>
                    <td>v{f.version}</td>
                    <td className="num">{fmtBytes(f.size_bytes)}</td>
                    <td className="mono tiny subtle" title={f.sha256}>{f.sha256 ? f.sha256.slice(0, 12) + "…" : "—"}</td>
                    <td className="nowrap small subtle">{fmtDate(f.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )
      )}

      {toDelete && (
        <ConfirmDialog title="Delete this project?" danger confirmLabel="Delete project and files" busy={del.busy}
          onCancel={() => setToDelete(null)}
          onConfirm={() => del.run(async () => { await api.del(`/api/projects/${toDelete.id}`); setToDelete(null); reload(); })}>
          <p><strong>{toDelete.title}</strong></p>
          <p>This permanently deletes the project, its {toDelete.n_files} uploaded file{toDelete.n_files === 1 ? "" : "s"} ({fmtBytes(toDelete.storage_bytes)}), all plans, notes, runs and run outputs from this machine. This cannot be undone.</p>
          {toDelete.is_sample && !(toDelete as { state?: { extension_of?: unknown } }).state?.extension_of && <p className="small">Sample projects can be restored later from the Home page.</p>}
          <ErrorBox error={del.error} />
        </ConfirmDialog>
      )}
    </div>
  );
}
