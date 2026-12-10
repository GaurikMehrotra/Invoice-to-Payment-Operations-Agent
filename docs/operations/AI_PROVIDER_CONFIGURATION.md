# AI provider configuration

| `AP_AI_PROVIDER` | Needs | Notes |
|---|---|---|
| `demo` (default) | nothing | deterministic templates and rules; labelled DEMO in API and UI; never presented as a model |
| `anthropic` | `AP_ANTHROPIC_API_KEY` (or SDK credential resolution) | default model `claude-opus-5-5`; adaptive thinking, effort medium, JSON-schema output; **server-side refusal fallbacks enabled** (`fallbacks="default"`) |
| `openai` | `AP_OPENAI_API_KEY` | set `AP_AI_MODEL` |
| `openai_compatible` | `AP_OPENAI_BASE_URL`, key if required | set `AP_AI_MODEL`; the endpoint must support JSON-schema output |

Controls: `AP_AI_MODEL`, `AP_AI_TIMEOUT_SECONDS`, `AP_AI_MAX_RETRIES`, `AP_AI_MAX_REQUESTS_PER_INVOICE`,
`AP_AI_MONTHLY_COST_LIMIT_USD`, `AP_AI_PRICE_INPUT_PER_MTOK` / `AP_AI_PRICE_OUTPUT_PER_MTOK` (cost estimate override).
Keys are read from the environment only; never put them in organization settings JSON.

Check the active mode at `GET /api/ai/status` or the AI badge in the top bar. Every call is listed in
Dashboards → AI and in `GET /api/ai/invocations`. Evaluation compares the deterministic baseline with the configured
provider; in demo mode the AI arm is the same deterministic extractor and the report says so.
