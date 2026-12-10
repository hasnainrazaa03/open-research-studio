import { useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api } from "../../api";
import { displayTitle, useAppName, useCrumbs, useProjects } from "../../context";
import { SourceProvider } from "../../components/Evidence";
import { Icon } from "../../components/Icon";
import { ProjectNotes } from "../../components/Notes";
import { NextStep, ProjectTitle, type Fact } from "../../components/ProjectHeader";
import { StatusBadge, VerdictBadge } from "../../components/RunView";
import { LoadError, ConfirmDialog, EmptyState, ErrorBox, fmtBytes, fmtDate, focusProcessing, Loading, Tabs } from "../../components/ui";
import { useAsyncAction, useDocumentTitle, useResource } from "../../hooks";
import type { PaperState } from "../../types";
import GuideTab from "./Guide";
import MaterialsTab from "./Materials";
import ReproduceTab from "./Reproduce";
import WalkthroughTab from "./Walkthrough";

type Tab = "materials" | "walkthrough" | "guide" | "reproduce" | "runs" | "notes";

const STAGES = [
  { key: "extract", label: "Extract text from the PDF (sandboxed)" },
  { key: "profile", label: "Profile the attached dataset (sandboxed)" },
  { key: "walkthrough", label: "Build the source-linked walkthrough" },
  { key: "guide", label: "Draft the replication guide" },
];

export function ProcessingPanel({ state, onRetry }: { state: PaperState; onRetry: () => void }) {
  const proc = state.project.state.processing;
  if (!proc) return null;
  if (proc.status === "error") {
    return (
      <div className="callout bad" role="alert"><Icon name="alert" className="ic" /><div className="grow">
        <strong>{proc.error?.message ?? "Processing failed."}</strong>
        {proc.error?.hint && <div className="small">{proc.error.hint}</div>}
        <div className="row" style={{ marginTop: 8 }}><button className="btn sm" onClick={onRetry}><Icon name="refresh" size={14} />Try again</button></div>
      </div></div>
    );
  }
  if (proc.status !== "running") return null;
  const stages = STAGES.filter((s) => s.key !== "profile" || state.materials.has_data);
  const idx = stages.findIndex((s) => s.key === proc.stage);
  return (
    <div className="card card-pad stack" id="processing-status" tabIndex={-1}>
      <div className="row"><span className="spinner" /><strong>{proc.stage === "queued" ? "Waiting to start…" : "Preparing your project…"}</strong><span className="small muted">{proc.detail}</span></div>
      <div className="progress-steps">
        {stages.map((s, i) => (
          <div key={s.key} className={`progress-step${i < idx ? " done" : i === idx ? " current" : ""}`}>
            <span className="mark">{i < idx ? <Icon name="check" size={11} stroke={3} /> : i === idx ? <span className="spinner" style={{ width: 10, height: 10, borderWidth: 1.5 }} /> : null}</span>{s.label}
          </div>
        ))}
      </div>
    </div>
  );
}

/** The single recommended next action for a paper study, with the progress facts behind it. */
function PaperNext({ s, tab, planId, setTab, openPlan }: { s: PaperState; tab: Tab; planId: string | null; setTab: (t: Tab) => void; openPlan: (id: string) => void }) {
  const proc = s.project.state.processing;
  if (proc?.status === "running" || proc?.status === "error" || !s.walkthrough) return null;
  const g = s.guide?.summary;
  const gaps = s.walkthrough.counts.missing ?? 0;
  const targetOf = (planId: string | null | undefined) => s.plans.find((p) => p.id === planId)?.data?.target;
  const matched = new Set(Object.entries(s.results ?? {}).filter(([, x]) => x.verdict === "matched").map(([id]) => id));
  const supported = s.targets.filter((t) => t.supported);
  const facts: Fact[] = [];
  if (gaps) facts.push({ label: `${gaps} detail${gaps > 1 ? "s" : ""} missing from the paper`, tone: "warn" });
  if (g) facts.push({ label: `${g.reviewed} of ${g.n_steps} guide steps reviewed`, tone: g.reviewed ? "ok" : undefined });
  if (g?.needs_decision) facts.push({ label: `${g.needs_decision} guide step${g.needs_decision > 1 ? "s" : ""} need${g.needs_decision > 1 ? "" : "s"} a decision`, tone: "warn" });
  if (g?.blocked) facts.push({ label: `${g.blocked} step${g.blocked > 1 ? "s" : ""} blocked`, tone: "bad" });
  if (!s.materials.has_data) facts.push({ label: "No dataset attached", tone: "bad" });
  facts.push({ label: `${matched.size} of ${s.targets.length} results matched`, tone: matched.size ? "ok" : undefined });

  const btn = (label: string, onClick: () => void, primary = true) => <button key={label} className={`btn sm${primary ? " paper" : ""}`} onClick={onClick}>{label}</button>;
  const planBtn = (label: string, id: string) => (tab === "reproduce" && planId === id ? null : btn(label, () => openPlan(id)));
  const go = (t: Tab, label: string, primary = true) => (tab === t ? null : btn(label, () => setTab(t), primary));
  const latestPlan = s.plans[0];
  const latestRun = s.runs.find((r) => !r.is_variant);
  const label = (planId?: string | null) => targetOf(planId)?.label ?? "this result";

  const authorsRun = latestRun?.code_origin === "uploaded";
  if (latestRun?.status === "failed" && latestRun.plan_id && authorsRun) {
    return <NextStep facts={facts} title={`The authors' code for ${label(latestRun.plan_id)} stopped with an error`}
      action={<><Link className="btn sm paper" to={`/runs/${latestRun.id}`}>Open the run</Link>{go("reproduce", "Rebuild it from the paper", false)}</>}>
      The run page shows the error and what the script printed. Fix the script and upload it again, or rebuild the analysis from the paper's description.</NextStep>;
  }
  if (latestRun?.status === "failed" && latestRun.plan_id) {
    return <NextStep facts={facts} title={`The last run for ${label(latestRun.plan_id)} failed — check the plan`} action={planBtn("Open the plan", latestRun.plan_id)}>
      The run page shows the error and the log. A column choice or filter in the plan is the usual cause.</NextStep>;
  }
  if (latestPlan?.status === "draft") {
    return <NextStep facts={facts} title={`Review and approve the plan for ${label(latestPlan.id)}`} action={planBtn("Review the plan", latestPlan.id)}>
      Check the sample, the researcher decisions and the values to compare. Nothing runs until you approve it.</NextStep>;
  }
  if (latestPlan?.status === "approved" && !s.runs.some((r) => r.plan_id === latestPlan.id)) {
    return <NextStep facts={facts} title={`Run the approved plan for ${label(latestPlan.id)}`} action={planBtn("Open the plan", latestPlan.id)}>
      It runs in the sandbox with no network access, then the result is compared with the paper.</NextStep>;
  }
  if (!s.materials.has_data) {
    return <NextStep facts={facts} title="Attach the paper's data to reproduce a result" action={<>{go("walkthrough", "Read the walkthrough", false)}{go("materials", "Add data")}</>}>
      The walkthrough and the guide work without data. Reproducing a table needs the dataset the authors used.</NextStep>;
  }
  if (!s.runs.length) {
    return <NextStep facts={facts} title="Choose a result to reproduce"
      action={<>{g?.needs_decision ? go("guide", "Settle open decisions", false) : null}{go("reproduce", "Choose a result")}</>}>
      {g?.needs_decision ? `The paper leaves ${g.needs_decision} choice${g.needs_decision > 1 ? "s" : ""} open. Settle them in the guide and they pre-fill every reproduction plan.` : "Pick a table or figure. You review the plan before anything runs."}</NextStep>;
  }
  const v = latestRun?.verdict;
  // The run before the latest one for the same result, if any: comparing them shows what a change did.
  const prevSame = latestRun?.status === "succeeded" ? s.runs.filter((r) => r.id !== latestRun.id && !r.is_variant).find((r) => r.status === "succeeded" && r.code_origin === latestRun.code_origin && targetOf(r.plan_id)?.id === targetOf(latestRun.plan_id)?.id) : undefined;
  if (latestRun && latestRun.plan_id && (v === "partial" || v === "not_matched")) {
    return <NextStep facts={facts} title={`${label(latestRun.plan_id)} ${v === "partial" ? "partly matched" : "did not match"} — find what explains it`}
      action={<><Link className="btn sm" to={`/runs/${latestRun.id}`}>Open the run</Link>{prevSame && <Link className="btn sm" to={`/runs/compare?a=${prevSame.id}&b=${latestRun.id}`}>Compare with the previous run</Link>}{planBtn("Change a decision", latestRun.plan_id)}</>}>
      The run lists likely causes. Try the other option for a researcher decision, then run the plan again.</NextStep>;
  }
  if (latestRun && latestRun.plan_id && authorsRun && latestRun.status === "succeeded") {
    return <NextStep facts={facts} title={`Compare the authors' output for ${label(latestRun.plan_id)} with the paper`}
      action={<><Link className="btn sm paper" to={`/runs/${latestRun.id}`}>Open the run</Link>{go("reproduce", "Rebuild it from the paper", false)}</>}>
      The authors' code ran; what it printed is in the run's log and is not compared automatically. Rebuild the analysis from the paper's description to get a verdict.</NextStep>;
  }
  if (latestRun && latestRun.plan_id && authorsRun && latestRun.status === "not_executed") {
    return <NextStep facts={facts} title={`The authors' code for ${label(latestRun.plan_id)} was not run`}
      action={<><Link className="btn sm paper" to="/settings">Check Docker in Settings</Link>{go("reproduce", "Rebuild it from the paper", false)}</>}>
      Code uploaded with a paper runs only in a Docker container. Settings & privacy says what is missing.</NextStep>;
  }
  if (latestRun && latestRun.plan_id && v === "could_not_check" && latestRun.status === "succeeded") {
    return <NextStep facts={facts} title={`Add reported values so ${label(latestRun.plan_id)} can be checked`} action={planBtn("Open the plan", latestRun.plan_id)}>
      The run finished, but there was nothing to compare it with.</NextStep>;
  }
  const left = supported.filter((t) => !matched.has(t.id)).length;
  if (left > 0) {
    return <NextStep facts={facts} title={`Reproduce another result (${left} left)`} action={go("reproduce", "Choose a result")}>
      Only results checked one by one count as reproduced.</NextStep>;
  }
  return <NextStep facts={facts} title="Every supported result matched"
    action={<Link className="btn sm paper" to={`/papers/${s.project.id}/report`}>Open the project report</Link>}>
    Claims in the text, and results not detected as tables or figures, have not been checked.</NextStep>;
}

export default function PaperProject() {
  const { id } = useParams();
  const [params, setParams] = useSearchParams();
  const nav = useNavigate();
  const { reload: reloadProjects } = useProjects();
  const st = useResource<PaperState>(`/api/papers/${id}`, (d) => d.project.state.processing?.status === "running" ||
    d.runs.some((r) => r.status === "queued" || r.status === "running"));
  useDocumentTitle(st.data?.project.title, useAppName());
  useCrumbs([{ label: "Paper studies", to: "/papers" }, { label: st.data ? displayTitle(st.data.project) : st.error ? "Not available" : "Loading…" }]);
  const tab = (params.get("tab") as Tab) || (params.get("plan") ? "reproduce" : "walkthrough");
  // Choosing a tab opens its main view (on Reproduce: the list of results, not the plan that was open).
  const setTab = (t: Tab, byKeys = false) => setParams((p) => { p.set("tab", t); p.delete("plan"); return p; }, { replace: byKeys });
  const [deleting, setDeleting] = useState(false);
  const del = useAsyncAction();
  const retry = useAsyncAction();

  if (st.error) return <div className="page"><LoadError error={st.error} onRetry={st.reload} back={{ to: "/papers", label: "Back to paper studies" }} /></div>;
  if (!st.data) return <div className="page"><Loading label="Loading project…" /></div>;
  const s = st.data;
  const p = s.project;
  const ready = !!s.walkthrough;
  const proc = p.state.processing;
  const g = s.guide?.summary;

  return (
    <SourceProvider projectId={p.id}>
      <div className="page paper-ctx">
        {p.is_sample && <div className="sample-banner"><Icon name="flask" />Sample project — a fictional paper with simulated data. Everything here runs for real, but the "findings" are not research results.</div>}
        <div className="page-head">
          <div className="grow">
            <div className="eyebrow paper"><Icon name="paperCheck" size={14} />Paper study</div>
            <ProjectTitle project={p} onSaved={st.reload} />
            <div className="page-meta">
              {s.document && <span><Icon name="paper" size={13} /> {s.document.file_name} · {s.document.n_pages} pages</span>}
              {s.materials.data && <span><Icon name="table" size={13} /> {s.materials.data.name}</span>}
              {s.materials.code.length > 0 && <span><Icon name="code" size={13} /> {s.materials.code.length} code file{s.materials.code.length > 1 ? "s" : ""}</span>}
              <span>Created {fmtDate(p.created_at)}</span>
            </div>
          </div>
          <div className="row">
            <Link className="btn sm" to={`/papers/${p.id}/report`}><Icon name="paper" size={14} />Report</Link>
            <Link className="btn sm" to={`/papers/${p.id}/reproducibility`}><Icon name="shield" size={14} />Reproducibility exports</Link>
            <a className="btn sm" href={`/api/projects/${p.id}/export`}><Icon name="download" size={14} />Export project</a>
            <button className="btn sm danger" onClick={() => setDeleting(true)}><Icon name="trash" size={14} />Delete</button>
          </div>
        </div>

        <ProcessingPanel state={s} onRetry={() => retry.run(async () => { await api.post(`/api/projects/${p.id}/process`); await st.reload(); focusProcessing(); })} />
        <ErrorBox error={retry.error} />

        <PaperNext s={s} tab={tab} planId={params.get("plan")} setTab={setTab} openPlan={(pid) => setParams((q) => { q.set("tab", "reproduce"); q.set("plan", pid); return q; })} />

        <div style={{ marginTop: proc?.status === "running" || proc?.status === "error" ? 18 : 0 }}>
          <Tabs value={tab} onChange={setTab} tabs={[
            { key: "walkthrough", label: "Walkthrough", step: 1, done: ready },
            { key: "guide", label: "Replication guide", step: 2, done: !!g && g.reviewed > 0 },
            { key: "reproduce", label: "Reproduce", step: 3, done: s.runs.some((r) => r.verdict === "matched") },
            { key: "runs", label: "Runs", count: s.runs.length },
            { key: "materials", label: "Materials", count: s.files.length },
            { key: "notes", label: "Notes", count: s.n_notes },
          ]} />
        </div>

        {tab === "materials" && <MaterialsTab state={s} reload={st.reload} />}
        {tab === "notes" && <ProjectNotes projectId={p.id} kind="paper" onChanged={() => void st.reload()}
          refs={[...s.runs.map((r) => ({ kind: "run" as const, id: r.id, label: `Run #${r.id.slice(0, 6)} · ${fmtDate(r.created_at)} · ${r.title}` })),
                 ...s.plans.map((x) => ({ kind: "plan" as const, id: x.id, label: `Plan v${x.version} · ${x.title}` }))]} />}
        {tab !== "materials" && tab !== "runs" && tab !== "notes" && !ready && proc?.status !== "running" && (
          <div className="card"><EmptyState icon="paper" title={s.files.some((f) => f.role === "paper") ? "The walkthrough is not ready" : "Add the paper to begin"}
            action={<button className="btn paper" onClick={() => setTab("materials")}>Go to materials</button>}>
            {s.files.some((f) => f.role === "paper") ? "Processing did not finish. Check the message above or re-run processing from Materials." : "Upload the paper PDF under Materials. Supplementary data, code and codebooks are optional but improve the guide."}
          </EmptyState></div>
        )}
        {tab !== "materials" && tab !== "runs" && tab !== "notes" && !ready && proc?.status === "running" && <Loading label="The walkthrough will appear here when processing finishes…" />}
        {tab === "walkthrough" && ready && <WalkthroughTab state={s} onGoTo={(t) => setTab(t as Tab)} />}
        {tab === "guide" && ready && <GuideTab state={s} reload={st.reload} />}
        {tab === "reproduce" && ready && <ReproduceTab state={s} reload={st.reload} planId={params.get("plan")}
          setPlanId={(pid) => setParams((q) => { q.set("tab", "reproduce"); if (pid) q.set("plan", pid); else q.delete("plan"); return q; })} />}
        {tab === "runs" && (
          s.runs.length === 0 ? <div className="card"><EmptyState icon="play" title="No runs yet" action={ready ? <button className="btn paper" onClick={() => setTab("reproduce")}>Choose a result to reproduce</button> : undefined}>Reproduction runs appear here after you approve a plan.</EmptyState></div> : (
            <div className="table-wrap">
              <table className="table">
                <thead><tr><th>Run</th><th>Status</th><th>Comparison</th><th>Sandbox</th><th>Started</th></tr></thead>
                <tbody>{s.runs.map((r) => (
                  <tr key={r.id} className="clickable" onClick={() => nav(`/runs/${r.id}`)}>
                    <td><Link to={`/runs/${r.id}`}>{r.title}</Link></td><td><StatusBadge run={r} /></td><td><VerdictBadge verdict={r.verdict} /></td>
                    <td className="small muted">{r.status === "not_executed" ? "Not executed" : r.sandbox?.label}</td><td className="small subtle nowrap">{fmtDate(r.created_at)}</td>
                  </tr>))}</tbody>
              </table>
            </div>
          )
        )}

        {deleting && (
          <ConfirmDialog title="Delete this project?" danger confirmLabel="Delete project and files" busy={del.busy} onCancel={() => setDeleting(false)}
            onConfirm={() => del.run(async () => { await api.del(`/api/projects/${p.id}`); reloadProjects(); nav("/workspace"); })}>
            This permanently deletes <strong>{p.title}</strong>, its {s.files.length} files ({fmtBytes(s.files.reduce((a, f) => a + f.size_bytes, 0))}), walkthrough, guide, plans, notes and all run outputs from this machine.
            <ErrorBox error={del.error} />
          </ConfirmDialog>
        )}
      </div>
    </SourceProvider>
  );
}
