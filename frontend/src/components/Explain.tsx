import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { api } from "../api";
import { Icon } from "./Icon";
import { Drawer, ErrorBox, fmtNum, Spinner } from "./ui";

/** 7.2 Explain this number: where a number on a run came from (services/explain.py). */
export interface Excerpt { start: number; end: number; line: number; purpose: string; text: string }
export interface Explanation {
  ref: string; run_id: string; kind: string; tracked: boolean; uploaded: boolean;
  key?: string; label: string; value: unknown; description?: string;
  printed?: { table_id: string; title: string; note: string; row_index: number; row_label: string; column: string; value: unknown } | null;
  code?: Excerpt[];
  settings?: string[];
  second?: { status: string; first?: number | null; second?: number | null; how?: string; note?: string; code?: Excerpt | null };
  paper?: { label: string; reported: number; reported_raw?: string; status: string; reason: string; tolerance?: { label?: string; value: number };
    source?: { page?: number; label?: string }; difference: number | null; disputed?: boolean | null; verified?: boolean | null; origin?: string };
  steps?: { step: string; rows: number; line?: number | null; notes: string[] }[];
}

type Ctx = { open: (ref: string) => void };
export const ExplainContext = createContext<Ctx | null>(null);

/** A number that opens where it came from (plain text where there is nothing to explain, e.g. the authors' code). */
export function Explainable({ refKey, label, text, children }: { refKey: string; label: string; text: string; children: ReactNode }) {
  const ctx = useContext(ExplainContext);
  if (!ctx) return <>{children}</>;
  // The name starts with the number shown, so speech and voice control can find it by what is on screen.
  return (
    <button type="button" className="num-link" onClick={() => ctx.open(refKey)} aria-label={`${text}, ${label}: where it comes from`} title="Where this number comes from">
      {children}
    </button>
  );
}

function show(v: unknown): string {
  if (v === null || v === undefined) return "—";
  if (typeof v === "number") {
    const a = Math.abs(v);
    if (a !== 0 && (a < 1e-4 || a >= 1e9)) return v.toExponential(6);
    return Number.isInteger(v) ? v.toLocaleString() : Number(v.toPrecision(8)).toLocaleString(undefined, { maximumSignificantDigits: 8 });
  }
  return String(v);
}

function CodeExcerpt({ ex, onShow }: { ex: Excerpt; onShow: (ex: Excerpt) => void }) {
  const lines = ex.text.split("\n");
  return (
    <div className="stack tight">
      <div className="row between wrap small">
        <span><strong>{ex.purpose}</strong> <span className="subtle">· line{ex.start === ex.end ? ` ${ex.line}` : `s ${ex.start}–${ex.end}`}</span></span>
        <button type="button" className="btn xs" onClick={() => onShow(ex)}><Icon name="code" size={13} />Show in the Code tab</button>
      </div>
      <div className="code-view excerpt"><table><tbody>
        {lines.map((ln, i) => (
          <tr key={i} className={ex.start + i === ex.line ? "hl" : undefined}><td className="ln">{ex.start + i}</td><td className="src">{ln}</td></tr>
        ))}
      </tbody></table></div>
    </div>
  );
}

export function ExplainDrawer({ runId, refKey, onClose, onShowCode }: { runId: string; refKey: string; onClose: () => void; onShowCode: (ex: Excerpt) => void }) {
  const [ex, setEx] = useState<Explanation | null>(null);
  const [error, setError] = useState<Error | null>(null);
  useEffect(() => {
    let live = true;
    setEx(null);
    setError(null);
    api.get<Explanation>(`/api/runs/${runId}/explain?ref=${encodeURIComponent(refKey)}`).then((x) => live && setEx(x), (e: Error) => live && setError(e));
    return () => { live = false; };
  }, [runId, refKey]);
  const second = ex?.second;
  return (
    <Drawer title={ex ? ex.label : "Where this number comes from"} subtitle={ex ? <>Value <span className="mono">{show(ex.value)}</span>{ex.description ? ` · ${ex.description}` : ""}</> : undefined} onClose={onClose}>
      {error ? <ErrorBox error={error} /> : !ex ? <div className="row"><Spinner /> Loading…</div> : (
        <div className="stack loose explain">
          {!ex.tracked && (
            <div className="callout neutral"><Icon name="info" className="ic" /><div className="small">This run was made before the app recorded which line of the program produced each number. The Code tab shows the whole program.</div></div>
          )}
          {ex.printed && (
            <section className="stack tight" aria-label="Printed in">
              <h4>Printed in</h4>
              <div className="small">{ex.printed.title}: row <strong>{ex.printed.row_label}</strong>, column <strong>{ex.printed.column}</strong>, printed as <span className="mono">{show(ex.printed.value)}</span>.</div>
              {ex.printed.note && <div className="tiny subtle">{ex.printed.note}</div>}
            </section>
          )}
          {ex.paper && (
            <section className="stack tight" aria-label="Compared with the paper">
              <h4>Compared with the paper</h4>
              <div className="small">
                The paper prints <span className="mono">{ex.paper.reported_raw ?? fmtNum(ex.paper.reported, 4)}</span>{ex.paper.source?.page ? ` (${ex.paper.source.label ?? "the paper"}, p. ${ex.paper.source.page})` : ""}{ex.paper.origin === "entered" ? ", a value you entered" : ""}.
                {" "}{ex.paper.status === "match" ? <span className="badge ok">Match</span> : ex.paper.status === "mismatch" ? <span className="badge bad">Mismatch</span> : ex.paper.disputed ? <span className="badge bad">Computations differ</span> : <span className="badge">Not checked</span>}
                {ex.paper.tolerance?.label && <span className="subtle"> · tolerance: {ex.paper.tolerance.label}</span>}
              </div>
              {ex.paper.reason && <div className="tiny subtle">{ex.paper.reason}</div>}
            </section>
          )}
          {!!ex.code?.length && (
            <section className="stack" aria-label="How it was computed">
              <h4>How it was computed</h4>
              {ex.code.map((c, i) => <CodeExcerpt key={i} ex={c} onShow={onShowCode} />)}
              {!!ex.settings?.length && <ul className="clean small muted">{ex.settings.map((s, i) => <li key={i}>{s}</li>)}</ul>}
            </section>
          )}
          {second && (
            <section className="stack tight" aria-label="Computed a second way">
              <h4>Computed a second way</h4>
              {second.status === "skipped" ? <div className="small muted">{second.note}</div> : (
                <>
                  <div className="small">
                    <span className="mono">{show(second.second)}</span>{" "}
                    {second.status === "agree" ? <span className="badge ok"><Icon name="check" size={12} stroke={2.6} />Agrees</span> : second.status === "differ" ? <span className="badge bad">Differs</span> : <span className="badge">Not paired</span>}
                    {second.how && <span className="subtle"> · {second.how}</span>}
                  </div>
                  {second.note && <div className="tiny subtle">{second.note}</div>}
                  {second.code && <CodeExcerpt ex={second.code} onShow={onShowCode} />}
                </>
              )}
            </section>
          )}
          {!!ex.steps?.length && (
            <section className="stack tight" aria-label="Rows and decisions before it">
              <h4>Rows and decisions before it</h4>
              <div className="table-wrap"><table className="table compact">
                <thead><tr><th>Step</th><th className="num">Rows after</th><th>Decision and evidence</th></tr></thead>
                <tbody>{ex.steps.map((s, i) => (
                  <tr key={i}><td>{s.step}</td><td className="num">{s.rows.toLocaleString()}</td><td className="small muted">{s.notes.length ? s.notes.map((n, j) => <div key={j}>{n}</div>) : "—"}</td></tr>
                ))}</tbody>
              </table></div>
            </section>
          )}
          <p className="footnote">{ex.tracked ? "Taken from the run record: the program noted which of its lines produced each output as it ran. Nothing here is recomputed." : "Taken from the run record. Nothing here is recomputed."}</p>
        </div>
      )}
    </Drawer>
  );
}
