// The application frame: navy sidebar, frosted top bar (breadcrumbs, search, attention, help) and the
// "start a project" dialog. Everything shown here comes from the live workspace summary.
import { useEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from "react";
import { Link, NavLink, useLocation, useNavigate } from "react-router-dom";
import { BRAND, OFFERINGS } from "../brand";
import {
  attentionPath, displayTitle, initials, kindLabel, projPath, useAppName, useDisplayName, useWorkspace, type Crumb,
} from "../context";
import { useHealth } from "../hooks";
import type { Workspace } from "../types";
import { BrandMark, Icon } from "./Icon";
import { timeAgo, useTabTrap } from "./ui";

/* ---------------- Sidebar ---------------- */
export function Sidebar({ open, onNavigate }: { open: boolean; onNavigate: () => void }) {
  const { ws, projects, offline } = useWorkspace();
  const health = useHealth();
  const name = useDisplayName();
  const appName = useAppName();
  const nPaper = projects.filter((p) => p.kind === "paper").length;
  const nData = projects.filter((p) => p.kind === "dataset").length;
  const attention = ws?.attention ?? [];
  const attBad = attention.some((a) => a.severity === "error");
  const tmpl = health?.sandbox.template.backend;
  const execLabel = offline ? "Server not responding" : health ? (tmpl ? health.sandbox.backends[tmpl]?.label
    : health.sandbox.configured === "demo" ? "Demo mode — nothing executes"
    : health.sandbox.docker.state === "building" ? "Preparing Docker isolation…" : "Runs paused: no safe sandbox") : "Checking…";
  const [line1, line2] = appName === BRAND.name ? BRAND.wordmark : [appName, "Research workbench"];
  const aside = useRef<HTMLElement>(null);
  // Opening the menu on a narrow screen moves focus into it; closing it returns focus to the menu button.
  const wasOpen = useRef(false);
  const chosePage = useRef(false);  // set when a link in the open menu is followed
  useTabTrap(aside, open);          // while open on a narrow screen, Tab stays in the menu
  useEffect(() => {
    if (open) {
      chosePage.current = false;
      aside.current?.querySelector<HTMLElement>(".nav-item")?.focus();
    } else if (wasOpen.current) {
      // Closed after choosing a page: continue in the new page's content; otherwise back on the menu button.
      const target = chosePage.current ? "#main" : ".menu-btn";
      requestAnimationFrame(() => document.querySelector<HTMLElement>(target)?.focus());
    }
    wasOpen.current = open;
  }, [open]);

  return (
    <aside id="main-menu" ref={aside} className={`sidebar${open ? " open" : ""}`} aria-label="Main"
      onClick={(e) => { if ((e.target as HTMLElement).closest("a")) { chosePage.current = open; onNavigate(); } }}>
      <Link to="/" className="brand">
        <BrandMark size={34} />
        <span><span className="brand-name">{line1}</span> <span className="brand-sub">{line2}</span><span className="sr-only"> (home)</span></span>
      </Link>

      <Link to="/settings" className="ws-card" title={health ? `Files are stored on this computer. Approved code runs in: ${execLabel}.` : undefined}>
        <span className="ws-icon"><Icon name="folder" size={15} /></span>
        <span className="ws-label"><strong>Local workspace</strong><span>{execLabel}</span></span>
        {(health || offline) && <span className={`ws-dot${offline ? " bad" : tmpl ? "" : " warn"}`} aria-hidden="true" />}
      </Link>

      <div className="nav-label">Research</div>
      <nav className="nav-group" aria-label="Research">
        <NavLink to="/" end className="nav-item"><Icon name="home" size={17} /><span>Home</span></NavLink>
        <NavLink to="/papers" className="nav-item"><Icon name="paper" size={17} /><span>Paper studies</span>{nPaper > 0 && <span className="count">{nPaper}</span>}</NavLink>
        <NavLink to="/datasets" className="nav-item"><Icon name="database" size={17} /><span>Datasets</span>{nData > 0 && <span className="count">{nData}</span>}</NavLink>
        <NavLink to="/runs" className="nav-item"><Icon name="history" size={17} /><span>Run history</span>{(ws?.runs.length ?? 0) > 0 && <span className="count">{ws?.runs.length}</span>}</NavLink>
      </nav>
      <div className="nav-label">Manage</div>
      <nav className="nav-group" aria-label="Manage">
        <NavLink to="/workspace" className="nav-item"><Icon name="folder" size={17} /><span>Workspace overview</span>
          {attention.length > 0 && <span className={`count alert${attBad ? " bad" : ""}`} title={`${attention.length} item${attention.length === 1 ? "" : "s"} need attention`}>{attention.length}</span>}
        </NavLink>
        <NavLink to="/settings" className="nav-item"><Icon name="settings" size={17} /><span>Settings & privacy</span></NavLink>
      </nav>

      <div className="sidebar-spacer" />
      <div className="help-card">
        <Icon name="help" size={17} className="help-icon" />
        <strong>New to research workflows?</strong>
        <p>See how a project goes from upload to a checked, repeatable result.</p>
        <Link to="/how-it-works">Read how it works →</Link>
      </div>
      <Link to="/settings#profile" className="profile">
        <span className={`avatar${name ? "" : " anon"}`} aria-hidden="true">{name ? initials(name) : <Icon name="user" size={15} />}</span>
        <span className="profile-copy">
          <div className="profile-name">{name || "Add your name"}</div>
          <div className="profile-role">Personal workspace</div>
        </span>
      </Link>
    </aside>
  );
}

/* ---------------- Search ---------------- */
interface Hit { group: "Projects" | "Runs" | "Files"; label: string; sub: string; to: string; icon: string }

function searchHits(ws: Workspace | undefined, q: string): Hit[] {
  const terms = q.toLowerCase().split(/\s+/).filter(Boolean);
  if (!ws || !terms.length) return [];
  const clean = (t?: string) => (t ?? "").replace(/^SAMPLE · /, "");
  const hit = (...fields: (string | undefined)[]) => {
    const hay = fields.filter(Boolean).join(" ").toLowerCase();
    return terms.every((t) => hay.includes(t));
  };
  const projects: Hit[] = ws.projects.filter((p) => hit(p.title, p.description)).slice(0, 5).map((p) => ({
    group: "Projects", label: displayTitle(p), sub: `${kindLabel(p.kind)}${p.is_sample ? " · Sample" : ""} · updated ${timeAgo(p.updated_at)}`,
    to: projPath(p.kind, p.id), icon: p.kind === "paper" ? "paper" : "database",
  }));
  const runs: Hit[] = ws.runs.filter((r) => hit(r.title, r.project_title, r.id)).slice(0, 4).map((r) => ({
    group: "Runs", label: r.title, sub: `${clean(r.project_title)} · ${timeAgo(r.created_at)}`, to: `/runs/${r.id}`, icon: "history",
  }));
  const files: Hit[] = ws.files.filter((f) => hit(f.name)).slice(0, 4).map((f) => ({
    group: "Files", label: f.name, sub: `${f.role} · ${clean(f.project_title)}`,
    to: projPath(f.project_kind, f.project_id) + (f.project_kind === "paper" ? "?tab=materials" : ""), icon: "clip",
  }));
  return [...projects, ...runs, ...files];
}

const isTyping = (t: EventTarget | null) => {
  const el = t as HTMLElement | null;
  return !!el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.tagName === "SELECT" || el.isContentEditable);
};

function SearchBox() {
  const { ws } = useWorkspace();
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const nav = useNavigate();
  const hits = useMemo(() => searchHits(ws, q), [ws, q]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.key === "/" && !isTyping(e.target)) || (e.key.toLowerCase() === "k" && (e.metaKey || e.ctrlKey))) {
        e.preventDefault();
        input.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  useEffect(() => setActive(0), [q]);

  const go = (h: Hit) => { nav(h.to); setQ(""); setOpen(false); input.current?.blur(); };
  const onKeyDown = (e: ReactKeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown") { e.preventDefault(); setActive((i) => Math.min(i + 1, hits.length - 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setActive((i) => Math.max(i - 1, 0)); }
    else if (e.key === "Enter" && hits[active]) { e.preventDefault(); go(hits[active]); }
    else if (e.key === "Escape") { setQ(""); input.current?.blur(); }
  };

  let lastGroup = "";
  return (
    <div className="search" role="search">
      <Icon name="search" size={15} />
      <input ref={input} type="search" value={q} placeholder="Search your workspace" aria-label="Search your workspace"
        role="combobox" aria-expanded={open && !!q} aria-controls="search-results" aria-autocomplete="list"
        aria-activedescendant={open && hits[active] ? `search-hit-${active}` : undefined}
        onChange={(e) => { setQ(e.target.value); setOpen(true); }} onFocus={() => setOpen(true)} onBlur={() => setOpen(false)} onKeyDown={onKeyDown} />
      {!q && <kbd aria-hidden="true">/</kbd>}
      {open && q.trim() && (
        <div className="popover" id="search-results" role="listbox" aria-label="Search results">
          {hits.length === 0 ? <div className="pop-empty">No projects, runs or files match “{q.trim()}”.</div> : (
            <div className="pop-group">
              {hits.map((h, i) => {
                const label = h.group !== lastGroup ? <div className="pop-label">{h.group}</div> : null;
                lastGroup = h.group;
                return (
                  <div key={h.group + h.to + i}>
                    {label}
                    <div id={`search-hit-${i}`} role="option" aria-selected={i === active} className={`pop-item${i === active ? " active" : ""}`}
                      onMouseDown={(e) => { e.preventDefault(); go(h); }} onMouseEnter={() => setActive(i)}>
                      <Icon name={h.icon} size={16} />
                      <span className="grow"><div className="t">{h.label}</div><div className="s">{h.sub}</div></span>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

/* ---------------- Attention (notifications) ---------------- */
function AttentionMenu() {
  const { ws } = useWorkspace();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const loc = useLocation();
  const items = ws?.attention ?? [];
  const tone = items.some((a) => a.severity === "error") ? "bad" : items.length ? "warn" : null;

  useEffect(() => setOpen(false), [loc.pathname, loc.search]);
  useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    // Escape closes and puts focus back on the bell button (not on the page body).
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") { setOpen(false); ref.current?.querySelector<HTMLElement>("button")?.focus(); } };
    document.addEventListener("mousedown", onDoc);
    window.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("mousedown", onDoc); window.removeEventListener("keydown", onKey); };
  }, [open]);

  return (
    <div ref={ref} style={{ position: "relative" }}>
      <button className="icon-btn boxed" aria-label={items.length ? `${items.length} item${items.length === 1 ? "" : "s"} need attention` : "Nothing needs attention"}
        aria-expanded={open} aria-haspopup="true" onClick={() => setOpen((o) => !o)}>
        <Icon name="bell" size={16} />
        {tone && <span className={`notif-dot${tone === "warn" ? " warn" : ""}`} />}
      </button>
      {open && (
        <div className="popover" style={{ width: 360 }} role="dialog" aria-label="Needs attention">
          <div className="pop-head"><strong>Needs attention</strong>{items.length > 0 && <span className="badge">{items.length}</span>}</div>
          {items.length === 0 ? (
            <div className="pop-empty"><Icon name="check" size={18} /><div style={{ marginTop: 6 }}>You're all caught up.</div>
              <div className="tiny subtle">Failed runs, discrepancies, blocked guide steps and plans awaiting approval show up here.</div></div>
          ) : (
            <div className="pop-group" style={{ maxHeight: 360, overflow: "auto" }}>
              {items.slice(0, 8).map((a, i) => (
                <Link key={i} to={attentionPath(a)} className="pop-item" style={{ alignItems: "flex-start" }}>
                  <span className={`badge ${a.severity === "error" ? "bad" : a.severity === "warning" ? "warn" : "info"}`} style={{ marginTop: 1, minWidth: 62, justifyContent: "center" }}>
                    {a.severity === "error" ? "Error" : a.severity === "warning" ? "Review" : "To do"}
                  </span>
                  <span className="grow"><div className="t" style={{ whiteSpace: "normal" }}>{a.title}</div><div className="s">{a.project_title.replace(/^SAMPLE · /, "")}</div></span>
                </Link>
              ))}
            </div>
          )}
          <Link to="/workspace?tab=attention" className="pop-foot">Open workspace overview →</Link>
        </div>
      )}
    </div>
  );
}

/* ---------------- Top bar ---------------- */
const TOP: Record<string, string> = {
  "/": "Home", "/papers": "Paper studies", "/datasets": "Datasets", "/runs": "Run history",
  "/workspace": "Overview", "/settings": "Settings & privacy", "/how-it-works": "How it works",
};

export function Topbar({ crumbs, onMenu, menuOpen = false }: { crumbs: Crumb[] | null; onMenu: () => void; menuOpen?: boolean }) {
  const loc = useLocation();
  const appName = useAppName();
  const trail: Crumb[] = [{ label: "Workspace", to: "/workspace" }, ...(crumbs ?? (TOP[loc.pathname] ? [{ label: TOP[loc.pathname] }] : []))];
  return (
    <header className="topbar">
      <button className="icon-btn menu-btn" onClick={onMenu} aria-label="Open menu" aria-expanded={menuOpen} aria-controls="main-menu"><Icon name="menu" size={18} /></button>
      <Link to="/" className="brand-mini" aria-label={`${appName} (home)`}><BrandMark size={28} /><span aria-hidden="true">{appName}</span></Link>
      <nav className="crumbs" aria-label="Breadcrumb">
        {trail.map((c, i) => {
          const last = i === trail.length - 1;
          return (
            <span key={i} className="row" style={{ gap: 0, minWidth: last ? 0 : undefined }}>
              {i > 0 && <span className="sep" aria-hidden="true">/</span>}
              {last || !c.to ? <span className="here" aria-current={last ? "page" : undefined} title={c.label}>{c.label}</span> : <Link to={c.to}>{c.label}</Link>}
            </span>
          );
        })}
      </nav>
      <div className="topbar-right">
        <SearchBox />
        <AttentionMenu />
        <Link to="/how-it-works" className="icon-btn boxed" aria-label="How it works" title="How it works"><Icon name="help" size={16} /></Link>
      </div>
    </header>
  );
}

/* ---------------- Start a project ---------------- */
export function StartModal({ onClose }: { onClose: () => void }) {
  const first = useRef<HTMLAnchorElement>(null);
  const box = useRef<HTMLDivElement>(null);
  useTabTrap(box);
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  useEffect(() => {
    // Focus the first choice once, and give focus back to whatever opened the dialog when it closes.
    const opener = document.activeElement as HTMLElement | null;
    first.current?.focus();
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && closeRef.current();
    window.addEventListener("keydown", onKey);
    return () => { window.removeEventListener("keydown", onKey); opener?.focus?.(); };
  }, []);
  return (
    <>
      <div className="modal-scrim" onClick={onClose} />
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby="start-title" ref={box}>
        <div className="modal-head">
          <div><h2 id="start-title">What would you like to work on?</h2><p>Choose a workflow to create a new research project.</p></div>
          <button className="close-btn" onClick={onClose} aria-label="Close"><Icon name="x" size={15} /></button>
        </div>
        <div className="choice-list">
          <Link ref={first} to="/papers/new" className="choice">
            <span className="offer-icon paper"><Icon name="paperCheck" size={20} /></span>
            <span className="choice-copy"><strong>{OFFERINGS.paper.name}</strong><span>Get a source-linked walkthrough and a step-by-step replication guide.</span></span>
            <Icon name="chevron" size={16} />
          </Link>
          <Link to="/datasets/new" className="choice dataset">
            <span className="offer-icon dataset"><Icon name="database" size={20} /></span>
            <span className="choice-copy"><strong>{OFFERINGS.dataset.name}</strong><span>Profile your data, assess research questions, and plan an analysis.</span></span>
            <Icon name="chevron" size={16} />
          </Link>
        </div>
        <div className="modal-foot"><Icon name="shieldCheck" size={15} />Separate workflows, shared project workspace.</div>
      </div>
    </>
  );
}
