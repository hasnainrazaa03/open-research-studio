import { useEffect, useState } from "react";
import { Link, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { Icon } from "./components/Icon";
import { Sidebar, Topbar } from "./components/Shell";
import { EmptyState } from "./components/ui";
import { CrumbsContext, WorkspaceContext, type Crumb } from "./context";
import { HealthContext, useResource } from "./hooks";
import Home from "./pages/Home";
import HowItWorks from "./pages/HowItWorks";
import NewProject from "./pages/NewProject";
import ProjectsPage from "./pages/Projects";
import RunPage from "./pages/RunPage";
import ComparePage from "./pages/ComparePage";
import ReportPage from "./pages/ReportPage";
import RunsPage from "./pages/Runs";
import SettingsPage from "./pages/System";
import Workspace from "./pages/Workspace";
import DatasetProject from "./pages/dataset/DatasetProject";
import PaperProject from "./pages/paper/PaperProject";
import type { Health, Workspace as WS } from "./types";

function NotFound() {
  return (
    <div className="page page-narrow">
      <div className="page-head"><div><h1>Page not found</h1></div></div>
      <div className="card"><EmptyState icon="compass" title="Nothing lives at this address" action={<Link to="/" className="btn primary">Go home</Link>}>
        This page does not exist, or the project it belonged to was deleted.</EmptyState></div>
    </div>
  );
}

/** Scrollable tables and panes must be reachable by keyboard: give every overflowing one a tab stop and a name. */
function useScrollableRegions() {
  useEffect(() => {
    let raf = 0;
    const mark = () => {
      raf = 0;
      document.querySelectorAll<HTMLElement>(".table-wrap, .page-pane-text, .logs, .code-view").forEach((el) => {
        const scrolls = el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1;
        if (scrolls && !el.hasAttribute("tabindex")) {
          el.tabIndex = 0;
          el.setAttribute("role", "region");
          const caption = el.closest("section, .card, .stack")?.querySelector("h2, h3")?.textContent?.trim();
          el.setAttribute("aria-label", caption ? `${caption} (scrollable)` : "Scrollable content");
        }
      });
    };
    const schedule = () => { if (!raf) raf = requestAnimationFrame(mark); };
    const mo = new MutationObserver(schedule);
    mo.observe(document.body, { childList: true, subtree: true });
    window.addEventListener("resize", schedule);
    schedule();
    return () => { mo.disconnect(); window.removeEventListener("resize", schedule); if (raf) cancelAnimationFrame(raf); };
  }, []);
}

export default function App() {
  useScrollableRegions();
  const health = useResource<Health>("/api/health", () => false);
  // One workspace summary feeds the sidebar counts, search, attention menu and home page.
  const ws = useResource<WS>("/api/workspace", () => true, 5000);
  const [crumbs, setCrumbs] = useState<Crumb[] | null>(null);
  const [menu, setMenu] = useState(false);
  const loc = useLocation();
  useEffect(() => { window.scrollTo(0, 0); setMenu(false); }, [loc.pathname]);
  useEffect(() => {
    if (!menu) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setMenu(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [menu]);

  return (
    <HealthContext.Provider value={health.data}>
      <WorkspaceContext.Provider value={{ ws: ws.data, projects: ws.data?.projects ?? [], reload: () => void ws.reload() }}>
        <CrumbsContext.Provider value={{ crumbs, set: setCrumbs }}>
          <div className="shell">
            <a className="skip-link" href="#main">Skip to content</a>
            {menu && <div className="scrim" onClick={() => setMenu(false)} />}
            <Sidebar open={menu} onNavigate={() => setMenu(false)} />
            <div className="main">
              <Topbar crumbs={crumbs} onMenu={() => setMenu(true)} />
              {health.error && !health.data && (
                <div className="callout bad server-down" role="alert"><Icon name="alert" className="ic" />
                  <div><strong>Cannot reach the server.</strong> Start the backend with <code>make dev</code> (see the README). This page reconnects automatically.</div>
                </div>
              )}
              <main id="main" tabIndex={-1}>
              <Routes>
                <Route path="/" element={<Home />} />
                <Route path="/papers" element={<ProjectsPage kind="paper" />} />
                <Route path="/datasets" element={<ProjectsPage kind="dataset" />} />
                <Route path="/runs" element={<RunsPage />} />
                <Route path="/workspace" element={<Workspace />} />
                <Route path="/papers/new" element={<NewProject kind="paper" />} />
                <Route path="/papers/:id" element={<PaperProject />} />
                <Route path="/papers/:id/report" element={<ReportPage kind="paper" />} />
                <Route path="/datasets/new" element={<NewProject kind="dataset" />} />
                <Route path="/datasets/:id" element={<DatasetProject />} />
                <Route path="/datasets/:id/report" element={<ReportPage kind="dataset" />} />
                <Route path="/runs/compare" element={<ComparePage />} />
                <Route path="/runs/:id" element={<RunPage />} />
                <Route path="/settings" element={<SettingsPage />} />
                <Route path="/system" element={<Navigate to="/settings" replace />} />
                <Route path="/how-it-works" element={<HowItWorks />} />
                <Route path="*" element={<NotFound />} />
              </Routes>
              </main>
            </div>
          </div>
        </CrumbsContext.Provider>
      </WorkspaceContext.Provider>
    </HealthContext.Provider>
  );
}
