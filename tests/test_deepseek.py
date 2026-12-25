from __future__ import annotations

import json
import unittest
from datetime import datetime
from typing import Any, Mapping

from fairmeet.conversation import (
    ConversationContext,
    ConversationMessage,
    MemoryFact,
    ParticipantMemory,
)
from fairmeet.decision import AgentAction
from fairmeet.deepseek import (
    DEEPSEEK_BASE_URL,
    SYSTEM_PROMPT,
    DeepSeekBackendError,
    DeepSeekConfig,
    DeepSeekDecisionBackend,
)


def sample_context() -> ConversationContext:
    timestamp = datetime.fromisoformat("2026-08-27T18:00:00+08:00")
    return ConversationContext(
        conversation_id="real-qq-group-id",
        messages=(
            ConversationMessage("real-message-101", "real-user-123", "我从徐家汇坐地铁", timestamp),
            ConversationMessage("real-message-102", "real-user-456", "我从张江高科打车", timestamp),
            ConversationMessage("real-message-103", "real-user-123", "@FairMeet 开始规划", timestamp),
        ),
        reference_time=timestamp,
        trigger_message_id="real-message-103",
        source="qq_onebot",
    )


def model_decision(*, evidence: str = "m01", participant: str = "p01") -> dict[str, Any]:
    return {
        "action": "PLAN",
        "missing_fields": [],
        "constraints": {
            "group_constraints": {"budget_max": 120},
            "participants": [
                {
                    "participant_id": participant,
                    "origin": "徐家汇",
                    "travel": {
                        "primary_mode": "metro",
                        "fallback_mode": None,
                        "mode_policy": "fixed",
                        "evidence_message_ids": [evidence],
                    },
                    "needs": {"max_travel_minutes": 60},
                }
            ],
        },
        "hard_conflicts": [{"participant_id": participant, "message_id": evidence}],
    }


class RecordingTransport:
    def __init__(self, response: Mapping[str, Any]) -> None:
        self.response = response
        self.calls: list[tuple[str, Mapping[str, Any], Mapping[str, str], float]] = []

    def post_json(
        self,
        endpoint: str,
        payload: Mapping[str, Any],
        headers: Mapping[str, str],
        timeout_seconds: float,
    ) -> Mapping[str, Any]:
        self.calls.append((endpoint, payload, headers, timeout_seconds))
        return self.response


def responses_result(decision: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "status": "completed",
        "output": [
            {
                "type": "message",
                "content": [
                    {"type": "output_text", "text": json.dumps(decision, ensure_ascii=False)}
                ],
            }
        ],
        "usage": {"input_tokens": 100, "output_tokens": 40},
        "system_fingerprint": "fp-test",
    }


class DeepSeekDecisionBackendTests(unittest.TestCase):
    def test_prompt_stays_concise_and_keeps_history_agent_driven(self) -> None:
        self.assertLess(len(SYSTEM_PROMPT), 1200)
        self.assertIn("仍有历史时自行 READ_MORE", SYSTEM_PROMPT)
        self.assertIn("不要让用户因重启而复述", SYSTEM_PROMPT)
        self.assertIn("context_start_message_id", SYSTEM_PROMPT)

    def test_prompt_uses_a_brief_natural_qq_voice_without_weakening_facts(self) -> None:
        self.assertIn("二次元猫系群友", SYSTEM_PROMPT)
        self.assertIn("“喵”是常用口癖", SYSTEM_PROMPT)
        self.assertNotIn("一条通常最多一次", SYSTEM_PROMPT)
        self.assertIn("对所有人一视同仁", SYSTEM_PROMPT)
        self.assertIn("但真实请求要接着处理", SYSTEM_PROMPT)
        self.assertIn("规划、澄清和故障说明也可带", SYSTEM_PROMPT)
        self.assertIn("不得编造", SYSTEM_PROMPT)

    def test_config_is_dedicated_allowlisted_and_secret_free_in_repr(self) -> None:
        config = DeepSeekConfig.from_env(
            {
                "FAIRMEET_DEEPSEEK_API_KEY": "secret-key-value",
                "FAIRMEET_DEEPSEEK_MODEL": "deepseek-v4-flash",
            }
        )
        self.assertNotIn("secret-key-value", repr(config))
        with self.assertRaisesRegex(ValueError, "API_KEY"):
            DeepSeekConfig.from_env({})
        with self.assertRaisesRegex(ValueError, "unsupported DeepSeek decision model"):
            DeepSeekConfig("secret", "deepseek-chat")

    def test_flash_uses_json_object_and_restores_local_ids(self) -> None:
        payload = model_decision()
        payload["context_start_message_id"] = "m02"
        transport = RecordingTransport(responses_result(payload))
        backend = DeepSeekDecisionBackend(DeepSeekConfig("secret-key-value"), transport)

        decision = backend.predict(sample_context())

        self.assertEqual(decision.action, AgentAction.PLAN)
        self.assertEqual(decision.participants[0]["participant_id"], "real-user-123")
        self.assertEqual(
            decision.participants[0]["travel"]["evidence_message_ids"],
            ["real-message-101"],
        )
        self.assertEqual(decision.hard_conflicts[0]["message_id"], "real-message-101")
        self.assertEqual(decision.context_start_message_id, "real-message-102")
        endpoint, payload, headers, timeout = transport.calls[0]
        self.assertEqual(endpoint, DEEPSEEK_BASE_URL + "/responses")
        self.assertEqual(payload["text"]["format"], {"type": "json_object"})
        self.assertIn("Reference JSON Schema", payload["instructions"])
        self.assertEqual(payload["reasoning"], {"effort": "none"})
        visible = json.loads(payload["input"])
        serialized = json.dumps(visible, ensure_ascii=False)
        self.assertNotIn("real-qq-group-id", serialized)
        self.assertNotIn("real-user-123", serialized)
        self.assertNotIn("real-message-101", serialized)
        self.assertEqual(visible["messages"][0]["sender_id"], "p01")
        self.assertEqual(visible["trigger_message_id"], "m03")
        self.assertEqual(headers["Authorization"], "Bearer secret-key-value")
        self.assertEqual(timeout, 30.0)
        self.assertEqual(backend.last_audit.input_tokens, 100)
        self.assertEqual(backend.last_audit.endpoint, "/responses")
        self.assertNotIn("secret-key-value", repr(backend.last_audit))

    def test_delivered_bot_reply_is_model_visible_as_assistant_not_participant(self) -> None:
        timestamp = datetime.fromisoformat("2026-08-27T18:00:00+08:00")
        context = ConversationContext(
            "real-group",
            (
                ConversationMessage("user-1", "real-user", "第一个方案呢", timestamp),
                ConversationMessage(
                    "bot-1",
                    "real-bot",
                    "第一个方案是大学路。",
                    timestamp,
                    author_role="assistant",
                ),
                ConversationMessage("user-2", "real-user", "第二个呢", timestamp),
            ),
            timestamp,
            "user-2",
            "qq_onebot",
        )
        payload = model_decision()
        transport = RecordingTransport(responses_result(payload))
        backend = DeepSeekDecisionBackend(DeepSeekConfig("secret"), transport)

        backend.predict(context)

        visible = json.loads(transport.calls[0][1]["input"])
        self.assertEqual(visible["messages"][1]["role"], "assistant")
        self.assertEqual(visible["messages"][1]["sender_id"], "assistant")
        self.assertNotIn("real-bot", json.dumps(visible, ensure_ascii=False))

    def test_natural_chat_stays_unstructured_and_times_are_shanghai_local(self) -> None:
        timestamp = datetime.fromisoformat("2026-08-27T14:28:00+00:00")
        context = ConversationContext(
            conversation_id="real-group",
            messages=(
                ConversationMessage("real-1", "real-a", "我从徐家汇出发，坐地铁", timestamp),
                ConversationMessage("real-2", "real-b", "我从张江高科出发，坐地铁", timestamp),
                ConversationMessage(
                    "real-3",
                    "real-a",
                    "明晚六点半碰头吧，每位一百二左右，开始规划",
                    timestamp,
                ),
            ),
            reference_time=timestamp,
            trigger_message_id="real-3",
            source="qq_onebot",
        )
        transport = RecordingTransport(responses_result(model_decision()))
        backend = DeepSeekDecisionBackend(DeepSeekConfig("secret"), transport)

        backend.predict(context)

        payload = transport.calls[0][1]
        visible = json.loads(payload["input"])
        self.assertEqual(visible["timezone"], "Asia/Shanghai")
        self.assertEqual(visible["reference_time"], "2026-08-27T22:28:00+08:00")
        self.assertEqual(
            visible["messages"][2]["content"],
            "明晚六点半碰头吧，每位一百二左右，开始规划",
        )
        self.assertEqual(visible["messages"][2]["timestamp"], "2026-08-27T22:28:00+08:00")
        self.assertIn('"target_time"', payload["instructions"])
        self.assertIn('"budget_max"', payload["instructions"])
        self.assertIn("结合触发消息", payload["instructions"])
        self.assertIn("直接 @ 只是唤醒", payload["instructions"])
        self.assertIn("@全体、@别人", payload["instructions"])
        self.assertIn("非空的直接请求必须回复", payload["instructions"])
        self.assertIn("群聊总结", payload["instructions"])
        self.assertIn("实时信息不可用", payload["instructions"])

    def test_memories_are_pseudonymized_and_operations_restore_local_ids(self) -> None:
        base = sample_context()
        context = ConversationContext(
            base.conversation_id,
            base.messages,
            base.reference_time,
            base.trigger_message_id,
            base.source,
            planning_context_id="isolated-context",
            participant_memories=(
                ParticipantMemory(
                    "real-user-123",
                    (
                        MemoryFact(
                            "opaque-memory-id",
                            "location",
                            "徐家汇",
                            4,
                            base.reference_time,
                            "meal_context",
                        ),
                    ),
                ),
            ),
        )
        payload = model_decision()
        payload.update(
            response_text="已删除徐家汇这个历史地点。",
            memory_operations=[
                {
                    "operation": "DELETE",
                    "participant_id": "p01",
                    "memory_id": "opaque-memory-id",
                    "category": None,
                    "value": None,
                    "source": "explicit_management",
                    "evidence_message_ids": ["m03"],
                }
            ],
        )
        transport = RecordingTransport(responses_result(payload))
        backend = DeepSeekDecisionBackend(DeepSeekConfig("secret"), transport)

        decision = backend.predict(context)

        visible = json.loads(transport.calls[0][1]["input"])
        self.assertEqual(visible["participant_memories"][0]["participant_id"], "p01")
        self.assertEqual(visible["participant_memories"][0]["facts"][0]["value"], "徐家汇")
        self.assertNotIn("real-user-123", json.dumps(visible, ensure_ascii=False))
        self.assertEqual(decision.memory_operations[0]["participant_id"], "real-user-123")
        self.assertEqual(
            decision.memory_operations[0]["evidence_message_ids"],
            ["real-message-103"],
        )

    def test_short_pass_can_request_an_available_history_page(self) -> None:
        base = sample_context()
        context = ConversationContext(
            base.conversation_id,
            base.messages[-2:],
            base.reference_time,
            base.trigger_message_id,
            base.source,
            available_history=base.messages[:-2],
        )
        payload = model_decision()
        payload["action"] = "READ_MORE"
        payload["response_text"] = None
        payload["memory_operations"] = []
        transport = RecordingTransport(responses_result(payload))
        backend = DeepSeekDecisionBackend(DeepSeekConfig("secret"), transport)

        decision = backend.predict(context)

        visible = json.loads(transport.calls[0][1]["input"])
        self.assertEqual(decision.action, AgentAction.READ_MORE)
        self.assertEqual(
            visible["history_window"],
            {
                "visible_message_count": 2,
                "additional_history_available": 1,
                "history_page_size": 50,
                "additional_history_oldest_at": "2026-08-27T18:00:00+08:00",
                "additional_history_newest_at": "2026-08-27T18:00:00+08:00",
            },
        )
        self.assertEqual(len(visible["messages"]), 2)

    def test_pro_uses_chat_completions_with_explicit_thinking(self) -> None:
        response = {
            "choices": [{"message": {"content": json.dumps(model_decision())}}],
            "usage": {"prompt_tokens": 90, "completion_tokens": 30},
        }
        transport = RecordingTransport(response)
        backend = DeepSeekDecisionBackend(
            DeepSeekConfig("secret", "deepseek-v4-pro", "high"),
            transport,
        )

        backend.predict(sample_context())

        endpoint, payload, _, _ = transport.calls[0]
        self.assertEqual(endpoint, DEEPSEEK_BASE_URL + "/chat/completions")
        self.assertEqual(payload["response_format"], {"type": "json_object"})
        self.assertEqual(payload["thinking"], {"type": "enabled"})
        self.assertEqual(payload["reasoning_effort"], "high")
        self.assertIn("Reference JSON Schema", payload["messages"][0]["content"])
        self.assertEqual(backend.last_audit.output_tokens, 30)

    def test_unknown_ids_and_extra_fields_are_dropped(self) -> None:
        unknown_id = RecordingTransport(responses_result(model_decision(evidence="m99")))
        unknown_evidence_decision = DeepSeekDecisionBackend(
            DeepSeekConfig("secret"), unknown_id
        ).predict(sample_context())
        self.assertEqual(
            unknown_evidence_decision.participants[0]["travel"]["evidence_message_ids"],
            [],
        )

        bad = model_decision()
        bad["gold"] = {"should_never_be_accepted": True}
        bad["constraints"]["participants"][0]["commentary"] = "extra"
        unknown_field = RecordingTransport(responses_result(bad))
        cleaned = DeepSeekDecisionBackend(
            DeepSeekConfig("secret"), unknown_field
        ).predict(sample_context())
        self.assertEqual(cleaned.action, AgentAction.PLAN)
        self.assertNotIn("commentary", cleaned.participants[0])

    def test_markdown_wrappers_and_common_scalar_drift_are_normalized(self) -> None:
        payload = model_decision()
        payload["action"] = "plan"
        payload["constraints"]["group_constraints"]["budget_max"] = "120"
        payload["constraints"]["participants"][0]["travel"]["primary_mode"] = "METRO"
        payload["response_text"] = None
        payload["memory_operations"] = [{"operation": "BROKEN"}]
        wrapped = "Here is the JSON:\n```json\n" + json.dumps(payload) + "\n```"
        backend = DeepSeekDecisionBackend(
            DeepSeekConfig("secret"),
            RecordingTransport(
                {
                    "status": "completed",
                    "output": [
                        {
                            "type": "message",
                            "content": [{"type": "output_text", "text": wrapped}],
                        }
                    ],
                }
            ),
        )

        decision = backend.predict(sample_context())

        self.assertEqual(decision.action, AgentAction.PLAN)
        self.assertEqual(decision.group_constraints["budget_max"], 120.0)
        self.assertEqual(decision.participants[0]["travel"]["primary_mode"], "metro")
        self.assertEqual(decision.memory_operations, ())

    def test_empty_response_fails_without_secret(self) -> None:
        backend = DeepSeekDecisionBackend(
            DeepSeekConfig("never-print-this"),
            RecordingTransport({"status": "completed", "output": []}),
        )
        with self.assertRaises(DeepSeekBackendError) as caught:
            backend.predict(sample_context())
        self.assertNotIn("never-print-this", str(caught.exception))

    def test_valid_partial_response_is_salvaged_but_failed_or_empty_still_fails(self) -> None:
        incomplete = responses_result(model_decision())
        incomplete["status"] = "incomplete"
        recovered = DeepSeekDecisionBackend(
            DeepSeekConfig("secret"),
            RecordingTransport(incomplete),
        ).predict(sample_context())
        self.assertEqual(recovered.action, AgentAction.PLAN)

        truncated = {
            "choices": [
                {
                    "finish_reason": "length",
                    "message": {"content": json.dumps(model_decision())},
                }
            ]
        }
        recovered = DeepSeekDecisionBackend(
            DeepSeekConfig("secret", "deepseek-v4-pro"),
            RecordingTransport(truncated),
        ).predict(sample_context())
        self.assertEqual(recovered.action, AgentAction.PLAN)

        failed = responses_result(model_decision())
        failed["status"] = "failed"
        with self.assertRaisesRegex(DeepSeekBackendError, "did not complete"):
            DeepSeekDecisionBackend(
                DeepSeekConfig("secret"), RecordingTransport(failed)
            ).predict(sample_context())


if __name__ == "__main__":
    unittest.main()
