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
