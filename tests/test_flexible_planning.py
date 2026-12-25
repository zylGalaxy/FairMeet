from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from fairmeet.amap import AmapConfig, AmapWeather
from fairmeet.cache.l1_metro import MetroL1Cache
from fairmeet.catalog import SEED_AREAS
from fairmeet.conversation import ConversationContext, ConversationMessage
from fairmeet.decision import AgentAction, AgentDecision
from fairmeet.deepseek import DeepSeekConfig, DeepSeekDecisionBackend
from fairmeet.extraction import FixtureChatExtractor
from fairmeet.memory import MemoryConfig, SQLiteUserMemory
from fairmeet.models import Weather
from fairmeet.onebot_shadow import OneBotShadowApplication
from fairmeet.onebot_shadow_cli import LiveAmapWeatherSource
from fairmeet.shadow import QQShadowRuntime, constraints_from_decision
from fairmeet.weather import DailyForecast, WeatherOutlook


ROOT = Path(__file__).resolve().parents[1]
NOW = datetime.fromisoformat("2026-10-26T12:00:00+08:00")


def chat(group="synthetic-group"):
    return ConversationContext(
        group,
        (ConversationMessage("request", "reporter", "我们两个人，一个在徐家汇，一个在张江高科，帮忙找地方吃饭", NOW),),
        NOW, "request", "qq_onebot", planning_context_id="synthetic-meal",
    )


def payload():
    return {
        "action": "PLAN", "missing_fields": [], "hard_conflicts": [],
        "response_text": None, "memory_operations": [],
        "constraints": {
            "group_constraints": {},
            "participants": [
                {
                    "participant_id": f"guest{index:02d}", "origin": origin,
                    "travel": {
                        "primary_mode": "metro", "fallback_mode": None,
                        "mode_policy": "default", "evidence_message_ids": ["m01"],
                    },
                }
                for index, origin in enumerate(("徐家汇", "张江高科"), 1)
            ],
        },
    }


class ModelTransport:
    def __init__(self, decision):
        self.decision = decision
        self.calls = []

    def post_json(self, endpoint, body, headers, timeout_seconds):
        self.calls.append(body)
        return {
            "status": "completed",
            "output": [{"type": "message", "content": [{
                "type": "output_text", "text": json.dumps(self.decision, ensure_ascii=False),
            }]}],
        }


def backend(decision=None):
    return DeepSeekDecisionBackend(DeepSeekConfig("synthetic-key"), ModelTransport(decision or payload()))


def runtime(model):
    return QQShadowRuntime(
        MetroL1Cache.from_file(ROOT / "examples/qq_demo_metro.json"),
        FixtureChatExtractor(), SEED_AREAS, decision_backend=model,
    )


def outlook(rainy=True):
    return WeatherOutlook((
        DailyForecast(date(2026, 10, 26), "晴", "晴", 25, 18),
        DailyForecast(date(2026, 10, 27), "多云", "小雨" if rainy else "晴", 24, 17),
        DailyForecast(date(2026, 10, 28), "阵雨" if rainy else "晴", "阴", 22, 16),
        DailyForecast(date(2026, 10, 29), "晴", "晴", 23, 16),
    ), "synthetic-weather", NOW - timedelta(hours=1), NOW)


class FlexibleApplicationTests(unittest.IsolatedAsyncioTestCase):
    async def test_one_speaker_two_guests_plans_without_date_budget_or_memory(self):
        model = backend()
        calls = []
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteUserMemory(MemoryConfig(Path(directory) / "memory.sqlite3", "synthetic-secret-123"))
            app = OneBotShadowApplication(
                runtime(model), lambda ctx: calls.append(ctx) or outlook(),
                memory=store, send_drafts=True,
            )
            reply = await app.on_context(chat())
            self.assertEqual(store.list_for_identity("qq_onebot", "reporter"), ())
        self.assertEqual(app.last_result.status, "draft_ready")
        self.assertEqual(app.audit.memory_changes, 0)
        self.assertIsNone(app.last_constraints.meeting_at)
        self.assertIsNone(app.last_constraints.budget_per_person)
        self.assertEqual(len(calls), 1)
        self.assertIn("参与者A", reply.text)
        self.assertIn("参与者B", reply.text)
        self.assertNotIn("guest:", reply.text)
        self.assertIn("时间暂未定", reply.text)
        self.assertIn("预算暂未定", reply.text)
        self.assertIn("2026-10-27：白天多云，夜间小雨", reply.text)
        self.assertIn("2026-10-28：白天阵雨", reply.text)
        self.assertIn("上海时间", reply.text)
        visible = json.loads(model.transport.calls[0]["input"])
        self.assertNotIn("reporter", json.dumps(visible))
        self.assertEqual(visible["messages"][0]["content"], chat().messages[0].content)

    async def test_undated_ranking_does_not_change_with_recent_rain(self):
        results = []
        for forecast in (outlook(True), outlook(False)):
            app = OneBotShadowApplication(runtime(backend()), lambda _: forecast)
            await app.on_context(chat())
            results.append(app.last_result.ranking)
        self.assertEqual(results[0], results[1])

    async def test_forecast_failure_is_advisory_and_secret_free(self):
        def unavailable(_):
            raise TimeoutError("synthetic-key must not reach chat")
        app = OneBotShadowApplication(runtime(backend()), unavailable, send_drafts=True)
        reply = await app.on_context(chat())
        self.assertEqual(app.last_result.status, "draft_ready")
        self.assertIn("推荐商圈", reply.text)
        self.assertIn("预报暂不可用", reply.text)
        self.assertNotIn("synthetic-key", reply.text)

    async def test_date_outside_forecast_does_not_borrow_todays_weather(self):
        decision = payload()
        decision["constraints"]["group_constraints"] = {"target_date": "2026-11-01"}
        app = OneBotShadowApplication(runtime(backend(decision)), lambda _: outlook(), send_drafts=True)
        reply = await app.on_context(chat())
        self.assertEqual(app.last_result.status, "draft_ready")
        self.assertIn("2026-11-01 不在本次已返回", reply.text)
        self.assertNotIn("所选日期天气参考", reply.text)

    async def test_anonymous_taxi_intent_is_not_substituted_or_exposed_as_an_id(self):
        decision = payload()
        decision["constraints"]["participants"][0]["travel"].update(primary_mode="taxi", mode_policy="fixed")
        calls = []
        app = OneBotShadowApplication(runtime(backend(decision)), lambda _: calls.append(True), send_drafts=True)
        reply = await app.on_context(chat())
        self.assertEqual(app.last_result.status, "needs_live_routing")
        self.assertIn("参与者A", reply.text)
        self.assertNotIn("guest:", reply.text)
        self.assertEqual(app.last_constraints.participants[0].primary_mode, "taxi")
        self.assertEqual(calls, [])

    async def test_explicit_budget_is_preserved_without_catalog_area_rejection(self):
        decision = payload()
        decision["constraints"]["group_constraints"] = {"budget_max": 1}
        app = OneBotShadowApplication(runtime(backend(decision)), lambda _: outlook())
        await app.on_context(chat())
        self.assertEqual(app.last_result.status, "draft_ready")
        self.assertEqual(app.last_constraints.budget_per_person, 1)
        self.assertNotIn("预算暂未定", app.last_result.draft_reply)

    async def test_later_date_and_evening_hint_do_not_invent_an_exact_time(self):
        model = backend()
        app = OneBotShadowApplication(runtime(model), lambda _: outlook())
        await app.on_context(chat())
        model.transport.decision = payload()
        model.transport.decision["constraints"]["group_constraints"] = {
            "target_date": "2026-10-27", "time_hint": "晚上",
        }
        context = replace(chat(), messages=(*chat().messages, ConversationMessage(
            "followup", "reporter", "那就明晚吧，几点再说", NOW + timedelta(minutes=1)
        )), trigger_message_id="followup")
        await app.on_context(context)
        self.assertIsNone(app.last_constraints.meeting_at)
        self.assertEqual(app.last_constraints.target_date, date(2026, 10, 27))
        self.assertEqual(app.last_constraints.time_hint, "晚上")
        self.assertIn("2026-10-27", app.last_result.draft_reply)
        self.assertIn("2026-10-27，晚上", app.last_result.draft_reply)
        self.assertIn("夜间小雨", app.last_result.draft_reply)

    async def test_unknown_origin_only_asks_for_nearby_station_without_weather(self):
        decision = payload()
        decision["constraints"]["participants"][0]["origin"] = "浦东某处"
        calls = []
        app = OneBotShadowApplication(runtime(backend(decision)), lambda _: calls.append(True), send_clarifications=True)
        reply = await app.on_context(chat())
        self.assertEqual(app.last_result.status, "needs_clarification")
        self.assertIn("哪一站附近", app.last_result.draft_reply)
        self.assertIn("参与者A在浦东某处哪一站附近", reply.text)
        self.assertEqual(app.last_result.missing_fields, ("participants.*.origin",))
        self.assertEqual(calls, [])

    async def test_chat_and_read_more_never_fetch_weather(self):
        for action in ("RESPOND", "READ_MORE"):
            decision = payload()
            decision.update(action=action, response_text="收到，先聊别的")
            calls = []
            app = OneBotShadowApplication(runtime(backend(decision)), lambda _: calls.append(True))
            await app.on_context(chat())
            self.assertEqual(calls, [])

    async def test_missing_budget_still_blocks_restaurant_stage_before_poi(self):
        app = OneBotShadowApplication(runtime(backend()), lambda _: outlook())
        await app.on_context(chat())
        class ForbiddenPOI:
            def search_around(self, *args, **kwargs):
                raise AssertionError("POI must not be called before budget is known")
        selected = app.last_result.ranking["ranked"][0]["area"]
        with self.assertRaisesRegex(ValueError, "budget"):
            app.runtime.process_area_selection(app.last_result, (selected,), ForbiddenPOI(), app.last_constraints)


class FlexibleIdentityTests(unittest.TestCase):
    def test_guests_are_scoped_and_cannot_be_memory_owners(self):
        decision = payload()
        decision["memory_operations"] = [{
            "operation": "UPSERT", "participant_id": "guest01", "memory_id": None,
            "category": "location", "value": "徐家汇", "source": "meal_context",
            "evidence_message_ids": ["m01"],
        }]
        model = backend(decision)
        first = model.predict(chat("group-a"))
        second = model.predict(chat("group-b"))
        self.assertNotEqual(first.participants[0]["participant_id"], second.participants[0]["participant_id"])
        self.assertEqual(first.memory_operations, ())
        self.assertEqual(first.participants[0]["travel"]["evidence_message_ids"], ["request"])

    def test_guest_requires_visible_user_evidence_not_assistant_or_unknown(self):
        context = replace(chat(), messages=(*chat().messages, ConversationMessage(
            "bot-reply", "bot", "示例地点", NOW, author_role="assistant"
        )))
        for evidence in ([], ["m99"], ["m02"]):
            decision = payload()
            decision["constraints"]["participants"][0]["travel"]["evidence_message_ids"] = evidence
            self.assertEqual(len(backend(decision).predict(context).participants), 1)

    def test_stale_model_time_budget_gaps_do_not_block_but_conflicts_do(self):
        parsed = backend().predict(chat())
        decision = replace(parsed, action=AgentAction.ASK_CLARIFICATION,
                           missing_fields=("group_constraints.target_time", "group_constraints.budget_max"))
        self.assertEqual(constraints_from_decision(decision).missing_fields, ())
        conflict = replace(decision, hard_conflicts=({"reason": "incompatible hard requirements"},))
        self.assertIn("hard_conflicts", constraints_from_decision(conflict).missing_fields)


class DatedWeatherTests(unittest.TestCase):
    def forecast_payload(self):
        return {"status": "1", "forecasts": [{
            "reporttime": "2026-10-26 11:00:00", "casts": [
                {"date": day.date.isoformat(), "dayweather": day.day_condition,
                 "nightweather": day.night_condition,
                 "daytemp": str(day.day_temperature_c), "nighttemp": str(day.night_temperature_c)}
                for day in outlook().days
            ],
        }]}

    def test_real_adapter_requests_forecasts_preserves_dates_and_publication(self):
        calls = []
        adapter = AmapWeather(AmapConfig("synthetic-key"), requester=lambda url, _: calls.append(url) or self.forecast_payload())
        result = adapter.outlook(None, NOW)
        self.assertEqual(parse_qs(urlparse(calls[0]).query)["extensions"], ["all"])
        self.assertEqual(parse_qs(urlparse(calls[0]).query)["city"], ["310000"])
        self.assertTrue(result.usable)
        self.assertEqual(result.observed_at, NOW - timedelta(hours=1))
        self.assertEqual(len(result.data.days), 4)
        self.assertIn("来源：高德地图", result.data.summary())
        self.assertNotIn("amap-web-service", result.data.summary())
        self.assertEqual(result.data.source, "amap-web-service")
        self.assertIsNone(result.data.for_date(None))
        self.assertIsNone(result.data.for_date(date(2026, 10, 30)))
        self.assertEqual(result.data.meal_advisory(None), "")
        self.assertEqual(result.data.meal_advisory(date(2026, 10, 30)), "")
        self.assertEqual(result.data.meal_advisory(date(2026, 10, 26)), "")
        self.assertEqual(result.data.meal_advisory(
            date(2026, 10, 27), datetime.fromisoformat("2026-10-27T12:00:00+08:00")), "")
        advisory = result.data.meal_advisory(
            date(2026, 10, 27), datetime.fromisoformat("2026-10-27T19:00:00+08:00"))
        self.assertIn("小雨", advisory)
        self.assertNotIn("10月28日", advisory)

    def test_target_night_uses_that_date_not_live_weather_or_first_day(self):
        adapter = AmapWeather(AmapConfig("synthetic-key"), requester=lambda *_: self.forecast_payload())
        with patch("fairmeet.amap._now", return_value=NOW):
            result = adapter.forecast(None, datetime.fromisoformat("2026-10-27T19:00:00+08:00"))
        self.assertEqual(result.data.condition, "小雨")
        self.assertTrue(result.data.is_adverse)
        self.assertEqual(result.data.temperature_c, 17)

    def test_partial_malformed_or_nonfinite_rows_do_not_invent_weather(self):
        data = self.forecast_payload()
        data["forecasts"][0]["casts"][0]["daytemp"] = "NaN"
        data["forecasts"][0]["casts"][2] = {"date": "bad"}
        result = AmapWeather(AmapConfig("key"), requester=lambda *_: data).outlook(None, NOW)
        self.assertEqual([day.date.day for day in result.data.days], [27, 29])
        text = result.data.summary(date(2026, 10, 28))
        self.assertIn("不在本次已返回", text)
        self.assertNotIn("2026-10-28：", text)

    def test_stale_and_invalid_publications_are_not_reported_as_current(self):
        for report in ("2026-10-23 11:00:00", "bad", "2026-10-27 11:00:00"):
            data = self.forecast_payload()
            data["forecasts"][0]["reporttime"] = report
            response = AmapWeather(AmapConfig("key"), requester=lambda *_: data).outlook(None, NOW)
            self.assertFalse(response.usable)
            self.assertIsNone(response.data)

    def test_no_forecast_coverage_or_provider_failure_keeps_source_optional(self):
        for data in ({"status": "1", "forecasts": []}, {"status": "0", "info": "unavailable"}):
            source = LiveAmapWeatherSource(AmapWeather(AmapConfig("key"), requester=lambda *_: data))
            self.assertIsNone(source(chat()))


if __name__ == "__main__":
    unittest.main()
