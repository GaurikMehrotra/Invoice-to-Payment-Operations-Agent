"""Invoice intake: manual upload, simulated mailbox (RFC 822 .eml drop folder) and authenticated webhooks
(integration_core HMAC signatures + durable replay guard)."""

from __future__ import annotations

import base64
import email
import email.policy
import uuid
from pathlib import Path

from integration_core import MalformedRecordError, SecurityViolation
from integration_core.security import CredentialRef
from integration_core.webhooks import parse_event, verify_signature
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..adapters.audit import audit
from ..adapters.credentials import DbCredentialResolver
from ..adapters.stores import DbReplayGuard
from ..config import get_settings
from ..errors import Forbidden, InvalidInput, NotFound
from ..models import Document, Invoice, MailboxMessage, Organization, WebhookDelivery, WebhookEndpoint
from . import queue, workflow
from .invoices import next_reference
from .storage import put_original, validate_upload


async def ingest(session: AsyncSession, org_id: uuid.UUID, data: bytes, filename: str, declared_mime: str | None, *,
                 channel: str, channel_ref: str | None, uploaded_by: uuid.UUID | None, uploaded_by_label: str,
                 is_demo: bool = False) -> Invoice:
    vf = validate_upload(data, filename, declared_mime)
    prior = (await session.execute(select(Document.id).where(Document.org_id == org_id, Document.sha256 == vf.sha256)
                                   .order_by(Document.received_at).limit(1))).scalar_one_or_none()
    key = put_original(org_id, vf)
    doc = Document(org_id=org_id, sha256=vf.sha256, original_filename=vf.original_filename,
                   safe_filename=vf.safe_filename, extension=vf.extension, declared_mime=vf.declared_mime,
                   detected_mime=vf.detected_mime, size_bytes=len(vf.data), storage_key=key, channel=channel,
                   channel_ref=channel_ref, uploaded_by=uploaded_by, uploaded_by_label=uploaded_by_label,
                   scan_status="pending", duplicate_of_document_id=prior, is_demo=is_demo)
    session.add(doc)
    await session.flush()
    inv = Invoice(org_id=org_id, reference=await next_reference(session, org_id, "INV", Invoice), document_id=doc.id,
                  state="received", channel=channel, uploaded_by=uploaded_by, is_demo=is_demo)
    session.add(inv)
    await session.flush()
    actor_type = "user" if uploaded_by else "system"
    await workflow.create_instance(session, inv, uploaded_by_label, actor_type)
    await audit(session, "document.received", "document", doc.id, invoice_id=inv.id, org_id=org_id,
                details={"channel": channel, "sha256": vf.sha256, "size": len(vf.data), "mime": vf.detected_mime,
                         "filename": vf.safe_filename, "identical_file_already_received": bool(prior)})
    await queue.enqueue(session, org_id, "process_invoice", {"invoice_id": str(inv.id)}, dedupe_key=f"process:{inv.id}")
    return inv


# --- simulated mailbox -------------------------------------------------------------------------------------------

def mailbox_dir(org: Organization) -> Path:
    p = Path(get_settings().mailbox_root) / org.slug
    (p / "inbox").mkdir(parents=True, exist_ok=True)
    (p / "processed").mkdir(parents=True, exist_ok=True)
    return p


def drop_message(org: Organization, sender: str, subject: str, attachments: list[tuple[str, bytes, str]]) -> str:
    """Simulate an email arriving at the AP mailbox (writes an .eml file to the inbox folder)."""
    from email.message import EmailMessage
    from email.utils import make_msgid

    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = sender, f"ap@{org.slug}.invoices.local", subject
    msg["Message-ID"] = make_msgid(domain="mailbox.local")
    msg.set_content("Please find the invoice attached.")
    for name, data, mime in attachments:
        maintype, subtype = (mime or "application/octet-stream").split("/", 1)
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
    path = mailbox_dir(org) / "inbox" / f"{uuid.uuid4().hex}.eml"
    path.write_bytes(msg.as_bytes())
    return msg["Message-ID"]


async def poll_mailbox(session: AsyncSession, org: Organization) -> dict:
    base = mailbox_dir(org)
    stats = {"messages": 0, "invoices": 0, "rejected": 0, "skipped_duplicates": 0}
    for path in sorted((base / "inbox").glob("*.eml"))[:50]:
        msg = email.message_from_bytes(path.read_bytes(), policy=email.policy.default)
        mid = (msg["Message-ID"] or path.name)[:300]
        claimed = (await session.execute(insert(MailboxMessage).values(
            id=uuid.uuid4(), org_id=org.id, message_id=mid, from_address=str(msg["From"] or "")[:320],
            subject=str(msg["Subject"] or "")[:500], status="processing").on_conflict_do_nothing()
            .returning(MailboxMessage.id))).scalar_one_or_none()
        path.rename(base / "processed" / path.name)
        if not claimed:
            stats["skipped_duplicates"] += 1
            continue
        stats["messages"] += 1
        row = await session.get(MailboxMessage, claimed)
        atts = [p for p in msg.iter_attachments()]
        row.attachment_count = len(atts)
        accepted, errors = 0, []
        for part in atts:
            try:
                async with session.begin_nested():
                    await ingest(session, org.id, part.get_content(), part.get_filename() or "attachment",
                                 part.get_content_type(), channel="mailbox", channel_ref=mid, uploaded_by=None,
                                 uploaded_by_label=f"mailbox:{row.from_address}")
                accepted += 1
            except InvalidInput as e:
                errors.append(f"{part.get_filename()}: {e.message}")
        row.status = "ingested" if accepted else ("rejected" if atts else "no_attachments")
        row.detail = "; ".join(errors)[:2000] or None
        stats["invoices"] += accepted
        stats["rejected"] += len(errors)
        await audit(session, "mailbox.message_processed", "mailbox_message", row.id, org_id=org.id,
                    actor_id="mailbox", actor_type="system",
                    details={"from": row.from_address, "attachments": len(atts), "accepted": accepted,
                             "rejected": errors[:5]})
    return stats


# --- webhook -----------------------------------------------------------------------------------------------------

async def receive_webhook(session: AsyncSession, org_id: uuid.UUID, endpoint_id: uuid.UUID, body: bytes,
                          signature: str | None) -> dict:
    ep = (await session.execute(select(WebhookEndpoint).where(WebhookEndpoint.id == endpoint_id,
                                                              WebhookEndpoint.org_id == org_id))).scalar_one_or_none()
    if not ep or not ep.enabled:
        raise NotFound("webhook endpoint not found")
    secret = await DbCredentialResolver(session).resolve(CredentialRef(credential_id=str(ep.credential_id),
                                                                       tenant_id=str(org_id), kind="hmac_secret"))
    try:
        verify_signature(secret.secret.get_secret_value(), body, signature, tolerance_seconds=ep.tolerance_seconds)
    except SecurityViolation as e:
        await audit(session, "webhook.rejected", "webhook_endpoint", ep.id, org_id=org_id, outcome="denied",
                    actor_id=f"webhook:{ep.name}", actor_type="system", details={"reason": str(e)[:200]})
        raise Forbidden(f"webhook rejected: {e}") from e
    try:
        event = parse_event(body)  # size-limited (1 MiB) by integration_core
    except MalformedRecordError as e:
        raise InvalidInput(str(e)) from e
    guard = DbReplayGuard(session, org_id, event.event_type)
    if not await guard.remember(str(ep.id), event.event_id):
        return {"status": "duplicate_delivery", "event_id": event.event_id}
    delivery = await session.get(WebhookDelivery, guard.last_id)
    if event.event_type != "invoice.received":
        delivery.status, delivery.detail = "ignored", f"unsupported event type {event.event_type}"
        return {"status": "ignored", "event_id": event.event_id}
    d = event.data or {}
    try:
        content = base64.b64decode(d.get("content_base64", ""), validate=True)
        async with session.begin_nested():
            inv = await ingest(session, org_id, content, str(d.get("filename", "invoice.pdf")), d.get("content_type"),
                               channel="webhook", channel_ref=f"{ep.name}:{event.event_id}", uploaded_by=None,
                               uploaded_by_label=f"webhook:{ep.name}")
    except (InvalidInput, ValueError) as e:
        delivery.status, delivery.detail = "rejected", str(getattr(e, "message", e))[:500]
        return {"status": "rejected", "event_id": event.event_id, "reason": delivery.detail}
    delivery.status, delivery.document_id = "ingested", inv.document_id
    return {"status": "accepted", "event_id": event.event_id, "invoice_id": str(inv.id), "reference": inv.reference}
