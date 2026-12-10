import { useRef, useState, type ReactNode } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api } from "../../api";
import { displayTitle, useAppName, useCrumbs, useProjects } from "../../context";
import { CompareWith } from "../../components/CompareWith";
import { Icon } from "../../components/Icon";
import { PlanStatus } from "../../components/PlanCommon";
import { ProjectNotes } from "../../components/Notes";
import { NextStep, ProjectTitle, type Fact } from "../../components/ProjectHeader";
import { ExportMenu, RunView, SandboxBadge, StatusBadge } from "../../components/RunView";
import { LoadError, ConfirmDialog, Dropzone, EmptyState, ErrorBox, fmtBytes, fmtDate, focusProcessing, Loading, Tabs, UploadProgress } from "../../components/ui";
import { useAsyncAction, useDocumentTitle, useHealth, useResource } from "../../hooks";
import type { DatasetState, PlanRec, Run } from "../../types";
import AnalysisPlanEditor from "./AnalysisPlan";
import { ProfileView, RawDataView } from "./Profile";
import QuestionStep from "./Question";

type Step = "profile" | "question" | "plan" | "results" | "notes";
type Go = (k: Step, extra?: Record<string, string>) => void;

function RunPanel({ runId }: { runId: string }) {
  const run = useResource<Run>(`/api/runs/${runId}`, (r) => r.status === "queued" || r.status === "running");
  if (run.error) return <ErrorBox error={run.error} />;
  if (!run.data) return <Loading />;
  const r = run.data;
  return (
    <div className="stack">
      <div className="row between wrap">
        <div><h2>{r.title}</h2><div className="row wrap" style={{ gap: 6, marginTop: 6 }}><StatusBadge run={r} /><SandboxBadge run={r} /><span className="small subtle">{fmtDate(r.created_at)}</span>
          <Link className="small" to={`/runs/${r.id}`}>Open full run page</Link></div></div>
        {r.status !== "queued" && r.status !== "running" && <div className="stack tight" style={{ alignItems: "flex-end" }}><ExportMenu run={r} /><CompareWith run={r} /></div>}
      </div>
      <RunView run={r} compact />
    </div>
  );
}

/** Upload a new version of the dataset. The original stays stored; plans made for it are flagged, not changed. */
function ReplaceDataFile({ projectId, current, busy, onOpen, onDone }: {
  projectId: string; current: { name: string; version: number }; busy: boolean; onOpen: () => Promise<void>; onDone: () => Promise<void>;
}) {
  const input = useRef<HTMLInputElement>(null);
  const health = useHealth();
  const [file, setFile] = useState<File | null>(null);
  const [fraction, setFraction] = useState<number | null>(null);
  const [notice, setNotice] = useState("");
  const abort = useRef<AbortController | null>(null);
  const act = useAsyncAction();
  const limitMb = health?.limits.max_upload_mb ?? 50;
  const tooBig = !!file && file.size > limitMb * 1024 * 1024;
  return (
    <>
      <button className="btn sm ghost" disabled={busy} title={busy ? "Wait until the current file has been profiled" : undefined}
        onClick={() => input.current?.click()}><Icon name="upload" size={14} />Replace file</button>
      {notice && <span className="small" role="status">{notice}</span>}
      <input ref={input} type="file" hidden accept=".csv,.tsv,.xlsx,.parquet" aria-label="New data file"
        onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) { setNotice(""); void onOpen(); setFile(f); } }} />
      {file && (
        <ConfirmDialog title="Replace the data file?" confirmLabel={fraction !== null ? "Uploading…" : "Upload new version"} busy={act.busy || tooBig}
          onCancel={() => { if (act.busy) abort.current?.abort(); else setFile(null); }}
          onConfirm={() => act.run(async () => {
            setFraction(0);
            abort.current = new AbortController();
            try {
              const res = await api.upload<{ version: number; identical_to_current?: boolean }>(projectId, "data", file, true, setFraction, abort.current.signal);
              await onDone();
              setNotice(res.identical_to_current ? `That file is identical to version ${res.version}; nothing changed.` : `Version ${res.version} uploaded; profiling it now.`);
              setFile(null);
            } finally { setFraction(null); abort.current = null; }
          })}>
          <p className="small" style={{ marginTop: 0 }}>“{file.name}” becomes the project's current data{file.name === current.name ? ` (a new version of ${current.name})` : ""} and is profiled again. The file in use now (version {current.version}) stays stored unchanged.</p>
          <p className="small">Plans and runs made with the current file keep using it, so past results stay reproducible. Plans are flagged so you can update them to the new version and review them.</p>
          {tooBig && <div className="callout bad small"><Icon name="alert" className="ic" /><div>{file.name} is {fmtBytes(file.size)}, larger than the {limitMb} MB upload limit. Upload a smaller extract.</div></div>}
          {fraction !== null && <UploadProgress name={file.name} fraction={fraction} />}
          {fraction !== null && <div className="tiny subtle">Cancel stops the upload; nothing is stored.</div>}
          <ErrorBox error={act.error} />
        </ConfirmDialog>
      )}
    </>
  );
}

/** The single recommended next action for a dataset project, with the facts behind it. */
/** The researcher's own plans and runs, newest first: sweep variants are shown beside their plan, never as "latest". */
function ownWork(s: DatasetState) {
  const variant = new Set(s.plans.filter((x) => x.data?.variant_of && x.data?.sweep_choice).map((x) => x.id));
  return { ownPlans: s.plans.filter((x) => !variant.has(x.id)), ownRuns: s.runs.filter((r) => !r.plan_id || !variant.has(r.plan_id)) };
}

function DatasetNext({ s, step, planId, go }: { s: DatasetState; step: Step; planId: string | null; go: Go }) {
  const { ownPlans, ownRuns } = ownWork(s);
  const proc = s.project.state.processing;
  if (proc?.status === "running") return <NextStep busy title={proc.stage === "queued" ? "Waiting to profile the data" : "Profiling the data"}>{proc.detail}. The file is read in an isolated worker; the original is never changed.</NextStep>;
  if (!s.profile) return null;
  const pr = s.profile;
  const crit = pr.warnings.filter((w) => w.severity === "critical").length;
  const warn = pr.warnings.filter((w) => w.severity === "warning").length;
  const corrected = pr.columns.filter((c) => c.kind_source === "user" && !c.kind_note).length;
  const approved = ownPlans.filter((p) => p.status === "approved").length;  // your own plans, not sweep variants
  const done = ownRuns.filter((r) => r.status === "succeeded").length;
  const facts: Fact[] = [{ label: `${pr.overview.n_rows.toLocaleString()} rows · ${pr.overview.n_columns} columns` }];
  if (crit) facts.push({ label: `${crit} important data issue${crit > 1 ? "s" : ""}`, tone: "bad" });
  if (warn) facts.push({ label: `${warn} data warning${warn > 1 ? "s" : ""}`, tone: "warn" });
  if (corrected) facts.push({ label: `${corrected} type${corrected > 1 ? "s" : ""} corrected`, tone: "info" });
  if (s.assessments.length) facts.push({ label: `${s.assessments.length} question${s.assessments.length > 1 ? "s" : ""} checked` });
  if (approved) facts.push({ label: `${approved} plan${approved > 1 ? "s" : ""} approved`, tone: "ok" });
  if (done) facts.push({ label: `${done} analys${done > 1 ? "es" : "is"} run`, tone: "ok" });
  const nVariants = s.plans.length - ownPlans.length;
  if (nVariants) facts.push({ label: `${nVariants} sweep variant${nVariants > 1 ? "s" : ""}` });

  const btn = (label: string, target: Step, extra?: Record<string, string>, primary = true): ReactNode =>
    target === step && (!extra || (target === "plan" && extra.plan === (planId ?? ownPlans[0]?.id))) ? null : <button key={label} className={`btn sm${primary ? " dataset" : ""}`} onClick={() => go(target, extra)}>{label}</button>;
  const latest = ownPlans[0];
  const latestRun = ownRuns[0];
  const lastQ = s.assessments[0];

  const stale = latest && s.data_file && (latest.data as { data?: { file_id?: string } })?.data?.file_id && (latest.data as { data: { file_id: string } }).data.file_id !== s.data_file.file_id;
  if (stale) {
    return <NextStep facts={facts} title="The data file changed — update the latest plan" action={btn("Review the plan", "plan", { plan: latest.id })}>
      The plan was made for an earlier version of the file. Update it to the new version and review it before running.</NextStep>;
  }
  if (latestRun?.status === "failed") {
    return <NextStep facts={facts} title="The last analysis failed — adjust the plan" action={btn("Open the plan", "plan", latestRun.plan_id ? { plan: latestRun.plan_id } : undefined)}>
      The run page shows the error and the log. Most failures come from a filter or column choice that leaves too few rows.</NextStep>;
  }
  if (latest?.status === "draft") {
    return <NextStep facts={facts} title="Review and approve the analysis plan" action={btn("Review the plan", "plan", { plan: latest.id })}>
      Check the variables, the data-preparation decisions and the code. Nothing runs until you approve it.</NextStep>;
  }
  if (latest?.status === "approved" && !s.runs.some((r) => r.plan_id === latest.id)) {
    return <NextStep facts={facts} title="Run the approved plan" action={btn("Open the plan", "plan", { plan: latest.id })}>
      It runs in the sandbox with no network access; results appear here in a few seconds.</NextStep>;
  }
  if (!s.assessments.length && !ownRuns.length) {
    return <NextStep facts={facts} title="Ask your first question" action={<>{step !== "profile" && btn("Review the profile", "profile", undefined, false)}{btn("Ask a question", "question")}</>}>
      {crit + warn ? "Look over the data-quality findings first: they decide which analyses are safe. " : ""}Check the column types too — you can correct any the profiler got wrong.</NextStep>;
  }
  if (lastQ && lastQ.answerable === "no" && !lastQ.plan_id) {
    return <NextStep facts={facts} title="Try a narrower question" action={btn("Ask another question", "question")}>
      The last question could not be answered with these columns. The assessment suggests what would make it answerable.</NextStep>;
  }
  return <NextStep facts={facts} title="Refine the analysis or follow up"
    action={<>{latestRun?.plan_id && btn("Edit the latest plan", "plan", { plan: latestRun.plan_id }, false)}{btn("Ask a follow-up question", "question")}</>}>
    Change a variable or filter and run the plan again, or ask a new question. Every run is kept.</NextStep>;
}

export default function DatasetProject() {
  const { id } = useParams();
  const [params, setParams] = useSearchParams();
  const nav = useNavigate();
  const { reload: reloadProjects } = useProjects();
  const st = useResource<DatasetState>(`/api/datasets/${id}`, (d) => d.project.state.processing?.status === "running" ||
    d.runs.some((r) => r.status === "queued" || r.status === "running"));
  useDocumentTitle(st.data?.project.title, useAppName());
  useCrumbs([{ label: "Datasets", to: "/datasets" }, { label: st.data ? displayTitle(st.data.project) : st.error ? "Not available" : "Loading…" }]);
  const [deleting, setDeleting] = useState(false);
  const del = useAsyncAction();
  const up = useAsyncAction();
  const [uploading, setUploading] = useState<{ name: string; fraction: number } | null>(null);
  const planId = params.get("plan");
  const plan = useResource<PlanRec>(planId ? `/api/plans/${planId}` : null);

  if (st.error) return <div className="page"><LoadError error={st.error} onRetry={st.reload} back={{ to: "/datasets", label: "Back to datasets" }} /></div>;
  if (!st.data) return <div className="page"><Loading label="Loading project…" /></div>;
  const s = st.data;
  const { ownPlans, ownRuns } = ownWork(s);
  const p = s.project;
  const proc = p.state.processing;
  const raw = params.get("step");
  // "data" was a separate step before raw rows moved into the profile; keep old links working.
  const step: Step = raw === "data" ? "profile" : (raw as Step) || (planId ? "plan" : s.runs.length ? "results" : "profile");
  const view = raw === "data" || params.get("view") === "raw" ? "raw" : "summary";
  const go = (k: Step, extra?: Record<string, string>, replace = false) => setParams((q) => {
    q.set("step", k);
    for (const key of ["view", "run", ...(k === "plan" ? [] : ["plan"])]) if (!extra || !(key in extra)) q.delete(key);
    for (const [a, b] of Object.entries(extra ?? {})) q.set(a, b);
    return q;
  }, { replace });
  const activePlan = planId ? s.plans.find((x) => x.id === planId) : ownPlans[0];
  const runId = params.get("run") ?? ownRuns[0]?.id;

  return (
    <div className="page dataset-ctx">
      {p.is_sample && <div className="sample-banner"><Icon name="flask" />{p.state?.extension_of ? "Sample project — an extension of the sample paper study: simulated data and a fictional paper. Analyses run for real; they are not research findings." : "Sample project — simulated data with deliberate quality problems. Analyses run for real on that sample; they are not findings about real districts."}</div>}
      <div className="page-head">
        <div className="grow">
          <div className="eyebrow dataset"><Icon name="database" size={14} />Dataset exploration</div>
          <ProjectTitle project={p} onSaved={st.reload} />
          {s.data_file && <div className="page-meta"><span><Icon name="table" size={13} />{s.data_file.name}</span><span>v{s.data_file.version} · {fmtBytes(s.data_file.size_bytes)}</span><span className="mono tiny" title={s.data_file.sha256}>sha256 {s.data_file.sha256.slice(0, 12)}…</span><span><Icon name="lock" size={13} />Stored unmodified</span><ReplaceDataFile projectId={p.id} current={{ name: s.data_file.name, version: s.data_file.version }} busy={proc?.status === "running"} onOpen={st.reload} onDone={st.reload} /></div>}
        </div>
        <div className="row">
          <Link className="btn sm" to={`/datasets/${p.id}/report`}><Icon name="paper" size={14} />Report</Link>
          <a className="btn sm" href={`/api/projects/${p.id}/export`}><Icon name="download" size={14} />Export project</a>
          <button className="btn sm danger" onClick={() => setDeleting(true)}><Icon name="trash" size={14} />Delete</button>
        </div>
      </div>

      {p.state?.extension_of && (() => {
        const e = p.state.extension_of;
        return (
          <div className="callout warn" style={{ marginBottom: 16 }} role="note"><Icon name="explore" className="ic" /><div className="grow">
            <strong>An extension of the reproduction of {e.target_label} in “{e.paper_title}”</strong>
            <div className="small">It starts from run {s.extension_source_exists === false ? e.run_id : <Link to={`/runs/${e.run_id}`}>{e.run_id}</Link>} ({e.verdict === "matched" ? "matched" : "partly matched"}{e.n_checked ? `: ${e.n_matched} of the ${e.n_checked} printed values that could be compared${e.n_rows && e.n_rows > e.n_checked ? `, out of ${e.n_rows}` : ""}` : ""}){s.extension_source_exists === false ? "; the paper project has since been deleted" : ""}. Results here go beyond the paper and are not part of the reproduction.
              {e.pending_plan ? " Its starting plan is drafted once the data is profiled." : ""}{e.plan_error ? ` The starting plan could not be drafted: ${e.plan_error}` : ""}</div>
          </div></div>
        );
      })()}
      {proc?.status === "error" && (
        <div className="callout bad" style={{ marginBottom: 16 }} role="alert"><Icon name="alert" className="ic" /><div className="grow">
          <strong>{proc.error?.message}</strong><div className="small">{proc.error?.hint}</div>
          {/* A problem in the file fails the same way every time: only a stopped or crashed worker is worth retrying. */}
          {["sandbox_unavailable", "interrupted"].includes(proc.error?.type ?? "") ? <>
            <div className="row" style={{ marginTop: 8 }}><button className="btn sm" onClick={() => up.run(async () => { await api.post(`/api/projects/${p.id}/process`); await st.reload(); focusProcessing(); })}><Icon name="refresh" size={14} />Try again</button></div>
          </> : ["runtime_error", "resource_limit", "internal"].includes(proc.error?.type ?? "") ? <>
            <div className="small" style={{ marginTop: 6 }}>Use “Replace file” above to upload a corrected version, or try again.</div>
            <div className="row" style={{ marginTop: 8 }}><button className="btn sm" onClick={() => up.run(async () => { await api.post(`/api/projects/${p.id}/process`); await st.reload(); focusProcessing(); })}><Icon name="refresh" size={14} />Try again</button></div>
          </> : <div className="small" style={{ marginTop: 6 }}>Use “Replace file” above to upload a corrected version.</div>}
        </div></div>
      )}

      <DatasetNext s={s} step={step} planId={planId} go={go} />

      <Tabs value={step} onChange={(k, byKeys) => go(k, undefined, byKeys)} tabs={[
        { key: "profile", label: "Profile", step: 1, done: !!s.profile },
        { key: "question", label: "Question", step: 2, done: s.assessments.length > 0 },
        { key: "plan", label: "Plan", step: 3, done: s.plans.some((x) => x.status === "approved") },
        { key: "results", label: "Results", step: 4, done: s.runs.some((r) => r.status === "succeeded") },
        { key: "notes", label: "Notes", count: s.n_notes },
      ]} />
      {step === "notes" && <ProjectNotes projectId={p.id} kind="dataset" onChanged={() => void st.reload()}
        refs={[...s.runs.map((r) => ({ kind: "run" as const, id: r.id, label: `Run #${r.id.slice(0, 6)} · ${fmtDate(r.created_at)} · ${r.title}` })),
               ...s.plans.map((x) => ({ kind: "plan" as const, id: x.id, label: `Plan v${x.version} · ${x.title}` }))]} />}

      {!s.profile && proc?.status !== "running" && step !== "notes" && (
        <div className="card card-pad stack">
          <EmptyState icon="upload" title={s.data_file ? `The profile of ${s.data_file.name} (version ${s.data_file.version}) is not available` : "Upload a dataset"}
            action={s.data_file && proc?.status !== "error" ? <button className="btn sm" disabled={up.busy} onClick={() => up.run(async () => { await api.post(`/api/projects/${p.id}/process`); await st.reload(); })}><Icon name="refresh" size={14} />Profile it again</button> : undefined}>
            {s.data_file ? "Profiling did not finish. Profile the file again, or upload a corrected file below." : "CSV, Excel (.xlsx) or Parquet. The file is stored unchanged and profiled in an isolated worker."}</EmptyState>
          <Dropzone accept=".csv,.tsv,.xlsx,.parquet" title={up.busy ? "Uploading…" : "Drop a data file here"} disabled={up.busy}
            onFiles={(f) => f[0] && up.run(async () => { const name = f[0].name; setUploading({ name, fraction: 0 }); try { await api.upload(p.id, "data", f[0], true, (fraction) => setUploading({ name, fraction })); await st.reload(); } finally { setUploading(null); } })} />
          {uploading && <UploadProgress name={uploading.name} fraction={uploading.fraction} />}
          <ErrorBox error={up.error} />
        </div>
      )}
      {!s.profile && proc?.status === "running" && step !== "notes" && <Loading label="The profile will appear here when it is ready…" />}

      {s.profile && step === "profile" && (
        <div className="stack loose">
          <div className="row between wrap">
            <div className="chips" role="group" aria-label="Profile view">
              <button className={`chip-toggle${view === "summary" ? " on" : ""}`} aria-pressed={view === "summary"} onClick={() => go("profile")}>Summary & columns</button>
              <button className={`chip-toggle${view === "raw" ? " on" : ""}`} aria-pressed={view === "raw"} onClick={() => go("profile", { view: "raw" })}>Raw rows</button>
            </div>
            {view === "summary" && <span className="small subtle">Inspect the raw rows if anything here looks surprising.</span>}
          </div>
          {view === "raw" ? <RawDataView profile={s.profile} onSeen={() => { void api.post(`/api/projects/${p.id}/seen`, { what: "raw_rows" }).catch(() => undefined); }} /> : (
            <ProfileView profile={s.profile} repairs={s.repairs} editing={{ projectId: p.id, kinds: s.column_kinds, onChanged: st.reload }}
              onRowsSeen={() => { void api.post(`/api/projects/${p.id}/seen`, { what: "finding_rows" }).catch(() => undefined); }} />
          )}
        </div>
      )}
      {s.profile && step === "question" && (
        <QuestionStep state={s} onAssessed={st.reload} onOpenPlan={(pid) => go("plan", { plan: pid })} />
      )}
      {s.profile && step === "plan" && (
        s.plans.length === 0 ? <div className="card"><EmptyState icon="list" title="No analysis plan yet" action={<button className="btn dataset" onClick={() => go("question")}>Ask a question</button>}>A plan is drafted when you check a question. You review and approve it before anything runs.</EmptyState></div> : (
          <div className="stack">
            {s.plans.length > 1 && (
              <div className="row wrap" style={{ gap: 6 }}>
                <span className="small muted">Plans:</span>
                {(() => {
                  // Your own plans first; sweep variants are reached from their plan's robustness sweep, so they do
                  // not crowd out the plans (the one open is shown).
                  const own = ownWork(s).ownPlans;
                  const variants = s.plans.filter((x) => !own.includes(x));
                  const first = own.slice(0, 8);
                  const shown = [...first, ...s.plans.filter((x) => x.id === activePlan?.id && !first.includes(x))];
                  const more = own.filter((x) => !shown.includes(x)).length;
                  const hiddenVariants = variants.filter((x) => !shown.includes(x)).length;
                  // Cut at a word. Where different titles would read the same, show the part where they differ.
                  const words = (t: string, n: number, fromEnd = false) => {
                    if (t.length <= n) return t;
                    return fromEnd ? "…" + t.slice(-n).replace(/^\S*\s+/, "") : t.slice(0, n).replace(/\s+\S*$/, "") + "…";
                  };
                  const cut = (t: string) => words(t, 47);
                  const first_label = (x: PlanRec) => {
                    // Compared with every title that would read the same: start where it differs from the nearest.
                    const clashes = shown.filter((y) => y !== x && y.title !== x.title && cut(y.title) === cut(x.title));
                    if (!clashes.length) return cut(x.title);
                    const at = Math.max(...clashes.map((y) => { let i = 0; while (i < x.title.length && x.title[i] === y.title[i]) i++; return i; }));
                    const from = Math.max(0, x.title.lastIndexOf(" ", Math.max(0, at - 12)));
                    return words(x.title, 18) + " " + words(x.title.slice(from).trim(), 28);
                  };
                  const firsts = shown.map(first_label);
                  // Still the same: number the plans (not the versions) by when each was first drafted, oldest first,
                  // so every version of a plan keeps its number, a new plan never renumbers older ones, and two plans
                  // asking one question are told apart.
                  const byId = new Map(s.plans.map((y) => [y.id, y]));
                  const rootOf = (y: PlanRec): PlanRec => {
                    let r = y; const seen = new Set<string>();
                    while (r.parent_id && byId.has(r.parent_id) && !seen.has(r.id)) { seen.add(r.id); r = byId.get(r.parent_id)!; }
                    return r;
                  };
                  // Numbered over every plan of the project asking the same question (the same whole title, not only
                  // the chips shown), so a number means "another plan for this question" and never depends on which
                  // plan is open or how many versions there are.
                  const label = (x: PlanRec) => {
                    const roots = [...new Set(s.plans.filter((y) => y.title === x.title).map((y) => rootOf(y)))]
                      .sort((a, b) => a.created_at.localeCompare(b.created_at) || a.id.localeCompare(b.id));
                    return roots.length > 1 ? `${firsts[shown.indexOf(x)]} (${roots.indexOf(rootOf(x)) + 1})` : firsts[shown.indexOf(x)];
                  };
                  return <>{shown.map((x) => (
                    <button key={x.id} className={`chip-toggle${(activePlan?.id === x.id) ? " on" : ""}`} aria-pressed={activePlan?.id === x.id} onClick={() => go("plan", { plan: x.id })} title={x.title}>
                      {label(x)} · v{x.version}
                    </button>
                  ))}{(more > 0 || hiddenVariants > 0) && <span className="small muted">{[more > 0 ? `and ${more} more plan${more === 1 ? "" : "s"} (open them from Results, or from the questions you asked)` : "", hiddenVariants > 0 ? `${more > 0 ? "" : "and "}${hiddenVariants}${hiddenVariants < variants.length ? " more" : ""} sweep variant${hiddenVariants === 1 ? "" : "s"} (in each plan's robustness sweep)` : ""].filter(Boolean).join("; ")}</span>}</>;
                })()}
              </div>
            )}
            {(() => {
              const pr = planId ? plan.data : undefined;
              if (planId && plan.error) return <div className="stack">
                <ErrorBox error={plan.error} />
                <div><button className="btn" onClick={() => setParams((q) => { q.delete("plan"); return q; })}><Icon name="chevleft" size={14} />Back to the plans</button></div>
              </div>;
              if (planId && !pr) return <Loading />;
              const target = pr ?? activePlan;
              if (!target) return null;
              return <PlanLoader key={target.id} planId={target.id} initial={pr} state={s}
                onChanged={(np) => { if (np.id !== planId) go("plan", { plan: np.id }); else plan.setData(np); void st.reload(); }}
                onRun={(r) => { void st.reload(); go("results", { run: r.id }); }} />;
            })()}
          </div>
        )
      )}
      {s.profile && step === "results" && (
        s.runs.length === 0 && !runId ? <div className="card"><EmptyState icon="play" title="No results yet" action={<button className="btn dataset" onClick={() => go(s.plans.length ? "plan" : "question")}>{s.plans.length ? "Review the plan" : "Ask a question"}</button>}>Approve and run an analysis plan to see charts, tables and a plain-language summary here.</EmptyState></div> : (
          <div className="stack loose">
            {runId && <RunPanel key={runId} runId={runId} />}
            <div className="stack tight">
              <h3>All runs in this project</h3>
              <div className="table-wrap"><table className="table">
                <thead><tr><th>Run</th><th>Status</th><th>Plan</th><th>Started</th></tr></thead>
                <tbody>{s.runs.map((r) => {
                  const pl = s.plans.find((x) => x.id === r.plan_id);
                  const on = r.id === runId;
                  return (<tr key={r.id} className={`clickable${on ? " selected" : ""}`} onClick={() => go("results", { run: r.id })} aria-selected={on}>
                    <td><button className="linklike" style={{ textAlign: "left" }} onClick={(e) => { e.stopPropagation(); go("results", { run: r.id }); }}>{r.title}</button>{on && <span className="small subtle"> · shown above</span>}</td>
                    <td><StatusBadge run={r} /></td>
                    <td>{pl ? <PlanStatus plan={pl} /> : "—"}</td><td className="small subtle nowrap">{fmtDate(r.created_at)}</td></tr>);
                })}</tbody>
              </table></div>
            </div>
          </div>
        )
      )}

      {deleting && (
        <ConfirmDialog title="Delete this project?" danger confirmLabel="Delete project and files" busy={del.busy} onCancel={() => setDeleting(false)}
          onConfirm={() => del.run(async () => { await api.del(`/api/projects/${p.id}`); reloadProjects(); nav("/workspace"); })}>
          This permanently deletes <strong>{p.title}</strong>, its uploaded file, profile, plans, notes and all run outputs from this machine.
          <ErrorBox error={del.error} />
        </ConfirmDialog>
      )}
    </div>
  );
}

function PlanLoader({ planId, initial, state, onChanged, onRun }: { planId: string; initial?: PlanRec; state: DatasetState; onChanged: (p: PlanRec) => void; onRun: (r: { id: string }) => void }) {
  const res = useResource<PlanRec>(initial ? null : `/api/plans/${planId}`);
  const p = initial ?? res.data;
  if (res.error) return <ErrorBox error={res.error} />;
  if (!p) return <Loading />;
  return <AnalysisPlanEditor initial={p} state={state} onChanged={onChanged} onRun={onRun} />;
}
