import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { OFFERINGS } from "../brand";
import { BrandGlyph, Icon } from "../components/Icon";
import { ProjectRow } from "../components/ProjectRow";
import { StartModal } from "../components/Shell";
import { ErrorBox, Spinner, timeAgo } from "../components/ui";
import { projPath, useAppName, useDisplayName, useWorkspace } from "../context";
import { useAsyncAction, useDocumentTitle, useHealth } from "../hooks";
import type { Kind, Workspace } from "../types";

const DAY = 86_400_000;
const startOfDay = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();

function greeting(now: Date) {
  const h = now.getHours();
  return h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
}

/** Runs per day over the last 14 days, from the real run history. */
function ActivityPanel({ ws }: { ws: Workspace | undefined }) {
  const [hover, setHover] = useState<number | null>(null);
  const days = 14;
  const today = startOfDay(new Date());
  const counts = useMemo(() => {
    const c = new Array<number>(days).fill(0);
    for (const r of ws?.runs ?? []) {
      const diff = Math.round((today - startOfDay(new Date(r.created_at))) / DAY);
      if (diff >= 0 && diff < days) c[days - 1 - diff] += 1;
    }
    return c;
  }, [ws, today]);
  const last7 = counts.slice(7).reduce((a, b) => a + b, 0);
  const prev7 = counts.slice(0, 7).reduce((a, b) => a + b, 0);
  const max = Math.max(...counts, 1);
  const dayLabel = (i: number) => new Date(today - (days - 1 - i) * DAY).toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
  const delta = last7 - prev7;
  const total = ws?.runs.length ?? 0;

  return (
    <section className="panel stat-panel" aria-labelledby="activity-title">
      <div className="stat-title-row"><span className="stat-title" id="activity-title">Workspace activity</span><span className="stat-period">Last 7 days</span></div>
      <div className="stat-numbers">
        <span className="stat-big">{ws ? last7 : "—"}</span>
        {ws && delta !== 0 && last7 + prev7 > 0 && <span className={`stat-change${delta < 0 ? " down" : ""}`}>{delta > 0 ? "+" : "−"}{Math.abs(delta)} vs prior week</span>}
      </div>
      <div className="stat-caption" aria-live="polite">
        {hover !== null ? `${dayLabel(hover)} · ${counts[hover]} run${counts[hover] === 1 ? "" : "s"}`
          : total ? `run${last7 === 1 ? "" : "s"} · analysis and reproduction` : "No runs yet. Approve a plan to start one."}
      </div>
      <div className="mini-bars" role="img" aria-label={`Runs per day over the last 14 days: ${counts.join(", ")}. ${last7} in the last 7 days.`}
        onMouseLeave={() => setHover(null)}>
        {counts.map((c, i) => (
          <span key={i} className={`bar${i >= 7 ? " recent" : ""}${c === 0 ? " zero" : ""}`} onMouseEnter={() => setHover(i)} aria-hidden="true">
            <span style={{ height: `${c ? Math.max(14, (c / max) * 100) : 7}%` }} />
          </span>
        ))}
      </div>
      <div className="mini-axis" aria-hidden="true"><span>2 weeks ago</span><span>Today</span></div>
    </section>
  );
}

interface ActivityEvent { at: string; title: string; detail: string; project: string; to: string; icon: string; tone: Kind | "bad" }

const VERDICT_WORDS: Record<string, string> = {
  matched: "Reproduction matched", partial: "Reproduction partly matched", not_matched: "Reproduction did not match", could_not_check: "Reproduction could not be checked",
};

function activityEvents(ws: Workspace | undefined): ActivityEvent[] {
  if (!ws) return [];
  const clean = (t?: string) => (t ?? "").replace(/^SAMPLE · /, "");
  const ev: ActivityEvent[] = [];
  for (const r of ws.runs) {
    const failed = r.status === "failed" || r.verdict === "not_matched";
    const title = r.status === "succeeded" ? (r.verdict ? VERDICT_WORDS[r.verdict] : "Analysis completed")
      : r.status === "failed" ? "Run failed" : r.status === "not_executed" ? "Run not executed" : "Run in progress";
    ev.push({ at: r.finished_at ?? r.created_at, title, detail: r.title, project: clean(r.project_title), to: `/runs/${r.id}`,
      icon: failed ? "alert" : r.status === "succeeded" ? "check" : "play", tone: failed ? "bad" : r.project_kind ?? "dataset" });
  }
  for (const p of ws.plans) {
    if (p.status === "superseded") continue;
    ev.push({ at: p.approved_at ?? p.created_at, title: p.status === "approved" ? "Plan approved" : "Plan drafted for review", detail: p.title,
      project: clean(p.project_title), to: `${projPath(p.project_kind, p.project_id)}?plan=${p.id}`, icon: "list", tone: p.project_kind });
  }
  // Files uploaded together (same project, same minute) become one event.
  const groups = new Map<string, typeof ws.files>();
  for (const f of ws.files) {
    const k = `${f.project_id}|${f.created_at.slice(0, 16)}`;
    groups.set(k, [...(groups.get(k) ?? []), f]);
  }
  for (const fs of groups.values()) {
    const f = fs[0];
    ev.push({ at: f.created_at, title: fs.length > 1 ? `${fs.length} files uploaded` : "File uploaded", detail: fs.length > 1 ? fs.map((x) => x.name).join(", ") : f.name,
      project: clean(f.project_title), to: projPath(f.project_kind, f.project_id) + (f.project_kind === "paper" ? "?tab=materials" : ""), icon: "upload", tone: f.project_kind ?? "dataset" });
  }
  return ev.sort((a, b) => b.at.localeCompare(a.at)).slice(0, 4);
}

function LatestActivity({ ws }: { ws: Workspace | undefined }) {
  const events = activityEvents(ws);
  return (
    <section className="panel activity-card" aria-labelledby="latest-title">
      <h3 className="activity-title" id="latest-title">Latest activity</h3>
      {events.length === 0 ? <div className="small subtle">Uploads, plans and runs will show up here.</div> : events.map((e, i) => (
        <Link key={i} to={e.to} className="activity-item">
          <span className={`activity-bullet ${e.tone}`}><Icon name={e.icon} size={13} stroke={2} /></span>
          <span className="activity-copy">
            <strong>{e.title}</strong> · {e.detail}
            <span className="activity-time" style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{timeAgo(e.at)} · {e.project}</span>
          </span>
        </Link>
      ))}
    </section>
  );
}

export default function Home() {
  const appName = useAppName();
  useDocumentTitle(undefined, appName);
  const { ws, projects, reload } = useWorkspace();
  const health = useHealth();
  const name = useDisplayName();
  const [starting, setStarting] = useState(false);
  const restore = useAsyncAction();
  const now = new Date();
  const samplePaper = projects.find((p) => p.is_sample && p.kind === "paper");
  const sampleData = projects.find((p) => p.is_sample && p.kind === "dataset" && !p.state?.extension_of);
  const tmpl = health?.sandbox.template.backend;

  return (
    <div className="page">
      <section className="welcome-row">
        <div>
          <div className="eyebrow">Your research workspace</div>
          <h1>{greeting(now)}{name ? `, ${name.split(" ")[0]}` : ""}</h1>
          <p className="welcome-copy">Pick up where you left off, or start exploring a new question.</p>
        </div>
        <div className="date-chip"><Icon name="calendar" size={15} /><span>{now.toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" })}</span></div>
      </section>

      <section className="hero">
        <div className="hero-content">
          <div className="hero-kicker">A clearer path from question to evidence</div>
          <h2>Research starts with a question.</h2>
          <p>Understand how studies were made, explore your data, and keep every step visible and repeatable.</p>
          <button className="btn white lg" onClick={() => setStarting(true)}>Start a project<Icon name="arrow" size={15} stroke={2} /></button>
          <span className="hero-note">Two ways to get started</span>
        </div>
        <div className="hero-visual" aria-hidden="true">
          <div className="orbit three" /><div className="orbit two" /><div className="orbit" />
          <div className="orbit-core"><BrandGlyph size={27} /></div>
          <div className="orbit-node node-one"><Icon name="paper" size={16} /></div>
          <div className="orbit-node node-two"><Icon name="database" size={16} /></div>
          <div className="orbit-node node-three"><Icon name="trend" size={16} /></div>
        </div>
      </section>

      <section aria-labelledby="offer-title" className="section">
        <div className="section-heading">
          <div><h2 id="offer-title">Choose your starting point</h2><p>Two focused workflows, one connected workspace.</p></div>
          <Link to="/how-it-works" className="text-link">How it works<span aria-hidden="true">→</span></Link>
        </div>
        <div className="offer-grid">
          <article className="offer-card paper">
            <div className="offer-top">
              <span className="offer-icon paper"><Icon name="paperCheck" size={20} /></span>
              <Link to="/papers/new" className="offer-arrow" aria-label="Start a paper project"><Icon name="arrow" size={16} /></Link>
            </div>
            <h3>{OFFERINGS.paper.name}</h3>
            <p>See how a study was conducted, get a source-linked walkthrough, and follow a practical guide to reproduce one of its results.</p>
            <div className="offer-meta">
              <span className="pill"><Icon name="lines" size={13} />Research walkthrough</span>
              <span className="pill"><Icon name="list" size={13} />Replication guide</span>
              <span className="pill"><Icon name="scale" size={13} />Reported vs reproduced</span>
            </div>
            <div className="offer-actions">
              <Link to="/papers/new" className="offer-action">Start with a paper<Icon name="arrow" size={14} stroke={2} /></Link>
              {samplePaper && <Link to={projPath("paper", samplePaper.id)} className="offer-secondary">or open the sample paper</Link>}
            </div>
          </article>
          <article className="offer-card dataset">
            <div className="offer-top">
              <span className="offer-icon dataset"><Icon name="database" size={20} /></span>
              <Link to="/datasets/new" className="offer-arrow" aria-label="Start a dataset project"><Icon name="arrow" size={16} /></Link>
            </div>
            <h3>{OFFERINGS.dataset.name}</h3>
            <p>Understand what your data contains, spot quality issues, and find research questions and methods that fit what you have.</p>
            <div className="offer-meta">
              <span className="pill"><Icon name="trend" size={13} />Data profile</span>
              <span className="pill"><Icon name="explore" size={13} />Question check</span>
              <span className="pill"><Icon name="layers" size={13} />Seven analysis methods</span>
            </div>
            <div className="offer-actions">
              <Link to="/datasets/new" className="offer-action">Explore your data<Icon name="arrow" size={14} stroke={2} /></Link>
              {sampleData && <Link to={projPath("dataset", sampleData.id)} className="offer-secondary">or open the sample dataset</Link>}
            </div>
          </article>
        </div>
      </section>

      <div className="lower-grid">
        <section className="panel recent-panel" aria-labelledby="recent-title">
          <div className="panel-head">
            <div><h2 id="recent-title">Recent projects</h2><p>Your latest research, all in one place.</p></div>
            {projects.length > 0 && <Link to="/workspace" className="text-link">View all<span aria-hidden="true">→</span></Link>}
          </div>
          {!ws ? <div className="project-list"><div className="loading-block" style={{ padding: 32 }}><Spinner />Loading projects…</div></div>
            : projects.length ? (
              <>
                <div className="project-list">{projects.slice(0, 5).map((p) => <ProjectRow key={p.id} p={p} />)}</div>
                {projects.length < 4 && (
                  <div className="panel-foot">
                    <span className="small subtle">Start something new:</span>
                    <Link to="/papers/new" className="pill"><span className="kind-dot" style={{ background: "var(--paper)" }} />New paper study</Link>
                    <Link to="/datasets/new" className="pill"><span className="kind-dot" style={{ background: "var(--dataset-bright)" }} />New dataset project</Link>
                  </div>
                )}
              </>
            ) : (
              <div className="empty" style={{ padding: "32px 20px" }}>
                <div className="empty-ic"><Icon name="folder" size={22} /></div>
                <h3>No projects yet</h3>
                <p>Start one above, or restore the two sample projects to see a complete example of each workflow.</p>
                <button className="btn" disabled={restore.busy} onClick={() => restore.run(async () => { await api.post("/api/samples"); reload(); })}>
                  {restore.busy && <Spinner />}Restore sample projects
                </button>
                <div style={{ marginTop: 12 }}><ErrorBox error={restore.error} /></div>
              </div>
            )}
        </section>
        <div className="side-stack">
          <ActivityPanel ws={ws} />
          <LatestActivity ws={ws} />
        </div>
      </div>

      <div className="privacy-note">
        <Icon name="lock" size={15} />
        <span>Your files stay on this computer and are never used to train models. {tmpl ? `Approved code runs in the ${health?.sandbox.backends[tmpl]?.label ?? "sandbox"} with no network access.` : "Code execution is off; runs are labeled as demos."} <Link to="/settings" className="subtle">Settings & privacy</Link></span>
      </div>

      {starting && <StartModal onClose={() => setStarting(false)} />}
    </div>
  );
}
