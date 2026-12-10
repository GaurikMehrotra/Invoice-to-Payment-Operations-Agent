"""Reviewed, static role matrix (authoritative). Plugged into integration_core's RoleMatrixAuthorizer + require().

Separation-of-duties rules are NOT expressible as a role matrix; they live in services.approvals and are enforced
there regardless of roles. Non-human principals can never hold `approval.decide` (checked in code, see
`assert_human_can_decide`).
"""

from __future__ import annotations

from integration_core import AccessDenied, Principal, ResourceRef, RoleMatrixAuthorizer, require

ROLE_INFO: dict[str, tuple[str, str]] = {
    "viewer": ("Read-only Viewer", "Read invoices, exceptions, approvals and procurement data."),
    "ap_clerk": ("AP Clerk", "Upload invoices, correct extractions, work exceptions, request approval."),
    "ap_reviewer": ("AP Reviewer", "AP Clerk plus duplicate review, cancellation and AP dashboards."),
    "finance_approver": ("Finance Approver", "Decide approval requests within policy and separation of duties."),
    "finance_admin": ("Finance Administrator", "Approver plus approval policies, supplier and PO master data."),
    "org_admin": ("Organization Administrator", "Users, roles, integrations, credentials, intake and settings. "
                                               "Cannot bypass approval policy."),
    "auditor": ("Auditor", "Read everything including audit history, AI usage and MCP activity."),
    # Non-human principals
    "agent": ("AI Agent (service)", "Bounded MCP tools only. Can request approval, never decide."),
    "connector": ("Connector (service)", "Integration sync only."),
    "worker": ("Background worker (system)", "Pipeline processing. Never decides approvals."),
}

_VIEW = {"invoice.read", "document.read", "exception.read", "approval.read", "payment.read", "supplier.read",
         "procurement.read"}
_MCP_TOOLS = {"mcp.get_invoice", "mcp.find_purchase_order", "mcp.compare_receipt", "mcp.draft_exception",
              "mcp.request_approval"}
_CLERK = _VIEW | {"invoice.upload", "invoice.correct", "invoice.reprocess", "exception.manage", "approval.request",
                  "ai.invoke", "ai.read"} | _MCP_TOOLS
_REVIEWER = _CLERK | {"duplicate.review", "invoice.cancel", "finance_dashboard.read", "mcp.read", "audit.read"}
_APPROVER = _VIEW | {"approval.decide", "finance_dashboard.read", "ai.read", "audit.read", "payment.retry"}
_FIN_ADMIN = _APPROVER | {"policy.read", "policy.manage", "supplier.manage", "procurement.manage", "integration.read",
                          "evaluation.run", "mcp.read"}
_ORG_ADMIN = _VIEW | {"users.manage", "org.manage", "settings.manage", "integration.read", "integration.manage",
                      "credential.manage", "intake.configure", "policy.read", "audit.read", "ai.read", "mcp.read",
                      "evaluation.run", "finance_dashboard.read"}
_AUDITOR = _VIEW | {"audit.read", "ai.read", "mcp.read", "finance_dashboard.read", "integration.read", "policy.read"}

ROLE_MATRIX: dict[str, set[str]] = {
    "viewer": set(_VIEW),
    "ap_clerk": _CLERK,
    "ap_reviewer": _REVIEWER,
    "finance_approver": _APPROVER,
    "finance_admin": _FIN_ADMIN,
    "org_admin": _ORG_ADMIN,
    "auditor": _AUDITOR,
    "agent": {"invoice.read", "document.read", "exception.read", "supplier.read", "procurement.read",
              "approval.request"} | _MCP_TOOLS,
    "connector": {"supplier.manage", "procurement.manage"},
    "worker": {"invoice.read"},
}

HUMAN_ROLES = {"viewer", "ap_clerk", "ap_reviewer", "finance_approver", "finance_admin", "org_admin", "auditor"}
SERVICE_ROLES = {"agent", "connector"}
authorizer = RoleMatrixAuthorizer(ROLE_MATRIX)


def permissions_for(roles: frozenset[str] | set[str] | list[str]) -> set[str]:
    out: set[str] = set()
    for r in roles:
        out |= ROLE_MATRIX.get(r, set())
    return out


def check(principal: Principal, action: str, resource_type: str, resource_id: str = "*") -> None:
    """Deny by default; integration_core.require also denies any cross-tenant access."""
    if action == "approval.decide":
        assert_human_can_decide(principal)
    require(authorizer, principal, action, ResourceRef(type=resource_type, id=resource_id,
                                                        tenant_id=principal.tenant_id))


def assert_human_can_decide(principal: Principal) -> None:
    if principal.kind != "user" or principal.roles & {"agent", "connector", "worker"}:
        raise AccessDenied("only authenticated human approvers can decide approvals")
