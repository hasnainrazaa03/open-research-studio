import { useState } from "react";
import { Link } from "react-router-dom";
import type { Run, RunLite, Verdict } from "../types";
import { Chart } from "./charts/Charts";
import { CodeView } from "./CodeView";
import { DataTable } from "./DataTable";
import { EvidenceBadge, Sources } from "./Evidence";
import { Icon } from "./Icon";
import { Callout, fmtDate, fmtNum, Spinner, Tabs } from "./ui";

export const VERDICT: Record<Verdict, { label: string; cls: string; icon: string; help: string }> = {
  matched: { label: "Matched", cls: "ok", icon: "check", help: "Every compared value matches the paper within the stated tolerance." },
  partial: { label: "Partially matched", cls: "warn", icon: "alert", help: "Some compared values match; others do not." },
  not_matched: { label: "Did not match", cls: "bad", icon: "x", help: "None of the compared values match within tolerance." },
  could_not_check: { label: "Could not be checked", cls: "", icon: "help", help: "There was nothing to compare, or the run did not complete." },
};

export function StatusBadge({ run }: { run: Pick<RunLite, "status" | "mode"> }) {
  switch (run.status) {
    case "queued": return <span className="badge"><span className="pulse" />Queued</span>;
    case "running": return <span className="badge info"><span className="pulse" />Running</span>;
    case "succeeded": return <span className="badge ok"><Icon name="check" size={12} stroke={2.6} />Completed</span>;
    case "failed": return <span className="badge bad"><Icon name="x" size={12} stroke={2.6} />Failed</span>;
    case "not_executed": return <span className="badge outline"><Icon name="lock" size={12} />Not executed</span>;
  }
}

export function VerdictBadge({ verdict }: { verdict: Verdict | null | undefined }) {
  if (!verdict) return null;
  const v = VERDICT[verdict];
  return <span className={`badge ${v.cls}`} title={v.help}><Icon name={v.icon} size={12} stroke={2.4} />{v.label}</span>;
}

export function SandboxBadge({ run }: { run: Pick<RunLite, "sandbox" | "mode" | "status"> }) {
  if (run.mode === "demo" || run.status === "not_executed") return <span className="badge outline" title="Nothing was executed">Demo · not executed</span>;
  if (!run.sandbox?.name) return null;
  return (
    <span className="badge outline" title={run.sandbox.description}>
      <Icon name="shield" size={12} />{run.sandbox.label}{run.sandbox.network_blocked ? " · no network" : ""}
    </span>
  );
}

const EXPORTS = [
  { fmt: "notebook", label: "Notebook (.ipynb)", icon: "book" },
  { fmt: "script", label: "Python script", icon: "code" },
  { fmt: "summary", label: "Run summary (.md)", icon: "paper" },
  { fmt: "results", label: "Results (.json)", icon: "table" },
  { fmt: "zip", label: "Everything (.zip)", icon: "download" },
];

export function ExportMenu({ run }: { run: Run }) {
  return (
    <div className="row wrap" style={{ gap: 6 }}>
      {EXPORTS.filter((e) => run.code_origin !== "uploaded" || !["notebook", "script"].includes(e.fmt)).map((e) => (
        <a key={e.fmt} className="btn sm" href={`/api/runs/${run.id}/export/${e.fmt}`} download>
          <Icon name={e.icon} size={14} />{e.label}
        </a>
      ))}
    </div>
  );
}

function ComparisonPanel({ run }: { run: Run }) {
  const c = run.comparison;
  if (!c?.verdict) return null;
  const v = VERDICT[c.verdict];
  return (
    <div className="stack">
      <div className={`verdict-hero ${c.verdict}`}>
        <Icon name={v.icon} size={26} stroke={2.2} />
        <div className="grow">
          <div className="big">{v.label}</div>
          <div>{c.summary}</div>
        </div>
        {c.n_checked !== undefined && c.n_checked > 0 && <div className="num" style={{ fontSize: 22, fontWeight: 650 }}>{c.n_matched}/{c.n_checked}</div>}
      </div>
      {c.scope && <Callout tone="neutral" icon="target">{c.scope}</Callout>}
      {!!c.rows?.length && (
        <div className="table-wrap">
          <table className="table cmp-table">
            <thead><tr><th>Reported result</th><th className="num">Paper</th><th className="num">Reproduced</th><th className="num">Difference</th><th>Tolerance</th><th>Status</th></tr></thead>
            <tbody>
              {c.rows.map((r) => (
                <tr key={r.id}>
                  <td>{r.label}{r.source?.page && <div className="tiny subtle">{r.source.label}, p. {r.source.page}</div>}</td>
                  <td className="num">{r.reported_raw ?? fmtNum(r.reported, 4)}</td>
                  <td className="num">{r.computed === null ? "—" : fmtNum(r.computed, 5)}</td>
                  <td className="num">{r.difference === null ? "—" : (r.difference > 0 ? "+" : "") + (Math.abs(r.difference) < 1 ? r.difference.toFixed(5) : fmtNum(r.difference, 3))}</td>
                  <td className="small muted">{r.tolerance?.label ?? `±${r.tolerance?.value}`}</td>
                  <td className="status">
                    {r.status === "match" && <span className="badge ok"><Icon name="check" size={12} stroke={2.6} />Match</span>}
                    {r.status === "mismatch" && <span className="badge bad"><Icon name="x" size={12} stroke={2.6} />Mismatch</span>}
                    {r.status === "not_checked" && <span className="badge" title={r.reason}>Not checked</span>}
                    {r.status === "not_checked" && r.reason && <div className="tiny subtle">{r.reason}</div>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {!!c.causes?.length && (
        <div className="card card-pad">
          <div className="row between" style={{ marginBottom: 8 }}>
            <h3>Likely causes of the differences</h3>
            <EvidenceBadge ev="inferred" compact />
          </div>
          <ul className="clean">
            {c.causes.map((x, i) => <li key={i}><strong>{x.title}.</strong> <span className="muted">{x.detail}</span></li>)}
          </ul>
        </div>
      )}
      <p className="footnote">A run that completes without errors does not by itself reproduce a result. Only values compared above, within the listed tolerance, count as matched.</p>
    </div>
  );
}

function InterpretationPanel({ run }: { run: Run }) {
  const it = run.interpretation;
  if (!it?.headline) return it?.error ? <Callout tone="warn">{it.error}</Callout> : null;
  const rt = it.result_type;
  return (
    <div className="card card-pad stack">
      <div className="row between wrap">
        <span className="kicker">Plain-language summary</span>
        <span className="row" style={{ gap: 6 }}>
          {rt && <span className={`badge ${rt === "associational" ? "warn" : rt === "predictive" ? "info" : ""}`}>
            {rt === "associational" ? "Association — not a causal effect" : rt === "predictive" ? "Predictive" : rt === "exploratory" ? "Exploratory" : "Descriptive"}</span>}
        </span>
      </div>
      <div className="headline">{it.headline}</div>
      {!!it.findings?.length && <ul className="clean">{it.findings.map((f, i) => <li key={i}>{f}</li>)}</ul>}
      {!!it.not_shown?.length && (
        <div className="callout neutral"><Icon name="info" className="ic" /><div><strong>What this does not show: </strong>{it.not_shown.join(" ")}</div></div>
      )}
      {!!it.caveats?.length && (
        <div className="callout warn"><Icon name="alert" className="ic" /><div><strong>Caveats</strong><ul className="clean small" style={{ marginTop: 4 }}>{it.caveats.map((c, i) => <li key={i}>{c}</li>)}</ul></div></div>
      )}
      <div className="footnote">Written by {it.generated_by ?? "templates"} — every number above comes from the tables and metrics below.</div>
    </div>
  );
}

function ResultsBody({ run }: { run: Run }) {
  const o = run.outputs ?? {};
  return (
    <div className="stack loose">
      {run.kind === "reproduction" ? <ComparisonPanel run={run} /> : <InterpretationPanel run={run} />}
      {!!o.metrics?.length && (
        <div className="grid-4">
          {o.metrics.map((m) => (
            <div key={m.name} className="metric">
              <div className="k">{m.name}</div>
              <div className="v num">{/p-value/i.test(m.name) && typeof m.value === "number" && m.value < 0.001 ? "< 0.001" : fmtNum(m.value as number, 3)}</div>
              {m.description && <div className="d">{m.description}</div>}
            </div>
          ))}
        </div>
      )}
      {!!o.charts?.length && <div className="grid-2">{o.charts.map((c) => <Chart key={c.id} spec={c} />)}</div>}
      {o.tables?.map((t) => (
        <div key={t.id} className="stack tight">
          <div className="row between"><h3>{t.title}</h3><a className="linklike" href={`/api/runs/${run.id}/export/zip`}>CSV in bundle</a></div>
          <DataTable columns={t.columns} rows={t.rows} maxHeight={360} />
          {t.note && <div className="footnote">{t.note}</div>}
        </div>
      ))}
      {!!o.steps?.length && (
        <div className="card card-pad">
          <h3 style={{ marginBottom: 8 }}>Data preparation</h3>
          <div className="table-wrap"><table className="table compact"><thead><tr><th>Step</th><th className="num">Rows after</th></tr></thead>
            <tbody>{o.steps.map((s, i) => <tr key={i}><td>{s.step}</td><td className="num">{s.rows.toLocaleString()}</td></tr>)}</tbody></table></div>
        </div>
      )}
      {!!o.warnings?.length && run.kind === "reproduction" && (
        <Callout tone="warn" title="Warnings from the run"><ul className="clean small">{o.warnings.map((w, i) => <li key={i}>{w}</li>)}</ul></Callout>
      )}
    </div>
  );
}

function Provenance({ run }: { run: Run }) {
  const snap = run.plan_snapshot?._plan ?? {};
  const env = run.environment ?? {};
  return (
    <div className="stack loose">
      <div className="grid-2">
        <div className="card card-pad">
          <h3 style={{ marginBottom: 10 }}>Execution</h3>
          <dl className="kv">
            <dt>Status</dt><dd><StatusBadge run={run} /></dd>
            <dt>Sandbox</dt><dd>{run.sandbox?.label ?? "—"}<div className="small muted">{run.sandbox?.description}</div></dd>
            <dt>Code origin</dt><dd>{run.code_origin === "template" ? "Generated from a vetted template (shown in Code)" : "Supplied with the paper (uploaded)"}</dd>
            <dt>Command</dt><dd className="mono">{run.command}</dd>
            <dt>Started</dt><dd>{fmtDate(run.started_at)}</dd>
            <dt>Duration</dt><dd>{run.duration_s ? `${run.duration_s.toFixed(1)} s` : "—"}</dd>
            {run.sandbox?.limits && <><dt>Limits</dt><dd className="small">{run.sandbox.limits.timeout_s}s wall clock · {run.sandbox.limits.memory_mb} MB memory · {run.sandbox.limits.cpu_s}s CPU</dd></>}
          </dl>
        </div>
        <div className="card card-pad">
          <h3 style={{ marginBottom: 10 }}>Plan & parameters</h3>
          <dl className="kv">
            <dt>Plan</dt><dd>{snap.title} <span className="subtle">v{snap.version}</span></dd>
            <dt>Plan hash</dt><dd className="mono small" title={run.plan_hash}>{run.plan_hash?.slice(0, 20)}…</dd>
            <dt>Seed</dt><dd>{String(run.params?.seed ?? (run.params?.options as Record<string, unknown> | undefined)?.seed ?? "not applicable (deterministic)")}</dd>
            <dt>Language model</dt><dd>{run.provider?.name ? `${run.provider.name} / ${run.provider.model}` : "none"}</dd>
            <dt>Environment</dt><dd className="small">Python {env.python} · {env.platform}<div className="muted">{Object.entries(env.packages ?? {}).map(([k, v]) => `${k} ${v}`).join(" · ")}</div></dd>
          </dl>
        </div>
      </div>
      <div className="stack tight">
        <h3>Inputs</h3>
        <div className="table-wrap"><table className="table compact">
          <thead><tr><th>File</th><th>Role</th><th>Version</th><th className="num">Size</th><th>SHA-256</th></tr></thead>
          <tbody>{run.inputs.map((i) => <tr key={i.file_id + i.path}><td className="mono">{i.path}</td><td>{i.role}</td><td>v{i.version}</td><td className="num">{i.size_bytes.toLocaleString()} B</td><td className="mono small" title={i.sha256}>{i.sha256.slice(0, 24)}…</td></tr>)}</tbody>
        </table></div>
      </div>
      {!!run.citations?.length && (
        <div className="stack tight">
          <h3>Sources</h3>
          <div className="row wrap"><Sources sources={run.citations} max={8} /></div>
        </div>
      )}
      {!!run.limitations?.length && (
        <div className="stack tight">
          <h3>Known limitations</h3>
          <ul className="clean">{run.limitations.map((l, i) => <li key={i}>{l}</li>)}</ul>
        </div>
      )}
    </div>
  );
}

export function RunView({ run, compact = false }: { run: Run; compact?: boolean }) {
  const [tab, setTab] = useState<"results" | "code" | "logs" | "provenance">("results");
  const active = run.status === "queued" || run.status === "running";
  return (
    <div className="stack loose">
      {active && (
        <div className="card card-pad row" style={{ gap: 14 }}>
          <Spinner large />
          <div className="grow">
            <strong>{run.status === "queued" ? "Waiting for a free worker…" : "Running in the sandbox…"}</strong>
            <div className="small muted">The approved code runs in an isolated process with no network access and time and memory limits. This page updates automatically.</div>
          </div>
        </div>
      )}
      {run.status === "failed" && (
        <div className="callout bad" role="alert"><Icon name="alert" className="ic" /><div className="grow">
          <strong>{run.error?.message || "The run failed."}</strong>
          {run.error?.hint && <div className="small" style={{ marginTop: 2 }}>{run.error.hint}</div>}
          <div className="row" style={{ marginTop: 8 }}>
            <button className="btn sm" onClick={() => setTab("logs")}><Icon name="list" size={14} />View logs</button>
            {run.plan_id && run.project && <Link className="btn sm" to={`/${run.project.kind === "paper" ? "papers" : "datasets"}/${run.project_id}?plan=${run.plan_id}`}><Icon name="edit" size={14} />Edit the plan</Link>}
          </div>
        </div></div>
      )}
      {run.status === "not_executed" && (
        <Callout tone="neutral" icon="lock" title="This run was not executed (safe demo mode)">
          <div className="small">{run.error?.hint}</div>
          <div className="small" style={{ marginTop: 4 }}>The plan and the exact code that would run are recorded below. No results are shown because nothing ran.</div>
        </Callout>
      )}
      {!active && (
        <>
          <Tabs value={tab} onChange={setTab} tabs={[
            { key: "results", label: "Results", icon: "layers" },
            { key: "code", label: "Code", icon: "code" },
            { key: "logs", label: "Logs", icon: "list" },
            { key: "provenance", label: "Provenance", icon: "shield" },
          ]} />
          {tab === "results" && (run.status === "succeeded" ? <ResultsBody run={run} /> : run.kind === "reproduction" ? <ComparisonPanel run={run} /> :
            <div className="small muted">No results: the run did not complete.</div>)}
          {tab === "code" && (
            <div className="stack tight">
              <div className="row between wrap small muted">
                <span>{run.code_origin === "template" ? "This is the exact script that ran. Comments in [brackets] show the evidence behind each step." : "Code supplied with the paper (read-only)."}</span>
                <button className="btn xs" onClick={() => navigator.clipboard?.writeText(run.code)}>Copy</button>
              </div>
              <CodeView code={run.code} maxHeight={compact ? 420 : 640} />
            </div>
          )}
          {tab === "logs" && <pre className="logs">{run.logs || "(no output)"}</pre>}
          {tab === "provenance" && <Provenance run={run} />}
        </>
      )}
    </div>
  );
}
