import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { api, ApiError } from "./api";
import type { Health } from "./types";

export interface Loadable<T> {
  data: T | undefined;
  error: ApiError | undefined;
  loading: boolean;
  reload: () => Promise<void>;
  setData: (d: T) => void;
}

/** Fetch a resource; optionally keep polling while `pollWhile(data)` is true. */
export function useResource<T>(path: string | null, pollWhile?: (d: T) => boolean, intervalMs = 1500): Loadable<T> {
  const [data, setData] = useState<T>();
  const [error, setError] = useState<ApiError>();
  const [loading, setLoading] = useState(!!path);
  const pollRef = useRef(pollWhile);
  pollRef.current = pollWhile;

  const load = useCallback(async () => {
    if (!path) return;
    try {
      const d = await api.get<T>(path);
      setData(d);
      setError(undefined);
    } catch (e) {
      setError(e as ApiError);
    } finally {
      setLoading(false);
    }
  }, [path]);

  useEffect(() => {
    setLoading(!!path);
    setData(undefined);
    void load();
  }, [load, path]);

  // Keep polling while `pollWhile(data)` holds. If a poll fails (e.g. the server restarted), keep retrying
  // with a gentler interval instead of stopping for good.
  useEffect(() => {
    if (!pollRef.current) return;
    if (data !== undefined ? !pollRef.current(data) && !error : !error) return;
    const t = setTimeout(() => void load(), error ? Math.max(intervalMs, 4000) : intervalMs);
    return () => clearTimeout(t);
  }, [data, error, load, intervalMs]);

  return { data, error, loading, reload: load, setData };
}

export const HealthContext = createContext<Health | undefined>(undefined);
export const useHealth = () => useContext(HealthContext);

export function useDocumentTitle(title: string | undefined, appName: string) {
  useEffect(() => {
    document.title = title ? `${title} · ${appName}` : appName;
  }, [title, appName]);
}

export function useAsyncAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError>();
  const run = useCallback(async <T,>(fn: () => Promise<T>): Promise<T | undefined> => {
    setBusy(true);
    setError(undefined);
    try {
      return await fn();
    } catch (e) {
      setError(e as ApiError);
      return undefined;
    } finally {
      setBusy(false);
    }
  }, []);
  return { busy, error, run, clearError: () => setError(undefined) };
}
