"""Opt-in DeepSeek replay using synthetic messages, local L1 and fake POI only."""
from __future__ import annotations

import argparse
import json
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fairmeet.aurabot_worker import build_service
from fairmeet.deepseek import DEEPSEEK_BASE_URL, DeepSeekConfig, UrllibDeepSeekTransport
from fairmeet.providers import ProviderResponse


class TestRestaurants:
    def __init__(self):
        self.calls = []

    def search_around(self, area, *args, **kwargs):
        self.calls.append(area)
        return ProviderResponse("success", (), "fixture", datetime.now(timezone.utc))


def replay(directory, size):
    config = DeepSeekConfig.from_env()
    service = build_service(Path(__file__).resolve().parents[1], directory)
    service.weather_source = None
    poi = TestRestaurants()
    service.coordinator.poi_provider = poi
    transport = UrllibDeepSeekTransport()
    history = []
    start = datetime.now(timezone.utc) - timedelta(seconds=size + 30)

    def add(text, sender="p_a", reply=None):
        mid = f"m{len(history)}"
        history.append(dict(message_id=mid, sender_id=sender, text=text, reply_to=reply,
                            author_role="assistant" if sender == "bot" else "user",
                            timestamp=(start + timedelta(seconds=len(history))).isoformat()))
        return mid

    def turn(text, expected, reply=None):
        add(text, reply=reply)
        result = service.prepare("synthetic", history, command=text == "/吃什么")
        deadline = time.monotonic() + 35
        for size, action in expected:
            context = result["model_input"]
            if len(context["messages"]) != size:
                raise RuntimeError("unexpected history size")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError("meal deadline exceeded")
            payload = {"model": config.model, "thinking": {"type": "disabled"}, "temperature": 0.3,
                       "max_tokens": 4000, "messages": [
                           {"role": "system", "content": result["system_prompt"]},
                           {"role": "user", "content": json.dumps(context, ensure_ascii=False, separators=(",", ":"))}]}
            response = transport.post_json(DEEPSEEK_BASE_URL + "/chat/completions", payload,
                {"Authorization": f"Bearer {config.api_key}", "Content-Type": "application/json"},
                min(remaining, config.timeout_seconds))
            content = response["choices"][0]["message"]["content"].strip()
            decision = json.loads(content.removeprefix("```json").removeprefix("```").removesuffix("```").strip())
            actual = decision.get("action")
            print(json.dumps(dict(model=config.model, visible=size, more=context["more_history_available"],
                action=actual if actual in {"PLAN","READ_MORE","RESPOND","IGNORE","SELECT","COMPLETE_BUDGET"} else "other",
                elapsed=round(time.monotonic() - deadline + 35, 2))), flush=True)
            if actual != action:
                raise RuntimeError("unexpected decision")
            result = service.advance(result["turn_id"], decision)
        if not result.get("text") or result.get("error") not in {None, "budget_required"}:
            raise RuntimeError("missing or rejected decision")
        mid = add(result["text"], "bot", history[-1]["message_id"])
        service.acknowledge("synthetic", result["delivery_id"], mid, result["text"])
        return result, mid

    add("这次约饭确定就我们两个人，我从虹口足球场地铁站出发。")
    add("我从永德路站出发，咱俩都坐地铁，比较下去哪吃方便。", "p_b")
    for i in range(size - 4):
        add(f"电影讨论第{i+1}条，配乐挺好听", "p_c")
    add("还有人想去看电影吗？", "p_c")
    pages = [(n, "READ_MORE") for n in range(12, size, 50)]
    plan, mid = turn("/吃什么", [*pages, (size, "PLAN")])
    ranked = service.coordinator.ranking("synthetic", plan["ranking_id"])
    if poi.calls or len(ranked.ranked) < 2 or {service.coordinator.cache.resolve_station(p.origin).name for p in ranked.request.participants} != {"虹口足球场", "永德路"}:
        raise RuntimeError("wrong plan")
    prompt, _ = turn("就你这版的第二个，帮我们找家餐厅。", [(12,"SELECT")], mid)
    if prompt.get("error") != "budget_required" or poi.calls:
        raise RuntimeError("missing budget gate")
    turn("150", [(12,"COMPLETE_BUDGET")])
    if poi.calls != [ranked.ranked[1].area] or service.sessions["synthetic"].constraints["group_constraints"]["budget_max"] != 150:
        raise RuntimeError("wrong restaurant query")
    print("PASS: original stations, acknowledged rank 2, budget 150, one simulated POI call")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", type=int, choices=(69, 180, 500), default=69)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        replay(Path(tmp), args.history)
