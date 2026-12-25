from __future__ import annotations

import unittest
from datetime import datetime
from pathlib import Path

from fairmeet.cache.l1_metro import MetroL1Cache
from fairmeet.catalog import SEED_AREAS
from fairmeet.extraction import FixtureChatExtractor
from fairmeet.im import (
    InboundPolicy,
    InboundRejected,
    InboundTextMessage,
    QQOfficialAdapter,
    WeComOfficialAdapter,
    build_conversation_context,
)
from fairmeet.models import Weather
from fairmeet.shadow import QQShadowRuntime


ROOT = Path(__file__).parents[1]


class OfficialIMBoundaryTests(unittest.TestCase):
    def test_qq_group_dispatch_is_minimized_and_normalized(self) -> None:
        message = QQOfficialAdapter.from_dispatch(
            "GROUP_AT_MESSAGE_CREATE",
            {
                "id": "qq-message-1",
                "group_openid": "group-openid",
                "author": {"member_openid": "member-openid"},
                "content": "@FairMeet  帮我们看看去哪吃",
                "timestamp": "2026-08-24T12:00:00+08:00",
                "attachments": [{"url": "https://example.invalid/private"}],
            },
        )
        self.assertEqual(message.platform, "qq_official")
        self.assertEqual(message.conversation_id, "group-openid")
        self.assertEqual(message.sender_id, "member-openid")
        self.assertEqual(message.content, "帮我们看看去哪吃")
        self.assertTrue(message.triggered)
        self.assertFalse(hasattr(message, "raw"))

    def test_wecom_group_frame_is_minimized_and_normalized(self) -> None:
        message = WeComOfficialAdapter.from_frame(
            {
                "cmd": "aibot_msg_callback",
                "headers": {"req_id": "transport-only"},
                "body": {
                    "msgid": "wecom-message-1",
                    "msgtype": "text",
                    "chattype": "group",
                    "chatid": "wecom-group",
                    "from": {"userid": "wecom-user", "corpid": "tenant-secret"},
                    "text": {"content": "@FairMeet 帮我们看看去哪吃"},
                    "response_url": "https://example.invalid/sensitive",
                },
            },
            received_at=datetime.fromisoformat("2026-08-24T12:00:00+08:00"),
        )
        self.assertEqual(message.platform, "wecom_official")
        self.assertEqual(message.conversation_id, "wecom-group")
        self.assertEqual(message.sender_id, "wecom-user")
        self.assertNotIn("tenant-secret", repr(message))
        self.assertNotIn("response_url", repr(message))

    def test_policy_is_default_deny_and_rejects_direct_messages(self) -> None:
        message = QQOfficialAdapter.from_dispatch(
            "C2C_MESSAGE_CREATE",
            {
                "id": "private-message",
                "author": {"user_openid": "private-user"},
                "content": "帮我选餐厅",
                "timestamp": "2026-08-24T12:00:00+08:00",
            },
        )
        with self.assertRaisesRegex(InboundRejected, "not allowlisted"):
            build_conversation_context((message,), InboundPolicy(frozenset()))
        with self.assertRaisesRegex(InboundRejected, "direct messages are disabled"):
            build_conversation_context(
                (message,),
                InboundPolicy(frozenset({"private-user"})),
            )

    def test_policy_rejects_untriggered_oversized_and_duplicate_windows(self) -> None:
        timestamp = datetime.fromisoformat("2026-08-24T12:00:00+08:00")
        base = InboundTextMessage(
            "qq_official",
            "allowed-group",
            "member",
            "message-1",
            "普通聊天",
            timestamp,
            True,
            False,
        )
        policy = InboundPolicy(frozenset({"allowed-group"}), max_text_chars=8)
        with self.assertRaisesRegex(InboundRejected, "did not trigger"):
            build_conversation_context((base,), policy)
        oversized = InboundTextMessage(
            "qq_official",
            "allowed-group",
            "member",
            "message-2",
            "这是一条超过限制的群消息",
            timestamp,
            True,
            True,
        )
        with self.assertRaisesRegex(InboundRejected, "text limit"):
            build_conversation_context((oversized,), policy)
        triggered = InboundTextMessage(
            "qq_official",
            "allowed-group",
            "member",
            "message-1",
            "触发",
            timestamp,
            True,
            True,
        )
        with self.assertRaisesRegex(InboundRejected, "duplicate"):
            build_conversation_context((base, triggered), policy)

    def test_normalized_context_runs_existing_unsent_shadow_runtime(self) -> None:
        timestamp = datetime.fromisoformat("2026-08-20T10:00:00+08:00")
        contents = (
            ("m1", "小林", "我在虹桥火车站出发，最多55分钟", False),
            ("m2", "阿周", "我在张江高科出发，最多60分钟", False),
            ("m3", "小吴", "我在五角场出发，最多50分钟", False),
            ("m4", "小林", "2026-08-23 18:30，预算120，想吃火锅或者中餐", False),
            ("m5", "阿周", "不吃日料，室外走路最多500米", False),
            ("m6", "小吴", "帮我们看看去哪吃", True),
        )
        messages = tuple(
            InboundTextMessage(
                "qq_official",
                "allowed-group",
                sender,
                message_id,
                content,
                timestamp,
                True,
                triggered,
            )
            for message_id, sender, content, triggered in contents
        )
        context = build_conversation_context(
            messages,
            InboundPolicy(frozenset({"allowed-group"})),
        )
        runtime = QQShadowRuntime(
            MetroL1Cache.from_file(ROOT / "examples" / "qq_demo_metro.json"),
            FixtureChatExtractor(),
            SEED_AREAS,
        )
        result, constraints = runtime.process(
            context,
            Weather("clear", 30, 0.1),
            run_id="official-im-run",
        )
        self.assertEqual(result.status, "draft_ready")
        self.assertFalse(result.sent)
        self.assertIsNotNone(constraints)

    def test_non_text_and_unknown_events_are_rejected(self) -> None:
        with self.assertRaisesRegex(InboundRejected, "unsupported QQ"):
            QQOfficialAdapter.from_dispatch("MESSAGE_DELETE", {})
        with self.assertRaisesRegex(InboundRejected, "only WeCom text"):
            WeComOfficialAdapter.from_frame(
                {
                    "cmd": "aibot_msg_callback",
                    "body": {
                        "msgid": "file-message",
                        "msgtype": "file",
                        "chattype": "group",
                        "chatid": "group",
                        "from": {"userid": "member"},
                    },
                },
                received_at=datetime.fromisoformat("2026-08-24T12:00:00+08:00"),
            )


if __name__ == "__main__":
    unittest.main()
