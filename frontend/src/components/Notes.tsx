import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { useAsyncAction, useResource } from "../hooks";
import type { Kind } from "../types";
import { Icon } from "./Icon";
import { EmptyState, ErrorBox, fmtDate, Loading, Spinner } from "./ui";

export interface NoteRec {
  id: string; project_id: string; body: string; ref_kind: "plan" | "run" | null; ref_id: string | null;
  ref_label: string; created_at: string; updated_at: string;
}

interface RefOption { kind: "plan" | "run"; id: string; label: string }

const PRIVACY = "Notes stay on this computer, are included in project exports, and are never sent to a language model.";

function refLink(kind: Kind, projectId: string, n: NoteRec) {
  if (n.ref_kind === "run") return `/runs/${n.ref_id}`;
  return kind === "paper" ? `/papers/${projectId}?tab=reproduce&plan=${n.ref_id}` : `/datasets/${projectId}?step=plan&plan=${n.ref_id}`;
}

function Composer({ onSubmit, initial = "", refs, fixedRef, submitLabel, onCancel }: {
  onSubmit: (body: string, ref: RefOption | null) => Promise<void>; initial?: string; refs?: RefOption[];
  fixedRef?: RefOption; submitLabel: string; onCancel?: () => void;
}) {
  const [body, setBody] = useState(initial);
  const [refKey, setRefKey] = useState("");
  const act = useAsyncAction();
  const submit = () => {
    if (!body.trim() || act.busy) return;
    const ref = fixedRef ?? refs?.find((r) => `${r.kind}:${r.id}` === refKey) ?? null;
    void act.run(async () => { await onSubmit(body.trim(), ref); if (!onCancel) { setBody(""); setRefKey(""); } });
  };
  return (
    <form className="note-composer stack tight" onSubmit={(e) => { e.preventDefault(); submit(); }}>
      <textarea className="textarea" rows={3} value={body} maxLength={10000} aria-label="Note"
        placeholder="What did you decide, notice, or want to check later?"
        onChange={(e) => setBody(e.target.value)}
        onKeyDown={(e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); submit(); } if (e.key === "Escape" && onCancel) onCancel(); }} />
      <div className="row wrap" style={{ gap: 8 }}>
        {refs && refs.length > 0 && (
          <label className="row small" style={{ gap: 6 }}>
            <span className="muted">About</span>
            <select className="select" style={{ height: 30, width: 260 }} value={refKey} onChange={(e) => setRefKey(e.target.value)}>
              <option value="">The project in general</option>
              {refs.map((r) => <option key={`${r.kind}:${r.id}`} value={`${r.kind}:${r.id}`}>{r.kind === "run" ? "Run" : "Plan"}: {r.label.slice(0, 70)}</option>)}
            </select>
          </label>
        )}
        <span className="grow" />
        {onCancel && <button type="button" className="btn sm" onClick={onCancel}>Cancel</button>}
        <button type="submit" className="btn sm primary" disabled={!body.trim() || act.busy}>{act.busy && <Spinner />}{submitLabel}</button>
      </div>
      {!onCancel && <div className="tiny subtle">{PRIVACY} Press Ctrl+Enter (⌘+Enter on Mac) to add.</div>}
      <ErrorBox error={act.error} />
    </form>
  );
}

function NoteItem({ n, kind, showRef, onChanged }: { n: NoteRec; kind: Kind; showRef: boolean; onChanged: () => Promise<void> }) {
  const [editing, setEditing] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const del = useAsyncAction();
  const edited = n.updated_at && n.updated_at !== n.created_at && Date.parse(n.updated_at) - Date.parse(n.created_at) > 2000;
  return (
    <li className="note">
      <div className="row wrap note-head" style={{ gap: 8 }}>
        <span className="small subtle">{fmtDate(n.created_at)}{edited ? " · edited" : ""}</span>
        {showRef && n.ref_kind && n.ref_id && (
          <Link className="badge outline" to={refLink(kind, n.project_id, n)} title={`About ${n.ref_kind} “${n.ref_label}”`}>
            <Icon name={n.ref_kind === "run" ? "play" : "list"} size={11} />{n.ref_kind === "run" ? "Run" : "Plan"}: {n.ref_label.slice(0, 48)}
          </Link>
        )}
        <span className="grow" />
        {!editing && !confirm && <>
          <button className="btn xs ghost" onClick={() => setEditing(true)} aria-label="Edit note"><Icon name="edit" size={12} />Edit</button>
          <button className="btn xs ghost danger" onClick={() => setConfirm(true)} aria-label="Delete note"><Icon name="trash" size={12} />Delete</button>
        </>}
        {confirm && <span className="row small" style={{ gap: 6 }} role="group" aria-label="Confirm deletion">
          Delete this note?
          <button className="btn xs danger" disabled={del.busy} onClick={() => del.run(async () => { await api.del(`/api/notes/${n.id}`); await onChanged(); })}>Delete</button>
          <button className="btn xs" onClick={() => setConfirm(false)}>Keep</button>
        </span>}
      </div>
      {editing ? (
        <Composer initial={n.body} submitLabel="Save" onCancel={() => setEditing(false)}
          onSubmit={async (body) => { await api.patch(`/api/notes/${n.id}`, { body }); setEditing(false); await onChanged(); }} />
      ) : <div className="note-body">{n.body}</div>}
      <ErrorBox error={del.error} />
    </li>
  );
}

/** All notes on a project, newest first, with a composer that can link a note to one plan or run. */
export function ProjectNotes({ projectId, kind, refs, onChanged }: { projectId: string; kind: Kind; refs: RefOption[]; onChanged?: () => void }) {
  const notes = useResource<NoteRec[]>(`/api/projects/${projectId}/notes`);
  const reload = async () => { await notes.reload(); onChanged?.(); };
  return (
    <div className="stack loose">
      <div className="card card-pad stack">
        <div><h2 style={{ fontSize: 17 }}>Research notes</h2>
          <p className="small muted" style={{ margin: "4px 0 0" }}>Keep the reasoning behind your choices next to the work: why you made a decision, what looked odd, what to check with a supervisor. Notes appear in the project export and report.</p></div>
        <Composer refs={refs} submitLabel="Add note"
          onSubmit={async (body, ref) => { await api.post(`/api/projects/${projectId}/notes`, { body, ref_kind: ref?.kind ?? null, ref_id: ref?.id ?? null }); await reload(); }} />
      </div>
      {notes.error ? <ErrorBox error={notes.error} onRetry={notes.reload} /> : !notes.data ? <Loading label="Loading notes…" /> :
        notes.data.length === 0 ? <div className="card"><EmptyState icon="edit" title="No notes yet">Your first note could be the question you are trying to answer, or a choice you are unsure about.</EmptyState></div> : (
          <ul className="notes card">{notes.data.map((n) => <NoteItem key={n.id} n={n} kind={kind} showRef onChanged={reload} />)}</ul>
        )}
    </div>
  );
}

/** Notes about one run, shown on its page. */
export function RunNotes({ projectId, kind, run }: { projectId: string; kind: Kind; run: { id: string; title: string } }) {
  const notes = useResource<NoteRec[]>(`/api/projects/${projectId}/notes?ref_kind=run&ref_id=${run.id}`);
  const [open, setOpen] = useState(false);
  const n = notes.data?.length ?? 0;
  return (
    <section className="card card-pad stack" aria-labelledby="run-notes">
      <div className="row between wrap">
        <h3 id="run-notes" style={{ margin: 0 }}>Your notes on this run{n ? ` (${n})` : ""}</h3>
        {!open && <button className="btn sm" onClick={() => setOpen(true)}><Icon name="plus" size={13} />Add a note</button>}
      </div>
      {open && <Composer submitLabel="Add note" fixedRef={{ kind: "run", id: run.id, label: run.title }}
        onSubmit={async (body) => { await api.post(`/api/projects/${projectId}/notes`, { body, ref_kind: "run", ref_id: run.id }); await notes.reload(); setOpen(false); }}
        onCancel={() => setOpen(false)} />}
      {n > 0 && <ul className="notes flat">{notes.data!.map((x) => <NoteItem key={x.id} n={x} kind={kind} showRef={false} onChanged={notes.reload} />)}</ul>}
      {n === 0 && !open && <div className="small subtle">Record what this run shows or why you ran it. {PRIVACY}</div>}
    </section>
  );
}
