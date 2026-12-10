import { Link, useParams } from "react-router-dom";
import { useAppName, useCrumbs } from "../../context";
import { Icon } from "../../components/Icon";
import { Loading, LoadError } from "../../components/ui";
import { useDocumentTitle, useResource } from "../../hooks";

interface RunFacts {
  id: string; status: string; created_at: string; plan_version: number | null; executed: boolean;
  sandbox: string | null; program: string | null;
}
interface Item {
  target_id: string; label: string; title: string; verdict: string | null; in_progress: boolean;
  run: RunFacts | null; authors_run: RunFacts | null; estimates: unknown[];
  robustness: { entries: unknown[]; results: { run_status: string | null }[] } | null;
  checked: string[]; not_checked: string[];
}
interface ReproRecord {
  title: string; is_sample: boolean; generated_at: string; app: string; ready: boolean; message?: string; processing?: boolean;
  items?: Item[]; checked?: string[]; not_checked?: string[];
  counts?: { display_items: number; rebuilt: number; executed: number; matched: number; not_attempted: number };
  tables_programs: { columns: string[]; rows: (string | number | null)[][] };
  codecheck_manifest: { file: string; comment: string }[];
}

const VERDICT: { [k: string]: [string, string] } = {
  matched: ["Matched", "ok"], partial: ["Partly matched", "warn"], not_matched: ["Did not match", "bad"],
  could_not_check: ["Could not be checked", ""],
};
const utc = (iso: string) => `${iso.slice(0, 10)} ${iso.slice(11, 16)} UTC`;
const HINT = <p className="tiny subtle scroll-hint">Scroll the table sideways to see every column.</p>;

/** A bundle path that wraps only after its slashes. */
function Path({ p }: { p: string }) {
  const parts = p.split("/");
  return <>{parts.map((x, k) => <span key={k}>{x}{k < parts.length - 1 && <>/<wbr /></>}</span>)}</>;
}

function state(i: Item): [string, string] {
  if (i.run?.status === "failed" && i.verdict === "could_not_check") return ["Run failed", "bad"];
  if (i.verdict) return VERDICT[i.verdict] ?? [i.verdict, ""];
  if (i.in_progress) return ["In progress", ""];
  if (i.authors_run?.status === "failed") return ["Authors' code failed", "bad"];
  if (i.authors_run) return ["Authors' code run, not compared", ""];
  return ["Not attempted", ""];
}

function Downloads({ id, files }: { id: string; files: [string, string][] }) {
  return (
    <div className="row wrap repro-dl">
      {files.map(([name, label]) => (
        <a key={name} className="btn sm" href={`/api/papers/${id}/reproducibility/${name}`}>
          <Icon name="download" size={14} />{label}
        </a>))}
    </div>);
}

function Checked({ checked, notChecked }: { checked: string[]; notChecked: string[] }) {
  return (
    <div className="repro-checks">
      <div>
        <h3 className="rep-h3">What was checked</h3>
        {checked.length ? <ul className="repro-list ok">{checked.map((c, k) => <li key={k}><Icon name="check" size={14} className="ic" /><span>{c}</span></li>)}</ul>
          : <p className="small muted">Nothing yet: no run of a display item has finished.</p>}
      </div>
      <div>
        <h3 className="rep-h3">What was not checked</h3>
        <ul className="repro-list no">{notChecked.map((c, k) => <li key={k}><Icon name="alert" size={14} className="ic" /><span>{c}</span></li>)}</ul>
      </div>
    </div>);
}

export default function Reproducibility() {
  const { id = "" } = useParams();
  // While the paper is still being processed, check again until it is done.
  const res = useResource<ReproRecord>(`/api/papers/${id}/reproducibility`,
    (d) => (!d.ready && !!d.processing) || !!d.items?.some((i) => i.in_progress), 3000);
  const r = res.data;
  useDocumentTitle(r ? `Reproducibility exports · ${r.title}` : "Reproducibility exports", useAppName());
  useCrumbs([{ label: "Paper studies", to: "/papers" }, ...(r ? [{ label: r.title, to: `/papers/${id}` }] : []),
    { label: "Reproducibility exports" }]);
  if (res.error) return <div className="page"><LoadError error={res.error} onRetry={res.reload} back={{ to: "/papers", label: "Back to paper studies" }} /></div>;
  if (!r) return <div className="page"><Loading label="Collecting the run records…" /></div>;
  const items = r.items ?? [];
  const logs = items.filter((i) => i.robustness);
  return (
    <div className="page report-page paper-ctx">
      <div className="row between wrap report-actions">
        <Link to={`/papers/${id}`} className="btn sm ghost"><Icon name="chevleft" size={14} />Back to the project</Link>
        <div className="row wrap">
          <Link className="btn sm" to={`/papers/${id}/report`}><Icon name="paper" size={14} />Project report</Link>
          {r.ready && <a className="btn sm paper" href={`/api/papers/${id}/reproducibility/bundle.zip`}><Icon name="download" size={14} />Download all (.zip)</a>}
        </div>
      </div>
      <article className="card report">
        <header className="report-head">
          <div className="kicker">Reproducibility exports</div>
          <h1>{r.title}</h1>
          <p className="rep-p" style={{ marginTop: 6 }}>
            This project's run records in three formats that reproducers, data editors and code checkers use. Every
            field comes from what the runs recorded; what only you can supply (authors, DOI, the ACRe level, the
            codechecker) is left empty. Each export states what was checked and what was not.
          </p>
          <div className="small subtle">Filled by {r.app} on <span className="nowrap">{utc(r.generated_at)}</span>. The .zip adds the programs and outputs the lists name; the input data are left out and named by their SHA-256 checksums.</div>
          {r.is_sample && <div className="sample-banner" style={{ marginTop: 12 }}><Icon name="flask" />Sample project: simulated data and a fictional paper. The computations are real; the results are not research findings.</div>}
        </header>

        {!r.ready ? (
          <div className="callout warn rep-callout" style={{ marginTop: 18 }} role="status"><Icon name="info" className="ic" /><div className="small">{r.message}{" "}
            {!r.processing && <Link to={`/papers/${id}?tab=materials`}>Open Materials</Link>}{r.processing && <span className="muted">This page updates when it is done.</span>}</div></div>
        ) : (<>
          <section className="rep-section" aria-labelledby="repro-scope">
            <h2 id="repro-scope">What these exports rest on</h2>
            <p className="rep-p">
              {r.counts!.executed} of {r.counts!.display_items} display item{r.counts!.display_items !== 1 ? "s" : ""} rebuilt
              and run; {r.counts!.matched} matched the paper's printed values.
            </p>
            <Checked checked={r.checked ?? []} notChecked={r.not_checked ?? []} />
          </section>

          <section className="rep-section" aria-labelledby="repro-ssrp">
            <h2 id="repro-ssrp">ACRe / SSRP record</h2>
            <p className="small muted rep-intro">
              For the ACRe Guide (BITSS) and the Social Science Reproduction Platform: scoping (display items and the
              declared estimates with their page, row and column), an assessment of each display item, and the
              robustness log in the guide's fields. The ACRe reproducibility level is left for you to assign: it grades
              the authors' reproduction package, which is not assessed when the app rebuilds an analysis from the paper.
            </p>
            {items.length > 0 ? (
              <>{HINT}<div className="table-wrap"><table className="table compact repro-table">
                <caption className="sr-only">Assessment of each display item</caption>
                <thead><tr><th scope="col">Display item</th><th scope="col">Result</th><th scope="col">How it was reproduced</th><th scope="col">Robustness log</th><th scope="col">ACRe level</th></tr></thead>
                <tbody>{items.map((i) => {
                  const [word, tone] = state(i);
                  const ran = (i.robustness?.results ?? []).filter((x) => x.run_status === "succeeded").length;
                  return (
                    <tr key={i.target_id}>
                      <th scope="row"><div>{i.label}</div><div className="small muted">{i.title}</div></th>
                      <td><span className={`badge ${tone}`}>{word}</span></td>
                      <td className="small">{i.run ? <>Rebuilt from the paper; run <Link to={`/runs/${i.run.id}`}>{i.run.id}</Link>{i.run.executed ? ` (${i.run.sandbox})` : " (not executed)"}</>
                        : i.authors_run ? <>Authors' code; run <Link to={`/runs/${i.authors_run.id}`}>{i.authors_run.id}</Link></> : "—"}</td>
                      <td className="small">{i.robustness ? `${i.robustness.entries.length} open decision${i.robustness.entries.length !== 1 ? "s" : ""}; ${ran} combination${ran !== 1 ? "s" : ""} ran` : "—"}</td>
                      <td className="small muted">For you to assign</td>
                    </tr>);
                })}</tbody>
              </table></div></>
            ) : <p className="small muted">No tables or figures were detected in the paper.</p>}
            {logs.length === 0 && items.some((i) => i.run) && <p className="small muted">No reproduction left a decision open, so the robustness log is empty.</p>}
            <Downloads id={id} files={[["ssrp.md", "Record (.md)"], ["ssrp.json", "Record (.json)"], ["robustness_log.csv", "Robustness log (.csv)"], ["robustness_results.csv", "Variant results (.csv)"]]} />
          </section>

          <section className="rep-section" aria-labelledby="repro-de">
            <h2 id="repro-de">List of tables and programs</h2>
            <p className="small muted rep-intro">
              The section of the Social Science Data Editors' template README that maps each table and figure to the
              program and line that produce it, with the computational requirements as measured. Paths are relative to
              the .zip.
            </p>
            {r.tables_programs.rows.length > 0 && (
              <>{HINT}<div className="table-wrap"><table className="table compact repro-table">
                <caption className="sr-only">List of tables and programs</caption>
                <thead><tr>{r.tables_programs.columns.map((c) => <th key={c} scope="col">{c}</th>)}</tr></thead>
                <tbody>{r.tables_programs.rows.map((row, k) => (
                  <tr key={k}>{row.map((c, j) => j === 0 ? <th key={j} scope="row">{c}</th>
                    : <td key={j} className={j === 2 ? "num" : j === 1 || j === 3 ? "mono path" : "small note"}>
                      {(j === 1 || j === 3) && typeof c === "string" ? <Path p={c} /> : c ?? ""}</td>)}</tr>))}</tbody>
              </table></div></>
            )}
            <Downloads id={id} files={[["tables_and_programs.md", "List and requirements (.md)"], ["tables_and_programs.csv", "List (.csv)"]]} />
          </section>

          <section className="rep-section" aria-labelledby="repro-cc">
            <h2 id="repro-cc">CODECHECK format (draft)</h2>
            <div className="callout neutral rep-callout"><Icon name="info" className="ic" /><div className="small">
              <strong>Not a CODECHECK certificate.</strong> A CODECHECK certificate is written by a codechecker, and its
              identifier is assigned in the CODECHECK register. This draft, a check record and a codecheck.yml following
              the configuration spec 2.0, can be the starting point for one: the paper's authors, its reference, the
              codechecker and the certificate's identifier are left empty.
            </div></div>
            {r.codecheck_manifest.length > 0 ? (
              <div className="table-wrap"><table className="table compact repro-table">
                <caption className="sr-only">Manifest: the output files of the runs that compared values with the paper</caption>
                <thead><tr><th scope="col">Manifest file</th><th scope="col">Comment</th></tr></thead>
                <tbody>{r.codecheck_manifest.map((m) => <tr key={m.file}><td className="mono path"><Path p={m.file} /></td><td className="small">{m.comment}</td></tr>)}</tbody>
              </table></div>
            ) : <p className="small muted">The manifest is empty: no run that finished compared values with the paper.</p>}
            <Downloads id={id} files={[["codecheck.md", "Check record (.md)"], ["codecheck.yml", "codecheck.yml"]]} />
          </section>
        </>)}
      </article>
    </div>
  );
}
