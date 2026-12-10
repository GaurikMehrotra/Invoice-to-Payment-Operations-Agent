export type InvoiceSummary = {
  id: string; reference: string; state: string; supplier_name: string | null; supplier_id: string | null;
  invoice_number: string | null; po_number: string | null; invoice_date: string | null; due_date: string | null;
  currency: string | null; grand_total: string | null; risk_level: string; risk_flags: string[];
  duplicate_status: string; match_status: string; extraction_confidence: number | null; channel: string;
  is_demo: boolean; received_at: string; processed_at: string | null; current_version: number;
};

export type Evidence = { id?: string; ref: string; source_type?: string; label: string; value: string | null; page_no?: number | null; bbox?: number[] | null };

export type InvException = {
  id: string; invoice_id: string; invoice_line_no: number | null; category: string; severity: string; blocking: boolean;
  status: string; source: string; title: string; description: string; deterministic_result: Record<string, unknown>;
  recommended_action: string; resolution_note: string | null; resolved_by: string | null; resolved_at: string | null;
  created_at: string; updated_at: string; evidence?: Evidence[];
  invoice_reference?: string; supplier_name?: string; currency?: string; grand_total?: string; invoice_state?: string;
};

export type ApprovalRequest = {
  id: string; invoice_id: string; invoice_version: number; amount: string; currency: string; status: string;
  required_approvals: number; approver_roles: string[]; policy_snapshot: { name: string; version: number; conditions: Record<string, unknown> };
  requested_by_id: string; requested_by_type: string; request_note: string; risk_summary: Record<string, unknown>;
  expires_at: string; decided_at: string | null; invalidated_reason: string | null; created_at: string;
  invoice?: { id: string; reference: string; supplier_name: string | null; invoice_number: string | null; state: string; due_date?: string | null; risk_level?: string; current_version?: number; grand_total?: string | null; currency?: string | null };
  can_decide?: boolean; decision_blockers?: string[]; approvals_so_far?: number; decisions?: ApprovalDecision[];
};

export type ApprovalDecision = { id: string; decision: string; approver_id: string; approver_name?: string; comment: string; reason_code: string | null; created_at: string; invoice_version?: number };

export type PaymentInstruction = {
  id: string; reference: string; invoice_id: string; invoice_version: number; approver_ids: string[]; supplier_id: string;
  beneficiary_ref: string; currency: string; amount: string; requested_execution_date: string | null; status: string;
  attempts: number; last_error: string | null; external_ref: string | null; simulated: boolean; created_by: string;
  created_at: string; updated_at: string; invoice_reference?: string; supplier_name?: string;
  submissions?: { id: string; attempt: number; status: string; status_code: number | null; response: Record<string, unknown>; error_category: string | null; duration_ms: number; created_at: string }[];
};
