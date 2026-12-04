import { useEffect, useRef, useState } from "react";
import { useLocation } from "react-router-dom";
import { Icon } from "../components/Icon";
import { Callout, Loading } from "../components/ui";
import { initials, setDisplayName, useAppName, useDisplayName } from "../context";
import { useDocumentTitle, useHealth } from "../hooks";

function ProfileCard() {
  const name = useDisplayName();
  const [draft, setDraft] = useState(name);
  const [saved, setSaved] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const loc = useLocation();
  useEffect(() => setDraft(name), [name]);
  useEffect(() => {
    if (loc.hash === "#profile") { input.current?.focus(); input.current?.scrollIntoView({ block: "center" }); }
  }, [loc.hash]);
  const dirty = draft.trim() !== name;
  return (
    <section className="card card-pad stack" id="profile" aria-labelledby="profile-title">
      <div className="row"><Icon name="user" /><h3 id="profile-title">Your profile</h3></div>
      <div className="row top" style={{ gap: 16 }}>
        <span className={`avatar${draft.trim() ? "" : " anon"}`} style={{ width: 44, height: 44, fontSize: 14 }} aria-hidden="true">{draft.trim() ? initials(draft) : <Icon name="user" size={18} />}</span>
        <form className="grow stack tight" onSubmit={(e) => { e.preventDefault(); setDisplayName(draft); setSaved(true); }}>
          <label className="label" htmlFor="display-name">Display name</label>
          <div className="row">
            <input id="display-name" ref={input} className="input" style={{ maxWidth: 320 }} value={draft} maxLength={60} autoComplete="name"
              placeholder="e.g. Alex Kim" onChange={(e) => { setDraft(e.target.value); setSaved(false); }} />
            <button className="btn primary" type="submit" disabled={!dirty}>Save</button>
            {saved && !dirty && <span className="small" style={{ color: "var(--ok)" }} role="status"><Icon name="check" size={14} /> Saved</span>}
          </div>
          <span className="small subtle">Used for the greeting and the sidebar. It is kept in this browser only: there are no accounts, and it is never sent to the server or a language model.</span>
        </form>
      </div>
    </section>
  );
}

export default function SettingsPage() {
  useDocumentTitle("Settings & privacy", useAppName());
  const h = useHealth();
  if (!h) return <div className="page"><Loading /></div>;
  const sb = h.sandbox;
  const label = (n: string | null) => (n ? sb.backends[n]?.label : "Not executed");
  return (
    <div className="page page-narrow">
      <div className="page-head">
        <div>
          <div className="eyebrow"><Icon name="settings" size={14} />Manage</div>
          <h1>Settings & privacy</h1>
          <p className="lead">Your local profile, and how this installation handles your files, language-model calls and code execution.</p>
        </div>
      </div>
      <div className="stack loose">
        <ProfileCard />
        <section className="card card-pad stack">
          <div className="row"><Icon name="lock" /><h3>Your files</h3></div>
          <p className="muted" style={{ margin: 0 }}>{h.storage.note}</p>
          <dl className="kv"><dt>Location</dt><dd className="mono">{h.storage.location}</dd><dt>Upload limit</dt><dd>{h.limits.max_upload_mb} MB per file</dd>
            <dt>Data limits</dt><dd>{h.limits.max_rows.toLocaleString()} rows · {h.limits.max_columns} columns · {h.limits.max_pdf_pages} PDF pages</dd>
            <dt>Deleting</dt><dd>Deleting a project removes its files, plans, runs and outputs from disk. Use the Delete button on the project page or in the workspace overview.</dd></dl>
        </section>
        <section className="card card-pad stack">
          <div className="row"><Icon name="spark" /><h3>Language model</h3><span className={`badge ${h.provider.ready ? "ok" : "warn"}`}>{h.provider.ready ? "Ready" : "Not ready"}</span></div>
          <dl className="kv"><dt>Provider</dt><dd>{h.provider.name === "mock" ? "Offline assistant (no model)" : h.provider.name}</dd><dt>Model</dt><dd className="mono">{h.provider.model}</dd>
            <dt>Data sent</dt><dd>{h.provider.data_sent}</dd></dl>
          {h.provider.note && <Callout tone={h.provider.ready ? "neutral" : "warn"}>{h.provider.note}</Callout>}
          <p className="small subtle" style={{ margin: 0 }}>Model output never decides what code runs: executed code always comes from reviewed templates, and every quote a model cites is checked against the PDF text.</p>
        </section>
        <section className="card card-pad stack">
          <div className="row"><Icon name="shield" /><h3>Code execution</h3></div>
          <div className="table-wrap" style={{ boxShadow: "none" }}><table className="table">
            <thead><tr><th>Code</th><th>Runs in</th><th>Why</th></tr></thead>
            <tbody>
              <tr><td>Data profiling & PDF text extraction</td><td className="nowrap">{label(sb.system.backend)}</td><td className="small muted">Parsing of untrusted files never happens inside the web server.</td></tr>
              <tr><td>Analyses & reproductions (generated from templates)</td><td className="nowrap">{label(sb.template.backend)}</td><td className="small muted">{sb.template.reason || "Code you approved, generated from vetted templates."}</td></tr>
              <tr><td>Code uploaded with a paper</td><td className="nowrap">{label(sb.uploaded.backend)}</td><td className="small muted">{sb.uploaded.reason}</td></tr>
            </tbody>
          </table></div>
          <div className="stack tight">
            {Object.values(sb.backends).map((b) => (
              <div key={b.name} className="row top" style={{ gap: 12 }}>
                <span className={`badge ${b.available ? "ok" : ""}`} style={{ minWidth: 96, justifyContent: "center" }}>{b.available ? "Available" : "Unavailable"}</span>
                <div><strong>{b.label}</strong><div className="small muted">{b.description}</div></div>
              </div>
            ))}
          </div>
        </section>
      </div>
    </div>
  );
}
