import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { OFFERINGS } from "../brand";
import { Icon } from "../components/Icon";
import { ProjectRow } from "../components/ProjectRow";
import { EmptyState, ErrorBox, Loading, Spinner } from "../components/ui";
import { useAppName, useWorkspace } from "../context";
import { useAsyncAction, useDocumentTitle } from "../hooks";
import type { Kind } from "../types";

const COPY: Record<Kind, { title: string; lead: string; empty: string; icon: string }> = {
  paper: {
    title: "Paper studies",
    lead: "Published studies you are working through: each has a source-linked walkthrough, an editable replication guide and the results you chose to reproduce.",
    empty: "Upload a paper PDF, plus its data, code or codebook if you have them, to get a walkthrough where every claim links back to the page it came from.",
    icon: "paper",
  },
  dataset: {
    title: "Datasets",
    lead: "Your own data files: each has a profile, the questions you asked of it, the analysis plans you approved, and their results.",
    empty: "Upload a CSV, Excel or Parquet file to profile it, check what questions it can answer, and run an analysis you approve first.",
    icon: "database",
  },
};

export default function ProjectsPage({ kind }: { kind: Kind }) {
  const c = COPY[kind];
  useDocumentTitle(c.title, useAppName());
  const { ws, projects, reload } = useWorkspace();
  const [q, setQ] = useState("");
  const restore = useAsyncAction();
  const mine = projects.filter((p) => p.kind === kind);
  const shown = mine.filter((p) => !q.trim() || p.title.toLowerCase().includes(q.trim().toLowerCase()));
  const hasSample = mine.some((p) => p.is_sample);

  return (
    <div className={`page ${kind}-ctx`}>
      <div className="page-head">
        <div>
          <div className={`eyebrow ${kind}`}><Icon name={c.icon} size={14} />{OFFERINGS[kind].name}</div>
          <h1>{c.title}</h1>
          <p className="lead">{c.lead}</p>
        </div>
        <Link to={`/${kind === "paper" ? "papers" : "datasets"}/new`} className={`btn ${kind}`}><Icon name="plus" size={15} />New {kind === "paper" ? "paper study" : "dataset project"}</Link>
      </div>

      {!ws ? <Loading label="Loading projects…" /> : mine.length === 0 ? (
        <div className="card">
          <EmptyState icon={c.icon} title={kind === "paper" ? "No paper studies yet" : "No datasets yet"} action={
            <div className="row" style={{ justifyContent: "center" }}>
              <Link to={`/${kind === "paper" ? "papers" : "datasets"}/new`} className={`btn ${kind}`}><Icon name="plus" size={15} />{kind === "paper" ? "Start with a paper" : "Upload a dataset"}</Link>
              {!hasSample && <button className="btn" disabled={restore.busy} onClick={() => restore.run(async () => { await api.post("/api/samples"); reload(); })}>{restore.busy && <Spinner />}Restore sample projects</button>}
            </div>}>{c.empty}</EmptyState>
          <div style={{ padding: "0 20px 20px" }}><ErrorBox error={restore.error} /></div>
        </div>
      ) : (
        <section className="panel">
          <div className="panel-head">
            <div><h2>{mine.length} project{mine.length === 1 ? "" : "s"}</h2><p>Most recently updated first.</p></div>
            {mine.length > 4 && (
              <input className="input" style={{ width: 240 }} type="search" placeholder="Filter by title" aria-label="Filter projects by title" value={q} onChange={(e) => setQ(e.target.value)} />
            )}
          </div>
          <div className="project-list">
            {shown.map((p) => <ProjectRow key={p.id} p={p} detail />)}
            {shown.length === 0 && <div className="pop-empty">No project titles match “{q.trim()}”.</div>}
          </div>
        </section>
      )}
    </div>
  );
}
