import { useNavigate } from "react-router-dom";
import { useResource } from "../hooks";
import type { RunLite } from "../types";
import { fmtDate } from "./ui";

/** "Compare with…" picker: other finished runs of the same kind in the same project. */
export function CompareWith({ run }: { run: Pick<RunLite, "id" | "project_id" | "kind" | "status"> }) {
  const nav = useNavigate();
  const runs = useResource<RunLite[]>(`/api/runs?project_id=${run.project_id}`);
  const others = (runs.data ?? []).filter((r) => r.id !== run.id && r.kind === run.kind && r.status !== "queued" && r.status !== "running");
  if (run.status === "queued" || run.status === "running" || !others.length) return null;
  return (
    <label className="compare-with">
      <span className="small muted">Compare with</span>
      <select className="select" value="" onChange={(e) => e.target.value && nav(`/runs/compare?a=${run.id}&b=${e.target.value}`)}>
        <option value="">another run…</option>
        {others.slice(0, 30).map((r) => <option key={r.id} value={r.id}>{r.title.slice(0, 60)} · {fmtDate(r.created_at)}</option>)}
      </select>
    </label>
  );
}
