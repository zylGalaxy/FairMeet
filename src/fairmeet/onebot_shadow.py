"""Connect inbound OneBot contexts to the unsent FairMeet shadow runtime."""

from __future__ import annotations

import asyncio
import inspect
from dataclasses import dataclass, replace
from typing import Awaitable, Callable

from .conversation import ConversationContext
from .decision import AgentAction, AgentDecision
from .deepseek import DeepSeekBackendError
from .extraction import ExtractedConstraints
from .memory import SQLiteUserMemory
from .models import Weather
from .onebot_sidecar import OneBotGroupReply, OneBotLocalLog
from .shadow import QQShadowRuntime, ShadowResult
from .weather import WeatherOutlook


WeatherSource = Callable[[ConversationContext], Weather | WeatherOutlook | None]
DraftConsumer = Callable[[ShadowResult], Awaitable[None] | None]
FailureConsumer = Callable[[], Awaitable[None] | None]


_UNRESOLVED_DIRECT_MENTION_REPLY = (
    "收到了喵，还活着喵，但我是吃token的大肥猫，不知道回复啥喵"
)
_PROCESSING_FAILURE_REPLY = (
    "收到消息了，但是ds挂了，哈！"
)


@dataclass(slots=True)
class OneBotShadowAudit:
    processed_contexts: int = 0
    failed_contexts: int = 0
    last_status: str | None = None
    memory_operations_attempted: int = 0
    memory_changes: int = 0
    expanded_history_reads: int = 0
    context_windows_started: int = 0


class OneBotShadowApplication:
    """Generate in-memory drafts and optional fixed clarification replies."""

    def __init__(
        self,
        runtime: QQShadowRuntime,
        weather_source: WeatherSource,
        *,
        on_draft: DraftConsumer | None = None,
        on_failure: FailureConsumer | None = None,
        send_clarifications: bool = False,
        send_drafts: bool = False,
        memory: SQLiteUserMemory | None = None,
        local_log: OneBotLocalLog | None = None,
    ) -> None:
        if runtime.decision_backend is None:
            raise ValueError("OneBot shadow application requires a decision backend")
        self.runtime = runtime
        self.weather_source = weather_source
        self.on_draft = on_draft
        self.on_failure = on_failure
        self.send_clarifications = send_clarifications
        self.send_drafts = send_drafts
        self.memory = memory
        self.local_log = local_log
        self.audit = OneBotShadowAudit()
        self.last_result: ShadowResult | None = None
        self.last_constraints: ExtractedConstraints | None = None

    async def on_context(self, context: ConversationContext) -> OneBotGroupReply | None:
        try:
            result, constraints = await asyncio.to_thread(self._process, context)
        except Exception as exc:
            # The transport keeps running, while secret-bearing provider errors
            # and raw model payloads remain outside audit/log state.
            self.audit.failed_contexts += 1
            self.audit.last_status = "failed"
            if self.local_log is not None:
                error_reason = (
                    str(exc)
                    if isinstance(exc, DeepSeekBackendError)
                    else "tool_or_planning_failure"
                )
                self.local_log.audit(
                    "planning_failed",
                    group_id=context.conversation_id,
                    trigger_message_id=context.trigger_message_id,
                    error_type=type(exc).__name__,
                    error_reason=error_reason,
                )
            if self.on_failure is not None:
                consumed = self.on_failure()
                if inspect.isawaitable(consumed):
                    await consumed
            if self.send_drafts and context.trigger_message_id is not None:
                return OneBotGroupReply(
                    context.conversation_id,
                    context.trigger_message_id,
                    _PROCESSING_FAILURE_REPLY,
                    "draft",
                )
            return None
        self.last_result = result
        self.last_constraints = constraints
        self.audit.processed_contexts += 1
        self.audit.last_status = result.status
        if self.local_log is not None:
            self.local_log.audit(
                "planning_result",
                group_id=context.conversation_id,
                trigger_message_id=context.trigger_message_id,
                run_id=result.run_id,
                status=result.status,
                missing_fields=list(result.missing_fields),
                reply_available=result.draft_reply is not None,
            )
        if self.on_draft is not None:
            consumed = self.on_draft(result)
            if inspect.isawaitable(consumed):
                await consumed
        if (
            self.send_clarifications
            and result.status == "needs_clarification"
            and context.trigger_message_id is not None
        ):
            return OneBotGroupReply(
                context.conversation_id,
                context.trigger_message_id,
                result.clarification_reply or _clarification_text(result.missing_fields),
            )
        if (
            self.send_drafts
            and result.status
            in {
                "draft_ready",
                "no_candidate",
                "needs_live_routing",
                "memory_updated",
                "responded",
            }
            and result.draft_reply is not None
            and context.trigger_message_id is not None
        ):
            return OneBotGroupReply(
                context.conversation_id,
                context.trigger_message_id,
                result.draft_reply,
                "draft",
            )
        return None

    def _process(
        self,
        context: ConversationContext,
    ) -> tuple[ShadowResult, ExtractedConstraints | None]:
        active_context = context
        visible_context = (
            self.memory.enrich(active_context)
            if self.memory is not None
            else active_context
        )
        assert self.runtime.decision_backend is not None
        decision = self.runtime.decision_backend.predict(visible_context)
        boundary_applied = False
        while True:
            if decision.action == AgentAction.READ_MORE:
                expanded_context = active_context.with_available_history()
                if expanded_context is active_context:
                    decision = AgentDecision(
                        AgentAction.RESPOND,
                        response_text="没有更多历史消息了喵。",
                    )
                    break
                active_context = expanded_context
                visible_context = (
                    self.memory.enrich(expanded_context)
                    if self.memory is not None
                    else expanded_context
                )
                self.audit.expanded_history_reads += 1
                decision = self.runtime.decision_backend.predict(visible_context)
                continue
            boundary_id = decision.context_start_message_id
            if boundary_id is not None and not boundary_applied:
                boundary_message = next(
                    (
                        item
                        for item in active_context.messages
                        if item.message_id == boundary_id
                    ),
                    None,
                )
                if boundary_message is not None:
                    active_context = active_context.starting_at(boundary_id)
                    visible_context = (
                        self.memory.enrich(active_context)
                        if self.memory is not None
                        else active_context
                    )
                    boundary_applied = True
                    self.audit.context_windows_started += 1
                    if self.local_log is not None:
                        self.local_log.context_boundary(
                            group_id=context.conversation_id,
                            message_id=boundary_id,
                            message_at=boundary_message.timestamp,
                        )
                        self.local_log.audit(
                            "context_window_started",
                            group_id=context.conversation_id,
                            trigger_message_id=context.trigger_message_id,
                            boundary_message_id=boundary_id,
                        )
                    decision = self.runtime.decision_backend.predict(visible_context)
                    continue
            if decision.context_start_message_id is not None:
                decision = replace(decision, context_start_message_id=None)
            break
        if decision.action == AgentAction.IGNORE and self.send_drafts:
            # The live boundary emits a context only for a non-empty direct bot
            # mention. Keep IGNORE in the shared evaluation contract, but make
            # the operator-facing bot acknowledge an unresolved direct request.
            decision = AgentDecision(
                AgentAction.RESPOND,
                response_text=_UNRESOLVED_DIRECT_MENTION_REPLY,
            )
        if self.memory is not None:
            applied = self.memory.apply(visible_context, decision)
            self.audit.memory_operations_attempted += applied.attempted
            self.audit.memory_changes += applied.changed
        # Resolve weather only after the model has selected a route-planning
        # action. Memory management, ordinary responses, ignore, clarification,
        # and Taxi-routing states therefore make no unnecessary Amap call.
        result, constraints = self.runtime.process(
            visible_context,
            lambda: self.weather_source(visible_context),
            decision=decision,
        )
        if result.status == "needs_clarification" and not decision.response_text and not result.clarification_reply:
            result = replace(
                result,
                draft_reply=_clarification_text(result.missing_fields),
            )
        return result, constraints


_MISSING_FIELD_LABELS = {
    "participants.*.origin": "至少两位参与者各自的出发地",
    "group_constraints.target_time": "聚餐日期和时间",
    "group_constraints.budget_max": "人均预算",
    "hard_conflicts": "冲突要求的最终选择",
    "clarification_required": "本次聚餐的必要信息",
}


def _clarification_text(missing_fields: tuple[str, ...]) -> str:
    labels = [
        _MISSING_FIELD_LABELS.get(field, "本次聚餐的必要信息")
        for field in missing_fields
    ]
    unique_labels = tuple(dict.fromkeys(labels)) or ("本次聚餐的必要信息",)
    return "还需要补充：" + "、".join(unique_labels) + "。补充后请再次 @我。"
