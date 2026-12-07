import { useState } from "react";
import { api, ApiError } from "../../api";
import { Icon } from "../../components/Icon";
import { Callout, ConfirmDialog, Dropzone, ErrorBox, fmtBytes, fmtDate, Spinner, UploadProgress } from "../../components/ui";
import { useAsyncAction, useHealth } from "../../hooks";
import type { FileRec, PaperState } from "../../types";

const ROLES: { key: string; label: string; accept: string; help: string; icon: string }[] = [
  { key: "paper", label: "Paper", accept: ".pdf", help: "The paper as a text-based PDF. Uploading a new version re-builds the walkthrough.", icon: "paper" },
  { key: "data", label: "Data", accept: ".csv,.tsv,.xlsx,.parquet", help: "The dataset used by the paper (CSV, XLSX or Parquet).", icon: "table" },
  { key: "code", label: "Code", accept: ".py,.r,.R,.do,.ipynb,.zip,.sas,.jl,.m,.sh,.sql,.txt,.md", help: "Analysis scripts or a .zip of the repository. Read for evidence; executed only in a container.", icon: "code" },
  { key: "codebook", label: "Codebook", accept: ".md,.txt,.csv,.pdf,.json,.yaml,.yml,.xlsx", help: "Variable definitions. Used where the paper is silent.", icon: "book" },
  { key: "supplement", label: "Other supplement", accept: ".pdf,.md,.txt,.csv,.xlsx,.json", help: "Appendices or other materials (stored for reference).", icon: "clip" },
];

export default function MaterialsTab({ state, reload }: { state: PaperState; reload: () => Promise<void> }) {
  const [role, setRole] = useState("paper");
  const [link, setLink] = useState("");
  const [toDelete, setToDelete] = useState<FileRec | null>(null);
  const up = useAsyncAction();
  const health = useHealth();
  const [uploading, setUploading] = useState<{ name: string; fraction: number; index: number; total: number } | null>(null);
  const del = useAsyncAction();
  const r = ROLES.find((x) => x.key === role)!;
  const byRole = (k: string) => state.files.filter((f) => f.role === k);
  const links = byRole("link");

  return (
    <div className="grid-2" style={{ alignItems: "start" }}>
      <div className="stack">
        {ROLES.map((ro) => {
          const files = byRole(ro.key);
          return (
            <div key={ro.key} className="card">
              <div className="card-head"><h3 className="row"><Icon name={ro.icon} />{ro.label}</h3><span className="small subtle">{files.length ? `${files.length} file${files.length > 1 ? "s" : ""}` : ro.key === "paper" ? "Required" : "Optional"}</span></div>
              <div className="card-body">
                {files.length === 0 ? <div className="small subtle">{ro.help}</div> : (
                  <div className="stack tight">
                    {files.map((f) => (
                      <div key={f.id} className="row between">
                        <div className="grow" style={{ minWidth: 0 }}>
                          <a href={`/api/files/${f.id}/content`} target="_blank" rel="noreferrer" style={{ fontWeight: 560 }}>{f.name}</a>
                          <div className="tiny subtle">v{f.version} · {fmtBytes(f.size_bytes)} · sha256 {f.sha256.slice(0, 12)}… · {fmtDate(f.created_at)}</div>
                          {!!f.meta.archive_members?.length && <div className="tiny subtle">{f.meta.archive_members.length} files in archive (not extracted)</div>}
                        </div>
                        <button className="icon-btn" aria-label={`Delete ${f.name}, version ${f.version}`} onClick={() => setToDelete(f)}><Icon name="trash" size={14} /></button>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          );
        })}
        <div className="card">
          <div className="card-head"><h3 className="row"><Icon name="link" />Repository links</h3></div>
          <div className="card-body stack tight">
            {links.map((l) => <div key={l.id} className="row between"><a href={l.meta.url} target="_blank" rel="noreferrer noopener">{l.meta.url}</a><button className="icon-btn" onClick={() => setToDelete(l)} aria-label="Remove link"><Icon name="trash" size={14} /></button></div>)}
            {links.length === 0 && <div className="small subtle">Links are stored as references only; nothing is fetched from the internet.</div>}
          </div>
        </div>
      </div>

      <div className="stack" style={{ position: "sticky", top: 16 }}>
        <div className="card card-pad stack">
          <h3>Add materials</h3>
          <div className="chips">
            {ROLES.map((ro) => <button key={ro.key} className={`chip-toggle${role === ro.key ? " on" : ""}`} aria-pressed={role === ro.key} onClick={() => setRole(ro.key)}>{ro.label}</button>)}
          </div>
          <Dropzone accept={r.accept} multiple={role !== "paper"} title={up.busy ? "Uploading…" : `Drop ${r.label.toLowerCase()} file${role !== "paper" ? "s" : ""} here`} help={r.help} disabled={up.busy}
            onFiles={(files) => up.run(async () => {
              const limit = (health?.limits.max_upload_mb ?? 50) * 1024 * 1024;
              const big = files.find((f) => f.size > limit);
              if (big) throw new ApiError(400, `${big.name} is larger than the ${health?.limits.max_upload_mb ?? 50} MB upload limit.`, "Upload a smaller extract.");
              try {
                for (let i = 0; i < files.length; i++) {
                  const f = files[i];
                  setUploading({ name: f.name, fraction: 0, index: i, total: files.length });
                  await api.upload(state.project.id, role, f, false, (fraction) => setUploading({ name: f.name, fraction, index: i, total: files.length }));
                }
              } finally { setUploading(null); }
              await api.post(`/api/projects/${state.project.id}/process`);
              await reload();
            })} />
          {uploading && <UploadProgress name={uploading.name} fraction={uploading.fraction} index={uploading.index} total={uploading.total} />}
          {up.busy && !uploading && <div className="row small"><Spinner />Re-processing the paper…</div>}
          <ErrorBox error={up.error} />
          <form className="row" onSubmit={(e) => { e.preventDefault(); if (link.trim()) void up.run(async () => { await api.post(`/api/projects/${state.project.id}/links`, { url: link.trim() }); setLink(""); await reload(); }); }}>
            <input className="input" maxLength={500} value={link} onChange={(e) => setLink(e.target.value)} placeholder="https://github.com/… (reference only)" />
            <button className="btn">Add link</button>
          </form>
        </div>
        <Callout tone="neutral" icon="info">
          <span className="small">Adding or removing materials rebuilds the walkthrough and regenerates the replication guide (earlier versions stay in the project history). Uploaded files are never modified; new uploads with the same name become new versions.</span>
        </Callout>
        <button className="btn" onClick={() => up.run(async () => { await api.post(`/api/projects/${state.project.id}/process`); await reload(); })}><Icon name="refresh" size={14} />Re-run processing</button>
      </div>

      {toDelete && (
        <ConfirmDialog title={`Delete ${toDelete.name}${toDelete.version ? ` (version ${toDelete.version})` : ""}?`} danger confirmLabel="Delete" busy={del.busy} onCancel={() => setToDelete(null)}
          onConfirm={() => del.run(async () => { await api.del(`/api/files/${toDelete.id}`); setToDelete(null); await api.post(`/api/projects/${state.project.id}/process`); await reload(); })}>
          The file is removed from disk. Runs that used it keep their record (name and checksum) but cannot be re-run, and plans that name this version will need a new data version.
          <ErrorBox error={del.error} />
        </ConfirmDialog>
      )}
    </div>
  );
}
