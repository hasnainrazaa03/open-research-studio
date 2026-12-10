import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, isStale, type ApiError } from "../api";
import { useAsyncAction } from "../hooks";
import type { Exposure, PlanRec, RunLite } from "../types";
import { CodeView } from "./CodeView";
import { Icon } from "./Icon";
import { Disclosure, ErrorBox, fmtDateTime, Spinner, utcTitle } from "./ui";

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
const utcTime = (iso: string) => <span className="nowrap" title={utcTitle(iso)}>{fmtDateTime(iso)}</span>;

/** What a commitment records as already seen, in words. */
export function ExposureList({ e }: { e: Exposure }) {
  const same = e.earlier_runs.filter((r) => r.same_analysis);
  const shared = [...new Set(e.earlier_runs.flatMap((r) => r.shared_variables))];
  return (
    <ul className="clean small exposure-list">
      <li>Data: {e.data.name ?? "—"}{e.data.version != null ? ` (version ${e.data.version})` : ""}</li>
      {e.profile_shown && <li>The data profile (it is shown when the data is added)</li>}
      <li>Raw rows: {e.raw_rows ? <>opened in the app {e.raw_rows.times} time{e.raw_rows.times === 1 ? "" : "s"} (first {utcTime(e.raw_rows.first)})</> : "not opened in the app"}
        {e.finding_rows ? `; rows behind data-quality findings shown ${e.finding_rows.times} time${e.finding_rows.times === 1 ? "" : "s"}` : ""}</li>
      <li>Earlier runs: {e.earlier_runs.length ? `${e.earlier_runs.length}${same.length ? `, ${same.length} of this analysis` : ""}${shared.length ? `; they used ${shared.join(", ")}, which this plan uses too` : ""}` : "none"}</li>
      {e.questions.length > 0 && <li>Questions asked before: {e.questions.length}</li>}
    </ul>
  );
}

/** The expectation typed in a commit panel, and that the user arrived on a version from "Load the latest version",
 *  are kept in the browser's session storage by plan: they survive the panel being mounted again (the page swaps in
 *  the newer version more than once), and never reach another plan. */
const draftKey = (id: string) => `ors.commit.expect.${id}`;
const arrivedKey = (id: string) => `ors.commit.arrived.${id}`;
function readDraft(id: string): string {
  try { return sessionStorage.getItem(draftKey(id)) ?? ""; } catch { return ""; }
}
function writeDraft(id: string, text: string) {
  try { if (text) sessionStorage.setItem(draftKey(id), text); else sessionStorage.removeItem(draftKey(id)); } catch { /* storage off */ }
}
function markArrived(id: string, on: boolean) {
  try { if (on) sessionStorage.setItem(arrivedKey(id), JSON.stringify({ at: Date.now(), used: 0 })); else sessionStorage.removeItem(arrivedKey(id)); } catch { /* storage off */ }
}
function readArrived(id: string): { at: number; used: number } | null {
  try { const v = JSON.parse(sessionStorage.getItem(arrivedKey(id)) || "null"); return v && typeof v.at === "number" ? v : null; } catch { return null; }
}
/** Arrived on this plan from "Load the latest version": not yet used by a panel (a slow load keeps it, for up to five
 *  minutes), or used in the last three seconds (the page may mount the panel twice). Leaving and coming back later
 *  does not open the panel again. */
function arrivedRecently(id: string): boolean {
  const v = readArrived(id);
  if (!v) return false;
  return v.used ? Date.now() - v.used < 3000 : Date.now() - v.at < 300_000;
}
function markArrivalUsed(id: string) {
  const v = readArrived(id);
  if (v && !v.used) { try { sessionStorage.setItem(arrivedKey(id), JSON.stringify({ ...v, used: Date.now() })); } catch { /* storage off */ } }
}
/** Where focus goes once the page shows the version a save made (the page swaps in a new plan id after saving).
 * It waits for the new version however slow the server is (up to a minute), but is given up as soon as the person
 * moves on (a click, a key or a scroll anywhere), so focus is never pulled back from where they went. */
type FocusAfterSave = { planId: string | null; at: number; focused?: number };
let focusAfterSave: FocusAfterSave | null = null;
/** Armed when Save is clicked (not when the server answers), so a click, key or scroll while the save itself is slow
 * also counts as moving on. The plan id is filled in once the save returns. */
function armFocusAfterSave(): FocusAfterSave {
  const mine: FocusAfterSave = { planId: null, at: Date.now() };
  focusAfterSave = mine;
  const events = ["pointerdown", "keydown", "wheel"] as const;
  const drop = () => { if (focusAfterSave === mine) focusAfterSave = null; events.forEach((e) => window.removeEventListener(e, drop, true)); };
  events.forEach((e) => window.addEventListener(e, drop, true));
  window.setTimeout(drop, 60000);
  return mine;
}
/** Focus ``el`` once the next frame is drawn, unless the person moved on since ``f`` was armed. */
function focusIfStill(f: FocusAfterSave, el: () => HTMLElement | null | undefined) {
  requestAnimationFrame(() => { if (focusAfterSave === f) el()?.focus(); });
}

/** A new version made by saving takes over what was typed for the old one. */
export function moveDraft(fromId: string, toId: string) {
  if (fromId === toId) return;
  const text = readDraft(fromId);
  if (text) { writeDraft(toId, text); writeDraft(fromId, ""); }
}

/** Commit an approved plan before its first run: a local record of the plan and of what had been seen. */
export function CommitPanel({ plan, onChanged, dirty }: { plan: PlanRec; onChanged: (p: PlanRec) => void; dirty: boolean }) {
  const act = useAsyncAction();
  const [expect, setExpectState] = useState(() => readDraft(plan.id));
  const setExpect = (text: string) => { setExpectState(text); writeDraft(plan.id, text); };
  const [reopened] = useState(() => arrivedRecently(plan.id));
  const doneRef = useRef<HTMLDivElement>(null);
  const commitRef = useRef<HTMLButtonElement>(null);
  const whyRef = useRef<HTMLDivElement>(null);
  const arrivedRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!reopened) return;
    // Arrived from "Load the latest version": focus the line that says where the person is (never the Commit button,
    // where a stray Space would commit), unless they moved on while the version loaded.
    const f = focusAfterSave;
    if (f && f.planId === plan.id) focusIfStill(f, () => arrivedRef.current ?? whyRef.current);
    markArrivalUsed(plan.id);  // used now: a second mount within 3 s still sees it, a later visit does not
  }, [reopened, plan.id]);
  const loadLatest = () => {
    const latestId = String((act.error as ApiError).data.latest_id ?? plan.id);
    const f = armFocusAfterSave();
    f.planId = latestId;
    void act.run(async () => {
      writeDraft(latestId, expect);  // what was typed goes with the user to the newer version
      markArrived(latestId, true);
      onChanged(await api.get<PlanRec>(`/api/plans/${latestId}`));
      focusIfStill(f, () => arrivedRef.current?.isConnected ? arrivedRef.current : whyRef.current);  // (the same panel, kept)
    });
  };
  const c = plan.commitment;
  const stale = isStale(act.error);
  if (c) {
    return (
      <div className="commit-done small" role="status" tabIndex={-1} ref={doneRef} id={`commit-done-${plan.id}`}>
        <Icon name="lock" size={14} className="commit-ic" /><span><strong>Committed</strong> on {utcTime(c.committed_at)} (this computer's clock) · fingerprint <span className="mono" title={c.fingerprint}>{c.fingerprint.slice(0, 16)}…</span>{c.intact ? "" : " · the record changed since it was committed"}. Runs of this version are reported as pre-committed; an edit makes a new version whose results are exploratory, and this version stays runnable. Not proof of time.{" "}
          <a href={`/api/plans/${plan.id}/commitment.json`}>Download the record (.json)</a> to check its fingerprint or share it.</span>
      </div>
    );
  }
  if (dirty && plan.status === "approved" && !plan.commit_block) {
    // Unsaved edits: a commitment freezes the saved plan, so it waits for the save (what was typed is kept).
    return reopened || expect.trim() ? <div className="commit-why small" role="status" tabIndex={-1} ref={whyRef}>You have unsaved changes. Save them (that makes a new version), then commit that version before running it; what you typed is kept.</div> : null;
  }
  if (plan.status !== "approved" || plan.commit_block || !plan.exposure_preview || dirty) {
    // Arrived here from "Load the latest version", but this version cannot be committed: say why, instead of the
    // panel silently disappearing.
    if (!reopened) return null;
    const draft = plan.status === "draft";
    return (
      <div className="commit-why small" role="status" tabIndex={-1} ref={whyRef}>
        <strong>Version {plan.version} cannot be committed{draft ? " yet" : ""}.</strong>{" "}
        {draft ? "Approve it first, then commit it before running it; what you typed is kept for it."
          : plan.commit_block ?? "It is not approved."}
        {!draft && expect.trim() && <div style={{ marginTop: 6 }}>What you had typed, kept for a new version: <span className="quote">{expect}</span></div>}
      </div>
    );
  }
  return (
    <Disclosure summary="Commit this plan before running it (optional)" open={reopened}>
      <div className="stack tight commit-panel">
        {reopened && <div className="commit-why small" role="status" tabIndex={-1} ref={arrivedRef}>Version {plan.version} is loaded. Review it, then commit it if it is the plan you mean to run.</div>}
        <div className="small muted">A commitment keeps this exact plan and a record of what you had already seen. The report then lists its runs as pre-committed and every other run of this analysis as exploratory, with how its plan deviates. It is kept on this computer with this computer's clock, so it is not proof of time; share its fingerprint with someone if you need that.</div>
        <label className="small" htmlFor={`expect-${plan.id}`}><strong>What do you expect to find, and what would change your mind?</strong> (optional)</label>
        <textarea id={`expect-${plan.id}`} className="input" rows={3} maxLength={4000} value={expect} onChange={(e) => setExpect(e.target.value)} />
        <div className="small"><strong>Recorded as already seen:</strong></div>
        <ExposureList e={plan.exposure_preview} />
        <ErrorBox error={act.error} />
        {stale && <div><button className="btn sm" onClick={() => void loadLatest()}>
          <Icon name="refresh" size={13} />Load the latest version</button></div>}
        <div><button ref={commitRef} id={`commit-btn-${plan.id}`} className="btn sm" aria-disabled={act.busy} onClick={() => { if (!act.busy) void act.run(async () => { onChanged(await api.post<PlanRec>(`/api/plans/${plan.id}/commit`, { expectation: expect, if_match: plan.etag })); writeDraft(plan.id, ""); markArrived(plan.id, false); requestAnimationFrame(() => document.getElementById(`commit-done-${plan.id}`)?.focus()); }); }}>
          {act.busy && <Spinner />}<Icon name="lock" size={13} />Commit plan v{plan.version}</button></div>
      </div>
    </Disclosure>
  );
}

export function PlanActions({ plan, dirty, onSave, onChanged, runs, tone, onRun }: {
  plan: PlanRec; dirty: boolean; onSave: () => Promise<PlanRec | undefined>; onChanged: (p: PlanRec) => void; runs: RunLite[]; tone: "paper" | "dataset";
  /** Called with the new run instead of navigating to the run page (keeps the user inside the project). */
  onRun?: (run: RunLite) => void;
}) {
  const act = useAsyncAction();
  const nav = useNavigate();
  const [confirmed, setConfirmed] = useState(false);
  const planRuns = runs.filter((r) => r.plan_id === plan.id);
  // Arrived on this version from "Load the latest version": its commit panel is shown (to say why it cannot be
  // committed, if it cannot), even if the version has runs. Remembered for this plan, not only while carried.
  const [arrived, setArrived] = useState<string | null>(() => (arrivedRecently(plan.id) ? plan.id : null));
  if (arrived !== plan.id && arrivedRecently(plan.id)) setArrived(plan.id);
  const hasErrors = !!plan.errors?.length;
  const stale = isStale(act.error);
  const latestId = stale ? String((act.error as ApiError).data.latest_id ?? plan.id) : null;
  const recoverRef = useRef<HTMLButtonElement>(null);
  const confirmRef = useRef<HTMLInputElement>(null);
  const runRef = useRef<HTMLButtonElement>(null);
  // A different plan (or version) on screen must be reviewed again before it can be approved.
  useEffect(() => { setConfirmed(false); }, [plan.etag, plan.id]);
  useEffect(() => { if (stale) recoverRef.current?.focus(); }, [stale]);
  useEffect(() => {
    // The version a save made is on screen (possibly in a new component): focus its review checkbox.
    // Not used up by the first panel: the page mounts the new version more than once, so every panel for it in the
    // few seconds after the first takes the focus, and the last one keeps it.
    // Every panel for it takes the focus while the save is still armed (however slow the server), and the last one
    // keeps it; a click, key or scroll anywhere disarms it.
    const f = focusAfterSave;
    if (f && f.planId === plan.id) {
      requestAnimationFrame(() => {
        const el = confirmRef.current ?? runRef.current;
        if (el && focusAfterSave === f) { el.focus(); f.focused ??= Date.now(); }
      });
    }
  }, [plan.id, plan.etag]);
  const recover = () => {
    const f = armFocusAfterSave();
    f.planId = latestId ?? plan.id;  // the loaded version's panel takes the focus when it mounts
    void act.run(async () => {
      onChanged(await api.get<PlanRec>(`/api/plans/${latestId}`));
      focusIfStill(f, () => confirmRef.current);
    });
  };
  const dockRef = useRef<HTMLDivElement>(null);
  const save = () => {
    if (act.busy) return;
    const f = armFocusAfterSave();
    // The plan's fields are locked while it saves: an edit made then would be replaced by the saved version.
    const sections = Array.from(dockRef.current?.closest(".card")?.querySelectorAll<HTMLElement>(".plan-section") ?? []);
    sections.forEach((el) => { el.inert = true; el.setAttribute("aria-busy", "true"); });
    void act.run(async () => {
      try {
        const p2 = await onSave();
        if (!p2) { if (focusAfterSave === f) focusAfterSave = null; return; }
        moveDraft(plan.id, p2.id);
        if (focusAfterSave === f) f.planId = p2.id;  // the new version's panel takes the focus when it mounts
        focusIfStill(f, () => confirmRef.current);
      } finally {
        sections.forEach((el) => { el.inert = false; el.removeAttribute("aria-busy"); });
      }
    });
  };
  return (
    // The whole block sticks to the bottom of the plan (not just the bar inside it), so errors and the refusal
    // box stay next to the buttons while the plan scrolls.
    <>
    {/* Outside the sticky dock: it can be long, and must not cover the plan while it is open. */}
    {(planRuns.length === 0 || plan.commitment || arrived === plan.id) && <CommitPanel key={plan.id} plan={plan} onChanged={onChanged} dirty={dirty} />}
    <div className="stack tight approve-dock" ref={dockRef}>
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
        {dirty && <button className="btn" aria-disabled={act.busy} onClick={save}>{act.busy && <Spinner />}{act.busy ? "Saving…" : "Save changes"}</button>}
        {!dirty && plan.status === "draft" && (
          <>
            <label className="checkbox small"><input ref={confirmRef} type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />I reviewed the variables, decisions and code</label>
            <button className={`btn ${tone}`} disabled={hasErrors || !confirmed || act.busy}
              onClick={() => act.run(async () => {
                onChanged(await api.post<PlanRec>(`/api/plans/${plan.id}/approve`, { if_match: plan.etag }));
                // Focus where the next step is: an open commit panel's button, else Run.
                requestAnimationFrame(() => {
                  const commit = document.getElementById(`commit-btn-${plan.id}`);
                  const visible = commit && commit.offsetParent !== null && (commit.closest("details")?.open ?? true);
                  (visible ? commit : runRef.current)?.focus();
                });
              })}>
              {act.busy && <Spinner />}<Icon name="check" size={15} />Approve plan
            </button>
          </>
        )}
        {!dirty && (plan.status === "approved" || (plan.status === "superseded" && plan.commitment)) && (
          <button ref={runRef} className={`btn ${tone}`} disabled={act.busy}
            onClick={() => act.run(async () => { const r = await api.post<RunLite>(`/api/plans/${plan.id}/run`); if (onRun) onRun(r); else nav(`/runs/${r.id}`); })}>
            {act.busy && <Spinner />}<Icon name="play" size={14} />{plan.status === "superseded" ? "Run the committed version" : planRuns.length ? "Run again" : "Run in sandbox"}
          </button>
        )}
      </div>
    </div>
    </>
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
