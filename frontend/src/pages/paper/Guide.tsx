import { useEffect, useState } from "react";
import { api, isStale } from "../../api";
import { CodeView } from "../../components/CodeView";
import { EVIDENCE, EvidenceBadge, Sources } from "../../components/Evidence";
import { Icon } from "../../components/Icon";
import { Callout, ConfirmDialog, ErrorBox, Spinner } from "../../components/ui";
import { useAsyncAction } from "../../hooks";
import type { Evidence, Guide, GuideStep, PaperState } from "../../types";

const STATUS: Record<GuideStep["status"], { label: string; cls: string }> = {
  ready: { label: "Ready", cls: "ok" },
  needs_decision: { label: "Decision needed", cls: "warn" },
  blocked: { label: "Blocked — missing material", cls: "bad" },
  assumption: { label: "Assumption to record", cls: "info" },
};

function StepEditor({ step, onDone, onCancel }: { step: GuideStep; onDone: (s: GuideStep) => void; onCancel: () => void }) {
  const [s, setS] = useState(step);
  const set = (k: keyof GuideStep, v: unknown) => setS({ ...s, [k]: v });
  return (
    <div className="stack" style={{ padding: "4px 14px 14px" }}>
      <div className="field"><label>Title</label><input className="input" value={s.title} onChange={(e) => set("title", e.target.value)} /></div>
      <div className="field"><label>Instructions</label><textarea className="textarea" rows={4} value={s.instructions} onChange={(e) => set("instructions", e.target.value)} /></div>
      <div className="field"><label>Code or command <span className="subtle">(optional)</span></label><textarea className="textarea code" rows={4} value={s.code} onChange={(e) => set("code", e.target.value)} /></div>
      <div className="grid-2">
        <div className="field"><label>Expected output</label><textarea className="textarea" rows={2} value={s.expected_output} onChange={(e) => set("expected_output", e.target.value)} /></div>
        <div className="field"><label>How to check it worked</label><textarea className="textarea" rows={2} value={s.check} onChange={(e) => set("check", e.target.value)} /></div>
      </div>
      <div className="grid-2">
        <div className="field"><label htmlFor={`status-${s.id}`}>Status</label>
          <select id={`status-${s.id}`} className="select" value={s.status} onChange={(e) => set("status", e.target.value)}>
            <option value="ready">Ready</option><option value="needs_decision">Decision needed</option><option value="assumption">Assumption to record</option><option value="blocked">Blocked — missing material</option>
          </select></div>
        <div className="field"><label htmlFor={`stage-${s.id}`}>Stage</label>
          <select id={`stage-${s.id}`} className="select" value={s.stage} onChange={(e) => set("stage", e.target.value)}>
            <option value="materials">Gather materials</option><option value="environment">Set up the environment</option><option value="data_prep">Prepare the data</option>
            <option value="analysis">Run the analyses</option><option value="outputs">Check the outputs</option>
          </select></div>
      </div>
      <div className="small muted">Edited steps keep their original evidence label and are marked “edited”; your new steps are labeled “{EVIDENCE.user.label}”.</div>
      <div className="row" style={{ justifyContent: "flex-end" }}><button className="btn" onClick={onCancel}>Cancel</button><button className="btn primary" onClick={() => onDone(s)}>Apply</button></div>
    </div>
  );
}

export default function GuideTab({ state, reload }: { state: PaperState; reload: () => Promise<void> }) {
  const [guide, setGuide] = useState<Guide>(state.guide!);
  const [dirty, setDirty] = useState(false);
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [editing, setEditing] = useState<string | null>(null);
  const [regen, setRegen] = useState(false);
  const save = useAsyncAction();
  useEffect(() => { if (!dirty) setGuide(state.guide!); }, [state.guide, dirty]);

  const update = (steps: GuideStep[]) => { setGuide({ ...guide, steps }); setDirty(true); };
  const patch = (id: string, p: Partial<GuideStep>) => update(guide.steps.map((s) => (s.id === id ? { ...s, ...p } : s)));
  const move = (id: string, d: -1 | 1) => {
    const i = guide.steps.findIndex((s) => s.id === id);
    const j = i + d;
    if (j < 0 || j >= guide.steps.length || guide.steps[j].stage !== guide.steps[i].stage) return;
    const next = [...guide.steps];
    [next[i], next[j]] = [next[j], next[i]];
    update(next);
  };
  const addStep = (stage: string) => {
    const id = `new-${Date.now()}`;
    const st: GuideStep = { id, stage, title: "New step", instructions: "", evidence: "user", sources: [], code: "", code_evidence: "user",
      expected_output: "", check: "", status: "ready", decision: null, note: "", reviewed: false, origin: "user", edited: true };
    const lastIdx = guide.steps.map((s) => s.stage).lastIndexOf(stage);
    const next = [...guide.steps];
    next.splice(lastIdx + 1, 0, st);
    update(next);
    setOpen({ ...open, [id]: true });
    setEditing(id);
  };
  const doSave = () => save.run(async () => {
    const g = await api.put<Guide>(`/api/papers/${state.project.id}/guide`, { steps: guide.steps, base_version: guide.version });
    setGuide(g);
    setDirty(false);
    await reload();
  });
  const sm = guide.summary;
  const reviewedCount = guide.steps.filter((s) => s.reviewed).length;
  const nAssume = guide.steps.filter((s) => s.status === "assumption").length;

  return (
    <div className="stack loose">
      <div className="card card-pad stack">
        <div className="row between wrap">
          <div>
            <h2>Replication guide</h2>
            <div className="small muted">An ordered, editable plan for reproducing the study by hand or in this workbench. v{guide.version}{dirty ? " · unsaved changes" : ""}</div>
          </div>
          <div className="row wrap">
            <a className="btn sm" href={`/api/papers/${state.project.id}/guide/export`}><Icon name="download" size={14} />Export (.md)</a>
            <button className="btn sm" onClick={() => setRegen(true)}><Icon name="refresh" size={14} />Regenerate</button>
          </div>
        </div>
        <div className="row wrap" style={{ gap: 6 }}>
          <span className="badge">{sm.n_steps} steps</span>
          {(["stated", "supplement", "inferred", "missing", "user"] as Evidence[]).filter((e) => sm.by_evidence[e]).map((e) =>
            <span key={e} className={`ev ev-${e}`}><Icon name={EVIDENCE[e].icon} size={12} stroke={2.2} />{sm.by_evidence[e]} {EVIDENCE[e].short.toLowerCase()}</span>)}
          {sm.needs_decision > 0 && <span className="badge warn">{sm.needs_decision} decision{sm.needs_decision > 1 ? "s" : ""} needed</span>}
          {sm.blocked > 0 && <span className="badge bad">{sm.blocked} blocked</span>}
          {nAssume > 0 && <span className="badge info" title="Details the paper does not report and nobody can decide: write down what you assume">{nAssume} assumption{nAssume > 1 ? "s" : ""} to record</span>}
          <span className="badge ok">{reviewedCount} reviewed by you</span>
        </div>
        {guide.blockers?.length > 0 && (
          <Callout tone="bad" title="Steps that cannot be completed yet">
            <ul className="clean small">{guide.blockers.map((b) => <li key={b.step_id}><strong>{b.title}.</strong> {b.instructions.slice(0, 220)}</li>)}</ul>
          </Callout>
        )}
      </div>

      {guide.stages.map((stage, si) => {
        const steps = guide.steps.filter((s) => s.stage === stage.key);
        return (
          <section key={stage.key} className="stage">
            <div className="stage-head"><span className="stage-n">{si + 1}</span><h2>{stage.title}</h2><span className="grow" />
              <button className="btn xs ghost" onClick={() => addStep(stage.key)}><Icon name="plus" size={13} />Add step</button></div>
            {steps.length === 0 && <div className="small subtle" style={{ paddingLeft: 36 }}>No steps.</div>}
            {steps.map((s) => {
              const isOpen = open[s.id] ?? (s.status !== "ready");
              const gi = guide.steps.indexOf(s) + 1;
              return (
                <div key={s.id} className={`step ${s.status}`}>
                  <div className="step-head" onClick={() => setOpen({ ...open, [s.id]: !isOpen })} role="button" aria-expanded={isOpen}
                    aria-controls={`step-body-${s.id}`} tabIndex={0}
                    onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setOpen({ ...open, [s.id]: !isOpen }); } }}>
                    <span className="idx">{gi}.</span>
                    <div className="grow">
                      <div className="t">{s.title}</div>
                      <div className="row wrap" style={{ gap: 6, marginTop: 4 }}>
                        <EvidenceBadge ev={s.evidence} compact />
                        {s.status !== "ready" && <span className={`badge ${STATUS[s.status].cls}`}>{STATUS[s.status].label}</span>}
                        {s.edited && <span className="badge outline">Edited</span>}
                        {s.reviewed && <span className="badge ok"><Icon name="check" size={11} stroke={2.6} />Reviewed</span>}
                      </div>
                    </div>
                    <Icon name={isOpen ? "chevdown" : "chevron"} />
                  </div>
                  {isOpen && editing === s.id && (
                    <StepEditor step={s} onCancel={() => setEditing(null)} onDone={(n) => { patch(s.id, n); setEditing(null); }} />
                  )}
                  {isOpen && editing !== s.id && (
                    <div className="step-body" id={`step-body-${s.id}`}>
                      <div style={{ whiteSpace: "pre-wrap" }}>{s.instructions}</div>
                      {!!s.sources?.length && <div className="row wrap" style={{ gap: 6 }}><Sources sources={s.sources} /></div>}
                      {s.decision && (
                        <div className="decision">
                          <div className="small" style={{ fontWeight: 600, marginBottom: 6 }}>Your choice</div>
                          <div className="stack tight">
                            {s.decision.options.map((o) => (
                              <label key={o.value} className="checkbox">
                                <input type="radio" name={`dec-${s.id}`} checked={s.decision!.choice === o.value}
                                  onChange={() => patch(s.id, { decision: { ...s.decision!, choice: o.value }, status: "ready", edited: true })} />{o.label}
                              </label>
                            ))}
                          </div>
                          <div className="tiny subtle" style={{ marginTop: 6 }}>Once you save the guide, this choice pre-fills new reproduction plans. You can still change it in each plan to try the other option.</div>
                        </div>
                      )}
                      {s.code && (
                        <div className="stack tight">
                          <div className="row small muted" style={{ gap: 6 }}>Code {s.code_evidence && <EvidenceBadge ev={s.code_evidence as Evidence} compact />}{s.code_evidence === "inferred" && <span className="tiny">written by the system from the paper's description</span>}</div>
                          <CodeView code={s.code} maxHeight={200} label={`Code for step: ${s.title}`} />
                        </div>
                      )}
                      {(s.expected_output || s.check) && (
                        <dl className="kv">
                          {s.expected_output && <><dt>Expected output</dt><dd>{s.expected_output}</dd></>}
                          {s.check && <><dt>Check</dt><dd>{s.check}</dd></>}
                        </dl>
                      )}
                      {s.note && <div className="small muted"><Icon name="info" size={13} /> {s.note}</div>}
                      <div className="row wrap" style={{ gap: 6 }}>
                        <button className={`btn xs${s.reviewed ? "" : " primary"}`} onClick={() => patch(s.id, { reviewed: !s.reviewed })}>
                          <Icon name="check" size={12} />{s.reviewed ? "Mark as not reviewed" : "Mark reviewed"}</button>
                        <button className="btn xs" onClick={() => setEditing(s.id)}><Icon name="edit" size={12} />Edit</button>
                        <button className="btn xs ghost" onClick={() => move(s.id, -1)} aria-label="Move up"><Icon name="arrowup" size={12} /></button>
                        <button className="btn xs ghost" onClick={() => move(s.id, 1)} aria-label="Move down"><Icon name="arrowdown" size={12} /></button>
                        <button className="btn xs ghost danger" onClick={() => update(guide.steps.filter((x) => x.id !== s.id))}><Icon name="trash" size={12} />Delete</button>
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </section>
        );
      })}

      {dirty && (
        <div className="card" style={{ position: "sticky", bottom: 12 }}>
          <div className="approve-bar">
            <span className="small">You have unsaved changes to the guide.</span>
            <div className="row"><button className="btn" onClick={() => save.run(async () => { await reload(); setDirty(false); })}>Discard</button>
              <button className="btn paper" disabled={save.busy} onClick={doSave}>{save.busy && <Spinner />}Save guide</button></div>
          </div>
          <ErrorBox error={save.error} />
          {isStale(save.error) && <div className="row wrap" style={{ padding: "0 16px 12px", justifyContent: "flex-end" }}>
            <button className="btn sm" style={{ whiteSpace: "normal", textAlign: "left" }} onClick={() => save.run(async () => { await reload(); setDirty(false); })}><Icon name="refresh" size={13} />Load the latest guide (discards your changes here)</button></div>}
        </div>
      )}
      {regen && (
        <ConfirmDialog title="Regenerate the guide?" confirmLabel="Regenerate" onCancel={() => setRegen(false)} busy={save.busy}
          onConfirm={() => save.run(async () => { const g = await api.post<Guide>(`/api/papers/${state.project.id}/guide/regenerate`); setGuide(g); setDirty(false); setRegen(false); await reload(); })}>
          A fresh guide is built from the walkthrough and current materials. Your edited version stays in the project history (export it first if you want a copy).
        </ConfirmDialog>
      )}
    </div>
  );
}
