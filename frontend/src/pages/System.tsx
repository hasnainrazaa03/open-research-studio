import { useAppName } from "../App";
import { Icon } from "../components/Icon";
import { Callout, Loading } from "../components/ui";
import { useDocumentTitle, useHealth } from "../hooks";

export default function SystemPage() {
  useDocumentTitle("System & privacy", useAppName());
  const h = useHealth();
  if (!h) return <div className="page"><Loading /></div>;
  const sb = h.sandbox;
  const label = (n: string | null) => (n ? sb.backends[n]?.label : "Not executed");
  return (
    <div className="page page-narrow">
      <div className="page-head"><div><h1>System & privacy</h1><p className="lead">How this installation handles your files, language-model calls and code execution.</p></div></div>
      <div className="stack loose">
        <div className="card card-pad stack">
          <div className="row"><Icon name="lock" /><h3>Your files</h3></div>
          <p className="muted">{h.storage.note}</p>
          <dl className="kv"><dt>Location</dt><dd>{h.storage.location}</dd><dt>Upload limit</dt><dd>{h.limits.max_upload_mb} MB per file</dd>
            <dt>Data limits</dt><dd>{h.limits.max_rows.toLocaleString()} rows · {h.limits.max_columns} columns · {h.limits.max_pdf_pages} PDF pages</dd></dl>
        </div>
        <div className="card card-pad stack">
          <div className="row"><Icon name="spark" /><h3>Language model</h3><span className={`badge ${h.provider.ready ? "ok" : "warn"}`}>{h.provider.ready ? "Ready" : "Not ready"}</span></div>
          <dl className="kv"><dt>Provider</dt><dd>{h.provider.name === "mock" ? "Offline assistant (no model)" : h.provider.name}</dd><dt>Model</dt><dd className="mono">{h.provider.model}</dd>
            <dt>Data sent</dt><dd>{h.provider.data_sent}</dd></dl>
          {h.provider.note && <Callout tone={h.provider.ready ? "neutral" : "warn"}>{h.provider.note}</Callout>}
          <p className="small subtle">Model output never decides what code runs: executed code always comes from reviewed templates, and every quote a model cites is checked against the PDF text.</p>
        </div>
        <div className="card card-pad stack">
          <div className="row"><Icon name="shield" /><h3>Code execution</h3></div>
          <div className="table-wrap"><table className="table">
            <thead><tr><th>Code</th><th>Runs in</th><th>Why</th></tr></thead>
            <tbody>
              <tr><td>Data profiling & PDF text extraction</td><td>{label(sb.system.backend)}</td><td className="small muted">Parsing of untrusted files never happens inside the web server.</td></tr>
              <tr><td>Analyses & reproductions (generated from templates)</td><td>{label(sb.template.backend)}</td><td className="small muted">{sb.template.reason || "Code you approved, generated from vetted templates."}</td></tr>
              <tr><td>Code uploaded with a paper</td><td>{label(sb.uploaded.backend)}</td><td className="small muted">{sb.uploaded.reason}</td></tr>
            </tbody>
          </table></div>
          <div className="stack tight">
            {Object.values(sb.backends).map((b) => (
              <div key={b.name} className="row top" style={{ gap: 10 }}>
                <span className={`badge ${b.available ? "ok" : ""}`} style={{ minWidth: 92 }}>{b.available ? "Available" : "Unavailable"}</span>
                <div><strong>{b.label}</strong><div className="small muted">{b.description}</div></div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
