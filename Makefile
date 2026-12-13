# Local development helpers. Run from the repository root.
BACKEND := backend
PY := cd $(BACKEND) && uv run

.PHONY: deps install migrate seed seed-three demo-reset api worker mcp-http web web-build typecheck test-db test test-unit e2e

deps:            ## Postgres 16 + Redis (add --profile scan for ClamAV)
	docker compose up -d postgres redis

install:
	cd $(BACKEND) && uv sync
	cd frontend && npm ci

migrate:
	$(PY) alembic upgrade head

seed:            ## demo org + users + master data + all 15 scenarios
	$(PY) python -m ap_agent.demo.seed --invoices all

seed-three:      ## demo org + the three-invoice demo (A clean, B PO mismatch, C duplicate)
	$(PY) python -m ap_agent.demo.seed --invoices three

demo-reset:      ## development only: drop all data
	$(PY) python -m ap_agent.demo.reset --yes
	$(PY) alembic upgrade head

api:
	$(PY) uvicorn ap_agent.main:app --port 8000 --reload

worker:
	$(PY) python -m ap_agent.worker

mcp-http:
	$(PY) python -m ap_agent.mcp_server --transport http

web:
	cd frontend && npm run dev

web-build:
	cd frontend && npm run build

typecheck:
	cd frontend && npm run typecheck

test-db:         ## one-time: create the separate test database (needs a PostgreSQL superuser; docker: make deps first)
	docker compose exec -T postgres psql -U postgres -c "CREATE DATABASE ap_agent_test OWNER ap_owner" || \
	  psql -U postgres -c "CREATE DATABASE ap_agent_test OWNER ap_owner"

test:            ## full backend suite: unit + API integration against ap_agent_test (wiped and re-seeded each run)
	cd $(BACKEND) && uv run pytest -q

test-unit:       ## unit tests only (no database needed)
	cd $(BACKEND) && uv run pytest -q tests/test_unit_domain.py tests/test_unit_ai.py

e2e:             ## browser end-to-end check; needs api + worker + built web running on seeded demo data
	cd frontend && node e2e/smoke.cjs
