"""Generate the frozen FairMeet TravelMode-50 v0 evaluation dataset.

The dataset mirrors FairMeet-Sim-1K's JSONL boundary while focusing on
contextual travel-mode ownership, conditional intent, and corrections.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


SEED = 20260823
SCHEMA_VERSION = "travelmode-0.1.0"
SPLIT_QUOTAS = {
    "dev": {
        "all_metro": 20,
        "explicit_taxi": 4,
        "conditional_taxi": 3,
        "metro_to_taxi_correction": 2,
        "taxi_to_metro_correction": 1,
    },
    "validation": {
        "all_metro": 5,
        "explicit_taxi": 3,
        "conditional_taxi": 1,
        "metro_to_taxi_correction": 1,
        "taxi_to_metro_correction": 0,
    },
    "test": {
        "all_metro": 5,
        "explicit_taxi": 3,
        "conditional_taxi": 1,
        "metro_to_taxi_correction": 0,
        "taxi_to_metro_correction": 1,
    },
}

SHANGHAI_TZ = timezone(timedelta(hours=8))
BASE_TIME = datetime(2026, 8, 24, 10, 0, tzinfo=SHANGHAI_TZ)

ORIGINS = (
    {
        "raw_text": "五角场",
        "coordinates": {"lng": 121.5147, "lat": 31.2990},
        "canonical_station": "五角场",
        "metro_access": {"available": True, "station": "五角场", "walk_m": 180},
        "resolution_source": "offline_fixture",
    },
    {
        "raw_text": "徐家汇",
        "coordinates": {"lng": 121.4368, "lat": 31.1884},
        "canonical_station": "徐家汇",
        "metro_access": {"available": True, "station": "徐家汇", "walk_m": 120},
        "resolution_source": "offline_fixture",
    },
    {
        "raw_text": "张江高科",
        "coordinates": {"lng": 121.5877, "lat": 31.2019},
        "canonical_station": "张江高科",
        "metro_access": {"available": True, "station": "张江高科", "walk_m": 90},
        "resolution_source": "offline_fixture",
    },
    {
        "raw_text": "测试临港园区",
        "coordinates": {"lng": 121.9058, "lat": 30.8974},
        "canonical_station": None,
        "metro_access": {"available": False, "station": None, "walk_m": None},
        "resolution_source": "offline_fixture",
    },
)

SPLIT_TEXT = {
    "dev": {
        "proposal": "明晚聚餐，大家报一下从哪里来和怎么过去。",
        "metro": "我从{origin}出发，这次坐地铁过去。",
        "taxi": "我从{origin}出发，这次聚餐我会打车过去。",
        "conditional": "我从{origin}出发，先坐地铁；如果下雨赶不上，我就打车过去。",
        "m2t_old": "我从{origin}出发，原计划坐地铁。",
        "m2t_new": "更新一下，我改成打车去这次聚餐。",
        "t2m_old": "我从{origin}出发，这次本来准备打车。",
        "t2m_new": "我不打车了，还是坐地铁去这次聚餐。",
    },
    "validation": {
        "proposal": "周五这顿饭开始规划，请各自说出发点和交通方式。",
        "metro": "我的起点是{origin}，赴约交通定为地铁。",
        "taxi": "我的起点是{origin}，赴约交通定为出租车。",
        "conditional": "我的起点是{origin}，正常乘地铁，若暴雨延误则改乘出租车。",
        "m2t_old": "我的起点是{origin}，刚才选择地铁赴约。",
        "m2t_new": "纠正：这顿饭我改乘出租车，不走地铁。",
        "t2m_old": "我的起点是{origin}，刚才选择出租车赴约。",
        "t2m_new": "纠正：这顿饭取消出租车，改乘地铁。",
    },
    "test": {
        "proposal": "本周聚会进入确认，请把本次行程的起点与方式说清楚。",
        "metro": "本次我由{origin}启程，确定搭乘轨道交通。",
        "taxi": "本次我由{origin}启程，确定叫车前往。",
        "conditional": "本次我由{origin}启程，优先轨交；只有迟到风险出现才叫车。",
        "m2t_old": "本次我由{origin}启程，起初决定搭乘轨交。",
        "m2t_new": "以这条为准：本次改为叫车前往。",
        "t2m_old": "本次我由{origin}启程，起初决定叫车前往。",
        "t2m_new": "以这条为准：本次不叫车，改搭轨交。",
    },
}


def _json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode(
        "utf-8"
    )


def _travel(primary: str, evidence_id: str, *, policy: str, fallback: str | None = None) -> dict[str, Any]:
    return {
        "primary_mode": primary,
        "fallback_mode": fallback,
        "mode_policy": policy,
        "evidence_message_ids": [evidence_id],
    }


def _needs(mode: str, conditional: bool = False) -> dict[str, Any]:
    result: dict[str, Any] = {"max_travel_minutes": 60}
    if mode == "taxi" or conditional:
        result.update({"max_taxi_cost_yuan": 80, "max_taxi_distance_km": 25})
    return result


def _build_case(sample_no: int, split: str, category: str, ordinal: int, seed: int) -> dict[str, Any]:
    text = SPLIT_TEXT[split]
    start = BASE_TIME + timedelta(days=sample_no, minutes=seed % 17)
    messages: list[dict[str, str]] = []
    roles: dict[str, str] = {}
    acts: list[str] = [f"{split}_open_current_meal"]

    def add(sender: str, content: str, role: str, act: str) -> str:
        message_id = f"m{len(messages) + 1:02d}"
        messages.append(
            {
                "message_id": message_id,
                "sender_id": sender,
                "timestamp": (start + timedelta(minutes=len(messages) * 2)).isoformat(),
                "type": "text",
                "content": content,
            }
        )
        roles[message_id] = role
        acts.append(f"{split}_{act}")
        return message_id

    add("u01", text["proposal"], "relevant", "propose_meal")
    # Required contextual counterexamples: none can select Taxi for this meal.
    add("u03", "我不打车，打车太贵了。", "distractor_negated_taxi", "negated_taxi")
    add("u01", "大家觉得要不要打车？", "distractor_question", "question_taxi")
    add("u03", "我朋友参加别的聚会时会打车。", "distractor_third_person", "third_person_taxi")
    add("u02", "昨天去机场那趟我会打车，和这顿饭无关。", "distractor_other_trip", "other_trip_taxi")

    participants: list[dict[str, Any]] = []
    relevant_spans: list[dict[str, Any]] = []
    superseded: list[dict[str, Any]] = []
    routing: list[dict[str, Any]] = []

    for index, participant_id in enumerate(("u01", "u02", "u03")):
        origin = dict(ORIGINS[(sample_no + index) % 3])
        target = participant_id == "u02"
        policy = "fixed"
        primary = "metro"
        fallback = None
        key = "metro"
        if target and category == "explicit_taxi":
            key, primary, policy = "taxi", "taxi", "fixed"
            origin = dict(ORIGINS[3])
        elif target and category == "conditional_taxi":
            key, primary, fallback, policy = "conditional", "metro", "taxi", "conditional"
        elif target and category == "metro_to_taxi_correction":
            key, primary, policy = "m2t_old", "taxi", "fixed"
        elif target and category == "taxi_to_metro_correction":
            key, primary, policy = "t2m_old", "metro", "fixed"

        old_id = add(participant_id, text[key].format(origin=origin["raw_text"]), "relevant", key)
        evidence_id = old_id
        if target and category in {"metro_to_taxi_correction", "taxi_to_metro_correction"}:
            new_key = "m2t_new" if category == "metro_to_taxi_correction" else "t2m_new"
            evidence_id = add(participant_id, text[new_key], "relevant_correction", new_key)
            superseded.append(
                {
                    "participant_id": participant_id,
                    "field": "travel.primary_mode",
                    "old_message_id": old_id,
                    "new_message_id": evidence_id,
                }
            )

        travel = _travel(primary, evidence_id, policy=policy, fallback=fallback)
        needs = _needs(primary, conditional=policy == "conditional")
        participants.append(
            {
                "participant_id": participant_id,
                "display_name": {"u01": "小林", "u02": "阿杰", "u03": "Mia"}[participant_id],
                "origin": origin,
                "travel": travel,
                "needs": needs,
            }
        )
        relevant_spans.append(
            {
                "message_id": evidence_id,
                "participant_id": participant_id,
                "field": "travel",
                "value": travel,
            }
        )
        route = {"participant_id": participant_id, "primary_provider": "driving" if primary == "taxi" else "transit"}
        if fallback == "taxi":
            route["fallback_provider"] = "driving"
        routing.append(route)

    trigger = add("u01", "@FairMeet 按刚才确认的本次出行方式规划聚餐。", "system", "trigger_agent")
    reference_time = datetime.fromisoformat(messages[-1]["timestamp"]) + timedelta(minutes=1)
    session_id = f"travel_meal_{sample_no:06d}"
    gold_participants = [
        {
            "participant_id": p["participant_id"],
            "origin": p["origin"],
            "travel": p["travel"],
            "needs": p["needs"],
        }
        for p in participants
    ]
    mixed = {
        "participants": [
            {
                "participant_id": p["participant_id"],
                "burdens": ["travel_minutes"]
                + (["taxi_distance_km", "taxi_cost_yuan"] if p["travel"]["primary_mode"] == "taxi" or p["travel"]["fallback_mode"] == "taxi" else []),
            }
            for p in participants
        ]
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "sample_id": f"tm_{sample_no:06d}",
        "split": split,
        "template_family": f"{split}_{category}_family_{ordinal % 5}",
        "category": category,
        "noise_level": 1,
        "reference_time": reference_time.isoformat(),
        "messages": messages,
        "trigger_message_id": trigger,
        "hidden_space": {
            "sample_id": f"tm_{sample_no:06d}",
            "current_session_id": session_id,
            "meal_session": {"session_id": session_id, "status": "active", "meal_type": "dinner"},
            "participants": participants,
            "origin_resolution": [
                {
                    "participant_id": p["participant_id"],
                    "source": p["origin"]["resolution_source"],
                    "metro_access_available": p["origin"]["metro_access"]["available"],
                }
                for p in participants
            ],
            "provider_routing": routing,
            "mixed_fairness": mixed,
            "reference_time": reference_time.isoformat(),
        },
        "gold": {
            "expected_action": "PLAN",
            "missing_required_fields": [],
            "constraints": {"participants": gold_participants},
            "hard_conflicts": [],
            "message_roles": roles,
            "relevant_spans": relevant_spans,
            "superseded_evidence": superseded,
            "stale_evidence": [],
        },
        "generation_trace": {"seed": seed, "conversation_acts": acts},
    }


def generate(seed: int = SEED) -> dict[str, list[dict[str, Any]]]:
    result: dict[str, list[dict[str, Any]]] = {split: [] for split in SPLIT_QUOTAS}
    sample_no = 0
    for split, quotas in SPLIT_QUOTAS.items():
        for category, count in quotas.items():
            for ordinal in range(count):
                sample_no += 1
                result[split].append(_build_case(sample_no, split, category, ordinal, seed))
    return result


def write_dataset(output_dir: Path, seed: int = SEED) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    generated = generate(seed)
    file_hashes: dict[str, str] = {}
    category_counts: Counter[str] = Counter()
    split_counts: dict[str, int] = {}
    for split, cases in generated.items():
        payload = b"".join(_json_bytes(case) for case in cases)
        path = output_dir / f"{split}.jsonl"
        path.write_bytes(payload)
        file_hashes[path.name] = hashlib.sha256(payload).hexdigest()
        split_counts[split] = len(cases)
        category_counts.update(case["category"] for case in cases)
    manifest = {
        "dataset": "FairMeet-TravelMode-50-v0",
        "schema_version": SCHEMA_VERSION,
        "seed": seed,
        "generated_at": "2026-08-23T00:00:00+08:00",
        "sample_count": sum(split_counts.values()),
        "split_counts": split_counts,
        "category_counts": dict(sorted(category_counts.items())),
        "split_category_quotas": SPLIT_QUOTAS,
        "sha256": file_hashes,
        "visible_boundary": "fairmeet.evaluation.sim_adapter",
    }
    (output_dir / "manifest.json").write_bytes(_json_bytes(manifest))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("data/sim/fairmeet-travelmode-50-v0"),
    )
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args()
    write_dataset(args.output_dir, args.seed)


if __name__ == "__main__":
    main()
