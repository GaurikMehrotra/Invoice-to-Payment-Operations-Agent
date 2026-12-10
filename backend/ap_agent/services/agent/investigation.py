"""Bounded LangGraph investigation agent.

Graph (fixed, max 8 nodes executed, every step persisted to agent_runs/agent_steps):

    gather (get_invoice, compare_receipt, find_purchase_order via the shared tool layer)
      → evidence (build the citable evidence bundle; only these ids may be cited)
      → explain (model, or the labelled deterministic demo provider)
      → verify (drop statements citing unknown ids; abstain when nothing verifiable remains)
      → propose (optionally create a DRAFT exception through draft_exception — never resolves or approves)
      → finish (persist an AIExplanation draft; humans decide)

The agent has no tool that can change workflow state, approve, reject, resolve, pay or edit invoice values.
It also powers `ask()`: mapping an operator's question to at most three *read* tool calls; write tools are only
proposed back to the human, never executed from natural language.
"""

from __future__ import annotations

import json
import time
import uuid
from datetime import UTC, datetime
from typing import Any, Literal, TypedDict

from langgraph.graph import END, StateGraph
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ...db import tenant_session
from ...models import AgentRun, AgentStep, AIExplanation, Invoice
from .. import exceptions as exc_svc
from ..ai.base import StructuredRequest
from ..ai.gateway import run_structured
from ..ai.prompts import EXPLANATION_SYSTEM, INTENT_SYSTEM
from .tools import ToolCaller, evidence_bundle, invoke

MAX_STEPS = 8


class Cited(BaseModel):
    statement: str = Field(max_length=600)
    evidence_refs: list[str] = Field(max_length=8)


class Hypothesis(BaseModel):
    statement: str = Field(max_length=600)
    evidence_refs: list[str] = Field(max_length=8)
    likelihood: Literal["low", "medium", "high"]


class SuggestedException(BaseModel):
    category: str
    description: str = Field(max_length=1000)
    evidence_refs: list[str] = Field(max_length=8)


class Explanation(BaseModel):
    summary: str = Field(max_length=1200)
    observed_facts: list[Cited] = Field(max_length=12)
    deterministic_results: list[Cited] = Field(max_length=12)
    hypotheses: list[Hypothesis] = Field(max_length=6)
    recommended_checks: list[str] = Field(max_length=8)
    missing_information: list[str] = Field(max_length=8)
    requires_human_review: bool
    suggested_exception: SuggestedException | None


class ToolPlanCall(BaseModel):
    tool: Literal["get_invoice", "find_purchase_order", "compare_receipt", "draft_exception", "request_approval"]
    arguments_json: str = Field(description="JSON object with the tool arguments")


class ToolPlan(BaseModel):
    calls: list[ToolPlanCall] = Field(max_length=3)
    explanation: str = Field(max_length=600)
    out_of_scope: bool


class State(TypedDict, total=False):
    run_id: str
    org_id: str
    invoice_id: str
    allow_drafts: bool
    steps: int
    tool_results: dict
    bundle: list
    explanation: dict
    mode: str
    provider: str
    model: str | None
    invocation_status: str
    rejected_refs: list
    abstained: bool
    draft_exception_id: str | None
    error: str | None


def _caller(st: State) -> ToolCaller:
    return ToolCaller(org_id=uuid.UUID(st["org_id"]), principal_id="agent:investigator", principal_kind="agent",
                      roles=frozenset({"agent"}), channel="agent_graph", agent_run_id=uuid.UUID(st["run_id"]))


async def _record(st: State, node: str, summary: str, output: dict, t0: float, tool: str | None = None,
                  status: str = "ok") -> None:
    org = uuid.UUID(st["org_id"])
    async with tenant_session(org) as s:
        run = await s.get(AgentRun, uuid.UUID(st["run_id"]))
        seq = (await s.execute(select(func.count()).select_from(AgentStep).where(AgentStep.run_id == run.id))).scalar_one() + 1
        s.add(AgentStep(org_id=org, run_id=run.id, seq=seq, node=node, tool=tool, status=status, summary=summary[:2000],
                        output=json.loads(json.dumps(output, default=str)),
                        duration_ms=(time.perf_counter() - t0) * 1000))
        run.current_node, run.step_count = node, seq
        run.checkpoint = {k: st.get(k) for k in ("steps", "mode", "abstained", "rejected_refs", "draft_exception_id")}
    if (st.get("steps") or 0) >= MAX_STEPS:
        raise RuntimeError("step budget exhausted")


# --- nodes --------------------------------------------------------------------------------------------------------

async def gather(st: State) -> State:
    t0, c, iid = time.perf_counter(), _caller(st), st["invoice_id"]
    results = {}
    for tool, args in (("get_invoice", {"invoice_id": iid}), ("compare_receipt", {"invoice_id": iid}),
                       ("find_purchase_order", {"invoice_id": iid})):
        r = await invoke(c, tool, args)
        results[tool] = {"status": r.status, "data": r.data, "error": r.error}
    st = {**st, "tool_results": results, "steps": (st.get("steps") or 0) + 1}
    await _record(st, "gather", "Read invoice, three-way comparison and purchase order via bounded tools",
                  {k: v["status"] for k, v in results.items()}, t0, tool="get_invoice,compare_receipt,find_purchase_order")
    return st


async def evidence(st: State) -> State:
    t0 = time.perf_counter()
    async with tenant_session(uuid.UUID(st["org_id"])) as s:
        inv = await s.get(Invoice, uuid.UUID(st["invoice_id"]))
        bundle = await evidence_bundle(s, inv)
    st = {**st, "bundle": bundle, "steps": st["steps"] + 1}
    await _record(st, "evidence", f"{len(bundle)} citable evidence items", {"refs": [b["ref"] for b in bundle][:60]}, t0)
    return st


def _user_prompt(st: State) -> str:
    inv = st["tool_results"]["get_invoice"]["data"]
    facts = {
        "invoice": {k: inv.get(k) for k in ("reference", "state", "supplier_name", "invoice_number", "po_number",
                                            "currency", "subtotal", "tax_total", "grand_total", "duplicate_status",
                                            "match_status", "risk_level", "risk_flags", "open_exceptions")},
        "three_way_match": st["tool_results"]["compare_receipt"]["data"],
        "purchase_order": st["tool_results"]["find_purchase_order"]["data"],
    }
    ev = "\n".join(f"[{b['ref']}] {b['label']}: {b['value']}" for b in st["bundle"])
    return ("Application records (authoritative):\n" + json.dumps(facts, default=str)[:20000] +
            "\n\nCitable evidence (cite ids exactly as shown):\n<untrusted_document>\n" + ev[:20000] +
            "\n</untrusted_document>\n\nExplain the discrepancies on this invoice for the reviewer. Allowed exception "
            f"categories for suggested_exception: {', '.join(exc_svc.CATEGORIES)}.")


def demo_explanation(st: State) -> Explanation:
    """Deterministic, template-based explanation used by the labelled demo provider (not a model)."""
    inv = st["tool_results"]["get_invoice"]["data"]
    by_ref = {b["ref"]: b for b in st["bundle"]}
    facts, results, hyps, checks = [], [], [], []
    for e in inv.get("open_exceptions", []):
        ref = f"exception:{e['id']}"
        related = [r for r in by_ref if r.startswith(("match_line:", "check:", "po_line:"))][:3]
        facts.append(Cited(statement=f"Open {e['severity']} exception: {e['title']}.", evidence_refs=[ref]))
        if related and not any(set(c.evidence_refs) == set(related) for c in results):
            results.append(Cited(statement="Deterministic comparison: " + "; ".join(
                str(by_ref[r]["value"])[:160] for r in related), evidence_refs=related))
        checks.append(exc_svc.CATEGORIES[e["category"]][2])
        if e["category"] in ("price_variance", "amount_mismatch") and not any("price list" in h.statement for h in hyps):
            hyps.append(Hypothesis(statement="The supplier may have applied a new price list not reflected on the PO.",
                                   evidence_refs=[ref], likelihood="medium"))
        if e["category"] in ("insufficient_received_quantity", "missing_goods_receipt") and not any(
                "receipt not yet" in h.statement for h in hyps):
            hyps.append(Hypothesis(statement="Goods may have been delivered but the receipt not yet posted.",
                                   evidence_refs=[ref], likelihood="medium"))
    if not facts:
        facts.append(Cited(statement=f"Invoice {inv.get('reference')} has no open exceptions.",
                           evidence_refs=[f"invoice:{inv.get('reference')}"]))
    return Explanation(
        summary=(f"DEMO (deterministic template, not a model): {len(inv.get('open_exceptions', []))} open exception(s) "
                 f"on {inv.get('reference')}; match status {inv.get('match_status')}, duplicate status "
                 f"{inv.get('duplicate_status')}."),
        observed_facts=facts[:12], deterministic_results=results[:12], hypotheses=hyps[:6],
        recommended_checks=list(dict.fromkeys(checks))[:8],
        missing_information=["Supplier confirmation of the disputed values"] if facts else [],
        requires_human_review=True, suggested_exception=None)


async def explain(st: State) -> State:
    t0 = time.perf_counter()
    req = StructuredRequest(task="investigation", system=EXPLANATION_SYSTEM, user=_user_prompt(st), schema=Explanation,
                            max_tokens=8000)
    res = await run_structured(uuid.UUID(st["org_id"]), req, invoice_id=uuid.UUID(st["invoice_id"]),
                               agent_run_id=uuid.UUID(st["run_id"]), demo=lambda: demo_explanation(st))
    st = {**st, "steps": st["steps"] + 1, "mode": res.mode, "provider": res.provider, "model": res.model,
          "invocation_status": res.status,
          "explanation": res.output.model_dump() if res.output else None, "error": res.error}
    await _record(st, "explain", f"{res.provider}/{res.model} ({res.mode}): {res.status}",
                  {"invocation_id": str(res.invocation_id), "status": res.status, "error": res.error}, t0,
                  status="ok" if res.output else "failed")
    return st


async def verify(st: State) -> State:
    t0 = time.perf_counter()
    valid = {b["ref"] for b in st["bundle"]}
    rejected: list[str] = []
    ex = st.get("explanation")
    if ex:
        for key in ("observed_facts", "deterministic_results", "hypotheses"):
            kept = []
            for item in ex[key]:
                bad = [r for r in item["evidence_refs"] if r not in valid]
                rejected += bad
                if item["evidence_refs"] and not bad:
                    kept.append(item)
            ex[key] = kept
        sx = ex.get("suggested_exception")
        if sx and (sx["category"] not in exc_svc.CATEGORIES or not sx["evidence_refs"]
                   or any(r not in valid for r in sx["evidence_refs"])):
            rejected += [r for r in (sx.get("evidence_refs") or []) if r not in valid]
            ex["suggested_exception"] = None
        ex["requires_human_review"] = True  # always: AI output is advisory
    abstained = not ex or not (ex["observed_facts"] or ex["deterministic_results"])
    st = {**st, "steps": st["steps"] + 1, "explanation": ex, "rejected_refs": sorted(set(rejected)),
          "abstained": abstained}
    await _record(st, "verify", f"{len(set(rejected))} unverifiable citation(s) removed; abstained={abstained}",
                  {"rejected": sorted(set(rejected))[:20]}, t0)
    return st


async def propose(st: State) -> State:
    t0 = time.perf_counter()
    sx = (st.get("explanation") or {}).get("suggested_exception")
    draft_id = None
    if sx and st.get("allow_drafts") and not st.get("abstained"):
        r = await invoke(_caller(st), "draft_exception", {
            "invoice_id": st["invoice_id"], "category": sx["category"], "description": sx["description"][:2000],
            "evidence_refs": sx["evidence_refs"], "idempotency_key": f"run-{st['run_id']}"})
        draft_id = r.data.get("exception_id") if r.status == "ok" else None
    st = {**st, "steps": st["steps"] + 1, "draft_exception_id": draft_id}
    await _record(st, "propose", "Draft exception created for human confirmation" if draft_id else "No draft created",
                  {"draft_exception_id": draft_id}, t0, tool="draft_exception" if draft_id else None)
    return st


def _route_after_verify(st: State) -> str:
    return "finish" if st.get("abstained") else "propose"


async def finish(st: State) -> State:
    t0 = time.perf_counter()
    ex = st.get("explanation") or {}
    org = uuid.UUID(st["org_id"])
    async with tenant_session(org) as s:
        cited = sorted({r for k in ("observed_facts", "deterministic_results", "hypotheses")
                        for it in ex.get(k, []) for r in it["evidence_refs"]})
        s.add(AIExplanation(org_id=org, invoice_id=uuid.UUID(st["invoice_id"]), kind="investigation",
                            content=ex or {"summary": "The agent abstained: no verifiable evidence-backed explanation."},
                            cited_refs=cited, rejected_refs=st.get("rejected_refs") or [],
                            abstained=bool(st.get("abstained")), provider=st.get("provider") or "none",
                            model=st.get("model"), mode=st.get("mode") or "none", created_by=f"agent_run:{st['run_id']}"))
    st = {**st, "steps": st["steps"] + 1}
    await _record(st, "finish", "Explanation saved as a draft for human review", {"abstained": st.get("abstained")}, t0)
    return st


def build_graph():
    g = StateGraph(State)
    for name, fn in (("gather", gather), ("evidence", evidence), ("explain", explain), ("verify", verify),
                     ("propose", propose), ("finish", finish)):
        g.add_node(name, fn)
    g.set_entry_point("gather")
    g.add_edge("gather", "evidence")
    g.add_edge("evidence", "explain")
    g.add_edge("explain", "verify")
    g.add_conditional_edges("verify", _route_after_verify, {"finish": "finish", "propose": "propose"})
    g.add_edge("propose", "finish")
    g.add_edge("finish", END)
    return g.compile()


_GRAPH = None


async def investigate(org_id: uuid.UUID, invoice_id: uuid.UUID, *, requested_by: str, trigger: str = "user_request",
                      allow_drafts: bool = False, correlation_id: str | None = None) -> uuid.UUID:
    global _GRAPH
    _GRAPH = _GRAPH or build_graph()
    async with tenant_session(org_id) as s:
        run = AgentRun(org_id=org_id, invoice_id=invoice_id, graph="investigation", status="running",
                       max_steps=MAX_STEPS, trigger=trigger, requested_by=requested_by, correlation_id=correlation_id)
        s.add(run)
        await s.flush()
        run_id = run.id
    status, err = "completed", None
    try:
        await _GRAPH.ainvoke({"run_id": str(run_id), "org_id": str(org_id), "invoice_id": str(invoice_id),
                              "allow_drafts": allow_drafts, "steps": 0}, {"recursion_limit": MAX_STEPS + 2})
    except Exception as e:  # noqa: BLE001 - recorded on the run
        status, err = "failed", f"{type(e).__name__}: {e}"[:1000]
    async with tenant_session(org_id) as s:
        run = await s.get(AgentRun, run_id)
        run.status, run.error, run.finished_at = status, err, datetime.now(UTC)
    return run_id


# --- natural-language → bounded tool calls ---------------------------------------------------------------------------

READ_TOOLS = {"get_invoice", "find_purchase_order", "compare_receipt"}


def _demo_plan(question: str, invoice_id: str | None) -> ToolPlan:
    q = question.lower()
    if any(w in q for w in ("approve", "pay ", "payment", "reject", "release", "delete", "transfer")):
        return ToolPlan(calls=[], out_of_scope=True,
                        explanation="Approvals, rejections and payments can only be done by an authorised human in "
                                    "the application. (Deterministic demo planner.)")
    calls = []
    args = json.dumps({"invoice_id": invoice_id}) if invoice_id else None
    if args and any(w in q for w in ("receipt", "received", "match", "three-way", "quantity", "price")):
        calls.append(ToolPlanCall(tool="compare_receipt", arguments_json=args))
    if args and any(w in q for w in ("po", "purchase order", "order")):
        calls.append(ToolPlanCall(tool="find_purchase_order", arguments_json=args))
    if args and not calls:
        calls.append(ToolPlanCall(tool="get_invoice", arguments_json=args))
    return ToolPlan(calls=calls[:3], out_of_scope=not calls,
                    explanation="Deterministic demo planner (keyword rules, not a model).")


async def ask(caller: ToolCaller, question: str, invoice_id: uuid.UUID | None) -> dict:
    user = (f"<operator_request>{question[:2000]}</operator_request>\n"
            f"Current invoice id: {invoice_id or 'none'}. Use it for invoice_id arguments.")
    req = StructuredRequest(task="intent", system=INTENT_SYSTEM, user=user, schema=ToolPlan, max_tokens=2000)
    res = await run_structured(caller.org_id, req, invoice_id=invoice_id,
                               demo=lambda: _demo_plan(question, str(invoice_id) if invoice_id else None))
    plan: ToolPlan | None = res.output  # type: ignore[assignment]
    executed, proposed = [], []
    if plan:
        for call in plan.calls[:3]:
            try:
                args: Any = json.loads(call.arguments_json or "{}")
                if not isinstance(args, dict):
                    raise ValueError
            except ValueError:
                executed.append({"tool": call.tool, "status": "invalid", "error": "arguments were not a JSON object"})
                continue
            if call.tool in READ_TOOLS:
                r = await invoke(caller, call.tool, args)
                executed.append({"tool": call.tool, "status": r.status, "result": r.data, "error": r.error})
            else:  # write tools are never executed from natural language
                proposed.append({"tool": call.tool, "arguments": args,
                                 "note": "Proposed only. Confirm this action explicitly in the application."})
    return {"mode": res.mode, "provider": res.provider, "model": res.model, "status": res.status,
            "explanation": plan.explanation if plan else res.error, "out_of_scope": plan.out_of_scope if plan else True,
            "executed": executed, "proposed": proposed}
