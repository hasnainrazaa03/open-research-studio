import { Link } from "react-router-dom";
import { displayTitle, kindLabel, projPath } from "../context";
import type { Project } from "../types";
import { Icon } from "./Icon";
import { fmtBytes, timeAgo } from "./ui";

export type StatusTone = "done" | "wait" | "bad" | "run" | "idle";

const STAGE_LABEL: Record<string, string> = {
  queued: "Waiting to start", extract: "Extracting the text", profile: "Profiling the data",
  walkthrough: "Building the walkthrough", guide: "Drafting the guide",
};
/** A processing stage in words (the server's stage keys are internal). */
export const stageLabel = (stage?: string) => (stage && STAGE_LABEL[stage]) || "Processing…";

/** One plain-language status per project, derived from processing state and the latest run. */
export function projectStatus(p: Project): { label: string; tone: StatusTone } {
  const proc = p.state?.processing;
  const r = p.last_run;
  if (proc?.status === "running") return { label: stageLabel(proc.stage), tone: "run" };
  if (proc?.status === "error") return { label: "Needs attention", tone: "bad" };
  if (r) {
    if (r.status === "queued" || r.status === "running") return { label: "Run in progress", tone: "run" };
    if (r.status === "failed") return { label: "Run failed", tone: "bad" };
    if (r.status === "not_executed") return { label: "Run not executed", tone: "wait" };
    if (r.verdict === "matched") return { label: "Result matched", tone: "done" };
    if (r.verdict === "partial") return { label: "Partially matched", tone: "wait" };
    if (r.verdict === "not_matched") return { label: "Did not match", tone: "bad" };
    if (r.verdict === "could_not_check") return { label: "Could not check", tone: "wait" };
    return { label: "Results ready", tone: "done" };
  }
  if ((p.n_plans ?? 0) > 0) return { label: "Plan ready for review", tone: "wait" };
  if (proc?.status === "done") return { label: p.kind === "paper" ? "Walkthrough ready" : "Profile ready", tone: "done" };
  return { label: "Add files to begin", tone: "idle" };
}

export function StatusLine({ p }: { p: Project }) {
  const s = projectStatus(p);
  return <span className="project-status"><span className={`status-dot ${s.tone}`} />{s.label}</span>;
}

export function ProjectRow({ p, detail = false }: { p: Project; detail?: boolean }) {
  return (
    <Link to={projPath(p.kind, p.id)} className="project-row">
      <span className={`project-mark ${p.kind}`}><Icon name={p.kind === "paper" ? "paper" : "database"} size={18} /></span>
      <span style={{ minWidth: 0 }}>
        <span className="project-title"><span title={p.title}>{displayTitle(p)}</span>{p.is_sample && <span className="badge sample">Sample</span>}</span>
        <span className="project-sub">
          <span>{kindLabel(p.kind)}</span><span aria-hidden="true">·</span><span>Updated {timeAgo(p.updated_at)}</span>
          {detail && <><span aria-hidden="true">·</span><span>{p.n_files ?? 0} file{p.n_files === 1 ? "" : "s"}{p.storage_bytes ? ` (${fmtBytes(p.storage_bytes)})` : ""}</span>
            <span aria-hidden="true">·</span><span>{p.n_runs ?? 0} run{p.n_runs === 1 ? "" : "s"}</span></>}
        </span>
      </span>
      <StatusLine p={p} />
    </Link>
  );
}
