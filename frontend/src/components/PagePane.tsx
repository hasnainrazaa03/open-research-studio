import { useEffect, useMemo, useRef, useState } from "react";
import { api, fileUrl } from "../api";
import { Icon } from "./Icon";
import { ErrorBox, Loading } from "./ui";

export interface PageFocus { row: string; raw: string; label: string }

const esc = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const squash = (s: string) => s.toLowerCase().replace(/[‘’]/g, "'").replace(/[–—−]/g, "-").replace(/\s+/g, " ").trim();

/** Where a printed number sits in a line: tolerant of stars, brackets and minus-sign variants. */
function findToken(line: string, raw: string): [number, number] | null {
  const base = raw.trim();
  const variants = [base, base.replace(/[*†‡]+$/, ""), base.replace(/^[([]|[)\]]$/g, "").replace(/[*†‡]+$/, "")]
    .filter((v, i, a) => v && a.indexOf(v) === i);
  for (const v of variants) {
    const pat = esc(v).replace(/^-/, "[-−–]");
    const m = new RegExp(`(?<![\\d.])${pat}(?![\\d])`).exec(line);
    if (m) return [m.index, m.index + m[0].length];
  }
  return null;
}

/**
 * The paper's page text, line by line as extracted (table rows stay on their own lines), with the result's
 * caption marked and the currently selected reported value highlighted where it is printed.
 */
export function PagePane({ projectId, page: initialPage, anchor, focus }: {
  projectId: string; page: number; anchor: string; focus: PageFocus | null;
}) {
  const [page, setPage] = useState(initialPage);
  const [res, setRes] = useState<{ text?: string; n?: number; fileId?: string; error?: Error }>({});
  const markRef = useRef<HTMLElement | null>(null);
  const boxRef = useRef<HTMLDivElement | null>(null);
  // Scroll only inside the pane, so selecting a value never moves the page under the user's cursor.
  const scrollPane = (el: HTMLElement | null | undefined, where: "center" | "top") => {
    const box = boxRef.current;
    if (!box || !el) return;
    const top = el.offsetTop; // the pane is position: relative, so this is relative to it
    // Centre within the part of the pane that is on screen (the pane can extend below the fold).
    const r = box.getBoundingClientRect();
    const visible = Math.max(120, Math.min(box.clientHeight, window.innerHeight - Math.max(r.top, 0)));
    box.scrollTo({ top: where === "center" ? top - visible / 2 + el.offsetHeight : top - 8 });
  };
  useEffect(() => setPage(initialPage), [initialPage]);
  useEffect(() => {
    let alive = true;
    setRes({});
    api.get<{ text: string; n_pages: number; file_id: string }>(`/api/papers/${projectId}/pages/${page}`)
      .then((r) => alive && setRes({ text: r.text, n: r.n_pages, fileId: r.file_id }))
      .catch((e) => alive && setRes({ error: e }));
    return () => { alive = false; };
  }, [projectId, page]);

  const lines = useMemo(() => (res.text ?? "").split("\n"), [res.text]);
  const captionIdx = useMemo(() => {
    // Prefer a caption-style line ("Table 2." / "Table 2:") over body text that starts with the same words.
    const a = squash(anchor);
    const caption = lines.findIndex((l) => new RegExp(`^${esc(a)}\\s*[.:—-]`).test(squash(l)));
    return caption >= 0 ? caption : lines.findIndex((l) => squash(l).startsWith(a));
  }, [lines, anchor]);
  // Locate the selected value: the row's line after the caption, then the number on it or the next two lines
  // (standard errors are usually printed on the line below the coefficient).
  const hit = useMemo((): { line: number; span: [number, number] } | null => {
    if (!focus || page !== initialPage || !lines.length) return null;
    const start = Math.max(0, captionIdx);
    const rowKey = squash(focus.row).slice(0, 28);
    const rowIdx = rowKey ? lines.findIndex((l, i) => i >= start && squash(l).includes(rowKey)) : -1;
    const tryLines = rowIdx >= 0 ? [rowIdx, rowIdx + 1, rowIdx + 2] : [];
    for (const i of tryLines) {
      const sp = i < lines.length ? findToken(lines[i], focus.raw) : null;
      if (sp) return { line: i, span: sp };
    }
    for (let i = start; i < lines.length; i++) {
      const sp = findToken(lines[i], focus.raw);
      if (sp) return { line: i, span: sp };
    }
    return null;
  }, [focus, lines, captionIdx, page, initialPage]);

  useEffect(() => {
    if (hit) scrollPane(markRef.current?.parentElement, "center");
    else if (captionIdx >= 0) scrollPane(document.getElementById(`pp-line-${captionIdx}`), "top");
  }, [captionIdx, hit, res.text]);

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
      {focus && page === initialPage && (
        <div className={`page-pane-focus${hit ? "" : " missing"}`} role="status">
          {hit ? <>Highlighted: <strong>{focus.raw}</strong> for {focus.label}</> : <><Icon name="alert" size={13} /> “{focus.raw}” was not found on this page. Check the value in the PDF.</>}
        </div>
      )}
      <ErrorBox error={res.error} />
      {!res.text && !res.error && <Loading label="Loading the page…" />}
      {res.text && (
        <div className="page-pane-text" ref={boxRef}>
          {lines.map((l, i) => (
            <div key={i} id={`pp-line-${i}`} className={`pp-line${i === captionIdx && page === initialPage ? " caption" : ""}${hit?.line === i ? " active" : ""}`}>
              {hit?.line === i ? <>{l.slice(0, hit.span[0])}<mark ref={markRef}>{l.slice(hit.span[0], hit.span[1])}</mark>{l.slice(hit.span[1])}</> : l || " "}
            </div>
          ))}
        </div>
      )}
    </aside>
  );
}
