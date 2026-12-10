# Demo walkthrough

All demo data is synthetic and lives in the organization **Contoso (DEMO)**, flagged `is_demo`. The UI shows a DEMO
DATA badge. Password for every demo user: `Demo-Password-2026!` (demo only).

| User | Role |
|---|---|
| alice.clerk@demo.invoices.local | AP clerk (uploads / requests approval) |
| bob.reviewer@demo.invoices.local | AP reviewer |
| carol.approver@demo.invoices.local | Finance approver, limit 50,000 |
| dan.approver@demo.invoices.local | Finance approver, limit 250,000 |
| erin.admin@demo.invoices.local | Org admin + finance admin, approval limit 0 (no bypass) |
| frank.auditor@demo.invoices.local | Auditor |

## Three-invoice demo
`scripts/demo_three_invoices.sh` (resets the development DB) or `make demo-reset seed-three`, then run api, worker, web.

1. **Invoice A – clean**: Alice opens Invoices → A. Fields show evidence highlights on the page; checks pass; the
   three-way match is within tolerance; the invoice is `pending_approval`.
2. Alice tries to approve → refused (requester / uploader). Erin tries → refused (limit 0, admins have no bypass).
3. Carol approves → a payment instruction is prepared and submitted to the simulated finance system →
   `completed`. Payments shows **SIMULATED PAYMENT — NO MONEY TRANSFERRED** with a SIM ledger reference.
4. **Invoice B – PO mismatch**: `exception_hold` with amount / price findings. Open the AI tab → Investigate: the
   agent calls get_invoice, find_purchase_order and compare_receipt, cites evidence, separates facts from hypotheses
   and may draft an exception (a draft only).
5. **Invoice C – duplicate of A**: `exception_hold` with `duplicate_invoice`, the candidate linked in Duplicates.
   The decision is deterministic and a human confirms or dismisses it.
6. Audit → Verify chain; Agent runs, MCP and Dashboards show the activity.

## Full scenario set (`make seed`)
A clean · B price mismatch · C duplicate · D identical file re-submitted · E potential duplicate · F missing goods
receipt · G partial receipt · H quantity over PO · I unknown supplier · J blocked supplier · K currency mismatch (no FX)
· L arithmetic inconsistency · M tax rate not configured · N scanned invoice (Tesseract OCR) · O prompt injection.
Evaluation (Evaluation → Run) reports field accuracy, line accuracy, evidence validity, review rate, injection
handling and exception-outcome recall per scenario.
