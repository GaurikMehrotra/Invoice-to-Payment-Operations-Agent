# Approval and payment safety

## Approval (`services/approvals.py`) — enforced on the backend
* Policies select approver roles, number of approvers and amount thresholds; approvers may have approval limits.
* Only an authenticated human user may decide. AI agents, MCP tokens, connectors and the worker cannot (service
  principals lack `approval.decide`, and `decide` checks the principal kind).
* The requester cannot approve. The uploader of the invoice cannot approve.
* One person counts once toward multi-approver policies (partial unique index).
* org_admin has no approval bypass.
* A request is bound to the invoice version and content hash. Any change to the document or a material field creates
  a new version and invalidates the request; approvals expire after the policy window (default 72 hours).
* Decisions are immutable rows with reason, correlation id and audit event.

## Payment (`services/payments.py`) — SIMULATED, NO MONEY TRANSFERRED
* A payment instruction can only be prepared after the required human approvals exist for the current version.
* Idempotency is durable: unique idempotency key and unique invoice id in PostgreSQL, immutable financial fields
  (trigger), and `CHECK (simulated)`.
* Submission goes to a simulated finance system through a Project 2 `TargetConnector` with integration_core retry and
  idempotency keys; the simulator dedupes by key and can be configured to fail for demos.
* There is no bank integration, payment rail or money-moving code path. Screens show
  "SIMULATED PAYMENT — NO MONEY TRANSFERRED".
