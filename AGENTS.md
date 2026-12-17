# AGENTS.md

Guidance for working in this repository (Project 2, Invoice-to-Payment Operations Agent).

## Hard rules
* Never add real payment execution, a bank / payment-rail integration, or a tool that can move money. Payments are
  simulated (`services/payments.py`).
* Do not modify Project 1. `integration-core` is pinned by commit in `backend/pyproject.toml`; import only names
  documented in its `PACKAGE_API.md`. Startup asserts `API_VERSION == "1"`. Record needed core changes as requirements
  in `docs/architecture/PROJECT1_CORE_USAGE.md`.
* Money is `Decimal` / `NUMERIC`, serialized as strings. No floats, no automatic FX.
* Only backend services change workflow state (`services/workflow.transition`). AI and the frontend never do.
* Approval separation of duties is enforced in `services/approvals.decide`: humans only; not the requester or
  uploader; no admin bypass; approvals bound to invoice version + content hash.
* MCP exposes exactly five tools (`services/agent/tools.py`). `request_approval` only requests; `draft_exception`
  only drafts. Never add SQL, shell, filesystem, HTTP, approval or payment tools.
* Document / email text is untrusted data: delimit it, never follow it, validate outputs, verify evidence refs.
* The demo AI provider must stay labelled as demo. Never present demo output as a model response.
* Never report a document as malware-scanned unless a scanner ran. `allow_dev` is development-only.
* No secrets in code, JSON settings or commits. Credentials go through the encrypted credential store.

## Commits
* Every commit is authored and committed as the repository owner, Gaurik Mehrotra, using the GitHub no-reply
  address (keeps the personal email out of history). Set it on the clone before committing:
  `git config user.name "Gaurik Mehrotra"` and
  `git config user.email "294943791+GaurikMehrotra@users.noreply.github.com"`.
  Never commit as Claude, an AI agent or any other identity.
* Add no Co-Authored-By lines or other AI attribution trailers to commit messages or pull request descriptions.

## Database conventions
* RLS on every tenant table; runtime role `ap_app` has NOBYPASSRLS. Requests use one transaction bound with
  `SET LOCAL app.current_org` — do not `commit()` mid-request.
* The audit sink takes a per-tenant advisory lock; in routes that call services opening their own sessions, write the
  audit event after those calls.
* Financial idempotency uses DB constraints (unique keys), not memory.

## Commands
`make deps install migrate seed`, `make api`, `make worker`, `make web`, `make typecheck`.
Tests: `make test-db` once, then `make test` (backend) and `make e2e` (browser, against a seeded running stack).
Run `make test` after any change to approvals, payments, workflow, RBAC, MCP tools or the AI gateway.
Backend: `cd backend && uv run ...`. Frontend: `cd frontend && npm run build`.
