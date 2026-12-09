import { Fragment, useEffect, useState } from "react";
import { useLocation } from "react-router-dom";
import { api } from "../../api";
import { Chart, Sparkbars } from "../../components/charts/Charts";
import { DataTable } from "../../components/DataTable";
import { Icon } from "../../components/Icon";
import { Callout, Drawer, ErrorBox, fmtNum, Spinner } from "../../components/ui";
import { useAsyncAction } from "../../hooks";
import type { ColumnProfile, Profile, RepairItem, RepairState } from "../../types";

/** Lets the user correct a column's inferred type. Corrections apply to new questions and draft plans. */
export interface TypeEditing { projectId: string; kinds: Record<string, string>; onChanged: () => Promise<void> }

function TypeField({ col, editing }: { col: ColumnProfile; editing: TypeEditing }) {
  const act = useAsyncAction();
  const set = (kind: string | null) => act.run(async () => {
    await api.put(`/api/datasets/${editing.projectId}/column-types`, { column: col.name, kind });
    await editing.onChanged();
  });
  const inferred = col.kind_inferred ?? col.kind;
  return (
    <div className="type-field stack tight">
      <div className="row wrap" style={{ gap: 10 }}>
        <label className="label" htmlFor="col-kind" style={{ margin: 0 }}>Type</label>
        <select id="col-kind" className="select" style={{ width: 240 }} value={col.kind} disabled={act.busy}
          onChange={(e) => void set(e.target.value === inferred ? null : e.target.value)}>
          {Object.entries(editing.kinds).map(([k, label]) => (
            <option key={k} value={k} disabled={k === "binary" && col.n_unique > 2}>{label}{k === inferred ? " (inferred)" : ""}</option>
          ))}
        </select>
        {act.busy && <Spinner />}
        {col.kind_source === "user" && !act.busy && (
          <>
            <span className="badge user-set" title={col.kind_note}><Icon name="edit" size={11} />{col.kind_note ? "Set by the app" : "Corrected by you"}</span>
            <button className="btn xs ghost" onClick={() => void set(null)}>Reset to inferred ({KIND_HELP[inferred]?.toLowerCase() ?? inferred})</button>
          </>
        )}
      </div>
      <div className="tiny subtle">Changing the type affects new questions and draft plans. Approved plans keep the types they were approved with.{col.kind === "numeric" && col.kind_source === "user" ? " Values that cannot be read as numbers become missing." : ""}</div>
      <ErrorBox error={act.error} />
    </div>
  );
}

const KIND_HELP: Record<string, string> = {
  numeric: "Numbers", binary: "Two values (yes/no, 0/1)", categorical: "Categories", identifier: "Identifier (unique codes)",
  datetime: "Dates", year: "Year", text: "Free text", empty: "Empty",
};
const ROW_KEY = "\u27e8row\u27e9";
/** Make leading/trailing spaces visible, so 'Rural ' can be told apart from 'Rural'. */
const visible = (v: unknown) => (typeof v === "string" && /^\s|\s$/.test(v) ? v.replace(/^\s+|\s+$/g, (m) => "␠".repeat(m.length)) : v);
const ROLE_LABEL: Record<string, string> = { identifier: "ID", time: "Time", group: "Grouping", possible_target: "Possible outcome" };

function ColumnDrawer({ col, onClose, editing }: { col: ColumnProfile; onClose: () => void; editing?: TypeEditing }) {
  const st = col.stats;
  const cats = col.categories;
  return (
    <Drawer title={<span className="mono">{col.name}</span>} subtitle={`${KIND_HELP[col.kind] ?? col.kind} · stored as ${col.dtype}`} onClose={onClose}>
      <div className="stack loose">
        {editing && <TypeField col={col} editing={editing} />}
        <div className="grid-3">
          <div className="metric"><div className="k">Missing</div><div className="v">{col.pct_missing}%</div><div className="d">{col.n_missing.toLocaleString()} rows{col.n_coded_missing ? <><br />+{col.n_coded_missing.toLocaleString()} coded as {st?.codes_excluded?.map((v) => Number.isInteger(v) ? v : v).join(", ")}</> : null}</div></div>
          <div className="metric"><div className="k">Distinct values</div><div className="v">{col.n_unique.toLocaleString()}</div></div>
          <div className="metric"><div className="k">Inferred role</div><div className="v" style={{ fontSize: 15 }}>{col.roles.map((r) => ROLE_LABEL[r] ?? r).join(", ") || "—"}</div></div>
        </div>
        {col.notes?.numbers_stored_as_text ? <Callout tone="warn">Numbers are stored as text here (e.g. with thousands separators). Analyses convert them; values that cannot be converted become missing.</Callout> : null}
        {!!st?.sentinel_values?.length && <Callout tone="bad" title="Possible missing-data codes">{st.sentinel_values.map((s) => `${s.value} appears ${s.count} times`).join("; ")}. Check the codebook; analysis plans treat these as missing by default.</Callout>}
        {st && (
          <>
            {!!st.codes_excluded?.length && <div className="small muted">Statistics and the chart below leave out the {col.n_coded_missing?.toLocaleString()} values coded as {st.codes_excluded.join(", ")}.</div>}
            <Chart spec={{ type: "histogram", id: "h", title: `Distribution of ${col.name}`, x_label: col.name, y_label: "Rows", x_plain: col.kind === "year",
              note: st.histogram.clipped_to_percentiles ? "Range clipped to the 0.5–99.5th percentiles; extreme values are counted in the edge bins" : undefined,
              data: st.histogram.counts.map((c, i) => ({ x0: st.histogram.edges[i], x1: st.histogram.edges[i + 1], count: c })) }} />
            <div className="table-wrap"><table className="table compact"><tbody>
              {([["Mean", st.mean], ["Std. deviation", st.std], ["Minimum", st.min], ["5th percentile", st.p5], ["25th percentile", st.q1], ["Median", st.median], ["75th percentile", st.q3], ["95th percentile", st.p95], ["Maximum", st.max], ["Skewness", st.skew], ["Zeros", st.n_zero], ["Negative values", st.n_negative]] as [string, number | null][]).map(([k, v]) =>
                <tr key={k}><td>{k}</td><td className="num">{col.kind === "year" && typeof v === "number" && !["Zeros", "Negative values", "Std. deviation", "Skewness"].includes(k) ? String(Number(v.toFixed(1))) : fmtNum(v, 4)}</td></tr>)}
            </tbody></table></div>
            <div className="small muted"><strong>Extreme values</strong> ({st.outliers.rule}): {st.outliers.count.toLocaleString()}{st.outliers.examples.length ? ` — e.g. ${st.outliers.examples.slice(0, 6).map((x) => fmtNum(x)).join(", ")}` : ""}</div>
          </>
        )}
        {cats && (
          <>
            <Chart spec={{ type: "bar", id: "c", title: `Most common values of ${col.name}`, x_label: col.name, y_label: "Rows", data: cats.top_values.map((t) => ({ group: t.value, value: t.count })) }} />
            <div className="small muted">{cats.n_categories} categories{cats.other_count ? `; ${cats.other_count.toLocaleString()} rows in other categories` : ""}{cats.rare_categories ? `; ${cats.rare_categories} categories with fewer than 5 rows` : ""}.</div>
            {!!cats.inconsistent_variants.length && <Callout tone="warn" title="Inconsistent spellings">{cats.inconsistent_variants.map((v) => v.forms.map((f) => `“${f}”`).join(" / ")).join("; ")}</Callout>}
          </>
        )}
        {col.dates && <div className="small">Dates from <strong>{col.dates.min?.slice(0, 10)}</strong> to <strong>{col.dates.max?.slice(0, 10)}</strong> ({col.dates.n_unique} distinct; suggested period: {col.dates.suggested_period}).</div>}
        <div className="small"><span className="muted">Examples:</span> {col.examples.map((e) => <code key={e} style={{ marginRight: 6 }}>{e}</code>)}</div>
      </div>
    </Drawer>
  );
}

const REPAIR_STATUS = {
  approved: { label: "Approved", cls: "ok" },
  declined: { label: "Declined", cls: "" },
  proposed: { label: "Proposed", cls: "info" },
} as const;

/** Each data-quality finding with a standard fix: decided once for the dataset, used by every new plan. */
function DataRepairs({ repairs, editing }: { repairs: RepairState; editing?: TypeEditing }) {
  const act = useAsyncAction();
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const loc = useLocation();
  useEffect(() => {  // opened from a plan's "repair set N" link
    if (loc.hash === "#data-repairs") document.getElementById("data-repairs")?.scrollIntoView({ block: "start" });
  }, [loc.hash]);
  if (!repairs.items.length) return null;
  const decide = (r: RepairItem, decision: "approved" | "declined" | null) => {
    if (!editing || act.busy) return;
    const key = `${r.id}:${decision}`;
    setBusyKey(key);
    void act.run(async () => {
      try {
        await api.put(`/api/datasets/${editing.projectId}/repairs`, { id: r.id, decision, sig: r.sig });
        await editing.onChanged();
        // The button pressed is replaced by others: keep the keyboard on this repair.
        requestAnimationFrame(() => document.getElementById(`repair-${r.id}`)?.focus());
      } finally { setBusyKey(null); }
    });
  };
  const decided = repairs.items.filter((i) => i.status !== "proposed").length;
  return (
    <div className="card" id="data-repairs">
      <div className="card-head" style={{ flexWrap: "wrap", rowGap: 6 }}><div className="grow" style={{ minWidth: 240 }}><h3>Data repairs</h3>
        <div className="small muted">Decided once for this dataset and used by every new analysis plan; each plan records the repair set it used. Proposed repairs that only clean up obvious codes are applied until you decide; a repair that changes real values waits for your approval.</div></div>
        <span className="small subtle nowrap">Repair set {repairs.version} · {decided} of {repairs.items.length} decided</span></div>
      <div className="card-body" style={{ paddingTop: 4, paddingBottom: 4 }}>
        <ErrorBox error={act.error} />
        {repairs.items.map((r) => {
          const st = REPAIR_STATUS[r.status];
          return (
            <div key={r.id} className="warn-item">
              <span className={`badge ${st.cls}`} style={{ minWidth: 82, justifyContent: "center" }}>{st.label}</span>
              <div className="grow" style={{ minWidth: 0 }}>
                <div id={`repair-${r.id}`} tabIndex={-1} style={{ fontWeight: 560, overflowWrap: "anywhere" }}>{r.label}</div>
                <div className="small muted">{r.why}{r.rows ? ` Affects ${r.rows.toLocaleString()} row${r.rows === 1 ? "" : "s"}.` : ""}</div>
                <div className="small" style={{ color: r.applied ? "var(--ok)" : "var(--ink-3)" }}>
                  {r.applied ? (r.status === "approved" ? "Applied in new plans." : "Applied in new plans until you decide.") : r.status === "declined" ? "Not applied: the values are analysed as they are." : "Not applied unless you approve it."}
                  {r.changed_since_decision && " You decided this for different values (an earlier data version), so it is proposed again."}
                </div>
              </div>
              {editing && <div className="row" style={{ gap: 6 }}>
                {r.status !== "approved" && <button className="btn xs" onClick={() => decide(r, "approved")} aria-disabled={act.busy} aria-label={`Approve: ${r.label}`}>{busyKey === `${r.id}:approved` ? <Spinner /> : <Icon name="check" size={12} />}Approve</button>}
                {r.status !== "declined" && <button className="btn xs" onClick={() => decide(r, "declined")} aria-disabled={act.busy} aria-label={`Decline: ${r.label}`}>{busyKey === `${r.id}:declined` && <Spinner />}Decline</button>}
                {r.status !== "proposed" && <button className="btn xs ghost" onClick={() => decide(r, null)} aria-disabled={act.busy} aria-label={`Undo the decision: ${r.label}`}>{busyKey === `${r.id}:null` && <Spinner />}Undo</button>}
              </div>}
            </div>
          );
        })}
      </div>
    </div>
  );
}

export function ProfileView({ profile, editing, repairs, onRowsSeen }: { profile: Profile; editing?: TypeEditing; repairs?: RepairState | null; onRowsSeen?: () => void }) {
  // Keep the column name, not the object, so the drawer shows the refreshed profile after a type correction.
  const [colName, setColName] = useState<string | null>(null);
  const col = colName ? profile.columns.find((c) => c.name === colName) ?? null : null;
  const setCol = (c: ColumnProfile | null) => setColName(c?.name ?? null);
  const corrected = profile.columns.filter((c) => c.kind_source === "user" && !c.kind_note).length;
  const byApp = profile.columns.filter((c) => c.kind_note).length;
  const [openRows, setOpenRows] = useState<number | null>(null);
  const o = profile.overview;
  const sev = { critical: "bad", warning: "warn", info: "info" } as const;
  return (
    <div className="stack loose">
      <div className="grid-4">
        <div className="card stat-tile"><div className="k">Rows</div><div className="v">{o.n_rows.toLocaleString()}</div><div className="s">{o.n_complete_rows.toLocaleString()} complete ({Math.round((100 * o.n_complete_rows) / Math.max(1, o.n_rows))}%)</div></div>
        <div className="card stat-tile"><div className="k">Columns</div><div className="v">{o.n_columns}</div><div className="s">{Object.entries(o.kinds).map(([k, v]) => `${v} ${k}`).join(" · ")}</div></div>
        <div className="card stat-tile"><div className="k">Duplicate rows</div><div className="v" style={{ color: o.n_duplicate_rows ? "var(--warn)" : undefined }}>{o.n_duplicate_rows.toLocaleString()}</div><div className="s">identical in every column</div></div>
        <div className="card stat-tile"><div className="k">Structure</div><div className="v" style={{ fontSize: 18, marginTop: 6 }}>{o.structure.type === "panel" ? "Panel" : "Cross-section"}</div>
          <div className="s">{o.structure.type === "panel" ? `${o.structure.unit_column} × ${o.structure.time_column}` : o.structure.time_column ? `time column: ${o.structure.time_column}` : "one row per unit (assumed)"}</div></div>
      </div>

      {!!profile.ignored_overrides?.length && (
        <Callout tone="warn" title="Some of your type corrections were not applied to this version of the file">
          <ul className="clean small">{profile.ignored_overrides.map((o) => (
            <li key={o.column}><strong>{o.column}</strong> → {o.kind}: {o.reason}
              {editing && <> <button className="linklike" onClick={() => void api.put(`/api/datasets/${editing.projectId}/column-types`, { column: o.column, kind: null }).then(editing.onChanged)}>Remove this correction</button></>}</li>))}</ul>
        </Callout>
      )}
      {repairs && <DataRepairs repairs={repairs} editing={editing} />}
      <div className="card">
        <div className="card-head"><h3>Data-quality checks</h3><span className="small subtle">{profile.warnings.length} finding{profile.warnings.length === 1 ? "" : "s"}</span></div>
        <div className="card-body" style={{ paddingTop: 4, paddingBottom: 4 }}>
          {profile.warnings.length === 0 ? <div className="small muted" style={{ padding: "10px 0" }}>No data-quality problems were detected. Still review the columns below.</div> : profile.warnings.map((w, i) => (
            <Fragment key={i}><div className="warn-item">
              <span className={`badge ${sev[w.severity]}`} style={{ minWidth: 70, justifyContent: "center" }}>{w.severity === "critical" ? "Important" : w.severity === "warning" ? "Warning" : "Note"}</span>
              <div className="grow">
                <div style={{ fontWeight: 560 }}>{w.message}</div>
                <div className="small muted">{w.why}{w.suggestion ? ` ${w.suggestion}` : ""}</div>
              </div>
              <div className="row" style={{ gap: 6 }}>
                {!!w.rows?.length && <button className="btn xs" aria-expanded={openRows === i} onClick={() => { if (openRows !== i) onRowsSeen?.(); setOpenRows(openRows === i ? null : i); }}>
                  {openRows === i ? "Hide rows" : `Show ${w.n_rows_matched && w.n_rows_matched > w.rows.length ? `first ${w.rows.length} of ${w.n_rows_matched.toLocaleString()}` : w.rows.length} row${w.rows.length === 1 ? "" : "s"}`}</button>}
                {w.column && <button className="btn xs" onClick={() => setCol(profile.columns.find((c) => c.name === w.column) ?? null)}>Inspect column</button>}
              </div>
            </div>
            {openRows === i && w.rows && (
              <div className="warn-rows">
                {(() => {
                  const cols = [...(w.column ? [w.column] : []), ...profile.preview.columns.filter((c) => c !== w.column)];
                  return <DataTable columns={["Row", ...cols]} rows={w.rows.map((r) => [r[ROW_KEY], ...cols.map((c) => visible(r[c]))])} maxHeight={320} compact rowLabel="Rows" />;
                })()}
                <div className="tiny subtle">Values as read from the file (␠ marks a space at the start or end). “Row” counts data rows; the header row is not counted.{w.column ? ` The column this finding is about comes first.` : ""}</div>
              </div>
            )}
            </Fragment>
          ))}
        </div>
      </div>

      <div className="stack tight">
        <div className="row between wrap"><h3>Columns</h3><span className="small subtle">{corrected ? `${corrected} type${corrected > 1 ? "s" : ""} corrected by you. ` : ""}{byApp ? `${byApp} type${byApp > 1 ? "s" : ""} set by the app. ` : ""}Types are inferred — click a column to check its details{editing ? " or correct its type" : ""}.</span></div>
        <div className="table-wrap">
          <table className="table">
            <thead><tr><th>Column</th><th>Type</th><th>Role</th><th>Missing</th><th className="num">Distinct</th><th>Distribution / top values</th><th className="num">Median / mode</th></tr></thead>
            <tbody>
              {profile.columns.map((c) => (
                <tr key={c.name} className="col-row clickable" onClick={() => setCol(c)}>
                  <td className="mono" style={{ fontWeight: 600 }}><button type="button" className="linklike mono col-open" onClick={(e) => { e.stopPropagation(); setCol(c); }} aria-label={`Details of column ${c.name}`}>{c.name}</button></td>
                  <td><span className={`kind-tag${c.kind_source === "user" ? " user-set" : ""}`} title={c.kind_source === "user" ? (c.kind_note ? `${c.kind_note} (inferred: ${c.kind_inferred})` : `Corrected by you (inferred: ${c.kind_inferred})`) : KIND_HELP[c.kind]}>{c.kind}{c.kind_source === "user" && <Icon name="edit" size={10} />}</span>{c.notes?.numbers_stored_as_text ? <span className="badge warn" style={{ marginLeft: 4 }}>as text</span> : null}</td>
                  <td>{c.roles.map((r) => <span key={r} className="badge sq" style={{ marginRight: 4 }}>{ROLE_LABEL[r] ?? r}</span>)}</td>
                  <td className="nowrap"><span className="miss-bar"><span style={{ width: `${Math.min(100, c.pct_missing)}%` }} /></span><span className="num small">{c.pct_missing}%</span>{c.n_coded_missing ? <span className="tiny" style={{ color: "var(--warn)" }} title="Values that look like missing-data codes, left out of the statistics"> +{c.n_coded_missing.toLocaleString()} coded</span> : null}</td>
                  <td className="num">{c.n_unique.toLocaleString()}</td>
                  <td>{c.stats ? <Sparkbars counts={c.stats.histogram.counts} /> : c.categories ? <span className="small muted">{c.categories.top_values.slice(0, 3).map((t) => `${t.value} (${t.count})`).join(", ")}</span> : <span className="small subtle">{c.examples.slice(0, 2).join(", ")}</span>}</td>
                  <td className="num small">{c.stats ? fmtNum(c.stats.median, 3) : c.categories?.top_values[0]?.value ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
      {profile.correlations.length > 0 && (
        <div className="small muted">Strongest pairwise correlations (quick scan, not an analysis): {profile.correlations.slice(0, 4).map((p) => `${p.a} × ${p.b} r = ${p.r.toFixed(2)}`).join(" · ")}</div>
      )}
      {col && <ColumnDrawer col={col} onClose={() => setCol(null)} editing={editing} />}
    </div>
  );
}

export function RawDataView({ profile, onSeen }: { profile: Profile; onSeen?: () => void }) {
  const [which, setWhich] = useState<"head" | "sample">("head");
  // Opening the rows is recorded for any later pre-commitment's record of what had been seen.
  useEffect(() => { onSeen?.(); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const rows = profile.preview[which];
  const cols = ["_row", ...profile.preview.columns];
  const ri = profile.read_info;
  return (
    <div className="stack">
      <div className="row between wrap">
        <div className="chips">
          <button className={`chip-toggle${which === "head" ? " on" : ""}`} onClick={() => setWhich("head")}>First {profile.preview.head.length} rows</button>
          <button className={`chip-toggle${which === "sample" ? " on" : ""}`} onClick={() => setWhich("sample")}>Random sample ({profile.preview.sample.length})</button>
        </div>
        <div className="small subtle">
          {ri.format.toUpperCase()}{ri.encoding ? ` · ${ri.encoding}` : ""}{ri.delimiter ? ` · delimiter “${ri.delimiter === "\t" ? "tab" : ri.delimiter}”` : ""}{ri.sheet ? ` · sheet “${ri.sheet}”` : ""}
          {" · "}<a href={`/api/files/${profile.file_id}/content`}>Download original</a>
        </div>
      </div>
      <Callout tone="neutral" icon="eye"><span className="small">Values exactly as read from the file, before any cleaning. {which === "sample" ? profile.preview.sample_note : ""} Missing cells are shown as <em>missing</em>.</span></Callout>
      <DataTable columns={cols} rows={rows.map((r) => cols.map((c) => (r as Record<string, unknown>)[c]))} maxHeight={560} pageSize={25} compact rowLabel="Rows" />
    </div>
  );
}
