// App-wide state shared by the shell and pages: the workspace summary (polled), breadcrumbs, and the
// locally stored display name. Kept separate from App.tsx so components can import it without cycles.
import { createContext, useContext, useEffect, useSyncExternalStore } from "react";
import { BRAND } from "./brand";
import { HealthContext } from "./hooks";
import type { Kind, Project, Workspace } from "./types";

/* ---------- workspace ---------- */
/** offline: the server stopped answering (the workspace summary is polled every few seconds). */
interface WorkspaceCtx { ws: Workspace | undefined; projects: Project[]; reload: () => void; offline?: boolean }
export const WorkspaceContext = createContext<WorkspaceCtx>({ ws: undefined, projects: [], reload: () => undefined });
export const useWorkspace = () => useContext(WorkspaceContext);
export function useProjects() {
  const { projects, reload } = useContext(WorkspaceContext);
  return { projects, reload };
}

export function useAppName() {
  const h = useContext(HealthContext);
  return h?.app_name ?? BRAND.name;
}

/* ---------- breadcrumbs (shown in the top bar) ---------- */
export interface Crumb { label: string; to?: string }
interface CrumbsCtx { crumbs: Crumb[] | null; set: (c: Crumb[] | null) => void }
export const CrumbsContext = createContext<CrumbsCtx>({ crumbs: null, set: () => undefined });

/** Set the top-bar trail for the current page. The last crumb is the current page. */
export function useCrumbs(crumbs: Crumb[] | null) {
  const { set } = useContext(CrumbsContext);
  const key = JSON.stringify(crumbs);
  useEffect(() => {
    set(key === "null" ? null : (JSON.parse(key) as Crumb[]));
    return () => set(null);
  }, [key, set]);
}

/* ---------- display name (this browser only; there are no accounts) ---------- */
const NAME_KEY = "ors.displayName";
const listeners = new Set<() => void>();
const readName = () => {
  try { return localStorage.getItem(NAME_KEY) ?? ""; } catch { return ""; }
};
function subscribe(fn: () => void) {
  listeners.add(fn);
  const onStorage = (e: StorageEvent) => e.key === NAME_KEY && fn();
  window.addEventListener("storage", onStorage);
  return () => { listeners.delete(fn); window.removeEventListener("storage", onStorage); };
}
export function setDisplayName(v: string) {
  const clean = v.replace(/\s+/g, " ").trim().slice(0, 60);
  try { if (clean) localStorage.setItem(NAME_KEY, clean); else localStorage.removeItem(NAME_KEY); } catch { /* storage disabled */ }
  listeners.forEach((fn) => fn());
}
export function useDisplayName() {
  return useSyncExternalStore(subscribe, readName, () => "");
}
export function initials(name: string) {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  return ((parts[0]?.[0] ?? "") + (parts.length > 1 ? parts[parts.length - 1][0] : "")).toUpperCase();
}

/* ---------- routes ---------- */
export const projPath = (kind: Kind | undefined, id: string) => `/${kind === "paper" ? "papers" : "datasets"}/${id}`;
/** Title without the "SAMPLE · " prefix, for places that already show a Sample badge next to it. */
export const displayTitle = (p: { title: string; is_sample?: boolean }) => (p.is_sample ? p.title.replace(/^SAMPLE · /, "") : p.title);
export const kindLabel = (kind: Kind | undefined) => (kind === "paper" ? "Paper study" : "Dataset exploration");

type Attention = Workspace["attention"][number];
export function attentionPath(a: Attention) {
  if (a.run_id) return `/runs/${a.run_id}`;
  const base = projPath(a.project_kind, a.project_id);
  if (a.plan_id) return `${base}?plan=${a.plan_id}`;
  if (a.kind.startsWith("guide")) return `${base}?tab=guide`;
  return base;
}
