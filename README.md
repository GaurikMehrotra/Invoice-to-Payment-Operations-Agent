# Invoice-to-Payment Operations Agent

Multi-tenant accounts-payable operations: invoice intake, evidence-backed extraction (PDF text and Tesseract OCR),
Decimal validation, duplicate detection, three-way PO / goods-receipt matching, 21 exception categories, a persistent
workflow state machine, human approval with separation of duties, and **simulated** payment instructions.
An AI investigation agent (LangGraph) and an MCP server with five bounded tools assist reviewers; they never approve,
pay or close exceptions.

> **SIMULATED PAYMENT — NO MONEY TRANSFERRED.** This application never moves real money.

Built on Project 1's `integration-core` (pinned commit `c23148c`), see
[docs/architecture/PROJECT1_CORE_USAGE.md](docs/architecture/PROJECT1_CORE_USAGE.md).

## Stack
Python 3.12 · FastAPI · Pydantic v2 · SQLAlchemy 2 (async) · PostgreSQL 16 (RLS) · Alembic · Redis · LangGraph · MCP ·
Anthropic / OpenAI / OpenAI-compatible / Gemini / labelled demo provider · S3-compatible storage · Next.js 16 · React 19 · Tailwind 4 · Recharts.

## Quick start
See [docs/operations/LOCAL_SETUP.md](docs/operations/LOCAL_SETUP.md), then
[docs/operations/DEMO_WALKTHROUGH.md](docs/operations/DEMO_WALKTHROUGH.md).

```bash
make deps install migrate seed
make api      # terminal 1
make worker   # terminal 2
make web      # terminal 3 -> http://localhost:3000
```

Hosted demo on free tiers (Vercel, Render, Neon, Supabase Storage, optional Gemini):
[docs/operations/DEPLOYMENT.md](docs/operations/DEPLOYMENT.md).

## Layout
```
backend/ap_agent/   main, routers, services (intake, extraction, validation, duplicates, matching, exceptions,
                    workflow, approvals, payments, ai, agent, evaluation), models, adapters, security, mcp_server, worker, demo
backend/alembic/    migrations (schema, RLS, grants, immutability triggers)
frontend/           Next.js operations console
docs/               architecture/ and operations/
deploy/postgres/    local role/database init; docker-compose.yml for local dependencies
scripts/            demo_three_invoices.sh
```

## Documentation
Architecture: [System](docs/architecture/SYSTEM_ARCHITECTURE.md) · [Project 1 core usage](docs/architecture/PROJECT1_CORE_USAGE.md)
· [Domain model](docs/architecture/DOMAIN_MODEL.md) · [Workflow](docs/architecture/WORKFLOW_STATE_MACHINE.md)
· [AI agent](docs/architecture/AI_AGENT_DESIGN.md) · [MCP tools](docs/architecture/MCP_TOOL_CONTRACTS.md)
· [Approval & payment safety](docs/architecture/APPROVAL_AND_PAYMENT_SAFETY.md) · [Extraction](docs/architecture/DOCUMENT_EXTRACTION.md)

Operations: [Local setup](docs/operations/LOCAL_SETUP.md) · [Hosted demo deployment](docs/operations/DEPLOYMENT.md)
· [AI providers](docs/operations/AI_PROVIDER_CONFIGURATION.md)
· [Demo walkthrough](docs/operations/DEMO_WALKTHROUGH.md) · [Known limitations](docs/operations/KNOWN_LIMITATIONS.md)

Tax checks are tenant-configured rules, not legal or tax advice.
