import { useEffect, useRef, useState } from "react";
import { api } from "../../api";
import { EVIDENCE, EvidenceBadge, EvidenceLegend, Sources } from "../../components/Evidence";
import { Icon } from "../../components/Icon";
import { Callout, Drawer, ErrorBox, Loading } from "../../components/ui";
import { useAsyncAction } from "../../hooks";
import type { Evidence, PaperState, Source, WalkItem } from "../../types";

interface Explanation {
  scope: string;
  summary: string;
  blocks: { heading: string; evidence: Evidence; text: string; sources: Source[]; check?: string; resolution?: { text: string; sources: Source[] } | null }[];
  provider: { name?: string; model?: string; fallback_reason?: string };
}

export function ExplainDrawer({ projectId, target, onClose }: {
  projectId: string; target: { item?: WalkItem; sectionId?: string; sectionTitle?: string; question?: string }; onClose: () => void;
}) {
  const [question, setQuestion] = useState(target.question ?? "");
  const [res, setRes] = useState<Explanation>();
  const act = useAsyncAction();
  const ask = (q: string) => act.run(async () => setRes(await api.post<Explanation>(`/api/papers/${projectId}/explain`, {
    item_id: target.item?.id, section_id: target.sectionId, question: q,
  })));
  useEffect(() => { if (target.item || target.sectionId || target.question) void ask(target.question ?? ""); /* eslint-disable-line */ }, []);
  return (
    <Drawer title="Explain" subtitle={target.item ? `“${target.item.text.slice(0, 110)}${target.item.text.length > 110 ? "…" : ""}”` : target.sectionTitle ?? "Ask about the paper"} onClose={onClose}>
      <form className="row" style={{ marginBottom: 14 }} onSubmit={(e) => { e.preventDefault(); void ask(question); }}>
        <input className="input" value={question} onChange={(e) => setQuestion(e.target.value)} placeholder="Ask a follow-up, e.g. “What does robust mean here?”" maxLength={1000} />
        <button className="btn primary" disabled={act.busy}>Ask</button>
      </form>
      <ErrorBox error={act.error} />
      {act.busy && <Loading label="Finding the relevant passages…" />}
      {res && !act.busy && (
        <div className="stack">
          <div className="small muted">{res.summary}</div>
          {res.provider?.fallback_reason && <Callout tone="warn">{res.provider.fallback_reason}</Callout>}
          {res.blocks.map((b, i) => (
            <div key={i} className={`item ev-rail-${b.evidence} ${b.evidence === "stated" ? "stated" : ""}`}>
              <div className="row between" style={{ marginBottom: 6 }}><strong className="small">{b.heading}</strong><EvidenceBadge ev={b.evidence} compact /></div>
              <div className="item-text">{b.text}</div>
              {b.check && <div className="note"><strong>When reproducing:</strong> {b.check}</div>}
              {b.resolution && <div className="resolution"><EvidenceBadge ev="supplement" compact /> {b.resolution.text}</div>}
              {!!b.sources?.length && <div className="item-foot"><Sources sources={b.sources} /></div>}
            </div>
          ))}
          <div className="footnote">Answered by: {res.provider?.name === "mock" ? "offline assistant (quotes + method glossary)" : `${res.provider?.name} ${res.provider?.model}`}. Quotes are verified against the PDF text.</div>
        </div>
      )}
    </Drawer>
  );
}

function ItemCard({ it, onExplain }: { it: WalkItem; onExplain: (i: WalkItem) => void }) {
  return (
    <div className={`item ev-rail-${it.evidence} ${it.evidence === "stated" ? "stated" : ""}`}>
      <div className="item-text">{it.evidence === "stated" && it.sources?.[0]?.quote === it.text ? `“${it.text}”` : it.text}</div>
      {it.note && <div className="note">{it.note}</div>}
      {it.resolution && (
        <div className="resolution">
          <div className="row" style={{ gap: 6, marginBottom: 4 }}><EvidenceBadge ev="supplement" compact /><strong className="small">Resolved by supplementary material</strong></div>
          {it.resolution.text}
          <div className="item-foot"><Sources sources={it.resolution.sources} /></div>
        </div>
      )}
      <div className="item-foot">
        <EvidenceBadge ev={it.evidence} compact />
        <Sources sources={it.sources} />
        <span className="grow" />
        {it.evidence !== "missing" && <button className="btn xs ghost" onClick={() => onExplain(it)}><Icon name="question" size={13} />Explain</button>}
      </div>
    </div>
  );
}

export default function WalkthroughTab({ state, onGoTo }: { state: PaperState; onGoTo: (t: string) => void }) {
  const wt = state.walkthrough!;
  const [active, setActive] = useState(wt.topics[0]?.key);
  const [explain, setExplain] = useState<{ item?: WalkItem; sectionId?: string; sectionTitle?: string; question?: string } | null>(null);
  const [q, setQ] = useState("");
  const refs = useRef<Record<string, HTMLElement | null>>({});
  const counts = wt.counts;
  const go = (k: string) => { setActive(k); refs.current[k]?.scrollIntoView({ behavior: "smooth", block: "start" }); };
  const sections = state.document?.sections.filter((s) => !/^references|bibliography|front matter/i.test(s.title)) ?? [];

  return (
    <div className="walk-layout">
      <aside className="walk-nav" aria-label="Walkthrough topics">
        <div className="kicker" style={{ padding: "0 10px 6px" }}>How the study was done</div>
        <button className={active === "glance" ? "active" : ""} onClick={() => go("glance")}>At a glance</button>
        {wt.topics.map((t) => (
          <button key={t.key} className={active === t.key ? "active" : ""} onClick={() => go(t.key)}>
            <span>{t.title}</span><span className="n">{t.items.length || "—"}</span>
          </button>
        ))}
        <button className={active === "variables" ? "active" : ""} onClick={() => go("variables")}>Variables<span className="n">{wt.variables.length}</span></button>
        <div className="divider" />
        <div className="kicker" style={{ padding: "0 10px 6px" }}>Explain a section</div>
        {sections.slice(0, 14).map((s) => (
          <button key={s.id} onClick={() => setExplain({ sectionId: s.id, sectionTitle: s.title })} title={`Explain “${s.title}” (p. ${s.page_start})`}>
            <span style={{ paddingLeft: (s.level - 1) * 10 }}>{s.title}</span><span className="n">p.{s.page_start}</span>
          </button>
        ))}
      </aside>

      <div className="stack loose" style={{ minWidth: 0 }}>
        <div className="card card-pad stack">
          <form className="row" onSubmit={(e) => { e.preventDefault(); if (q.trim()) setExplain({ question: q.trim() }); }}>
            <Icon name="search" />
            <input className="input" maxLength={1000} value={q} onChange={(e) => setQ(e.target.value)} placeholder="Ask how something was done, e.g. “How were standard errors computed?”" />
            <button className="btn primary">Ask</button>
          </form>
          <div className="row wrap between">
            <div className="ev-counts">
              {(["stated", "supplement", "inferred", "missing"] as Evidence[]).map((e) => (
                <span key={e} className={`ev ev-${e}`} title={EVIDENCE[e].help}><Icon name={EVIDENCE[e].icon} size={12} stroke={2.2} />{counts[e] ?? 0} {EVIDENCE[e].short.toLowerCase()}</span>
              ))}
            </div>
            <a className="btn sm" href={`/api/papers/${state.project.id}/walkthrough/export`}><Icon name="download" size={14} />Export (.md)</a>
          </div>
          {wt.provider?.fallback_reason && <Callout tone="warn">{wt.provider.fallback_reason}</Callout>}
          {!!wt.provider?.unverified_quotes_downgraded && <Callout tone="info">{wt.provider.unverified_quotes_downgraded} model statement(s) cited passages that could not be found in the PDF; they are shown as inferences.</Callout>}
        </div>

        <section className="topic" ref={(el) => { refs.current.glance = el; }}>
          <div className="card card-pad">
            <div className="row between" style={{ marginBottom: 12 }}><h2>At a glance</h2><span className="small subtle">Built by {wt.provider?.name === "mock" || !wt.provider?.name ? "the offline assistant" : wt.provider.model} · v{wt.version}</span></div>
            <dl className="glance">
              {wt.at_a_glance.map((g) => (
                <div key={g.label} style={{ display: "contents" }}>
                  <dt>{g.label}</dt>
                  <dd>{g.text ? <><span className={g.evidence === "stated" ? "quote" : ""}>{g.text}</span> <EvidenceBadge ev={g.evidence} compact /></> : <span className="subtle">Not found in the paper <EvidenceBadge ev="missing" compact /></span>}</dd>
                </div>
              ))}
            </dl>
            <div className="divider" />
            <EvidenceLegend />
          </div>
        </section>

        {wt.topics.map((t) => (
          <section key={t.key} className="topic" ref={(el) => { refs.current[t.key] = el; }}>
            <div className="topic-head"><h2>{t.title}</h2>{t.key === "unclear" && t.items.length > 0 && <span className="badge bad">{t.items.length}</span>}</div>
            <div className="topic-desc">{t.description}</div>
            {t.items.length === 0 ? (
              <div className="item ev-rail-missing"><div className="item-text subtle">The paper does not appear to describe this.</div><div className="item-foot"><EvidenceBadge ev="missing" compact /></div></div>
            ) : t.items.map((it) => <ItemCard key={it.id} it={it} onExplain={(i) => setExplain({ item: i })} />)}
            {t.key === "unclear" && t.items.length > 0 && (
              <div className="small muted" style={{ marginTop: 8 }}>These gaps become decision points in the <button className="linklike" onClick={() => onGoTo("guide")}>replication guide</button> and in reproduction plans.</div>
            )}
          </section>
        ))}

        <section className="topic" ref={(el) => { refs.current.variables = el; }}>
          <div className="topic-head"><h2>Variables</h2></div>
          <div className="topic-desc">Variables named in the paper (as “Label (name)”) and in the codebook, with their apparent role and whether they exist in the attached data.</div>
          {wt.variables.length === 0 ? <div className="small muted">No variable names were detected.</div> : (
            <div className="table-wrap"><table className="table">
              <thead><tr><th>Name</th><th>Label</th><th>Role</th><th>In data</th><th>Evidence</th><th>Source</th></tr></thead>
              <tbody>{wt.variables.map((v) => (
                <tr key={v.name}>
                  <td className="mono">{v.name}</td>
                  <td>{v.label}{v.codebook && <div className="tiny subtle">Codebook: {v.codebook}</div>}</td>
                  <td>{v.role === "key" ? <span className="badge info" title="Named in the research question or hypotheses">Key variable</span> : v.role === "outcome" ? <span className="badge paper">Outcome</span> : v.role === "control" ? <span className="badge">Control</span> : <span className="subtle small">—</span>}</td>
                  <td>{v.in_data === null ? <span className="subtle small">no data</span> : v.in_data ? <span className="badge ok"><Icon name="check" size={12} />Yes</span> : <span className="badge bad">Not found</span>}</td>
                  <td><EvidenceBadge ev={v.evidence} compact /></td>
                  <td><div className="row wrap" style={{ gap: 4 }}><Sources sources={v.sources} max={2} /></div></td>
                </tr>))}</tbody>
            </table></div>
          )}
          <div className="footnote" style={{ marginTop: 6 }}>Roles are inferred by the system from the paper's wording; review them before reproducing.</div>
        </section>

        <div className="card card-pad row between wrap">
          <div><strong>Ready to plan a reproduction?</strong><div className="small muted">The guide turns this walkthrough into ordered steps; you can edit every step.</div></div>
          <div className="row wrap"><button className="btn" onClick={() => onGoTo("guide")}>Open replication guide</button><button className="btn paper" onClick={() => onGoTo("reproduce")}>Choose a result to reproduce</button></div>
        </div>
      </div>
      {explain && <ExplainDrawer projectId={state.project.id} target={explain} onClose={() => setExplain(null)} />}
    </div>
  );
}
