"""FastAPI dependencies: authentication, tenant binding, authorization, pagination."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import jwt
from fastapi import Depends, Header, HTTPException, Query, Request
from integration_core import Principal, TenantContext, tenant_scope
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .db import SessionFactory, bind_tenant
from .models import AuthSession, Membership, Organization, User
from .security import rbac
from .security.tokens import decode_access_token


@dataclass
class RequestContext:
    user: User
    org: Organization
    membership: Membership
    principal: Principal
    permissions: set[str] = field(default_factory=set)
    correlation_id: str | None = None

    @property
    def org_id(self) -> uuid.UUID:
        return self.org.id

    @property
    def actor(self) -> str:
        return str(self.user.id)

    def can(self, permission: str) -> bool:
        return permission in self.permissions

    def require(self, permission: str, resource_type: str = "*", resource_id: str = "*") -> None:
        rbac.check(self.principal, permission, resource_type, resource_id)


def _bearer(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        raise HTTPException(401, "missing bearer token")
    return auth[7:]


async def current_user(request: Request) -> tuple[User, uuid.UUID]:
    try:
        payload = decode_access_token(_bearer(request))
    except jwt.PyJWTError:
        raise HTTPException(401, "invalid or expired token") from None
    async with SessionFactory() as s:
        sess = await s.get(AuthSession, uuid.UUID(payload["sid"]))
        user = await s.get(User, uuid.UUID(payload["sub"]))
    if not sess or sess.revoked_at is not None or not user or not user.is_active:
        raise HTTPException(401, "session revoked")
    return user, sess.id


async def get_session(request: Request, x_org_id: str | None = Header(default=None)) -> AsyncIterator[tuple[AsyncSession, RequestContext]]:
    """One tenant-bound transaction per request (RLS via SET LOCAL) plus integration_core tenant_scope."""
    user, _sid = await current_user(request)
    if not x_org_id:
        raise HTTPException(400, "X-Org-Id header required")
    try:
        org_id = uuid.UUID(x_org_id)
    except ValueError:
        raise HTTPException(400, "invalid X-Org-Id") from None
    async with SessionFactory() as session:
        async with session.begin():
            await bind_tenant(session, org_id, user.id)
            m = (await session.execute(select(Membership).where(Membership.org_id == org_id,
                                                                Membership.user_id == user.id,
                                                                Membership.is_active.is_(True)))).scalar_one_or_none()
            if not m:
                raise HTTPException(403, "not a member of this organization")
            org = await session.get(Organization, org_id)
            roles = frozenset(m.roles)
            principal = Principal(id=str(user.id), tenant_id=str(org_id), roles=roles, kind="user")
            cid = getattr(request.state, "correlation_id", None)
            ctx = RequestContext(user=user, org=org, membership=m, principal=principal,
                                 permissions=rbac.permissions_for(roles), correlation_id=cid)
            with tenant_scope(TenantContext(tenant_id=str(org_id), actor_id=str(user.id), actor_type="user",
                                            correlation_id=cid)):
                yield session, ctx


Tenant = Depends(get_session)


def requires(permission: str):
    async def _dep(dep: tuple[AsyncSession, RequestContext] = Tenant) -> tuple[AsyncSession, RequestContext]:
        dep[1].require(permission)
        return dep
    return Depends(_dep)


@dataclass
class Page:
    limit: int
    offset: int


def pagination(limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)) -> Page:
    return Page(limit, offset)
