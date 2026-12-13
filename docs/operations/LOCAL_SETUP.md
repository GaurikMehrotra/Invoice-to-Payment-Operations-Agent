# Local setup

Prerequisites: Python 3.12 and [uv](https://docs.astral.sh/uv/), Node 20+, Docker (or local PostgreSQL 16 + Redis 7),
Tesseract OCR (`apt-get install tesseract-ocr` / `brew install tesseract`). Git access to the pinned Project 1 commit.

```bash
cp .env.example backend/.env
cp frontend/.env.example frontend/.env.local
make deps        # postgres:16 (creates ap_owner / ap_app roles and the ap_agent DB) + redis
make install     # uv sync (backend, from uv.lock) + npm ci (frontend, from package-lock.json)
make migrate     # alembic upgrade head (as ap_owner): schema, RLS, grants, immutability triggers
make seed        # labelled DEMO org, users, policies, master data and all 15 scenarios
```

Run in three terminals: `make api` (http://localhost:8000, OpenAPI at /docs), `make worker`, `make web`
(http://localhost:3000). Optional: `make mcp-http`, and ClamAV with `docker compose --profile scan up -d` plus
`AP_SCANNER=clamav`.

Without Docker, create the roles yourself using `deploy/postgres/init.sql`.

The seed prints a demo MCP API token and webhook secret; they exist only in the demo organization and are printed
once (only hashes / encrypted values are stored).

## Tests

```bash
make test-db     # once: creates ap_agent_test (separate from the development database)
make test        # backend: unit tests + API integration tests (pytest)
make test-unit   # unit tests only, no database
make typecheck   # frontend TypeScript check
make e2e         # browser end-to-end check (Playwright); run against a freshly seeded stack, it approves invoice A
```

The integration suite refuses to run against a database not named `ap_agent_test`. Each run wipes it, migrates it,
seeds the demo organization with all 15 scenarios, drives the FastAPI app in-process and runs queued worker tasks
explicitly. It needs PostgreSQL, Redis and Tesseract, like the application. No network access or AI API key is needed:
AI provider behaviour is tested with stubbed clients.

Coverage: money parsing and rounding, workflow transition rules, RBAC and separation of duties, tenant isolation
(application checks and PostgreSQL RLS), the 15 scenario outcomes, upload / webhook (signature, staleness, replay) /
mailbox intake, duplicates, OCR, prompt-injection handling, approval → simulated payment, payment and audit
immutability triggers, approval invalidation on correction, the five MCP tools and their limits, API-token
revocation, the investigation agent, refusal-versus-technical-error handling in the AI gateway, evaluation and
dashboards. `frontend/e2e/smoke.cjs` logs in as five roles, opens every screen and list-to-detail page, runs an AI
investigation, uploads a file, approves invoice A and waits for the simulated payment.
