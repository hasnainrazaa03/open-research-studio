import { useEffect, useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { Icon } from "../components/Icon";
import { api } from "../api";
import { Callout, ErrorBox, fmtBytes, Loading } from "../components/ui";
import { displayTitle, initials, projPath, setDisplayName, useAppName, useDisplayName } from "../context";
import { useAsyncAction, useDocumentTitle, useHealth, useResource } from "../hooks";
import type { AuthStatus, Health, IsolationCheck, StorageUse } from "../types";

const USED_FOR = { system: "profiling and PDF text", template: "analyses and reproductions", uploaded: "authors' code" };

/** Show "make worker-image" (and similar commands) in a reason as code. */
function withCommands(text: string) {
  return text.split(/(make worker-image|ORS_DOCKER_IMAGE|ORS_SANDBOX=auto)/).map((part, i) => (i % 2 ? <code key={i}>{part}</code> : part));
}

function limitsText(l: IsolationCheck["results"][number]["limits"]) {
  const parts: string[] = [];
  if (l.memory_bytes && l.memory_bytes !== "max") parts.push(`${Math.round(Number(l.memory_bytes) / 2 ** 20).toLocaleString()} MB memory`);
  if (l.processes && l.processes !== "max") parts.push(`at most ${l.processes} processes`);
  if (l.cpu && !l.cpu.startsWith("max")) { const [q, per] = l.cpu.split(" ").map(Number); if (q && per) parts.push(`${+(q / per).toFixed(2)} CPU`); }
  return parts.length ? `Limits seen from inside: ${parts.join(" · ")}.` : "Time, CPU and memory limits are enforced by the app from outside the sandbox.";
}

function CodeExecution({ initial }: { initial: Health["sandbox"] }) {
  const [sb, setSb] = useState(initial);
  const [check, setCheck] = useState<IsolationCheck>();
  const { busy, error, run } = useAsyncAction();
  useEffect(() => setSb(initial), [initial]);
  const label = (n: string | null) => (n ? sb.backends[n]?.label : "Not executed");
  const docker = sb.docker;
  const active = sb.template.backend;
  const strength = active === "docker" ? "Strongest isolation" : active === "macos" ? "Isolated" : null;
  const runCheck = () => {
    if (busy) return; // stays focusable while busy (a disabled button would drop keyboard focus)
    setCheck(undefined);
    void run(async () => {
      const r = await api.post<IsolationCheck>("/api/sandbox/check");
      setSb(r.status);
      setCheck(r);
    });
  };
  const uploadedWhy = sb.uploaded.backend ? sb.uploaded.reason
    : docker.available ? sb.uploaded.reason.replace(/^Code supplied with the paper is only executed inside a Docker container\. /, "").replace(/ Nothing was executed\.$/, "")
    : "Only in a Docker container, which is not available here (see above).";
  return (
    <section className="card card-pad stack" aria-labelledby="exec-title">
      <div className="row wrap"><Icon name="shield" /><h3 id="exec-title">Code execution</h3>
        <button className="btn sm" style={{ marginLeft: "auto" }} onClick={runCheck} aria-disabled={busy} aria-describedby="check-help">
          <Icon name="refresh" size={14} />{busy ? "Checking…" : "Check isolation"}</button></div>
      <p className="muted" style={{ margin: 0 }}>
        {active ? <>Runs execute in the <strong>{label(active)}</strong>.{strength ? <>{" "}<span className="badge ok">{strength}</span></>
          : !sb.backends[active]?.network_blocked ? <>{" "}<span className="badge warn">Network not blocked</span></> : null}</>
          : <>Analyses and reproductions are not run (<code>ORS_SANDBOX={sb.configured}</code>): their plans and code are shown only. Profiling and PDF text use the <strong>{label(sb.system.backend)}</strong>.</>}
        {sb.uploaded.backend ? <> Code uploaded with a paper can run too.</> : <> Code uploaded with a paper is not run.</>}
      </p>
      {!docker.available && (
        <Callout tone={active === "process" ? "warn" : "info"} title={docker.state === "building" ? "Preparing Docker isolation" : docker.state === "not_installed" ? "Docker is not installed" : "Docker isolation is off"}>
          {withCommands(docker.reason)}{docker.state !== "building" && <> Until then, {active ? <>analyses use the {label(active)}, and </> : null}code uploaded with papers is shown but not run.</>}
        </Callout>
      )}
      <div className="table-wrap" style={{ boxShadow: "none" }}><table className="table" aria-label="Where each kind of code runs">
        <thead><tr><th>Code</th><th>Runs in</th></tr></thead>
        <tbody>
          {([["Data profiling & PDF text extraction", sb.system.backend, sb.system.reason || "Parsing of untrusted files never happens inside the web server."],
            ["Analyses & reproductions (generated from templates)", sb.template.backend, sb.template.reason || "Code you approved, generated from vetted templates."],
            ["Code uploaded with a paper", sb.uploaded.backend, uploadedWhy]] as const).map(([what, where, why]) => (
            <tr key={what}><td>{what}<div className="small muted">{withCommands(why)}</div></td><td style={{ verticalAlign: "top" }}>{label(where)}</td></tr>
          ))}
        </tbody>
      </table></div>
      <div className="stack tight">
        {Object.values(sb.backends).map((b) => (
          <div key={b.name} className="row top" style={{ gap: 12 }}>
            <span className={`badge ${b.available ? "ok" : ""}`} style={{ minWidth: 96, justifyContent: "center" }}>{b.available ? "Available" : "Unavailable"}</span>
            <div><strong>{b.label}</strong><div className="small muted">{b.description}</div>
              {b.name === "docker" && docker.available && <div className="small subtle">Image <span className="mono">{docker.image}</span>{docker.python ? ` · Python ${docker.python}` : ""}{docker.created ? ` · built ${docker.created.slice(0, 10)}` : ""}{docker.custom_image ? " · set by ORS_DOCKER_IMAGE (library versions not checked)" : " · same library versions as the app"}</div>}
              {!b.available && b.reason && b.name !== "docker" && <div className="small subtle">{withCommands(b.reason)}</div>}</div>
          </div>
        ))}
      </div>
      <p id="check-help" className="small subtle" style={{ margin: 0 }}>
        <strong>Check isolation</strong> runs a small test inside each sandbox in use and reports what code there could actually do. It changes nothing; its network test only tries a reserved address that no real server uses.
      </p>
      <div role="status" aria-live="polite" className="sr-only">{busy ? "Checking isolation…" : error ? "The isolation check could not run." : check ? `Isolation checked: ${check.results.every((r) => r.ok && r.checks.every((c) => c.blocked)) ? "everything was blocked" : "some things were not blocked"}.` : ""}</div>
      {error && <ErrorBox error={error} title="The check could not run" />}
      {check && check.results.map((r) => (
        <div key={r.backend} className="stack tight">
          <div><h4 style={{ margin: 0 }}>Inside the {r.label}</h4>
            <span className="small muted">Used for {r.used_for.map((u) => USED_FOR[u]).join(", ")}. Checked at {new Date(check.checked_at).toLocaleTimeString()}.</span></div>
          {r.ok ? <>
            <div className="table-wrap" style={{ boxShadow: "none" }}><table className="table" aria-label={`What code inside the ${r.label} could do`}>
              <thead><tr><th>Could code running here…</th><th>Result</th></tr></thead>
              <tbody>{r.checks.map((c) => (
                <tr key={c.key}><td>{c.label}<div className="small muted">{c.detail.charAt(0).toUpperCase() + c.detail.slice(1)}.</div></td>
                  <td className="nowrap" style={{ verticalAlign: "top" }}><span className={`badge ${c.blocked ? "ok" : "warn"}`}><Icon name={c.blocked ? "check" : "alert"} size={12} />{c.blocked ? "No" : "Yes"}</span></td></tr>
              ))}</tbody>
            </table></div>
            <span className="small subtle">{limitsText(r.limits)}</span>
          </> : <Callout tone="bad" title="The test did not run">{r.error?.message} {r.error?.hint}</Callout>}
        </div>
      ))}
    </section>
  );
}

const PASSWORD_FROM = {
  env: "set by ORS_PASSWORD",
  file: "read from the file named by ORS_PASSWORD_FILE",
  generated: "generated when the server first started, and stored in the data folder's .access-password file (set ORS_PASSWORD to choose your own)",
};

function AccessCard() {
  const st = useResource<AuthStatus>("/api/auth/status");
  const { busy, error, run } = useAsyncAction();
  const s = st.data;
  if (!s) return null;
  const signOut = () => void run(async () => { await api.post("/api/auth/logout"); window.location.assign("/login"); });
  return (
    <section className="card card-pad stack" aria-labelledby="access-title">
      <div className="row wrap"><Icon name="shieldCheck" /><h3 id="access-title">Who can use this app</h3>
        <span className="badge ok">{s.mode === "local" ? "This computer only" : s.mode === "password" ? "Password protected" : "Signed in through a proxy"}</span></div>
      {s.mode === "local" && <p className="muted" style={{ margin: 0 }}>No password is needed: the app answers only requests made on this computer, at <code>localhost</code> or <code>127.0.0.1</code>. To open it from other machines, give it a password (<code>ORS_PASSWORD</code>) or put it behind a proxy that signs people in (README → Access protection).</p>}
      {s.mode === "password" && <>
        <p className="muted" style={{ margin: 0 }}>Everyone who opens the app signs in with this installation's password, {PASSWORD_FROM[s.password_source ?? "env"]}. This browser stays signed in for up to {s.session_days} days; changing the password signs everyone out.</p>
        <div className="row"><button className="btn sm" onClick={signOut} aria-disabled={busy}><Icon name="lock" size={14} />{busy ? "Signing out…" : "Sign out"}</button></div>
      </>}
      {s.mode === "proxy" && <p className="muted" style={{ margin: 0 }}>The proxy in front of this app signed you in{s.user ? <> as <strong>{s.user}</strong></> : null}. Signing out happens there.</p>}
      {error && <ErrorBox error={error} title="Could not sign out" />}
      <p className="small subtle" style={{ margin: 0 }}>Whatever the setting, changes requested by pages on other websites are refused, so a site you visit cannot create, change or delete anything here through your browser.</p>
    </section>
  );
}

function modelLimits(l: NonNullable<Health["provider"]["limits"]>) {
  const parts = [l.per_minute > 0 && `${l.per_minute.toLocaleString()} calls a minute`,
    l.per_person_minute > 0 && `${l.per_person_minute.toLocaleString()} a minute per person`,
    l.per_day > 0 && `${l.per_day.toLocaleString()} a day`].filter(Boolean);
  return parts.length ? `At most ${parts.join(", ")}. Beyond that the offline assistant answers, and says why.` : "No limits are set (ORS_LLM_MAX_PER_* are 0).";
}

function StorageCard() {
  const st = useResource<StorageUse>("/api/storage");
  const [all, setAll] = useState(false);
  const s = st.data;
  if (st.error) return <ErrorBox error={st.error} title="Storage use could not be read" />;
  if (!s) return null;
  const inContainer = s.location.startsWith("the app's data volume");
  const shown = all ? s.projects : s.projects.slice(0, 5);
  const b = s.backups;
  const backupCmd = inContainer ? "docker compose exec -u ors app python -m app.backup create" : "make backup";
  return (
    <section className="card card-pad stack" aria-labelledby="storage-title">
      <div className="row wrap"><Icon name="folder" /><h3 id="storage-title">Storage and backups</h3><span className="badge">{fmtBytes(s.total_bytes)} used</span></div>
      {s.low_disk && <Callout tone="warn" title="The disk is almost full">Only {fmtBytes(s.disk.free_bytes ?? 0)} is free where the app keeps its data. Uploads and runs may fail: delete projects you no longer need, or move old backups elsewhere.</Callout>}
      <dl className="kv">
        <dt>Location</dt><dd className="mono">{s.location}</dd>
        <dt>Used by the app</dt><dd>{fmtBytes(s.projects_bytes)} in projects · {fmtBytes(s.database_bytes)} database · {fmtBytes(b.bytes)} backups{s.jobs_bytes ? ` · ${fmtBytes(s.jobs_bytes)} runs in progress` : ""}</dd>
        {s.disk.free_bytes != null && s.disk.total_bytes != null && <><dt>Free on this disk</dt><dd>{fmtBytes(s.disk.free_bytes)} of {fmtBytes(s.disk.total_bytes)}</dd></>}
      </dl>
      {s.projects.length > 0 && <div className="table-wrap" style={{ boxShadow: "none" }}><table className="table" aria-label="Disk use by project, largest first">
        <thead><tr><th>Project</th><th className="num wide-only">Uploaded files</th><th className="num wide-only">Run outputs</th><th className="num">Total</th></tr></thead>
        <tbody>{shown.map((p) => (
          <tr key={p.id}><td>{p.title ? <Link to={projPath(p.kind ?? undefined, p.id)}>{displayTitle({ title: p.title, is_sample: p.is_sample })}</Link> : <span className="muted">Leftover folder {p.id} (no project)</span>}</td>
            <td className="num nowrap wide-only">{fmtBytes(p.files_bytes)}</td><td className="num nowrap wide-only">{fmtBytes(p.runs_bytes)}</td><td className="num nowrap"><strong>{fmtBytes(p.total_bytes)}</strong></td></tr>
        ))}</tbody>
      </table></div>}
      {s.projects.length > 5 && <div><button className="btn sm ghost" onClick={() => setAll(!all)} aria-expanded={all}>{all ? "Show the largest 5" : `Show all ${s.projects.length} projects`}</button></div>}
      <p className="small muted" style={{ margin: 0 }}>
        {b.archives ? <>{b.archives} backup{b.archives === 1 ? "" : "s"} here ({fmtBytes(b.archives_bytes)}), the newest <span className="mono">{b.newest_archive}</span>. </> : <>No backups yet. </>}
        {b.automatic ? <>{b.automatic} automatic cop{b.automatic === 1 ? "y" : "ies"} of the database made before upgrades ({fmtBytes(b.automatic_bytes)}). </> : null}
        {b.incomplete ? <>{b.incomplete} incomplete backup file{b.incomplete === 1 ? "" : "s"} ({fmtBytes(b.incomplete_bytes)}, ending in .partial) from a backup that stopped: safe to delete. </> : null}
        Make a backup with <code>{backupCmd}</code>, and keep a copy off this {inContainer ? "server" : "computer"}: a backup on the same disk does not survive the disk. README → Logs, health and backups explains restoring.
      </p>
    </section>
  );
}

function ProfileCard() {
  const name = useDisplayName();
  const [draft, setDraft] = useState(name);
  const [saved, setSaved] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const loc = useLocation();
  useEffect(() => setDraft(name), [name]);
  useEffect(() => {
    if (loc.hash === "#profile") { input.current?.focus(); input.current?.scrollIntoView({ block: "center" }); }
  }, [loc.hash]);
  const dirty = draft.trim() !== name;
  return (
    <section className="card card-pad stack" id="profile" aria-labelledby="profile-title">
      <div className="row"><Icon name="user" /><h3 id="profile-title">Your profile</h3></div>
      <div className="row top" style={{ gap: 16 }}>
        <span className={`avatar${draft.trim() ? "" : " anon"}`} style={{ width: 44, height: 44, fontSize: 14 }} aria-hidden="true">{draft.trim() ? initials(draft) : <Icon name="user" size={18} />}</span>
        <form className="grow stack tight" onSubmit={(e) => { e.preventDefault(); setDisplayName(draft); setSaved(true); }}>
          <label className="label" htmlFor="display-name">Display name</label>
          <div className="row">
            <input id="display-name" ref={input} className="input" style={{ maxWidth: 320 }} value={draft} maxLength={60} autoComplete="name"
              placeholder="e.g. Alex Kim" onChange={(e) => { setDraft(e.target.value); setSaved(false); }} />
            <button className="btn primary" type="submit" disabled={!dirty}>Save</button>
            {saved && !dirty && <span className="small" style={{ color: "var(--ok)" }} role="status"><Icon name="check" size={14} /> Saved</span>}
          </div>
          <span className="small subtle">Used for the greeting and the sidebar. It is kept in this browser only: there are no accounts, and it is never sent to the server or a language model.</span>
        </form>
      </div>
    </section>
  );
}

export default function SettingsPage() {
  useDocumentTitle("Settings & privacy", useAppName());
  const h = useHealth();
  if (!h) return <div className="page"><Loading /></div>;
  return (
    <div className="page page-narrow">
      <div className="page-head">
        <div>
          <div className="eyebrow"><Icon name="settings" size={14} />Manage</div>
          <h1>Settings & privacy</h1>
          <p className="lead">Your local profile, and how this installation handles your files, language-model calls and code execution.</p>
        </div>
      </div>
      <div className="stack loose">
        <ProfileCard />
        <AccessCard />
        <section className="card card-pad stack">
          <div className="row"><Icon name="lock" /><h3>Your files</h3></div>
          <p className="muted" style={{ margin: 0 }}>{h.storage.note}</p>
          <dl className="kv"><dt>Location</dt><dd className="mono">{h.storage.location}</dd><dt>Upload limit</dt><dd>{h.limits.max_upload_mb} MB per file</dd>
            <dt>Data limits</dt><dd>{h.limits.max_rows.toLocaleString()} rows · {h.limits.max_columns} columns · {h.limits.max_pdf_pages} PDF pages</dd>
            <dt>Deleting</dt><dd>Deleting a project removes its files, plans, runs and outputs from disk. Use the Delete button on the project page or in the workspace overview.</dd></dl>
        </section>
        <section className="card card-pad stack">
          <div className="row"><Icon name="spark" /><h3>Language model</h3><span className={`badge ${h.provider.ready ? "ok" : "warn"}`}>{h.provider.ready ? "Ready" : "Not ready"}</span></div>
          <dl className="kv"><dt>Provider</dt><dd>{h.provider.name === "mock" ? "Offline assistant (no model)" : h.provider.name}</dd><dt>Model</dt><dd className="mono">{h.provider.model}</dd>
            <dt>Data sent</dt><dd>{h.provider.data_sent}</dd>
            {h.provider.limits && <><dt>Limits</dt><dd>{modelLimits(h.provider.limits)}</dd></>}</dl>
          {h.provider.note && <Callout tone={h.provider.ready ? "neutral" : "warn"}>{h.provider.note}</Callout>}
          <p className="small subtle" style={{ margin: 0 }}>Model output never decides what code runs: executed code always comes from reviewed templates, and every quote a model cites is checked against the PDF text.</p>
        </section>
        <StorageCard />
        <CodeExecution initial={h.sandbox} />
      </div>
    </div>
  );
}
