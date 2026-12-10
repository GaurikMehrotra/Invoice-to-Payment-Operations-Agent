# Workflow state machine

Defined in `backend/ap_agent/services/workflow.py`. Only backend services change state, through `transition()`,
which checks the allowed-transition table, uses optimistic locking (`lock_version`), and writes an immutable,
sequenced `workflow_events` row with actor, trigger, reason, evidence refs and correlation id. The frontend and AI
agents cannot set states; they call domain actions which are validated on the server.

States: received, scan_pending, scan_blocked, extracting, extraction_failed, extracted, validation_failed, validated,
matching, matched, exception_hold, pending_approval, approved, rejected, approval_expired,
payment_instruction_prepared, payment_instruction_submitted, completed, failed, cancelled.
Terminal: rejected, completed, cancelled.

| From | To |
|---|---|
| received | scan_pending, cancelled, failed |
| scan_pending | extracting, scan_blocked, failed, cancelled |
| scan_blocked | scan_pending, cancelled |
| extracting | extracted, extraction_failed, failed |
| extraction_failed | extracting, exception_hold, cancelled |
| extracted | validated, validation_failed, cancelled |
| validation_failed | exception_hold, extracted, extracting, cancelled |
| validated | matching, cancelled |
| matching | matched, exception_hold, failed |
| matched | pending_approval, exception_hold, extracted, cancelled |
| exception_hold | extracted, extracting, matching, pending_approval, rejected, cancelled |
| pending_approval | approved, rejected, exception_hold, approval_expired, extracted, cancelled |
| approval_expired | pending_approval, exception_hold, extracted, cancelled |
| approved | payment_instruction_prepared, extracted, exception_hold |
| payment_instruction_prepared | payment_instruction_submitted, exception_hold, failed |
| payment_instruction_submitted | completed, exception_hold |
| failed | extracting, scan_pending, exception_hold, cancelled |

* Deadlines: scan_pending 10 min, extracting 15 min, matching 10 min, payment_instruction_prepared 30 min; the
  sweeper moves stuck instances to `failed` / retries and expires approvals.
* `waiting_on` (human_approval, human_review, worker, none) drives the work queues.
* A correction to a material field or the document creates a new invoice version and returns the invoice to
  `extracted`, which invalidates outstanding approvals for the old version.
* An invoice can only reach `pending_approval` when it has no open blocking exceptions.
