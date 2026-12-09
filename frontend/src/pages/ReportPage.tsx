import { Link, useParams } from "react-router-dom";
import { useAppName, useCrumbs } from "../context";
import { EvidenceBadge } from "../components/Evidence";
import { Icon } from "../components/Icon";
import { Loading, LoadError } from "../components/ui";
import { useDocumentTitle, useResource } from "../hooks";
import type { Evidence, Kind } from "../types";

type Block =
  | { type: "heading"; text: string }
  | { type: "paragraph"; text: string }
  | { type: "callout"; tone: "neutral" | "warn"; text: string }
  | { type: "facts"; items: { label: string; value: string; evidence?: Evidence; tone?: string }[] }
  | { type: "list"; title?: string; items: { text: string; evidence?: Evidence; meta?: string; multiline?: boolean }[] }
  | { type: "table"; title?: string; columns: string[]; rows: (string | number)[][]; note?: string };

interface Report {
  kind: Kind; project_id: string; title: string; subtitle: string; description: string; headline: string;
  is_sample: boolean; is_extension?: boolean; generated_at: string; app: string;
  sections: { id: string; title: string; intro?: string; blocks: Block[] }[];
}

const NUMERIC = /^[-−+]?[\d,.]+(e[-+]?\d+)?%?$|^—$/i;
const utc = (iso: string) => `${iso.slice(0, 10)} ${iso.slice(11, 16)} UTC`;
const TONE: Record<string, string> = { matched: "ok", partial: "warn", not_matched: "bad", could_not_check: "" };

function BlockView({ b }: { b: Block }) {
  switch (b.type) {
    case "heading": return <h3 className="rep-h3">{b.text}</h3>;
    case "paragraph": return <p className="rep-p">{b.text}</p>;
    case "callout": return <div className={`callout ${b.tone === "warn" ? "warn" : "neutral"} rep-callout`}><Icon name="info" className="ic" /><div className="small">{b.text}</div></div>;
    case "facts": return (
      <dl className="kv rep-facts">{b.items.map((i, k) => (
        <div key={k} style={{ display: "contents" }}>
          <dt>{i.label}</dt>
          <dd>{i.tone !== undefined ? <span className={`badge ${TONE[i.tone] ?? ""}`}>{i.value}</span> : i.value}{i.evidence && <> <EvidenceBadge ev={i.evidence} compact /></>}</dd>
        </div>))}
      </dl>);
    case "list": return (
      <div className="rep-list">
        {b.title && <div className="rep-list-title">{b.title}</div>}
        <ul>{b.items.map((i, k) => (
          <li key={k}>
            {i.multiline && i.meta && <div className="small muted">{i.meta}</div>}
            <span className="rep-li-text">{i.text}</span>{i.evidence && <> <EvidenceBadge ev={i.evidence} compact /></>}
            {!i.multiline && i.meta && <div className="small muted">{i.meta}</div>}</li>))}</ul>
      </div>);
    case "table": return (
      <div className="rep-table">
        {b.title && <div className="rep-list-title">{b.title}</div>}
        <div className="table-wrap"><table className="table compact">
          <thead><tr>{b.columns.map((c, j) => <th key={j}>{c}</th>)}</tr></thead>
          <tbody>{b.rows.map((r, k) => <tr key={k}>{r.map((c, j) => <td key={j} className={j > 0 && NUMERIC.test(String(c)) ? "num" : String(c).length <= 22 ? "nowrap" : undefined}>{keepWhole(String(c))}</td>)}</tr>)}</tbody>
        </table></div>
        {b.note && <div className="footnote">{b.note}</div>}
      </div>);
  }
}

/** Numbers ("-7.48e-05", "0.472") and "(p < 0.001)" never break across lines inside a table cell. */
function keepWhole(text: string): React.ReactNode {
  const parts = text.split(/(\(p\s*[<=]\s*[\d.]+\)|[-−]?\d[\d.,]*(?:e[-+]?\d+)?%?)/);
  return parts.length === 1 ? text : parts.map((p, i) => (i % 2 ? <span key={i} className="nowrap">{p}</span> : p));
}

export default function ReportPage({ kind: routeKind }: { kind: Kind }) {
  const { id } = useParams();
  const rep = useResource<Report>(`/api/projects/${id}/report`);
  const r = rep.data;
  const kind = r?.kind ?? routeKind;
  useDocumentTitle(r ? `Report · ${r.title}` : "Report", useAppName());
  const base = kind === "paper" ? "/papers" : "/datasets";
  useCrumbs([{ label: kind === "paper" ? "Paper studies" : "Datasets", to: base }, ...(r ? [{ label: r.title, to: `${base}/${id}` }] : []), { label: "Report" }]);
  if (rep.error) return <div className="page"><LoadError error={rep.error} onRetry={rep.reload} back={{ to: base, label: kind === "paper" ? "Back to paper studies" : "Back to datasets" }} /></div>;
  if (!r) return <div className="page"><Loading label="Building the report…" /></div>;
  return (
    <div className={`page report-page ${kind}-ctx`}>
      <div className="row between wrap no-print report-actions">
        <Link to={`${base}/${id}`} className="btn sm ghost"><Icon name="chevleft" size={14} />Back to the project</Link>
        <div className="row wrap">
          {kind === "paper" && <Link className="btn sm" to={`/papers/${id}/reproducibility`}><Icon name="shield" size={14} />Reproducibility exports</Link>}
          <a className="btn sm" href={`/api/projects/${id}/report.md`}><Icon name="download" size={14} />Download Markdown</a>
          <button className={`btn sm ${kind}`} onClick={() => window.print()}><Icon name="paper" size={14} />Print or save as PDF</button>
        </div>
      </div>
      <article className="card report">
        <header className="report-head">
          <div className="kicker">{kind === "paper" ? "Paper study report" : "Dataset exploration report"}</div>
          <h1>{r.title}</h1>
          {r.subtitle && r.subtitle !== r.title && <div className="rep-sub">{r.subtitle}</div>}
          {r.description && <p className="rep-p" style={{ marginTop: 6 }}>{r.description}</p>}
          <div className="small subtle">Generated by {r.app} on {utc(r.generated_at)} from the project's recorded plans and runs. All times are UTC.</div>
          {r.is_sample && <div className="sample-banner" style={{ marginTop: 12 }}><Icon name="flask" />Sample project: simulated data{kind === "paper" || r.is_extension ? " and a fictional paper" : ""}. The computations are real; the results are not research findings.</div>}
        </header>
        {r.sections.map((s) => (
          <section key={s.id} className="rep-section" aria-labelledby={`rep-${s.id}`}>
            <h2 id={`rep-${s.id}`}>{s.title}</h2>
            {s.intro && <p className="small muted rep-intro">{s.intro}</p>}
            {s.blocks.map((b, i) => <BlockView key={i} b={b} />)}
          </section>
        ))}
      </article>
    </div>
  );
}
