import { createContext, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api, fileUrl } from "../api";
import type { Evidence, Source } from "../types";
import { CodeView } from "./CodeView";
import { Icon } from "./Icon";
import { Drawer, ErrorBox, Loading } from "./ui";

const LEGEND: Record<string, string> = {
  stated: "Quoted from the paper, with page and passage",
  supplement: "Found in an uploaded codebook, data or code file",
  inferred: "The system's interpretation or choice — review it",
  missing: "Not provided, or left ambiguous, by the paper",
};

export const EVIDENCE: Record<Evidence, { label: string; short: string; icon: string; help: string }> = {
  stated: { label: "Stated in the paper", short: "Stated", icon: "quote", help: "Quoted directly from the paper; the source link shows the page and passage." },
  supplement: { label: "From supplementary materials or code", short: "Supplement / code", icon: "clip", help: "Found in an uploaded codebook, data or code file; the source link shows the file and line." },
  inferred: { label: "Inferred by the system", short: "Inferred", icon: "spark", help: "An interpretation or choice made by the system. Review it; the listed passages are the evidence it is based on." },
  missing: { label: "Missing or unclear", short: "Missing / unclear", icon: "help", help: "The paper does not provide this, or leaves it ambiguous." },
  background: { label: "General background", short: "Background", icon: "book", help: "General method knowledge — not a claim about this paper." },
  user: { label: "Written by you", short: "Your edit", icon: "user", help: "Added or edited by you." },
};

export function EvidenceBadge({ ev, compact = false }: { ev: Evidence | string; compact?: boolean }) {
  const e = EVIDENCE[(ev as Evidence)] ?? EVIDENCE.inferred;
  return (
    <span className={`ev ev-${ev}`} title={`${e.label}. ${e.help}`}>
      <Icon name={e.icon} size={12} stroke={2.2} />
      {compact ? e.short : e.label}
    </span>
  );
}

export function EvidenceLegend() {
  return (
    <div className="legend-row">
      {(["stated", "supplement", "inferred", "missing"] as Evidence[]).map((k) => (
        <span key={k} className="row small" style={{ gap: 6 }}><EvidenceBadge ev={k} compact /><span className="subtle">{LEGEND[k]}</span></span>
      ))}
    </div>
  );
}

// ---------- Source viewer (drawer showing the cited page or code line) ----------

interface SourceCtx { open: (s: Source) => void; projectId?: string }
const Ctx = createContext<SourceCtx>({ open: () => undefined });
export const useSources = () => useContext(Ctx);

export function SourceProvider({ projectId, children }: { projectId?: string; children: ReactNode }) {
  const [src, setSrc] = useState<Source | null>(null);
  const value = useMemo(() => ({ open: setSrc, projectId }), [projectId]);
  return (
    <Ctx.Provider value={value}>
      {children}
      {src && <SourceDrawer source={src} projectId={projectId} onClose={() => setSrc(null)} />}
    </Ctx.Provider>
  );
}

function norm(s: string) {
  return s.replace(/[‘’]/g, "'").replace(/[“”]/g, '"').replace(/[–—]/g, "-");
}

/** Re-flow extracted PDF lines into paragraphs (headings, captions and sentence ends start new blocks). */
function reflow(text: string): string {
  const lines = text.split("\n").map((l) => l.trim()).filter(Boolean);
  const maxLen = Math.max(...lines.map((l) => l.length), 1);
  const heading = /^(\d+(\.\d+)*\.?\s+[A-Z]|Table\s+\d|Figure\s+\d|Fig\.\s*\d|Abstract$|References$|Note[s]?:)/;
  let out = "";
  lines.forEach((ln, i) => {
    if (i === 0) { out = ln; return; }
    const prev = lines[i - 1];
    const breakPara = heading.test(ln) || heading.test(prev) || (/[.:?!]["')]?$/.test(prev) && prev.length < maxLen * 0.8);
    if (breakPara) out += "\n\n" + ln;
    else if (/-$/.test(out) && /^[a-z]/.test(ln)) out = out.slice(0, -1) + ln;
    else out += " " + ln;
  });
  return out;
}

/** Find the quote in the page text, tolerant of line breaks/hyphenation. Returns [start,end] or null. */
function locate(text: string, quote: string): [number, number] | null {
  const words = norm(quote).split(/\s+/).filter(Boolean).map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  if (words.length < 3) return null;
  const tryN = (n: number) => {
    const re = new RegExp(words.slice(0, n).join("[\\s\\-]+"), "i");
    return re.exec(norm(text));
  };
  const full = new RegExp(words.join("[\\s\\-]+"), "i").exec(norm(text));
  if (full) return [full.index, full.index + full[0].length];
  const head = tryN(Math.min(8, words.length));
  return head ? [head.index, head.index + head[0].length] : null;
}

function SourceDrawer({ source, projectId, onClose }: { source: Source; projectId?: string; onClose: () => void }) {
  const [state, setState] = useState<{ text?: string; nPages?: number; error?: Error; fileId?: string }>({});
  const [page, setPage] = useState(source.page ?? 1);
  const markRef = useRef<HTMLElement>(null);
  const isCode = source.kind === "code" || source.kind === "supplement";

  useEffect(() => {
    let alive = true;
    setState({});
    const p = isCode
      ? api.get<{ text: string }>(`/api/files/${source.file_id}/text`).then((r) => ({ text: r.text }))
      : api.get<{ text: string; n_pages: number; file_id: string }>(`/api/papers/${projectId}/pages/${page}`)
        .then((r) => ({ text: r.text, nPages: r.n_pages, fileId: r.file_id }));
    p.then((r) => alive && setState(isCode ? r : { ...r, text: reflow(r.text) })).catch((e) => alive && setState({ error: e }));
    return () => { alive = false; };
  }, [source, page, projectId, isCode]);

  useEffect(() => { markRef.current?.scrollIntoView({ block: "center" }); }, [state.text]);

  const span = state.text && source.quote && page === source.page ? locate(state.text, source.quote) : null;
  const title = isCode
    ? <>{source.file_name}{source.line ? <span className="subtle"> · line {source.line}</span> : null}</>
    : <>Page {page}{state.nPages ? <span className="subtle"> of {state.nPages}</span> : null}</>;

  return (
    <Drawer
      title={title}
      subtitle={isCode ? "Supplementary file (read-only view; never executed here)" : source.section || source.file_name}
      onClose={onClose}
      actions={!isCode && (state.fileId || source.file_id) ? (
        <a className="btn sm" href={fileUrl((state.fileId || source.file_id)!, page)} target="_blank" rel="noreferrer">
          <Icon name="external" size={14} />Open PDF at p. {page}
        </a>
      ) : undefined}
    >
      {source.quote && (
        <div className="panel-sunken" style={{ marginBottom: 14 }}>
          <div className="kicker" style={{ marginBottom: 4 }}>Cited passage</div>
          <div className={isCode ? "mono small" : "quote"}>{isCode ? source.quote : `“${source.quote}”`}</div>
          {!isCode && state.text && page === source.page && !span && (
            <div className="small" style={{ marginTop: 6, color: "var(--warn)" }}>
              <Icon name="alert" size={13} /> The exact passage could not be highlighted on this page (it may span a page break).
            </div>
          )}
        </div>
      )}
      <ErrorBox error={state.error} />
      {!state.text && !state.error && <Loading label="Loading source…" />}
      {state.text && isCode && <CodeView code={state.text} highlightLine={source.line} />}
      {state.text && !isCode && (
        <>
          <div className="page-text">
            {span ? (
              <>
                {state.text.slice(0, span[0])}
                <mark className="hl" ref={markRef as React.RefObject<HTMLElement>}>{state.text.slice(span[0], span[1])}</mark>
                {state.text.slice(span[1])}
              </>
            ) : state.text}
          </div>
          <div className="row between" style={{ marginTop: 16 }}>
            <button className="btn sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>← Previous page</button>
            <span className="small subtle">Extracted text; layout may differ from the PDF.</span>
            <button className="btn sm" disabled={!!state.nPages && page >= state.nPages} onClick={() => setPage(page + 1)}>Next page →</button>
          </div>
        </>
      )}
    </Drawer>
  );
}

export function SourceChip({ source }: { source: Source }) {
  const { open } = useSources();
  const loc = source.page ? `p. ${source.page}` : source.line ? `${source.file_name} : ${source.line}` : source.file_name;
  const sec = source.page && source.section ? source.section.replace(/^\d+(\.\d+)*\s+/, "") : "";
  return (
    <button className="source-chip" onClick={() => open(source)} title={source.quote ? `“${source.quote}”` : "Open source"}>
      <Icon name={source.page ? "paper" : "code"} size={12} />
      <span className="loc">{loc}</span>
      {sec && <span className="sec">· {sec}</span>}
    </button>
  );
}

export function Sources({ sources, max = 3 }: { sources: Source[] | undefined; max?: number }) {
  if (!sources?.length) return null;
  return (
    <>
      {sources.slice(0, max).map((s, i) => <SourceChip key={i} source={s} />)}
      {sources.length > max && <span className="tiny subtle">+{sources.length - max} more</span>}
    </>
  );
}
