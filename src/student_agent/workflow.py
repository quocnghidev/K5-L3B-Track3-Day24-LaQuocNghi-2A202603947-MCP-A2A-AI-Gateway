from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from . import OUTPUT_SCHEMA_VERSION
from .fallback import insufficient_evidence_output
from .resilience import ResilientGateway
from .trace import TraceWriter

_DELIVERY_KEYWORDS = (
    "late",
    "promised date",
    "never received",
    "arrived",
    "shipping",
    "package",
    "deliver",
)
_PAYMENT_KEYWORDS = (
    "charge",
    "payment",
    "price",
    "amount",
    "statement",
    "double",
    "twice",
    "extra",
    "more than one",
    "match",
)


class _TraceHelper:
    """Emit observable workflow events and track consumed evidence refs for one case."""

    def __init__(self, trace: TraceWriter, case_id: str) -> None:
        self._trace = trace
        self._case_id = case_id
        self.consumed_refs: set[str] = set()

    def assign(self, target: str, decision_code: str) -> None:
        self._trace.emit(
            case_id=self._case_id,
            event_type="task_assigned",
            actor="coordinator",
            target=target,
            decision_code=decision_code,
        )

    def consumed(self, actor: str, tool_name: str, evidence: dict[str, Any]) -> str:
        ref = str(evidence["evidence_ref"])
        self.consumed_refs.add(ref)
        self._trace.emit(
            case_id=self._case_id,
            event_type="tool_result_consumed",
            actor=actor,
            tool_name=tool_name,
            evidence_refs=[ref],
        )
        return ref

    def handoff(
        self, actor: str, decision_code: str, evidence_refs: list[str] | None = None
    ) -> None:
        self._trace.emit(
            case_id=self._case_id,
            event_type="handoff",
            actor=actor,
            target="coordinator",
            decision_code=decision_code,
            evidence_refs=evidence_refs,
        )

    def policy_decided(self, decision_code: str, evidence_refs: list[str]) -> None:
        self._trace.emit(
            case_id=self._case_id,
            event_type="policy_decided",
            actor="policy-agent",
            decision_code=decision_code,
            evidence_refs=evidence_refs,
        )

    def verified(self, decision_code: str, evidence_refs: list[str]) -> None:
        self._trace.emit(
            case_id=self._case_id,
            event_type="verification_completed",
            actor="verifier",
            decision_code=decision_code,
            evidence_refs=evidence_refs,
        )


def _parse_dt(value: str) -> datetime:
    normalized = value.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is not None:
        dt = dt.astimezone(UTC).replace(tzinfo=None)
    return dt


def _calendar_day(value: str) -> str:
    return value.strip()[:10]


def _round_brl(amount: float) -> float:
    return round(float(amount), 2)


def _dedup(items: list[str]) -> list[str]:
    return list(dict.fromkeys(items))


def _classify_intent(message: str) -> str:
    lowered = message.lower()
    if any(kw in lowered for kw in _DELIVERY_KEYWORDS):
        return "delivery"
    if any(kw in lowered for kw in _PAYMENT_KEYWORDS):
        return "payment"
    return "general"


async def _order_agent_get_order(
    cid: str, order_id: str, gateway: ResilientGateway, tracer: _TraceHelper
) -> tuple[dict[str, Any], str]:
    tracer.assign("order-agent", "LOOKUP_ORDER")
    ev = await gateway.call("get_order", case_id=cid, order_id=order_id)
    ref = tracer.consumed("order-agent", "get_order", ev)
    data = ev["data"]
    code = "ORDER_FOUND" if data.get("found", True) else "ORDER_NOT_FOUND"
    tracer.handoff("order-agent", code, [ref])
    return data, ref


async def _order_agent_get_items(
    cid: str, order_id: str, gateway: ResilientGateway, tracer: _TraceHelper
) -> tuple[list[dict[str, Any]], str]:
    tracer.assign("order-agent", "LOOKUP_ITEMS")
    ev = await gateway.call("get_order_items", case_id=cid, order_id=order_id)
    ref = tracer.consumed("order-agent", "get_order_items", ev)
    items = ev["data"].get("items", [])
    tracer.handoff("order-agent", "ITEMS_LOADED" if items else "NO_ITEMS", [ref])
    return items, ref


async def _payment_agent(
    cid: str, order_id: str, gateway: ResilientGateway, tracer: _TraceHelper
) -> tuple[list[dict[str, Any]], str]:
    tracer.assign("payment-agent", "CHECK_PAYMENTS")
    ev = await gateway.call("get_payments", case_id=cid, order_id=order_id)
    ref = tracer.consumed("payment-agent", "get_payments", ev)
    payments = ev["data"].get("payments", [])
    tracer.handoff("payment-agent", "PAYMENTS_LOADED", [ref])
    return payments, ref


async def _shipment_agent(
    cid: str, order_id: str, gateway: ResilientGateway, tracer: _TraceHelper
) -> tuple[dict[str, Any], str]:
    tracer.assign("shipment-agent", "CHECK_SHIPMENT")
    ev = await gateway.call("get_shipment", case_id=cid, order_id=order_id)
    ref = tracer.consumed("shipment-agent", "get_shipment", ev)
    data = ev["data"]
    code = "SHIPMENT_LOADED" if data.get("found", True) else "SHIPMENT_NOT_FOUND"
    tracer.handoff("shipment-agent", code, [ref])
    return data, ref


async def _refund_agent(
    cid: str, order_id: str, gateway: ResilientGateway, tracer: _TraceHelper
) -> tuple[list[dict[str, Any]], str]:
    tracer.assign("refund-agent", "CHECK_REFUNDS")
    ev = await gateway.call("get_refunds", case_id=cid, order_id=order_id)
    ref = tracer.consumed("refund-agent", "get_refunds", ev)
    refunds = ev["data"].get("refunds", [])
    tracer.handoff("refund-agent", "REFUNDS_FOUND" if refunds else "NO_REFUNDS", [ref])
    return refunds, ref


async def _policy_agent(
    cid: str, topic: str, gateway: ResilientGateway, tracer: _TraceHelper
) -> tuple[dict[str, Any], str]:
    tracer.assign("policy-agent", f"GET_POLICY_{topic.upper()}")
    ev = await gateway.call("get_policy", case_id=cid, topic=topic)
    ref = tracer.consumed("policy-agent", "get_policy", ev)
    tracer.policy_decided(f"APPLY_{topic.upper()}_POLICY", [ref])
    tracer.handoff("policy-agent", f"POLICY_{topic.upper()}_READY", [ref])
    return ev["data"], ref


def _build_output(
    *,
    case_id: str,
    primary_issue: str,
    case_status: str,
    confidence: float,
    order_ids: list[str],
    item_ids: list[str],
    seller_ids: list[str],
    payment_references: list[str],
    shipment_ids: list[str],
    ranked_causes: list[dict[str, Any]],
    responsible_parties: list[dict[str, Any]],
    evidence_refs: list[str],
    data_conflicts: list[dict[str, Any]],
    recommended_refund_brl: float,
    refund_lines: list[dict[str, Any]],
    resolution_actions: list[str],
) -> dict[str, Any]:
    return {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "case_id": case_id,
        "assessment": {
            "primary_issue": primary_issue,
            "case_status": case_status,
            "confidence": round(float(confidence), 4),
        },
        "affected_entities": {
            "order_ids": _dedup(order_ids),
            "item_ids": _dedup(item_ids),
            "seller_ids": _dedup(seller_ids),
            "payment_references": _dedup(payment_references),
            "shipment_ids": _dedup(shipment_ids),
        },
        "root_cause_analysis": {
            "ranked_causes": ranked_causes,
            "responsible_parties": responsible_parties,
        },
        "evidence_refs": _dedup(evidence_refs),
        "data_conflicts": data_conflicts,
        "financial_resolution": {
            "currency": "BRL",
            "recommended_refund_brl": _round_brl(recommended_refund_brl),
            "refund_lines": refund_lines,
        },
        "resolution_actions": _dedup(resolution_actions),
    }


def _verify_output(output: dict[str, Any], tracer: _TraceHelper) -> dict[str, Any]:
    """Verify cross-field invariants, evidence provenance, and totals before finalizing."""
    cid = output["case_id"]
    assessment = output["assessment"]
    primary_issue = assessment["primary_issue"]
    case_status = assessment["case_status"]
    confidence = assessment["confidence"]
    refs = output["evidence_refs"]
    fin = output["financial_resolution"]
    refund_total = _round_brl(fin["recommended_refund_brl"])
    lines = fin["refund_lines"]
    actions = output["resolution_actions"]
    seller_ids = set(output["affected_entities"]["seller_ids"])
    parties = output["root_cause_analysis"]["responsible_parties"]

    ok = True
    if not refs or any(ref not in tracer.consumed_refs for ref in refs):
        ok = False
    if not (0.0 <= confidence <= 1.0):
        ok = False
    if any(line["amount_brl"] < 0 for line in lines):
        ok = False
    if _round_brl(sum(line["amount_brl"] for line in lines)) != refund_total:
        ok = False
    if case_status == "no_action" and (
        refund_total != 0.0
        or bool(lines)
        or any(a.startswith(("REFUND_", "ISSUE_", "REISSUE_")) for a in actions)
    ):
        ok = False
    if case_status == "action_required" and not actions:
        ok = False
    if primary_issue == "insufficient_evidence" and (
        case_status != "needs_investigation"
        or refund_total != 0.0
        or bool(lines)
        or confidence > 0.35
    ):
        ok = False
    if any(
        p["party_type"] == "seller" and p.get("party_id") not in seller_ids for p in parties
    ):
        ok = False

    if not ok:
        valid_refs = [r for r in refs if r in tracer.consumed_refs]
        downgraded = insufficient_evidence_output(
            cid, reason="VERIFIER_INVARIANT_FAILED", evidence_refs=valid_refs
        )
        tracer.verified("DOWNGRADED_INVARIANT_FAILED", downgraded["evidence_refs"])
        return downgraded

    decision = (
        "PASS_INSUFFICIENT_EVIDENCE" if primary_issue == "insufficient_evidence" else "PASS"
    )
    tracer.verified(decision, refs)
    return output


async def solve_case(
    case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter
) -> dict[str, Any]:
    """Multi-agent coordinator + specialists + verifier workflow for Day 24."""
    cid = str(case["case_id"])
    tracer = _TraceHelper(trace, cid)
    order_ids = case.get("referenced_order_ids") or []
    order_id = str(order_ids[0]) if order_ids else None

    if not order_id:
        draft = _build_output(
            case_id=cid,
            primary_issue="insufficient_evidence",
            case_status="needs_investigation",
            confidence=0.25,
            order_ids=[],
            item_ids=[],
            seller_ids=[],
            payment_references=[],
            shipment_ids=[],
            ranked_causes=[{"cause_code": "MISSING_ORDER_ID", "rank": 1}],
            responsible_parties=[{"party_type": "unknown", "party_id": None}],
            evidence_refs=[],
            data_conflicts=[],
            recommended_refund_brl=0.0,
            refund_lines=[],
            resolution_actions=["ESCALATE_TO_MANUAL_REVIEW"],
        )
        return _verify_output(draft, tracer)

    order_data, order_ref = await _order_agent_get_order(cid, order_id, gateway, tracer)
    if not order_data.get("found", True):
        draft = _build_output(
            case_id=cid,
            primary_issue="insufficient_evidence",
            case_status="needs_investigation",
            confidence=0.25,
            order_ids=[],
            item_ids=[],
            seller_ids=[],
            payment_references=[],
            shipment_ids=[],
            ranked_causes=[{"cause_code": "ORDER_NOT_FOUND", "rank": 1}],
            responsible_parties=[{"party_type": "unknown", "party_id": None}],
            evidence_refs=[order_ref],
            data_conflicts=[],
            recommended_refund_brl=0.0,
            refund_lines=[],
            resolution_actions=["ESCALATE_TO_MANUAL_REVIEW"],
        )
        return _verify_output(draft, tracer)

    order_status = str(order_data.get("order_status", ""))

    if order_status == "canceled":
        refunds, refunds_ref = await _refund_agent(cid, order_id, gateway, tracer)
        if refunds:
            _, policy_ref = await _policy_agent(cid, "refund_sla", gateway, tracer)
            pay_refs = _dedup(
                [str(r["payment_reference"]) for r in refunds if r.get("payment_reference")]
            )
            failed = [r for r in refunds if r.get("status") == "failed"]
            if failed:
                refund_lines = [
                    {
                        "reason_code": "REISSUE_FAILED_REFUND",
                        "amount_brl": _round_brl(r["amount"]),
                        "entity_id": str(r["refund_id"]),
                    }
                    for r in failed
                ]
                draft = _build_output(
                    case_id=cid,
                    primary_issue="refund_failed",
                    case_status="action_required",
                    confidence=0.95,
                    order_ids=[order_id],
                    item_ids=[],
                    seller_ids=[],
                    payment_references=pay_refs,
                    shipment_ids=[],
                    ranked_causes=[{"cause_code": "REFUND_FAILED_PAYMENT_PROVIDER", "rank": 1}],
                    responsible_parties=[{"party_type": "payment_provider", "party_id": None}],
                    evidence_refs=[order_ref, refunds_ref, policy_ref],
                    data_conflicts=[],
                    recommended_refund_brl=sum(line["amount_brl"] for line in refund_lines),
                    refund_lines=refund_lines,
                    resolution_actions=["REISSUE_REFUND", "NOTIFY_CUSTOMER"],
                )
            else:
                draft = _build_output(
                    case_id=cid,
                    primary_issue="refund_pending",
                    case_status="no_action",
                    confidence=0.95,
                    order_ids=[order_id],
                    item_ids=[],
                    seller_ids=[],
                    payment_references=pay_refs,
                    shipment_ids=[],
                    ranked_causes=[{"cause_code": "REFUND_PENDING_WITHIN_SLA", "rank": 1}],
                    responsible_parties=[{"party_type": "payment_provider", "party_id": None}],
                    evidence_refs=[order_ref, refunds_ref, policy_ref],
                    data_conflicts=[],
                    recommended_refund_brl=0.0,
                    refund_lines=[],
                    resolution_actions=["INFORM_CUSTOMER_EXPECTED_REFUND_DATE"],
                )
            return _verify_output(draft, tracer)

        payments, payments_ref = await _payment_agent(cid, order_id, gateway, tracer)
        _, policy_ref = await _policy_agent(cid, "refund", gateway, tracer)
        captured = [p for p in payments if p.get("status") == "captured"]
        captured_total = _round_brl(sum(float(p["payment_value"]) for p in captured))
        draft = _build_output(
            case_id=cid,
            primary_issue="canceled_order_paid",
            case_status="action_required",
            confidence=0.95,
            order_ids=[order_id],
            item_ids=[],
            seller_ids=[],
            payment_references=[str(p["payment_reference"]) for p in captured],
            shipment_ids=[],
            ranked_causes=[{"cause_code": "CANCELED_ORDER_CAPTURED_PAYMENT", "rank": 1}],
            responsible_parties=[{"party_type": "platform", "party_id": None}],
            evidence_refs=[order_ref, payments_ref, policy_ref],
            data_conflicts=[],
            recommended_refund_brl=captured_total,
            refund_lines=[
                {
                    "reason_code": "CANCELED_ORDER_FULL_REFUND",
                    "amount_brl": captured_total,
                    "entity_id": order_id,
                }
            ],
            resolution_actions=["ISSUE_FULL_REFUND", "NOTIFY_CUSTOMER"],
        )
        return _verify_output(draft, tracer)

    if order_status == "unavailable":
        items, items_ref = await _order_agent_get_items(cid, order_id, gateway, tracer)
        payments, payments_ref = await _payment_agent(cid, order_id, gateway, tracer)
        _, policy_ref = await _policy_agent(cid, "refund", gateway, tracer)
        captured = [p for p in payments if p.get("status") == "captured"]
        captured_total = _round_brl(sum(float(p["payment_value"]) for p in captured))
        item_ids = [str(it["item_id"]) for it in items]
        seller_ids = sorted({str(it["seller_id"]) for it in items if it.get("seller_id")})
        parties = (
            [{"party_type": "seller", "party_id": sid} for sid in seller_ids]
            if seller_ids
            else [{"party_type": "platform", "party_id": None}]
        )
        draft = _build_output(
            case_id=cid,
            primary_issue="unavailable_order_paid",
            case_status="action_required",
            confidence=0.95,
            order_ids=[order_id],
            item_ids=item_ids,
            seller_ids=seller_ids,
            payment_references=[str(p["payment_reference"]) for p in captured],
            shipment_ids=[],
            ranked_causes=[{"cause_code": "UNAVAILABLE_ORDER_CAPTURED_PAYMENT", "rank": 1}],
            responsible_parties=parties,
            evidence_refs=[order_ref, items_ref, payments_ref, policy_ref],
            data_conflicts=[],
            recommended_refund_brl=captured_total,
            refund_lines=[
                {
                    "reason_code": "UNAVAILABLE_ORDER_FULL_REFUND",
                    "amount_brl": captured_total,
                    "entity_id": order_id,
                }
            ],
            resolution_actions=["ISSUE_FULL_REFUND", "NOTIFY_CUSTOMER"],
        )
        return _verify_output(draft, tracer)

    intent = _classify_intent(str(case.get("customer_message", "")))

    if intent == "delivery":
        ship_data, ship_ref = await _shipment_agent(cid, order_id, gateway, tracer)
        ship_found = bool(ship_data.get("found", True))
        data_conflicts: list[dict[str, Any]] = []
        extra_refs: list[str] = []

        order_delivered = order_data.get("order_delivered_customer_date")
        ship_delivered = ship_data.get("delivered_at") if ship_found else None
        if order_delivered and ship_delivered and order_delivered != ship_delivered:
            _, ds_policy_ref = await _policy_agent(cid, "data_sources", gateway, tracer)
            extra_refs.append(ds_policy_ref)
            data_conflicts.append(
                {
                    "field": "delivered_at",
                    "sources": ["order", "shipment"],
                    "selected_source": "shipment",
                    "resolution_code": "POLICY_SHIPMENT_AUTHORITATIVE",
                }
            )

        delivered_at = ship_delivered if ship_found else order_delivered
        estimated = (
            ship_data.get("estimated_delivery_date")
            if ship_found
            else order_data.get("order_estimated_delivery_date")
        )
        is_late = bool(
            delivered_at and estimated and _calendar_day(delivered_at) > _calendar_day(estimated)
        )
        shipment_ids = (
            [str(ship_data["shipment_id"])]
            if ship_found and ship_data.get("shipment_id")
            else []
        )

        if not is_late:
            _, policy_late_ref = await _policy_agent(cid, "late_delivery", gateway, tracer)
            draft = _build_output(
                case_id=cid,
                primary_issue="unsupported_claim",
                case_status="no_action",
                confidence=0.95,
                order_ids=[order_id],
                item_ids=[],
                seller_ids=[],
                payment_references=[],
                shipment_ids=shipment_ids,
                ranked_causes=[{"cause_code": "DELIVERED_ON_TIME_CLAIM_UNSUPPORTED", "rank": 1}],
                responsible_parties=[{"party_type": "customer", "party_id": None}],
                evidence_refs=[order_ref, ship_ref, policy_late_ref, *extra_refs],
                data_conflicts=data_conflicts,
                recommended_refund_brl=0.0,
                refund_lines=[],
                resolution_actions=["SHARE_DELIVERY_PROOF", "CLOSE_NO_ACTION"],
            )
            return _verify_output(draft, tracer)

        items, items_ref = await _order_agent_get_items(cid, order_id, gateway, tracer)
        _, policy_late_ref = await _policy_agent(cid, "late_delivery", gateway, tracer)
        item_ids = [str(it["item_id"]) for it in items]
        seller_ids = sorted({str(it["seller_id"]) for it in items if it.get("seller_id")})
        total_freight = _round_brl(sum(float(it["freight_value"]) for it in items))
        handed_dt = _parse_dt(str(ship_data["handed_to_carrier_at"]))
        max_limit_dt = max(_parse_dt(str(it["shipping_limit_date"])) for it in items)

        if handed_dt > max_limit_dt:
            late_sellers = sorted(
                {
                    str(it["seller_id"])
                    for it in items
                    if it.get("seller_id")
                    and _parse_dt(str(it["shipping_limit_date"])) < handed_dt
                }
            ) or seller_ids
            draft = _build_output(
                case_id=cid,
                primary_issue="late_delivery_seller",
                case_status="action_required",
                confidence=0.95,
                order_ids=[order_id],
                item_ids=item_ids,
                seller_ids=seller_ids,
                payment_references=[],
                shipment_ids=shipment_ids,
                ranked_causes=[{"cause_code": "SELLER_LATE_HANDOFF", "rank": 1}],
                responsible_parties=[
                    {"party_type": "seller", "party_id": sid} for sid in late_sellers
                ],
                evidence_refs=[order_ref, items_ref, ship_ref, policy_late_ref, *extra_refs],
                data_conflicts=data_conflicts,
                recommended_refund_brl=total_freight,
                refund_lines=[
                    {
                        "reason_code": "LATE_DELIVERY_FREIGHT_REFUND",
                        "amount_brl": total_freight,
                        "entity_id": order_id,
                    }
                ],
                resolution_actions=["REFUND_FREIGHT", "NOTIFY_SELLER", "NOTIFY_CUSTOMER"],
            )
        else:
            carrier_id = ship_data.get("carrier_id")
            draft = _build_output(
                case_id=cid,
                primary_issue="late_delivery_logistics",
                case_status="action_required",
                confidence=0.95,
                order_ids=[order_id],
                item_ids=item_ids,
                seller_ids=seller_ids,
                payment_references=[],
                shipment_ids=shipment_ids,
                ranked_causes=[{"cause_code": "CARRIER_TRANSIT_DELAY", "rank": 1}],
                responsible_parties=[
                    {
                        "party_type": "logistics_provider",
                        "party_id": str(carrier_id) if carrier_id else None,
                    }
                ],
                evidence_refs=[order_ref, items_ref, ship_ref, policy_late_ref, *extra_refs],
                data_conflicts=data_conflicts,
                recommended_refund_brl=total_freight,
                refund_lines=[
                    {
                        "reason_code": "LATE_DELIVERY_FREIGHT_REFUND",
                        "amount_brl": total_freight,
                        "entity_id": order_id,
                    }
                ],
                resolution_actions=["REFUND_FREIGHT", "LOG_CARRIER_DELAY", "NOTIFY_CUSTOMER"],
            )
        return _verify_output(draft, tracer)

    # Payment or general branch for delivered orders
    items, items_ref = await _order_agent_get_items(cid, order_id, gateway, tracer)
    payments, payments_ref = await _payment_agent(cid, order_id, gateway, tracer)
    _, policy_pay_ref = await _policy_agent(cid, "payments", gateway, tracer)

    captured = [p for p in payments if p.get("status") == "captured"]
    item_ids = [str(it["item_id"]) for it in items]
    seller_ids = sorted({str(it["seller_id"]) for it in items if it.get("seller_id")})
    pay_refs = [str(p["payment_reference"]) for p in captured]
    item_total = _round_brl(
        sum(float(it["price"]) + float(it["freight_value"]) for it in items)
    )
    captured_total = _round_brl(sum(float(p["payment_value"]) for p in captured))

    # Group captures by (authorization_id, rounded_amount) to detect duplicate captures
    groups: dict[tuple[Any, float], list[dict[str, Any]]] = {}
    for pay in captured:
        key = (pay.get("authorization_id"), _round_brl(pay["payment_value"]))
        groups.setdefault(key, []).append(pay)
    extra_duplicates: list[dict[str, Any]] = []
    for group in groups.values():
        if len(group) > 1:
            ordered = sorted(
                group,
                key=lambda p: (int(p.get("payment_sequential", 0)), str(p.get("captured_at", ""))),
            )
            extra_duplicates.extend(ordered[1:])

    base_refs = [order_ref, items_ref, payments_ref, policy_pay_ref]
    if extra_duplicates:
        refund_lines = [
            {
                "reason_code": "DUPLICATE_CHARGE_REFUND",
                "amount_brl": _round_brl(p["payment_value"]),
                "entity_id": str(p["payment_reference"]),
            }
            for p in extra_duplicates
        ]
        draft = _build_output(
            case_id=cid,
            primary_issue="duplicate_charge",
            case_status="action_required",
            confidence=0.95,
            order_ids=[order_id],
            item_ids=item_ids,
            seller_ids=seller_ids,
            payment_references=pay_refs,
            shipment_ids=[],
            ranked_causes=[{"cause_code": "DUPLICATE_PAYMENT_CAPTURE", "rank": 1}],
            responsible_parties=[{"party_type": "payment_provider", "party_id": None}],
            evidence_refs=base_refs,
            data_conflicts=[],
            recommended_refund_brl=sum(line["amount_brl"] for line in refund_lines),
            refund_lines=refund_lines,
            resolution_actions=["REFUND_DUPLICATE_CAPTURE", "NOTIFY_CUSTOMER"],
        )
    elif captured_total > item_total + 0.02:
        overcharge = _round_brl(captured_total - item_total)
        entity_id = str(captured[0]["payment_reference"]) if len(captured) == 1 else order_id
        draft = _build_output(
            case_id=cid,
            primary_issue="payment_mismatch",
            case_status="action_required",
            confidence=0.95,
            order_ids=[order_id],
            item_ids=item_ids,
            seller_ids=seller_ids,
            payment_references=pay_refs,
            shipment_ids=[],
            ranked_causes=[{"cause_code": "PAYMENT_OVERCHARGE", "rank": 1}],
            responsible_parties=[{"party_type": "payment_provider", "party_id": None}],
            evidence_refs=base_refs,
            data_conflicts=[],
            recommended_refund_brl=overcharge,
            refund_lines=[
                {
                    "reason_code": "PAYMENT_OVERCHARGE_REFUND",
                    "amount_brl": overcharge,
                    "entity_id": entity_id,
                }
            ],
            resolution_actions=["REFUND_OVERCHARGE", "NOTIFY_CUSTOMER"],
        )
    elif len(captured) > 1 and abs(captured_total - item_total) <= 0.02:
        draft = _build_output(
            case_id=cid,
            primary_issue="valid_split_payment",
            case_status="no_action",
            confidence=0.95,
            order_ids=[order_id],
            item_ids=item_ids,
            seller_ids=seller_ids,
            payment_references=pay_refs,
            shipment_ids=[],
            ranked_causes=[{"cause_code": "VALID_SPLIT_PAYMENT_RECONCILED", "rank": 1}],
            responsible_parties=[{"party_type": "customer", "party_id": None}],
            evidence_refs=base_refs,
            data_conflicts=[],
            recommended_refund_brl=0.0,
            refund_lines=[],
            resolution_actions=["EXPLAIN_SPLIT_PAYMENT"],
        )
    else:
        draft = _build_output(
            case_id=cid,
            primary_issue="unsupported_claim",
            case_status="no_action",
            confidence=0.8,
            order_ids=[order_id],
            item_ids=item_ids,
            seller_ids=seller_ids,
            payment_references=pay_refs,
            shipment_ids=[],
            ranked_causes=[{"cause_code": "PAYMENT_RECONCILED_NO_ISSUE", "rank": 1}],
            responsible_parties=[{"party_type": "customer", "party_id": None}],
            evidence_refs=base_refs,
            data_conflicts=[],
            recommended_refund_brl=0.0,
            refund_lines=[],
            resolution_actions=["CLOSE_NO_ACTION"],
        )
    return _verify_output(draft, tracer)
