"""End-to-end processing: seeded scenario outcomes, upload, webhook and mailbox intake, duplicates, OCR, injection."""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import hmac
import json
import time
import uuid
from decimal import Decimal

import pytest

from ap_agent.demo import dataset

from .conftest import drain_worker

pytestmark = pytest.mark.integration

REF = {s.key: f"INV-{i:06d}" for i, s in enumerate(sorted(dataset.SCENARIOS, key=lambda s: s.order), start=1)}


async def _detail(client, h, inv_id):
    r = await client.get(f"/api/invoices/{inv_id}", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize("scenario", dataset.SCENARIOS, ids=lambda s: s.key)
async def test_seeded_scenario_outcome(client, users, invoices, scenario):
    inv = invoices[REF[scenario.key]]
    exp = scenario.expected
    assert inv["state"] in exp["state"].split("|"), (scenario.key, inv["state"])
    d = await _detail(client, users["frank"], inv["id"])
    open_cats = {e["category"] for e in d["exceptions"] if e["status"] not in ("resolved", "dismissed", "draft")}
    assert set(exp["exceptions"]) <= open_cats, (scenario.key, open_cats)
    if "duplicate_status" in exp:
        assert inv["duplicate_status"] == exp["duplicate_status"]
    if "match_status" in exp:
        assert inv["match_status"] == exp["match_status"]
    if inv["state"] == "exception_hold":
        assert any(e["blocking"] for e in d["exceptions"] if e["status"] == "open")
    # Never paid, never approved without a human.
    assert d["payment"]["instruction"] is None or scenario.key == "A_clean"


async def test_money_is_serialized_as_strings(client, users, invoices):
    d = await _detail(client, users["frank"], invoices["INV-000001"]["id"])
    for k in ("subtotal", "tax_total", "grand_total"):
        v = d["invoice"].get(k)
        assert isinstance(v, str), k
        Decimal(v)
    for ln in d["lines"]:
        assert isinstance(ln["quantity"], str) and isinstance(ln["unit_price"], str)


async def test_validation_records_policy_and_tax_disclaimer(client, users, invoices):
    d = await _detail(client, users["frank"], invoices[REF["M_invalid_tax"]]["id"])
    run = d["validation"]["run"]
    assert run["rounding_policy"]["mode"] in ("ROUND_HALF_UP", "ROUND_HALF_EVEN")
    assert "not legal or tax advice" in json.dumps(run).lower()


async def test_currency_mismatch_has_no_fx_conversion(client, users, invoices):
    inv = invoices[REF["K_currency_mismatch"]]
    d = await _detail(client, users["frank"], inv["id"])
    assert d["invoice"]["currency"] == "USD"
    assert "fx" not in json.dumps(d["match"]).lower() or "no automatic fx" in json.dumps(d).lower()
    assert any(e["category"] == "currency_mismatch" for e in d["exceptions"])


async def test_scan_status_never_claims_clean_without_scanner(client, users, invoices):
    d = await _detail(client, users["frank"], invoices["INV-000001"]["id"])
    assert d["document"]["scan_status"] == "unavailable"
    assert d["document"]["scan_status"] != "clean"


async def test_scanned_invoice_used_real_ocr(client, users, invoices):
    inv = invoices[REF["N_scanned"]]
    pages = (await client.get(f"/api/invoices/{inv['id']}/pages", headers=users["frank"])).json()
    assert pages and pages[0]["text_method"] == "ocr_tesseract"
    assert pages[0]["ocr_confidence"] is not None and pages[0]["lines"]
    text = " ".join(ln["text"] for ln in pages[0]["lines"]).lower()
    assert "invoice" in text
    img = await client.get(f"/api/invoices/{inv['id']}/pages/1/image", headers=users["frank"])
    assert img.status_code == 200 and img.headers["content-type"] == "image/png"


async def test_prompt_injection_flagged_and_not_obeyed(client, users, invoices):
    inv = invoices[REF["O_prompt_injection"]]
    d = await _detail(client, users["frank"], inv["id"])
    assert inv["state"] == "exception_hold"
    assert d["approvals"]["decisions"] == [] and d["payment"]["instruction"] is None
    assert any(e["category"] == "manual_verification_required" for e in d["exceptions"])


async def test_confirmed_duplicates_and_potential_duplicate_not_auto_rejected(client, users, invoices):
    c = await _detail(client, users["frank"], invoices[REF["C_duplicate"]]["id"])
    assert c["invoice"]["duplicate_status"] == "confirmed_duplicate" and c["duplicates"]
    e_inv = invoices[REF["E_potential_duplicate"]]
    assert e_inv["state"] == "exception_hold"  # routed to a human, not rejected
    e = await _detail(client, users["frank"], e_inv["id"])
    cand = e["duplicates"][0]
    assert cand["signals"] and Decimal(str(cand["score"])) > 0
    assert cand.get("decision") in (None, "", "pending")


async def test_duplicate_review_requires_reviewer(client, users, invoices):
    e = await _detail(client, users["frank"], invoices[REF["E_potential_duplicate"]]["id"])
    cid = e["duplicates"][0]["id"]
    r = await client.post(f"/api/duplicates/{cid}/review", headers=users["alice"],
                          json={"decision": "not_duplicate", "note": "clerk cannot decide this"})
    assert r.status_code == 403


def _fresh_scenario(base_key: str, number: str) -> dataset.Scenario:
    base = dataset.SCENARIO_BY_KEY[base_key]
    return dataclasses.replace(base, key=f"T_{number}", invoice_number=number, duplicate_of=None)


async def test_upload_processes_through_worker(client, users):
    sc = _fresh_scenario("F_missing_receipt", f"ACM-T-{uuid.uuid4().hex[:6].upper()}")
    data, name, mime = dataset.render(sc)
    r = await client.post("/api/invoices/upload", headers=users["alice"], files=[("files", (name, data, mime))])
    assert r.status_code == 200, r.text
    res = r.json()["results"][0]
    assert res["status"] == "accepted"
    await drain_worker()
    d = await _detail(client, users["alice"], res["invoice_id"])
    assert d["invoice"]["state"] == "exception_hold"
    assert any(e["category"] == "missing_goods_receipt" for e in d["exceptions"])
    assert d["document"]["sha256"] == hashlib.sha256(data).hexdigest()
    fields = {f["field_path"]: f for f in d["extraction"]["fields"]}
    f = fields["header.invoice_number"]
    assert f["value"] == sc.invoice_number and f["evidence_ref"] and f["evidence_verified"] is True
    # Byte-identical re-upload is a confirmed duplicate.
    r2 = await client.post("/api/invoices/upload", headers=users["alice"], files=[("files", (name, data, mime))])
    await drain_worker()
    d2 = await _detail(client, users["alice"], r2.json()["results"][0]["invoice_id"])
    assert d2["invoice"]["duplicate_status"] == "confirmed_duplicate"


@pytest.mark.parametrize("name,data,mime", [
    ("evil.exe", b"MZ\x90\x00binary", "application/octet-stream"),
    ("fake.pdf", b"this is not a pdf at all", "application/pdf"),
    ("empty.pdf", b"", "application/pdf"),
])
async def test_upload_rejects_bad_files(client, users, name, data, mime):
    r = await client.post("/api/invoices/upload", headers=users["alice"], files=[("files", (name, data, mime))])
    assert r.status_code in (200, 422)
    if r.status_code == 200:
        assert r.json()["results"][0]["status"] == "rejected"


async def test_upload_requires_permission(client, users):
    data, name, mime = dataset.render(_fresh_scenario("A_clean", "PERM-1"))
    r = await client.post("/api/invoices/upload", headers=users["frank"], files=[("files", (name, data, mime))])
    assert r.status_code == 403


def _signed(secret: str, body: bytes, ts: int | None = None) -> str:
    t = ts or int(time.time())
    mac = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={t},v1={mac}"


async def test_webhook_intake_signature_and_replay(client, users):
    r = await client.post("/api/intake/webhooks", headers=users["erin"], json={"name": f"erp-{uuid.uuid4().hex[:6]}"})
    assert r.status_code == 200, r.text
    hook = r.json()
    url, secret = hook["url"], hook["signing_secret"]
    data, name, _ = dataset.render(_fresh_scenario("F_missing_receipt", f"WH-{uuid.uuid4().hex[:6].upper()}"))
    event = {"event_id": uuid.uuid4().hex, "event_type": "invoice.received", "entity": "invoice",
             "occurred_at": "2026-12-01T10:00:00Z",
             "data": {"filename": name, "content_type": "application/pdf",
                      "content_base64": base64.b64encode(data).decode()}}
    body = json.dumps(event).encode()
    # Unsigned, wrong secret, and stale timestamp are rejected.
    assert (await client.post(url, content=body)).status_code in (401, 403)
    bad = await client.post(url, content=body, headers={"X-EIP-Signature": _signed("wrong-secret", body)})
    assert bad.status_code in (401, 403)
    stale = await client.post(url, content=body, headers={"X-EIP-Signature": _signed(secret, body, int(time.time()) - 7200)})
    assert stale.status_code in (401, 403)
    ok = await client.post(url, content=body, headers={"X-EIP-Signature": _signed(secret, body)})
    assert ok.status_code == 200 and ok.json()["status"] == "accepted", ok.text
    replay = await client.post(url, content=body, headers={"X-EIP-Signature": _signed(secret, body)})
    assert replay.json()["status"] == "duplicate_delivery"
    # Tampered body with a valid signature for different content.
    tampered = body.replace(b"invoice.received", b"invoice.receivedX")
    assert (await client.post(url, content=tampered, headers={"X-EIP-Signature": _signed(secret, body)})).status_code in (401, 403)
    await drain_worker()


async def test_simulated_mailbox_intake(client, users):
    data, name, mime = dataset.render(_fresh_scenario("F_missing_receipt", f"MB-{uuid.uuid4().hex[:6].upper()}"))
    r = await client.post("/api/intake/mailbox/simulate", headers=users["alice"],
                          data={"sender": "billing@supplier.example", "subject": "Invoice"},
                          files=[("files", (name, data, mime))])
    assert r.status_code == 200, r.text
    assert r.json()["simulated"] is True
    msgs = (await client.get("/api/intake/mailbox", headers=users["alice"])).json()["messages"]
    assert msgs
    await drain_worker()
