# AI provider configuration

| `AP_AI_PROVIDER` | Needs | Notes |
|---|---|---|
| `demo` (default) | nothing | deterministic templates and rules; labelled DEMO in API and UI; never presented as a model |
| `anthropic` | `AP_ANTHROPIC_API_KEY` (or SDK credential resolution) | default model `claude-opus-5-5`; adaptive thinking, effort medium, JSON-schema output; no refusal fallback (see below) |
| `openai` | `AP_OPENAI_API_KEY` | set `AP_AI_MODEL` |
| `openai_compatible` | `AP_OPENAI_BASE_URL`, key if required | set `AP_AI_MODEL`; the endpoint must support JSON-schema output |

Controls: `AP_AI_MODEL`, `AP_AI_TIMEOUT_SECONDS`, `AP_AI_MAX_RETRIES`, `AP_AI_MAX_REQUESTS_PER_INVOICE`,
`AP_AI_MONTHLY_COST_LIMIT_USD`, `AP_AI_PRICE_INPUT_PER_MTOK` / `AP_AI_PRICE_OUTPUT_PER_MTOK` (cost estimate override).
Keys are read from the environment only; never put them in organization settings JSON.

## Refusals versus technical errors
A model policy refusal is final. The Anthropic provider sends no `fallbacks` parameter (server-side refusal fallbacks
are disabled), and the application never re-sends a refused request to another model, another provider or the demo
provider. A refusal (`stop_reason: "refusal"`, or an OpenAI `refusal` message) is recorded in `ai_invocations` as
`status=failed`, `error_category=refusal`, with no output; the invoice keeps its deterministic results and stays with
a human reviewer.

Technical failures are handled separately and are the only ones retried, on the same provider and model, with bounded
backoff (`AP_AI_MAX_RETRIES`): timeouts, connection errors, rate limiting (429) and server/availability errors (5xx,
overloaded). Authentication errors, invalid requests, truncated output and schema-validation failures are not retried.

Check the active mode at `GET /api/ai/status` or the AI badge in the top bar. Every call is listed in
Dashboards → AI and in `GET /api/ai/invocations`. Evaluation compares the deterministic baseline with the configured
provider; in demo mode the AI arm is the same deterministic extractor and the report says so.
