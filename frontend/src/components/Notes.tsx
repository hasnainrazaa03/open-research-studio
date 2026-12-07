import { useEffect, useRef, useState } from "react";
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

function Composer({ onSubmit, initial = "", initialRef = "", refs, fixedRef, submitLabel, onCancel, inputRef, autoFocus }: {
  onSubmit: (body: string, ref: RefOption | null) => Promise<void>; initial?: string; initialRef?: string; refs?: RefOption[];
  fixedRef?: RefOption; submitLabel: string; onCancel?: () => void; inputRef?: React.RefObject<HTMLTextAreaElement | null>; autoFocus?: boolean;
}) {
  const [body, setBody] = useState(initial);
  const [refKey, setRefKey] = useState(initialRef);
  const act = useAsyncAction();
  const submit = () => {
    if (!body.trim() || act.busy) return;
    const ref = fixedRef ?? refs?.find((r) => `${r.kind}:${r.id}` === refKey) ?? null;
    void act.run(async () => { await onSubmit(body.trim(), ref); if (!onCancel) { setBody(""); setRefKey(""); } });
  };
  return (
    <form className="note-composer stack tight" onSubmit={(e) => { e.preventDefault(); submit(); }}>
      <textarea ref={inputRef} className="textarea" rows={3} value={body} maxLength={10000} aria-label="Note" autoFocus={autoFocus}
        readOnly={act.busy} placeholder="What did you decide, notice, or want to check later?"
        onChange={(e) => setBody(e.target.value)}
        onKeyDown={(e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); submit(); } if (e.key === "Escape" && onCancel) { e.stopPropagation(); onCancel(); } }} />
      <div className="row wrap" style={{ gap: 8 }}>
        {refs && refs.length > 0 && (
          <label className="row small note-about" style={{ gap: 6 }}>
            <span className="muted">About</span>
            <select className="select" value={refKey} onChange={(e) => setRefKey(e.target.value)}>
              <option value="">The project in general</option>
              {refs.map((r) => <option key={`${r.kind}:${r.id}`} value={`${r.kind}:${r.id}`}>{r.label}</option>)}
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

function NoteItem({ n, kind, showRef, refs, onChanged, onDeleted }: {
  n: NoteRec; kind: Kind; showRef: boolean; refs?: RefOption[]; onChanged: () => Promise<void>; onDeleted?: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const del = useAsyncAction();
  const editBtn = useRef<HTMLButtonElement>(null);
  const keepBtn = useRef<HTMLButtonElement>(null);
  const when = fmtDate(n.created_at);
  const edited = n.updated_at && n.updated_at !== n.created_at && Date.parse(n.updated_at) - Date.parse(n.created_at) > 2000;
  const refocus = () => requestAnimationFrame(() => editBtn.current?.focus());
  useEffect(() => { if (confirm) keepBtn.current?.focus(); }, [confirm]);
  return (
    <li className="note" onKeyDown={(e) => { if (e.key === "Escape" && confirm) { e.stopPropagation(); setConfirm(false); refocus(); } }}>
      <div className="row wrap note-head" style={{ gap: 8 }}>
        <span className="small subtle">{when}{edited ? " · edited" : ""}</span>
        {showRef && n.ref_kind && n.ref_id && (
          <Link className="badge outline note-ref" to={refLink(kind, n.project_id, n)} title={`About ${n.ref_kind} “${n.ref_label}” (${n.ref_id})`}>
            <Icon name={n.ref_kind === "run" ? "play" : "list"} size={11} /><span>{n.ref_kind === "run" ? `Run #${n.ref_id.slice(0, 6)}` : "Plan"} · {n.ref_label}</span>
          </Link>
        )}
      </div>
      {editing ? (
        <Composer initial={n.body} refs={refs} initialRef={n.ref_kind && n.ref_id ? `${n.ref_kind}:${n.ref_id}` : ""} submitLabel="Save" autoFocus
          onCancel={() => { setEditing(false); refocus(); }}
          onSubmit={async (body, ref) => {
            await api.patch(`/api/notes/${n.id}`, refs ? { body, relink: true, ref_kind: ref?.kind ?? null, ref_id: ref?.id ?? null } : { body });
            setEditing(false); await onChanged(); refocus();
          }} />
      ) : <div className="note-body">{n.body}</div>}
      {!editing && (
        <div className="row note-actions" style={{ gap: 6 }}>
          {!confirm ? <>
            <button ref={editBtn} className="btn xs ghost" onClick={() => setEditing(true)} aria-label={`Edit note from ${when}`}><Icon name="edit" size={12} />Edit</button>
            <button className="btn xs ghost danger" onClick={() => setConfirm(true)} aria-label={`Delete note from ${when}`}><Icon name="trash" size={12} />Delete</button>
          </> : (
            <span className="row small" style={{ gap: 6 }} role="group" aria-label={`Delete the note from ${when}?`}>
              Delete this note?
              <button className="btn xs danger" disabled={del.busy} onClick={() => del.run(async () => { await api.del(`/api/notes/${n.id}`); await onChanged(); onDeleted?.(); })}>Delete</button>
              <button ref={keepBtn} className="btn xs" onClick={() => { setConfirm(false); refocus(); }}>Keep</button>
            </span>
          )}
        </div>
      )}
      <ErrorBox error={del.error} />
    </li>
  );
}

/** All notes on a project, newest first, with a composer that can link a note to one plan or run. */
export function ProjectNotes({ projectId, kind, refs, onChanged }: { projectId: string; kind: Kind; refs: RefOption[]; onChanged?: () => void }) {
  const notes = useResource<NoteRec[]>(`/api/projects/${projectId}/notes`);
  const composer = useRef<HTMLTextAreaElement>(null);
  const reload = async () => { await notes.reload(); onChanged?.(); };
  return (
    <div className="stack loose">
      <div className="card card-pad stack">
        <div><h2 style={{ fontSize: 17 }}>Research notes</h2>
          <p className="small muted" style={{ margin: "4px 0 0" }}>Keep the reasoning behind your choices next to the work: why you made a decision, what looked odd, what to check with a supervisor. Notes appear in the project report and the project export.</p></div>
        <Composer refs={refs} submitLabel="Add note" inputRef={composer}
          onSubmit={async (body, ref) => { await api.post(`/api/projects/${projectId}/notes`, { body, ref_kind: ref?.kind ?? null, ref_id: ref?.id ?? null }); await reload(); }} />
      </div>
      {notes.error ? <ErrorBox error={notes.error} onRetry={notes.reload} /> : !notes.data ? <Loading label="Loading notes…" /> :
        notes.data.length === 0 ? <div className="card"><EmptyState icon="edit" title="No notes yet">Your first note could be the question you are trying to answer, or a choice you are unsure about.</EmptyState></div> : (
          <ul className="notes card">{notes.data.map((n) => <NoteItem key={n.id} n={n} kind={kind} showRef refs={refs} onChanged={reload} onDeleted={() => composer.current?.focus()} />)}</ul>
        )}
    </div>
  );
}

/** Notes about one run, shown on its page. */
export function RunNotes({ projectId, kind, run }: { projectId: string; kind: Kind; run: { id: string; title: string } }) {
  const notes = useResource<NoteRec[]>(`/api/projects/${projectId}/notes?ref_kind=run&ref_id=${run.id}`);
  const [open, setOpen] = useState(false);
  const addBtn = useRef<HTMLButtonElement>(null);
  const n = notes.data?.length ?? 0;
  const close = () => { setOpen(false); requestAnimationFrame(() => addBtn.current?.focus()); };
  return (
    <section className="card card-pad stack" aria-labelledby="run-notes">
      <div className="row between wrap">
        <h3 id="run-notes" style={{ margin: 0 }}>Your notes on this run{n ? ` (${n})` : ""}</h3>
        {!open && <button ref={addBtn} className="btn sm" onClick={() => setOpen(true)}><Icon name="plus" size={13} />Add a note</button>}
      </div>
      {open && <Composer submitLabel="Add note" fixedRef={{ kind: "run", id: run.id, label: run.title }} autoFocus
        onSubmit={async (body) => { await api.post(`/api/projects/${projectId}/notes`, { body, ref_kind: "run", ref_id: run.id }); await notes.reload(); close(); }}
        onCancel={close} />}
      {n > 0 && <ul className="notes flat">{notes.data!.map((x) => <NoteItem key={x.id} n={x} kind={kind} showRef={false} onChanged={notes.reload} onDeleted={() => addBtn.current?.focus()} />)}</ul>}
      {n === 0 && !open && <div className="small subtle">Record what this run shows or why you ran it. {PRIVACY}</div>}
    </section>
  );
}
