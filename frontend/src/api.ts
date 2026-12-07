// Thin API client. All requests go to the same origin (/api), proxied by Vite in development.

export class ApiError extends Error {
  status: number;
  hint: string;
  errors: string[];
  /** Extra fields the server sent with the error (e.g. code: "stale", latest_id). */
  data: Record<string, unknown>;
  constructor(status: number, message: string, hint = "", errors: string[] = [], data: Record<string, unknown> = {}) {
    super(message);
    this.status = status;
    this.hint = hint;
    this.errors = errors;
    this.data = data;
  }
}

/** True when a save was refused because the thing changed elsewhere since it was loaded. */
export const isStale = (e: unknown) => e instanceof ApiError && e.status === 409 && e.data.code === "stale";

async function handle<T>(res: Response): Promise<T> {
  if (res.ok) {
    const ct = res.headers.get("content-type") ?? "";
    return (ct.includes("application/json") ? res.json() : res.text()) as Promise<T>;
  }
  let message = `Request failed (${res.status})`;
  let hint = "";
  let errors: string[] = [];
  let data: Record<string, unknown> = {};
  try {
    const body = await res.json();
    const e = body?.error ?? body?.detail ?? body;
    if (e && typeof e === "object" && !Array.isArray(e)) data = e as Record<string, unknown>;
    if (typeof e === "string") message = e;
    else if (e) {
      if (typeof e.message === "string") message = e.message;
      else if (e.message && typeof e.message === "object") {
        message = e.message.message ?? message;
        hint = e.message.hint ?? "";
      }
      hint = e.hint ?? hint;
      errors = Array.isArray(e.errors) ? e.errors : [];
      if (Array.isArray(e) && e[0]?.msg) message = e.map((x: { msg: string }) => x.msg).join("; ");
    }
  } catch {
    /* non-JSON error body */
  }
  // Signed out while the page is open (password protection, app/access.py): ask for the password over the page
  // (components/SignInAgain.tsx), so unsaved work on it is kept.
  if (res.status === 401 && data.code === "auth_required" && typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent("ors:signed-out"));
  }
  if (res.status === 0 || res.status >= 502) hint ||= "The app's server may have stopped. Check the terminal it was started from (or run make dev in the project folder), then try again.";
  throw new ApiError(res.status, message, hint, errors, data);
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, {
      method,
      headers: body instanceof FormData || body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body instanceof FormData ? body : body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "The app's server is not responding.", "Check the terminal it was started from (or run make dev in the project folder), then try again.");
  }
  return handle<T>(res);
}

export const api = {
  get: <T,>(path: string) => request<T>("GET", path),
  post: <T,>(path: string, body?: unknown) => request<T>("POST", path, body ?? {}),
  put: <T,>(path: string, body: unknown) => request<T>("PUT", path, body),
  patch: <T,>(path: string, body: unknown) => request<T>("PATCH", path, body),
  del: <T,>(path: string) => request<T>("DELETE", path),
  /** Upload one file. Uses XMLHttpRequest so the caller can show real progress (fetch cannot report it). */
  upload: <T,>(projectId: string, role: string, file: File, process = true, onProgress?: (fraction: number) => void, signal?: AbortSignal) => {
    const fd = new FormData();
    fd.append("role", role);
    fd.append("process", String(process));
    fd.append("file", file);
    return new Promise<T>((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", `/api/projects/${projectId}/files`);
      xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress?.(e.loaded / e.total); };
      xhr.onload = () => {
        onProgress?.(1);
        const res = new Response(xhr.responseText, { status: xhr.status, headers: { "content-type": xhr.getResponseHeader("content-type") ?? "" } });
        handle<T>(res).then(resolve, reject);
      };
      xhr.onerror = () => reject(new ApiError(0, "The app's server is not responding.", "Check the terminal it was started from (or run make dev in the project folder), then try again."));
      xhr.onabort = () => reject(new ApiError(0, "The upload was cancelled. Nothing was stored."));
      if (signal) {
        if (signal.aborted) { reject(new ApiError(0, "The upload was cancelled. Nothing was stored.")); return; }
        signal.addEventListener("abort", () => xhr.abort(), { once: true });
      }
      xhr.send(fd);
    });
  },
};

export const fileUrl = (fileId: string, page?: number) => `/api/files/${fileId}/content${page ? `#page=${page}` : ""}`;
