# Domain model

All monetary values are `NUMERIC` in PostgreSQL and `Decimal` in Python, serialized as strings in the API. No floats
are used for money anywhere (including the frontend, which formats strings). No automatic FX conversion.

| Area | Tables |
|---|---|
| Tenancy & identity | organizations, users, memberships, roles, role_permissions, refresh_tokens, api_tokens |
| Policy | approval_policies; organization `settings` JSON (rounding, tax, PO, matching, duplicate thresholds — non-secret) |
| Master data | suppliers, purchase_orders, po_lines, goods_receipts, gr_lines (imported via integration-core connectors) |
| Integration | integration_connections, credentials (encrypted), sync runs, cursors, dead letters, webhook endpoints / deliveries, mailbox messages |
| Documents | documents (original SHA-256, immutable metadata, scan status), document_pages (text, words, bboxes, OCR confidence) |
| Invoices | invoices, invoice_versions (immutable snapshots), invoice_lines, payable_keys (UNIQUE business key) |
| Extraction | extraction_runs, extracted_fields (value, confidence, evidence refs, page, bbox), extraction_corrections (immutable) |
| Validation | validation_runs, validation_results (each with the rounding / tax policy used) |
| Duplicates | duplicate_candidates (signals, score, human decision) |
| Matching | match_runs, match_lines (PO / GR / invoice quantities and prices, tolerance applied) |
| Exceptions | exceptions (21 categories, severity, owner, SLA), exception_events (immutable), comments |
| Workflow | workflow_instances (state, lock_version, deadline, waiting_on), workflow_events (immutable, sequenced) |
| Approval | approval_requests (invoice version + content hash), approval_decisions (immutable; partial unique per approver) |
| Payment (simulated) | payment_instructions (`simulated` CHECK TRUE, immutable financial fields, unique idempotency key and invoice), simulated finance ledger |
| AI / agent | ai_invocations (provider, model, mode, tokens, cost, status), agent_runs, agent_steps, explanations, mcp_tool_calls |
| Evaluation | evaluation_runs (dataset hash, metrics, per-case results) |
| Operations | tasks (queue), audit_events (hash chain), ops events |

## Exception categories (21)
missing_po, amount_mismatch, duplicate_invoice, potential_duplicate, unknown_supplier, blocked_supplier,
invalid_tax, currency_mismatch, unreadable_document, missing_required_fields, arithmetic_inconsistency,
po_quantity_mismatch, price_variance, missing_goods_receipt, insufficient_received_quantity, unsupported_format,
low_extraction_confidence, conflicting_extracted_values, malware_scan_blocked, finance_system_failure,
manual_verification_required. Defined with default severity, title and next step in
`backend/ap_agent/services/exceptions.py`.

## Roles
viewer, ap_clerk, ap_reviewer, finance_approver, finance_admin, org_admin, auditor; non-human principals agent,
connector, worker. org_admin does **not** hold `approval.decide`.
