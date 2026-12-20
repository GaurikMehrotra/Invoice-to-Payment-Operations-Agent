# Invoice-to-Payment Operations Agent

**An AI-assisted accounts-payable workflow that transforms unstructured invoices into validated, evidence-backed,
approval-ready payment instructions.**

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-backend-009688?logo=fastapi&logoColor=white)
![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL-16%20%C2%B7%20RLS-4169E1?logo=postgresql&logoColor=white)
![Next.js 16](https://img.shields.io/badge/Next.js-16-000000?logo=nextdotjs&logoColor=white)
![Payments: simulated](https://img.shields.io/badge/payments-simulated%20only-orange)

> [!IMPORTANT]
> **SIMULATED PAYMENT — NO MONEY TRANSFERRED.** This application has no bank, card or payment-rail integration.
> Approved invoices produce a *payment instruction* that is submitted to an internal finance simulator. All demo data
> is synthetic. This is a portfolio / reference implementation, not a production financial platform.

**Live demo:** [web app](https://invoice-to-payment-operations-agent.vercel.app) ·
[API health](https://ap-agent-api-sy78.onrender.com/healthz) — hosted on free tiers, so the first request after an idle
period can take up to about a minute. Demo users and the shared demo password are listed in
[DEMO_WALKTHROUGH.md](docs/operations/DEMO_WALKTHROUGH.md). The hosted demo runs the AI layer in its labelled
deterministic demo mode unless a provider key is configured.

---

## Contents

[Overview](#overview) · [Screenshots](#screenshots) · [Core capabilities](#core-capabilities) ·
[AI vs deterministic](#where-ai-is-used--and-where-it-is-not) · [Architecture](#architecture) ·
[Invoice lifecycle](#invoice-lifecycle) · [End-to-end workflow](#end-to-end-workflow) ·
[Human-in-the-loop safety](#human-in-the-loop-financial-safety) · [MCP & bounded agent](#mcp-and-bounded-agent-design) ·
[Reliability & security](#reliability-and-security) · [Testing](#evaluation-and-testing) ·
[Demo walkthrough](#demo-walkthrough) · [Quick start](#installation-and-quick-start) ·
[Limitations](#known-limitations-and-roadmap) · [Documentation](#documentation)

## Overview

Accounts-payable teams receive invoices as PDFs, scans and e-mail attachments, each supplier with its own layout.
Before anything is paid, someone has to read the document, check the arithmetic and tax, confirm the supplier, find
the purchase order and goods receipt, catch duplicates, and get the right person to approve it. Mistakes here are
expensive: duplicate payments, paying for goods never received, paying a blocked supplier, or approving your own
invoice.

This project automates the *preparation* of that work and keeps people in charge of the *decisions*:

- **AI interprets documents and explains exceptions** — schema-constrained field extraction from variable layouts,
  and evidence-cited investigation summaries.
- **Deterministic logic validates financial information** — `Decimal` arithmetic, tax rules, supplier identity,
  duplicate decisions and three-way matching are ordinary code with tenant-configured tolerances.
- **Explicit workflow states control processing** — a 20-state machine with an allowed-transition table, optimistic
  locking and an immutable event log.
- **Human authorization governs consequential actions** — approvals are made by authenticated humans under enforced
  separation of duties.
- **Audit trails preserve accountability** — every security-relevant and financial action is written to an
  append-only, hash-chained audit log.
- **The agent never performs payment execution** — it has no tool that can approve, reject, pay or change invoice
  values, and the application has no money-moving code path at all.

## Screenshots

All screenshots were captured from the application running locally on the seeded synthetic demo organization
(AI layer in labelled demo mode).

| | |
|---|---|
| **Operations dashboard** — work queues, approvals inbox, newest exceptions<br>![Operations dashboard](docs/assets/screenshots/01-operations-dashboard.png) | **Invoice upload** — PDF/PNG/JPEG/TIFF, hashed and type-checked by content<br>![Invoice upload](docs/assets/screenshots/02-invoice-upload.png) |
| **Extracted fields with evidence** — each value cites its source text and page; low confidence is flagged for review<br>![Extracted fields with evidence](docs/assets/screenshots/03-extracted-fields-with-evidence.png) | **Three-way PO / receipt match** — ordered vs received vs invoiced, tolerance policy shown<br>![Three-way match](docs/assets/screenshots/04-three-way-po-receipt-match.png) |
| **Deterministic exceptions** — category, severity, blocking flag, evidence and next step<br>![Exceptions](docs/assets/screenshots/05-deterministic-exceptions.png) | **AI exception investigation** — facts, deterministic results and unconfirmed hypotheses, each citing evidence ids<br>![AI investigation](docs/assets/screenshots/06-ai-exception-investigation.png) |
| **Duplicate detection** — confirmed duplicate by business key, routed to a human<br>![Duplicate detection](docs/assets/screenshots/07-duplicate-detection.png) | **Human approval decision** — bound to invoice version, with risk summary and server-side checks<br>![Approval decision](docs/assets/screenshots/08-human-approval-decision.png) |
| **Simulated payment instruction** — created only after approval, submitted idempotently to the simulator<br>![Simulated payment](docs/assets/screenshots/09-simulated-payment-instruction.png) | **Hash-chained audit trail** — append-only log with chain verification<br>![Audit trail](docs/assets/screenshots/10-hash-chained-audit-trail.png) |

## Core capabilities

| Capability | What it does | Why it matters | Status |
|---|---|---|---|
| **Ingestion** | Upload API/UI, signed webhook endpoint (signature, staleness and replay checks) and a mailbox-directory poller. Files are size-limited, type-detected by content, SHA-256 hashed and stored in local or S3-compatible storage. | One controlled entry point for every channel; identical files are recognised immediately. | Implemented (mailbox reads a local directory, not a live IMAP server) |
| **AI-assisted extraction** | PDF text layer (pdfplumber / pypdfium2) or Tesseract OCR → schema-constrained model extraction → Pydantic validation → evidence verification against page text (`p<page>:l<line>` ids). Unverified values have their confidence capped and are flagged for review. | Handles heterogeneous layouts without trusting the model blindly. | Implemented (live model quality not measured; see [Testing](#evaluation-and-testing)) |
| **Deterministic validation** | `Decimal`-only line, subtotal, tax and total arithmetic with per-currency minor units and tenant rounding rules; required fields, dates, currency, tenant-configured tax rates, supplier resolution. | Financial correctness never depends on a model. | Implemented (tax checks are tenant-configured rules, not legal or tax advice) |
| **Duplicate detection** | Confirmed duplicates by identical document hash or business key (supplier + normalized invoice number + billing entity), claimed through a UNIQUE constraint; *potential* duplicates by a weighted, explainable score. | Prevents double payment, including from concurrent uploads. Potential duplicates go to a human, never auto-rejected. | Implemented |
| **Three-way matching** | Invoice vs purchase order vs goods receipts, pairing lines only by printed PO line reference, SKU or exact normalized description; tenant price / quantity / amount tolerances; over-receipt policy. | Catches price variance, over-billing and unreceived goods. An AI line suggestion, if stored, is advisory only. | Implemented |
| **Exception management** | 21 categories (e.g. `amount_mismatch`, `duplicate_invoice`, `missing_goods_receipt`, `blocked_supplier`, `malware_scan_blocked`), each with severity, blocking flag, evidence and recommended action; work queues; human resolve / dismiss / reopen. | Every hold has a concrete, explainable reason. AI may only *draft* an exception. | Implemented |
| **Approval & separation of duties** | Tenant approval policies (amount conditions, approver roles, multi-approver, expiry), approval limits, version binding, invalidation on change. | The core financial control. See [Human-in-the-loop safety](#human-in-the-loop-financial-safety). | Implemented |
| **Payment instruction** | After required approvals, the worker prepares a payment instruction and submits it through a connector to the **finance simulator** with integration-core retries and idempotency keys. | Demonstrates the hand-off without moving money. | **Simulated** by design |
| **Audit & observability** | Hash-chained audit log with verification endpoint; workflow event history; AI invocation records (provider, mode, tokens, cost, latency, status); MCP tool-call log; Prometheus metrics; operations, finance, AI-cost and workflow-latency dashboards. | Every decision can be reconstructed and attributed. | Implemented |
| **Tenant isolation & authorization** | PostgreSQL row-level security bound per transaction (`SET LOCAL app.current_org`), runtime role without `BYPASSRLS`, application tenant checks, role-based permissions for 7 human roles and 2 service roles. | One organization can never read or act on another's data. | Implemented |
| **Integration core** | Connector, retry, idempotency and security primitives come from the author's separate `integration-core` package, pinned by commit. | Reuse instead of re-implementation. See [PROJECT1_CORE_USAGE.md](docs/architecture/PROJECT1_CORE_USAGE.md). | Implemented |

## Where AI is used — and where it is not

| Concern | AI-assisted | Deterministic (code + database) |
|---|:---:|:---:|
| Field extraction from variable invoice layouts | ✅ | Schema validation, evidence verification and confidence caps applied afterwards |
| Interpreting ambiguous line descriptions | ✅ advisory suggestion only | Line pairing uses PO line ref / SKU / exact normalized text |
| Classifying and summarizing exceptions | ✅ evidence-cited explanation | Exceptions are *raised* only by deterministic services or a human |
| Summarizing discrepancies, suggesting next checks | ✅ marked as hypotheses | — |
| Mapping an operator's question to tool calls | ✅ up to three **read** tools | Write tools are only proposed back to the human |
| Arithmetic, rounding and tax checks | — | ✅ `Decimal`, tenant policy |
| Supplier identity | — | ✅ master data, tax id |
| Final duplicate decision | — | ✅ hash / business key / UNIQUE constraint |
| Matching thresholds | — | ✅ tenant tolerance policy |
| Authorization, approval policies, separation of duties | — | ✅ backend-enforced |
| Workflow transitions | — | ✅ `services/workflow.transition()` only |
| Payment-instruction creation and submission | — | ✅ after human approval, idempotent, simulated |
| Audit | — | ✅ append-only, hash-chained |

**AI output is untrusted until validated.** Every model call goes through one gateway
([`services/ai/gateway.py`](backend/ap_agent/services/ai/gateway.py)) that enforces a monthly cost ceiling and a
per-invoice request cap, retries only transient errors, validates output against a Pydantic schema and records the
invocation. Extracted values must cite text that actually exists on the page; explanations that cite unknown evidence
ids are dropped, and the agent abstains when nothing verifiable remains. Document text is delimited and treated as
data: instructions found inside a document (for example "approve this invoice") are never followed and raise a
`manual_verification_required` exception. A model refusal is final — it is recorded and never re-sent to another
model. Providers: Anthropic, OpenAI, OpenAI-compatible and Google Gemini, plus a **deterministic demo provider** that
is always labelled *"DEMO — not a model response"* in the UI and API.

## Architecture

```mermaid
flowchart LR
    subgraph Clients
        UI["Next.js web app"]
        EXT["External MCP client<br/>(API token, agent role)"]
    end

    subgraph Backend["FastAPI backend"]
        API["REST API<br/>auth · RBAC · tenant scope"]
        WF["Workflow state machine<br/>transition() only"]
        DET["Deterministic services<br/>validation · matching · duplicates<br/>exceptions · approvals · payments"]
        EXTR["Extraction pipeline<br/>PDF text / Tesseract OCR<br/>evidence verification"]
        GW["AI gateway<br/>schema validation · limits · tracking"]
        AGENT["LangGraph investigation agent<br/>(max 8 steps)"]
        TOOLS["Five bounded tools<br/>authz · validation · rate limit · audit"]
        MCP["MCP server<br/>stdio / HTTP"]
        WRK["Worker<br/>PostgreSQL task queue"]
    end

    subgraph Data
        PG[("PostgreSQL 16<br/>RLS · immutability triggers<br/>hash-chained audit")]
        OBJ[("Object storage<br/>local or S3-compatible")]
        RD[("Redis (optional)<br/>rate limits")]
    end

    LLM["Model provider<br/>Anthropic · OpenAI · Gemini<br/>or labelled demo provider"]
    SIM["Finance simulator<br/>NO MONEY MOVES"]

    UI --> API
    EXT --> MCP --> TOOLS
    API --> DET --> WF
    API --> AGENT --> TOOLS --> DET
    WRK --> EXTR --> GW --> LLM
    AGENT --> GW
    WRK --> DET
    WRK -->|"after human approval"| SIM
    DET --> PG
    WF --> PG
    EXTR --> OBJ
    TOOLS --> RD
```

Request handling, the worker and the MCP server all share the same service layer, so the same rules apply whichever
path an action takes. Details: [SYSTEM_ARCHITECTURE.md](docs/architecture/SYSTEM_ARCHITECTURE.md).

## Invoice lifecycle

The states below are the exact values from
[`services/workflow.py`](backend/ap_agent/services/workflow.py). Only `transition()` changes state; it checks the
allowed-transition table, uses optimistic locking and appends an immutable `workflow_events` row plus an audit event.

```mermaid
stateDiagram-v2
    direction TB
    [*] --> received
    received --> scan_pending
    scan_pending --> extracting
    scan_pending --> scan_blocked: infected / policy block
    scan_blocked --> scan_pending: re-scan
    extracting --> extracted
    extracting --> extraction_failed: unreadable
    extraction_failed --> extracting: retry
    extraction_failed --> exception_hold
    extracted --> validated
    extracted --> validation_failed
    validation_failed --> exception_hold
    validated --> matching
    matching --> matched
    matching --> exception_hold: blocking findings
    matched --> pending_approval: no blocking exceptions
    matched --> exception_hold
    exception_hold --> matching: after human resolution
    exception_hold --> pending_approval
    exception_hold --> rejected
    pending_approval --> approved: human approver(s)
    pending_approval --> rejected: human approver
    pending_approval --> approval_expired
    pending_approval --> exception_hold: put on hold
    approval_expired --> pending_approval: re-request
    approved --> payment_instruction_prepared
    payment_instruction_prepared --> payment_instruction_submitted
    payment_instruction_prepared --> failed
    payment_instruction_submitted --> completed
    payment_instruction_submitted --> exception_hold: finance system failure
    failed --> extracting: retry
    failed --> exception_hold
    rejected --> [*]
    completed --> [*]
    cancelled --> [*]
```

Not drawn, for readability: most non-terminal states can also go to `cancelled`; a correction to a material field
returns the invoice to `extracted` as a new version (invalidating outstanding approvals); `scan_pending`, `extracting`
and `matching` can go to `failed` when their deadline passes (10 / 15 / 10 minutes), where the sweeper retries them.
The full table is in [WORKFLOW_STATE_MACHINE.md](docs/architecture/WORKFLOW_STATE_MACHINE.md).

## End-to-end workflow

| # | Step | Performed by |
|---|---|---|
| 1 | **Intake** — upload, webhook or mailbox; size and content-type checks; SHA-256; stored original; `received` | Deterministic |
| 2 | **Scan** — malware-scanner integration point (ClamAV). Without a scanner the status is `unavailable` and is never reported as scanned | Deterministic |
| 3 | **Normalize** — PDF text layer, or Tesseract OCR for images and scanned pages | Deterministic |
| 4 | **Extract** — schema-constrained field and line extraction, then evidence verification against page text | **AI-assisted**, verified deterministically |
| 5 | **Validate** — arithmetic, tax, dates, currency, required fields, supplier resolution | Deterministic |
| 6 | **Duplicates & three-way match** — hash, business key, weighted signals; PO and goods-receipt comparison with tolerances | Deterministic |
| 7 | **Exceptions & investigation** — deterministic findings place the invoice on `exception_hold`; the agent can explain them with cited evidence and draft (not open) an exception | Deterministic findings, **AI-assisted** explanation |
| 8 | **Approval** — approval is requested automatically for a clean, matched invoice; an authorized human approves or rejects | **Human**, rules enforced by backend |
| 9 | **Simulated payment instruction** — prepared and submitted idempotently to the finance simulator; every step audited | Deterministic, **simulated** |

## Human-in-the-loop financial safety

**Why the agent cannot move money.** There is no bank, card or payment-rail code anywhere in the repository. The
payment instruction table has a CHECK constraint that keeps `simulated` true and a trigger that makes its financial
fields immutable. The agent's toolset contains no approval, rejection, resolution, payment or value-editing tool.

**Approval authorization** ([`services/approvals.py`](backend/ap_agent/services/approvals.py)):

- Only an authenticated human principal can decide; agents, connectors, workers and the MCP server cannot.
- The **uploader** and the **requester** of an invoice cannot approve it.
- The approver must hold one of the policy's approver roles and an approval limit that covers the amount, in the
  same currency (no FX conversion).
- Administrators get no bypass: `org_admin` does not carry the approval permission.
- Multi-approver policies require distinct people (also enforced by a partial unique index).
- A decision is valid only for the exact invoice version and content hash it was requested for; any material change
  invalidates outstanding approvals.
- Approval can only be requested for a matched invoice with no open blocking exceptions.

**Roles.** `ap_clerk`, `ap_reviewer`, `finance_approver`, `finance_admin`, `org_admin`, `auditor`, `viewer` (human);
`agent`, `connector` (service). The UI reflects permissions, but every rule is enforced on the server.

**Rejected or ambiguous cases.** Rejection requires a reason code and a comment and is terminal; the business-key
claim is released so a corrected re-submission is not blocked as a duplicate. Reviewers can also request changes or
put a request on hold. Potential duplicates and low-confidence extractions are always routed to a person.

**Recording downstream actions.** Preparation, submission, simulator reference, attempts and failures are stored on
the instruction, in the workflow history and in the audit log. A failed submission can be retried only from the
`failed` status.

**Duplicate-execution prevention.** One instruction per invoice (unique `invoice_id`), a unique idempotency key per
instruction, and the simulator deduplicates by idempotency key (`ON CONFLICT DO NOTHING`). Worker tasks use a dedupe
index, so a retried or concurrent job cannot create a second instruction.

More: [APPROVAL_AND_PAYMENT_SAFETY.md](docs/architecture/APPROVAL_AND_PAYMENT_SAFETY.md).

## MCP and bounded agent design

The MCP server ([`mcp_server.py`](backend/ap_agent/mcp_server.py), stdio or HTTP on `:8765/mcp`) and the LangGraph
agent share **exactly five tools** ([`services/agent/tools.py`](backend/ap_agent/services/agent/tools.py)); tests assert
that the registry contains no more.

| Tool | Input | Output | Effect |
|---|---|---|---|
| `get_invoice` | exactly one of `invoice_id` or `reference` (`INV-NNNNNN`) | header, lines, state, duplicate / match status, risk, open exceptions | Read-only |
| `find_purchase_order` | exactly one of `po_number` or `invoice_id` | PO with lines and received quantities | Read-only |
| `compare_receipt` | `invoice_id` | latest deterministic three-way match result and tolerance policy | Read-only |
| `draft_exception` | `invoice_id`, `category` (one of the 21), `description`, `evidence_refs` (must exist in the invoice's evidence), `idempotency_key` | draft exception id | Creates a **draft** with no workflow effect until a human confirms it |
| `request_approval` | `invoice_id`, optional `note`, `idempotency_key` | approval request id, required approvals, approver roles, expiry | **Requests** approval; can never approve or reject |

Every call passes through one `invoke()` path that enforces: an authenticated principal (MCP API tokens are stored
hashed and can only carry the `agent` role), tenant scope, RBAC permission `mcp.<tool>`, strict Pydantic input
validation with unknown fields rejected, per-principal rate limiting (Redis with a PostgreSQL fallback), a timeout,
idempotency keys for the two write tools, argument redaction, and an `MCPToolCall` row plus audit event for every
attempt — including denials.

**Never exposed:** SQL, shell, filesystem, arbitrary HTTP, approval decisions, payment execution, administration.

**Investigation graph** ([`services/agent/investigation.py`](backend/ap_agent/services/agent/investigation.py)):
`gather → evidence → explain → verify → propose → finish`, at most 8 steps, every step persisted. Output separates
observed facts, deterministic results and unconfirmed hypotheses; statements citing unknown evidence ids are dropped.
Contracts: [MCP_TOOL_CONTRACTS.md](docs/architecture/MCP_TOOL_CONTRACTS.md),
[AI_AGENT_DESIGN.md](docs/architecture/AI_AGENT_DESIGN.md).

## Reliability and security

**Implemented controls**

| Area | Control |
|---|---|
| State enforcement | Allowed-transition table, optimistic locking (`lock_version`), immutable sequenced workflow events, per-state deadlines with a sweeper |
| Transactions | One database transaction per request, bound to the tenant; services write audit events in the same transaction |
| Idempotency | Database UNIQUE constraints for business keys, payment instructions, simulator entries and task dedupe — not in-memory state |
| Retries | PostgreSQL task queue (`SKIP LOCKED`, leases, bounded retries); integration-core retry policy for transient AI and connector errors |
| Tenant isolation | PostgreSQL RLS on tenant tables; runtime role `ap_app` is `NOSUPERUSER NOBYPASSRLS`; migrations run as a separate owner role |
| Authentication | Argon2 password hashing; short-lived JWT access tokens with rotating opaque refresh tokens; API tokens stored as hashes and revocable |
| RBAC | Permission checks on every route and tool; human and service roles kept separate |
| Audit | Append-only, hash-chained log (per-tenant advisory lock) with a verification endpoint; database triggers forbid updates and deletes |
| File validation | Size limit, content-based type detection, allowed types (PDF, PNG, JPEG, TIFF), SHA-256 verified on read-back |
| Malware scanning | ClamAV (clamd INSTREAM) integration point; `block` policy for production; the development / demo bypass is visibly flagged on every affected invoice |
| Prompt injection | Document text delimited and treated as data; injection phrases screened and escalated to a human |
| Secrets | Settings from environment variables; connector credentials encrypted at rest; no secrets in the repository |

**Planned hardening (not implemented):** CI pipeline, load and penetration testing, a production-grade secrets
manager, SSO / MFA, a deployed malware scanner on the hosted demo, and measured live-model quality.

## Evaluation and testing

Verified in this repository on 2026-12-20:

| Check | Command | Result |
|---|---|---|
| Backend unit + API integration suite | `make test` | **159 passed** |
| Frontend TypeScript check | `make typecheck` | passed |
| Frontend production build | `make web-build` | passed |

The integration suite runs against a dedicated `ap_agent_test` database, seeds all 15 demo scenarios and covers money
and rounding, workflow rules, RBAC and separation of duties, tenant isolation (including RLS), the scenario outcomes,
intake channels, duplicates, OCR, prompt-injection handling, approval → simulated payment, immutability triggers,
approval invalidation on correction, the five MCP tools and their limits, the investigation agent and AI-gateway
refusal handling. AI providers are tested with stubbed clients; no API key or network is needed. A Playwright
end-to-end script (`make e2e`) exercises five roles across every screen; it was not re-run for this README.

**Offline evaluation.** The app includes an evaluation runner (*Offline evaluation* screen) that compares AI-assisted
extraction with the deterministic baseline on the labelled demo dataset: field accuracy, line accuracy,
evidence-verified rate, review rate, injection detection, latency, cost and exception-category recall. In demo mode
the AI arm *is* the baseline and the report says the comparison is not meaningful. **No live-model evaluation results
are published here.**

**Future evaluation work:** live-provider accuracy on a larger and more varied invoice set, OCR quality on real
scans, latency and cost under load, and CI-run regression tracking.

## Demo walkthrough

Seed the three-invoice demo (`make demo-reset seed-three`, development only) or use the full set (`make seed`).
Credentials are in [DEMO_WALKTHROUGH.md](docs/operations/DEMO_WALKTHROUGH.md).

**A — clean invoice.** Fields carry evidence highlights, checks pass, the three-way match is within tolerance and the
worker requests approval automatically → `pending_approval`. The clerk (uploader) cannot approve; the admin cannot
approve (no bypass, limit 0). A finance approver approves → the worker prepares and submits a payment instruction to
the simulator → `completed`, shown with **SIMULATED PAYMENT — NO MONEY TRANSFERRED**.

**B — PO price mismatch.** Line 2 is invoiced at 92.00 against a PO price of 85.00 → blocking `price_variance` and
`amount_mismatch` → `exception_hold`. *Run investigation* calls `get_invoice`, `find_purchase_order` and
`compare_receipt`, cites evidence and separates facts from hypotheses. It can draft an exception; it cannot resolve
one.

**C — duplicate of A.** Same supplier, invoice number and billing entity as A → confirmed `duplicate_invoice` →
`exception_hold`, linked in Duplicate review. A person confirms or dismisses it.

The full set adds 12 more scenarios: identical file re-submitted, potential duplicate, missing or partial goods
receipt, quantity over PO, unknown or blocked supplier, currency mismatch (no FX), arithmetic inconsistency,
unconfigured tax rate, a scanned invoice read with OCR, and a prompt-injection attempt.

## Installation and quick start

Prerequisites: Python 3.12 with [uv](https://docs.astral.sh/uv/), Node 20+, Docker (or local PostgreSQL 16 and
Redis 7) and Tesseract OCR. The backend installs `integration-core` from a pinned Git commit.

```bash
cp .env.example backend/.env
```

```bash
cp frontend/.env.example frontend/.env.local
```

```bash
make deps install migrate seed
```

Then run each in its own terminal:

```bash
make api      # http://localhost:8000  (OpenAPI at /docs)
```

```bash
make worker   # background extraction, matching, payment-instruction jobs
```

```bash
make web      # http://localhost:3000
```

Optional: `make mcp-http` for the MCP server, and ClamAV with `docker compose --profile scan up -d` plus
`AP_SCANNER=clamav`. The default `.env.example` uses `AP_AI_PROVIDER=demo`; to use a real model set `AP_AI_PROVIDER`
(`anthropic`, `openai`, `openai_compatible`, `gemini`), `AP_AI_MODEL` and the matching key — see
[AI_PROVIDER_CONFIGURATION.md](docs/operations/AI_PROVIDER_CONFIGURATION.md).

Tests:

```bash
make test-db   # once: creates the separate ap_agent_test database
```

```bash
make test
```

Full setup: [LOCAL_SETUP.md](docs/operations/LOCAL_SETUP.md). Free-tier hosting (Render, Neon, Supabase Storage,
Vercel): [DEPLOYMENT.md](docs/operations/DEPLOYMENT.md).

```text
backend/    FastAPI app, services, models, Alembic migrations, MCP server, worker, tests
frontend/   Next.js app (App Router), components, Playwright e2e script
deploy/     Neon role SQL, Render env template, Postgres init
docs/       architecture and operations documentation, screenshots
```

## Known limitations and roadmap

- **Payments are simulated only**, by design. There is no plan to add real payment execution.
- **Malware scanning needs ClamAV.** The hosted free-tier demo has none, so its documents show "not malware-scanned"
  through a flagged bypass; production configuration blocks unscanned files.
- **Live-model quality is unmeasured.** The demo AI mode is deterministic; the Gemini provider is tested against a
  stubbed SDK only.
- **OCR is imperfect**: on the scanned demo invoice, Tesseract reads the supplier name only partially (it is still
  resolved via tax id and flagged).
- **Mailbox intake** reads a local directory; there is no live IMAP / Graph connector. Webhook bodies are limited to
  1 MiB.
- **Tax checks** are tenant-configured rules only — not legal or tax advice. **No FX conversion.**
- **No CI pipeline**, and no load, penetration or live-provider testing.
- **Hosted demo**: free tiers sleep when idle; the worker runs inside the API process; demo users share a published
  password and anyone can change demo data until it is reseeded.

Full list: [KNOWN_LIMITATIONS.md](docs/operations/KNOWN_LIMITATIONS.md).

## Documentation

| Architecture | Operations |
|---|---|
| [System architecture](docs/architecture/SYSTEM_ARCHITECTURE.md) | [Local setup](docs/operations/LOCAL_SETUP.md) |
| [Domain model](docs/architecture/DOMAIN_MODEL.md) | [Deployment](docs/operations/DEPLOYMENT.md) |
| [Workflow state machine](docs/architecture/WORKFLOW_STATE_MACHINE.md) | [AI provider configuration](docs/operations/AI_PROVIDER_CONFIGURATION.md) |
| [AI agent design](docs/architecture/AI_AGENT_DESIGN.md) | [Demo walkthrough](docs/operations/DEMO_WALKTHROUGH.md) |
| [MCP tool contracts](docs/architecture/MCP_TOOL_CONTRACTS.md) | [Known limitations](docs/operations/KNOWN_LIMITATIONS.md) |
| [Approval and payment safety](docs/architecture/APPROVAL_AND_PAYMENT_SAFETY.md) | |
| [Document extraction](docs/architecture/DOCUMENT_EXTRACTION.md) | |
| [Integration-core usage](docs/architecture/PROJECT1_CORE_USAGE.md) | |

## Author

**Gaurik Mehrotra** — [github.com/GaurikMehrotra](https://github.com/GaurikMehrotra)
