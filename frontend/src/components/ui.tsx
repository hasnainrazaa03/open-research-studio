import { useEffect, useId, useRef, useState, type ReactNode, type RefObject } from "react";
import { Link } from "react-router-dom";
import type { ApiError } from "../api";
import { Icon } from "./Icon";

export function Spinner({ large = false }: { large?: boolean }) {
  return <span className={`spinner${large ? " lg" : ""}`} role="status" aria-label="Loading" />;
}

export function Loading({ label = "Loading…" }: { label?: string }) {
  return (
    <div className="loading-block">
      <Spinner large />
      <span>{label}</span>
    </div>
  );
}

export function EmptyState({ icon = "layers", title, children, action }: { icon?: string; title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="empty">
      <div className="empty-ic"><Icon name={icon} size={22} /></div>
      <h3>{title}</h3>
      {children && <p>{children}</p>}
      {action}
    </div>
  );
}

export function ErrorBox({ error, onRetry, title }: { error: ApiError | Error | undefined; onRetry?: () => void; title?: string }) {
  if (!error) return null;
  const hint = (error as ApiError).hint;
  const errors = (error as ApiError).errors ?? [];
  return (
    <div className="callout bad" role="alert">
      <Icon name="alert" className="ic" />
      <div className="grow">
        <strong>{title ?? error.message}</strong>
        {title && <div>{error.message}</div>}
        {errors.length > 0 && <ul className="clean small" style={{ marginTop: 4 }}>{errors.map((e) => <li key={e}>{e}</li>)}</ul>}
        {hint && <div className="small" style={{ marginTop: 4 }}>{hint}</div>}
      </div>
      {onRetry && <button className="btn sm" onClick={onRetry}><Icon name="refresh" size={14} />Retry</button>}
    </div>
  );
}

export function Callout({ tone = "info", icon, title, children }: { tone?: "info" | "warn" | "bad" | "ok" | "neutral"; icon?: string; title?: ReactNode; children?: ReactNode }) {
  const ic = icon ?? { info: "info", warn: "alert", bad: "alert", ok: "check", neutral: "info" }[tone];
  return (
    <div className={`callout ${tone}`}>
      <Icon name={ic} className="ic" />
      <div className="grow">
        {title && <strong style={{ display: "block" }}>{title}</strong>}
        {children}
      </div>
    </div>
  );
}

/** Keep Tab and Shift+Tab inside an open dialog or drawer (the page behind it is not reachable). */
export function useTabTrap(ref: RefObject<HTMLElement | null>, active = true) {
  useEffect(() => {
    if (!active) return;
    const SEL = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';
    const onKey = (e: KeyboardEvent) => {
      const el = ref.current;
      if (e.key !== "Tab" || !el) return;
      const f = Array.from(el.querySelectorAll<HTMLElement>(SEL)).filter((x) => x.getClientRects().length > 0);
      if (!f.length) { e.preventDefault(); el.focus(); return; }
      const first = f[0], last = f[f.length - 1], active = document.activeElement;
      if (!el.contains(active)) { e.preventDefault(); (e.shiftKey ? last : first).focus(); }
      else if (e.shiftKey && (active === first || active === el)) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && active === last) { e.preventDefault(); first.focus(); }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [ref, active]);
}

export function Drawer({ title, subtitle, onClose, children, actions }: { title: ReactNode; subtitle?: ReactNode; onClose: () => void; children: ReactNode; actions?: ReactNode }) {
  const titleId = useId();
  const ref = useRef<HTMLDivElement>(null);
  const close = useRef(onClose);
  close.current = onClose;
  useTabTrap(ref);
  const openedAt = useRef(Date.now());  // (the second click of a double-click must not close it at once)
  useEffect(() => {
    // Move focus into the drawer (its title is read first) and give it back to the opener when it closes.
    const opener = document.activeElement as HTMLElement | null;
    ref.current?.focus();
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && close.current();
    window.addEventListener("keydown", onKey);
    return () => { window.removeEventListener("keydown", onKey); if (opener?.isConnected) opener.focus(); };
  }, []);
  return (
    <>
      <div className="drawer-scrim" onClick={() => { if (Date.now() - openedAt.current > 400) onClose(); }} />
      <div className="drawer" role="dialog" aria-modal="true" aria-labelledby={titleId} ref={ref} tabIndex={-1}>
        <div className="drawer-head">
          <div className="grow">
            <h3 id={titleId}>{title}</h3>
            {subtitle && <div className="small muted" style={{ marginTop: 2 }}>{subtitle}</div>}
          </div>
          <div className="row">{actions}<button className="icon-btn" onClick={onClose} aria-label="Close"><Icon name="x" /></button></div>
        </div>
        <div className="drawer-body">{children}</div>
      </div>
    </>
  );
}

export function ConfirmDialog({ title, children, confirmLabel = "Confirm", danger, busy, onConfirm, onCancel }: {
  title: string; children: ReactNode; confirmLabel?: string; danger?: boolean; busy?: boolean; onConfirm: () => void; onCancel: () => void;
}) {
  const ref = useRef<HTMLButtonElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const titleId = useId();
  const cancel = useRef(onCancel);
  cancel.current = onCancel;
  useTabTrap(box);
  useEffect(() => {
    // Focus Cancel, close on Escape, and give focus back to whatever opened the dialog.
    const opener = document.activeElement as HTMLElement | null;
    ref.current?.focus();
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); cancel.current(); } };
    window.addEventListener("keydown", onKey, true);
    return () => { window.removeEventListener("keydown", onKey, true); if (opener?.isConnected) opener.focus(); };
  }, []);
  return (
    <>
      <div className="modal-scrim" onClick={onCancel} />
      <div className="modal" role="alertdialog" aria-modal="true" aria-labelledby={titleId} ref={box}>
        <h2 id={titleId} style={{ marginBottom: 8 }}>{title}</h2>
        <div className="muted" style={{ marginBottom: 18 }}>{children}</div>
        <div className="row" style={{ justifyContent: "flex-end" }}>
          <button className="btn" onClick={onCancel} ref={ref}>Cancel</button>
          <button className={`btn ${danger ? "danger solid" : "primary"}`} onClick={onConfirm} disabled={busy}>
            {busy && <Spinner />}{confirmLabel}
          </button>
        </div>
      </div>
    </>
  );
}

export function Dropzone({ accept, onFiles, title, help, multiple = false, disabled }: {
  accept: string; onFiles: (f: File[]) => void; title: string; help?: string; multiple?: boolean; disabled?: boolean;
}) {
  const [over, setOver] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  return (
    <div
      className={`dropzone${over ? " over" : ""}`}
      role="button"
      tabIndex={0}
      aria-disabled={disabled}
      onClick={() => !disabled && input.current?.click()}
      onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && input.current?.click()}
      onDragOver={(e) => { e.preventDefault(); setOver(true); }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setOver(false);
        if (!disabled) onFiles(Array.from(e.dataTransfer.files));
      }}
    >
      <Icon name="upload" size={22} />
      <div className="dz-title">{title}</div>
      {help && <div className="small subtle">{help}</div>}
      <input ref={input} type="file" accept={accept} multiple={multiple} hidden
        onChange={(e) => { onFiles(Array.from(e.target.files ?? [])); e.target.value = ""; }} />
    </div>
  );
}

export function fmtBytes(n: number | undefined) {
  if (n === undefined || n === null) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  if (n < 1024 ** 4) return `${(n / 1024 ** 3).toFixed(1)} GB`;
  return `${(n / 1024 ** 4).toFixed(1)} TB`;
}

export function fmtDate(iso: string | null | undefined) {
  if (!iso) return "—";
  const d = new Date(iso);
  return d.toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

/** After "Try again" the button is gone: move focus to the panel that now shows the processing (or the page title). */
export function focusProcessing() {
  const focusOn = (el: HTMLElement | null) => {
    if (!el) return;
    if (!el.hasAttribute("tabindex")) el.setAttribute("tabindex", "-1");
    el.focus();
    if (el.id !== "processing-status") return;
    // When the processing ends its panel goes away, and with it the focus: move on to what replaced it (an error, the
    // next step) or the page title, unless the person has gone somewhere else meanwhile.
    const obs = new MutationObserver(() => {
      if (el.isConnected) return;
      obs.disconnect();
      if (document.activeElement && document.activeElement !== document.body) return;
      focusOn(document.getElementById("processing-status") ?? document.querySelector<HTMLElement>(
        '.page [role="alert"], main [role="alert"], .next-step, main h1, .page h1'));
    });
    obs.observe(document.body, { childList: true, subtree: true });
    window.setTimeout(() => obs.disconnect(), 15 * 60 * 1000);
  };
  requestAnimationFrame(() => focusOn(document.getElementById("processing-status") ?? document.querySelector<HTMLElement>("main h1, .page h1")));
}

/** A moment in this computer's time zone, with the year (the run pages' times are local too). */
export function fmtDateTime(iso: string | null | undefined) {
  if (!iso) return "—";
  return new Date(iso).toLocaleString(undefined, { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

/** The same moment in UTC, for a tooltip beside a local time. */
export const utcTitle = (iso: string) => `${iso.slice(0, 10)} ${iso.slice(11, 16)} UTC`;

export function timeAgo(iso: string | null | undefined) {
  if (!iso) return "";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return `${Math.floor(s / 86400)} d ago`;
}

export function fmtNum(v: unknown, digits = 3): string {
  if (v === null || v === undefined || v === "") return "—";
  if (typeof v === "number") {
    if (!Number.isFinite(v)) return "—";
    if (Number.isInteger(v)) return v.toLocaleString();
    const a = Math.abs(v);
    if (a !== 0 && a < 0.001) return v.toExponential(2);
    if (a >= 10000) return v.toLocaleString(undefined, { maximumFractionDigits: 0 });
    if (a >= 100) return v.toLocaleString(undefined, { maximumFractionDigits: 1 });
    return v.toLocaleString(undefined, { maximumFractionDigits: digits });
  }
  return String(v);
}

export function Disclosure({ summary, children, open = false }: { summary: ReactNode; children: ReactNode; open?: boolean }) {
  return (
    <details className="disclosure" open={open}>
      <summary><span className="chev"><Icon name="chevron" size={14} /></span>{summary}</summary>
      <div style={{ marginTop: 10 }}>{children}</div>
    </details>
  );
}

export function Tabs<T extends string>({ tabs, value, onChange }: {
  tabs: { key: T; label: ReactNode; count?: number; icon?: string; step?: number; done?: boolean }[];
  /** byKeys: moved with the arrow keys (pages replace the history entry instead of adding one per press). */
  value: T; onChange: (k: T, byKeys?: boolean) => void;
}) {
  const known = tabs.some((t) => t.key === value);
  const list = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = list.current?.querySelector<HTMLElement>('[aria-selected="true"]');
    if (el && list.current && list.current.scrollWidth > list.current.clientWidth) el.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [value]);
  return (
    <div className="tabs" role="tablist" ref={list} onKeyDown={(e) => {
      // Arrow keys, Home and End move between tabs (one tab stop for the whole list).
      const i = tabs.findIndex((t) => t.key === value);
      const j = e.key === "ArrowRight" ? (i + 1) % tabs.length : e.key === "ArrowLeft" ? (i - 1 + tabs.length) % tabs.length
        : e.key === "Home" ? 0 : e.key === "End" ? tabs.length - 1 : -1;
      if (j < 0) return;
      e.preventDefault();
      onChange(tabs[j].key, true);
      requestAnimationFrame(() => list.current?.querySelectorAll<HTMLElement>('[role="tab"]')[j]?.focus());
    }}>
      {tabs.map((t) => (
        <button key={t.key} role="tab" aria-selected={value === t.key} tabIndex={value === t.key || (!known && t === tabs[0]) ? 0 : -1}
          className={`tab${value === t.key ? " active" : ""}${t.done ? " done" : ""}`} onClick={() => onChange(t.key)}>
          {t.step !== undefined && <span className="step-n">{t.done && value !== t.key ? <Icon name="check" size={12} stroke={3} /> : t.step}</span>}
          {t.icon && <Icon name={t.icon} size={15} />}
          {t.label}
          {t.count !== undefined && <span className="count">{t.count}</span>}
        </button>
      ))}
    </div>
  );
}

/** Upload progress for one file. The text is announced once (start, then "processing"); the bar carries the value. */
export function UploadProgress({ name, fraction, index, total }: { name: string; fraction: number; index?: number; total?: number }) {
  const pct = Math.round(Math.min(1, Math.max(0, fraction)) * 100);
  const label = `Uploading ${name}${total && total > 1 ? ` (${(index ?? 0) + 1} of ${total})` : ""}`;
  return (
    <div className="upload-progress">
      <div className="row between small" style={{ gap: 8 }}>
        <span className="ellipsis" role="status">{pct < 100 ? label : `${label}: processing…`}</span>
        <span className="num" aria-hidden="true">{pct < 100 ? `${pct}%` : ""}</span>
      </div>
      <div className="upload-bar" role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct}><span style={{ width: `${pct}%` }} /></div>
    </div>
  );
}

/** Page-level load failure: retry for temporary problems; a way back when the thing no longer exists. */
export function LoadError({ error, onRetry, back }: { error: ApiError | Error; onRetry: () => void; back: { to: string; label: string } }) {
  // Not found or the wrong kind of page: trying again cannot help, so only the ways out are offered.
  const status = (error as ApiError).status;
  const gone = status === 404 || status === 400;
  const open = (error as ApiError).data?.open;
  return (
    <div className="stack">
      <ErrorBox error={error} onRetry={gone ? undefined : onRetry} />
      <div className="row wrap" style={{ gap: 8 }}>
        {typeof open === "string" && open.startsWith("/") && <Link className="btn" to={open}>Open it there</Link>}
        <Link className={`btn${gone && !open ? "" : " ghost"}`} to={back.to}>{back.label}</Link>
      </div>
    </div>
  );
}


/** Numbers ("-7.48e-05", "0.472"), "(p < 0.001)", "p = 0.03" and ranges such as "1st–99th" never break across
 *  lines (in table cells and report prose). */
export function keepWhole(text: string): ReactNode {
  // ("2026-12-09 07:16" dates, "p = 0.05", "1st–99th", "−7.48e−05", "(p < 0.001)")
  const parts = text.split(/(\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2})?(?: UTC)?)?|\(?p\s*[<=>]\s*[\d.]+\)?|\d+(?:st|nd|rd|th)[–-]\d+(?:st|nd|rd|th)|\d[\d.,]*[–]\d[\d.,]*%?|[-−]?\d[\d.,]*(?:e[-+−]?\d+)?%?)/);
  return parts.length === 1 ? text : parts.map((p, i) => (i % 2 ? <span key={i} className="nowrap">{p}</span> : p));
}
