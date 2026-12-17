# AI provider configuration

| `AP_AI_PROVIDER` | Needs | Notes |
|---|---|---|
| `demo` (default) | nothing | deterministic templates and rules; labelled DEMO in API and UI; never presented as a model |
| `anthropic` | `AP_ANTHROPIC_API_KEY` (or SDK credential resolution) | default model `claude-opus-5-5`; adaptive thinking, effort medium, JSON-schema output; no refusal fallback (see below) |
| `openai` | `AP_OPENAI_API_KEY` | set `AP_AI_MODEL` |
| `openai_compatible` | `AP_OPENAI_BASE_URL`, key if required | set `AP_AI_MODEL`; the endpoint must support JSON-schema output |
| `gemini` | `AP_GEMINI_API_KEY` (Google AI Studio) and `AP_AI_MODEL` | official `google-genai` SDK, JSON-schema output; cost recorded as 0 unless prices are configured |

Controls: `AP_AI_MODEL`, `AP_AI_TIMEOUT_SECONDS`, `AP_AI_MAX_RETRIES`, `AP_AI_MAX_REQUESTS_PER_INVOICE`,
`AP_AI_MONTHLY_COST_LIMIT_USD`, `AP_AI_PRICE_INPUT_PER_MTOK` / `AP_AI_PRICE_OUTPUT_PER_MTOK` (cost estimate override).
Keys are read from the environment only; never put them in organization settings JSON.

## Gemini (Google AI Studio)
For the hosted demo: create an API key in Google AI Studio, then set `AP_AI_PROVIDER=gemini`, `AP_AI_MODEL` to a
model id that AI Studio lists for your key, and `AP_GEMINI_API_KEY`. No code change or redeploy of the frontend is
needed; restart the API service. Until then the app runs in labelled demo mode.

- **Data use.** Google's terms for the free tier allow it to use prompts and responses to improve its products.
  Send it demo data only. The demo organization holds synthetic invoices; do not upload real invoices, supplier bank
  details or personal data to a deployment that uses a free-tier key. The application already sends only the
  normalized document text and the fields needed for the task, never bank account numbers in full.
- **Behaviour.** A prompt block (`prompt_feedback.block_reason`) or a safety-type finish reason (`SAFETY`,
  `BLOCKLIST`, `PROHIBITED_CONTENT`, `SPII`, `RECITATION`, …) is a final `refusal` and is not retried. Rate limits
  (429), 5xx, timeouts and connection errors are retried on the same model. `MAX_TOKENS` is recorded as `truncated`.
  "Thought" parts are ignored; only the answer text is schema-validated.
- **Free-tier limits.** Requests per minute and per day are low. When they are exceeded the provider returns 429; the
  gateway retries with backoff, then records a failed invocation and the invoice stays with a human reviewer.
- **Verification status.** The provider is tested against a stubbed SDK client (classification, retries, schema
  validation). It has not been exercised against the live Gemini API from this repository's test suite.

## Refusals versus technical errors
A model policy refusal is final. The Anthropic provider sends no `fallbacks` parameter (server-side refusal fallbacks
are disabled), and the application never re-sends a refused request to another model, another provider or the demo
provider. A refusal (`stop_reason: "refusal"`, an OpenAI `refusal` message, or a Gemini block or safety finish reason) is recorded in `ai_invocations` as
`status=failed`, `error_category=refusal`, with no output; the invoice keeps its deterministic results and stays with
a human reviewer.

Technical failures are handled separately and are the only ones retried, on the same provider and model, with bounded
backoff (`AP_AI_MAX_RETRIES`): timeouts, connection errors, rate limiting (429) and server/availability errors (5xx,
overloaded). Authentication errors, invalid requests, truncated output and schema-validation failures are not retried.

Check the active mode at `GET /api/ai/status` or the AI badge in the top bar. Every call is listed in
Dashboards → AI and in `GET /api/ai/invocations`. Evaluation compares the deterministic baseline with the configured
provider; in demo mode the AI arm is the same deterministic extractor and the report says so.
