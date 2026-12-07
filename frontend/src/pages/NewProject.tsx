import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, ApiError } from "../api";
import { useAppName, useCrumbs, useProjects } from "../context";
import { OFFERINGS } from "../brand";
import { Icon } from "../components/Icon";
import { Callout, Dropzone, ErrorBox, fmtBytes, Spinner, UploadProgress } from "../components/ui";
import { useDocumentTitle, useHealth } from "../hooks";
import type { Kind, Project } from "../types";

interface Pending { file: File; role: string }

const ROLE_LABEL: Record<string, string> = { paper: "Paper PDF", data: "Data", code: "Code", codebook: "Codebook / documentation", supplement: "Other supplement" };

function guessRole(f: File, kind: Kind): string {
  const n = f.name.toLowerCase();
  if (kind === "dataset") return "data";
  if (n.endsWith(".pdf")) return n.includes("codebook") || n.includes("appendix") || n.includes("supplement") ? "supplement" : "paper";
  if (/\.(csv|tsv|xlsx|parquet)$/.test(n)) return n.includes("codebook") ? "codebook" : "data";
  if (/\.(py|r|do|ipynb|sas|jl|m|sh|sql|zip)$/.test(n)) return "code";
  if (/\.(md|txt|json|ya?ml)$/.test(n)) return n.includes("codebook") || n.includes("readme") || n.includes("dictionary") ? "codebook" : "supplement";
  return "supplement";
}

export default function NewProject({ kind }: { kind: Kind }) {
  const o = OFFERINGS[kind];
  useDocumentTitle(`New ${o.short.toLowerCase()} project`, useAppName());
  useCrumbs([{ label: kind === "paper" ? "Paper studies" : "Datasets", to: kind === "paper" ? "/papers" : "/datasets" }, { label: "New project" }]);
  const health = useHealth();
  const nav = useNavigate();
  const { reload } = useProjects();
  const [title, setTitle] = useState("");
  const [files, setFiles] = useState<Pending[]>([]);
  const [link, setLink] = useState("");
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState("");
  const [upload, setUpload] = useState<{ name: string; fraction: number; index: number; total: number } | null>(null);
  const [error, setError] = useState<ApiError>();
  // A project created by an attempt whose upload failed is reused on the next attempt (no empty duplicates).
  const [created, setCreated] = useState<Project | null>(null);
  const limit = health?.limits.max_upload_mb ?? 50;

  const add = (list: File[]) => {
    const next = [...files];
    setError(undefined); // a new choice replaces the message about the previous one
    for (const f of list) {
      if (f.size > limit * 1024 * 1024) { setError(new ApiError(400, `${f.name} is larger than ${limit} MB.`, "Upload a smaller extract.")); continue; }
      next.push({ file: f, role: guessRole(f, kind) });
    }
    setFiles(kind === "dataset" ? next.slice(-1) : next);
  };
  const hasMain = kind === "paper" ? files.some((f) => f.role === "paper") : files.length === 1;

  async function create() {
    setBusy(true);
    setError(undefined);
    let project: Project | undefined;
    try {
      project = created ?? await api.post<Project>("/api/projects", { kind, title });
      // Upload everything first, then trigger processing once.
      for (let i = 0; i < files.length; i++) {
        setProgress(`Uploading ${files[i].file.name} (${i + 1} of ${files.length})…`);
        const name = files[i].file.name;
        setUpload({ name, fraction: 0, index: i, total: files.length });
        await api.upload(project.id, files[i].role, files[i].file, false, (fraction) => setUpload({ name, fraction, index: i, total: files.length }));
      }
      setUpload(null);
      if (link.trim()) await api.post(`/api/projects/${project.id}/links`, { url: link.trim(), label: "Repository" });
      setProgress("Starting analysis…");
      await api.post(`/api/projects/${project.id}/process`);
      reload();
      nav(`/${kind === "paper" ? "papers" : "datasets"}/${project.id}`);
    } catch (e) {
      setError(e as ApiError);
      if (project) {
        // Keep the project so the user can fix the upload from the project page.
        reload();
        setCreated(project);
        setError(new ApiError(400, (e as ApiError).message, ((e as ApiError).hint ? (e as ApiError).hint + " " : "")
          + (kind === "paper" ? "The project was created; fix the file and press Create again, or add files from its Materials tab."
            : "The project was created; choose a corrected file and press Create again, or open the project and upload it there.")));
      }
    } finally {
      setBusy(false);
      setProgress("");
      setUpload(null);
    }
  }

  return (
    <div className={`page page-narrow ${kind}-ctx`}>
      <div className="page-head">
        <div>
          <div className={`eyebrow ${kind}`}><Icon name={kind === "paper" ? "paperCheck" : "database"} size={14} />{o.name}</div>
          <h1>{kind === "paper" ? "Start a paper project" : "Start a dataset project"}</h1>
          <p className="lead">{kind === "paper"
            ? "Upload the paper and any materials that came with it. You will get a source-linked walkthrough first; reproduction comes later, only when you choose it."
            : "Upload one tabular file. It will be profiled in an isolated worker; the original file is stored as-is and never modified."}</p>
        </div>
      </div>

      <div className="card">
        <div className="card-body stack loose">
          <div className="field">
            <label htmlFor="title">Project name <span className="subtle">(optional)</span></label>
            <input id="title" className="input" value={title} onChange={(e) => setTitle(e.target.value)} maxLength={200}
              placeholder={kind === "paper" ? "Defaults to the paper's title" : "e.g. District outcomes 2015–2022"} />
          </div>

          <div className="field">
            <label>{kind === "paper" ? "Paper and materials" : "Dataset file"}</label>
            <Dropzone
              accept={kind === "paper" ? ".pdf,.csv,.tsv,.xlsx,.parquet,.py,.r,.R,.do,.ipynb,.zip,.md,.txt,.json,.sas,.jl,.m,.sh,.sql,.yaml,.yml" : ".csv,.tsv,.xlsx,.parquet"}
              multiple={kind === "paper"} onFiles={add}
              title={kind === "paper" ? "Drop the paper PDF and any supplementary files" : "Drop a CSV, Excel (.xlsx) or Parquet file"}
              help={kind === "paper" ? `PDF required. Optional: data (CSV/XLSX/Parquet), code (.py, .R, .do, .ipynb, .zip), codebook. Up to ${limit} MB each.` : `Up to ${limit} MB, ${(health?.limits.max_rows ?? 1000000).toLocaleString()} rows and ${health?.limits.max_columns ?? 300} columns. The first sheet of an Excel workbook is used.`} />
            {files.length > 0 && (
              <div className="stack tight" style={{ marginTop: 8 }}>
                {files.map((f, i) => (
                  <div key={i} className="row file-pill" style={{ justifyContent: "space-between" }}>
                    <span className="row"><Icon name={f.role === "paper" ? "paper" : f.role === "data" ? "table" : f.role === "code" ? "code" : "clip"} size={15} />
                      <span>{f.file.name}</span><span className="subtle small">{fmtBytes(f.file.size)}</span></span>
                    <span className="row">
                      {kind === "paper" && (
                        <select className="select" style={{ height: 28, width: 210 }} value={f.role} aria-label={`Role for ${f.file.name}`}
                          onChange={(e) => setFiles(files.map((x, j) => (j === i ? { ...x, role: e.target.value } : x)))}>
                          {Object.entries(ROLE_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                        </select>
                      )}
                      <button className="icon-btn" aria-label="Remove" onClick={() => setFiles(files.filter((_, j) => j !== i))}><Icon name="x" size={14} /></button>
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>

          {kind === "paper" && (
            <div className="field">
              <label htmlFor="link">Public repository link <span className="subtle">(optional)</span></label>
              <input id="link" className="input" maxLength={500} value={link} onChange={(e) => setLink(e.target.value)} placeholder="https://github.com/…" />
              <span className="help">Saved as a reference only; nothing is downloaded. To use the code, upload the files (or a .zip) above.</span>
            </div>
          )}

          <Callout tone="neutral" icon="lock">
            <span className="small">Files are stored locally on this machine{health?.provider.name !== "mock" ? "; text excerpts are sent to the configured language model when you use assistant features" : " and processed offline"}. They are never used to train models. You can delete the project and its files at any time.</span>
          </Callout>
          {upload && <UploadProgress name={upload.name} fraction={upload.fraction} index={upload.index} total={upload.total} />}
          <ErrorBox error={error} />
          {created && error && <div className="small"><Link to={`/${kind === "paper" ? "papers" : "datasets"}/${created.id}`}>Open the project that was created</Link></div>}
        </div>
        <div className="approve-bar">
          <span className="small muted">{progress || (hasMain ? "Ready." : kind === "paper" ? "Add the paper PDF to continue." : "Add a data file to continue.")}</span>
          <button className={`btn ${kind} lg`} disabled={!hasMain || busy} onClick={create}>
            {busy && <Spinner />}{kind === "paper" ? "Create project & build walkthrough" : "Create project & profile data"}
          </button>
        </div>
      </div>
    </div>
  );
}
