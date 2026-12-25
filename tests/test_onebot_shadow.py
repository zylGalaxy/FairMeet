from __future__ import annotations

import json
import unittest
import tempfile
from contextlib import redirect_stdout
from datetime import datetime
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from fairmeet.cache.l1_metro import MetroL1Cache
from fairmeet.catalog import SEED_AREAS
from fairmeet.conversation import ConversationContext, ConversationMessage
from fairmeet.decision import AgentAction, AgentDecision
from fairmeet.deepseek import DeepSeekBackendError
from fairmeet.models import Weather
from fairmeet.memory import MemoryConfig, SQLiteUserMemory
from fairmeet.onebot_shadow import OneBotShadowApplication
from fairmeet.onebot_shadow_cli import _draft_consumer, build_service, main as shadow_cli_main
from fairmeet.onebot_sidecar import OneBotLocalLog, OneBotLocalLogConfig
from fairmeet.shadow import QQShadowRuntime, ShadowResult, constraints_from_decision


ROOT = Path(__file__).parents[1]


def live_context() -> ConversationContext:
    timestamp = datetime.fromisoformat("2026-08-27T17:30:00+08:00")
    return ConversationContext(
        "987654321",
        (
            ConversationMessage("101", "member-a", "我从徐家汇出发", timestamp),
            ConversationMessage("102", "member-b", "我从张江高科出发", timestamp),
            ConversationMessage("103", "member-c", "我从五角场出发", timestamp),
            ConversationMessage("104", "member-a", "@FairMeet 开始规划", timestamp),
        ),
        timestamp,
        "104",
        "qq_onebot",
    )


def plan_decision(
    participant_rows=(
        ("member-a", "徐家汇", "101"),
        ("member-b", "张江高科", "102"),
        ("member-c", "五角场", "103"),
    ),
) -> AgentDecision:
    participants = tuple(
        {
            "participant_id": participant,
            "origin": origin,
            "travel": {
                "primary_mode": "metro",
                "fallback_mode": None,
                "mode_policy": "fixed",
                "evidence_message_ids": [message_id],
            },
            "needs": {"max_travel_minutes": 60},
        }
        for participant, origin, message_id in participant_rows
    )
    constraints = {
        "group_constraints": {
            "target_time": "2026-08-28T18:30:00+08:00",
            "budget_max": 120,
            "preferred_cuisines": ["hotpot"],
            "excluded_cuisines": [],
            "max_outdoor_walk_meters": 500,
        },
        "participants": list(participants),
    }
    return AgentDecision(
        AgentAction.PLAN,
        constraints=constraints,
        group_constraints=constraints["group_constraints"],
        participants=participants,
    )


class StaticBackend:
    def __init__(self, decision: AgentDecision | None = None, error: Exception | None = None) -> None:
        self.decision = decision
        self.error = error
        self.contexts = []

    def predict(self, context: ConversationContext) -> AgentDecision:
        self.contexts.append(context)
        if self.error is not None:
            raise self.error
        assert self.decision is not None
        return self.decision


class SequencedBackend:
    def __init__(self, decisions: list[AgentDecision]) -> None:
        self.decisions = list(decisions)
        self.contexts = []

    def predict(self, context: ConversationContext) -> AgentDecision:
        self.contexts.append(context)
        return self.decisions.pop(0)


class ExplodingExtractor:
    def extract(self, context: ConversationContext):
        raise AssertionError("fixture extractor must not run when a decision backend is configured")


class OneBotShadowApplicationTests(unittest.IsolatedAsyncioTestCase):
    def runtime(self, backend: StaticBackend) -> QQShadowRuntime:
        return QQShadowRuntime(
            MetroL1Cache.from_file(ROOT / "examples" / "qq_demo_metro.json"),
            ExplodingExtractor(),
            SEED_AREAS,
            decision_backend=backend,
        )

    async def test_decision_backend_produces_unsent_in_memory_draft(self) -> None:
        backend = StaticBackend(plan_decision())
        drafts = []
        app = OneBotShadowApplication(
            self.runtime(backend),
            lambda _: Weather("clear", 28, 0.1),
            on_draft=drafts.append,
        )

        await app.on_context(live_context())

        self.assertEqual(app.audit.processed_contexts, 1)
        self.assertEqual(app.audit.failed_contexts, 0)
        self.assertEqual(app.audit.last_status, "draft_ready")
        self.assertEqual(len(backend.contexts), 1)
        self.assertFalse(app.last_result.sent)
        self.assertIn("推荐商圈", app.last_result.draft_reply or "")
        self.assertEqual(app.last_constraints.budget_per_person, 120)
        self.assertEqual(drafts, [app.last_result])

    async def test_planning_result_is_written_with_group_identifier(self) -> None:
        backend = StaticBackend(plan_decision())
        with tempfile.TemporaryDirectory() as directory:
            local_log = OneBotLocalLog(OneBotLocalLogConfig(Path(directory)))
            app = OneBotShadowApplication(
                self.runtime(backend),
                lambda _: Weather("clear", 28, 0.1),
                local_log=local_log,
            )

            await app.on_context(live_context())
            rows = [
                json.loads(line)
                for line in local_log.path_for("audit").read_text(encoding="utf-8").splitlines()
            ]

        result = next(row for row in rows if row["event"] == "planning_result")
        self.assertEqual(result["group_id"], "987654321")
        self.assertEqual(result["status"], "draft_ready")

    async def test_model_can_manage_memory_without_keyword_routing_or_weather(self) -> None:
        timestamp = datetime.fromisoformat("2026-08-29T18:00:00+08:00")
        context = ConversationContext(
            "987654321",
            (
                ConversationMessage(
                    "memory-message",
                    "member-a",
                    "以后约饭可以优先考虑我从世纪大道出发",
                    timestamp,
                ),
            ),
            timestamp,
            "memory-message",
            "qq_onebot",
        )
        decision = AgentDecision(
            AgentAction.RESPOND,
            response_text="记住了，之后会把世纪大道作为你的常用出发地候选。",
            memory_operations=(
                {
                    "operation": "UPSERT",
                    "participant_id": "member-a",
                    "memory_id": None,
                    "category": "location",
                    "value": "世纪大道",
                    "source": "explicit_management",
                    "evidence_message_ids": ["memory-message"],
                },
            ),
        )
        backend = StaticBackend(decision)
        weather_calls = []
        with tempfile.TemporaryDirectory() as directory:
            memory = SQLiteUserMemory(
                MemoryConfig(Path(directory) / "memory.sqlite3", "application-memory-secret")
            )
            app = OneBotShadowApplication(
                self.runtime(backend),
                lambda _: weather_calls.append(True),
                send_drafts=True,
                memory=memory,
            )

            reply = await app.on_context(context)
            facts = memory.list_for_identity("qq_onebot", "member-a")

        self.assertEqual(reply.text, decision.response_text)
        self.assertEqual(reply.kind, "draft")
        self.assertEqual(app.audit.last_status, "memory_updated")
        self.assertEqual(app.audit.memory_changes, 1)
        self.assertEqual(facts[0].value, "世纪大道")
        self.assertEqual(weather_calls, [])
        self.assertEqual(backend.contexts[0].participant_memories[0].facts, ())

    async def test_model_can_expand_history_once_before_planning(self) -> None:
        base = live_context()
        context = ConversationContext(
            base.conversation_id,
            base.messages[-1:],
            base.reference_time,
            base.trigger_message_id,
            base.source,
            available_history=base.messages[:-1],
        )
        backend = SequencedBackend(
            [AgentDecision(AgentAction.READ_MORE), plan_decision()]
        )
        app = OneBotShadowApplication(
            self.runtime(backend),
            lambda _: Weather("clear", 28, 0.1),
        )

        await app.on_context(context)

        self.assertEqual(app.audit.expanded_history_reads, 1)
        self.assertEqual(len(backend.contexts), 2)
        self.assertEqual(len(backend.contexts[0].messages), 1)
        self.assertEqual(len(backend.contexts[1].messages), 4)
        self.assertEqual(app.last_result.status, "draft_ready")

    async def test_model_can_request_multiple_timestamped_history_pages(self) -> None:
        timestamp = datetime.fromisoformat("2026-08-27T17:30:00+08:00")
        history = tuple(
            ConversationMessage(
                f"history-{index:03d}",
                f"member-{index % 3}",
                f"历史消息 {index}",
                timestamp,
            )
            for index in range(120)
        )
        trigger = ConversationMessage(
            "trigger-121",
            "member-0",
            "请多读一些历史再总结",
            timestamp,
        )
        context = ConversationContext(
            "987654321",
            (trigger,),
            timestamp,
            trigger.message_id,
            "qq_onebot",
            available_history=history,
            history_page_size=50,
        )
        backend = SequencedBackend(
            [
                AgentDecision(AgentAction.READ_MORE),
                AgentDecision(AgentAction.READ_MORE),
                AgentDecision(AgentAction.RESPOND, response_text="已根据 100 条历史总结。"),
            ]
        )
        app = OneBotShadowApplication(
            self.runtime(backend),
            lambda _: Weather("clear", 28, 0.1),
            send_drafts=True,
        )

        reply = await app.on_context(context)

        self.assertEqual(reply.text, "已根据 100 条历史总结。")
        self.assertEqual(app.audit.expanded_history_reads, 2)
        self.assertEqual([len(item.messages) for item in backend.contexts], [1, 51, 101])
        self.assertEqual(
            [item.additional_history_count for item in backend.contexts],
            [120, 70, 20],
        )
        self.assertEqual(backend.contexts[1].messages[0].message_id, "history-070")
        self.assertEqual(backend.contexts[2].messages[0].message_id, "history-020")

    async def test_agent_can_start_and_persist_a_new_semantic_context_window(self) -> None:
        context = live_context()
        backend = SequencedBackend(
            [
                AgentDecision(
                    AgentAction.RESPOND,
                    response_text="切换话题",
                    context_start_message_id="103",
                ),
                AgentDecision(
                    AgentAction.RESPOND,
                    response_text="这是一个新的对话窗口。",
                ),
            ]
        )
        with tempfile.TemporaryDirectory() as directory:
            local_log = OneBotLocalLog(OneBotLocalLogConfig(Path(directory)))
            app = OneBotShadowApplication(
                self.runtime(backend),
                lambda _: Weather("clear", 28, 0.1),
                send_drafts=True,
                local_log=local_log,
            )

            reply = await app.on_context(context)
            boundary_rows = [
                json.loads(line)
                for line in local_log.path_for("boundaries")
                .read_text(encoding="utf-8")
                .splitlines()
            ]

        self.assertEqual(reply.text, "这是一个新的对话窗口。")
        self.assertEqual(app.audit.context_windows_started, 1)
        self.assertEqual([len(item.messages) for item in backend.contexts], [4, 2])
        self.assertEqual(backend.contexts[1].context_boundary_message_id, "103")
        self.assertEqual(boundary_rows[0]["message_id"], "103")

    async def test_casual_direct_mention_responds_without_planning_tools(self) -> None:
        backend = StaticBackend(
            AgentDecision(
                AgentAction.RESPOND,
                response_text="我在，真要开始规划时再告诉我参与者和这次安排。",
            )
        )
        weather_calls = []
        app = OneBotShadowApplication(
            self.runtime(backend),
            lambda context: weather_calls.append(context),
            send_drafts=True,
        )

        reply = await app.on_context(live_context())

        self.assertEqual(app.last_result.status, "responded")
        self.assertEqual(reply.text, "我在，真要开始规划时再告诉我参与者和这次安排。")
        self.assertEqual(weather_calls, [])

    async def test_summary_response_uses_bounded_context_without_planning_tools(self) -> None:
        backend = StaticBackend(
            AgentDecision(
                AgentAction.RESPOND,
                response_text="刚才主要在讨论烧烤；是否今晚出发还没有确定。",
            )
        )
        weather_calls = []
        app = OneBotShadowApplication(
            self.runtime(backend),
            lambda context: weather_calls.append(context),
            send_drafts=True,
        )

        reply = await app.on_context(live_context())

        self.assertEqual(app.last_result.status, "responded")
        self.assertIn("主要在讨论烧烤", reply.text)
        self.assertEqual(weather_calls, [])

    async def test_direct_mention_ignore_is_converted_to_chat_fallback(self) -> None:
        weather_calls = []
        app = OneBotShadowApplication(
            self.runtime(StaticBackend(AgentDecision(AgentAction.IGNORE))),
            lambda context: weather_calls.append(context),
            send_drafts=True,
        )

        reply = await app.on_context(live_context())

        self.assertEqual(app.last_result.status, "responded")
        self.assertEqual(
            reply.text,
            "收到了喵，还活着喵，但我是吃token的大肥猫，不知道回复啥喵",
        )
        self.assertEqual(weather_calls, [])

    async def test_two_person_model_decision_produces_draft(self) -> None:
        backend = StaticBackend(
            plan_decision(
                (
                    ("member-a", "徐家汇", "101"),
                    ("member-b", "张江高科", "102"),
                )
            )
        )
        app = OneBotShadowApplication(
            self.runtime(backend),
            lambda _: Weather("clear", 28, 0.1),
            send_clarifications=True,
            send_drafts=True,
        )

        reply = await app.on_context(live_context())

        self.assertEqual(app.audit.last_status, "draft_ready")
        self.assertFalse(app.last_result.sent)
        self.assertEqual(len(app.last_constraints.participants), 2)
        self.assertEqual(reply.kind, "draft")
        self.assertIn("推荐商圈", reply.text)

    async def test_ignore_and_clarification_never_plan_or_send(self) -> None:
        weather_calls = []

        def weather_source(context):
            weather_calls.append(context)
            return Weather("clear", 28, 0.1)

        ignore = StaticBackend(AgentDecision(AgentAction.IGNORE))
        ignored_app = OneBotShadowApplication(
            self.runtime(ignore),
            weather_source,
        )
        await ignored_app.on_context(live_context())
        self.assertEqual(ignored_app.last_result.status, "ignored")
        self.assertFalse(ignored_app.last_result.sent)

        clarification_decision = AgentDecision(
            AgentAction.ASK_CLARIFICATION,
            missing_fields=("group_constraints.budget_max",),
            constraints={"group_constraints": {}, "participants": []},
        )
        clarification_app = OneBotShadowApplication(
            self.runtime(StaticBackend(clarification_decision)),
            weather_source,
        )
        reply = await clarification_app.on_context(live_context())
        self.assertEqual(clarification_app.last_result.status, "needs_clarification")
        self.assertFalse(clarification_app.last_result.sent)
        self.assertIsNone(reply)
        self.assertEqual(weather_calls, [])

    async def test_opt_in_clarification_returns_only_fixed_trigger_bound_text(self) -> None:
        clarification_decision = AgentDecision(
            AgentAction.ASK_CLARIFICATION,
            missing_fields=("untrusted.model.field", "group_constraints.budget_max"),
            constraints={"group_constraints": {}, "participants": []},
        )
        app = OneBotShadowApplication(
            self.runtime(StaticBackend(clarification_decision)),
            lambda _: Weather("clear", 28, 0.1),
            send_clarifications=True,
        )

        reply = await app.on_context(live_context())

        self.assertEqual(reply.group_id, live_context().conversation_id)
        self.assertEqual(reply.trigger_message_id, live_context().trigger_message_id)
        self.assertNotIn("人均预算", reply.text)
        self.assertNotIn("聚餐日期和时间", reply.text)
        self.assertIn("至少两位参与者各自的出发地", reply.text)
        self.assertNotIn("本次聚餐的必要信息", reply.text)
        self.assertNotIn("untrusted.model.field", reply.text)
        self.assertFalse(app.last_result.sent)

    async def test_backend_failure_is_sanitized_to_count_only(self) -> None:
        failures = []
        app = OneBotShadowApplication(
            self.runtime(StaticBackend(error=RuntimeError("secret payload and raw chat"))),
            lambda _: Weather("clear", 28, 0.1),
            on_failure=lambda: failures.append("failed"),
        )
        await app.on_context(live_context())
        self.assertEqual(app.audit.failed_contexts, 1)
        self.assertEqual(app.audit.last_status, "failed")
        self.assertIsNone(app.last_result)
        self.assertNotIn("secret payload", repr(app.audit))
        self.assertEqual(failures, ["failed"])

    async def test_backend_or_tool_failure_returns_opt_in_fallback_reply(self) -> None:
        backend_failure = OneBotShadowApplication(
            self.runtime(StaticBackend(error=RuntimeError("secret backend payload"))),
            lambda _: Weather("clear", 28, 0.1),
            send_drafts=True,
        )
        backend_reply = await backend_failure.on_context(live_context())

        tool_failure = OneBotShadowApplication(
            self.runtime(StaticBackend(plan_decision())),
            lambda _: (_ for _ in ()).throw(RuntimeError("secret provider payload")),
            send_drafts=True,
        )
        tool_reply = await tool_failure.on_context(live_context())

        self.assertEqual(backend_reply.text, "收到消息了，但是ds挂了，哈！")
        self.assertEqual(tool_reply.kind, "draft")
        self.assertIn("推荐商圈", tool_reply.text)
        self.assertIn("近期天气预报暂不可用", tool_reply.text)
        self.assertNotIn("secret", tool_reply.text)
        self.assertEqual(backend_failure.audit.last_status, "failed")
        self.assertEqual(tool_failure.audit.last_status, "draft_ready")

    async def test_deepseek_failure_log_keeps_only_sanitized_reason(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            local_log = OneBotLocalLog(OneBotLocalLogConfig(Path(directory)))
            app = OneBotShadowApplication(
                self.runtime(
                    StaticBackend(
                        error=DeepSeekBackendError("DeepSeek response did not complete")
                    )
                ),
                lambda _: Weather("clear", 28, 0.1),
                send_drafts=True,
                local_log=local_log,
            )

            await app.on_context(live_context())
            rows = [
                json.loads(line)
                for line in local_log.path_for("audit").read_text(encoding="utf-8").splitlines()
            ]

        failure = next(row for row in rows if row["event"] == "planning_failed")
        self.assertEqual(failure["error_type"], "DeepSeekBackendError")
        self.assertEqual(failure["error_reason"], "DeepSeek response did not complete")

    def test_local_required_fields_and_hard_conflicts_override_plan(self) -> None:
        decision = plan_decision()
        constrained = AgentDecision(
            AgentAction.PLAN,
            constraints=decision.constraints,
            hard_conflicts=({"field": "budget"},),
            group_constraints=decision.group_constraints,
            participants=decision.participants,
        )
        parsed = constraints_from_decision(constrained)
        self.assertIn("hard_conflicts", parsed.missing_fields)

    def test_final_semantic_state_overrides_stale_model_missing_hints(self) -> None:
        complete = plan_decision()
        stale = AgentDecision(
            AgentAction.PLAN,
            missing_fields=(
                "group_constraints.target_time",
                "group_constraints.budget_max",
                "untrusted.model.field",
            ),
            constraints=complete.constraints,
            group_constraints=complete.group_constraints,
            participants=complete.participants,
        )

        parsed = constraints_from_decision(stale)

        self.assertEqual(parsed.missing_fields, ())
        self.assertEqual(parsed.budget_per_person, 120)
        self.assertEqual(parsed.meeting_at.isoformat(), "2026-08-28T18:30:00+08:00")

    def test_live_service_build_reads_separate_secrets_without_network(self) -> None:
        environment = {
            "FAIRMEET_DEEPSEEK_API_KEY": "deepseek-test-secret",
            "FAIRMEET_ONEBOT_ACCESS_TOKEN": "onebot-test-secret",
            "FAIRMEET_ONEBOT_ALLOWED_GROUP_IDS": "987654321",
            "FAIRMEET_ONEBOT_SELF_ID": "123456789",
            "AMAP_WEB_KEY": "amap-test-secret",
            "FAIRMEET_MEMORY_IDENTITY_SECRET": "memory-test-secret-value",
        }
        with patch.dict("os.environ", environment, clear=True):
            sidecar, application = build_service(
                ROOT / "examples" / "qq_demo_metro.json"
            )
        combined = repr(sidecar.config) + repr(application.runtime.decision_backend.config)
        self.assertNotIn("deepseek-test-secret", combined)
        self.assertNotIn("onebot-test-secret", combined)
        self.assertNotIn("987654321", combined)
        self.assertEqual(application.audit.processed_contexts, 0)
        self.assertFalse(application.send_drafts)

    def test_config_check_exits_without_listening_or_provider_calls(self) -> None:
        environment = {
            "FAIRMEET_DEEPSEEK_API_KEY": "deepseek-test-secret",
            "FAIRMEET_ONEBOT_ACCESS_TOKEN": "onebot-test-secret",
            "FAIRMEET_ONEBOT_ALLOWED_GROUP_IDS": "987654321",
            "FAIRMEET_ONEBOT_SELF_ID": "123456789",
            "AMAP_WEB_KEY": "amap-test-secret",
            "FAIRMEET_MEMORY_IDENTITY_SECRET": "memory-test-secret-value",
        }
        output = StringIO()
        arguments = [
            "fairmeet-onebot-shadow",
            "--snapshot",
            str(ROOT / "examples" / "qq_demo_metro.json"),
            "--check-config",
        ]
        with (
            patch.dict("os.environ", environment, clear=True),
            patch("sys.argv", arguments),
            redirect_stdout(output),
        ):
            exit_code = shadow_cli_main()
        payload = output.getvalue()
        self.assertEqual(exit_code, 0)
        self.assertIn('"status": "configuration_ready"', payload)
        self.assertIn('"clarification_send_enabled": false', payload)
        self.assertIn('"draft_send_enabled": false', payload)
        self.assertNotIn("deepseek-test-secret", payload)
        self.assertNotIn("onebot-test-secret", payload)
        self.assertNotIn("987654321", payload)

    def test_default_result_log_exposes_only_missing_field_names(self) -> None:
        output = StringIO()
        result = ShadowResult(
            "needs_clarification",
            "safe-run-id",
            "sensitive draft text",
            False,
            missing_fields=("group_constraints.target_time",),
        )
        with redirect_stdout(output):
            _draft_consumer(False)(result)
        payload = output.getvalue()
        self.assertIn("group_constraints.target_time", payload)
        self.assertNotIn("sensitive draft text", payload)


if __name__ == "__main__":
    unittest.main()
