import { useEffect, useRef, useState, type ReactNode } from "react";
import { api } from "../api";
import { displayTitle, useProjects } from "../context";
import { useAsyncAction } from "../hooks";
import type { Project } from "../types";
import { Icon } from "./Icon";
import { ErrorBox, Spinner } from "./ui";

/** Project title and description, editable in place. Saves through PATCH /api/projects/:id. */
export function ProjectTitle({ project, onSaved }: { project: Project; onSaved: () => void | Promise<void> }) {
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState(displayTitle(project));
  const [desc, setDesc] = useState(project.description ?? "");
  const save = useAsyncAction();
  const { reload } = useProjects();
  const input = useRef<HTMLInputElement>(null);
  const opener = useRef<HTMLButtonElement>(null);

  useEffect(() => { if (!editing) { setTitle(displayTitle(project)); setDesc(project.description ?? ""); } }, [project, editing]);
  useEffect(() => { if (editing) input.current?.select(); }, [editing]);

  const close = () => { setEditing(false); requestAnimationFrame(() => opener.current?.focus()); };
  const submit = () => save.run(async () => {
    // Sample projects keep their "SAMPLE ·" prefix so they stay recognizable in exports.
    const t = title.trim();
    await api.patch(`/api/projects/${project.id}`, { title: project.is_sample && t ? `SAMPLE · ${t}` : t, description: desc });
    await onSaved();
    reload();
    close();
  });

  if (!editing) {
    return (
      <>
        <div className="title-row">
          <h1 title={project.title}>{displayTitle(project)}</h1>
          <button ref={opener} className="icon-btn title-edit" onClick={() => setEditing(true)} aria-label="Rename project or edit its description" title="Rename or edit description">
            <Icon name="edit" size={15} />
          </button>
        </div>
        {project.description && <p className="lead">{project.description}</p>}
      </>
    );
  }
  return (
    <form className="title-form stack tight" onSubmit={(e) => { e.preventDefault(); if (title.trim()) void submit(); }}
      onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); close(); } }}>
      <label className="sr-only" htmlFor="proj-title">Project name</label>
      <input id="proj-title" ref={input} className="input title-input" value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} required />
      <label className="sr-only" htmlFor="proj-desc">Description</label>
      <textarea id="proj-desc" className="textarea" rows={2} value={desc} maxLength={2000} placeholder="Add a short description (optional)" onChange={(e) => setDesc(e.target.value)} />
      <div className="row">
        <button className={`btn ${project.kind} sm`} type="submit" disabled={save.busy || !title.trim()}>{save.busy && <Spinner />}Save</button>
        <button className="btn sm" type="button" onClick={close}>Cancel</button>
      </div>
      <ErrorBox error={save.error} />
    </form>
  );
}

export interface Fact { label: ReactNode; tone?: "ok" | "warn" | "bad" | "info" }

/** "What to do next" bar at the top of a project: one recommended action plus the progress facts behind it. */
export function NextStep({ title, children, facts = [], action, busy }: {
  title: ReactNode; children?: ReactNode; facts?: Fact[]; action?: ReactNode; busy?: boolean;
}) {
  return (
    // While busy it can take the focus (after "Try again", the button that had it is gone).
    <section className="next-step card" aria-label="Next step" id={busy ? "processing-status" : undefined} tabIndex={busy ? -1 : undefined}>
      <span className={`next-ic${busy ? " busy" : ""}`} aria-hidden="true">{busy ? <Spinner /> : <Icon name="arrow" size={16} />}</span>
      <div className="grow next-main">
        <div className="kicker">{busy ? "In progress" : "Next step"}</div>
        <div className="next-title">{title}</div>
        {children && <div className="small muted">{children}</div>}
        {facts.length > 0 && (
          <ul className="next-facts">{facts.map((f, i) => <li key={i} className={f.tone ? `t-${f.tone}` : undefined}>{f.label}</li>)}</ul>
        )}
      </div>
      {action && <div className="row wrap next-actions">{action}</div>}
    </section>
  );
}
