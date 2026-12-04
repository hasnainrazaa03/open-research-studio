import { Link, useNavigate } from "react-router-dom";
import { api } from "../api";
import { useAppName, useProjects } from "../App";
import { OFFERINGS } from "../brand";
import { EvidenceLegend } from "../components/Evidence";
import { Icon } from "../components/Icon";
import { StatusBadge, VerdictBadge } from "../components/RunView";
import { ErrorBox, Spinner, timeAgo } from "../components/ui";
import { useAsyncAction, useDocumentTitle, useHealth } from "../hooks";
import type { Project } from "../types";

function ProjectCard({ p }: { p: Project }) {
  const proc = p.state?.processing;
  return (
    <Link to={`/${p.kind === "paper" ? "papers" : "datasets"}/${p.id}`} className="proj-card">
      <div className="row" style={{ gap: 6 }}>
        <span className={`badge ${p.kind}`}>{p.kind === "paper" ? "Paper" : "Dataset"}</span>
        {p.is_sample && <span className="badge sample">Sample</span>}
        {proc?.status === "running" && <span className="badge info"><span className="pulse" />Processing</span>}
        {proc?.status === "error" && <span className="badge bad">Needs attention</span>}
      </div>
      <div className="title">{p.title}</div>
      <div className="meta row wrap" style={{ gap: 6 }}>
        {p.last_run ? <><StatusBadge run={p.last_run} /><VerdictBadge verdict={p.last_run.verdict} /></> : <span>No runs yet</span>}
        <span>· updated {timeAgo(p.updated_at)}</span>
      </div>
    </Link>
  );
}

export default function Home() {
  const appName = useAppName();
  useDocumentTitle(undefined, appName);
  const { projects, reload } = useProjects();
  const health = useHealth();
  const nav = useNavigate();
  const restore = useAsyncAction();
  const samplePaper = projects.find((p) => p.is_sample && p.kind === "paper");
  const sampleData = projects.find((p) => p.is_sample && p.kind === "dataset");
  const recent = projects.slice(0, 6);
  const tmpl = health?.sandbox.template.backend;

  return (
    <div className="page">
      <section className="hero">
        <h1>What would you like to work on?</h1>
        <p>{appName} has two separate workflows. Use either one on its own: study how a published paper was done and reproduce one of its results, or explore your own dataset with an analysis plan you review before anything runs.</p>
      </section>

      <div className="grid-2" style={{ marginTop: 22 }}>
        <div className="offer paper">
          <div className="offer-ic"><Icon name="paper" size={22} /></div>
          <h2>{OFFERINGS.paper.name}</h2>
          <p className="muted">Learn how a study was conducted, get a step-by-step replication guide, and reproduce a table or figure when you are ready.</p>
          <ol className="steps">
            <li><span className="n">1</span><span>Upload the paper PDF, plus data, code or a codebook if you have them.</span></li>
            <li><span className="n">2</span><span>Read a walkthrough where every claim links to its page, and labels what is stated, from code, inferred or missing.</span></li>
            <li><span className="n">3</span><span>Edit the replication guide, then pick one result, review the plan and run it in a sandbox.</span></li>
          </ol>
          <div className="need">Best for quantitative studies with tabular data (survey, administrative, panel).</div>
          <div className="actions">
            <Link to="/papers/new" className="btn paper lg"><Icon name="plus" />Start with a paper</Link>
            {samplePaper && <Link to={`/papers/${samplePaper.id}`} className="btn lg">Open the sample paper</Link>}
          </div>
        </div>
        <div className="offer dataset">
          <div className="offer-ic"><Icon name="table" size={22} /></div>
          <h2>{OFFERINGS.dataset.name}</h2>
          <p className="muted">Profile a dataset, check whether it can answer your question, and run a suitable analysis with an inspectable plan and code.</p>
          <ol className="steps">
            <li><span className="n">1</span><span>Upload a CSV, Excel (.xlsx) or Parquet file. Your original file is never changed.</span></li>
            <li><span className="n">2</span><span>Review the profile: types, missing values, duplicates, outliers and data-quality warnings.</span></li>
            <li><span className="n">3</span><span>Ask a question or pick a starting point, approve the analysis plan, and read results in plain language.</span></li>
          </ol>
          <div className="need">Descriptive comparisons, correlations, regression, prediction, clustering and trends.</div>
          <div className="actions">
            <Link to="/datasets/new" className="btn dataset lg"><Icon name="plus" />Start with a dataset</Link>
            {sampleData && <Link to={`/datasets/${sampleData.id}`} className="btn lg">Open the sample dataset</Link>}
          </div>
        </div>
      </div>

      <section className="section">
        <div className="section-head">
          <h2>Recent projects</h2>
          {projects.length > 0 && <Link to="/workspace" className="btn sm ghost">Open workspace<Icon name="chevron" size={14} /></Link>}
        </div>
        {recent.length ? (
          <div className="grid-3">{recent.map((p) => <ProjectCard key={p.id} p={p} />)}</div>
        ) : (
          <div className="card card-pad row between wrap">
            <div><strong>No projects yet.</strong> <span className="muted">Start one above, or restore the two sample projects to see a complete example.</span></div>
            <button className="btn" disabled={restore.busy} onClick={() => restore.run(async () => { await api.post("/api/samples"); reload(); nav("/workspace"); })}>
              {restore.busy && <Spinner />}Restore sample projects
            </button>
          </div>
        )}
        <ErrorBox error={restore.error} />
      </section>

      <section className="section">
        <h2 style={{ marginBottom: 12 }}>How results stay trustworthy</h2>
        <div className="grid-3">
          <div className="card card-pad trust-item"><span className="ic"><Icon name="quote" /></span><div><strong>Every claim has a source</strong><div className="small muted">Explanations link to the page and passage in the paper, or the line in supplementary code. Inferences are never shown as the authors' words.</div></div></div>
          <div className="card card-pad trust-item"><span className="ic"><Icon name="eye" /></span><div><strong>You approve before anything runs</strong><div className="small muted">Plans list the variables, methods, decisions and the exact code. Nothing executes until you approve it.</div></div></div>
          <div className="card card-pad trust-item"><span className="ic"><Icon name="shield" /></span><div><strong>Isolated, reproducible runs</strong><div className="small muted">Code runs {tmpl ? `in a ${health?.sandbox.backends[tmpl]?.label}` : "only in an isolated sandbox"} with no network. Each run records inputs, code, environment and seed.</div></div></div>
        </div>
        <div className="card card-pad" style={{ marginTop: 12 }}>
          <div className="small" style={{ fontWeight: 600, marginBottom: 8 }}>Evidence labels used throughout</div>
          <EvidenceLegend />
        </div>
      </section>
    </div>
  );
}
