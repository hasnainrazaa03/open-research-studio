import { createContext, useContext, useEffect, useState } from "react";
import { Link, NavLink, Route, Routes, useLocation } from "react-router-dom";
import { BRAND } from "./brand";
import { BrandMark, Icon } from "./components/Icon";
import { HealthContext, useResource } from "./hooks";
import Home from "./pages/Home";
import NewProject from "./pages/NewProject";
import RunPage from "./pages/RunPage";
import SystemPage from "./pages/System";
import Workspace from "./pages/Workspace";
import DatasetProject from "./pages/dataset/DatasetProject";
import PaperProject from "./pages/paper/PaperProject";
import type { Health, Project } from "./types";

interface ProjectsCtx { projects: Project[]; reload: () => void }
const ProjectsContext = createContext<ProjectsCtx>({ projects: [], reload: () => undefined });
export const useProjects = () => useContext(ProjectsContext);

export function useAppName() {
  const h = useContext(HealthContext);
  return h?.app_name ?? BRAND.name;
}

function Sidebar({ projects, health, open, onNavigate }: { projects: Project[]; health?: Health; open: boolean; onNavigate: () => void }) {
  const papers = projects.filter((p) => p.kind === "paper");
  const datasets = projects.filter((p) => p.kind === "dataset");
  const sb = health?.sandbox;
  const tmpl = sb?.template.backend;
  return (
    <nav className={`sidebar${open ? " open" : ""}`} aria-label="Main" onClick={(e) => (e.target as HTMLElement).closest("a") && onNavigate()}>
      <Link to="/" className="brand">
        <BrandMark />
        <span><div className="brand-name">{health?.app_name ?? BRAND.name}</div><div className="brand-sub">Research workbench</div></span>
      </Link>
      <NavLink to="/" end className="nav-link"><Icon name="home" />Home</NavLink>
      <NavLink to="/workspace" className="nav-link"><Icon name="grid" />Workspace</NavLink>

      <div className="nav-section">Start</div>
      <NavLink to="/papers/new" className="nav-link"><span className="dot" style={{ background: "var(--paper)" }} /><span className="label">Understand & reproduce a paper</span></NavLink>
      <NavLink to="/datasets/new" className="nav-link"><span className="dot" style={{ background: "var(--dataset)" }} /><span className="label">Explore a dataset</span></NavLink>

      {papers.length > 0 && <div className="nav-section">Paper projects</div>}
      {papers.slice(0, 8).map((p) => (
        <NavLink key={p.id} to={`/papers/${p.id}`} className="nav-link nav-proj" title={p.title}>
          <Icon name="paper" size={14} /><span className="label">{p.title.replace(/^SAMPLE · /, "")}</span>
          {p.is_sample && <span className="badge sample" style={{ height: 18, fontSize: 10, marginLeft: "auto" }}>Sample</span>}
        </NavLink>
      ))}
      {datasets.length > 0 && <div className="nav-section">Dataset projects</div>}
      {datasets.slice(0, 8).map((p) => (
        <NavLink key={p.id} to={`/datasets/${p.id}`} className="nav-link nav-proj" title={p.title}>
          <Icon name="table" size={14} /><span className="label">{p.title.replace(/^SAMPLE · /, "")}</span>
          {p.is_sample && <span className="badge sample" style={{ height: 18, fontSize: 10, marginLeft: "auto" }}>Sample</span>}
        </NavLink>
      ))}

      <div className="sidebar-foot">
        <NavLink to="/system" className="nav-link" style={{ alignItems: "flex-start" }}>
          <Icon name="shield" />
          <span className="small" style={{ lineHeight: 1.35 }}>
            <div style={{ fontWeight: 600, color: "var(--ink)" }}>System & privacy</div>
            <div className="subtle">{health ? `${health.provider.name === "mock" ? "Offline assistant" : health.provider.model} · ${tmpl ? sb?.backends[tmpl]?.label : "execution disabled"}` : "Checking…"}</div>
          </span>
        </NavLink>
      </div>
    </nav>
  );
}

export default function App() {
  const health = useResource<Health>("/api/health");
  const projects = useResource<Project[]>("/api/projects", () => true, 6000);
  const [menu, setMenu] = useState(false);
  const loc = useLocation();
  useEffect(() => { window.scrollTo(0, 0); }, [loc.pathname]);
  return (
    <HealthContext.Provider value={health.data}>
      <ProjectsContext.Provider value={{ projects: projects.data ?? [], reload: () => void projects.reload() }}>
        <div className="shell">
          {menu && <div className="scrim" onClick={() => setMenu(false)} />}
          <Sidebar projects={projects.data ?? []} health={health.data} open={menu} onNavigate={() => setMenu(false)} />
          <div className="main">
            <div className="topbar">
              <button className="icon-btn" onClick={() => setMenu(true)} aria-label="Open menu"><Icon name="menu" /></button>
              <BrandMark size={24} /><strong>{health.data?.app_name ?? BRAND.name}</strong>
            </div>
            {health.error && (
              <div className="page" style={{ paddingBottom: 0 }}>
                <div className="callout bad"><Icon name="alert" className="ic" /><div><strong>Cannot reach the server.</strong> Start the backend with <code>make dev</code> (or see the README), then reload this page.</div></div>
              </div>
            )}
            <Routes>
              <Route path="/" element={<Home />} />
              <Route path="/workspace" element={<Workspace />} />
              <Route path="/papers/new" element={<NewProject kind="paper" />} />
              <Route path="/papers/:id" element={<PaperProject />} />
              <Route path="/datasets/new" element={<NewProject kind="dataset" />} />
              <Route path="/datasets/:id" element={<DatasetProject />} />
              <Route path="/runs/:id" element={<RunPage />} />
              <Route path="/system" element={<SystemPage />} />
              <Route path="*" element={<div className="page"><h1>Page not found</h1><p className="muted">This page does not exist. <Link to="/">Go home</Link>.</p></div>} />
            </Routes>
          </div>
        </div>
      </ProjectsContext.Provider>
    </HealthContext.Provider>
  );
}
