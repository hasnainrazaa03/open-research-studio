import { useState } from "react";
import { api } from "../../api";
import { Icon } from "../../components/Icon";
import { Callout, ErrorBox, Spinner, timeAgo } from "../../components/ui";
import { useAsyncAction } from "../../hooks";
import type { Assessment, DatasetState, PlanRec } from "../../types";

const ANSWERABLE = {
  yes: { label: "The data can address this", cls: "ok", icon: "check" },
  partial: { label: "Partly — with important caveats", cls: "warn", icon: "alert" },
  no: { label: "Not with this dataset", cls: "bad", icon: "x" },
};
const RESULT_TYPE: Record<string, string> = {
  descriptive: "Descriptive — summarizes what the data show",
  associational: "Associational — relationships, not causal effects",
  predictive: "Predictive — how well something can be predicted",
  exploratory: "Exploratory — patterns to investigate further",
};

export function AssessmentCard({ a, onPlan }: { a: Assessment; onPlan?: () => void }) {
  const ans = ANSWERABLE[a.answerable];
  const vars = Object.entries(a.variables ?? {}).filter(([, v]) => v && (!Array.isArray(v) || v.length));
  return (
    <div className="card">
      <div className="card-head">
        <div className="grow"><div className="kicker">Assessment</div><h3 style={{ marginTop: 2 }} id="assessment-title" tabIndex={-1}>“{a.question}”</h3></div>
        <span className={`badge ${ans.cls}`}><Icon name={ans.icon} size={12} stroke={2.6} />{ans.label}</span>
      </div>
      <div className="card-body stack">
        {a.causal_language && (
          <Callout tone="warn" title="This question asks about cause and effect">
            The data are observational, so an analysis can show whether variables are associated — not that one causes the other.
            {a.reframed_question && <div style={{ marginTop: 6 }}>An answerable version: <strong>“{a.reframed_question}”</strong></div>}
          </Callout>
        )}
        {a.reasons.map((r, i) => (
          <div key={i} className="row top small" style={{ gap: 8 }}>
            <Icon name={r.level === "info" ? "info" : "alert"} size={15} className={r.level === "critical" ? "" : ""} />
            <span style={{ color: r.level === "critical" ? "var(--bad)" : r.level === "warning" ? "var(--warn)" : undefined }}>{r.text}</span>
          </div>
        ))}
        {a.narrower_question && <Callout tone="info" title="Try a narrower question">{a.narrower_question}</Callout>}
        {a.method && (
          <div className="grid-2">
            <div className="stack tight">
              <div className="label">Recommended method</div>
              <div><strong>{a.method_label}</strong></div>
              <div className="small muted">{a.rationale}</div>
              {a.result_type && <div><span className={`badge ${a.result_type === "associational" ? "warn" : "info"}`}>{RESULT_TYPE[a.result_type] ?? a.result_type}</span></div>}
            </div>
            <div className="stack tight">
              <div className="label">Columns used</div>
              <dl className="kv">{vars.map(([k, v]) => <div key={k} style={{ display: "contents" }}><dt>{k}</dt><dd className="mono small">{Array.isArray(v) ? v.join(", ") : String(v)}</dd></div>)}</dl>
              <div className="tiny subtle">Matched by {a.mapping_source}. You can change any of these in the plan.</div>
              {a.fallback_reason && <div className="tiny" style={{ color: "var(--warn)" }}>{a.fallback_reason}</div>}
            </div>
          </div>
        )}
        {a.warnings.map((w, i) => <Callout key={i} tone="info">{w}</Callout>)}
        {a.method && (
          <div className="grid-3">
            <div><div className="label" style={{ marginBottom: 4 }}>Assumptions</div><ul className="clean small">{a.assumptions.map((x) => <li key={x}>{x}</li>)}</ul></div>
            <div><div className="label" style={{ marginBottom: 4 }}>Limitations</div><ul className="clean small">{a.limitations.map((x) => <li key={x}>{x}</li>)}</ul></div>
            <div><div className="label" style={{ marginBottom: 4 }}>Data that would help</div>{a.improvements.length ? <ul className="clean small">{a.improvements.map((x) => <li key={x}>{x}</li>)}</ul> : <div className="small subtle">—</div>}</div>
          </div>
        )}
        {onPlan && a.plan_id && <div className="row" style={{ justifyContent: "flex-end" }}><button className="btn dataset" onClick={onPlan}>Review the analysis plan<Icon name="chevron" size={14} /></button></div>}
      </div>
    </div>
  );
}

export default function QuestionStep({ state, onAssessed, onOpenPlan }: { state: DatasetState; onAssessed: () => Promise<void>; onOpenPlan: (id: string) => void }) {
  const [q, setQ] = useState("");
  const [current, setCurrent] = useState<Assessment | null>(state.assessments[0] ?? null);
  const act = useAsyncAction();
  const ask = (question: string) => act.run(async () => {
    const r = await api.post<{ assessment: Assessment; plan: PlanRec | null }>(`/api/datasets/${state.project.id}/assess`, { question });
    setCurrent(r.assessment);
    setQ("");
    await onAssessed();
    // Continue at the answer (keyboard and screen-reader users would otherwise be left on the page body).
    requestAnimationFrame(() => document.getElementById("assessment-title")?.focus());
  });
  return (
    <div className="stack loose">
      <div className="card card-pad stack">
        <h2>What do you want to learn from this data?</h2>
        <form className="row" onSubmit={(e) => { e.preventDefault(); if (q.trim().length >= 3) void ask(q.trim()); }}>
          <input className="input" style={{ height: 40, fontSize: 14.5 }} value={q} onChange={(e) => setQ(e.target.value)} maxLength={500}
            placeholder="e.g. How do graduation rates differ by locale?" aria-label="Research question" />
          <button className="btn dataset lg" disabled={act.busy || q.trim().length < 3}>{act.busy && <Spinner />}Check question</button>
        </form>
        <div className="small muted">Questions are checked against the columns and data quality before any analysis is proposed. Causal questions are flagged and reframed.</div>
        <ErrorBox error={act.error} />
        {state.suggestions.length > 0 && (
          <div className="stack tight">
            <div className="label">Or start from a suggestion based on the profile</div>
            <div className="grid-2">
              {state.suggestions.map((s) => (
                <button key={s.question} className="card card-pad" style={{ textAlign: "left", cursor: "pointer", padding: "12px 14px" }} disabled={act.busy} onClick={() => ask(s.question)}>
                  <div style={{ fontWeight: 600, overflowWrap: "anywhere" }}>{s.question}</div>
                  <div className="small muted" style={{ marginTop: 2 }}>{s.why}</div>
                  <div style={{ marginTop: 6 }}><span className="badge dataset">{state.methods.find((m) => m.key === s.method)?.label ?? s.method}</span></div>
                </button>
              ))}
            </div>
          </div>
        )}
      </div>
      {current && <AssessmentCard a={current} onPlan={current.plan_id ? () => onOpenPlan(current.plan_id!) : undefined} />}
      {state.assessments.length > 1 && (
        <div className="stack tight">
          <h3>Earlier questions</h3>
          <div className="card">
            {state.assessments.filter((a) => a.id !== current?.id).map((a) => (
              <div key={a.id} className="attention-item">
                <span className={`badge ${ANSWERABLE[a.answerable].cls}`}>{a.answerable === "yes" ? "Answerable" : a.answerable === "partial" ? "Partly" : "No"}</span>
                <div className="grow"><div>{a.question}</div><div className="tiny subtle">{a.method_label ?? "No method"} · {timeAgo(a.created_at)}</div></div>
                <button className="btn xs" onClick={() => setCurrent(a)}>View</button>
                {a.plan_id && <button className="btn xs" onClick={() => onOpenPlan(a.plan_id!)}>Plan</button>}
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
