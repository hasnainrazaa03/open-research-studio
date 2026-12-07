import { useNavigate } from "react-router-dom";
import { useResource } from "../hooks";
import type { RunLite } from "../types";
import { fmtDate } from "./ui";

type Base = Pick<RunLite, "id" | "project_id" | "kind" | "status" | "code_origin"> & { target_id?: string | null };

/** Runs that can be compared with `base`: finished runs of the same kind, result and code origin. */
export function comparableRuns(base: Base, runs: RunLite[]) {
  return runs.filter((r) => r.id !== base.id && r.kind === base.kind && r.status === "succeeded" &&
    r.code_origin === base.code_origin && (base.kind !== "reproduction" || r.target_id === base.target_id));
}

/** A run's label that tells similar runs apart: title, plan version, time and a short id. */
export const runOption = (r: RunLite) => `${r.title.slice(0, 56)} · plan v${r.plan_version ?? "?"} · ${fmtDate(r.created_at)} · #${r.id.slice(0, 6)}`;

/** "Compare with…" picker: other finished runs of the same result in the same project. */
export function CompareWith({ run }: { run: Base }) {
  const nav = useNavigate();
  const runs = useResource<RunLite[]>(`/api/runs?project_id=${run.project_id}`);
  const others = comparableRuns(run, runs.data ?? []);
  if (run.status !== "succeeded" || !others.length) return null;
  return (
    <label className="compare-with">
      <span className="small muted">Compare with</span>
      <select className="select" value="" onChange={(e) => e.target.value && nav(`/runs/compare?a=${run.id}&b=${e.target.value}`)}>
        <option value="">another run…</option>
        {others.slice(0, 30).map((r) => <option key={r.id} value={r.id}>{runOption(r)}</option>)}
      </select>
    </label>
  );
}
