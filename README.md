# Open Research Studio

*An open research workbench for students, research assistants and independent researchers working with quantitative data.*
(The name is provisional — see [Renaming](#renaming).)

It has **two independent offerings** that share projects, files, execution, run history and exports:

| | **Understand & Reproduce a Paper** | **Explore a Dataset** |
|---|---|---|
| You bring | A paper PDF, plus optional data, code, codebook, repository link | One CSV, Excel (.xlsx) or Parquet file |
| You get | A source-linked walkthrough of how the study was done → an editable, ordered replication guide → a reviewed plan to reproduce one table or figure, run in a sandbox and compared with the paper | A data profile with quality warnings → an assessment of whether your question is answerable (and whether it is causal) → a reviewed analysis plan → charts, tables, plain-language results, code and exports |

Neither offering depends on the other, and nothing runs until you approve a plan.

---

## Quick start

**Requirements:** [uv](https://docs.astral.sh/uv/) (installs Python 3.12 for you), Node.js 20+ and npm. macOS or Linux. Docker is optional but recommended: with it, every run uses a disposable container, and code uploaded with papers can run.

```bash
make setup      # backend deps (uv) + frontend deps (npm) + .env from .env.example (+ the worker image, if Docker is running)
make dev        # API on http://127.0.0.1:8000, web app on http://127.0.0.1:5173
```

Open **http://127.0.0.1:5173**. On first start two **sample projects** are created and processed in the background (about 10 seconds): a fictional paper with simulated data, and a simulated school-district dataset.

Single-process alternative (serves the built UI from the API): `make run` → http://127.0.0.1:8000.

Without `make`:

```bash
cd backend && uv sync && .venv/bin/uvicorn app.main:app --port 8000        # terminal 1
cd frontend && npm install && npm run dev                                   # terminal 2
```

Other tasks: `make test` (backend tests + frontend type-check), `make e2e` (browser run-through of both workflows on an isolated snapshot of HEAD; needs Python Playwright and Chrome), `make worker-image` (the Docker image runs use), `make samples` (regenerate sample assets), `make clean-data` (delete all local projects).

### Optional: a language model

The default is an **offline assistant** (deterministic rules + a methods glossary) — everything works without any API key. To use Claude for the walkthrough, explanations and question-to-column mapping:

```bash
make setup-anthropic
# in .env:
ORS_LLM_PROVIDER=anthropic
ANTHROPIC_API_KEY=...            # stays on the server; never sent to the browser or written to logs
```

The default model is `claude-opus-5-5` (`ORS_ANTHROPIC_MODEL`), called with structured JSON outputs and the API's server-side refusal fallback enabled (`ORS_ANTHROPIC_FALLBACKS=off` to disable). If a call fails, the app falls back to the offline assistant and says so in the UI.

### Docker isolation (recommended)

With Docker running, `make worker-image` (also run by `make setup`) builds the worker image, about a minute the first time. From then on every run — data profiling, PDF text, analyses, reproductions and **code uploaded with a paper** — uses a new, disposable container (`ORS_SANDBOX=auto`). Without Docker, runs use the macOS sandbox (or a separate process on Linux), and uploaded code is shown but not run.

- The image installs exactly the library versions in `backend/uv.lock` (`worker/requirements.txt`, every package checked by hash), the same as the app's own environment. Results in Docker and in the macOS sandbox agree to about 14 significant digits (not bit for bit: the Python patch release and the linear-algebra builds differ), with the same verdicts; the one exception is prediction on large files, which chooses its number of trees and folds from the speed it measures, and says so. After changing backend dependencies, `make worker-requirements` re-pins it.
- Code uploaded with a paper runs from a folder holding `code/` (all its uploaded files, importable from each other) and `inputs/` (the data), both read-only, with the data file's path as the first argument; only `outputs/` is writable. Files it writes there are kept as plain files: links are never followed, and a `result.json` it writes is not read as the app's own result.
- The image is tagged with a hash of its recipe (`ors-worker:<hash>`). The app only uses the image built for its own version and never pulls one from a registry; after an update that changes the recipe, Settings & privacy asks you to rebuild.
- **Settings & privacy → Check isolation** runs a small probe inside each sandbox in use and shows what code there could actually do: open network connections, write outside its run folder, see your other projects or home folder, see the app's API keys, run as root.

---

## Run it with Docker Compose

The repository's `Dockerfile` builds one image holding the built web app and the API, served with production settings (one process, no auto-reload, no `Server` header). `compose.yaml` runs it with a persistent data volume. Only Docker (Engine with Compose v2.24+, or Docker Desktop) is needed on the machine:

```bash
cp .env.example .env            # optional: language model, limits, ORS_PASSWORD; keys stay in the container
docker compose up -d --build    # or: make up
docker compose exec -u ors app cat /data/.access-password   # the sign-in password, if you did not set ORS_PASSWORD
# open http://127.0.0.1:8000 and sign in
```

- **Runs still use disposable containers.** The app's container gets the host's Docker socket and starts a separate worker container for every run, exactly as on a laptop (no network, read-only, limits). On the first start it builds the worker image itself if it is missing (a few minutes; Settings & privacy shows "Preparing Docker isolation", and the sample projects wait for it). Whatever can use the Docker socket controls the host's Docker, so: only the app's service gets it; the app runs as an unprivileged user (uid 10001; the entrypoint starts as root only to grant the socket's group) with every capability dropped, `no-new-privileges` and a read-only filesystem; and the port is published on `127.0.0.1` only. Remove the socket line in `compose.yaml` to run without Docker: template code then runs in a separate process inside the app's container (the network is not blocked there, and Settings says so) and code supplied with papers is never executed.
- **Data** (database, uploads, run outputs) lives in the `ors-data` volume, which survives `docker compose restart`, `down` and image rebuilds; only `docker compose down -v` deletes it. To keep it in a host folder instead, replace `ors-data:/data` with a bind mount and give the folder to uid 10001 (`sudo chown -R 10001:10001 <folder>`); the entrypoint stops with that hint if it cannot write there. Run containers mount the run folders by their path on the host, which the app reads from `docker inspect` of its own container (or `ORS_HOST_DATA_DIR`).
- **Signing in.** The container listens beyond its own loopback address, so the app always asks for a password there (see [Access protection](#access-protection)): set `ORS_PASSWORD` in `.env`, or use the one generated on first start (command above; it is never written to the log).
- **Reaching it from other machines.** Leave the port on `127.0.0.1` and put a reverse proxy with HTTPS in front (Caddy, nginx, Traefik). Set `ORS_TRUSTED_PROXIES` to the proxy's address as the container sees it (for a proxy on the host, the Docker network's gateway, e.g. `172.18.0.1`) so client addresses and HTTPS (and with it the cookie's `Secure` flag) are recognised. Keep the password on, or let the proxy sign people in (`ORS_AUTH_PROXY_HEADER`). Caddy's `reverse_proxy 127.0.0.1:8000` sends the needed headers as is; for nginx add `proxy_set_header Host $host; proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for; proxy_set_header X-Forwarded-Proto $scheme;` (or `X-Forwarded-Host $host` if it must rewrite `Host`), and `client_max_body_size 60m;` for uploads.
- **Updating:** `git pull && docker compose up -d --build`. If the update changes the worker recipe, the app builds the new worker image on start.
- `ORS_PUBLISH_ADDRESS` / `ORS_PUBLISH_PORT` change where it is published, `ORS_IMAGE` the image name, `ORS_ENV_FILE` the settings file.
- **Upgrades keep your projects.** The database schema is versioned with Alembic (`backend/app/migrations`), and on every start the server brings the database to the version it expects: a new database gets every migration; one made before migrations existed is checked and recorded as the baseline (any baseline table it lacks is added); an older one is upgraded after a consistent copy is saved in `data/backups/` (the newest five automatic copies are kept); and one written by a newer version of the app is refused with an explanation and left unchanged.
- `make compose-check` (`scripts/compose_check.sh`) checks all of this end to end under a throwaway project name, volume and port: the samples' runs, including the authors' own code, executed in worker containers; the isolation check blocks everything; projects and runs survive a restart and a recreated container; and the container log has no errors.

---

## How it works

```
 Browser (React + TypeScript, Vite)
        │  /api
 FastAPI app ──────────────── SQLite (metadata)  +  ./data (immutable uploads, run outputs)
   │  papers/   datasets/   plans + runs   workspace   exports
   │
   ├─ LLM provider interface ── mock (offline)  |  anthropic (optional)
   │
   └─ Sandbox runner ──► Docker container  |  macOS sandbox-exec  |  separate process  |  demo (no execution)
                          (profiling, PDF extraction, analyses, reproductions — never in the API process)
```

**Stack choice.** The repository was empty. Python/FastAPI was chosen because the core work (pandas, statsmodels, scikit-learn, PDF text extraction) lives in the Python ecosystem; React + TypeScript + Vite for a typed, fast UI; SQLite + local files so it runs with zero infrastructure. Charts are hand-built SVG (no chart dependency) so they share one visual system and always offer a table view.

### Offering 1 — Understand & Reproduce a Paper

1. **Extract** (sandboxed): `pdfplumber` reads page text and typography. The API turns it into sections, paragraphs, sentences and table/figure captions, each with its page number.
2. **Walkthrough**: research question, motivation, hypotheses, design, data/sample, variables, data preparation, methods, sequence of analyses, findings, limitations, and **missing or unclear details**. Every item carries one evidence label:
   - **Stated** — a direct quote, with page, section and a clickable source viewer that highlights the passage;
   - **Supplement / code** — found in an uploaded codebook or analysis script (file + line);
   - **Inferred** — the system's interpretation, listing the passages it is based on;
   - **Missing / unclear** — from a generic checklist (standard-error estimator, software versions, seeds for stochastic methods, weights, log of zeros, timing, sample size, missing-data handling, data/code availability, variables absent from the data). Gaps that the supplementary code resolves are shown as resolved, with the code line.
   With a language model, every quote it cites is **verified against the PDF text**; unverifiable "stated" claims are downgraded to *inferred* with a note.
3. **Explain**: ask about an item, a section, or anything in the paper. Answers separate the paper's words (stated) from general method knowledge (background) and the system's mapping (inferred).
4. **Replication guide**: ordered steps across five stages (materials, environment, data preparation, analyses, output checks), each with evidence label, status (*ready / decision needed / blocked*), code, expected output and a check. Edit, reorder, add, delete, mark reviewed; edits are versioned; export to Markdown. **Decide once:** a choice you make for a researcher decision in the guide pre-fills every new reproduction plan (labeled "From your guide") and can still be changed per plan.
5. **Reproduce one result**: tables and figures are detected and parsed (regression tables: coefficients, standard errors, N, R², including tables that print *coefficient / statistic / p* side by side per model; descriptive tables: group statistics, or a summary-statistics table whose columns are Mean / SD / Min / Max, recomputed on the whole sample). The extractor measures where each number is printed, so a row with values in only some columns keeps them under the right columns; tables continued on a later page are joined, and *Panel A / Panel B* become separate results. Correlation matrices are recognised but not reproduced yet. A **reproduction plan** is drafted with sample construction, **researcher decisions** (e.g. how zeros were handled before a log transform, which robust SE estimator, weights), models or summaries, and the reported values to compare. You review, edit and approve it; generated code runs in the sandbox; the result is compared with the paper with explicit tolerances (*rounds to the printed value*; N exact) and given a verdict: **Matched / Partially matched / Did not match / Could not be checked**, with likely causes of discrepancies. Coverage is shown per result; the app never claims the whole paper was reproduced.
6. **Check, iterate, compare**: reported values are read from the PDF text automatically, so the plan shows the paper's page beside them and highlights where each value is printed (by row and column); values you confirm are marked *checked* and the run record says which values were checked, entered by you, or read automatically. From a run you can **try the other options** for the open researcher decisions (every combination when that is at most 8 runs, otherwise one at a time): each variant is an ordinary approved run, and the app reports which decisions change the match and which only move values within rounding — judged from the computed values, with ties reported as ties. Any two runs of the same result can be **compared** side by side: the plan settings that differ and how every value moved.
7. **Sample flow**: the paper's stated sample sizes ("the public extract contains 2,600 respondents … leaves 1,633 … the final sample includes 1,500") beside the run's row count after every step (load, each filter, incomplete rows, values a log cannot take, the analytic sample). The first step where they diverge is highlighted with the decisions acting on it, and a restriction the paper states that no step matched is named. Counts are read conservatively (the count nearest the words that say what it is; not subgroups, percentages or counts of something else) and every one is shown with its quote.
8. **Two verdicts per value**: besides the numeric match, each coefficient gets a second verdict — the same sign, the same significance band (judged with the table's own star legend, read from the note under the table, its page or the paper, else the conventional levels marked as assumed), and its size relative to the paper's. A value can miss numerically yet support the same conclusion, or match to the digit and sit in another band; both are shown, never merged. Across the variants of the open decisions, each coefficient says in how many runs the conclusion holds.
9. **Reproducibility exports**: the project's run records in three formats that reproducers, data editors and code checkers use, each listing what was checked and what was not — fields for the ACRe Guide / Social Science Reproduction Platform (display items, declared estimates with their location, an assessment per item, the robustness log in the guide's fields with every variant's result; the ACRe level is left to the assessor), the Social Science Data Editors' "List of tables and programs" with computational requirements as measured, and a draft `codecheck.yml` and check record in the CODECHECK format (not a CODECHECK certificate: those are written by a codechecker and registered). The .zip adds the programs and outputs the lists name, never the input data.
10. **Consistency checks**: before anything is reproduced, each detected table is checked against arithmetic any correct table satisfies: a share outside 0–100; a mean or share that no count out of the row's N can give once rounded (the GRIM test, Brown & Heathers 2016), and "n (%)" cells checked as n / N; in a summary-statistics table, a mean outside its min–max, a negative standard deviation, or one larger than the min–max allows; in a regression table, more stars than the printed coefficient and standard error can give under the table's own legend. A check runs only where its inputs are unambiguous, and every skip says why. Difference, ratio and test columns, odds ratios, and percentages in tables of countries, firms or schools are not checked. A flag is arithmetic that holds whoever was counted: a range a summary-statistics table cannot have, more stars than the estimate allows under the paper's own legend (when the table's own text says the numbers under the coefficients are standard errors, and names nothing else), or an "n (%)" row over 100%. Anything that depends on which N a share, percentage or mean is of (a subgroup, those who answered, weighted, imputed or adjusted figures), n/N cells included, is a note, with data attached or not; the data only sharpens its explanation. Star findings are notes when the paper says its tests are one-sided, adjusted or not normal-based, and the sentence is quoted. Each flag names the cell, the N it used and where that N came from. A flag can be marked "not applicable" (and undone), and is then listed separately. Flags are prompts to look, never verdicts on the paper.
11. **Replicate, then extend**: a reproduction that matched or partly matched the paper on a main estimate (a coefficient or group statistic, not only N) can start a new Explore a Dataset project, labelled as an extension. The project gets its own copy of the data file and a draft plan with the reproduction's outcome, variables, sample filters, estimator and clustering. What cannot carry over (log transforms, squared terms, weights, another standard-error estimator) is listed as a difference, never dropped silently. Extensions never count in the paper's coverage or verdicts; the paper's report lists them separately.

### Offering 2 — Explore a Dataset

1. **Profile** (sandboxed): types (numeric, categorical, binary, identifier, date, year, text), missingness, duplicates and duplicate IDs, panel structure, distributions, outliers, missing-data codes such as 999, numbers stored as text, inconsistent category spellings, impossible percentages — each warning explains why it matters. Raw rows (first 100 and a random sample) are viewable; the original file is never modified. **Data repairs** are proposed from the findings (missing-data codes and placeholder text to missing, merged spellings, dropped duplicates, impossible values to missing) and decided once for the dataset; every plan records the repairs it used and is flagged when the decisions or the data change. **Column types can be corrected** (e.g. a 1–5 rating to categories): corrections are stored with the project, labeled as yours, and used by question checks, plan options and generated code; approved plans keep the types they were approved with.
2. **Question**: type a question or pick a suggestion. Rules decide feasibility (*yes / partly / no*), detect **causal language** and propose an associational reframing, choose the columns and a method with rationale, assumptions, limitations and data that would help. A **coverage strip** shows every part of the question with the column and role it became, or why it is not in the analysis, so part of a compound question is never dropped silently. Subsets the wording names ("in Texas", "excluding 2019 and 2020", "since the 2000s") become **suggested** filters, never applied by themselves: the plan uses every row until you add one, or choose "use every row", and the result says which.
3. **Plan**: method, variables, options (seed, test split, k, period…), data-preparation decisions and row filters, validated against the profile, with the exact code shown before approval.
4. **Results**: plain-language summary generated from the numbers (never causal wording; always "what this does not show"), metrics, charts with table views, tables, data-preparation steps, code, logs, provenance.
5. **Robustness sweep**: from the result of an approved plan, one variant for each choice the plan settled that applies to its data, up to 8:
   - duplicates kept or dropped;
   - missing-data codes treated as missing or as numbers;
   - extreme values of the outcome trimmed, or winsorized at its 1st and 99th percentiles;
   - one row per unit in panel data;
   - standard errors clustered by unit.
   Each variant is its own approved plan, run in the sandbox. Every variant is shown, and none replaces the planned result. For methods with a direction, the table says whether the conclusion holds (the same sign and, where there is a p-value, the same side of 0.05). Descriptive and prediction results are shown side by side with the size of the change, and no conclusion is judged. Variants are labelled exploratory everywhere.

Methods: descriptive summaries · group comparisons (Welch t-test / ANOVA + Kruskal–Wallis / chi-square, effect sizes) · correlations (Pearson + Spearman) · regression (OLS with HC1 robust SEs, or logistic with odds ratios and marginal effects; VIF check; residual plot) · prediction/classification (random forest or linear/logistic; held-out test set, 5-fold CV, baseline, permutation importance, leakage warning) · clustering (k-means with silhouette, explicit "not automatically meaningful" warning) · time trends (aggregation by period, linear trend with CI, coverage warnings).

Each project page shows a **next step** bar (the one recommended action plus progress facts), and every finished run ends with **what to do next** (edit the plan and rerun, ask a follow-up, change a decision, reproduce another result). Dataset runs stay inside the project's Results step. Projects can be renamed and described in place.

### Shared across both workflows

- **Notes**: a dated research notebook on each project, optionally about one plan or run; kept locally, included in the report and export, never sent to a model.
- **Project report**: one printable page (and Markdown download) per project, built only from what was recorded — coverage, evidence-labelled study summary, gaps, decisions, values and their provenance, sensitivity findings, data-quality findings, caveats and notes. Unattempted results are listed, and samples are labelled.
- **Data versions**: replacing a data file creates a new version and re-profiles it; plans made for the old version are flagged and keep running on the file they name, and can be updated to the new version as a new draft.
- **Run comparison** for analyses too (rows used, metrics, the settings that changed).
- **Pre-commitment**: an approved plan can be committed before its first run, with an optional statement of what you expect. The commitment keeps a record of what had already been seen: the data version, whether its raw rows were opened, and every earlier run and question with the variables it used.
  - Runs of the committed version are reported as pre-committed. Other runs of the same analysis (edited versions, variants, the same question asked again) are reported as exploratory, with how their plan deviates, including a replaced data file.
  - A committed plan cannot be deleted.
  - The record can be downloaded and is in the project export, with its SHA-256 fingerprint and how to recompute it.
  - It is kept on this computer with this computer's clock, so it is **not proof of time**.

### Shared run record

Every run stores: input files with version and SHA-256, the approved plan snapshot and hash, the exact code, command, sandbox type and limits, library versions, seed and parameters, provider/model (if any), logs, outputs (tables, charts, metrics, values), comparison or interpretation, sources and known limitations. Exports: **notebook (.ipynb)**, **Python script**, **run summary (.md)**, **results (.json)**, **zip bundle** (optionally with inputs). The zip runs standalone: `python reproduction.py` with the inputs in `./inputs/`. Whole projects export as a zip too.

---

## Access protection

There are no user accounts. Who may use an installation depends on where it listens:

| Mode | When | What it takes |
|---|---|---|
| **This computer only** | `make dev`, `make run` (listening on `127.0.0.1`) with no password set | Nothing. Only requests made on the same computer are answered, and only under `localhost` / `127.0.0.1` (`ORS_ALLOWED_HOSTS` adds names), so a web page cannot reach the app by pointing its own domain at 127.0.0.1 (DNS rebinding). A request that came through a reverse proxy (it carries `X-Forwarded-*`, `Forwarded`, `X-Real-IP` or `Via`) is refused, since it may come from anywhere. A forwarder that adds none of these cannot be told apart from a browser on this computer, so give any setup with a proxy a password. |
| **Password** | `ORS_PASSWORD` (or `ORS_PASSWORD_FILE`, e.g. a Docker secret) is set, or the server listens on any other address, such as the container | A shared password. With none set, one is generated on first start and stored in the data folder's `.access-password` (readable only by the server's user, never logged). Signing in sets a signed, `HttpOnly`, `SameSite=Strict` cookie for `ORS_SESSION_DAYS` days (14), `Secure` over HTTPS; changing the password signs everyone out. After 5 wrong passwords from an address within 15 minutes, that address is refused for a while, even with the right one (reserved before checking, so parallel guesses cannot slip past). Passwords are checked one at a time, and after 30 wrong ones in all within 15 minutes each check waits 2 seconds: guessing from many addresses slows down, but nobody can lock everyone else out. The cookie's name differs per installation, so two on one machine do not sign each other out. If a session ends while a page is open, the app asks for the password over the page, keeping unsaved work. |
| **Sign-in proxy** | `ORS_AUTH_PROXY_HEADER` is set (e.g. `X-Forwarded-User` from oauth2-proxy, Authelia, Cloudflare Access) | The proxy signs people in and names them in that header, which is believed only on requests from `ORS_TRUSTED_PROXIES`. |

In every mode, a change (POST, PUT, PATCH, DELETE) that a page on another website started is refused (judged by the browser's `Origin` / `Sec-Fetch-Site`), so a site you visit cannot create or delete projects through your browser. `X-Forwarded-For` / `X-Forwarded-Proto` are applied only from `ORS_TRUSTED_PROXIES`. Health checks (`/api/health/live`, `/api/health/ready`) answer without signing in and reveal nothing about projects. **Settings & privacy → Who can use this app** shows the mode, and signs out.

**Language-model limits.** With a model configured, every call counts against the installation (`ORS_LLM_MAX_PER_MINUTE`, 20; `ORS_LLM_MAX_PER_DAY`, 500) and the person making the request (`ORS_LLM_MAX_PER_PERSON_MINUTE`, 10; the session, proxy user or address). A call over a limit is not made: the offline assistant answers and the page says why. 0 turns a limit off.

## Safety, privacy and execution

| Code | Where it runs | Notes |
|---|---|---|
| Data profiling, PDF text extraction (fixed scripts) | Docker → macOS sandbox → separate process | Untrusted files are parsed **outside** the API process. |
| Analyses and reproductions (generated from vetted templates, parameters validated) | Docker → macOS sandbox → separate process; **not executed** if `ORS_SANDBOX=demo` | Column names and text are embedded only as escaped literals; formulas use sanitized identifiers. |
| Code uploaded with a paper | **Docker only** | Without Docker the run is recorded as *not executed* (safe demo) with the reason and the code shown. |

- **Docker** (the default whenever it is running): a new container per run with `--network none`; read-only root filesystem; the run's inputs and code mounted read-only and only its outputs folder writable; `/tmp` in memory and not executable; the server's own non-root user; all capabilities dropped and `no-new-privileges`; 1 CPU, memory equal to the run limit with no swap, at most 128 processes, CPU-time, file-size and wall-clock limits (the time limit is enforced inside the container, so what a stopped run printed is kept). The image is only ever the locally built one (`--pull never`). Containers carry a label for this installation, and any left behind by a server that stopped mid-run are removed when it starts again.
- **macOS sandbox** (`sandbox-exec`, used when Docker is unavailable): network denied, launching other programs denied, writes confined to the run folder, the home folder / other projects / the repository unreadable; CPU, memory (RSS watchdog) and wall-clock limits.
- **Separate process** (Linux without Docker): CPU/memory/time limits, no secrets in the environment, network blocked only if `unshare` is available; labeled "reduced isolation" and used only for template-generated code.
- Runs receive a minimal environment (no API keys); logs are scrubbed for key patterns.
- In every sandbox, a run is stopped if its outputs grow past 1 GB or 5,000 files in all (checked twice a second), so code cannot fill the disk; one file is limited to 512 MB. Outputs are copied into the project without following links, so a run cannot make the server copy files from elsewhere on the machine.
- Uploads: per-role extension allowlists, magic-byte checks, size limits, safe filenames, zip archives listed but never extracted outside a container; stored read-only and versioned.
- Model output never decides what code runs. Paper text is passed to a model as quoted data, never as instructions.
- Files are stored only on this machine (`./data`), never used to train models, and deleting a project deletes its files and run outputs. The **Settings & privacy** page shows exactly what is enabled and what is sent to a language model (nothing in offline mode).

---

## What is real, what is demo

| Feature | Status |
|---|---|
| PDF extraction, walkthrough, evidence labels, source viewer, explanations (offline) | **Real** (deterministic rules; quality depends on how clearly the paper is written) |
| Walkthrough / explanations with Claude | **Implemented, not exercised against the live API in this build** (no key was available); falls back to offline mode on any error |
| Replication guide generation and editing | **Real** |
| Table detection and reported-value extraction | **Real, best-effort** — works for text-based tables with one row per line; values should be checked in the plan |
| Reproduction of regression and descriptive tables, comparison and verdicts | **Real** — executed in the sandbox and compared numerically |
| Figures | Recomputed for real; **comparison needs values you enter** (figures print no numbers) |
| Running authors' uploaded code | **Real, Docker only.** Verified on 2026-12-07 (Docker 29.4, Apple silicon): the sample paper's script ran in the container and its printed output was recorded with the run, and `tests/test_docker_sandbox.py` checks the isolation and every limit against a real container. Its output is not parsed, so the verdict is *could not be checked*. Without Docker it is a clearly labeled *not executed* demo |
| Dataset profiling, question assessment, all seven analysis methods, interpretation | **Real** |
| Consistency checks on printed tables | **Real, conservative** — rule-based; a check runs only where its inputs are unambiguous, and flags are prompts to look, not verdicts on the paper |
| Pre-commitment | **Real, local** — a record kept on this computer with its clock: it shows what was planned and seen, **not when** |
| Robustness sweep, extensions of a reproduction | **Real** — every variant and extension runs in the sandbox, labelled exploratory or as an extension |
| Sample projects | Real runs on **simulated data and a fictional paper**, labeled as samples everywhere; not research findings |

---

## Assumptions and decisions

- **Scope:** quantitative, tabular studies (survey, administrative, panel). One result per reproduction plan; multiple results are reproduced as separate plans whose runs are listed together, with coverage shown.
- **Comparison tolerance:** a reproduced value matches when it rounds to the printed value (±0.5 of the last printed digit); sample sizes must match exactly. Editable per value.
- **Defaults when the paper is silent** (always shown as *inferred* decisions you can change): drop rows with values ≤ 0 before a log transform; HC1 for unspecified "robust" standard errors; unweighted estimates; listwise deletion for missing values.
- **Causal language** in a dataset question is always flagged; results are reported as associations.
- **Panel data** is detected and flagged (rows treated as independent overstate precision); panel estimators are not offered in the MVP.
- **Repository links** are stored as references only; nothing is fetched from the internet (avoids SSRF and licensing issues). Upload code files or a zip instead.
- **Raw-data view** shows the first 100 rows and a reproducible random sample of 100 (paging through the full file is not offered).
- **Excel:** only the first sheet is read (noted in the profile). Legacy `.xls` is not supported.
- Limits (configurable): 50 MB per file, 1,000,000 rows, 300 columns, 80 PDF pages, 180 s / 2 GB per run.
  `scripts/large_file_check.py` profiles and analyses files at these limits against an isolated server and fails if
  any run takes more than 70% of the time limit. Measured on an Apple-silicon laptop (macOS sandbox): a
  1,000,000-row Parquet file profiles in 12 s and every method finishes in 2–43 s; a 300-column file profiles in 6 s
  and prediction with all 299 features takes 54 s; a 20,000-row file with ten 8-level categorical columns takes 98 s,
  the slowest run (55% of the limit). In Docker (the default when it is running) the same check passes with
  the slowest run at 62 s (34% of the limit): the 1,000,000-row file profiles in 14 s, every method on it
  finishes in 4–44 s, and the 299-feature prediction uses 25 trees and 2 folds to stay within its budget.
  Prediction measures its own cost: a 10-tree forest is fitted on the training
  rows first, and the number of trees and cross-validation folds is chosen to fit half the time limit, so a slower
  machine uses fewer trees rather than timing out. Very large files are sampled to 30,000 rows (random forest; by
  class, keeping rare classes whole) or 300,000 (linear). Every reduction (rows, trees, folds, importance rows and
  shuffles, silhouette samples, points shown in charts) is stated in the results.

## Limitations and next steps

- Scanned PDFs (no text layer) are rejected — OCR is not included. Two-column pages, continued tables and sparse regression tables are handled (checked on the papers in `e2e/real_papers.json`), but complex tables can still be parsed imperfectly: numbers in scientific notation ("2.4 × 10⁻⁶"), headers spanning several column levels, and estimates printed inside text cells. Lines that cannot be lined up with their columns are left out and reported, not guessed.
- Only Python reproductions are generated; Stata/R scripts can be read as evidence but not executed.
- Supported reproduction models: OLS / linear probability, logit, group summaries. No fixed-effects panel estimators, IV, DiD or survey-design variance estimation yet.
- The offline assistant answers by locating passages and explaining recognized methods; it does not write free-form prose. A language model improves explanations but is optional.
- No user accounts or sharing: one shared password (or a sign-in proxy) protects an installation, and everyone who signs in sees every project.
- Reading sample sizes and star legends from prose is heuristic: unusual phrasings can be missed or misread, so every count and legend is shown with its quote, and a legend that was not found is marked as assumed.
- Consistency checks read numbers through the table parser, so a misread table can give a wrong flag. Every flag shows its cell and the N it used, and can be marked not applicable. A star finding is a **flag** only when the table's own text says the numbers under the coefficients are standard errors; anywhere else it is a note, so some real star errors appear only as notes. Known cases that still go wrong:
  - **False flags:** a sentence that names a table only to contrast it ("Unlike Table 5, Table 6 reports standard errors") is read as being about Table 5. Stars that test something other than zero ("the coefficient equals one", "difference from column 1") are checked as if they tested zero. Ratio wording the checker does not know ("eform coefficients", "Cox proportional hazards model" alone in a caption) leaves odds or hazard ratios checked as coefficients. A legend quoted in another table's body sentence can be taken as this table's.
  - **Missed or demoted:** a t-statistic mentioned for another row ("the last row reports the t-statistic for equality") turns a planted standard-error problem into a note. Unusual weighting sentences ("We did not weight counts; percentages use survey weights", "Neither counts nor percentages are weighted") can be read the wrong way round, so a weighted table is checked or an unweighted one is skipped. Count/N cells such as "12/40 (30.0)" are checked when the table parser lines them up, which it does not always do in PDFs.
- Pre-commitments are local. No timestamping service or registry is contacted, because nothing leaves the computer. To make a commitment's time verifiable, share its fingerprint with someone, or with a registry.
- The robustness sweep varies one choice at a time (no combinations), and only the choices the plan settled that apply to its data.
- Extensions cannot express a log transform, squared terms or weights yet. These are listed as differences from the reproduction.
- Known interface issues: a new paper project can say "Processing did not finish" while another project is still processing (reload the page once it is done). Focus after saving an approved plan waits up to 4 seconds for the new version, so on a very slow connection it stays where it was. In a robustness sweep where no variant changed anything, the run page puts that note under the table and repeats it on every row. Some dates and ranges still wrap mid-number on narrow phones (the reproducibility-exports header, the pre-commitment banner, "1st–99th percentile").
- Possible next steps: authors'-code output parsing for automatic comparison, more estimators, OCR, multi-sheet Excel, guide-to-plan linking for whole-paper reproduction as a sequence of runs.

---

## Project layout

```
backend/
  app/
    main.py, config.py, db.py, models.py, storage.py
    serve.py            production server (python -m app.serve) · web.py (security headers) · healthcheck.py
    access.py           who may use the app (this computer / password / sign-in proxy) · ratelimit.py
    logs.py             JSON/text logs, request log, secret masking · ops.py (readiness, storage use)
    backup.py           python -m app.backup create | verify | restore
    schema.py           upgrades the database on start (Alembic) · migrations/ (env.py, versions/0001_baseline.py …)
    routers/            projects (workspace, files, report) · papers · datasets · runs (plans, runs, compare,
                        variants, exports) · notes · auth (sign-in page, sign in/out, status)
    services/
      execution/        sandbox.py (backends + policy) · runner.py (run lifecycle) · codegen.py (safe codegen helpers)
                        · selfcheck.py (the isolation check in Settings & privacy)
      papers/           document · tables · walkthrough · supplements · glossary · assistant · guide · reproduction
                        · coverage · sample_flow · verdicts (two verdicts per value) · certificate (reproducibility
                        exports) · consistency (checks on printed numbers) · service
      datasets/         methods · questions · codegen · interpret · overrides (column-type corrections) · repairs
                        · sweep (robustness sweep) · service
      compare.py        run-vs-run diff of plan settings and values
      variants.py       decision variants (sensitivity runs) and their effects
      commitments.py    local pre-commitment: the record, its fingerprint, exposure and deviations
      extensions.py     replicate, then extend: a matched reproduction as a new dataset project
      report.py         project report (sections → printable page and Markdown)
      llm/              base (interface) · anthropic_provider · selection · limits (call budgets)
      plans.py, exports.py, common.py
    worker_scripts/     sandboxed profiling, PDF extraction and isolation-probe scripts
    samples/            seed.py + assets (fictional paper, simulated data, codebook, script)
  scripts/make_samples.py · worker_requirements.py (pins the worker image to uv.lock)
  tests/                safety · docker sandbox · papers · tables · datasets · API end to end
frontend/src/
  context.tsx           shared workspace summary, breadcrumbs, local display name, route helpers
  pages/                Home · Projects (paper studies / datasets) · Runs · Workspace · HowItWorks · System (settings)
                        · NewProject · RunPage · ComparePage · ReportPage · paper/* · dataset/*
  components/           Shell (sidebar, top bar, search, attention menu, start dialog) · ProjectHeader (editable title,
                        next-step bar) · PagePane (paper page beside values) · DecisionVariants · CompareWith · Notes
                        · ProjectRow · RunsTable · Sweep (robustness sweep)
                        · Evidence (labels + source viewer) · RunView · PlanCommon · charts · CodeView · DataTable · ui
  styles.css            design tokens and components (DM Sans + Manrope, bundled locally via @fontsource)
Dockerfile              the app's image: built UI + API, production settings · docker/entrypoint.sh · .dockerignore
compose.yaml            the app with its data volume and the host's Docker for run containers (make up)
worker/                 Dockerfile + requirements.txt (pinned from backend/uv.lock) for the container image runs use
scripts/build-worker.sh builds it as ors-worker:<hash of the recipe> (make worker-image)
e2e/run_through.py      browser run-through of both workflows (scripts/e2e.sh serves an isolated snapshot)
e2e/container_check.py  checks a running container (scripts/compose_check.sh deploys a throwaway one)
.github/workflows/      ci.yml: every push and pull request (tests, type-check, build, browser, container)
.claude/agents/         app-tester.md: brief for the independent tester used in the build → test → fix loop
```

## Logs, health and backups

- **Logs** go to standard error: readable text by default, one JSON object per line with `ORS_LOG_FORMAT=json` (the container's setting, so `docker compose logs app` feeds a log collector as is). The request log has one line per request: method, the route as a template (`/api/projects/{project_id}`, never the query string), status, duration, size, client address and a request id (`X-Request-ID`, echoed back). Never bodies, headers, cookies or file contents; the values of keys, tokens, secrets and passwords are masked in every line. Successful health checks are not logged.
- **Health:** `GET /api/health/live` (the process answers; the container's health check) and `GET /api/health/ready` (the database answers at the current schema, the data folder is writable, and its disk has at least `ORS_MIN_FREE_MB`, 500 MB, free; 503 with the names of what failed). Both answer without signing in and reveal nothing else.
- **Storage:** Settings & privacy → Storage and backups shows where the data is, what the app uses (projects, database, backups), the free space, and every project's size, largest first; it warns when the disk is nearly full.
- **Backups:** `python -m app.backup create [archive]` (`make backup`) writes one `.tar.gz` while the app keeps running: a consistent copy of the database (SQLite's online backup), every project's files and run outputs, and a manifest with each file's SHA-256 (`verify` checks an archive). Runs still in progress are recorded as not finished (run them again), without their partial outputs; earlier backups and the sign-in secrets are left out. Every file the database refers to must be readable, or the backup fails and names it; a backup that fails or is stopped leaves nothing behind, and one that would not fit on the disk is refused before it starts. By default it goes to `data/backups/`; **keep a copy elsewhere**, since a backup on the same disk does not survive the disk.
  - Restore with `python -m app.backup restore <archive> --data-dir <new empty folder>` (`make restore archive=… dir=…`), then start the app with `ORS_DATA_DIR` pointing there. It writes only into an empty folder, checks every file against the manifest before putting anything in place, refuses links and paths outside the folder, upgrades an archive from an older version, and refuses one from a newer version.
  - With Docker Compose:
    ```bash
    docker compose exec -u ors app python -m app.backup create /data/backups/today.tar.gz
    docker compose cp app:/data/backups/today.tar.gz .                     # off the server's volume
    chmod a+r today.tar.gz            # the app's user (uid 10001) must be able to read it when restoring
    # restore into a new installation (an empty volume), e.g. on another server:
    docker compose run --rm -v "$PWD/today.tar.gz:/restore.tar.gz:ro" app python -m app.backup restore /restore.tar.gz
    docker compose up -d
    ```
    Restoring needs an empty volume: to replace an installation's data on the same server, copy the backup off first, then `docker compose down -v` (this deletes the volume) before restoring. The restored installation uses `ORS_PASSWORD` or generates a new password. `make compose-check` does exactly this round trip and checks that every project and run came back.

## Changing the database schema

Edit `backend/app/models.py`, then run `make db-revision m="add notes.pinned"`: it brings your local database up to date and writes a migration in `backend/app/migrations/versions/` from the difference. Review it (SQLite changes go through Alembic's batch mode, which copies the table; foreign keys stay off while that happens, so rows that refer to it are kept), then restart the server, which applies it. `make test` fails while the models and the migrations differ.

## Testing

`make test` runs 261 backend tests (question coverage: subsets suggested and never applied, negations, lists, years and decades, impossible filters; data repairs decided once, pinned in plans and re-proposed when the data changes; the sample-flow ledger against papers with subgroups, removals and table counts; two verdicts per value: star legends in their common forms, tables without stars, robustness across variants; reproducibility exports filled from run records, never counting a failed run and never bundling the input data; consistency checks on printed tables: GRIM, n (%) cells, ranges and stars, table shapes that must not be flagged, and flags marked not applicable; pre-commitment: the fingerprint over the whole record, what had been seen, each run judged by the commitment in force when it started, deviations; robustness sweeps: the choices a plan offers, variants as plans of their own, conclusions judged only where a method has a direction; extensions of a reproduction: its estimator, rows and clustering carried over, and only from a matched estimate; access protection: this computer only, passwords, sessions, lockout, sign-in proxies, cross-site refusals, model-call limits; logs, readiness, storage use, and backups that restore into a working workspace or fail cleanly; schema migrations: upgrades keep every row and roll back completely on failure, older databases adopted, newer ones refused, models never drifting from the migrations; the app in its own container: host paths for run containers, the worker image built when missing, hardening headers; the Docker sandbox against a real container — network, filesystem, secrets, memory/time/process/file-size limits, library versions, cleanup and fallback — skipped when Docker is not running; table layouts from real journal PDFs, run comparison and variant families, decision sensitivity, notes, reports, data versions, column-type corrections and pinning, guide decisions carried into plans, upload validation, sandbox isolation and time limits, code-injection through hostile column names, secret isolation, quote verification, table parsing, Table 1/Table 2 reproduction and a deliberate discrepancy, all seven analysis methods in the sandbox, end-to-end API flows including approval gating, plan versioning, exports and deletion) and the frontend type-check.

**Continuous integration.** `.github/workflows/ci.yml` runs on every push and pull request, on Ubuntu, with no secrets (the offline assistant): the backend tests including the Docker sandbox (after building the worker image); the web app's type-check and build; the browser run-through and the accessibility check against the app served with production settings; and `scripts/compose_check.sh`, which builds the app's image and deploys it from `compose.yaml` on the fresh machine, where the app builds its own worker image, runs the samples (including the authors' code) in containers, and keeps its data across a restart and a recreated container. Screenshots and the server log are kept when the browser job fails. `make ci` runs the same checks on your machine (all but the accessibility check, which `e2e/a11y_check.py` runs against a server you start).

**Real papers.** `e2e/real_papers.json` lists open-access papers (PLOS ONE, Frontiers, MDPI, a scanned Census report) with what must be extracted from each: titles, table layouts, columns, and specific rows such as a sparse regression row whose values sit in columns 5 and 6. The PDFs are not stored in the repository; download them from their DOIs into a folder as `<key>.pdf` and run `ORS_BASE=http://127.0.0.1:8765 python3 scripts/real_papers_check.py <folder>` against an isolated server. It uploads each paper, checks it, and deletes the project again.

## Renaming

Change `ORS_APP_NAME` in `.env` (shown throughout the UI and in exports) and the fallback `name` and two-line sidebar `wordmark` in `frontend/src/brand.ts`; the `<title>` in `frontend/index.html` and the favicon are the only other places the name appears.

### How changes are tested

Each feature step is committed and then checked by an independent tester (`.claude/agents/app-tester.md`) that serves that exact commit with `scripts/snapshot-server.sh` (a git worktree, its own port and an empty workspace), runs the backend tests, the type-check and `e2e/run_through.py`, and explores the feature in a browser. Its verified findings are fixed in follow-up commits titled "fixes from independent testing".
