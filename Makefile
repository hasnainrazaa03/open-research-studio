# Open Research Studio — common tasks. Requires: uv (Python), Node.js 20+ and npm.
.PHONY: setup setup-anthropic dev run build test e2e samples worker-image worker-requirements clean-data \
        ci db-revision backup restore image up down compose-check

setup:            ## Install backend (Python 3.12 via uv) and frontend dependencies
	cd backend && uv sync
	cd frontend && npm install
	@test -f .env || cp .env.example .env
	@if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then ./scripts/build-worker.sh; \
	else echo "Docker is not running: skipped the worker image. Runs use the macOS sandbox (or a separate process) until you start Docker and run 'make worker-image'."; fi

setup-anthropic:  ## Also install the optional Anthropic SDK
	cd backend && uv sync --extra anthropic

dev:              ## API on :8000 (auto-reload) + web app on :5173
	./scripts/dev.sh

build:            ## Build the web app into frontend/dist
	cd frontend && npm run build

run: build        ## Single process with production settings: API + built web app on http://127.0.0.1:8000
	cd backend && .venv/bin/python -m app.serve

e2e:              ## Browser run-through + accessibility check on an isolated snapshot of HEAD (Python Playwright + Chrome)
	./scripts/e2e.sh

test:             ## Backend tests + frontend type-check
	cd backend && .venv/bin/python -m pytest -q
	cd frontend && npx tsc -b

ci: worker-image test build e2e compose-check  ## Everything CI checks (.github/workflows/ci.yml), on this machine
	@cd backend && uv lock --check

samples:          ## Regenerate the bundled sample paper/data (already committed)
	cd backend && .venv/bin/python scripts/make_samples.py

worker-image:     ## Build the Docker image runs use when Docker is running (needed to run authors' uploaded code)
	./scripts/build-worker.sh

worker-requirements: ## Re-pin worker/requirements.txt to backend/uv.lock (after changing backend dependencies)
	cd backend && .venv/bin/python scripts/worker_requirements.py

db-revision:      ## Write a schema migration from model changes: make db-revision m="add notes.pinned"
	@test -n "$(m)" || { echo 'Describe the change: make db-revision m="add notes.pinned"'; exit 1; }
	cd backend && .venv/bin/python -c "from app.schema import upgrade_database; upgrade_database()" \
	  && .venv/bin/alembic revision --autogenerate -m "$(m)"

backup:           ## Back up the data folder (the app may keep running): make backup [out=path.tar.gz]
	cd backend && .venv/bin/python -m app.backup create $(if $(out),"$(abspath $(out))",)

restore:          ## Restore a backup into an EMPTY folder: make restore archive=x.tar.gz dir=/path/to/new-data
	@test -n "$(archive)" -a -n "$(dir)" || { echo 'Usage: make restore archive=<backup.tar.gz> dir=<new empty folder>'; exit 1; }
	cd backend && .venv/bin/python -m app.backup restore "$(abspath $(archive))" --data-dir "$(abspath $(dir))"

image:            ## Build the app's container image (web app + API) as open-research-studio:local
	docker build -t open-research-studio:local .

up:               ## Run the app with Docker Compose on http://127.0.0.1:8000 (data in the ors-data volume)
	docker compose up -d --build
	@echo "Starting on http://127.0.0.1:8000. On a new server the worker image builds first (a few minutes)."

down:             ## Stop the Compose app (its data volume is kept)
	docker compose down

compose-check:    ## Check the container setup end to end on a throwaway project, volume and port (8790)
	./scripts/compose_check.sh

clean-data:       ## Delete ALL local projects, files and runs (./data)
	rm -rf data
