import { useState } from "react";
import { Link } from "react-router-dom";
import { Icon } from "../components/Icon";
import { RunsTable } from "../components/RunsTable";
import { EmptyState, Loading } from "../components/ui";
import { useAppName, useWorkspace } from "../context";
import { useDocumentTitle } from "../hooks";

type Filter = "all" | "reproduction" | "analysis" | "problems";

export default function RunsPage() {
  useDocumentTitle("Run history", useAppName());
  const { ws } = useWorkspace();
  const [filter, setFilter] = useState<Filter>("all");
  const runs = ws?.runs ?? [];
  // "Needs a look": your own runs that failed or did not match. Sensitivity variants that do not match are expected
  // (that is what they test), and "not executed" runs are a deliberate safety outcome, not a fault.
  const problem = (r: (typeof runs)[number]) => !r.is_variant && (r.status === "failed" || r.verdict === "not_matched" || r.verdict === "partial");
  const shown = runs.filter((r) => filter === "all" || (filter === "problems" ? problem(r) : r.kind === filter));
  const counts = { all: runs.length, reproduction: runs.filter((r) => r.kind === "reproduction").length, analysis: runs.filter((r) => r.kind === "analysis").length, problems: runs.filter(problem).length };

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <div className="eyebrow"><Icon name="history" size={14} />Shared run record</div>
          <h1>Run history</h1>
          <p className="lead">Every analysis and reproduction you approved, across both workflows. Each run keeps its inputs and checksums, the approved plan, the exact code, the environment and the logs.</p>
        </div>
      </div>
      {!ws ? <Loading label="Loading runs…" /> : runs.length === 0 ? (
        <div className="card"><EmptyState icon="history" title="No runs yet" action={<Link to="/" className="btn primary">Start a project</Link>}>
          Runs appear after you approve and run a plan, either a reproduction of a paper result or an analysis of your dataset.</EmptyState></div>
      ) : (
        <div className="stack">
          <div className="row wrap" role="group" aria-label="Filter runs">
            {(["all", "reproduction", "analysis", "problems"] as const).map((k) => (
              <button key={k} className={`chip-toggle${filter === k ? " on" : ""}`} onClick={() => setFilter(k)} aria-pressed={filter === k}>
                {{ all: "All runs", reproduction: "Reproductions", analysis: "Analyses", problems: "Needs a look" }[k]} <span className="subtle" style={{ color: "inherit", opacity: .7 }}>{counts[k]}</span>
              </button>
            ))}
          </div>
          {shown.length ? <RunsTable runs={shown} /> : <div className="card"><EmptyState icon="check" title="Nothing here">No runs match this filter.</EmptyState></div>}
        </div>
      )}
    </div>
  );
}
