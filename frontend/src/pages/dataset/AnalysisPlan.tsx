import { useEffect, useId, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api";
import { Icon } from "../../components/Icon";
import { CodePreview, PlanActions, PlanStatus, Validation } from "../../components/PlanCommon";
import { Callout, ErrorBox, Spinner } from "../../components/ui";
import { useAsyncAction } from "../../hooks";
import { NewDataBanner } from "../../components/PlanCommon";
import type { DatasetState, PlanRec, RunLite } from "../../types";

/** 1st, 2nd, 3rd, 11th, 99th … */
function ordinal(n: number): string {
  const t = n % 100;
  return `${n}${t >= 11 && t <= 13 ? "th" : ({ 1: "st", 2: "nd", 3: "rd" } as Record<number, string>)[n % 10] ?? "th"}`;
}

type Cols = DatasetState["profile"] extends infer P ? P extends { columns: infer C } ? C : never : never;

function ColumnSelect({ label, value, onChange, columns, kinds, allowEmpty }: {
  label: string; value: string | null | undefined; onChange: (v: string | null) => void; columns: Cols; kinds?: string[]; allowEmpty?: boolean;
}) {
  const opts = columns.filter((c) => !kinds || kinds.includes(c.kind));
  const id = useId();
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <select id={id} className="select" value={value ?? ""} onChange={(e) => onChange(e.target.value || null)}>
        {(allowEmpty || !value) && <option value="">{allowEmpty ? "None" : "Choose…"}</option>}
        {value && !columns.some((c) => c.name === value) && <option value={value}>{value} (not in this data version)</option>}
        {opts.map((c) => <option key={c.name} value={c.name}>{c.name} ({c.kind}{c.pct_missing ? `, ${c.pct_missing}% missing` : ""})</option>)}
      </select>
    </div>
  );
}

function MultiColumns({ label, value, onChange, columns, kinds, exclude = [] }: {
  label: string; value: string[]; onChange: (v: string[]) => void; columns: Cols; kinds?: string[]; exclude?: string[];
}) {
  const opts = columns.filter((c) => (!kinds || kinds.includes(c.kind)) && !exclude.includes(c.name));
  return (
    <div className="field">
      <label>{label} <span className="subtle">({value.length} selected)</span></label>
      <div className="chips">
        {opts.map((c) => {
          const on = value.includes(c.name);
          return <button type="button" key={c.name} className={`chip-toggle${on ? " on" : ""}`} aria-pressed={on} title={`${c.kind}${c.kind === "identifier" ? " — identifiers are rarely meaningful predictors" : ""}`}
            onClick={() => onChange(on ? value.filter((x) => x !== c.name) : [...value, c.name])}>{c.name}</button>;
        })}
      </div>
    </div>
  );
}

const NUMERIC = ["numeric", "binary", "year"];
const GROUPS = ["categorical", "binary"];

const parseList = (t: string) => t.split(",").map((x) => x.trim()).filter((x) => x !== "");

/** A filter's value. "is one of" / "is between" take a comma-separated list: the text is kept as typed (a comma or
 *  space must not vanish mid-word) and the parsed list is saved. */
function FilterValue({ value, list, label, onChange }: { value: unknown; list: boolean; label: string; onChange: (v: unknown) => void }) {
  const shown = Array.isArray(value) ? value.join(", ") : String(value ?? "");
  const [text, setText] = useState(shown);
  useEffect(() => {
    // Follow changes made elsewhere (another filter operator, a reload), but not the echo of our own typing.
    const mine = list ? JSON.stringify(parseList(text)) === JSON.stringify(value) : text === String(value ?? "");
    if (!mine) setText(shown);
  }, [value, list]); // eslint-disable-line react-hooks/exhaustive-deps
  return <input className="input" aria-label={label} style={{ width: list ? 220 : 140 }} value={text}
    placeholder={list ? "e.g. South, West" : undefined}
    onChange={(e) => { setText(e.target.value); onChange(list ? parseList(e.target.value) : e.target.value); }} />;
}

const FILTER_OPS: [string, string][] = [["==", "is"], ["!=", "is not"], [">=", "≥"], ["<=", "≤"], [">", ">"], ["<", "<"], ["in", "is one of"], ["between", "is between"]];

export default function AnalysisPlanEditor({ initial, state, onChanged, onRun }: { initial: PlanRec; state: DatasetState; onChanged: (p: PlanRec) => void; onRun?: (r: RunLite) => void }) {
  const [plan, setPlan] = useState(initial);
  const [data, setData] = useState<any>(structuredClone(initial.data));
  const [dirty, setDirty] = useState(false);
  useEffect(() => { setPlan(initial); setData(structuredClone(initial.data)); setDirty(false); }, [initial]);
  // Choices come from the data version this plan names (an older plan keeps its own columns after a replacement).
  const columns: Cols = plan.columns?.length ? plan.columns : state.profile!.columns;
  const change = (fn: (d: any) => void) => { const d = structuredClone(data); fn(d); setData(d); setDirty(true); };
  const v = data.variables ?? {};
  const o = data.options ?? {};
  const pre = data.preprocessing ?? {};
  const repairAct = useAsyncAction();
  const repairsChange = plan.repairs_change;
  // Each repair as this plan recorded it: approved for the dataset, or only proposed (said in words, not a badge).
  const record: { id: string; label: string; status: string; applied: boolean; kind?: string }[] = pre.repairs?.items ?? [];
  const repairWord = (id: string) => {
    const st = record.find((i) => i.id === id)?.status;
    return st === "approved" ? <span className="small" style={{ color: "var(--ok)" }}> — approved for this dataset</span>
      : st === "proposed" ? <span className="small subtle"> — proposed; approve or decline it in the Profile</span>
      : st === "declined" ? <span className="small subtle"> — declined for the dataset, kept in this plan</span> : null;
  };
  const appliedIds = new Set<string>([...(pre.drop_duplicates ? ["duplicates"] : []), ...Object.keys(pre.sentinels ?? {}).map((c) => `missing_codes:${c}`),
    ...(pre.placeholders ?? []).map((c: string) => `placeholders:${c}`), ...(pre.normalize_categories ?? []).map((c: string) => `spellings:${c}`),
    ...Object.keys(pre.out_of_range ?? {}).map((c) => `out_of_range:${c}`)]);
  const notApplied = record.filter((i) => !appliedIds.has(i.id));
  // Subsets read from the question wording: suggested only, until added (and not shown again once added).
  const allSuggestions = (data.suggested_filters ?? []).map((sf: any, k: number) => ({ ...sf, k }));
  const pendingSuggestions = allSuggestions.filter((sf: any) => !sf.added && !sf.dismissed);
  const dismissedSuggestions = allSuggestions.filter((sf: any) => sf.dismissed && !sf.added);
  // After a suggestion is added or set aside its row disappears: keep the keyboard focus nearby.
  const refocus = (id: string) => requestAnimationFrame(() => (document.getElementById(id) ?? document.getElementById("add-row-filter"))?.focus());
  const editFilter = (i: number, fn: (f: any) => void) => change((d) => { const fl = d.preprocessing.filters[i]; fn(fl); delete fl.source; });
  const method = state.methods.find((m) => m.key === data.method);
  const setVar = (k: string, val: unknown) => change((d) => { d.variables = { ...d.variables, [k]: val }; });
  const setOpt = (k: string, val: unknown) => change((d) => { d.options = { ...d.options, [k]: val }; });
  const save = async () => { const p = await api.put<PlanRec>(`/api/plans/${plan.id}`, { data, if_match: plan.etag }); setDirty(false); setPlan(p); onChanged(p); return p; };

  const switchMethod = (m: string) => change((d) => {
    d.method = m;
    d.result_type = state.methods.find((x) => x.key === m)?.result_type;
    d.assumptions = state.methods.find((x) => x.key === m)?.assumptions ?? [];
    d.limitations = state.methods.find((x) => x.key === m)?.limitations ?? [];
    const old = d.variables ?? {};
    const any = [old.outcome, old.value, old.target, ...(old.variables ?? []), ...(old.predictors ?? []), ...(old.features ?? [])].filter(Boolean);
    const first = any[0] ?? null;
    d.variables = {
      descriptive: { variables: any.length ? any : [], group: old.group ?? null },
      group_comparison: { outcome: old.outcome ?? first, group: old.group ?? null },
      correlation: { variables: any.slice(0, 4) },
      regression: { outcome: old.outcome ?? first, predictors: (old.predictors ?? any.slice(1)) },
      prediction: { target: old.target ?? old.outcome ?? first, features: old.features ?? old.predictors ?? any.slice(1) },
      clustering: { features: any.length >= 2 ? any : [] },
      time_trend: { time: old.time ?? columns.find((c) => c.roles.includes("time"))?.name ?? null, value: old.value ?? old.outcome ?? first, group: null },
    }[m];
    d.options = { prediction: { model: "random_forest", test_size: 0.25, seed: 42 }, clustering: { k: null, k_min: 2, k_max: 6, seed: 42 },
      time_trend: { period: "year", agg: "mean" }, regression: { standardize: false } }[m] ?? {};
  });

  return (
    <div className="card">
      <div className="plan-section">
        <div className="row between wrap"><div><div className="kicker">Analysis plan</div><h2 style={{ marginTop: 2 }}>{data.question}</h2></div><PlanStatus plan={plan} /></div>
        {data.reframed_question && <Callout tone="warn" title="Reframed as an associational question">{data.reframed_question}</Callout>}
        <div className="small subtle" style={{ marginTop: 6 }}><Icon name="table" size={12} /> Runs on {data.data?.name} (version {data.data?.version ?? "?"})</div>
        <NewDataBanner plan={plan} planFile={data.data} current={state.data_file} onChanged={onChanged} />
      </div>

      <div className="plan-section stack">
        <h3>Method</h3>
        <div className="row wrap" style={{ gap: 6 }}>
          {state.methods.map((m) => <button key={m.key} className={`chip-toggle${data.method === m.key ? " on" : ""}`} aria-pressed={data.method === m.key} onClick={() => switchMethod(m.key)}>{m.label}</button>)}
        </div>
        {method && <div className="small muted"><strong>When to use:</strong> {method.when}</div>}
      </div>

      <div className="plan-section stack">
        <h3>Variables</h3>
        {data.method === "descriptive" && <>
          <MultiColumns label="Variables to describe" value={v.variables ?? []} onChange={(x) => setVar("variables", x)} columns={columns} />
          <div style={{ maxWidth: 360 }}><ColumnSelect label="Split by (optional)" value={v.group} onChange={(x) => setVar("group", x)} columns={columns} kinds={GROUPS} allowEmpty /></div>
        </>}
        {data.method === "group_comparison" && <div className="grid-2">
          <ColumnSelect label="Outcome to compare" value={v.outcome} onChange={(x) => setVar("outcome", x)} columns={columns} kinds={["numeric", "binary", "categorical"]} />
          <ColumnSelect label="Groups" value={v.group} onChange={(x) => setVar("group", x)} columns={columns} kinds={GROUPS} />
        </div>}
        {data.method === "correlation" && <MultiColumns label="Numeric variables" value={v.variables ?? []} onChange={(x) => setVar("variables", x)} columns={columns} kinds={NUMERIC} />}
        {data.method === "regression" && <>
          <div style={{ maxWidth: 360 }}><ColumnSelect label="Outcome" value={v.outcome} onChange={(x) => setVar("outcome", x)} columns={columns} kinds={["numeric", "binary"]} /></div>
          <MultiColumns label="Predictors" value={v.predictors ?? []} onChange={(x) => setVar("predictors", x)} columns={columns} exclude={[v.outcome]} />
          <label className="checkbox small"><input type="checkbox" checked={!!o.standardize} onChange={(e) => setOpt("standardize", e.target.checked)} />Standardize numeric predictors (coefficients per 1 SD)</label>
        </>}
        {data.method === "prediction" && <>
          <div style={{ maxWidth: 360 }}><ColumnSelect label="Target to predict" value={v.target} onChange={(x) => setVar("target", x)} columns={columns} kinds={["numeric", "binary", "categorical"]} /></div>
          <MultiColumns label="Features" value={v.features ?? []} onChange={(x) => setVar("features", x)} columns={columns} exclude={[v.target]} />
          <div className="grid-3">
            <div className="field"><label htmlFor="opt-model">Model</label><select id="opt-model" className="select" value={o.model} onChange={(e) => setOpt("model", e.target.value)}>
              <option value="random_forest">Random forest (flexible)</option><option value="linear">Linear / logistic (interpretable)</option></select></div>
            <div className="field"><label htmlFor="opt-test">Held-out test share</label><input id="opt-test" className="input" type="number" min={0.1} max={0.5} step={0.05} value={o.test_size} onChange={(e) => setOpt("test_size", Number(e.target.value))} /></div>
            <div className="field"><label htmlFor="opt-seed">Random seed</label><input id="opt-seed" className="input" type="number" min={0} max={4294967295} step={1} value={o.seed} onChange={(e) => setOpt("seed", Number(e.target.value))} aria-describedby="opt-seed-help" /><div id="opt-seed-help" className="tiny subtle">A whole number from 0 to 4294967295.</div></div>
          </div>
        </>}
        {data.method === "clustering" && <>
          <MultiColumns label="Numeric features" value={v.features ?? []} onChange={(x) => setVar("features", x)} columns={columns} kinds={NUMERIC} />
          <div className="grid-3">
            <div className="field"><label htmlFor="opt-k">Number of clusters</label><select id="opt-k" className="select" value={o.k ?? ""} onChange={(e) => setOpt("k", e.target.value ? Number(e.target.value) : null)}>
              <option value="">Choose by silhouette score</option>{[2, 3, 4, 5, 6, 7, 8].map((k) => <option key={k} value={k}>{k}</option>)}</select></div>
            <div className="field"><label htmlFor="opt-cseed">Random seed</label><input id="opt-cseed" className="input" type="number" min={0} max={4294967295} step={1} value={o.seed} onChange={(e) => setOpt("seed", Number(e.target.value))} aria-describedby="opt-cseed-help" /><div id="opt-cseed-help" className="tiny subtle">A whole number from 0 to 4294967295.</div></div>
          </div>
          <Callout tone="warn">Clusters are not automatically meaningful: k-means always returns the number of groups you ask for. Treat them as a description to investigate.</Callout>
        </>}
        {data.method === "time_trend" && <div className="grid-3">
          <ColumnSelect label="Time" value={v.time} onChange={(x) => setVar("time", x)} columns={columns} kinds={["datetime", "year", "numeric"]} />
          <ColumnSelect label="Value" value={v.value} onChange={(x) => setVar("value", x)} columns={columns} kinds={["numeric", "binary"]} />
          <ColumnSelect label="Separate lines for (optional)" value={v.group} onChange={(x) => setVar("group", x)} columns={columns} kinds={GROUPS} allowEmpty />
          <div className="field"><label htmlFor="opt-period">Period</label><select id="opt-period" className="select" value={o.period} onChange={(e) => setOpt("period", e.target.value)}>
            <option value="year">Year</option><option value="quarter">Quarter</option><option value="month">Month</option></select></div>
          <div className="field"><label htmlFor="opt-agg">Summary per period</label><select id="opt-agg" className="select" value={o.agg} onChange={(e) => setOpt("agg", e.target.value)}>
            <option value="mean">Mean</option><option value="median">Median</option><option value="sum">Sum</option></select></div>
        </div>}
      </div>

      <div className="plan-section stack">
        <h3 id="plan-data-prep" tabIndex={-1}>Data preparation</h3>
        <p className="small muted">Applied to a copy in memory during the run; the uploaded file is never changed.{" "}
          {pre.repairs ? <>Uses <Link to={`/datasets/${plan.project_id}?step=profile#data-repairs`}>repair set {pre.repairs.version}</Link> of this dataset's data repairs (decided once in the Profile). Unticking one here changes only this plan.</> : "These defaults were inferred from the profile."}</p>
        {repairsChange && (
          <div className="callout warn" role="status">
            <Icon name="alert" className="ic" />
            <div className="grow">
              <strong>The data repairs for this plan's data and columns have changed</strong>
              <div className="small">{repairsChange.from !== repairsChange.to ? `Repair set ${repairsChange.from} → ${repairsChange.to}: t` : "T"}his plan differs in {repairsChange.differs_in.join(", ")}.{plan.status === "approved" ? " Its runs keep the repairs it names, so its results stay reproducible." : ""}{repairsChange.own_edits?.length ? ` Using the current repairs also undoes your own change to ${repairsChange.own_edits.join(", ")}.` : ""}</div>
              <div className="row" style={{ marginTop: 8 }}>
                <button className="btn sm" aria-disabled={repairAct.busy} onClick={() => { if (!repairAct.busy) void repairAct.run(async () => { onChanged(await api.post<PlanRec>(`/api/plans/${plan.id}/use-current-repairs`)); refocus("plan-data-prep"); }); }}>
                  {repairAct.busy && <Spinner />}Use the current repairs{plan.status === "approved" ? " (new draft)" : ""}</button>
              </div>
              <ErrorBox error={repairAct.error} />
            </div>
          </div>
        )}
        <label className="checkbox"><input type="checkbox" checked={!!pre.drop_duplicates} onChange={(e) => change((d) => { d.preprocessing.drop_duplicates = e.target.checked; })} />
          Remove fully duplicated rows ({state.profile!.overview.n_duplicate_rows} found){repairWord("duplicates")}</label>
        {Object.entries(pre.sentinels ?? {}).map(([col, vals]) => (
          <label key={col} className="checkbox"><input type="checkbox" checked onChange={() => change((d) => { delete d.preprocessing.sentinels[col]; })} />
            Treat {(vals as number[]).join(", ")} in <code>{col}</code> as missing{repairWord(`missing_codes:${col}`)}</label>
        ))}
        {(pre.placeholders ?? []).map((col: string) => (
          <label key={col} className="checkbox"><input type="checkbox" checked onChange={() => change((d) => { d.preprocessing.placeholders = d.preprocessing.placeholders.filter((x: string) => x !== col); })} />
            Treat placeholder text ('NA', '-', blanks) in <code>{col}</code> as missing{repairWord(`placeholders:${col}`)}</label>
        ))}
        {(pre.normalize_categories ?? []).map((col: string) => (
          <label key={col} className="checkbox"><input type="checkbox" checked onChange={() => change((d) => { d.preprocessing.normalize_categories = d.preprocessing.normalize_categories.filter((x: string) => x !== col); })} />
            Standardize spelling of categories in <code>{col}</code>{repairWord(`spellings:${col}`)}</label>
        ))}
        {Object.entries(pre.out_of_range ?? {}).map(([col, rng]) => (
          <label key={col} className="checkbox"><input type="checkbox" checked onChange={() => change((d) => { delete d.preprocessing.out_of_range[col]; })} />
            Treat values of <code>{col}</code> {(rng as { high: number | null }).high == null ? "below 0" : `outside ${(rng as { low: number }).low}–${(rng as { high: number }).high}`} as missing{repairWord(`out_of_range:${col}`)}</label>
        ))}
        {pre.outliers && (
          <label className="checkbox"><input type="checkbox" checked onChange={() => change((d) => { delete d.preprocessing.outliers; })} />
            Extreme values of <code>{pre.outliers.column}</code> beyond its {ordinal(Math.round((pre.outliers.lower ?? 0.01) * 100))}–{ordinal(Math.round((pre.outliers.upper ?? 0.99) * 100))} percentile are {pre.outliers.mode === "trim" ? "dropped" : "capped (winsorized)"}</label>
        )}
        {pre.one_per_unit && (
          <label className="checkbox"><input type="checkbox" checked onChange={() => change((d) => { delete d.preprocessing.one_per_unit; })} />
            One row per <code>{pre.one_per_unit.unit}</code>: its latest complete row by <code>{pre.one_per_unit.time}</code></label>
        )}
        {data.options?.cluster && (
          <label className="checkbox"><input type="checkbox" checked onChange={() => change((d) => { delete d.options.cluster; })} />
            Standard errors clustered by <code>{data.options.cluster}</code> (instead of robust HC1)</label>
        )}
        {notApplied.length > 0 && (
          <div className="small muted">Not applied in this plan: {notApplied.map((i, n) => <span key={i.id}>{n ? "; " : ""}{i.label} ({i.status === "declined" ? "declined for the dataset" : i.kind === "out_of_range" && i.status === "proposed" ? "waiting for approval in the Profile" : "removed from this plan"})</span>)}. Those values are analysed as they are.</div>
        )}
        <div className="small">{data.method === "prediction" ? "Rows with a missing target are dropped; missing feature values are imputed within the training data." : "Rows with missing values in the selected columns are dropped (the number is reported)."}</div>
        <div className="stack tight">
          {(pre.filters ?? []).map((f: any, i: number) => (
            <div key={i} className="row wrap" style={{ gap: 8 }}>
              <span className="small">Keep rows where</span>
              <select id={`filter-${i}-column`} className="select" aria-label={`Filter ${i + 1} column`} style={{ width: 180 }} value={f.column} onChange={(e) => editFilter(i, (fl) => { fl.column = e.target.value; })}>{columns.map((c) => <option key={c.name}>{c.name}</option>)}</select>
              <select className="select" aria-label={`Filter ${i + 1} comparison`} style={{ width: 120 }} value={f.op}
                onChange={(e) => editFilter(i, (fl) => { const was = fl.op; fl.op = e.target.value;
                  const list = (x: string) => x === "in" || x === "between";
                  if (list(fl.op) && !list(was)) fl.value = fl.value === "" || fl.value == null ? [] : [String(fl.value)];
                  if (!list(fl.op) && list(was)) fl.value = Array.isArray(fl.value) ? (fl.value[0] ?? "") : fl.value; })}>
                {FILTER_OPS.map(([op, label]) => <option key={op} value={op}>{label}</option>)}</select>
              <FilterValue value={f.value} list={f.op === "in" || f.op === "between"}
                label={`Filter ${i + 1} value${f.op === "in" ? "s, separated by commas" : f.op === "between" ? "s: from, to" : ""}`}
                onChange={(v) => editFilter(i, (fl) => { fl.value = v; })} />
              <button className="icon-btn" aria-label={`Remove filter ${i + 1}`} onClick={() => change((d) => { d.preprocessing.filters.splice(i, 1); })}><Icon name="x" size={14} /></button>
              {f.source && <span className="small subtle">from your question (“{f.source}”)</span>}
            </div>
          ))}
          {pendingSuggestions.map((f: any, k: number) => (
            <div key={`s${k}`} className="row wrap" style={{ gap: 8 }}>
              <span className="badge info">Suggested from your question</span>
              <span className="small">Keep only the rows where {f.describe} <span className="subtle">(from “{f.source}”)</span></span>
              <button className="btn xs" onClick={() => { const n = (pre.filters ?? []).length; change((d) => { const { describe: _d, k: _k, added: _a, dismissed: _x, ...flt } = f; d.preprocessing.filters = [...(d.preprocessing.filters ?? []), flt]; d.suggested_filters[f.k].added = true; }); refocus(`filter-${n}-column`); }}
                aria-label={`Add the suggested filter: keep only the rows where ${f.describe}`}><Icon name="plus" size={12} />Add</button>
              <button className="btn xs ghost" onClick={() => { change((d) => { d.suggested_filters[f.k].dismissed = true; }); refocus(`suggestion-undo-${f.k}`); }}
                aria-label={`Use every row instead of keeping only the rows where ${f.describe}`}>Use every row</button>
            </div>
          ))}
          {dismissedSuggestions.map((f: any) => (
            <div key={`d${f.k}`} className="small muted">Not applied, as you chose: keep only the rows where {f.describe} (from “{f.source}”). The result will use every row and say so.{" "}
              <button id={`suggestion-undo-${f.k}`} className="btn xs ghost" onClick={() => { change((d) => { delete d.suggested_filters[f.k].dismissed; }); refocus("add-row-filter"); }}
                aria-label={`Undo: suggest again keeping only the rows where ${f.describe}`}>Undo</button></div>
          ))}
          <div><button id="add-row-filter" className="btn xs" onClick={() => change((d) => { d.preprocessing.filters = [...(d.preprocessing.filters ?? []), { column: columns[0].name, op: "==", value: "" }]; })}><Icon name="plus" size={12} />Add a row filter</button></div>
        </div>
      </div>

      {data.sweep_choice && (
        <div className="callout warn" role="note" style={{ marginBottom: 12 }}><Icon name="layers" className="ic" /><div className="small">
          <strong>Exploratory variant: {data.sweep_choice.label}: {data.sweep_choice.variant}</strong> (as planned: {data.sweep_choice.primary}). Made by a robustness sweep of another plan; editing it makes it a plan of your own, no longer reported beside that plan.</div></div>
      )}
      {(data.extension_differences ?? []).length > 0 && (
        <div className="plan-section">
          <h3>How this starting plan differs from the reproduced one</h3>
          <p className="small muted">This plan extends the reproduction of {data.extension_of?.target_label} in “{data.extension_of?.paper_title}”. Its results are not part of the reproduction.</p>
          <ul className="clean small">{data.extension_differences.map((d: string) => <li key={d}>{d}</li>)}</ul>
        </div>
      )}
      <div className="plan-section">
        <div className="grid-2">
          <div><h3>Assumptions</h3><ul className="clean small">{(data.assumptions ?? []).map((x: string) => <li key={x}>{x}</li>)}</ul></div>
          <div><h3>Limitations</h3><ul className="clean small">{(data.limitations ?? []).map((x: string) => <li key={x}>{x}</li>)}</ul></div>
        </div>
      </div>

      <div className="plan-section stack">
        <Validation plan={plan} />
        {dirty && <div className="small" style={{ color: "var(--warn)" }}>Save your changes to re-validate the plan and refresh the code preview.</div>}
        <CodePreview plan={plan} label="Generated analysis code" />
      </div>
      <PlanActions plan={plan} dirty={dirty} onSave={save} onChanged={(p) => { setPlan(p); onChanged(p); }} runs={state.runs} tone="dataset" onRun={onRun} />
    </div>
  );
}
