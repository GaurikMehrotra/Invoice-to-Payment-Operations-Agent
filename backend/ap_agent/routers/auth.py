"""Registration, login, refresh-token rotation, logout and the current user's organizations."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, HTTPException, Request
from integration_core import TenantContext, tenant_scope
from pydantic import BaseModel, Field
from sqlalchemy import select

from ..adapters.audit import audit
from ..config import get_settings
from ..db import SessionFactory, bind_tenant, system_session, tenant_session
from ..deps import current_user
from ..models import AuthSession, Membership, Organization, User
from ..security.passwords import hash_password, validate_password_strength, verify_password
from ..security.rbac import permissions_for
from ..security.tokens import create_access_token, new_opaque_token, token_hash
from .common import ser

# Syntax check only (demo users live on the reserved .local domain, which strict validators reject).
Email = Annotated[str, Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=254)]

router = APIRouter(prefix="/api/auth", tags=["auth"])


class RegisterIn(BaseModel):
    email: Email
    full_name: str = Field(min_length=2, max_length=200)
    password: str = Field(min_length=10, max_length=200)
    organization_name: str = Field(min_length=2, max_length=200)
    base_currency: str = Field(default="USD", pattern=r"^[A-Z]{3}$")
    country: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")


class LoginIn(BaseModel):
    email: Email
    password: str = Field(max_length=200)


class RefreshIn(BaseModel):
    refresh_token: str = Field(max_length=200)


async def _issue(user: User, request: Request) -> dict:
    s = get_settings()
    raw = new_opaque_token("aprt_")
    async with system_session() as db:
        sess = AuthSession(user_id=user.id, refresh_token_hash=token_hash(raw),
                           user_agent=(request.headers.get("user-agent") or "")[:300],
                           ip_address=request.client.host if request.client else None,
                           expires_at=datetime.now(UTC) + timedelta(days=s.refresh_token_days))
        db.add(sess)
        await db.flush()
        sid = sess.id
    return {"access_token": create_access_token(str(user.id), str(sid)), "refresh_token": raw,
            "token_type": "bearer", "expires_in": s.access_token_minutes * 60}


async def memberships_for(user_id: uuid.UUID) -> list[dict]:
    async with SessionFactory() as db:
        async with db.begin():
            await bind_tenant(db, None, user_id)
            rows = (await db.execute(select(Membership, Organization).join(
                Organization, Organization.id == Membership.org_id).where(
                Membership.user_id == user_id, Membership.is_active.is_(True)))).all()
    return [{"org_id": str(o.id), "org_name": o.name, "slug": o.slug, "is_demo": o.is_demo,
             "onboarding_completed": o.onboarding_completed, "roles": m.roles,
             "permissions": sorted(permissions_for(frozenset(m.roles))),
             "approval_limit": ser(m.approval_limit), "approval_limit_currency": m.approval_limit_currency}
            for m, o in rows]


@router.post("/register")
async def register(body: RegisterIn, request: Request):
    try:
        validate_password_strength(body.password)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    slug_base = re.sub(r"[^a-z0-9]+", "-", body.organization_name.lower()).strip("-")[:60] or "org"
    async with system_session() as db:
        if (await db.execute(select(User).where(User.email == body.email.lower()))).scalar_one_or_none():
            raise HTTPException(409, "an account with this email already exists")
        user = User(email=body.email.lower(), full_name=body.full_name, password_hash=hash_password(body.password))
        db.add(user)
        slug = slug_base
        while (await db.execute(select(Organization.id).where(Organization.slug == slug))).scalar_one_or_none():
            slug = f"{slug_base}-{uuid.uuid4().hex[:5]}"
        org = Organization(name=body.organization_name, slug=slug, base_currency=body.base_currency,
                           country=body.country, settings={}, onboarding_completed=False)
        db.add(org)
        await db.flush()
        user_id, org_id = user.id, org.id
    with tenant_scope(TenantContext(tenant_id=str(org_id), actor_id=str(user_id), actor_type="user")):
        async with tenant_session(org_id, user_id) as db:
            db.add(Membership(org_id=org_id, user_id=user_id, roles=["org_admin"]))
            await audit(db, "org.created", "organization", org_id, details={"name": body.organization_name})
    user = User(id=user_id, email=body.email.lower(), full_name=body.full_name, password_hash="")
    tokens = await _issue(user, request)
    return {**tokens, "user": {"id": str(user_id), "email": user.email, "full_name": user.full_name},
            "organizations": await memberships_for(user_id)}


@router.post("/login")
async def login(body: LoginIn, request: Request):
    async with system_session() as db:
        user = (await db.execute(select(User).where(User.email == body.email.lower()))).scalar_one_or_none()
        ok = bool(user and user.is_active and verify_password(user.password_hash, body.password))
        if ok:
            user.last_login_at = datetime.now(UTC)
    if not ok:
        raise HTTPException(401, "invalid email or password")
    tokens = await _issue(user, request)
    return {**tokens, "user": {"id": str(user.id), "email": user.email, "full_name": user.full_name},
            "organizations": await memberships_for(user.id)}


@router.post("/refresh")
async def refresh(body: RefreshIn):
    """Rotating refresh tokens: each refresh token works once; reuse of an old token revokes the session."""
    async with system_session() as db:
        sess = (await db.execute(select(AuthSession).where(
            AuthSession.refresh_token_hash == token_hash(body.refresh_token)).with_for_update())).scalar_one_or_none()
        if not sess or sess.revoked_at or sess.expires_at < datetime.now(UTC):
            raise HTTPException(401, "invalid refresh token")
        raw = new_opaque_token("aprt_")
        sess.refresh_token_hash = token_hash(raw)
        sid, uid = sess.id, sess.user_id
    return {"access_token": create_access_token(str(uid), str(sid)), "refresh_token": raw, "token_type": "bearer",
            "expires_in": get_settings().access_token_minutes * 60}


@router.post("/logout")
async def logout(request: Request):
    user, sid = await current_user(request)
    async with system_session() as db:
        sess = await db.get(AuthSession, sid)
        sess.revoked_at = datetime.now(UTC)
    return {"ok": True}


@router.get("/me")
async def me(request: Request):
    user, _ = await current_user(request)
    return {"user": {"id": str(user.id), "email": user.email, "full_name": user.full_name},
            "organizations": await memberships_for(user.id)}
