import { useEffect, useId, useRef, useState } from "react";
import { Spinner, useTabTrap } from "./ui";

/** When the session ends while a page is open (password protection, app/access.py), sign in again over the page,
 *  so whatever has not been saved yet (a typed question, a plan being edited) is kept. api.ts raises the event. */
export function SignInAgain() {
  const [open, setOpen] = useState(false);
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const titleId = useId();
  useTabTrap(box, open);
  useEffect(() => {
    const show = () => setOpen(true);
    window.addEventListener("ors:signed-out", show);
    return () => window.removeEventListener("ors:signed-out", show);
  }, []);
  useEffect(() => { if (open) input.current?.focus(); }, [open]);
  if (!open) return null;
  const here = window.location.pathname + window.location.search;
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const r = await fetch("/api/auth/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ password }) });
      if (r.ok) { setOpen(false); setPassword(""); return; }
      const body = await r.json().catch(() => ({}));
      setError(body?.error?.message ?? `Signing in failed (${r.status}).`);
      input.current?.focus();
    } catch {
      setError("The app's server is not responding. Try again in a moment.");
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <div className="modal-scrim" />
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby={titleId} aria-describedby={`${titleId}-d`} ref={box} style={{ maxWidth: 440 }}>
        <h2 id={titleId} style={{ marginBottom: 6 }}>Your session ended</h2>
        <p id={`${titleId}-d`} className="muted" style={{ marginTop: 0 }}>Sign in again to carry on. This page stays as it is, so nothing you have not saved yet is lost.</p>
        <form onSubmit={submit} className="stack tight">
          <label className="label" htmlFor={`${titleId}-pw`}>Password</label>
          <input id={`${titleId}-pw`} ref={input} className="input" type="password" autoComplete="current-password" required
            value={password} onChange={(e) => setPassword(e.target.value)} aria-invalid={!!error} aria-describedby={error ? `${titleId}-err` : undefined} />
          {error && <p id={`${titleId}-err`} role="alert" className="small" style={{ color: "var(--bad)", margin: 0, fontWeight: 600 }}>{error}</p>}
          <div className="row" style={{ justifyContent: "space-between", marginTop: 8 }}>
            <a className="small" href={`/login?next=${encodeURIComponent(here)}&error=ended`}>Go to the sign-in page instead</a>
            <button className="btn primary" type="submit" aria-disabled={busy}>{busy && <Spinner />}Sign in</button>
          </div>
        </form>
      </div>
    </>
  );
}
