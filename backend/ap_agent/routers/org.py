"""Organization settings and onboarding, users and roles, API tokens (MCP agents) and approval policies."""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime
from decimal import Decimal

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..adapters.audit import audit
from ..db import system_session
from ..errors import InvalidInput, NotFound, PolicyViolation
from ..models import ApiToken, ApprovalPolicy, Membership, User
from ..security.passwords import hash_password
from ..security.rbac import HUMAN_ROLES, ROLE_INFO, ROLE_MATRIX
from ..security.tokens import new_opaque_token, token_hash
from ..services.policy import DEFAULTS, merged
from .common import Dep, requires, row, ser

router = APIRouter(prefix="/api/org", tags=["organization"])


@router.get("")
async def get_org(dep: Dep = requires("invoice.read")):
    s, ctx = dep
    return row(ctx.org, extra={"effective_policy": merged(ctx.org.settings)})


class OrgPatch(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=200)
    base_currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    country: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")
    onboarding_completed: bool | None = None


@router.patch("")
async def patch_org(body: OrgPatch, dep: Dep = requires("org.manage")):
    s, ctx = dep
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(ctx.org, k, v)
    await audit(s, "org.updated", "organization", ctx.org.id, details=body.model_dump(exclude_none=True))
    return row(ctx.org)


class SettingsPut(BaseModel):
    settings: dict


ALLOWED_SETTING_SECTIONS = set(DEFAULTS) | {"finance_simulator"}


@router.get("/settings")
async def get_settings_(dep: Dep = requires("policy.read")):
    s, ctx = dep
    return {"overrides": ctx.org.settings, "effective": merged(ctx.org.settings), "defaults": DEFAULTS}


@router.put("/settings")
async def put_settings(body: SettingsPut, dep: Dep = requires("settings.manage")):
    """Tenant processing policy (tolerances, tax rates, duplicate thresholds, ...). No secrets are accepted here."""
    s, ctx = dep
    unknown = set(body.settings) - ALLOWED_SETTING_SECTIONS
    if unknown:
        raise InvalidInput(f"unknown settings sections: {sorted(unknown)}")
    flat = str(body.settings).lower()
    if any(w in flat for w in ("password", "secret", "api_key", "apikey", "token")):
        raise InvalidInput("secrets cannot be stored in settings; use Credentials")
    for sec, val in body.settings.items():
        if sec != "finance_simulator" and isinstance(val, dict):
            bad = set(val) - set(DEFAULTS[sec])
            if bad:
                raise InvalidInput(f"unknown keys in {sec}: {sorted(bad)}")
    before = ctx.org.settings
    ctx.org.settings = {**(ctx.org.settings or {}), **body.settings}
    merged(ctx.org.settings)  # validates shape
    await audit(s, "settings.updated", "organization", ctx.org.id,
                details={"sections": sorted(body.settings), "before": before, "after": ctx.org.settings})
    return {"overrides": ctx.org.settings, "effective": merged(ctx.org.settings)}


# --- users and roles ----------------------------------------------------------------------------------------------

@router.get("/roles")
async def roles(dep: Dep = requires("invoice.read")):
    return [{"key": k, "name": n, "description": d, "human": k in HUMAN_ROLES, "permissions": sorted(ROLE_MATRIX[k])}
            for k, (n, d) in ROLE_INFO.items()]


@router.get("/users")
async def list_users(dep: Dep = requires("invoice.read")):
    s, ctx = dep
    ms = (await s.execute(select(Membership).where(Membership.org_id == ctx.org_id))).scalars().all()
    async with system_session() as sys:
        users = {u.id: u for u in (await sys.execute(select(User).where(User.id.in_([m.user_id for m in ms])))).scalars()}
    return [{"membership_id": str(m.id), "user_id": str(m.user_id), "email": users[m.user_id].email,
             "full_name": users[m.user_id].full_name, "roles": m.roles, "is_active": m.is_active,
             "approval_limit": ser(m.approval_limit), "approval_limit_currency": m.approval_limit_currency,
             "last_login_at": ser(users[m.user_id].last_login_at)} for m in ms if m.user_id in users]


class UserIn(BaseModel):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=320)
    full_name: str = Field(min_length=2, max_length=200)
    roles: list[str] = Field(min_length=1)
    approval_limit: Decimal | None = Field(default=None, ge=0)
    approval_limit_currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")


def _check_roles(roles: list[str]) -> None:
    bad = [r for r in roles if r not in HUMAN_ROLES]
    if bad:
        raise InvalidInput(f"not assignable to people: {bad}")


@router.post("/users")
async def add_user(body: UserIn, dep: Dep = requires("users.manage")):
    """Add a person. New accounts get a one-time temporary password shown once to the administrator."""
    s, ctx = dep
    _check_roles(body.roles)
    temp = None
    async with system_session() as sys:
        u = (await sys.execute(select(User).where(User.email == body.email.lower()))).scalar_one_or_none()
        if not u:
            temp = "Tmp-" + secrets.token_urlsafe(9) + "9a"
            u = User(email=body.email.lower(), full_name=body.full_name, password_hash=hash_password(temp))
            sys.add(u)
            await sys.flush()
        uid = u.id
    if (await s.execute(select(Membership).where(Membership.org_id == ctx.org_id, Membership.user_id == uid))).scalar_one_or_none():
        raise PolicyViolation("user is already a member")
    m = Membership(org_id=ctx.org_id, user_id=uid, roles=body.roles, approval_limit=body.approval_limit,
                   approval_limit_currency=body.approval_limit_currency or (ctx.org.base_currency if body.approval_limit is not None else None))
    s.add(m)
    await s.flush()
    await audit(s, "user.added", "membership", m.id, details={"email": body.email.lower(), "roles": body.roles})
    return {"membership_id": str(m.id), "user_id": str(uid), "temporary_password": temp}


class MemberPatch(BaseModel):
    roles: list[str] | None = None
    approval_limit: Decimal | None = Field(default=None, ge=0)
    approval_limit_currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    is_active: bool | None = None


@router.patch("/users/{membership_id}")
async def patch_member(membership_id: uuid.UUID, body: MemberPatch, dep: Dep = requires("users.manage")):
    s, ctx = dep
    m = (await s.execute(select(Membership).where(Membership.id == membership_id,
                                                  Membership.org_id == ctx.org_id))).scalar_one_or_none()
    if not m:
        raise NotFound("member not found")
    data = body.model_dump(exclude_unset=True)
    if "roles" in data:
        _check_roles(data["roles"] or [])
        if m.user_id == ctx.user.id and "org_admin" not in data["roles"]:
            raise PolicyViolation("you cannot remove your own administrator role")
    if m.user_id == ctx.user.id:
        # Separation of duties: nobody can widen their own authority. Granting yourself a role or changing your own
        # approval limit would let an administrator bypass approval policy, so another administrator must do it.
        granted = set(data.get("roles") or []) - set(m.roles or [])
        if granted or "approval_limit" in data or "approval_limit_currency" in data:
            raise PolicyViolation("your own roles and approval limit must be changed by another administrator")
    if m.user_id == ctx.user.id and data.get("is_active") is False:
        raise PolicyViolation("you cannot deactivate yourself")
    before = {"roles": m.roles, "approval_limit": ser(m.approval_limit), "is_active": m.is_active}
    for k, v in data.items():
        setattr(m, k, v)
    await audit(s, "user.updated", "membership", m.id, details={"before": before, "changes": ser(data)})
    return {"ok": True}


# --- API tokens for MCP agents --------------------------------------------------------------------------------------

@router.get("/api-tokens")
async def list_tokens(dep: Dep = requires("users.manage")):
    s, ctx = dep
    async with system_session() as sys:
        toks = (await sys.execute(select(ApiToken).where(ApiToken.org_id == ctx.org_id)
                                  .order_by(ApiToken.created_at.desc()))).scalars().all()
    return [row(t, exclude={"token_hash"}) for t in toks]


class TokenIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)


@router.post("/api-tokens")
async def create_token(body: TokenIn, dep: Dep = requires("users.manage")):
    """Create an MCP agent token. It carries only the `agent` role; the raw value is shown once."""
    s, ctx = dep
    raw = new_opaque_token("apmcp_")
    async with system_session() as sys:
        t = ApiToken(org_id=ctx.org_id, name=body.name, principal_kind="agent", roles=["agent"],
                     token_prefix=raw[:12], token_hash=token_hash(raw), created_by=ctx.user.id)
        sys.add(t)
        await sys.flush()
        tid = t.id
    await audit(s, "api_token.created", "api_token", tid, details={"name": body.name, "roles": ["agent"]})
    return {"id": str(tid), "token": raw, "note": "Store this token now; it cannot be shown again."}


@router.delete("/api-tokens/{token_id}")
async def revoke_token(token_id: uuid.UUID, dep: Dep = requires("users.manage")):
    s, ctx = dep
    async with system_session() as sys:
        t = (await sys.execute(select(ApiToken).where(ApiToken.id == token_id,
                                                      ApiToken.org_id == ctx.org_id))).scalar_one_or_none()
        if not t:
            raise NotFound("token not found")
        t.revoked_at = datetime.now(UTC)
    await audit(s, "api_token.revoked", "api_token", token_id)
    return {"ok": True}


# --- approval policies --------------------------------------------------------------------------------------------

class PolicyIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    description: str = ""
    priority: int = Field(default=100, ge=0, le=10000)
    is_active: bool = True
    conditions: dict = Field(default_factory=dict)
    required_approvals: int = Field(default=1, ge=1, le=5)
    approver_roles: list[str] = Field(default_factory=lambda: ["finance_approver"], min_length=1)
    expiry_hours: int = Field(default=72, ge=1, le=24 * 30)


COND_KEYS = {"min_amount", "max_amount", "currencies", "risk_levels", "supplier_ids", "has_po"}


def _validate_policy(p: PolicyIn) -> None:
    bad = set(p.conditions) - COND_KEYS
    if bad:
        raise InvalidInput(f"unknown policy conditions: {sorted(bad)}")
    roles = [r for r in p.approver_roles if r not in {"finance_approver", "finance_admin"}]
    if roles:
        raise InvalidInput("approver roles must be finance_approver and/or finance_admin")
    for k in ("min_amount", "max_amount"):
        if k in p.conditions:
            try:
                Decimal(str(p.conditions[k]))
            except Exception:  # noqa: BLE001
                raise InvalidInput(f"{k} must be a decimal number") from None


@router.get("/policies")
async def list_policies(dep: Dep = requires("policy.read")):
    s, ctx = dep
    ps = (await s.execute(select(ApprovalPolicy).where(ApprovalPolicy.org_id == ctx.org_id)
                          .order_by(ApprovalPolicy.priority))).scalars().all()
    return [row(p) for p in ps]


@router.post("/policies")
async def create_policy(body: PolicyIn, dep: Dep = requires("policy.manage")):
    s, ctx = dep
    _validate_policy(body)
    p = ApprovalPolicy(org_id=ctx.org_id, **body.model_dump())
    s.add(p)
    await s.flush()
    await audit(s, "policy.created", "approval_policy", p.id, details=ser(body.model_dump()))
    return row(p)


@router.put("/policies/{policy_id}")
async def update_policy(policy_id: uuid.UUID, body: PolicyIn, dep: Dep = requires("policy.manage")):
    """Policy changes apply to new approval requests; open requests keep the snapshot they were created with."""
    s, ctx = dep
    _validate_policy(body)
    p = (await s.execute(select(ApprovalPolicy).where(ApprovalPolicy.id == policy_id,
                                                      ApprovalPolicy.org_id == ctx.org_id))).scalar_one_or_none()
    if not p:
        raise NotFound("policy not found")
    before = row(p)
    for k, v in body.model_dump().items():
        setattr(p, k, v)
    p.version += 1
    await audit(s, "policy.updated", "approval_policy", p.id, details={"before": before, "after": ser(body.model_dump())})
    return row(p)


@router.get("/stats")
async def org_stats(dep: Dep = requires("invoice.read")):
    s, ctx = dep
    n = (await s.execute(select(func.count()).select_from(Membership).where(Membership.org_id == ctx.org_id))).scalar_one()
    return {"members": n}
