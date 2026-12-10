# System architecture

Project 2 is an accounts-payable operations application: intake → extraction → validation → duplicate detection →
three-way matching → exceptions → human approval → **simulated** payment instruction. It consumes Project 1's
`integration-core` package (pinned by commit) for tenancy, authorization, correlation, connectors, sync, security and
webhooks. Project 1 is not modified.

```
 Browser (Next.js, frontend/) ──HTTP/JSON──▶ FastAPI (ap_agent.main) ──▶ PostgreSQL 16 (RLS, constraints, triggers)
                                              │   ▲                          ▲
 MCP clients ──stdio / streamable HTTP──▶ ap_agent.mcp_server ──(5 tools)──┤
                                              │                            │
 Worker (ap_agent.worker) ◀── task queue in PostgreSQL (SKIP LOCKED) ──────┘
   ├─ processing: scan → extract (pdfplumber / Tesseract OCR) → validate + duplicates → match → request approval
   ├─ procurement sync (integration_core CsvSourceConnector → ProcurementTarget)
   ├─ mailbox intake, sweeper (deadlines, lease recovery, approval expiry)
   └─ payment submit → FinanceSimulatorTarget (simulated finance system; no money moves)
 Redis: rate limiting only (PostgreSQL fallback).   Local object store: integration_core LocalObjectStore (var/objects).
```

## Components

| Layer | Location | Notes |
|---|---|---|
| API | `backend/ap_agent/main.py`, `routers/` | 91 operations, error envelope `{"error":{code,message,details,correlation_id}}`, `/healthz`, `/readyz`, `/metrics` |
| Domain services | `backend/ap_agent/services/` | Deterministic code owns every state change |
| Models / migrations | `backend/ap_agent/models/`, `backend/alembic/` | `0001_schema`, `0002_rls_grants_immutability` |
| Adapters | `backend/ap_agent/adapters/` | audit sink, credential resolver, replay guard / dead letters, metrics |
| AI | `services/ai/`, `services/agent/` | provider abstraction, gateway (budgets, redaction, logging), LangGraph investigation |
| MCP | `backend/ap_agent/mcp_server.py` | exactly five tools (see MCP_TOOL_CONTRACTS.md) |
| Worker | `backend/ap_agent/worker.py` | durable outbox-style jobs, leases, retries with integration_core RetryPolicy |
| Frontend | `frontend/` | Next.js 16 / React 19 / Tailwind 4 / React Query / Recharts; ~38 routes |

## Tenancy and security
* Every tenant table has `org_id`, `ENABLE` + `FORCE ROW LEVEL SECURITY`, policy on `current_setting('app.current_org')`.
  The runtime role `ap_app` is `NOSUPERUSER NOBYPASSRLS` and does not own tables; migrations run as `ap_owner`.
* Each request opens one transaction, binds `SET LOCAL app.current_org`, and enters `integration_core.tenant_scope`.
  Membership is verified before binding (`X-Org-Id` header).
* Authorization: `integration_core.RoleMatrixAuthorizer` + `require` over a role → permission matrix
  (`security/rbac.py`). Tenant roles can be customised per organization.
* Auth: Argon2 passwords, short-lived JWT access tokens + rotating opaque refresh tokens (hash stored), API tokens
  for MCP/agents (hash stored, scoped, revocable).
* Credentials: stored encrypted with `integration_core.security.FernetEncryptionProvider` (key rotation via
  `AP_ENCRYPTION_KEYS`), only a fingerprint is ever returned. Ordinary JSON settings never hold secrets.
* Audit: append-only `audit_events` with a per-tenant hash chain (advisory lock per tenant), verifiable via
  `/api/audit/verify`. Workflow events, approval decisions, invoice versions and corrections are immutable (triggers).
* Correlation ids flow from `X-Correlation-Id` (validated) through logs, audit, workflow events, AI and MCP records.

## Processing model
The worker claims jobs with `FOR UPDATE SKIP LOCKED`, and each pipeline step commits in its own transaction, so a
crash resumes from the last committed state. Jobs are enqueued in the same transaction as the business change that
needs them. Per-state deadlines and lease expiry are enforced by the sweeper.
