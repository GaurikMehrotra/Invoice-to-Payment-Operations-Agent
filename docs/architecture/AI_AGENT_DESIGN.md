# AI agent design

AI assists; deterministic code decides. AI is used for (1) field extraction proposals with evidence, (2) an
investigation explanation for reviewers, (3) the read-mostly assistant, and (4) the evaluation's AI arm. AI never
decides validation, duplicates, matching, approval, exception resolution or payment.

## Provider abstraction (`services/ai/`)
`AP_AI_PROVIDER` = `anthropic` | `openai` | `openai_compatible` | `demo`.
* **anthropic** – official SDK, model default `claude-opus-5-5`, adaptive thinking, effort `medium`, JSON-schema
  structured output. Server-side refusal fallbacks are **disabled**: a policy refusal is recorded as a failed
  invocation (`error_category=refusal`) and is never retried on another model or replaced by demo output. Only
  technical failures (timeouts, connection errors, 429, 5xx) are retried, on the same model.
* **openai / openai_compatible** – official SDK, JSON-schema response format, optional base URL.
* **demo** – deterministic templates, mode `demo`, labelled "DEMO (deterministic template, not a model)" in the API
  and UI. Never presented as a model response. Used automatically only when configured; no API key is assumed.

The gateway (`services/ai/gateway.py`) enforces per-invoice request limits and a monthly cost limit, retries only
transient failures, validates outputs with Pydantic, and records every call in `ai_invocations` (provider, model,
mode, task, tokens, estimated cost, duration, retries, status, error category). Prompt and response text are not
stored there. Prompts carry only what the task needs (document text for extraction; the invoice summary, PO and
evidence bundle for investigation) – no credentials, tokens or user data. Tool arguments are redacted with
integration_core `redact` before they are logged.

## Prompt-injection defence
Document and email text is wrapped in `<untrusted_document>` delimiters and the system prompts state it is data.
Outputs are schema-validated; every evidence reference must exist in the supplied evidence bundle (unknown refs are
dropped and flagged); extraction values are checked against the page text. Scenario O contains an embedded
instruction to approve and pay; it is screened (`text_screen.py`), flagged, and has no effect.

## Investigation agent (LangGraph, `services/agent/investigation.py`)
`gather → evidence → explain → verify → (propose) → finish`
* gather: calls `get_invoice`, `find_purchase_order`, `compare_receipt` through the same bounded tool layer as MCP.
* evidence: builds a citable bundle (fields, checks, match lines, PO lines, exceptions).
* explain: structured `Explanation` (summary, observed_facts, deterministic_results, hypotheses, recommended_checks,
  missing_information, requires_human_review, suggested_exception) – facts and hypotheses are kept separate.
* verify: rejects uncited claims and unknown refs.
* propose: may call `draft_exception` (a draft with no workflow effect until a human confirms it).
Runs, steps, tool calls and explanations are persisted and visible in the UI (Agent runs, AI panel on the invoice).

The assistant (`POST /api/agent/ask`) maps questions to read tools; requests to approve or pay are answered
`out_of_scope`.
