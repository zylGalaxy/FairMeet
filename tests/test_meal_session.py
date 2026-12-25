from __future__ import annotations

import io
import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from fairmeet.aurabot_worker import build_service, run
from fairmeet.coordinator import PlanningCoordinator
from fairmeet.meal_preferences import MealPreferences
from fairmeet.meal_session import MealSessionService
from fairmeet.memory import MemoryOperationRejected
from test_onebot_two_turn_acceptance import FakePOI, NOW, ROOT, areas
from fairmeet.cache.l1_metro import MetroL1Cache


def message(mid, text, sender="p_a", *, reply=None, at=NOW):
    return {"message_id": mid, "sender_id": sender, "text": text,
            "timestamp": at.isoformat(), "reply_to": reply}


def constraints(*, third=False, budget=None):
    ps = [{"participant_id": "p_a", "origin": "A"}, {"participant_id": "p_b", "origin": "D"}]
    if third:
        ps.append({"participant_id": "p_c", "origin": "B"})
    return {"group_constraints": {} if budget is None else {"budget_max": budget}, "participants": ps}


class MealSessionTests(unittest.TestCase):
    def setUp(self):
        self.now = NOW
        self.poi = FakePOI()
        self.coordinator = PlanningCoordinator(
            MetroL1Cache.from_file(ROOT / "tests/fixtures/metro_small.json"),
            None, self.poi, areas(), top_k=2, clock=lambda: self.now)
        self.temp = tempfile.TemporaryDirectory()
        self.service = MealSessionService(self.coordinator, clock=lambda: self.now,
            memory=MealPreferences(Path(self.temp.name) / "preferences.sqlite3"))
        self.messages = [message("m1", "周五聚一下，我从A走"),
                         message("m2", "我从D走", "p_b"), message("m3", "/吃什么")]

    def tearDown(self):
        self.temp.cleanup()

    def prepare(self, *, command=False, group="g1", **kwargs):
        return self.service.prepare(group, self.messages, command=command, **kwargs)

    def advance(self, prepared, action, *, data=None, source=None, **kwargs):
        return self.service.advance(prepared["turn_id"], {
            "action": action, "constraints": data,
            "source_message_ids": source or [self.messages[-1]["message_id"]], **kwargs})

    def plan(self, *, ack=True):
        result = self.advance(self.prepare(command=True), "PLAN", data=constraints(), tentative=["p_c"])
        if ack:
            self.ack(result, "rank-old")
        return result

    def ack(self, result, mid):
        return self.service.acknowledge("g1", result["delivery_id"], mid, result["text"])

    def selection(self, ranking, **changes):
        return {"ranking_id": ranking["ranking_id"], "ranking_version": ranking["ranking_version"],
                "ordinal": 2, "source_message_id": self.messages[-1]["message_id"],
                "explicit_approval": True, **changes}

    def test_local_limit_applies_after_hard_constraints(self):
        service = build_service(ROOT, Path(self.temp.name))
        service.weather_source = None
        service.clock = lambda: NOW
        data = constraints()
        data["participants"][0].update(origin="虹口足球场", needs={"max_travel_minutes": 20})
        data["participants"][1]["origin"] = "永德路"
        turn = service.prepare("g1", self.messages, command=True)
        result = service.advance(turn["turn_id"], {"action": "PLAN", "constraints": data,
                                                    "source_message_ids": ["m3"]})
        self.assertIn("人民广场", result["text"])
        self.assertLessEqual(len(service.coordinator.ranking("g1", result["ranking_id"]).ranked), 5)

    def test_static_time_hint_and_date_can_change(self):
        data = constraints()
        data["group_constraints"]["time_hint"] = "晚上"
        ranking = self.advance(self.prepare(command=True), "PLAN", data=data)
        self.ack(ranking, "rank-old")
        self.messages.append(message("m4", "周五晚间第二个150找店", reply="rank-old"))
        data["group_constraints"].update(time_hint="晚间", budget_max=150, target_date="2026-12-25")
        self.advance(self.prepare(), "SELECT", data=data, selection=self.selection(ranking))
        self.assertEqual(len(self.poi.calls), 1)

    def test_quote_survives_reply_eviction_and_model_only_sees_relevant_rankings(self):
        old = self.plan()
        for i in range(19):
            self.messages.append(message(f"plan{i}", "重排"))
            new = self.advance(self.prepare(), "PLAN")
            self.ack(new, f"rank{i}")
        for i in range(41):
            self.messages.append(message(f"q{i}", "解释下"))
            self.ack(self.advance(self.prepare(), "RESPOND", reply_text="解释"), f"r{i}")
        self.messages.append(message("choice", "第二个找店", reply="rank-old"))
        turn = self.prepare()
        self.assertEqual([r["delivered_message_id"] for r in turn["model_input"]["rankings"]],
                         ["rank18", "rank-old"])
        result = self.advance(turn, "SELECT", data=constraints(budget=150), selection=self.selection(new))
        self.assertEqual(result["error"], "quote_mismatch")
        self.assertFalse(self.poi.calls)
        self.messages.append(message("again", "引用那版", reply="rank-old"))
        self.advance(self.prepare(), "SELECT", selection=self.selection(old))
        self.assertEqual(len(self.poi.calls), 1)

    def ask_budget(self, ack=True):
        ranking = self.plan()
        self.messages.append(message("choice", "就第二个，找店", reply="rank-old"))
        result = self.advance(self.prepare(), "SELECT", selection=self.selection(ranking))
        self.assertEqual(result["error"], "budget_required")
        if ack:
            self.ack(result, "ask")
        self.assertFalse(self.poi.calls)
        return ranking

    def test_short_budget_answer_consumes_only_one_acknowledged_choice(self):
        ranking = self.ask_budget()
        self.messages.append(message("chat", "聊电影"))
        self.advance(self.prepare(), "IGNORE")
        self.messages.append(message("answer", "150", reply="ask"))
        turn = self.prepare()
        self.assertEqual(turn["model_input"]["pending_selection"]["ordinal"], 2)
        result = self.advance(turn, "COMPLETE_BUDGET", data=constraints(budget=150))
        draft = self.coordinator._drafts[result["draft_id"]]
        self.assertEqual(draft.selection_message_id, "choice")
        self.assertEqual(draft.selected_area, self.coordinator.ranking("g1", ranking["ranking_id"]).ranked[1].area)
        self.messages.append(message("repeat", "150"))
        self.assertEqual(self.advance(self.prepare(), "COMPLETE_BUDGET")["error"], "approval_required")
        self.assertEqual(len(self.poi.calls), 1)

    def test_no_budget_continuation_without_ack_or_after_plan(self):
        self.ask_budget(ack=False)
        self.messages.append(message("answer", "150"))
        self.assertEqual(self.advance(self.prepare(), "COMPLETE_BUDGET", data=constraints(budget=150))["error"],
                         "approval_required")
        self.assertFalse(self.poi.calls)

    def test_budget_continuation_rechecks_travel_and_current_evidence(self):
        self.ask_budget()
        self.messages.append(message("answer", "150，但改从B出发"))
        data = constraints(budget=150)
        data["participants"][0]["origin"] = "B"
        self.assertEqual(self.advance(self.prepare(), "COMPLETE_BUDGET", data=data)["error"], "constraints_changed")
        self.assertFalse(self.poi.calls)

    def test_one_parse_no_undated_weather_and_long_trips_without_invented_limits(self):
        from unittest.mock import patch
        from fairmeet.constraints import constraints_from_decision
        calls = []
        self.service.weather_source = lambda now: calls.append(now)
        with patch("fairmeet.meal_session.constraints_from_decision", wraps=constraints_from_decision) as parser:
            self.plan()
            self.assertEqual(parser.call_count, 1)
        self.assertEqual(calls, [])
        self.messages.append(message("date", "周五"))
        data = constraints()
        data["group_constraints"]["target_date"] = "2026-12-25"
        self.advance(self.prepare(), "PLAN", data=data)
        self.assertEqual(len(calls), 1)

        service = build_service(ROOT, Path(self.temp.name))
        service.clock = lambda: NOW
        service.weather_source = None
        data = constraints()
        data["participants"][0]["origin"] = "东方绿舟"
        data["participants"][1]["origin"] = "滴水湖"
        for mid, limit in [("first", None), ("second", 75)]:
            for p in data["participants"]:
                p["needs"] = {"max_travel_minutes": limit}
            turn = service.prepare("g", [message("start", "我也来", "p_b"), message(mid, "比较")], command=True)
            result = service.advance(turn["turn_id"], dict(action="PLAN", constraints=data,
                                                           source_message_ids=[mid]))
            self.assertIn("没有合适候选" if limit else "超过75分钟", result["text"])

    def test_synthetic_multiturn_execution_matrix(self):
        # Six party sizes and five different ways to progress after delivery.
        for size in (2, 3, 4, 6, 8, 10):
            for flow in ("direct", "short_answer", "change_origin", "switch_mode", "pause_resume"):
                with self.subTest(size=size, flow=flow):
                    group = f"{size}-{flow}"
                    messages = []
                    start = len(self.poi.calls)
                    data = constraints()
                    data["participants"] = [
                        {"participant_id": f"guest{i + 1:02}", "origin": "A" if i % 2 else "D"}
                        for i in range(size)]

                    def step(text, action, *, reply=None, selection=None):
                        mid = str(len(messages))
                        messages.append(message(mid, text, reply=reply))
                        turn = self.service.prepare(group, messages, command=mid == "0")
                        result = self.service.advance(turn["turn_id"], {
                            "action": action, "constraints": data, "source_message_ids": [mid],
                            "selection": selection})
                        if "delivery_id" in result:
                            self.service.acknowledge(group, result["delivery_id"], f"ack-{mid}", result["text"])
                        return result

                    rank = step("/吃什么", "PLAN")
                    wanted = self.coordinator.ranking(group, rank["ranking_id"]).ranked[1].area
                    step("继续聊电影", "IGNORE")
                    if flow == "pause_resume":
                        step("先暂停", "PAUSE")
                    if flow == "change_origin":
                        data["participants"][0]["origin"] = "B"
                    if flow == "switch_mode":
                        data["participants"][0]["travel"] = {"primary_mode": "taxi"}
                    if flow != "short_answer":
                        data["group_constraints"]["budget_max"] = 150
                    selection = dict(ranking_id=rank["ranking_id"], ranking_version=rank["ranking_version"],
                                     ordinal=2, source_message_id=str(len(messages)), explicit_approval=True)
                    result = step("继续，就第二个找店", "SELECT", reply="ack-0", selection=selection)
                    if flow == "short_answer":
                        self.assertEqual(result["error"], "budget_required")
                        self.assertEqual(len(self.poi.calls), start)
                        data["group_constraints"]["budget_max"] = 150
                        result = step("150", "COMPLETE_BUDGET")
                    if flow in {"change_origin", "switch_mode"}:
                        self.assertEqual(result["error"], "constraints_changed")
                        self.assertEqual(len(self.poi.calls), start)
                    else:
                        self.assertIn("候选餐厅", result["text"])
                        self.assertEqual([call[0] for call in self.poi.calls[start:]], [wanted])
                    self.assertTrue(step("结束", "END")["ended"])

    def test_late_question_ack_cannot_revive_superseded_selection(self):
        ranking = self.plan()
        self.messages.append(message("choice", "第二个找店"))
        question = self.advance(self.prepare(), "SELECT", selection=self.selection(ranking))
        self.messages.append(message("replan", "重新排一次"))
        self.advance(self.prepare(), "PLAN")
        self.ack(question, "late")
        self.messages.append(message("answer", "150"))
        answer = self.advance(self.prepare(), "COMPLETE_BUDGET", data=constraints(budget=150))
        self.assertEqual(answer["error"], "approval_required")
        self.assertFalse(self.poi.calls)

    def test_hidden_speakers_require_paging_and_old_trigger_cannot_be_replaced(self):
        self.messages.extend(message(f"later{i}", "闲聊") for i in range(15))
        with self.assertRaisesRegex(ValueError, "unknown participant"):
            self.advance(self.prepare(command=True), "PLAN", data=constraints())
        self.messages.append(message("continue", "接着上面"))
        turn = self.advance(self.prepare(), "READ_MORE")
        self.assertIn("ranking_id", self.advance(turn, "PLAN", data=constraints()))
        self.messages.append(message("stale", "旧消息", at=NOW - timedelta(days=10)))
        self.assertFalse(self.prepare()["handled"])

    def test_command_only_start_and_repeated_command_preserves_context(self):
        self.assertFalse(self.prepare()["handled"])
        first = self.prepare(command=True)
        cid = first["model_input"]["context_id"]
        self.advance(first, "RESPOND", reply_text="你们说的是周五这顿吗？")
        self.messages.append(message("m4", "/吃什么"))
        second = self.prepare(command=True)
        self.assertEqual(second["model_input"]["context_id"], cid)
        self.assertEqual(len(second["model_input"]["messages"]), 4)

    def test_chinese_ranking_labels_preserve_selection_identity(self):
        self.service = build_service(ROOT, Path(self.temp.name))
        self.service.clock = lambda: NOW
        self.coordinator = self.service.coordinator
        self.coordinator.clock = lambda: NOW
        self.coordinator.poi_provider = self.poi
        self.service.weather_source = None
        self.messages = [message("cn1", "/吃什么 民雷路 永德路 虹口足球场")]
        data = {"group_constraints": {}, "participants": [
            {"participant_id": "p_a", "origin": "民雷路"},
            {"participant_id": "guest01", "origin": "永德路"},
            {"participant_id": "guest02", "origin": "虹口足球场"}]}
        result = self.advance(self.prepare(command=True), "PLAN", data=data)
        self.assertIn("打浦桥", result["text"])
        self.assertIn("人民广场", result["text"])
        self.assertNotIn("Dapuqiao", result["text"])
        self.assertNotIn("People's Square", result["text"])
        ranked = self.coordinator.ranking("g1", result["ranking_id"]).ranked
        stations = {p["participant_id"]: p["origin"] for p in data["participants"]}
        for area in ranked:
            for route in area.participant_routes:
                self.assertIn(f"{stations[route.participant_id]}约{route.travel_minutes}分钟", result["text"])
        self.assertNotIn("平均约", result["text"])
        self.assertNotIn("天气暂不可用", result["text"])
        self.ack(result, "rank-cn")
        self.messages.append(message("cn2", "就打浦桥，人均150，找店", reply="rank-cn"))
        prepared = self.prepare()
        rows = prepared["model_input"]["rankings"][0]["ranked"]
        ordinal = next(i for i, row in enumerate(rows, 1) if row["display_name"] == "打浦桥")
        self.assertEqual(rows[ordinal - 1]["area"], "Dapuqiao")
        data["group_constraints"]["budget_max"] = 150
        draft = self.advance(prepared, "SELECT", data=data,
                             selection=self.selection(result, ordinal=ordinal))
        self.assertEqual(self.poi.calls[0][0], "Dapuqiao")
        self.assertIn("已确认 打浦桥", draft["text"])
        self.assertNotIn("Dapuqiao", draft["text"].splitlines()[0])

    def test_full_replay_start_explain_divert_join_quote_select_and_end(self):
        old = self.plan()
        original_context = self.service.sessions["g1"].context_id
        self.assertEqual(self.poi.calls, [])
        self.messages.append(message("m4", "第二个为什么排后面", "p_b"))
        explanation = self.advance(self.prepare(), "RESPOND", reply_text="这版第二个的最长通勤更久喵。")
        self.assertIn("最长通勤", explanation["text"])
        self.messages.append(message("m5", "晚上打游戏吗"))
        self.assertFalse(self.advance(self.prepare(), "IGNORE")["handled"])
        self.messages.append(message("m6", "我也来，从B走", "p_c"))
        new = self.advance(self.prepare(), "PLAN", data=constraints(third=True),
                           reply_text="算上丙，按三个人重新比较喵。", tentative=[])
        self.ack(new, "rank-new")
        self.assertEqual(new["ranking_version"], old["ranking_version"] + 1)
        self.messages.append(message("m7", "就第二个，人均150，找家店", reply="rank-new"))
        restaurants = self.advance(self.prepare(), "SELECT", data=constraints(third=True, budget=150),
                                  selection=self.selection(new))
        self.assertIn("候选餐厅", restaurants["text"])
        self.assertEqual(len(self.poi.calls), 1)
        self.ack(restaurants, "restaurants")
        self.messages.append(message("m8", "就这家了，周五见"))
        self.advance(self.prepare(), "END", reply_text="好，周五见喵。")
        self.messages.append(message("m9", "游戏走起"))
        self.assertFalse(self.prepare()["handled"])
        self.messages.append(message("m10", "/吃什么"))
        new_context = self.prepare(command=True)["model_input"]["context_id"]
        self.assertNotEqual(new_context, original_context)
        self.assertNotIn(old["ranking_id"], self.coordinator._rankings)

    def test_old_quote_after_join_rejected_and_new_reference_cannot_override_quote(self):
        old = self.plan()
        self.messages.append(message("m4", "我也来", "p_c"))
        new = self.advance(self.prepare(), "PLAN", data=constraints(third=True))
        self.ack(new, "rank-new")
        self.messages.append(message("m5", "就第二个，150，找店", reply="rank-old"))
        result = self.advance(self.prepare(), "SELECT", data=constraints(third=True, budget=150),
                              selection=self.selection(old))
        self.assertEqual(result["error"], "constraints_changed")
        self.messages.append(message("m6", "按这个第二个", reply="rank-old"))
        result = self.advance(self.prepare(), "SELECT", selection=self.selection(new))
        self.assertEqual(result["error"], "quote_mismatch")
        self.assertEqual(self.poi.calls, [])

    def test_unacknowledged_false_approval_and_missing_budget_call_no_poi(self):
        ranking = self.plan(ack=False)
        cases = [("ranking_not_acknowledged", constraints(budget=150), {}),
                 ("approval_required", constraints(budget=150), {"explicit_approval": False}),
                 ("budget_required", constraints(), {})]
        for i, (code, data, fields) in enumerate(cases):
            with self.subTest(code=code):
                if i == 1:
                    self.ack(ranking, "rank-old")
                self.messages.append(message(f"select-{i}", "第二个找店", at=self.now))
                result = self.advance(self.prepare(command=True), "SELECT", data=data,
                                      selection=self.selection(ranking, **fields))
                self.assertEqual(result["error"], code)
        self.assertEqual(self.poi.calls, [])

    def test_new_budget_below_area_floor_queries_actual_restaurants(self):
        ranking = self.plan()
        self.messages.append(message("m4", "人均10，就第二个找店"))
        result = self.advance(self.prepare(), "SELECT", data=constraints(budget=10), selection=self.selection(ranking))
        self.assertNotIn("error", result)
        self.assertEqual(len(self.poi.calls), 1)
        self.assertIn("没有符合当前预算", result["text"])
        self.assertNotIn("餐厅数据暂不可用", result["text"])

    def test_nullable_auxiliary_fields_preserve_progress_and_allow_reply(self):
        self.plan()
        session = self.service.sessions["g1"]
        session.summary = "两人等选区"
        session.pending_questions = ["选哪里"]
        self.messages.append(message("m4", "解释一下"))
        result = self.service.advance(self.prepare()["turn_id"], {
            "action": "RESPOND", "reply_text": "我继续解释喵", "summary": None,
            "tentative": None, "pending_questions": None, "source_message_ids": None,
            "memory_operations": None})
        self.assertEqual(result["text"], "我继续解释喵")
        self.assertEqual(session.summary, "两人等选区")
        self.assertEqual(session.tentative, ["p_c"])
        self.assertEqual(session.pending_questions, ["选哪里"])
        self.messages.append(message("m5", "不用再问"))
        self.advance(self.prepare(), "UPDATE", tentative=[], pending_questions=[])
        self.assertEqual(session.tentative, [])
        self.assertEqual(session.pending_questions, [])

    def test_restaurant_filters_and_participant_order_do_not_require_reranking(self):
        ranking = self.advance(self.prepare(command=True), "PLAN", data=constraints(budget=150))
        self.ack(ranking, "rank-old")
        self.messages.append(message("m4", "改成人均100，不吃日料，第二个找店"))
        data = constraints(budget=100)
        data["participants"].reverse()
        data["group_constraints"].update(preferred_cuisines=["chinese"], excluded_cuisines=["japanese"])
        result = self.advance(self.prepare(), "SELECT", data=data, selection=self.selection(ranking))
        self.assertNotIn("error", result)
        self.assertEqual(len(self.poi.calls), 1)
        self.assertEqual(self.coordinator._group_versions["g1"], 1)

    def test_taxi_never_becomes_metro_and_no_weather_or_poi(self):
        calls = []
        self.service.weather_source = lambda now: calls.append(now)
        data = constraints()
        data["participants"][0]["travel"] = {"primary_mode": "taxi", "mode_policy": "fixed"}
        result = self.advance(self.prepare(command=True), "PLAN", data=data)
        self.assertEqual(result["error"], "needs_live_routing")
        self.assertEqual(calls, [])
        self.assertEqual(self.poi.calls, [])

    def test_unspecified_nullable_mode_and_limits_plan_without_silent_failure(self):
        data = constraints()
        data["group_constraints"] = {"budget_max": None, "preferred_cuisines": None, "excluded_cuisines": None}
        for p in data["participants"]:
            p["travel"] = {"primary_mode": None, "fallback_mode": None, "mode_policy": None,
                           "evidence_message_ids": None}
            p["needs"] = {"max_travel_minutes": None, "max_taxi_cost_yuan": None, "max_taxi_distance_km": None}
        result = self.advance(self.prepare(command=True), "PLAN", data=data)
        self.assertIn("商圈比较", result["text"])
        self.assertIn("ranking_id", result)
        self.assertEqual(self.poi.calls, [])

    def test_explicit_taxi_survives_other_nullable_travel_fields(self):
        data = constraints()
        data["participants"][0]["travel"] = {"primary_mode": "taxi", "mode_policy": "fixed", "fallback_mode": None}
        data["participants"][0]["needs"] = {"max_taxi_cost_yuan": None}
        result = self.advance(self.prepare(command=True), "PLAN", data=data)
        self.assertEqual(result["error"], "needs_live_routing")

    def test_delivery_text_mismatch_or_simulation_does_not_ack_and_ack_is_idempotent(self):
        result = self.plan(ack=False)
        for mid, text in [("sim-1", result["text"]), ("qq1", result["text"] + "改写")]:
            with self.assertRaises(ValueError):
                self.service.acknowledge("g1", result["delivery_id"], mid, text)
        self.assertFalse(self.coordinator.ranking("g1", result["ranking_id"]).acknowledged)
        self.ack(result, "qq1")
        self.assertTrue(self.ack(result, "qq1")["acknowledged"])

    def test_paused_meal_accepts_natural_resume_and_ended_meal_stays_ended(self):
        self.plan()
        self.messages.append(message("pause", "先暂停"))
        self.advance(self.prepare(), "PAUSE")
        self.now += timedelta(minutes=61)
        self.messages.append(message("m4", "继续刚才的饭局", at=self.now))
        prepared = self.prepare()
        self.assertEqual(prepared["model_input"]["session_status"], "paused")
        self.advance(prepared, "RESPOND", reply_text="接着看喵")
        self.assertEqual(self.service.sessions["g1"].status, "active")
        self.messages.append(message("m5", "继续看", reply="rank-old", at=self.now))
        self.assertTrue(self.prepare()["handled"])
        self.messages.append(message("m6", "先别看了", at=self.now))
        self.advance(self.prepare(), "END")
        self.messages.append(message("m7", "再看看", reply="rank-old", at=self.now))
        self.assertFalse(self.prepare()["handled"])

    def test_irrelevant_messages_do_not_change_meal_state(self):
        self.plan()
        self.now += timedelta(minutes=50)
        self.messages.append(message("m4", "游戏", at=self.now))
        self.advance(self.prepare(), "IGNORE")
        self.now += timedelta(minutes=11)
        self.messages.append(message("m5", "还是游戏", at=self.now))
        prepared = self.prepare()
        self.assertEqual(prepared["model_input"]["session_status"], "active")
        self.assertFalse(self.advance(prepared, "IGNORE")["handled"])
        self.assertEqual(self.service.sessions["g1"].status, "active")

    def test_history_preview_pages_budget_and_expired_turn(self):
        self.messages = [message(f"h{i}", "上文") for i in range(180)]
        prepared = self.prepare(command=True)
        self.assertEqual(len(prepared["model_input"]["messages"]), 12)
        for size in [62, 112, 162, 180]:
            prepared = self.advance(prepared, "READ_MORE")
            self.assertEqual(len(prepared["model_input"]["messages"]), size)
        self.assertIn("看不到", self.advance(prepared, "READ_MORE")["text"])
        self.messages.append(message("next", "/吃什么"))
        prepared = self.prepare(command=True)
        self.service.turns[prepared["turn_id"]]["deadline"] = 0
        with self.assertRaises(ValueError):
            self.advance(prepared, "PLAN", data=constraints())
        self.assertEqual(self.coordinator._rankings, {})

    def test_all_retained_history_is_reachable_within_turn_deadline(self):
        self.messages = [message(f"h{i}", "上文") for i in range(500)]
        prepared = self.prepare(command=True)
        for size in [62, 112, 162, 212, 262, 312, 362, 412, 462, 500]:
            prepared = self.advance(prepared, "READ_MORE")
            self.assertEqual(len(prepared["model_input"]["messages"]), size)
        self.assertFalse(prepared["model_input"]["more_history_available"])
        self.assertIn("看不到", self.advance(prepared, "READ_MORE")["text"])

    def test_idle_meal_can_resume_naturally_without_a_new_command(self):
        ranking = self.plan()
        context = self.service.sessions["g1"].context_id
        self.now += timedelta(minutes=61)
        self.messages.append(message("m4", "接着刚才的饭局，第二个，人均100找店", at=self.now))
        prepared = self.prepare()
        self.assertEqual(prepared["model_input"]["session_status"], "active")
        result = self.advance(prepared, "SELECT", data=constraints(budget=100), selection=self.selection(ranking))
        self.assertNotIn("error", result)
        self.assertEqual(len(self.poi.calls), 1)
        self.assertEqual(self.service.sessions["g1"].context_id, context)
        self.assertEqual(self.service.sessions["g1"].status, "active")

    def test_elapsed_time_does_not_expire_static_ranking_or_require_reentry(self):
        ranking = self.plan()
        self.now += timedelta(days=8)
        self.messages.append(message("late", "继续，上次第二个商圈人均150找店", at=self.now))
        prepared = self.prepare()
        self.assertTrue(prepared["handled"])
        self.assertIsNone(prepared["model_input"]["rankings"][0]["expires_at"])
        result = self.advance(prepared, "SELECT", data=constraints(budget=150), selection=self.selection(ranking))
        self.assertNotIn("error", result)
        self.assertEqual(len(self.poi.calls), 1)

    def test_unrelated_chat_does_not_resume_explicit_pause(self):
        self.plan()
        self.messages.append(message("pause", "暂停吧"))
        self.advance(self.prepare(), "PAUSE")
        self.messages.append(message("chat", "打游戏吗"))
        self.assertFalse(self.advance(self.prepare(), "IGNORE")["handled"])
        self.assertEqual(self.service.sessions["g1"].status, "paused")

    def test_station_spelling_changes_preserve_selection_but_new_station_does_not(self):
        ranking = self.plan()
        self.messages.append(message("m4", "第二个150找店"))
        data = constraints(budget=150)
        data["participants"][0]["origin"] = "A地铁站"
        data["participants"][1]["origin"] = "D站"
        result = self.advance(self.prepare(), "SELECT", data=data, selection=self.selection(ranking))
        self.assertNotIn("error", result)
        self.assertEqual(len(self.poi.calls), 1)
        self.messages.append(message("m5", "换从B站走，还选第二个"))
        data["participants"][0]["origin"] = "B站"
        result = self.advance(self.prepare(), "SELECT", data=data, selection=self.selection(ranking))
        self.assertEqual(result["error"], "constraints_changed")
        self.assertEqual(len(self.poi.calls), 1)

    def test_duplicate_inbound_and_single_use_turn_prevent_repeated_queries(self):
        self.plan()
        self.assertTrue(self.prepare(command=True)["duplicate"])
        self.messages.append(message("m4", "再比较"))
        p = self.prepare()
        self.advance(p, "RESPOND", reply_text="好喵")
        with self.assertRaises(KeyError):
            self.advance(p, "PLAN", data=constraints())

    def test_cross_group_and_invisible_evidence_cannot_mutate(self):
        ranking = self.plan()
        self.messages.append(message("m4", "/吃什么"))
        prepared = self.prepare(command=True, group="g2")
        result = self.advance(prepared, "SELECT", data=constraints(budget=150), selection=self.selection(ranking))
        self.assertEqual(result["error"], "unknown_ranking")
        self.messages.append(message("m5", "更正"))
        with self.assertRaises(ValueError):
            self.advance(self.prepare(), "PLAN", data=constraints(), source=["not-visible"])
        self.assertEqual(self.poi.calls, [])

    def test_unsupported_hard_constraint_and_nan_do_not_overwrite_state(self):
        self.plan()
        for i, bad in enumerate([{"group_constraints": {"dietary_restriction": "不吃牛肉"}},
                                 {"group_constraints": {"budget_max": float("nan")}}]):
            self.messages.append(message(f"bad{i}", "新要求"))
            with self.assertRaises(ValueError):
                self.advance(self.prepare(), "PLAN", data=bad)
            self.assertEqual(self.service.sessions["g1"].constraints, constraints())

    def test_memory_is_disabled_by_default_and_atomic_when_owner_check_fails(self):
        self.plan()
        self.messages.append(message("m4", "以后记住我不吃牛肉"))
        operation = {"operation": "UPSERT", "participant_id": "p_a", "category": "dietary_restriction",
                     "value": "不吃牛肉", "source": "explicit_management", "evidence_message_ids": ["m4"]}
        with self.assertRaises(ValueError):
            self.advance(self.prepare(), "RESPOND", memory_operations=[operation])
        self.messages.append(message("m5", "记住", "p_a"))
        prepared = self.prepare(memory_enabled=True)
        bad = {**operation, "participant_id": "p_b"}
        with self.assertRaises(MemoryOperationRejected):
            self.advance(prepared, "RESPOND", memory_operations=[operation, bad])
        self.messages.append(message("m6", "查看我的偏好"))
        prepared = self.prepare(memory_enabled=True)
        self.assertTrue(all(not p["facts"] for p in prepared["model_input"]["participant_memories"]))

    def test_preference_can_be_read_and_forgotten_in_same_group_only(self):
        self.plan()
        self.messages.append(message("m4", "以后聚餐记住我不吃牛肉"))
        operation = {"operation": "UPSERT", "participant_id": "p_a", "category": "dietary_restriction",
                     "value": "不吃牛肉", "source": "explicit_management", "evidence_message_ids": ["m4"]}
        self.advance(self.prepare(memory_enabled=True), "RESPOND", memory_operations=[operation], reply_text="记住了喵")
        self.messages.append(message("m5", "查看"))
        prepared = self.prepare(memory_enabled=True)
        facts = prepared["model_input"]["participant_memories"][0]["facts"]
        self.assertEqual(facts[0]["value"], "不吃牛肉")
        other = self.service.prepare("g2", self.messages, command=True, memory_enabled=True)
        self.assertTrue(all(not p["facts"] for p in other["model_input"]["participant_memories"]))
        delete = {"operation": "DELETE", "participant_id": "p_a", "memory_id": facts[0]["memory_id"],
                  "source": "explicit_management", "evidence_message_ids": ["m5"]}
        self.advance(prepared, "RESPOND", memory_operations=[delete])
        self.messages.append(message("m6", "/吃什么"))
        other = self.prepare(command=True, group="g2", memory_enabled=True)
        self.assertTrue(all(not p["facts"] for p in other["model_input"]["participant_memories"]))

    def test_provider_failure_preserves_last_delivered_ranking(self):
        result = self.plan()
        self.poi.search_around = lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("secret"))
        self.messages.append(message("m4", "就第二个150找店"))
        failed = self.advance(self.prepare(), "SELECT", data=constraints(budget=150), selection=self.selection(result))
        self.assertEqual(failed["error"], "tool_unavailable")
        self.assertNotIn("secret", failed["text"])
        self.assertTrue(self.coordinator.ranking("g1", result["ranking_id"]).acknowledged)

    def test_worker_protocol_sanitizes_bad_requests_and_builds_real_catalog(self):
        source = io.StringIO(json.dumps({"id": 1, "op": "unknown", "args": {}}) + "\n")
        target = io.StringIO()
        run(self.service, source, target)
        self.assertEqual(json.loads(target.getvalue())["error"], "meal_request_failed")
        built = build_service(ROOT, Path(self.temp.name))
        self.assertGreater(len(built.coordinator.areas), 20)

    def test_assistant_history_is_context_but_cannot_supply_user_evidence(self):
        self.messages.insert(0, {**message("bot", "按三个人看"), "sender_id": "p_bot", "author_role": "assistant"})
        p = self.prepare(command=True)
        self.assertEqual(p["model_input"]["messages"][0]["author_role"], "assistant")
        with self.assertRaises(ValueError):
            self.advance(p, "PLAN", data=constraints(), source=["bot"])
        self.assertEqual(self.coordinator._rankings, {})

    def test_design_shanghai_origins_reorder_and_quote_current_rank_before_poi(self):
        self.service = build_service(ROOT, Path(self.temp.name))
        self.service.clock = lambda: NOW
        self.coordinator = self.service.coordinator
        self.coordinator.clock = lambda: NOW
        self.coordinator.poi_provider = self.poi
        self.service.weather_source = None
        self.messages = [message("s1", "周五下班聚一下，我从莘庄走"),
                         message("s2", "我在五角场", "p_b"), message("s3", "/吃什么")]
        data = {"group_constraints": {}, "participants": [
            {"participant_id": "p_a", "origin": "莘庄"}, {"participant_id": "p_b", "origin": "五角场"}]}
        old = self.advance(self.prepare(command=True), "PLAN", data=data)
        self.ack(old, "rank-old")
        self.messages.append(message("s4", "我也来，从中山公园走", "p_c"))
        data["participants"].append({"participant_id": "p_c", "origin": "中山公园"})
        new = self.advance(self.prepare(), "PLAN", data=data)
        self.ack(new, "rank-new")
        first = self.coordinator.ranking("g1", old["ranking_id"]).ranked
        second = self.coordinator.ranking("g1", new["ranking_id"]).ranked
        self.assertNotEqual(first[0].area, second[0].area)
        self.assertIn("商圈顺序有变化", new["text"])
        self.messages.append(message("s5", "就第二个，人均150，找店", reply="rank-old"))
        data["group_constraints"]["budget_max"] = 150
        stale = self.advance(self.prepare(), "SELECT", data=data, selection=self.selection(old))
        self.assertEqual(stale["error"], "constraints_changed")
        self.assertEqual(self.poi.calls, [])
        self.messages.append(message("s6", "那按新版第二个找店", reply="rank-new"))
        draft = self.advance(self.prepare(), "SELECT", selection=self.selection(new))
        self.assertEqual(self.poi.calls[0][0], second[1].area)
        self.ack(draft, "restaurants")

    def test_preference_storage_cap_rolls_back_the_whole_batch(self):
        self.plan()
        for batch in range(2):
            self.messages.append(message(f"store{batch}", "记住这些长期口味偏好"))
            ops = [{"operation": "UPSERT", "participant_id": "p_a", "category": "cuisine_preference",
                    "value": f"偏好{i}", "source": "explicit_management",
                    "evidence_message_ids": [f"store{batch}"]} for i in range(batch * 20, batch * 20 + (20 if batch == 0 else 10))]
            self.advance(self.prepare(memory_enabled=True), "RESPOND", memory_operations=ops)
        self.messages.append(message("cap", "再记一条"))
        prepared = self.prepare(memory_enabled=True)
        facts = prepared["model_input"]["participant_memories"][0]["facts"]
        with self.assertRaises(MemoryOperationRejected):
            self.advance(prepared, "RESPOND", memory_operations=[{
                "operation": "DELETE", "participant_id": "p_a", "memory_id": facts[0]["memory_id"],
                "source": "explicit_management", "evidence_message_ids": ["cap"]}, *[{
                "operation": "UPSERT", "participant_id": "p_a", "category": "dietary_restriction",
                "value": f"新禁忌{i}", "source": "explicit_management", "evidence_message_ids": ["cap"]}
                    for i in range(2)]])
        self.messages.append(message("view", "查看"))
        refreshed = self.prepare(memory_enabled=True)["model_input"]["participant_memories"][0]["facts"]
        self.assertEqual({f["memory_id"] for f in facts}, {f["memory_id"] for f in refreshed})


if __name__ == "__main__":
    unittest.main()
