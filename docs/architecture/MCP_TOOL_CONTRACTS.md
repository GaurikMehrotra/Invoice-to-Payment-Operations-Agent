# MCP tool contracts

Server: `python -m ap_agent.mcp_server --transport stdio` (token in `AP_MCP_TOKEN`) or `--transport http`
(streamable HTTP, bearer API token, bound to 127.0.0.1:8765). Exactly five tools; implementation shared with the
LangGraph agent in `services/agent/tools.py`.

| Tool | Kind | Input | Output |
|---|---|---|---|
| `get_invoice` | read | `invoice_id` or `reference` | header, lines, state, open exceptions, match / duplicate status (no document bytes) |
| `find_purchase_order` | read | `po_number` or `invoice_id` | PO header and lines, supplier, receipts summary |
| `compare_receipt` | read | `invoice_id` | per-line invoice vs PO vs received quantities/prices and tolerance results |
| `draft_exception` | write (draft) | `invoice_id`, `category` (one of the 21), `description`, `evidence_refs`, `idempotency_key` | a **draft** exception; no workflow effect until a human confirms |
| `request_approval` | write (request) | `invoice_id`, `idempotency_key`, `note` | approval request id/status. **Only requests** approval; never approves or rejects |

Every call: authenticated principal (API token or user), tenant isolation (RLS), RBAC permission `mcp.<tool>`,
Pydantic validation with extra fields forbidden, per-principal rate limit (Redis, PostgreSQL fallback), timeout,
idempotency keys on writes, argument redaction, and an `mcp_tool_calls` + audit row for every attempt including
denials. Visible on the MCP screen.

Not exposed, by design: SQL, shell, filesystem, arbitrary HTTP, approval decisions, exception resolution, invoice
value changes, payment execution, administrative capabilities.
