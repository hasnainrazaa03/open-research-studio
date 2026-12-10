import { useState } from "react";
import { fmtNum } from "./ui";

/** Generic table for result tables and raw data previews. Values are rendered as text (never HTML). */
export function DataTable({ columns, rows, maxHeight = 420, pageSize = 0, compact = false, rowLabel, onExplain, explainable }: {
  columns: string[]; rows: unknown[][]; maxHeight?: number; pageSize?: number; compact?: boolean; rowLabel?: string;
  /** Numbers become buttons that open where they came from (row index in ``rows``, column name). */
  onExplain?: (row: number, column: string) => void;
  /** Which columns' numbers can be explained (default: all). */
  explainable?: (column: string) => boolean;
}) {
  // A row's name for screen readers: its leading text cells ("(2) · broadband").
  const rowName = (r: unknown[]) => r.slice(0, 3).filter((x) => typeof x === "string").slice(0, 2).join(" · ") || String(r[0] ?? "");
  const [page, setPage] = useState(0);
  const numeric = columns.map((_, j) => rows.some((r) => typeof r[j] === "number") && rows.every((r) => r[j] === null || r[j] === undefined || typeof r[j] === "number"));
  const shown = pageSize ? rows.slice(page * pageSize, (page + 1) * pageSize) : rows;
  const pages = pageSize ? Math.ceil(rows.length / pageSize) : 1;
  return (
    <div>
      <div className="table-wrap" style={{ maxHeight }}>
        <table className={`table${compact ? " compact" : ""}`}>
          <thead>
            <tr>{columns.map((c, j) => <th key={j} className={numeric[j] ? "num" : undefined}>{c}</th>)}</tr>
          </thead>
          <tbody>
            {shown.map((r, i) => (
              <tr key={i}>
                {columns.map((_, j) => {
                  const v = r[j];
                  const isNull = v === null || v === undefined || (typeof v === "number" && !Number.isFinite(v));
                  return (
                    <td key={j} className={numeric[j] ? "num" : undefined}>
                      {isNull ? <span className="null">missing</span> : typeof v === "number"
                        ? (onExplain && (!explainable || explainable(columns[j])) ? <button type="button" className="num-link" title="Where this number comes from"
                            aria-label={`${fmtNum(v, 4)}, ${rowName(r)}, ${columns[j]}: where it comes from`}
                            onClick={() => onExplain(page * pageSize + i, columns[j])}>{fmtNum(v, 4)}</button> : fmtNum(v, 4))
                        : String(v)}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {pageSize > 0 && pages > 1 && (
        <div className="row between small" style={{ marginTop: 8 }}>
          <span className="subtle">{rowLabel ?? "Rows"} {page * pageSize + 1}–{Math.min(rows.length, (page + 1) * pageSize)} of {rows.length}</span>
          <div className="row">
            <button className="btn xs" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button>
            <button className="btn xs" disabled={page >= pages - 1} onClick={() => setPage(page + 1)}>Next</button>
          </div>
        </div>
      )}
    </div>
  );
}
