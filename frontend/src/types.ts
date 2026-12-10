export type Kind = "paper" | "dataset";
export type Evidence = "stated" | "supplement" | "inferred" | "missing" | "background" | "user";
export type RunStatus = "queued" | "running" | "succeeded" | "failed" | "not_executed";
export type Verdict = "matched" | "partial" | "not_matched" | "could_not_check";

export interface Processing {
  status: "running" | "done" | "error";
  stage: string;
  detail?: string;
  /** type: "runtime_error", "resource_limit" or "internal" can be retried; other types are problems in the file. */
  error?: { message?: string; hint?: string; type?: string };
  updated_at?: string;
}

export interface Project {
  id: string;
  kind: Kind;
  title: string;
  description: string;
  is_sample: boolean;
  state: { processing?: Processing; extension_of?: ExtensionOf; [k: string]: unknown };
  created_at: string;
  updated_at: string;
  n_files?: number;
  n_runs?: number;
  n_plans?: number;
  last_run?: RunLite | null;
  storage_bytes?: number;
}

export interface FileRec {
  id: string;
  project_id: string;
  role: string;
  name: string;
  size_bytes: number;
  sha256: string;
  media_type: string;
  version: number;
  meta: { url?: string; archive_members?: { name: string; size: number }[] };
  created_at: string;
  project_title?: string;
  project_kind?: Kind;
}

export interface Source {
  kind: "paper" | "code" | "supplement";
  file_id?: string;
  file_name?: string;
  page?: number;
  line?: number;
  section?: string;
  quote?: string;
}

export interface SandboxInfo {
  name: string;
  label: string;
  isolation: string;
  network_blocked: boolean;
  filesystem_confined?: boolean;
  description: string;
  limits?: Record<string, number>;
  /** Container backends: the image a run used. */
  image?: string | null;
  image_id?: string | null;
}

export interface DockerStatus {
  available: boolean;
  state: "ready" | "not_installed" | "not_running" | "image_missing" | "image_outdated" | "unusable_path" | "building" | "build_failed";
  reason: string;
  image: string;
  custom_image: boolean;
  image_id?: string;
  created?: string;
  python?: string;
}

export interface IsolationCheck {
  checked_at: string;
  status: Health["sandbox"];
  results: {
    backend: string;
    label: string;
    used_for: ("system" | "template" | "uploaded")[];
    ok: boolean;
    checks: { key: string; label: string; blocked: boolean; detail: string }[];
    limits: { memory_bytes?: string; processes?: string; cpu?: string };
    error?: { message: string; hint?: string } | null;
  }[];
}

export interface RunLite {
  id: string;
  project_id: string;
  plan_id: string | null;
  kind: "analysis" | "reproduction";
  title: string;
  status: RunStatus;
  mode: "executed" | "demo";
  code_origin: "template" | "uploaded";
  sandbox: SandboxInfo;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  duration_s: number | null;
  error: { message?: string; hint?: string; type?: string };
  verdict: Verdict | null;
  plan_version?: number | null;
  target_id?: string | null;
  target_label?: string | null;
  data_file_id?: string | null;
  data_version?: number | null;
  /** A sensitivity variant created to test a researcher decision. */
  is_variant?: boolean;
  project_title?: string;
  project_kind?: Kind;
}

export interface TableOut {
  id: string;
  title: string;
  note?: string;
  columns: string[];
  rows: unknown[][];
}

export interface ChartSpec {
  type: "histogram" | "bar" | "box" | "scatter" | "heatmap" | "line" | "coef" | "hbar";
  id: string;
  title: string;
  x_label?: string;
  y_label?: string;
  /** Print x values without thousands separators (e.g. years). */
  x_plain?: boolean;
  note?: string;
  error_bars?: string;
  data?: any[];
  series?: { name: string; points: { x: number | string; y: number; n?: number }[] }[];
  labels?: string[];
  row_labels?: string[];
  matrix?: number[][];
  value_label?: string;
  line?: { slope: number; intercept: number };
}

export interface Crosscheck {
  rows: { key: string; label: string; first: number | null; second: number | null; status: "agree" | "differ" | "unpaired"; note: string; how: string }[];
  skipped: { key: string; label: string; why: string }[];
  /** Headline numbers of the main computation with no second computation, and why. */
  unchecked?: { key: string; label: string; why: string }[];
  /** Said of the model as a whole (a column that is not identified). */
  notes?: string[];
  /** Measures shown on the run that have no second computation. */
  shown_only?: { name: string; why: string }[];
  /** Numbers of the main computation resting on estimates that do not exist or are not identified: never judged. */
  unreliable?: { key: string; label: string; why: string }[];
  n_unchecked?: number;
  n_agree: number;
  n_differ: number;
  differ_keys: string[];
  summary: string;
  tolerance: string;
}

export interface ComparisonRow {
  id: string;
  label: string;
  key: string;
  kind: string;
  reported: number;
  reported_raw?: string;
  computed: number | null;
  difference: number | null;
  status: "match" | "mismatch" | "not_checked";
  reason: string;
  tolerance: { type: string; value: number; label?: string };
  source?: { page?: number; label?: string; row?: string };
  /** The reviewer confirmed the reported value against the PDF before approving. */
  verified?: boolean;
  /** "entered": added or changed by the reviewer; "pdf": read from the PDF text automatically. */
  origin?: "entered" | "pdf";
  /** Its second computation (7.1) came out differently, so it is shown but not judged. */
  disputed?: boolean;
  /** No second computation of this value (see the run's Computed two ways). */
  not_recomputed?: boolean;
  /** Its estimate does not exist (separation) or is not identified: shown, never judged. */
  unreliable?: boolean;
  /** The conclusion check is not judged: its standard error or p-value came out differently computed a second way. */
  checks_withheld?: string;
  /** Coefficients: does the reproduction reach the same conclusion? (services/papers/verdicts.py) */
  checks?: { sign: "same" | "opposite" | "n/a"; band: "same" | "different" | "n/a"; p: number | null;
    computed_stars: number | null; reported_stars: number | null; ratio: number | null; relative_difference: number | null;
    conclusion: "same" | "different" | "unclear"; reasons: string[]; unclear?: string[]; notes?: string[] };
}

export interface Run extends RunLite {
  /** Reproductions: dataset projects that extend this run (not part of the reproduction). */
  extensions?: { project_id: string; title: string; run_id: string; target_label: string | null; created_at: string }[];
  /** How the run stands against the project's pre-commitments, if it has any. */
  commitment?: CommitmentStanding | null;
  /** Reproductions: the paper file the run was compared with, and whether the project still uses it. */
  paper_compared?: { file_id: string; name: string | null; current: boolean; current_name: string | null } | null;
  extension_source_exists?: boolean;
  inputs: { file_id: string; name: string; role: string; version: number; sha256: string; size_bytes: number; path: string }[];
  plan_snapshot: any;
  plan_hash: string;
  code: string;
  command: string;
  environment: { python?: string; platform?: string; packages?: Record<string, string> };
  params: Record<string, unknown>;
  logs: string;
  outputs: {
    tables?: TableOut[];
    charts?: ChartSpec[];
    metrics?: { name: string; value: unknown; description?: string }[];
    values?: Record<string, unknown>;
    warnings?: string[];
    steps?: { step: string; rows: number }[];
    files?: { name: string; size_bytes: number }[];
    /** The headline numbers computed a second way, beside the main computation (services/execution/second_way.py). */
    crosscheck?: Crosscheck | null;
  };
  interpretation: {
    headline?: string;
    findings?: string[];
    caveats?: string[];
    not_shown?: string[];
    result_type?: string;
    generated_by?: string;
    error?: string;
  };
  comparison: {
    verdict?: Verdict;
    summary?: string;
    /** Reproductions: the paper's stated sample sizes beside this run's row counts (services/papers/sample_flow.py). */
    sample_flow?: SampleFlow | null;
    /** The second verdict: the same conclusion as the paper (sign and significance band), over the coefficients. */
    conclusion?: { verdict: "same" | "different" | "unclear"; text: string; n: number; same: number; same_sign: number; same_band: number } | null;
    legend?: { levels: { stars: number; p: number }[]; source: string | null; assumed: boolean;
      where?: "table_note" | "page" | "paper" | "assumed"; where_text?: string; table_has_stars?: boolean };
    /** Across the variants of the open decisions, per compared coefficient. */
    robustness?: { n_runs: number; n_running?: number; n_failed?: number; rows: Record<string, { label: string; n: number; n_judged?: number; same_sign: number; same_band: number; same_conclusion: number; min: number | null; max: number | null }> } | null;
    rows?: ComparisonRow[];
    n_checked?: number;
    n_matched?: number;
    n_disputed?: number;
    n_verified?: number;
    n_reported?: number;
    n_entered?: number;
    provenance?: string;
    causes?: { category: string; title: string; detail: string; evidence: Evidence }[];
    scope?: string;
  };
  provider: { name?: string; model?: string; fallback_reason?: string };
  citations: Source[];
  limitations: string[];
  project: Project | null;
}

export interface SampleFlowRow {
  step: string; rows: number | null; stated: number | null; source: { quote: string; page: number | null } | null;
  status: "match" | "mismatch" | "none"; difference: number | null; kind: string;
  decision: { text: string; evidence?: string; quote?: string | null; choice?: string } | null;
}
export interface SampleFlow {
  rows: SampleFlowRow[];
  first_divergence: number | null;
  explanation: { step: string; difference: number; after: string | null; direction: string; load?: boolean;
    acting: { text: string; evidence?: string; quote?: string | null; step: string | null; removed: number | null; choice?: string; options?: string[] }[];
    missing_restrictions?: { n: number; quote: string; page: number | null }[] } | null;
  unplaced: { n: number; stage: string; quote: string; page: number | null }[];
  n_stated: number;
}

/** A local pre-commitment (services/commitments.py): not proof of time. */
export interface Commitment {
  id: string; plan_id: string; plan_version: number; plan_title: string; committed_at: string; expectation: string;
  fingerprint: string; intact: boolean; exposure: Exposure;
}
export interface Exposure {
  data: { name: string | null; version: number | null; sha256: string | null };
  profile_shown: boolean;
  raw_rows: { first: string; last: string; times: number } | null;
  finding_rows: { first: string; last: string; times: number } | null;
  earlier_runs: { id: string; title: string; created_at: string; status: string; result: string; same_analysis: boolean; shared_variables: string[] }[];
  questions: string[];
}
export interface CommitmentStanding {
  status: "pre_committed" | "exploratory" | "before"; commitment: Commitment | null;
  deviations: { path: string; label: string; a: unknown; b: unknown }[]; note?: string;
}

export interface PlanRec {
  commitment?: Commitment | null;
  commit_block?: string | null;
  exposure_preview?: Exposure;
  id: string;
  project_id: string;
  kind: "analysis" | "reproduction";
  title: string;
  version: number;
  status: "draft" | "approved" | "superseded";
  data: any;
  content_hash: string;
  parent_id: string | null;
  created_at: string;
  approved_at: string | null;
  errors?: string[];
  warnings?: string[];
  code_preview?: string;
  /** Changes whenever the plan changes; sent back on save/approve to detect edits made in another tab. */
  etag?: string;
  /** Analysis plans: the dataset's repair decisions changed since this plan was drafted, in ways that affect it. */
  repairs_change?: { from: number; to: number; differs_in: string[]; own_edits: string[] } | null;
  /** Analysis plans: the columns of the data version this plan names. */
  columns?: ColumnProfile[];
}

export interface ProviderInfo {
  name: string;
  model: string;
  mode: string;
  ready: boolean;
  note: string;
  data_sent: string;
  /** Language-model call limits (0 = no limit); only with a real model. */
  limits?: { per_minute: number; per_person_minute: number; per_day: number };
}

/** Disk use by the app (GET /api/storage). */
export interface StorageUse {
  location: string;
  total_bytes: number;
  database_bytes: number;
  projects_bytes: number;
  jobs_bytes: number;
  disk: { total_bytes: number | null; free_bytes: number | null };
  low_disk: boolean;
  projects: { id: string; title: string | null; kind: "paper" | "dataset" | null; is_sample: boolean; files_bytes: number; runs_bytes: number; total_bytes: number; orphan: boolean }[];
  backups: { bytes: number; archives: number; archives_bytes: number; newest_archive: string | null; automatic: number; automatic_bytes: number; incomplete: number; incomplete_bytes: number };
}

/** How this installation is protected (GET /api/auth/status). */
export interface AuthStatus {
  mode: "local" | "password" | "proxy";
  signed_in: boolean;
  user: string | null;
  password_source: "env" | "file" | "generated" | null;
  session_days: number | null;
}

export interface Health {
  app_name: string;
  version: string;
  provider: ProviderInfo;
  sandbox: {
    configured: string;
    backends: Record<string, SandboxInfo & { available: boolean; reason: string }>;
    docker: DockerStatus;
    system: { backend: string | null; reason: string };
    template: { backend: string | null; reason: string };
    uploaded: { backend: string | null; reason: string };
  };
  limits: Record<string, number>;
  storage: { location: string; note: string };
}

export interface WalkItem {
  id: string;
  topic: string;
  text: string;
  evidence: Evidence;
  sources: Source[];
  note?: string;
  check?: string;
  resolution?: { evidence: Evidence; text: string; sources: Source[] } | null;
}

export interface Walkthrough {
  title: string;
  topics: { key: string; title: string; description: string; items: WalkItem[] }[];
  variables: {
    name: string; label: string; definition: string; evidence: Evidence; role: string;
    in_data: boolean | null; codebook?: string; sources: Source[]; note?: string;
  }[];
  sequence: { order: number; label: string; title: string; page: number; kind: string; section: string; target_id: string }[];
  at_a_glance: { label: string; item_id: string | null; text: string | null; evidence: Evidence }[];
  counts: Record<string, number>;
  version: number;
  provider: { name?: string; model?: string; fallback_reason?: string; unverified_quotes_downgraded?: number };
  created_at: string;
}

export interface GuideStep {
  id: string;
  stage: string;
  title: string;
  instructions: string;
  evidence: Evidence;
  sources: Source[];
  code: string;
  code_evidence: string;
  expected_output: string;
  check: string;
  status: "ready" | "needs_decision" | "blocked" | "assumption";
  decision: { id: string; options: { value: string; label: string }[]; choice: string } | null;
  note: string;
  reviewed: boolean;
  origin: "system" | "user";
  edited: boolean;
}

export interface Guide {
  stages: { key: string; title: string }[];
  steps: GuideStep[];
  summary: { n_steps: number; by_evidence: Record<string, number>; needs_decision: number; blocked: number; reviewed: number; assumptions?: number };
  blockers: { step_id: string; title: string; instructions: string }[];
  version: number;
  created_at?: string;
}

export interface Target {
  id: string;
  kind: "table" | "figure";
  label: string;
  title: string;
  page: number;
  note: string;
  classification: "regression" | "descriptive" | "correlation" | "model_output" | "figure" | "unknown";
  n_reported_values: number;
  supported: boolean;
  support_note: string;
  /** Pages a continued table carries on to ("Table 2. Cont."). */
  continued_on?: number[];
  table?: {
    columns: string[];
    layout?: "columns" | "statistics_per_model" | "statistics_in_columns";
    /** What the parser could not settle, for the reader to check. */
    notes?: string[];
    rows: { label: string; kind: string; group?: string; page?: number; values: { raw: string }[]; se?: { raw: string }[]; sd?: { raw: string }[]; stat?: { raw: string }[];
      /** z or t statistics and p-values printed beside each coefficient, keyed "stat:<column>" / "p:<column>". */
      printed_alongside?: Record<string, string>;
      /** The line could not be lined up with the columns; its printed text is kept for reference. */
      unplaced?: boolean; printed?: string }[];
  };
}

export interface ResultStatus {
  verdict: Verdict | null; run_id: string | null; latest_run_id: string | null; latest_verdict: Verdict | null;
  n_runs: number; n_variants: number; in_progress: boolean;
}

/** Arithmetic on a table's printed numbers, before anything runs (services/papers/consistency.py). */
export interface ConsistencyFlag { kind: "percent" | "grim" | "range" | "stars"; severity: "flag" | "note"; row_index: number; col_index: number; row: string; group?: string | null; column: string; raw: string; text: string; arithmetic: string; dismissed?: { reason: string; at: string } }
export interface Consistency { flags: ConsistencyFlag[]; n_checked: number; n_flags: number; n_notes: number; n_dismissed?: number; checks: string[]; skipped: string[] }

/** A dataset project that extends a reproduction (services/extensions.py). */
export interface ExtensionOf {
  project_id: string; run_id: string; paper_title: string; target_label: string | null; verdict: string;
  n_matched?: number | null; n_checked?: number | null; n_rows?: number; pending_plan?: unknown; plan_error?: string; differences?: string[];
}

export interface PaperState {
  project: Project;
  consistency?: Record<string, Consistency>;
  n_notes: number;
  /** Per detected result, by the same rule as the project report: your best own attempt; variants don't count. */
  results: Record<string, ResultStatus>;
  files: FileRec[];
  materials: { data: any; code: any[]; codebook: any; has_data: boolean };
  document: null | {
    file_id: string; file_name: string; title: string; n_pages: number; truncated: boolean;
    sections: { id: string; title: string; number: string | null; level: number; page_start: number; page_end: number }[];
    captions: { id: string; kind: string; label: string; title: string; page: number }[];
  };
  walkthrough: Walkthrough | null;
  guide: Guide | null;
  targets: Target[];
  data_profile: null | { overview: any; file_id: string; columns: { name: string; kind: string; pct_missing: number; n_unique: number }[] };
  plans: PlanRec[];
  runs: RunLite[];
  provider: ProviderInfo;
}

export interface ColumnProfile {
  name: string;
  kind: string;
  /** Set when the user corrected the inferred type. */
  kind_inferred?: string;
  kind_source?: "user";
  /** Set by the app, not by you (an extension keeping its reproduction's estimator): why. */
  kind_note?: string;
  dtype: string;
  n_missing: number;
  /** Values that look like missing-data codes (e.g. 999); excluded from the statistics. */
  n_coded_missing?: number;
  pct_missing: number;
  n_blank_strings: number;
  n_unique: number;
  examples: string[];
  roles: string[];
  notes: Record<string, unknown>;
  stats?: {
    mean: number; std: number; min: number; p5: number; q1: number; median: number; q3: number; p95: number; max: number;
    skew: number | null; n_zero: number; n_negative: number; is_integer: boolean;
    outliers: { rule: string; count: number; examples: number[] };
    histogram: { counts: number[]; edges: number[]; clipped_to_percentiles: boolean };
    sentinel_values: { value: number; count: number }[];
    codes_excluded?: number[];
  };
  categories?: { top_values: { value: string; count: number }[]; other_count: number; n_categories: number;
    inconsistent_variants: { normalized: string; forms: string[]; count: number }[]; rare_categories: number };
  dates?: { min: string; max: string; n_unique: number; span_days: number; suggested_period: string };
}

export interface Profile {
  ignored_overrides?: { column: string; kind: string; reason: string }[];
  overview: {
    n_rows: number; n_columns: number; n_complete_rows: number; n_duplicate_rows: number;
    duplicate_identifiers: Record<string, number>; memory_mb: number;
    structure: { type: string; unit_column: string | null; time_column: string | null };
    kinds: Record<string, number>;
  };
  read_info: { format: string; encoding?: string; delimiter?: string; sheets?: string[]; sheet?: string; warnings: string[] };
  columns: ColumnProfile[];
  warnings: { severity: "critical" | "warning" | "info"; message: string; why: string; suggestion: string; column: string | null;
    /** The first rows behind the finding, and how many rows match in total. */
    rows?: Record<string, unknown>[]; n_rows_matched?: number }[];
  correlations: { a: string; b: string; r: number; n: number }[];
  preview: { columns: string[]; head: Record<string, unknown>[]; sample: Record<string, unknown>[]; sample_note: string };
  file_id: string;
  file_name: string;
  sandbox?: SandboxInfo;
}

/** One part of a question and what the analysis does with it (services/datasets/questions.py: question_coverage). */
export interface CoveragePart {
  text: string;
  start: number;
  end: number;
  column: string | null;
  role: string | null;
  status: "used" | "unused" | "value" | "no_column" | "excluded";
  note: string;
  /** Matched only by a word the column's name shares, while the rest of the phrase matched nothing. */
  check?: boolean;
}

export interface PlanFilter { column: string; op: string; value: unknown; source?: string; describe?: string }

export interface Assessment {
  id: string;
  question: string;
  intent: string;
  causal_language: boolean;
  columns_mentioned: string[];
  answerable: "yes" | "partial" | "no";
  reasons: { level: "critical" | "warning" | "info"; text: string }[];
  warnings: string[];
  result_type: string | null;
  reframed_question: string | null;
  narrower_question: string | null;
  method: string | null;
  method_label: string | null;
  rationale: string | null;
  variables: Record<string, any>;
  improvements: string[];
  assumptions: string[];
  limitations: string[];
  mapping_source: string;
  /** Why the language model was not used (configured, but failed or over a limit). */
  fallback_reason?: string | null;
  /** Every part of the question with the column and role it became (absent on assessments made before 5.1). */
  coverage?: { parts: CoveragePart[]; also_used: { column: string; role: string }[]; missing_groups: string[]; missing_restrictions?: string[];
    /** Subsets read from the wording: suggested, never applied by themselves (added in the plan with one click). */
    suggested_filters?: PlanFilter[]; filters?: PlanFilter[] };
  plan_id?: string;
  provider?: { name?: string; model?: string };
  created_at?: string;
}

export interface MethodInfo {
  key: string; label: string; result_type: string; when: string; assumptions: string[]; limitations: string[];
}

/** A proposed data repair and its decision (services/datasets/repairs.py). */
export interface RepairItem {
  id: string;
  kind: "missing_codes" | "placeholders" | "spellings" | "duplicates" | "out_of_range";
  column: string | null;
  label: string;
  why: string;
  rows: number | null;
  default: "apply" | "keep";
  status: "approved" | "declined" | "proposed";
  decided_at: string | null;
  changed_since_decision: boolean;
  applied: boolean;
  sig: string;
}
export interface RepairState { version: number; items: RepairItem[] }

export interface DatasetState {
  /** Extensions: whether the paper project they extend still exists. */
  extension_source_exists?: boolean | null;
  project: Project;
  n_notes: number;
  files: FileRec[];
  data_file: { file_id: string; name: string; sha256: string; version: number; size_bytes: number } | null;
  profile: Profile | null;
  profile_version: number | null;
  suggestions: { question: string; method: string; why: string }[];
  repairs: RepairState | null;
  column_kinds: Record<string, string>;
  assessments: Assessment[];
  plans: PlanRec[];
  runs: RunLite[];
  methods: MethodInfo[];
  provider: ProviderInfo;
}

export interface Workspace {
  projects: Project[];
  runs: RunLite[];
  plans: (Omit<PlanRec, "data"> & { project_title: string; project_kind: Kind; method?: string })[];
  files: FileRec[];
  attention: {
    severity: "error" | "warning" | "info"; kind: string; project_id: string; project_title: string;
    project_kind: Kind; run_id?: string; plan_id?: string; title: string; message?: string; hint?: string;
  }[];
}

export interface CompareSide {
  id: string; title: string; status: RunStatus; verdict: Verdict | null; created_at: string;
  plan_id: string | null; plan_version: number | null; summary: string; data_sha256: string | null;
  data_version: number | null; error: string | null;
}

export interface RunComparison {
  kind: "analysis" | "reproduction";
  a: CompareSide;
  b: CompareSide;
  plan_diff: { path: string; label: string; a: string; b: string }[];
  values: { key: string; label: string; reported?: string | number | null; reported_a?: string | number | null;
    reported_b?: string | number | null; tolerance_a?: string | null; tolerance_b?: string | null;
    a: number | null; b: number | null; change: number | null; status_a?: string | null; status_b?: string | null }[];
  summary: string;
  same_data: boolean;
  project: Project | null;
}
