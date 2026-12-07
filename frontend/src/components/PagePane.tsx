import { useEffect, useMemo, useRef, useState } from "react";
import { api, fileUrl } from "../api";
import { Icon } from "./Icon";
import { ErrorBox, Loading } from "./ui";

/** The reported value to find on the page. */
export interface PageFocus {
  label: string;
  /** The row label as printed in the table. */
  row: string;
  /** The value as printed in the PDF (e.g. "0.060**", "(0.027)", "1,500"). */
  printed: string;
  /** The value in the plan (may have been edited). */
  value: number | null;
  /** 0-based printed column, when known. */
  col?: number;
  /** Standard errors are printed on the line below their coefficient. */
  se?: boolean;
  /** Added or typed by the user: it has no printed source to find. */
  entered?: boolean;
}

type Span = [number, number];
export type Located =
  | { status: "found"; line: number; span: Span; printed: string; differs: boolean }
  | { status: "value_only"; line: number; span: Span; printed: string; differs: boolean }
  | { status: "ambiguous" | "not_found" | "no_source" };

const squash = (s: string) => s.toLowerCase().replace(/[‘’]/g, "'").replace(/[–—−]/g, "-").replace(/\s+/g, " ").trim();
const NUM = /[-−–]?\(?\d[\d,]*(?:\.\d+)?\)?[*†‡]*/g;
const toNumber = (t: string) => {
  const v = Number(t.replace(/[*†‡()\s,]/g, "").replace(/[−–]/g, "-"));
  return t.trim() && Number.isFinite(v) ? v : null;
};
const same = (a: number | null, b: number | null) => a !== null && b !== null && Math.abs(a - b) < 1e-9;

function tokens(line: string, from = 0): { text: string; start: number; end: number }[] {
  const out = [];
  for (const m of line.slice(from).matchAll(NUM)) out.push({ text: m[0], start: from + m.index!, end: from + m.index! + m[0].length });
  return out;
}

/** Find where a reported value is printed: on its row's line, in its column. Never guesses between equal copies. */
export function locateValue(lines: string[], anchor: string, f: PageFocus): Located {
  if (f.entered) return { status: "no_source" };
  const target = toNumber(f.printed);
  const capIdx = Math.max(0, lines.findIndex((l) => squash(l).startsWith(squash(anchor))));
  const rowKey = squash(f.row).slice(0, 40);
  const rowIdx = rowKey ? lines.findIndex((l, i) => i >= capIdx && squash(l).includes(rowKey)) : -1;
  if (rowIdx >= 0) {
    for (const i of f.se ? [rowIdx + 1, rowIdx + 2, rowIdx] : [rowIdx, rowIdx + 1]) {
      if (i >= lines.length) continue;
      // On the row's own line, skip the label so numbers inside it (e.g. "Age 25–64") are not counted as cells.
      let from = 0;
      if (i === rowIdx) {
        const at = squash(lines[i]).indexOf(rowKey);
        from = at >= 0 ? Math.min(lines[i].length, at + f.row.trim().length) : 0;
      }
      const toks = tokens(lines[i], from);
      const bracketed = toks.filter((t) => t.text.includes("("));
      const pool = f.se && i !== rowIdx && bracketed.length ? bracketed : toks;
      const pick = (t: { text: string; start: number; end: number }): Located =>
        ({ status: "found", line: i, span: [t.start, t.end], printed: t.text, differs: !same(toNumber(t.text), f.value) });
      if (f.col !== undefined && pool.length > f.col && same(toNumber(pool[f.col].text), target)) return pick(pool[f.col]);
      const matches = pool.filter((t) => same(toNumber(t.text), target));
      if (matches.length === 1) return pick(matches[0]);
      if (matches.length > 1) return { status: "ambiguous" };
    }
  }
  // Row label not found: accept the value only if it is printed exactly once in the table region.
  const region: { line: number; t: { text: string; start: number; end: number } }[] = [];
  for (let i = capIdx; i < Math.min(lines.length, capIdx + 60); i++) {
    for (const t of tokens(lines[i])) if (same(toNumber(t.text), target)) region.push({ line: i, t });
  }
  if (region.length === 1) {
    const { line, t } = region[0];
    return { status: "value_only", line, span: [t.start, t.end], printed: t.text, differs: !same(toNumber(t.text), f.value) };
  }
  return { status: region.length > 1 ? "ambiguous" : "not_found" };
}

export function locatedMessage(r: Located, f: PageFocus): { tone: "ok" | "warn"; text: string } {
  switch (r.status) {
    case "found":
    case "value_only":
      if (r.differs) return { tone: "warn", text: `The page prints ${r.printed}; the plan has ${f.value ?? "no value"}. Check which is right.` };
      return r.status === "found"
        ? { tone: "ok", text: `Printed as ${r.printed} on the “${f.row}” row.` }
        : { tone: "warn", text: `The “${f.row}” row was not found; ${r.printed} appears once in the table. Check it is the right cell.` };
    case "ambiguous": return { tone: "warn", text: `${f.printed} is printed in more than one place and its row could not be pinned down. Check the PDF.` };
    case "no_source": return { tone: "warn", text: "Entered by you: there is no printed source to highlight." };
    default: return { tone: "warn", text: `${f.printed} was not found on this page. Check the value in the PDF.` };
  }
}

export function usePageText(projectId: string, page: number) {
  const [res, setRes] = useState<{ text?: string; n?: number; fileId?: string; error?: Error }>({});
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let alive = true;
    setRes({});
    api.get<{ text: string; n_pages: number; file_id: string }>(`/api/papers/${projectId}/pages/${page}`)
      .then((r) => alive && setRes({ text: r.text, n: r.n_pages, fileId: r.file_id }))
      .catch((e) => alive && setRes({ error: e }));
    return () => { alive = false; };
  }, [projectId, page, attempt]);
  return { ...res, retry: () => setAttempt((x) => x + 1) };
}

/**
 * The paper's page text, line by line as extracted (table rows stay on their own lines), with the result's
 * caption marked and the selected reported value highlighted where it is printed.
 */
export function PagePane({ projectId, page: targetPage, anchor, focus, onLocate }: {
  projectId: string; page: number; anchor: string; focus: PageFocus | null; onLocate?: (r: { located: Located; line: string } | null) => void;
}) {
  const [page, setPage] = useState(targetPage);
  const res = usePageText(projectId, page);
  const markRef = useRef<HTMLElement | null>(null);
  const boxRef = useRef<HTMLDivElement | null>(null);
  // Selecting a value always brings the result's own page back.
  useEffect(() => setPage(targetPage), [targetPage, focus]);

  const lines = useMemo(() => (res.text ?? "").split("\n"), [res.text]);
  const captionIdx = useMemo(() => {
    const a = squash(anchor);
    const esc = a.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const caption = lines.findIndex((l) => new RegExp(`^${esc}\\s*[.:—-]`).test(squash(l)));
    return caption >= 0 ? caption : lines.findIndex((l) => squash(l).startsWith(a));
  }, [lines, anchor]);
  const onTarget = page === targetPage && !!res.text;
  const hit = useMemo(() => (focus && onTarget ? locateValue(lines, anchor, focus) : null), [focus, onTarget, lines, anchor]);
  useEffect(() => { onLocate?.(hit ? { located: hit, line: "line" in hit ? lines[hit.line] : "" } : null); }, [hit, lines, onLocate]);

  // Scroll only inside the pane, so selecting a value never moves the page under the user's cursor.
  useEffect(() => {
    const box = boxRef.current;
    const el = hit && "line" in hit ? markRef.current?.parentElement : captionIdx >= 0 ? document.getElementById(`pp-line-${captionIdx}`) : null;
    if (!box || !el) return;
    const r = box.getBoundingClientRect();
    const visible = Math.max(120, Math.min(box.clientHeight, window.innerHeight - Math.max(r.top, 0)));
    box.scrollTo({ top: hit && "line" in hit ? el.offsetTop - visible / 2 + el.offsetHeight : el.offsetTop - 8 });
  }, [captionIdx, hit, res.text]);

  const msg = hit && focus ? locatedMessage(hit, focus) : null;
  return (
    <aside className="page-pane" aria-label={`Paper, page ${page}`}>
      <div className="page-pane-head">
        <div className="grow">
          <strong>Page {page}</strong>{res.n ? <span className="subtle"> of {res.n}</span> : null}
          <div className="tiny subtle">Text as extracted from the PDF. Check the PDF itself if a number looks garbled.</div>
        </div>
        <div className="row" style={{ gap: 4 }}>
          <button className="icon-btn" disabled={page <= 1} onClick={() => setPage(page - 1)} aria-label="Previous page"><Icon name="chevleft" size={14} /></button>
          <button className="icon-btn" disabled={!!res.n && page >= res.n} onClick={() => setPage(page + 1)} aria-label="Next page"><Icon name="chevron" size={14} /></button>
          {res.fileId && <a className="btn xs" href={fileUrl(res.fileId, page)} target="_blank" rel="noreferrer"><Icon name="external" size={12} />PDF</a>}
        </div>
      </div>
      {focus && msg && <div className={`page-pane-focus ${msg.tone}`} role="status">{msg.tone === "warn" && <Icon name="alert" size={13} />} {msg.text}</div>}
      {focus && page !== targetPage && <div className="page-pane-focus warn" role="status">This value is on page {targetPage}.</div>}
      {res.error && <div style={{ padding: 10 }}><ErrorBox error={res.error} onRetry={res.retry} title="The page text could not be loaded." /></div>}
      {!res.text && !res.error && <Loading label="Loading the page…" />}
      {res.text && (
        <div className="page-pane-text" ref={boxRef}>
          {lines.map((l, i) => {
            const span = hit && "span" in hit && hit.line === i && page === targetPage ? hit.span : null;
            return (
              <div key={i} id={`pp-line-${i}`} className={`pp-line${i === captionIdx && page === targetPage ? " caption" : ""}${span ? " active" : ""}`}>
                {span ? <>{l.slice(0, span[0])}<mark ref={markRef}>{l.slice(span[0], span[1])}</mark>{l.slice(span[1])}</> : l || " "}
              </div>
            );
          })}
        </div>
      )}
    </aside>
  );
}
