from __future__ import annotations

import asyncio
import json
import os
import socket
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from fairmeet.im import (
    InboundPolicy,
    InboundRejected,
    InboundTextMessage,
    InboundWindowBuffer,
    OneBotV11Adapter,
)
from fairmeet.onebot_sidecar import (
    OneBotGroupReply,
    OneBotLocalLog,
    OneBotLocalLogConfig,
    OneBotSidecarConfig,
    OneBotV11Sidecar,
)


def onebot_event(
    message_id: int,
    segments: list[dict[str, Any]],
    *,
    group_id: int = 987654321,
    user_id: int = 234567890,
) -> dict[str, Any]:
    return {
        "time": 1787824800,
        "post_type": "message",
        "message_type": "group",
        "sub_type": "normal",
        "message_id": message_id,
        "user_id": user_id,
        "group_id": group_id,
        "message": segments,
        "raw_message": "must-not-cross-boundary",
        "sender": {"nickname": "raw-nickname", "card": "raw-card"},
        "self_id": 123456789,
    }


def free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


class OneBotAdapterTests(unittest.TestCase):
    def test_local_log_persists_normalized_message_and_audit_jsonl(self) -> None:
        reference = datetime.fromtimestamp(onebot_event(1, [])['time']).astimezone()
        with tempfile.TemporaryDirectory() as directory, patch.object(OneBotLocalLog, "_now", return_value=reference):
            local_log = OneBotLocalLog(OneBotLocalLogConfig(Path(directory)))
            message = OneBotV11Adapter.from_event(
                onebot_event(
                    2001,
                    [
                        {"type": "text", "data": {"text": "群聊正文"}},
                        {"type": "image", "data": {"file": "not-retained.jpg"}},
                    ],
                )
            )
            local_log.message(message)
            local_log.outbound(
                group_id=message.conversation_id,
                sender_id="123456789",
                local_message_id="fairmeet-draft-1",
                content="Bot 回复正文",
                kind="draft",
                trigger_message_id=message.message_id,
            )
            local_log.audit("message_accepted", group_id=message.conversation_id)

            restored_history = local_log.load_history(
                group_id=message.conversation_id,
                before=reference + timedelta(seconds=1),
                max_messages=10,
                max_age_seconds=31 * 86_400,
            )

            message_rows = [
                json.loads(line)
                for line in local_log.path_for("messages").read_text(encoding="utf-8").splitlines()
            ]
            audit_rows = [
                json.loads(line)
                for line in local_log.path_for("audit").read_text(encoding="utf-8").splitlines()
            ]

        self.assertEqual(message_rows[0]["direction"], "inbound")
        self.assertEqual(message_rows[0]["group_id"], "987654321")
        self.assertEqual(message_rows[0]["sender_id"], "234567890")
        self.assertEqual(message_rows[0]["message_id"], "2001")
        self.assertEqual(message_rows[0]["content"], "群聊正文")
        self.assertEqual(message_rows[1]["direction"], "outbound")
        self.assertEqual(message_rows[1]["content"], "Bot 回复正文")
        self.assertEqual(
            [item.author_role for item in restored_history],
            ["user", "assistant"],
        )
        self.assertNotIn("not-retained.jpg", json.dumps(message_rows, ensure_ascii=False))
        self.assertEqual(audit_rows[0]["event"], "message_accepted")

    def test_local_log_loads_same_group_history_from_json_and_txt(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            json_path = root / "import.json"
            txt_path = root / "import.txt"
            json_path.write_text(
                json.dumps(
                    {
                        "messages": [
                            {
                                "group_id": "987654321",
                                "sender_id": "member-a",
                                "message_id": "json-1",
                                "message_at": "2026-08-27T17:57:00+08:00",
                                "content": "JSON 历史",
                            },
                            {
                                "group_id": "other-group",
                                "sender_id": "member-x",
                                "message_id": "other-1",
                                "message_at": "2026-08-27T17:58:00+08:00",
                                "content": "其他群消息",
                            },
                        ]
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            txt_path.write_text(
                "2026-08-27T17:58:00+08:00\t987654321\tmember-b\ttxt-1\tTXT 历史\n",
                encoding="utf-8",
            )
            local_log = OneBotLocalLog(
                OneBotLocalLogConfig(root / "live", (json_path, txt_path))
            )

            history = local_log.load_history(
                group_id="987654321",
                before=datetime.fromisoformat("2026-08-27T18:00:00+08:00"),
                max_messages=10,
                max_age_seconds=3600,
            )

        self.assertEqual([item.message_id for item in history], ["json-1", "txt-1"])
        self.assertEqual([item.content for item in history], ["JSON 历史", "TXT 历史"])

    def test_new_sidecar_context_can_attach_history_from_previous_local_log(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            local_log = OneBotLocalLog(OneBotLocalLogConfig(Path(directory)))
            for message_id, content in ((70, "重启前消息一"), (71, "重启前消息二")):
                historical = OneBotV11Adapter.from_event(
                    onebot_event(
                        message_id,
                        [{"type": "text", "data": {"text": content}}],
                    )
                )
                local_log.message(historical)
                if message_id == 71:
                    local_log.context_boundary(
                        group_id=historical.conversation_id,
                        message_id=historical.message_id,
                        message_at=historical.timestamp,
                    )
            sidecar = OneBotV11Sidecar(
                OneBotSidecarConfig(
                    "sidecar-secret",
                    frozenset({"987654321"}),
                    "123456789",
                ),
                lambda _: None,
                local_log=local_log,
            )
            trigger = OneBotV11Adapter.from_event(
                onebot_event(
                    72,
                    [
                        {"type": "at", "data": {"qq": "123456789"}},
                        {"type": "text", "data": {"text": "读一下重启前的历史"}},
                    ],
                )
            )

            current = sidecar.buffer.accept(trigger)
            restored = sidecar._with_persistent_history(current, trigger)

        self.assertEqual(
            [item.message_id for item in restored.messages],
            ["71", "72"],
        )
        self.assertEqual(restored.additional_history_count, 0)
        self.assertEqual(restored.context_boundary_message_id, "71")

    def test_group_event_keeps_text_and_trigger_but_drops_raw_segments(self) -> None:
        message = OneBotV11Adapter.from_event(
            onebot_event(
                2002,
                [
                    {"type": "at", "data": {"qq": 123456789}},
                    {"type": "text", "data": {"text": " 帮我们选商圈"}},
                    {
                        "type": "image",
                        "data": {"url": "https://example.invalid/private-image", "file": "private.jpg"},
                    },
                ],
            )
        )
        self.assertEqual(message.platform, "qq_onebot")
        self.assertEqual(message.conversation_id, "987654321")
        self.assertEqual(message.sender_id, "234567890")
        self.assertEqual(message.message_id, "2002")
        self.assertEqual(message.content, "帮我们选商圈")
        self.assertTrue(message.triggered)
        self.assertEqual(message.timestamp, datetime.fromisoformat("2026-08-27T10:00:00+00:00"))
        self.assertNotIn("private-image", repr(message))
        self.assertNotIn("raw-nickname", repr(message))

    def test_at_all_and_other_mentions_are_context_not_bot_triggers(self) -> None:
        policy = InboundPolicy(frozenset({"987654321"}))
        buffer = InboundWindowBuffer(policy)
        at_all = OneBotV11Adapter.from_event(
            onebot_event(
                2003,
                [
                    {"type": "at", "data": {"qq": "all"}},
                    {"type": "text", "data": {"text": " 周末有人随便吃个饭吗"}},
                ],
            )
        )
        at_user = OneBotV11Adapter.from_event(
            onebot_event(
                2004,
                [
                    {"type": "at", "data": {"qq": "99887766"}},
                    {"type": "text", "data": {"text": " 你想吃火锅吗"}},
                ],
            )
        )

        self.assertFalse(at_all.triggered)
        self.assertEqual(at_all.content, "[mention:all] 周末有人随便吃个饭吗")
        self.assertFalse(at_user.triggered)
        self.assertEqual(at_user.content, "[mention:user] 你想吃火锅吗")
        self.assertIsNone(buffer.accept(at_all))
        self.assertIsNone(buffer.accept(at_user))

        direct = OneBotV11Adapter.from_event(
            onebot_event(
                2005,
                [
                    {"type": "at", "data": {"qq": "123456789"}},
                    {"type": "text", "data": {"text": " 帮我们看看刚才是不是在约饭"}},
                ],
            )
        )
        context = buffer.accept(direct)
        self.assertIsNotNone(context)
        self.assertEqual(context.trigger_message_id, "2005")
        self.assertEqual(
            [message.content for message in context.messages],
            [
                "[mention:all] 周末有人随便吃个饭吗",
                "[mention:user] 你想吃火锅吗",
                "帮我们看看刚才是不是在约饭",
            ],
        )

    def test_non_group_self_and_empty_events_are_rejected(self) -> None:
        private = onebot_event(1, [{"type": "text", "data": {"text": "hello"}}])
        private["message_type"] = "private"
        with self.assertRaisesRegex(InboundRejected, "unsupported OneBot"):
            OneBotV11Adapter.from_event(private)
        with self.assertRaisesRegex(InboundRejected, "self messages"):
            OneBotV11Adapter.from_event(
                onebot_event(
                    2,
                    [{"type": "text", "data": {"text": "echo"}}],
                    user_id=123456789,
                )
            )
        with self.assertRaisesRegex(InboundRejected, "text content is empty"):
            OneBotV11Adapter.from_event(
                onebot_event(3, [{"type": "image", "data": {"url": "https://example.invalid"}}])
            )
        with self.assertRaisesRegex(InboundRejected, "unexpected bot account"):
            OneBotV11Adapter.from_event(
                onebot_event(4, [{"type": "text", "data": {"text": "hello"}}]),
                expected_self_id="987650001",
            )

    def test_window_is_allowlisted_bounded_and_emits_only_on_trigger(self) -> None:
        policy = InboundPolicy(
            frozenset({"987654321"}),
            max_window_messages=2,
        )
        buffer = InboundWindowBuffer(policy)
        first = OneBotV11Adapter.from_event(
            onebot_event(1, [{"type": "text", "data": {"text": "普通消息一"}}])
        )
        second = OneBotV11Adapter.from_event(
            onebot_event(2, [{"type": "text", "data": {"text": "普通消息二"}}])
        )
        trigger = OneBotV11Adapter.from_event(
            onebot_event(
                3,
                [
                    {"type": "at", "data": {"qq": "123456789"}},
                    {"type": "text", "data": {"text": "开始规划"}},
                ],
            )
        )
        self.assertIsNone(buffer.accept(first))
        self.assertIsNone(buffer.accept(second))
        context = buffer.accept(trigger)
        self.assertEqual([message.message_id for message in context.messages], ["2", "3"])
        self.assertEqual(context.trigger_message_id, "3")
        with self.assertRaisesRegex(InboundRejected, "duplicate"):
            buffer.accept(trigger)
        with self.assertRaisesRegex(InboundRejected, "not allowlisted"):
            buffer.accept(
                OneBotV11Adapter.from_event(
                    onebot_event(
                        4,
                        [{"type": "text", "data": {"text": "other"}}],
                        group_id=111111111,
                    )
                )
            )

    def test_each_trigger_keeps_the_rolling_multi_turn_context(self) -> None:
        policy = InboundPolicy(
            frozenset({"987654321"}),
            max_window_messages=4,
            max_window_age_seconds=60,
        )
        buffer = InboundWindowBuffer(policy)
        first_detail = OneBotV11Adapter.from_event(
            onebot_event(41, [{"type": "text", "data": {"text": "上一次从徐家汇"}}])
        )
        first_trigger = OneBotV11Adapter.from_event(
            onebot_event(
                42,
                [
                    {"type": "at", "data": {"qq": "123456789"}},
                    {"type": "text", "data": {"text": "帮我处理这次约饭"}},
                ],
            )
        )
        buffer.accept(first_detail)
        first = buffer.accept(first_trigger)
        self.assertEqual([message.message_id for message in first.messages], ["41", "42"])

        second_detail = OneBotV11Adapter.from_event(
            onebot_event(43, [{"type": "text", "data": {"text": "这一次从张江高科"}}])
        )
        second_trigger = OneBotV11Adapter.from_event(
            onebot_event(
                44,
                [
                    {"type": "at", "data": {"qq": "123456789"}},
                    {"type": "text", "data": {"text": "根据刚才聊天规划"}},
                ],
            )
        )
        buffer.accept(second_detail)
        second = buffer.accept(second_trigger)
        self.assertEqual(
            [message.message_id for message in second.messages],
            ["41", "42", "43", "44"],
        )
        self.assertNotEqual(first.planning_context_id, second.planning_context_id)
        with self.assertRaisesRegex(InboundRejected, "duplicate"):
            buffer.accept(first_trigger)

    def test_confirmed_assistant_reply_is_retained_for_the_next_turn(self) -> None:
        policy = InboundPolicy(frozenset({"987654321"}), max_window_messages=6)
        buffer = InboundWindowBuffer(policy)
        trigger = OneBotV11Adapter.from_event(
            onebot_event(
                80,
                [
                    {"type": "at", "data": {"qq": "123456789"}},
                    {"type": "text", "data": {"text": "第一个方案是什么"}},
                ],
            )
        )
        buffer.accept(trigger)
        buffer.observe(
            InboundTextMessage(
                "qq_onebot",
                "987654321",
                "123456789",
                "fairmeet-draft-80",
                "第一个方案是大学路。",
                trigger.timestamp + timedelta(seconds=1),
                True,
                False,
                "assistant",
            )
        )
        followup_payload = onebot_event(
            81,
            [
                {"type": "at", "data": {"qq": "123456789"}},
                {"type": "text", "data": {"text": "第二个呢"}},
            ],
        )
        followup_payload["time"] += 2

        context = buffer.accept(OneBotV11Adapter.from_event(followup_payload))

        self.assertEqual(
            [item.author_role for item in context.messages],
            ["user", "assistant", "user"],
        )
        self.assertEqual(context.messages[1].content, "第一个方案是大学路。")

    def test_stale_pretrigger_messages_are_pruned_by_age(self) -> None:
        policy = InboundPolicy(
            frozenset({"987654321"}),
            max_window_messages=4,
            max_window_age_seconds=60,
        )
        buffer = InboundWindowBuffer(policy)
        old_payload = onebot_event(
            45,
            [{"type": "text", "data": {"text": "很久以前的另一顿饭"}}],
        )
        trigger_payload = onebot_event(
            46,
            [
                {"type": "at", "data": {"qq": "123456789"}},
                {"type": "text", "data": {"text": "看看这次"}},
            ],
        )
        trigger_payload["time"] = old_payload["time"] + 61
        buffer.accept(OneBotV11Adapter.from_event(old_payload))
        context = buffer.accept(OneBotV11Adapter.from_event(trigger_payload))
        self.assertEqual([message.message_id for message in context.messages], ["46"])

    def test_short_preview_can_expand_to_the_isolated_long_window(self) -> None:
        policy = InboundPolicy(
            frozenset({"987654321"}),
            max_window_messages=6,
            preview_messages=2,
            max_window_age_seconds=60,
        )
        buffer = InboundWindowBuffer(policy)
        for message_id in range(51, 56):
            self.assertIsNone(
                buffer.accept(
                    OneBotV11Adapter.from_event(
                        onebot_event(
                            message_id,
                            [{"type": "text", "data": {"text": f"上下文{message_id}"}}],
                        )
                    )
                )
            )
        trigger = OneBotV11Adapter.from_event(
            onebot_event(
                56,
                [
                    {"type": "at", "data": {"qq": "123456789"}},
                    {"type": "text", "data": {"text": "根据前面的讨论帮我们规划"}},
                ],
            )
        )
        preview = buffer.accept(trigger)
        self.assertEqual([message.message_id for message in preview.messages], ["55", "56"])
        self.assertEqual(preview.additional_history_count, 4)

        expanded = preview.with_available_history()
        self.assertEqual(
            [message.message_id for message in expanded.messages],
            ["51", "52", "53", "54", "55", "56"],
        )
        self.assertEqual(expanded.additional_history_count, 0)
        self.assertEqual(expanded.planning_context_id, preview.planning_context_id)

    def test_config_requires_token_group_and_hides_both(self) -> None:
        config = OneBotSidecarConfig.from_env(
            {
                "FAIRMEET_ONEBOT_ACCESS_TOKEN": "sidecar-secret",
                "FAIRMEET_ONEBOT_ALLOWED_GROUP_IDS": "987654321",
                "FAIRMEET_ONEBOT_SELF_ID": "123456789",
                "FAIRMEET_ONEBOT_HISTORY_MAX_MESSAGES": "700",
                "FAIRMEET_ONEBOT_HISTORY_PAGE_MESSAGES": "75",
                "FAIRMEET_ONEBOT_HISTORY_MAX_AGE_SECONDS": "604800",
            }
        )
        log_config = OneBotLocalLogConfig.from_env(
            {
                "FAIRMEET_ONEBOT_LOG_DIR": "runs/test-live",
                "FAIRMEET_ONEBOT_HISTORY_PATHS": (
                    f"history-a.json{os.pathsep}history-b.txt"
                ),
            }
        )
        self.assertEqual(config.history_max_messages, 700)
        self.assertEqual(config.history_page_messages, 75)
        self.assertEqual(config.history_max_age_seconds, 604800)
        self.assertEqual(config.max_window_age_seconds, 604_800)
        self.assertEqual(
            log_config.history_paths,
            (Path("history-a.json"), Path("history-b.txt")),
        )
        self.assertNotIn("sidecar-secret", repr(config))
        self.assertNotIn("987654321", repr(config))
        self.assertNotIn("123456789", repr(config))
        with self.assertRaisesRegex(ValueError, "ACCESS_TOKEN"):
            OneBotSidecarConfig.from_env(
                {
                    "FAIRMEET_ONEBOT_ALLOWED_GROUP_IDS": "987654321",
                    "FAIRMEET_ONEBOT_SELF_ID": "123456789",
                }
            )
        with self.assertRaisesRegex(ValueError, "allowed OneBot group"):
            OneBotSidecarConfig.from_env(
                {
                    "FAIRMEET_ONEBOT_ACCESS_TOKEN": "secret",
                    "FAIRMEET_ONEBOT_SELF_ID": "123456789",
                }
            )
        with self.assertRaisesRegex(ValueError, "SELF_ID"):
            OneBotSidecarConfig.from_env(
                {
                    "FAIRMEET_ONEBOT_ACCESS_TOKEN": "secret",
                    "FAIRMEET_ONEBOT_ALLOWED_GROUP_IDS": "987654321",
                }
            )


class OneBotWebSocketTests(unittest.IsolatedAsyncioTestCase):
    async def test_housekeeping_meta_events_are_silent_not_rejected(self) -> None:
        port = free_loopback_port()
        with tempfile.TemporaryDirectory() as directory:
            local_log = OneBotLocalLog(OneBotLocalLogConfig(Path(directory)))
            sidecar = OneBotV11Sidecar(
                OneBotSidecarConfig(
                    "sidecar-secret",
                    frozenset({"987654321"}),
                    "123456789",
                    port=port,
                ),
                lambda _: None,
                local_log=local_log,
            )
            uri = f"ws://127.0.0.1:{port}/onebot/v11/ws"
            async with sidecar.server():
                async with connect(
                    uri,
                    additional_headers={"Authorization": "Bearer sidecar-secret"},
                    compression=None,
                    proxy=None,
                ) as websocket:
                    await websocket.send(
                        json.dumps(
                            {
                                "post_type": "meta_event",
                                "meta_event_type": "lifecycle",
                                "sub_type": "connect",
                                "self_id": 123456789,
                            }
                        )
                    )
                    await websocket.send(
                        json.dumps(
                            {
                                "post_type": "meta_event",
                                "meta_event_type": "heartbeat",
                                "status": {"online": True, "good": True},
                                "interval": 30000,
                                "self_id": 123456789,
                            }
                        )
                    )
                    await asyncio.sleep(0.05)
            rows = [
                json.loads(line)
                for line in local_log.path_for("audit").read_text(encoding="utf-8").splitlines()
            ]

        self.assertEqual(sidecar.audit.ignored_housekeeping_events, 2)
        self.assertEqual(sidecar.audit.rejected_events, 0)
        self.assertNotIn("event_rejected", [row["event"] for row in rows])

    async def test_sidecar_writes_connection_message_and_context_events(self) -> None:
        port = free_loopback_port()
        received = asyncio.Event()

        async def on_context(context) -> None:
            received.set()

        with tempfile.TemporaryDirectory() as directory:
            local_log = OneBotLocalLog(OneBotLocalLogConfig(Path(directory)))
            sidecar = OneBotV11Sidecar(
                OneBotSidecarConfig(
                    "sidecar-secret",
                    frozenset({"987654321"}),
                    "123456789",
                    port=port,
                ),
                on_context,
                local_log=local_log,
            )
            uri = f"ws://127.0.0.1:{port}/onebot/v11/ws"
            async with sidecar.server():
                async with connect(
                    uri,
                    additional_headers={"Authorization": "Bearer sidecar-secret"},
                    compression=None,
                    proxy=None,
                ) as websocket:
                    await websocket.send(
                        json.dumps(onebot_event(61, [{"type": "text", "data": {"text": "前文"}}]))
                    )
                    await websocket.send(
                        json.dumps(
                            onebot_event(
                                62,
                                [
                                    {"type": "at", "data": {"qq": 123456789}},
                                    {"type": "text", "data": {"text": "开始规划"}},
                                ],
                            )
                        )
                    )
                    await asyncio.wait_for(received.wait(), timeout=1)
            rows = [
                json.loads(line)
                for line in local_log.path_for("messages").read_text(encoding="utf-8").splitlines()
            ]
            events = [
                json.loads(line)["event"]
                for line in local_log.path_for("audit").read_text(encoding="utf-8").splitlines()
            ]

        self.assertEqual([row["content"] for row in rows], ["前文", "开始规划"])
        self.assertEqual([row["triggered"] for row in rows], [False, True])
        self.assertIn("connection_authenticated", events)
        self.assertIn("message_accepted", events)
        self.assertIn("context_emitted", events)
        self.assertNotIn("sidecar-secret", json.dumps(rows, ensure_ascii=False))

    async def test_authenticated_reverse_websocket_is_inbound_only(self) -> None:
        port = free_loopback_port()
        contexts = []
        received = asyncio.Event()

        async def on_context(context) -> None:
            contexts.append(context)
            received.set()

        sidecar = OneBotV11Sidecar(
            OneBotSidecarConfig(
                "sidecar-secret",
                frozenset({"987654321"}),
                "123456789",
                port=port,
            ),
            on_context,
        )
        uri = f"ws://127.0.0.1:{port}/onebot/v11/ws"
        async with sidecar.server():
            with self.assertRaises(InvalidStatus):
                async with connect(uri, proxy=None):
                    pass
            async with connect(
                uri,
                additional_headers={"Authorization": "Bearer sidecar-secret"},
                compression=None,
                proxy=None,
            ) as websocket:
                await websocket.send(
                    json.dumps(
                        onebot_event(
                            10,
                            [{"type": "text", "data": {"text": "我从徐家汇出发"}}],
                        )
                    )
                )
                await websocket.send(
                    json.dumps(
                        onebot_event(
                            11,
                            [
                                {"type": "at", "data": {"qq": 123456789}},
                                {"type": "text", "data": {"text": "开始规划"}},
                            ],
                        )
                    )
                )
                await asyncio.wait_for(received.wait(), timeout=1)
                # The default callback returns no approved clarification.
                with self.assertRaises(asyncio.TimeoutError):
                    await asyncio.wait_for(websocket.recv(), timeout=0.05)

        self.assertEqual(len(contexts), 1)
        self.assertEqual(len(contexts[0].messages), 2)
        self.assertEqual(sidecar.audit.authenticated_connections, 1)
        self.assertEqual(sidecar.audit.rejected_connections, 1)
        self.assertEqual(sidecar.audit.accepted_messages, 2)
        self.assertEqual(sidecar.audit.contexts_emitted, 1)
        self.assertEqual(sidecar.audit.clarification_attempts, 0)

    async def test_opt_in_clarification_is_trigger_bound_and_acknowledged(self) -> None:
        port = free_loopback_port()
        deliveries = []

        async def on_context(context):
            return OneBotGroupReply(
                context.conversation_id,
                context.trigger_message_id,
                "还需要补充：聚餐日期和时间。补充后请再次 @我并说“开始规划”。",
            )

        sidecar = OneBotV11Sidecar(
            OneBotSidecarConfig(
                "sidecar-secret",
                frozenset({"987654321"}),
                "123456789",
                port=port,
            ),
            on_context,
            on_delivery=lambda kind, delivered: deliveries.append((kind, delivered)),
        )
        uri = f"ws://127.0.0.1:{port}/onebot/v11/ws"
        async with sidecar.server():
            async with connect(
                uri,
                additional_headers={"Authorization": "Bearer sidecar-secret"},
                compression=None,
                proxy=None,
            ) as websocket:
                await websocket.send(
                    json.dumps(
                        onebot_event(
                            21,
                            [
                                {"type": "at", "data": {"qq": 123456789}},
                                {"type": "text", "data": {"text": "开始规划"}},
                            ],
                        )
                    )
                )
                action = json.loads(await asyncio.wait_for(websocket.recv(), timeout=1))
                self.assertEqual(action["action"], "send_group_msg")
                self.assertEqual(action["params"]["group_id"], "987654321")
                self.assertEqual(action["params"]["message"][0]["type"], "text")
                self.assertNotIn("123456789", action["params"]["message"][0]["data"]["text"])
                await websocket.send(
                    json.dumps(
                        {
                            "status": "ok",
                            "retcode": 0,
                            "data": {"message_id": 9001},
                            "echo": action["echo"],
                        }
                    )
                )
                for _ in range(20):
                    if deliveries:
                        break
                    await asyncio.sleep(0.01)

        self.assertEqual(deliveries, [("clarification", True)])
        self.assertEqual(sidecar.audit.clarification_attempts, 1)
        self.assertEqual(sidecar.audit.clarification_confirmed, 1)
        self.assertEqual(sidecar.audit.clarification_failed, 0)

    async def test_draft_reply_is_sent_and_acknowledged(self) -> None:
        port = free_loopback_port()
        deliveries = []

        async def on_context(context):
            return OneBotGroupReply(
                context.conversation_id,
                context.trigger_message_id,
                "推荐商圈：南京东路、人民广场。",
                "draft",
            )

        sidecar = OneBotV11Sidecar(
            OneBotSidecarConfig(
                "sidecar-secret",
                frozenset({"987654321"}),
                "123456789",
                port=port,
            ),
            on_context,
            on_delivery=lambda kind, delivered: deliveries.append((kind, delivered)),
        )
        uri = f"ws://127.0.0.1:{port}/onebot/v11/ws"
        async with sidecar.server():
            async with connect(
                uri,
                additional_headers={"Authorization": "Bearer sidecar-secret"},
                compression=None,
                proxy=None,
            ) as websocket:
                await websocket.send(
                    json.dumps(
                        onebot_event(
                            31,
                            [
                                {"type": "at", "data": {"qq": 123456789}},
                                {"type": "text", "data": {"text": "开始规划"}},
                            ],
                        )
                    )
                )
                action = json.loads(await asyncio.wait_for(websocket.recv(), timeout=1))
                self.assertEqual(action["action"], "send_group_msg")
                self.assertEqual(action["params"]["message"][0]["data"]["text"], "推荐商圈：南京东路、人民广场。")
                await websocket.send(
                    json.dumps(
                        {
                            "status": "ok",
                            "retcode": 0,
                            "data": {"message_id": 9002},
                            "echo": action["echo"],
                        }
                    )
                )
                for _ in range(20):
                    if deliveries:
                        break
                    await asyncio.sleep(0.01)

        self.assertEqual(deliveries, [("draft", True)])
        self.assertEqual(sidecar.audit.draft_attempts, 1)
        self.assertEqual(sidecar.audit.draft_confirmed, 1)
        self.assertEqual(sidecar.audit.draft_failed, 0)


if __name__ == "__main__":
    unittest.main()
