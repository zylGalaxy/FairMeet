"""Generate the deterministic FairMeet-Sim-1K offline evaluation dataset.

The generator implements docs/datasets/FairMeet_*_Rules.md.  It intentionally
uses synthetic POIs bound to an offline station catalog and never calls a live
provider.  Re-running with the same seed produces byte-identical JSONL files.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


SHANGHAI_TZ = timezone(timedelta(hours=8))
DEFAULT_SEED = 20260820
SPLIT_COUNTS = {"dev": 600, "validation": 200, "test": 200}
CATEGORY_COUNTS = {
    "A_clean_dining": 100,
    "B_normal_noise": 170,
    "C_high_noise": 120,
    "D_mixed_message": 130,
    "E_correction_supersession": 110,
    "F_contextual_ellipsis": 90,
    "G_repetition_meme": 70,
    "H_multi_topic": 60,
    "I_temporal_stale": 60,
    "J_multiple_meal_sessions": 35,
    "K_false_positive": 30,
    "L_missing_conflict": 25,
}
NOISE_LEVEL_COUNTS = {0: 150, 1: 300, 2: 350, 3: 200}
ACTION_COUNTS = {"PLAN": 945, "ASK_CLARIFICATION": 25, "IGNORE": 30}

STATIONS = (
    ("shmetro_zhangjiang", "张江高科", ("2",), "浦东", 121.5877, 31.2019),
    ("shmetro_xujiahui", "徐家汇", ("1", "9", "11"), "徐汇", 121.4368, 31.1953),
    ("shmetro_jingansi", "静安寺", ("2", "7", "14"), "静安", 121.4454, 31.2235),
    ("shmetro_wujiaochang", "五角场", ("10",), "杨浦", 121.5147, 31.2981),
    ("shmetro_hongqiao", "虹桥火车站", ("2", "10", "17"), "闵行", 121.3205, 31.1939),
    ("shmetro_renminguangchang", "人民广场", ("1", "2", "8"), "黄浦", 121.4752, 31.2329),
    ("shmetro_zhongshanpark", "中山公园", ("2", "3", "4"), "长宁", 121.4157, 31.2184),
    ("shmetro_shanghaidaxue", "上海大学", ("7",), "宝山", 121.3990, 31.3207),
    ("shmetro_jiangwan", "江湾镇", ("3",), "虹口", 121.4851, 31.3055),
    ("shmetro_zhenru", "真如", ("11", "14"), "普陀", 121.4073, 31.2509),
    ("shmetro_jiadingxincheng", "嘉定新城", ("11",), "嘉定", 121.2543, 31.3301),
    ("shmetro_songjiangdaxuecheng", "松江大学城", ("9",), "松江", 121.2326, 31.0539),
    ("shmetro_xinzhuang", "莘庄", ("1", "5"), "闵行", 121.3854, 31.1112),
    ("shmetro_lujiazui", "陆家嘴", ("2", "14"), "浦东", 121.5023, 31.2380),
    ("shmetro_nanjingxilu", "南京西路", ("2", "12", "13"), "静安", 121.4591, 31.2297),
    ("shmetro_dapuqiao", "打浦桥", ("9",), "黄浦", 121.4682, 31.2052),
)
NAMES = ("小林", "阿杰", "Mia", "老周", "七七", "安安", "Leo", "晓雨")
CUISINES = ("火锅", "日料", "烧烤", "川菜", "本帮菜", "素食")
NOISE_TEXT = (
    "项目文档我晚点再看", "昨晚那场球太精彩了", "这个表情包笑死", "周末新游戏有人玩吗",
    "快递终于到了", "今天的雨说来就来", "那个视频我看了三遍", "会议又延长了",
    "[图片：猫咪表情包]", "+1 哈哈哈", "电影票记得提前买", "购物车又降价了",
)

SURFACES = {
    "dev": {
        "proposal": "{month}月{day}日晚上一起吃饭？",
        "accept": ("可以", "我来", "没问题"),
        "origin": "我从{origin}过去",
        "terms": "那就{hour}点半，人均{budget}？",
        "trigger": "@FairMeet 帮我们规划一下",
    },
    "validation": {
        "proposal": "定在{month}月{day}日晚饭，大家有空吗？",
        "accept": ("有空", "算我一个", "能到"),
        "origin": "下班后由{origin}出发",
        "terms": "时间先按{hour}:30，预算每位不超{budget}元",
        "trigger": "@FairMeet 按这些条件规划",
    },
    "test": {
        "proposal": "想约{month}/{day}聚餐，晚上是否方便？",
        "accept": ("方便", "参加", "我能去"),
        "origin": "届时我的起点是{origin}",
        "terms": "暂定{hour}时30分，单人上限{budget}元",
        "trigger": "@FairMeet 请整理并给出方案",
    },
}


def station_object(station: tuple[Any, ...]) -> dict[str, Any]:
    station_id, name, lines, district, lng, lat = station
    return {
        "station_id": station_id,
        "name": name,
        "line_ids": list(lines),
        "district": district,
        "coordinates": {"lng": lng, "lat": lat},
    }


def origin_object(station: tuple[Any, ...], use_place: bool, participant_no: int) -> dict[str, Any]:
    canonical = station_object(station)
    if not use_place:
        return {
            "raw_text": station[1],
            "location_type": "metro_station",
            "canonical_station": canonical,
            "resolution_source": "local_metro_catalog",
            "resolution_confidence": "high",
        }
    place_types = ("小区", "产业园", "大学", "商场", "医院", "写字楼")
    place = f"测试{station[3]}{place_types[participant_no % len(place_types)]}{participant_no + 1}号"
    return {
        "raw_text": place,
        "location_type": "synthetic_place",
        "place_name": place,
        "coordinates": {"lng": round(station[4] + 0.002, 6), "lat": round(station[5] - 0.001, 6)},
        "canonical_station": canonical,
        "resolution_source": "offline_geocode_fixture",
        "resolution_confidence": "high",
    }


def split_category_plan() -> list[tuple[str, str]]:
    plan: list[tuple[str, str]] = []
    for category, count in CATEGORY_COUNTS.items():
        allocations = (count * 3 // 5, count // 5, count // 5)
        for split, amount in zip(SPLIT_COUNTS, allocations, strict=True):
            plan.extend((split, category) for _ in range(amount))
    return plan


def noise_assignments(plan: list[tuple[str, str]], rng: random.Random) -> list[int]:
    assignments: list[int | None] = [None] * len(plan)
    remaining = dict(NOISE_LEVEL_COUNTS)
    preferred = {
        "A_clean_dining": [0],
        "B_normal_noise": [1, 2],
        "C_high_noise": [2, 3],
    }
    for category, levels in preferred.items():
        indices = [i for i, (_, value) in enumerate(plan) if value == category]
        rng.shuffle(indices)
        for index in indices:
            available = [level for level in levels if remaining[level] > 0]
            level = max(available, key=lambda item: remaining[item])
            assignments[index] = level
            remaining[level] -= 1
    pool = [level for level, count in remaining.items() for _ in range(count)]
    rng.shuffle(pool)
    for index in [i for i, value in enumerate(assignments) if value is None]:
        assignments[index] = pool.pop()
    return [int(value) for value in assignments]


def _correction_kind(sample_no: int) -> str:
    """Deterministic 50/30/20 correction mix, with every required field."""
    return ("origin", "origin", "origin", "time", "time", "budget", "budget", "cuisine", "participation", "availability")[sample_no % 10]


def _noise_target(category: str, noise_level: int) -> float:
    if category == "A_clean_dining":
        return 0.05
    if category == "B_normal_noise":
        return 0.25 if noise_level == 1 else 0.35
    if category == "C_high_noise":
        return 0.45 if noise_level == 2 else 0.60
    return (0.05, 0.20, 0.40, 0.60)[noise_level]


def _evidence_offsets(count: int, sample_no: int, rng: random.Random) -> list[timedelta]:
    """Place a naturally spaced burst in the desired global evidence-age mix."""
    selector = sample_no % 20
    hours = 3 if selector < 6 else 12 if selector < 12 else 36 if selector < 17 else 72 if selector < 19 else 120
    offsets = [timedelta()] * count
    offsets[-1] = timedelta(hours=hours)
    for index in range(count - 2, -1, -1):
        offsets[index] = offsets[index + 1] + timedelta(seconds=rng.randint(5, 300))
    return offsets


def build_sample(sample_no: int, split: str, category: str, noise_level: int, rng: random.Random, seed: int) -> dict[str, Any]:
    sample_id = f"fm_{sample_no:06d}"
    reference = datetime(2026, 8, 20, 18, 0, tzinfo=SHANGHAI_TZ) + timedelta(minutes=sample_no % 180)
    participant_count = rng.randint(3, 8)
    correction_kind = _correction_kind(sample_no) if category == "E_correction_supersession" else None
    selected = rng.sample(list(STATIONS), participant_count + (1 if correction_kind == "origin" else 0))
    budget = rng.choice((100, 120, 150, 180, 200))
    target = (reference + timedelta(days=rng.choice((1, 2, 3)))).replace(hour=18, minute=30, second=0)
    conflict_case = category == "L_missing_conflict" and sample_no % 2 == 0
    action = "IGNORE" if category == "K_false_positive" else "ASK_CLARIFICATION" if category == "L_missing_conflict" else "PLAN"
    active = action != "IGNORE"
    participants: list[dict[str, Any]] = []
    for index in range(participant_count):
        missing_origin = action == "ASK_CLARIFICATION" and not conflict_case and index == participant_count - 1
        origin = {} if missing_origin or not active else origin_object(selected[index], rng.random() < 0.35, index)
        participants.append({
            "participant_id": f"u{index + 1:02d}",
            "display_name": NAMES[index],
            "participation": "confirmed" if active else "unknown",
            "origin": origin,
            "availability": {},
            "commute_constraints": {},
            "budget": {},
            "food_constraints": {"excluded_cuisines": ["火锅"], "dietary_constraints": []} if index == 1 and active else {},
            "preferences": {},
            "evidence": [],
        })

    messages: list[dict[str, Any]] = []
    acts: list[str] = []
    relevant_spans: list[dict[str, str]] = []
    superseded: list[dict[str, Any]] = []
    stale: list[dict[str, Any]] = []
    hard_conflicts: list[dict[str, Any]] = []

    def add(sender: str, content: str, role: str, act: str, kind: str = "text") -> None:
        messages.append({"sender_id": sender, "type": kind, "content": content, "role": role})
        acts.append(act)

    if category == "I_temporal_stale":
        add("u01", "这周末吃饭吧，人均100？", "stale", "propose_meal(previous_session)")
        add("u02", "可以，我从徐家汇走", "stale", "accept(previous_session)")
        add("u01", "这次先取消，下回再约", "stale", "cancel_meal(previous_session)")
    elif category == "J_multiple_meal_sessions":
        add("u01", "前一顿聚餐定在人广，人均100", "stale", "record_meal(previous_session)")
        add("u02", "那一顿我参加了", "stale", "attend(previous_session)")
        add("u01", "前一顿已经结束，下面说新的安排", "stale", "complete_meal(previous_session)")

    surface = SURFACES[split]
    if action == "IGNORE":
        # These are on-topic false-positive cues, not unrelated noise.  None
        # commits the group to a future meal and the trigger does not reveal gold.
        false_positive_messages = {
            "dev": (
                ("u01", "昨天那家火锅确实不错", "recall_past_meal", "text"),
                ("u02", "以后有机会还可以去", "hypothetical_future", "text"),
                ("u03", "[链接：餐厅探店短视频]", "share_link", "link"),
            ),
            "validation": (
                ("u03", "[链接：餐厅探店短视频]", "share_link", "link"),
                ("u01", "昨天那家火锅确实不错", "recall_past_meal", "text"),
                ("u02", "以后有机会还可以去", "hypothetical_future", "text"),
            ),
            "test": (
                ("u01", "昨天那家火锅确实不错", "recall_past_meal", "text"),
                ("u03", "[链接：餐厅探店短视频]", "share_link", "link"),
                ("u02", "以后有机会还可以去", "hypothetical_future", "text"),
            ),
        }
        for sender, content, act, kind in false_positive_messages[split]:
            add(sender, content, "contextual", act, kind)
    else:
        add("u01", surface["proposal"].format(month=target.month, day=target.day), "relevant", "propose_meal")

        def add_accept(index: int) -> None:
            participant_id = f"u{index + 1:02d}"
            add(participant_id, rng.choice(surface["accept"]), "relevant", f"accept({participant_id})")

        def add_origin(index: int) -> None:
            participant = participants[index]
            if not participant["origin"]:
                return
            raw = participant["origin"]["raw_text"]
            prefix = "那个视频笑死我了，" if category == "D_mixed_message" and index == 0 else ""
            role = "mixed" if prefix else "relevant"
            origin_text = surface["origin"].format(origin=raw)
            add(participant["participant_id"], f"{prefix}{origin_text}", role, f"state_origin({participant['participant_id']})")
            if role == "mixed":
                relevant_spans.append({"message_ref": "pending", "field": f"participants.{participant['participant_id']}.origin", "text": origin_text})

        initial_target = target - timedelta(hours=1) if correction_kind == "time" else target
        initial_budget = budget + 50 if correction_kind == "budget" else budget
        terms_added = False
        if split == "dev":
            for index in range(1, participant_count):
                add_accept(index)
            for index in range(participant_count):
                add_origin(index)
        elif split == "validation":
            add_origin(0)
            for index in range(1, participant_count):
                add_accept(index)
                add_origin(index)
        else:
            add_origin(0)
            add("u01", surface["terms"].format(hour=initial_target.hour, budget=initial_budget), "relevant", "propose_time_and_budget")
            terms_added = True
            for index in range(1, participant_count):
                add_origin(index)
                add_accept(index)
        if category == "F_contextual_ellipsis":
            add("u01", "火锅？", "contextual", "prefer_cuisine(u01,火锅)")
            add("u02", "不要，昨天吃过了", "contextual", "exclude_cuisine(u02,火锅)")
            participants[0]["preferences"] = {"preferred_cuisines": ["火锅"]}
        if not terms_added:
            add("u01", surface["terms"].format(hour=initial_target.hour, budget=initial_budget), "relevant", "propose_time_and_budget")
        add("u02", "可以，别吃火锅就行", "relevant", "exclude_cuisine(u02,火锅)")

    if category == "E_correction_supersession":
        field = correction_kind
        old_value: Any
        new_value: Any
        old_act: str
        new_act: str
        if field == "origin":
            old_origin = participants[0]["origin"]
            new_origin = origin_object(selected[-1], False, 0)
            old_value, new_value = old_origin["canonical_station"]["name"], new_origin["canonical_station"]["name"]
            old_act, new_act = "state_origin(u01)", "correct_origin(u01)"
            add("u01", f"更正一下，我今天在{new_origin['raw_text']}，从那里出发", "relevant", new_act)
            participants[0]["origin"] = new_origin
            field_path = "participants.u01.origin"
        elif field == "time":
            old_value, new_value = (target - timedelta(hours=1)).isoformat(), target.isoformat()
            old_act, new_act = "propose_time_and_budget", "correct_time"
            add("u01", f"时间改成{target.hour}点半，刚才那个时间作废", "relevant", new_act)
            field_path = "group_constraints.target_time"
        elif field == "budget":
            old_value, new_value = budget + 50, budget
            old_act, new_act = "propose_time_and_budget", "correct_budget"
            add("u01", f"预算改一下，每人最多{budget}元", "relevant", new_act)
            field_path = "group_constraints.budget_max"
        elif field == "cuisine":
            old_value, new_value = ["火锅"], ["日料"]
            old_act, new_act = "exclude_cuisine(u02,火锅)", "correct_cuisine"
            add("u02", "刚才说错了，火锅可以，改成别吃日料", "relevant", new_act)
            participants[1]["food_constraints"]["excluded_cuisines"] = ["日料"]
            field_path = "group_constraints.excluded_cuisines"
        elif field == "participation":
            old_value, new_value = "declined", "confirmed"
            old_act, new_act = "decline(u03)", "correct_participation(u03)"
            add("u03", "我临时去不了了", "relevant", old_act)
            add("u03", "安排改好了，我还是参加", "relevant", new_act)
            field_path = "participants.u03.participation"
        else:
            old_value, new_value = "19:30", "18:00"
            old_act, new_act = "state_availability_old(u01)", "correct_availability(u01)"
            add("u01", "我最早十九点半才能到", "relevant", old_act)
            add("u01", "刚确认能提前，十八点起就有空", "relevant", new_act)
            participants[0]["availability"] = {"available_from": target.replace(hour=18, minute=0).isoformat(), "hard_latest_arrival": None}
            field_path = "participants.u01.availability.available_from"
        superseded.append({
            "field": field_path, "old_value": old_value, "new_value": new_value,
            "old_message_ref": old_act, "new_message_ref": new_act,
        })
    if category == "G_repetition_meme":
        add("u03", str(budget), "redundant_confirmation", "confirm_budget")
        add("u01", "[表情包：收到]", "irrelevant", "insert_meme", "sticker")
    if category == "H_multi_topic":
        add("u02", "吃完要不要看电影？", "irrelevant", "switch_topic(movie)")
        add("u03", "电影去环球港？但吃饭别去那边", "mixed", "movie_place_and_meal_exclusion")
        relevant_spans.append({"message_ref": "pending", "field": "group_constraints.excluded_meal_areas", "text": "吃饭别去那边"})

    if conflict_case:
        add("u01", "晚饭必须十八点开始，不能推迟", "relevant", "hard_conflict_time_required(18:00)")
        add("u02", "我十九点半以前肯定到不了", "relevant", "hard_conflict_unavailable_before(19:30)")
        hard_conflicts.append({
            "field": "meal_session.target_time",
            "values": {"required_time": "18:00", "participant_available_after": "19:30"},
            "message_refs": ["hard_conflict_time_required(18:00)", "hard_conflict_unavailable_before(19:30)"],
        })

    stale_count = 3 if category in {"I_temporal_stale", "J_multiple_meal_sessions"} else 0
    while len(messages) < 9:
        if active:
            add("u03", "收到", "redundant_confirmation", "confirm")
        else:
            false_positive_fillers = (
                "最近群里分享的餐厅视频还挺多",
                "老板又在问中午吃什么",
                "照片里的甜品摆盘挺好看",
                "去年聚餐那张合照找到了",
                "这个探店博主经常来上海",
                "昨天午饭排队排了很久",
            )
            filler = false_positive_fillers[(len(messages) - 3) % len(false_positive_fillers)]
            add("u03", filler, "contextual", "discuss_food_media")
    existing_noise = sum(message["role"] == "irrelevant" for message in messages)
    target_ratio = _noise_target(category, noise_level)
    # Solve n/(base+n) ~= target, counting category-specific irrelevant items.
    noise_count = min(49 - len(messages), max(0, round(target_ratio * len(messages) / (1 - target_ratio)) - existing_noise))
    for _ in range(noise_count):
        insert_at = rng.randint(stale_count, len(messages))
        text = rng.choice(NOISE_TEXT)
        kind = "image" if text.startswith("[图片") else "text"
        messages.insert(insert_at, {"sender_id": f"u{rng.randint(1, participant_count):02d}", "type": kind, "content": text, "role": "irrelevant"})
        acts.insert(insert_at, "insert_noise")
    trigger_text = surface["trigger"] if active else "@FairMeet"
    add("u01", trigger_text, "system", "trigger_agent")

    active_messages = len(messages) - stale_count - 1
    offsets = _evidence_offsets(active_messages, sample_no, rng)
    for index, message in enumerate(messages):
        if index < stale_count:
            stamp = reference - timedelta(days=6, hours=stale_count - index)
        elif index == len(messages) - 1:
            stamp = reference
        else:
            stamp = reference - offsets[index - stale_count]
        message["message_id"] = f"m{index + 1:02d}"
        message["timestamp"] = stamp.isoformat()
    for participant in participants:
        if not active:
            continue
        participant_id = participant["participant_id"]
        if participant["origin"]:
            evidence_act = "correct_origin(u01)" if correction_kind == "origin" and participant_id == "u01" else f"state_origin({participant_id})"
            evidence_index = acts.index(evidence_act)
            evidence_message = messages[evidence_index]
            participant["evidence"].append({
                "field": f"participants.{participant_id}.origin",
                "value": participant["origin"]["canonical_station"]["name"],
                "message_id": evidence_message["message_id"],
                "timestamp": evidence_message["timestamp"],
            })
        participation_act = (
            "correct_participation(u03)"
            if correction_kind == "participation" and participant_id == "u03"
            else "propose_meal" if participant_id == "u01"
            else f"accept({participant_id})"
        )
        participation_message = messages[acts.index(participation_act)]
        participant["evidence"].append({
            "field": f"participants.{participant_id}.participation",
            "value": participant["participation"],
            "message_id": participation_message["message_id"],
            "timestamp": participation_message["timestamp"],
        })
        if participant_id == "u02":
            food_act = "correct_cuisine" if correction_kind == "cuisine" else "exclude_cuisine(u02,火锅)"
            food_message = messages[acts.index(food_act)]
            participant["evidence"].append({
                "field": "participants.u02.food_constraints",
                "value": participant["food_constraints"]["excluded_cuisines"],
                "message_id": food_message["message_id"],
                "timestamp": food_message["timestamp"],
            })
        if participant["availability"]:
            availability_message = messages[acts.index("correct_availability(u01)")]
            participant["evidence"].append({
                "field": f"participants.{participant_id}.availability",
                "value": participant["availability"],
                "message_id": availability_message["message_id"],
                "timestamp": availability_message["timestamp"],
            })
        if participant["preferences"]:
            preference_message = messages[acts.index("prefer_cuisine(u01,火锅)")]
            participant["evidence"].append({
                "field": f"participants.{participant_id}.preferences",
                "value": participant["preferences"],
                "message_id": preference_message["message_id"],
                "timestamp": preference_message["timestamp"],
            })
    if superseded:
        old_index = acts.index(superseded[0]["old_message_ref"])
        new_index = acts.index(superseded[0]["new_message_ref"])
        superseded[0]["old_message_id"] = messages[old_index]["message_id"]
        superseded[0]["new_message_id"] = messages[new_index]["message_id"]
        del superseded[0]["old_message_ref"]
        del superseded[0]["new_message_ref"]
    for conflict in hard_conflicts:
        conflict["message_ids"] = [messages[acts.index(ref)]["message_id"] for ref in conflict.pop("message_refs")]
    for span in relevant_spans:
        match = next(message for message in messages if span["text"] in message["content"])
        span["message_id"] = match["message_id"]
        del span["message_ref"]
    if stale_count:
        stale = [{"message_id": messages[index]["message_id"], "reason": "previous_cancelled_session"} for index in range(stale_count)]

    session_id = f"meal_{sample_no:06d}"
    previous_sessions = []
    if stale_count:
        previous_status = "completed" if category == "J_multiple_meal_sessions" else "cancelled"
        previous_sessions.append({"session_id": f"meal_{sample_no:06d}_previous", "status": previous_status})
    state_messages = [
        message for index, message in enumerate(messages)
        if index >= stale_count and message["role"] in {"relevant", "mixed", "contextual"}
    ]
    meal_target = None if conflict_case else target.isoformat() if active else None
    meal_session = {
        "session_id": session_id,
        "status": "active" if active else "completed",
        "meal_type": "dinner",
        "target_time": meal_target,
        "target_time_precision": "exact" if active and not conflict_case else "unknown",
        "created_at": state_messages[0]["timestamp"],
        "last_updated_at": state_messages[-1]["timestamp"],
    }
    group_constraints = {
        "budget_max": budget if active else None,
        "target_time": meal_target,
        "excluded_cuisines": (["日料"] if correction_kind == "cuisine" else ["火锅"]) if active else [],
        "excluded_meal_areas": ["环球港"] if category == "H_multi_topic" else [],
    }
    hidden = {
        "sample_id": sample_id,
        "reference_time": reference.isoformat(),
        "meal_session": meal_session,
        "current_session_id": session_id if active else None,
        "previous_sessions": previous_sessions,
        "participants": participants,
        "group_constraints": group_constraints,
        "timeline": {"window_start": (reference - timedelta(days=7)).isoformat(), "window_end": reference.isoformat()},
        "expected_action": action,
        "hard_conflicts": hard_conflicts,
    }
    missing = [f"participants.u{participant_count:02d}.origin"] if action == "ASK_CLARIFICATION" and not conflict_case else []
    gold = {
        "active_meal_plan": active,
        "current_session_id": session_id if active else None,
        "constraints": hidden["group_constraints"],
        "message_roles": {message["message_id"]: message.pop("role") for message in messages},
        "relevant_spans": relevant_spans,
        "superseded_evidence": superseded,
        "stale_evidence": stale,
        "missing_required_fields": missing,
        "hard_conflicts": hard_conflicts,
        "expected_action": action,
    }
    return {
        "schema_version": "0.1.0",
        "sample_id": sample_id,
        "split": split,
        "template_family": f"{split}_{category.lower()}_scenario_{sample_no % 7}",
        "category": category,
        "noise_level": noise_level,
        "reference_time": reference.isoformat(),
        "messages": messages,
        "trigger_message_id": messages[-1]["message_id"],
        "hidden_space": hidden,
        "gold": gold,
        "generation_trace": {"seed": seed, "conversation_acts": acts},
    }


def validate(samples: list[dict[str, Any]]) -> dict[str, Any]:
    errors: list[str] = []
    ids = [sample["sample_id"] for sample in samples]
    if len(samples) != 1000 or len(set(ids)) != len(ids):
        errors.append("dataset must contain 1000 unique sample IDs")
    counters = {
        "splits": Counter(sample["split"] for sample in samples),
        "categories": Counter(sample["category"] for sample in samples),
        "noise_levels": Counter(sample["noise_level"] for sample in samples),
        "actions": Counter(sample["gold"]["expected_action"] for sample in samples),
    }
    expected = {"splits": SPLIT_COUNTS, "categories": CATEGORY_COUNTS, "noise_levels": NOISE_LEVEL_COUNTS, "actions": ACTION_COUNTS}
    for name, expected_counts in expected.items():
        if dict(counters[name]) != expected_counts:
            errors.append(f"{name} mismatch: {dict(counters[name])}")
    families: dict[str, set[str]] = {split: set() for split in SPLIT_COUNTS}
    for sample in samples:
        families[sample["split"]].add(sample["template_family"])
        reference = datetime.fromisoformat(sample["reference_time"])
        if not 10 <= len(sample["messages"]) <= 50:
            errors.append(f"{sample['sample_id']}: message count outside 10..50")
        if any(datetime.fromisoformat(message["timestamp"]) > reference for message in sample["messages"]):
            errors.append(f"{sample['sample_id']}: message after reference time")
        if sample["messages"][-1]["message_id"] != sample["trigger_message_id"]:
            errors.append(f"{sample['sample_id']}: invalid trigger")
        participants = sample["hidden_space"]["participants"]
        if not 3 <= len(participants) <= 8:
            errors.append(f"{sample['sample_id']}: participant count outside 3..8")
        for participant in participants:
            origin = participant["origin"]
            if origin and "canonical_station" not in origin:
                errors.append(f"{sample['sample_id']}: unresolved origin")
        action = sample["gold"]["expected_action"]
        missing = sample["gold"]["missing_required_fields"]
        if action == "PLAN" and missing:
            errors.append(f"{sample['sample_id']}: PLAN has missing fields")
        if action == "ASK_CLARIFICATION" and not (missing or sample["gold"].get("hard_conflicts")):
            errors.append(f"{sample['sample_id']}: ASK_CLARIFICATION has no missing field or hard conflict")
        if action == "IGNORE" and sample["gold"]["active_meal_plan"]:
            errors.append(f"{sample['sample_id']}: IGNORE has active meal plan")
    split_names = list(families)
    for index, left in enumerate(split_names):
        for right in split_names[index + 1:]:
            if families[left] & families[right]:
                errors.append(f"template family leakage between {left} and {right}")
    if errors:
        raise ValueError("dataset validation failed:\n" + "\n".join(errors[:20]))
    return {name: dict(sorted(values.items(), key=lambda item: str(item[0]))) for name, values in counters.items()}


def write_dataset(output_dir: Path, seed: int) -> None:
    rng = random.Random(seed)
    plan = split_category_plan()
    assignments = noise_assignments(plan, rng)
    samples = [build_sample(index, split, category, assignments[index - 1], rng, seed) for index, (split, category) in enumerate(plan, 1)]
    summary = validate(samples)
    output_dir.mkdir(parents=True, exist_ok=True)
    files: dict[str, dict[str, Any]] = {}
    for split in SPLIT_COUNTS:
        path = output_dir / f"{split}.jsonl"
        content = "".join(json.dumps(sample, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n" for sample in samples if sample["split"] == split)
        path.write_text(content, encoding="utf-8", newline="\n")
        files[path.name] = {"samples": SPLIT_COUNTS[split], "sha256": hashlib.sha256(content.encode()).hexdigest()}
    manifest = {
        "dataset": "FairMeet-Sim-1K",
        "schema_version": "0.1.0",
        "generated_at": "deterministic",
        "seed": seed,
        "rules": ["docs/datasets/FairMeet_Hidden_Space_Rules.md", "docs/datasets/FairMeet_Sim_1K_Taxonomy_Rules.md"],
        "summary": summary,
        "validation_policy": {
            "noise_ratio": "irrelevant_messages / all_messages",
            "evidence_age_target": {"0-6h": 0.30, "6-24h": 0.30, "1-2d": 0.25, "2-4d": 0.10, "4-7d": 0.05},
            "correction_mix": {"location_or_time": 0.50, "budget_or_cuisine": 0.30, "participation_or_availability": 0.20},
            "template_isolation": "surface wording and normalized conversation-act order are disjoint across splits",
        },
        "files": files,
    }
    (output_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=Path("data/sim/fairmeet-sim-1k-v0"))
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args()
    write_dataset(args.output_dir, args.seed)
    print(f"Generated and validated FairMeet-Sim-1K at {args.output_dir}")


if __name__ == "__main__":
    main()
