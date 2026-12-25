"""Strict scorer for the FairMeet TravelMode-50 benchmark."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from typing import Any, Mapping, Sequence

from ..decision import AgentAction, AgentDecision
from .predictions import FileDecisionBackend
from .sim_adapter import DEFAULT_SPLITS, load_request_token_mapping, load_sim_dataset


def _origin(value: Any) -> str | None:
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, Mapping):
        raw = value.get("raw_text")
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    return None


def _participant_map(values: Any) -> dict[str, Mapping[str, Any]]:
    if not isinstance(values, (list, tuple)):
        return {}
    result: dict[str, Mapping[str, Any]] = {}
    for value in values:
        if not isinstance(value, Mapping):
            continue
        participant_id = value.get("participant_id")
        if isinstance(participant_id, str) and participant_id.strip():
            result[participant_id] = value
    return result


def _travel(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {}
    return {
        "primary_mode": value.get("primary_mode"),
        "fallback_mode": value.get("fallback_mode"),
        "mode_policy": value.get("mode_policy"),
        "evidence_message_ids": list(value.get("evidence_message_ids", ())),
    }


def _mode_tuple(value: Any) -> tuple[Any, Any, Any]:
    travel = _travel(value)
    return travel.get("primary_mode"), travel.get("fallback_mode"), travel.get("mode_policy")


def _uses_taxi(value: Any) -> bool:
    primary, fallback, _ = _mode_tuple(value)
    return primary == "taxi" or fallback == "taxi"


def _providers(value: Any) -> tuple[str | None, str | None]:
    primary, fallback, _ = _mode_tuple(value)
    primary_provider = "driving" if primary == "taxi" else "transit" if primary == "metro" else None
    fallback_provider = "driving" if fallback == "taxi" else "transit" if fallback == "metro" else None
    return primary_provider, fallback_provider


def score_travelmode_predictions(
    dataset: str | Path,
    predictions: str | Path,
    mapping: str | Path,
    *,
    splits: Sequence[str] = DEFAULT_SPLITS,
) -> dict[str, Any]:
    """Score strict token predictions against private TravelMode labels."""

    cases = load_sim_dataset(dataset, splits)
    token_mapping = load_request_token_mapping(mapping)
    token_mapping.validate_conversation_ids(case.sample_id for case in cases)
    backend = FileDecisionBackend(predictions, expected_request_tokens=token_mapping.request_tokens)
    conversation_to_token = token_mapping.conversation_to_token

    totals = {
        "cases": len(cases),
        "participants": 0,
        "action_exact": 0,
        "participant_set_exact": 0,
        "origin_exact": 0,
        "mode_exact": 0,
        "evidence_exact": 0,
        "travel_exact": 0,
        "needs_exact": 0,
        "provider_exact": 0,
        "case_exact": 0,
        "unnecessary_taxi_assumptions": 0,
        "missed_taxi_intents": 0,
    }
    by_category: dict[str, dict[str, int]] = defaultdict(lambda: {"cases": 0, "case_exact": 0})
    failures: list[dict[str, Any]] = []

    for case in cases:
        token = conversation_to_token[case.sample_id]
        decision: AgentDecision = backend.predict(replace(case.context, conversation_id=token))
        expected_participants = _participant_map(case.gold.constraints.get("participants", []))
        predicted_participants = _participant_map(decision.participants)
        provider_rows = _participant_map(case.hidden_space.get("provider_routing", []))
        totals["participants"] += len(expected_participants)
        action_exact = decision.action.value == case.gold.expected_action
        participant_set_exact = set(predicted_participants) == set(expected_participants)
        totals["action_exact"] += action_exact
        totals["participant_set_exact"] += participant_set_exact
        case_ok = action_exact and participant_set_exact and not decision.missing_fields and not decision.hard_conflicts
        mismatch_fields: set[str] = set()

        for participant_id, expected in expected_participants.items():
            predicted = predicted_participants.get(participant_id, {})
            expected_travel = _travel(expected.get("travel"))
            predicted_travel = _travel(predicted.get("travel"))
            origin_ok = _origin(predicted.get("origin")) == _origin(expected.get("origin"))
            mode_ok = _mode_tuple(predicted_travel) == _mode_tuple(expected_travel)
            evidence_ok = predicted_travel.get("evidence_message_ids") == expected_travel.get("evidence_message_ids")
            travel_ok = predicted_travel == expected_travel
            needs_ok = dict(predicted.get("needs", {})) == dict(expected.get("needs", {}))
            expected_provider = provider_rows.get(participant_id, {})
            predicted_primary_provider, predicted_fallback_provider = _providers(predicted_travel)
            provider_ok = predicted_primary_provider == expected_provider.get("primary_provider")
            if "fallback_provider" in expected_provider:
                provider_ok = provider_ok and predicted_fallback_provider == expected_provider.get("fallback_provider")
            else:
                provider_ok = provider_ok and predicted_fallback_provider is None
            totals["origin_exact"] += origin_ok
            totals["mode_exact"] += mode_ok
            totals["evidence_exact"] += evidence_ok
            totals["travel_exact"] += travel_ok
            totals["needs_exact"] += needs_ok
            totals["provider_exact"] += provider_ok
            if not _uses_taxi(expected_travel) and _uses_taxi(predicted_travel):
                totals["unnecessary_taxi_assumptions"] += 1
            if _uses_taxi(expected_travel) and not _uses_taxi(predicted_travel):
                totals["missed_taxi_intents"] += 1
            for field, ok in (
                ("origin", origin_ok),
                ("mode", mode_ok),
                ("evidence", evidence_ok),
                ("needs", needs_ok),
                ("provider", provider_ok),
            ):
                if not ok:
                    mismatch_fields.add(f"{participant_id}.{field}")
            case_ok = case_ok and origin_ok and travel_ok and needs_ok and provider_ok

        totals["case_exact"] += case_ok
        category = case.metadata.category
        by_category[category]["cases"] += 1
        by_category[category]["case_exact"] += case_ok
        if not case_ok:
            failures.append(
                {
                    "sample_id": case.sample_id,
                    "category": category,
                    "fields": sorted(mismatch_fields),
                    "predicted_action": decision.action.value,
                }
            )

    case_total = totals["cases"]
    participant_total = totals["participants"]
    return {
        "dataset": str(dataset),
        "splits": list(splits),
        "protocol": {"complete_predictions": len(backend.request_tokens), "expected": case_total},
        "cases": {
            "total": case_total,
            "action_exact": totals["action_exact"],
            "action_accuracy": totals["action_exact"] / case_total if case_total else 0.0,
            "participant_set_exact": totals["participant_set_exact"],
            "case_exact": totals["case_exact"],
            "case_exact_accuracy": totals["case_exact"] / case_total if case_total else 0.0,
        },
        "participants": {
            "total": participant_total,
            **{
                key: totals[key]
                for key in ("origin_exact", "mode_exact", "evidence_exact", "travel_exact", "needs_exact", "provider_exact")
            },
            **{
                f"{key}_accuracy": totals[key] / participant_total if participant_total else 0.0
                for key in ("origin_exact", "mode_exact", "evidence_exact", "travel_exact", "needs_exact", "provider_exact")
            },
        },
        "taxi_safety": {
            "unnecessary_taxi_assumptions": totals["unnecessary_taxi_assumptions"],
            "missed_taxi_intents": totals["missed_taxi_intents"],
        },
        "by_category": {
            category: {
                **values,
                "case_exact_accuracy": values["case_exact"] / values["cases"],
            }
            for category, values in sorted(by_category.items())
        },
        "failures": failures,
    }
