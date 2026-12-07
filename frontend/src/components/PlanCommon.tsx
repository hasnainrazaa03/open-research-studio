import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, isStale, type ApiError } from "../api";
import { useAsyncAction } from "../hooks";
import type { PlanRec, RunLite } from "../types";
import { CodeView } from "./CodeView";
import { Icon } from "./Icon";
import { Disclosure, ErrorBox, Spinner } from "./ui";

export function PlanStatus({ plan }: { plan: Pick<PlanRec, "status" | "version"> }) {
  if (plan.status === "approved") return <span className="badge ok"><Icon name="check" size={12} stroke={2.6} />Approved · v{plan.version}</span>;
  if (plan.status === "superseded") return <span className="badge">Superseded · v{plan.version}</span>;
  return <span className="badge warn">Draft · v{plan.version} — review before running</span>;
}

export function Validation({ plan }: { plan: PlanRec }) {
  if (!plan.errors?.length && !plan.warnings?.length) {
    return <div className="callout ok"><Icon name="check" className="ic" /><div>The plan is consistent with the data. Review it, then approve.</div></div>;
  }
  return (
    <div className="stack tight">
      {!!plan.errors?.length && (
        <div className="callout bad"><Icon name="alert" className="ic" /><div><strong>Fix before approving</strong>
          <ul className="clean small" style={{ marginTop: 4 }}>{plan.errors.map((e) => <li key={e}>{e}</li>)}</ul></div></div>
      )}
      {!!plan.warnings?.length && (
        <div className="callout warn"><Icon name="alert" className="ic" /><div><strong>Check these</strong>
          <ul className="clean small" style={{ marginTop: 4 }}>{plan.warnings.map((e) => <li key={e}>{e}</li>)}</ul></div></div>
      )}
    </div>
  );
}

export function CodePreview({ plan, label }: { plan: PlanRec; label: string }) {
  if (!plan.code_preview) return null;
  return (
    <Disclosure summary={<>{label} <span className="subtle small">({plan.code_preview.split("\n").length} lines — exactly what will run)</span></>}>
      <CodeView code={plan.code_preview} maxHeight={460} label={label} />
    </Disclosure>
  );
}

/** Save / approve / run controls shared by both plan editors. */
export function PlanActions({ plan, dirty, onSave, onChanged, runs, tone, onRun }: {
  plan: PlanRec; dirty: boolean; onSave: () => Promise<PlanRec | undefined>; onChanged: (p: PlanRec) => void; runs: RunLite[]; tone: "paper" | "dataset";
  /** Called with the new run instead of navigating to the run page (keeps the user inside the project). */
  onRun?: (run: RunLite) => void;
}) {
  const act = useAsyncAction();
  const nav = useNavigate();
  const [confirmed, setConfirmed] = useState(false);
  const planRuns = runs.filter((r) => r.plan_id === plan.id);
  const hasErrors = !!plan.errors?.length;
  const stale = isStale(act.error);
  const latestId = stale ? String((act.error as ApiError).data.latest_id ?? plan.id) : null;
  const recoverRef = useRef<HTMLButtonElement>(null);
  const confirmRef = useRef<HTMLInputElement>(null);
  // A different plan (or version) on screen must be reviewed again before it can be approved.
  useEffect(() => { setConfirmed(false); }, [plan.etag, plan.id]);
  useEffect(() => { if (stale) recoverRef.current?.focus(); }, [stale]);
  const recover = () => act.run(async () => {
    onChanged(await api.get<PlanRec>(`/api/plans/${latestId}`));
    requestAnimationFrame(() => confirmRef.current?.focus());
  });
  return (
    // The whole block sticks to the bottom of the plan (not just the bar inside it), so errors and the refusal
    // box stay next to the buttons while the plan scrolls.
    <div className="stack tight approve-dock">
      {!stale && <ErrorBox error={act.error} />}
      <div className="approve-bar">
        {stale && latestId && (
          <div className="stale-box" role="alert">
            <div className="small"><strong>{(act.error as ApiError).message}</strong></div>
            <button ref={recoverRef} className="btn sm" onClick={recover}>
              <Icon name="refresh" size={13} />{latestId === plan.id ? "Load the latest version" : "Open the newer version"}{dirty ? " (discards your changes here)" : ""}
            </button>
          </div>
        )}
        <div className="small muted grow">
          {dirty ? "You have unsaved changes." :
            plan.status === "draft" ? "Nothing runs until you approve this plan." :
              plan.status === "approved" ? `Approved${planRuns.length ? ` · ${planRuns.length} run${planRuns.length > 1 ? "s" : ""}` : ""}. Editing creates a new version; past runs keep this one.` : "This version was replaced by a newer one."}
        </div>
        {dirty && <button className="btn" disabled={act.busy} onClick={() => act.run(onSave)}>{act.busy && <Spinner />}Save changes</button>}
        {!dirty && plan.status === "draft" && (
          <>
            <label className="checkbox small"><input ref={confirmRef} type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />I reviewed the variables, decisions and code</label>
            <button className={`btn ${tone}`} disabled={hasErrors || !confirmed || act.busy}
              onClick={() => act.run(async () => onChanged(await api.post<PlanRec>(`/api/plans/${plan.id}/approve`, { if_match: plan.etag })))}>
              {act.busy && <Spinner />}<Icon name="check" size={15} />Approve plan
            </button>
          </>
        )}
        {!dirty && plan.status === "approved" && (
          <button className={`btn ${tone}`} disabled={act.busy}
            onClick={() => act.run(async () => { const r = await api.post<RunLite>(`/api/plans/${plan.id}/run`); if (onRun) onRun(r); else nav(`/runs/${r.id}`); })}>
            {act.busy && <Spinner />}<Icon name="play" size={14} />{planRuns.length ? "Run again" : "Run in sandbox"}
          </button>
        )}
      </div>
    </div>
  );
}

/** Shown on a plan made for an older data file than the project's current one. */
export function NewDataBanner({ plan, planFile, current, onChanged }: {
  plan: PlanRec; planFile?: { file_id?: string; name?: string; version?: number } | null;
  current?: { file_id?: string; name?: string; version?: number } | null; onChanged: (p: PlanRec) => void;
}) {
  const act = useAsyncAction();
  // A superseded version says up front where its newer version is, instead of failing on the first click.
  const newer = (plan as PlanRec & { newer?: { id: string; version: number } }).newer;
  const stale = isStale(act.error) || !!newer;
  const latestId = isStale(act.error) ? String((act.error as ApiError).data.latest_id ?? "") : newer?.id ?? null;
  if (!planFile?.file_id || !current?.file_id || planFile.file_id === current.file_id) return null;
  return (
    <div className="callout warn" style={{ marginTop: 10 }}>
      <Icon name="alert" className="ic" />
      <div className="grow">
        <strong>Made for an earlier data file</strong>
        <div className="small">This plan uses {planFile.name} (version {planFile.version ?? "?"}); the project's current data is {current.name} (version {current.version ?? "?"}). Runs of this plan keep using the file it names, so its results stay reproducible.</div>
        <div className="row" style={{ marginTop: 8 }}>
          {stale && latestId ? (
            // A newer version exists (e.g. this one was superseded): continue there instead of branching off.
            <button className="btn sm" disabled={act.busy} onClick={() => act.run(async () => onChanged(await api.get<PlanRec>(`/api/plans/${latestId}`)))}>
              <Icon name="refresh" size={13} />Open the newer version
            </button>
          ) : (
            <button className="btn sm" disabled={act.busy} onClick={() => act.run(async () => onChanged(await api.post<PlanRec>(`/api/plans/${plan.id}/use-latest-data`)))}>
              {act.busy && <Spinner />}Use the new data version{plan.status === "approved" ? " (new draft)" : ""}
            </button>
          )}
        </div>
        {isStale(act.error) ? <div className="small" role="alert" style={{ marginTop: 6 }}>{(act.error as ApiError).message}</div>
          : newer ? <div className="small" style={{ marginTop: 6 }}>This version was replaced by version {newer.version}; continue there so the two do not diverge.</div>
          : <ErrorBox error={act.error} />}
      </div>
    </div>
  );
}
