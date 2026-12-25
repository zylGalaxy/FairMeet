"""Run the NapCat + DeepSeek FairMeet shadow service."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from .amap import AmapConfig, AmapConfigurationError, AmapWeather
from .cache.l1_metro import MetroL1Cache
from .catalog import SEED_AREAS
from .conversation import ConversationContext
from .deepseek import DeepSeekConfig, DeepSeekDecisionBackend
from .extraction import FixtureChatExtractor
from .memory import MemoryConfig, SQLiteUserMemory
from .onebot_shadow import OneBotShadowApplication
from .onebot_sidecar import (
    ONEBOT_LOOPBACK_HOST,
    OneBotLocalLog,
    OneBotLocalLogConfig,
    OneBotSidecarConfig,
    OneBotV11Sidecar,
)
from .providers import GeoPoint
from .shadow import QQShadowRuntime, ShadowResult
from .weather import WeatherOutlook


SHANGHAI_CENTER = GeoPoint(31.2304, 121.4737)


class LiveAmapWeatherSource:
    def __init__(self, provider: AmapWeather) -> None:
        self.provider = provider

    def __call__(self, context: ConversationContext) -> WeatherOutlook | None:
        response = self.provider.outlook(SHANGHAI_CENTER, context.reference_time)
        if not response.usable or response.data is None:
            return None
        return response.data


def _draft_consumer(print_drafts: bool):
    def consume(result: ShadowResult) -> None:
        payload = {
            "status": result.status,
            "sent": result.sent,
            "run_id": result.run_id,
        }
        if result.missing_fields:
            # Field paths are operational metadata, not chat content. Expose
            # them by default so clarification loops can be diagnosed without
            # enabling sensitive draft output.
            payload["missing_fields"] = list(result.missing_fields)
        if print_drafts:
            payload["draft_reply"] = result.draft_reply
        print(json.dumps(payload, ensure_ascii=False), flush=True)

    return consume


def _failure_consumer() -> None:
    # Deliberately omit provider exceptions and raw model output: both may
    # contain request-specific data.  Operators still get a visible signal.
    print(json.dumps({"status": "failed", "sent": False}), flush=True)


def _delivery_consumer(kind: str, delivered: bool) -> None:
    print(
        json.dumps(
            {"status": f"{kind}_delivery", "delivered": delivered},
            ensure_ascii=False,
        ),
        flush=True,
    )


def build_service(
    snapshot: Path,
    *,
    print_drafts: bool = False,
    send_clarifications: bool = False,
    send_drafts: bool = False,
) -> tuple[OneBotV11Sidecar, OneBotShadowApplication]:
    deepseek_config = DeepSeekConfig.from_env()
    onebot_config = OneBotSidecarConfig.from_env()
    local_log = OneBotLocalLog(OneBotLocalLogConfig.from_env(), echo_audit=True)
    amap_config = AmapConfig.from_env()
    memory_config = MemoryConfig.from_env()
    decision_backend = DeepSeekDecisionBackend(deepseek_config)
    runtime = QQShadowRuntime(
        MetroL1Cache.from_file(snapshot),
        FixtureChatExtractor(),
        SEED_AREAS,
        decision_backend=decision_backend,
    )
    application = OneBotShadowApplication(
        runtime,
        LiveAmapWeatherSource(AmapWeather(amap_config)),
        on_draft=_draft_consumer(print_drafts),
        on_failure=_failure_consumer,
        send_clarifications=send_clarifications,
        send_drafts=send_drafts,
        memory=SQLiteUserMemory(memory_config),
        local_log=local_log,
    )
    return (
        OneBotV11Sidecar(
            onebot_config,
            application.on_context,
            on_delivery=_delivery_consumer,
            local_log=local_log,
        ),
        application,
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="NapCat OneBot v11 to DeepSeek FairMeet shadow service"
    )
    parser.add_argument(
        "--snapshot",
        type=Path,
        default=Path("data/l1/metro/metro_snapshot.json"),
    )
    parser.add_argument(
        "--print-drafts",
        action="store_true",
        help="Print potentially sensitive draft text to the local terminal",
    )
    parser.add_argument(
        "--check-config",
        action="store_true",
        help="Validate local configuration and snapshot without listening or calling providers",
    )
    parser.add_argument(
        "--send-clarifications",
        action="store_true",
        help="Send only deterministic missing-field prompts to the triggering allowlisted group",
    )
    parser.add_argument(
        "--send-drafts",
        action="store_true",
        help=(
            "Send planning drafts, chat/summary responses, and sanitized failure "
            "fallbacks to the triggering allowlisted group"
        ),
    )
    args = parser.parse_args()
    try:
        sidecar, application = build_service(
            args.snapshot,
            print_drafts=args.print_drafts,
            send_clarifications=args.send_clarifications,
            send_drafts=args.send_drafts,
        )
    except (OSError, ValueError, AmapConfigurationError):
        print(
            json.dumps(
                {"error": "configuration failed; check local environment and snapshot"},
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 2

    print(
        json.dumps(
            {
                "status": "configuration_ready" if args.check_config else "listening",
                "url": f"ws://{ONEBOT_LOOPBACK_HOST}:{sidecar.config.port}{sidecar.config.path}",
                "allowed_group_count": len(sidecar.config.allowed_group_ids),
                "model": application.runtime.decision_backend.config.model,
                "clarification_send_enabled": args.send_clarifications,
                "draft_send_enabled": args.send_drafts,
                "automatic_send_enabled": args.send_clarifications or args.send_drafts,
                "raw_retention": False,
                "normalized_message_retention": True,
                "onebot_log_directory": str(sidecar.local_log.config.directory),
                "history_import_path_count": len(
                    sidecar.local_log.config.history_paths
                ),
                "history_max_messages": sidecar.config.history_max_messages,
                "history_page_messages": sidecar.config.history_page_messages,
                "history_max_age_seconds": sidecar.config.history_max_age_seconds,
                "structured_memory_enabled": True,
                "memory_identity_storage": "hmac_sha256",
                "started_at": datetime.now(timezone.utc).isoformat(),
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    if args.check_config:
        return 0
    assert sidecar.local_log is not None
    sidecar.local_log.audit(
        "service_listening",
        url=f"ws://{ONEBOT_LOOPBACK_HOST}:{sidecar.config.port}{sidecar.config.path}",
        allowed_group_ids=sorted(sidecar.config.allowed_group_ids),
        history_import_path_count=len(sidecar.local_log.config.history_paths),
        history_max_messages=sidecar.config.history_max_messages,
        history_page_messages=sidecar.config.history_page_messages,
        history_max_age_seconds=sidecar.config.history_max_age_seconds,
    )
    try:
        asyncio.run(sidecar.run_forever())
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
