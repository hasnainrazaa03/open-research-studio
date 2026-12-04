import { Link } from "react-router-dom";
import { OFFERINGS } from "../brand";
import { EvidenceLegend } from "../components/Evidence";
import { Icon } from "../components/Icon";
import { useAppName } from "../context";
import { useDocumentTitle, useHealth } from "../hooks";

export default function HowItWorks() {
  const appName = useAppName();
  useDocumentTitle("How it works", appName);
  const health = useHealth();
  const tmpl = health?.sandbox.template.backend;

  return (
    <div className="page page-narrow">
      <div className="page-head">
        <div>
          <div className="eyebrow"><Icon name="help" size={14} />Quick guide</div>
          <h1>How {appName} works</h1>
          <p className="lead">Two separate workflows that share one workspace. Use either on its own: study how a published paper was done and reproduce one of its results, or explore your own dataset with an analysis plan you review before anything runs.</p>
        </div>
      </div>

      <div className="stack loose">
        <section className="card card-pad paper-ctx">
          <div className="row" style={{ gap: 12, marginBottom: 14 }}>
            <span className="offer-icon paper"><Icon name="paperCheck" size={20} /></span>
            <div><h2 style={{ fontSize: 17 }}>{OFFERINGS.paper.name}</h2><div className="small subtle">Best for quantitative studies with tabular data (survey, administrative, panel).</div></div>
          </div>
          <ol className="steps-list">
            <li><span className="n">1</span><span><strong>Upload the paper PDF</strong>, plus data, code or a codebook if you have them. A repository link is saved as a reference; nothing is downloaded.</span></li>
            <li><span className="n">2</span><span><strong>Read the walkthrough.</strong> It covers the question, design, sample, variables, methods, findings and limitations. Every item links to its page and passage, and is labeled as stated, from supplementary materials, inferred, or missing.</span></li>
            <li><span className="n">3</span><span><strong>Edit the replication guide.</strong> Steps are ordered and marked ready, needing a decision, or blocked by something the paper leaves unclear.</span></li>
            <li><span className="n">4</span><span><strong>Reproduce one result.</strong> Pick a table or figure, review the plan and its decisions, approve it, and run it in the sandbox. Reported and reproduced values are compared with a stated tolerance: matched, partially matched, did not match, or could not be checked.</span></li>
          </ol>
          <div className="row" style={{ marginTop: 16 }}><Link to="/papers/new" className="btn paper"><Icon name="plus" size={15} />Start with a paper</Link><Link to="/papers" className="btn ghost">See paper studies</Link></div>
        </section>

        <section className="card card-pad dataset-ctx">
          <div className="row" style={{ gap: 12, marginBottom: 14 }}>
            <span className="offer-icon dataset"><Icon name="database" size={20} /></span>
            <div><h2 style={{ fontSize: 17 }}>{OFFERINGS.dataset.name}</h2><div className="small subtle">Descriptive comparisons, correlations, regression, prediction, clustering and trends.</div></div>
          </div>
          <ol className="steps-list">
            <li><span className="n">1</span><span><strong>Upload a CSV, Excel (.xlsx) or Parquet file.</strong> The original is stored read-only and never changed.</span></li>
            <li><span className="n">2</span><span><strong>Review the profile:</strong> types, missing values, duplicates, identifiers, outliers, codes like 999, numbers stored as text, and inconsistent spellings. You can inspect the raw rows too.</span></li>
            <li><span className="n">3</span><span><strong>Ask a question or pick a starting point.</strong> You get a feasibility check, the columns involved, whether the question is descriptive, predictive or causal, and a recommended method with its assumptions. Causal questions are flagged and reframed when the data cannot support them.</span></li>
            <li><span className="n">4</span><span><strong>Approve the plan and run it.</strong> Results come as charts, tables and a plain-language summary that says what the analysis does not show, with the code and exports.</span></li>
          </ol>
          <div className="row" style={{ marginTop: 16 }}><Link to="/datasets/new" className="btn dataset"><Icon name="plus" size={15} />Explore a dataset</Link><Link to="/datasets" className="btn ghost">See datasets</Link></div>
        </section>

        <section>
          <div className="section-heading"><div><h2>How results stay trustworthy</h2><p>The same rules apply in both workflows.</p></div></div>
          <div className="grid-2">
            <div className="card card-pad trust-item"><span className="ic-tile"><Icon name="quote" size={17} /></span><div><strong>Every claim has a source</strong><div className="small muted">Explanations link to the page and passage in the paper, or the line in supplementary code. Inferences are never shown as the authors' words.</div></div></div>
            <div className="card card-pad trust-item"><span className="ic-tile"><Icon name="eye" size={17} /></span><div><strong>You approve before anything runs</strong><div className="small muted">Plans list the variables, methods, decisions and the exact code. Nothing executes until you approve it, and editing an approved plan creates a new version.</div></div></div>
            <div className="card card-pad trust-item"><span className="ic-tile"><Icon name="shield" size={17} /></span><div><strong>Isolated, repeatable runs</strong><div className="small muted">Code runs {tmpl ? `in the ${health?.sandbox.backends[tmpl]?.label}` : "only in an isolated sandbox"} with no network access. Each run records inputs, code, environment and seed.</div></div></div>
            <div className="card card-pad trust-item"><span className="ic-tile"><Icon name="flask" size={17} /></span><div><strong>Samples are always labeled</strong><div className="small muted">The sample projects use a fictional paper and simulated data. Their runs are real computations, but they are never presented as research findings.</div></div></div>
          </div>
        </section>

        <section className="card card-pad">
          <h3 style={{ marginBottom: 4 }}>Evidence labels</h3>
          <p className="small muted">Used in walkthroughs, guides and plans to show where each statement comes from.</p>
          <EvidenceLegend />
        </section>

        <div className="callout neutral"><Icon name="lock" className="ic" /><div className="small">Files are stored on this computer and never used to train models. See <Link to="/settings">Settings & privacy</Link> for where files live, what is sent to a language model (if one is configured), and how each kind of code is executed.</div></div>
      </div>
    </div>
  );
}
