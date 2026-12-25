"""Strict, auditable JSONL prediction backend for Sim-1K runs.

The file format is deliberately smaller than a benchmark row.  It contains
only an opaque request token and the decision/state emitted by an executor (for
example a Luna Max sub-agent).  Gold, Hidden Space, and generation metadata
are never accepted in this file.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Iterable

from ..conversation import ConversationContext
from ..decision import AgentDecision, DecisionBackend
from ..decision_schema import PredictionSchemaError, parse_agent_decision_payload, require_string


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise PredictionSchemaError(f"duplicate JSON field {key!r}")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise PredictionSchemaError(f"non-standard JSON number {value!r} is not allowed")


class FileDecisionBackend:
    """Serve one strict prediction per opaque request token from JSONL.

    ``expected_request_tokens`` is optional for direct use, but the Sim
    runner always supplies it.  Supplying it makes missing and extra samples a
    preflight error instead of allowing a partial benchmark to look valid.
    """

    def __init__(
        self,
        path: str | Path,
        *,
        expected_request_tokens: Iterable[str] | None = None,
        expected_conversation_ids: Iterable[str] | None = None,
        expected_ids: Iterable[str] | None = None,
    ) -> None:
        self.path = Path(path)
        self._predictions = self._load()
        provided_expected = [
            value
            for value in (expected_request_tokens, expected_conversation_ids, expected_ids)
            if value is not None
        ]
        if len(provided_expected) > 1:
            raise PredictionSchemaError(
                "only one expected request-token iterable may be supplied"
            )
        expected = provided_expected[0] if provided_expected else None
        if expected is not None:
            self.validate_request_tokens(expected)

    def _load(self) -> dict[str, AgentDecision]:
        if not self.path.is_file():
            raise PredictionSchemaError(f"prediction file not found: {self.path}")
        predictions: dict[str, AgentDecision] = {}
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            raise PredictionSchemaError(f"cannot read prediction file {self.path}: {exc}") from exc
        for row, line in enumerate(lines, 1):
            if not line.strip():
                continue
            try:
                payload = json.loads(
                    line,
                    object_pairs_hook=_no_duplicate_keys,
                    parse_constant=_reject_constant,
                )
            except PredictionSchemaError as exc:
                raise PredictionSchemaError(f"{self.path}:{row}: {exc}") from exc
            except json.JSONDecodeError as exc:
                raise PredictionSchemaError(f"{self.path}:{row}: invalid JSON: {exc.msg}") from exc
            try:
                if not isinstance(payload, dict):
                    raise PredictionSchemaError("prediction must be an object")
                request_token = require_string(payload.pop("request_token", None), "request_token")
                decision = parse_agent_decision_payload(payload, row=row)
            except PredictionSchemaError as exc:
                raise PredictionSchemaError(f"{self.path}:{row}: {exc}") from exc
            if request_token in predictions:
                raise PredictionSchemaError(
                    f"{self.path}:{row}: duplicate request_token {request_token!r}"
                )
            predictions[request_token] = decision
        if not predictions:
            raise PredictionSchemaError(f"prediction file is empty: {self.path}")
        return predictions

    @property
    def request_tokens(self) -> tuple[str, ...]:
        return tuple(self._predictions)

    def validate_request_tokens(self, expected: Iterable[str]) -> None:
        expected_list = list(expected)
        expected_set = set(expected_list)
        if len(expected_list) != len(expected_set):
            raise PredictionSchemaError("expected request tokens contain duplicates")
        actual_set = set(self._predictions)
        missing = sorted(expected_set - actual_set)
        extra = sorted(actual_set - expected_set)
        if missing or extra:
            details: list[str] = []
            if missing:
                details.append(f"missing samples: {', '.join(missing)}")
            if extra:
                details.append(f"extra samples: {', '.join(extra)}")
            raise PredictionSchemaError("; ".join(details))

    # Compatibility aliases for callers of the first pre-token contract.
    @property
    def conversation_ids(self) -> tuple[str, ...]:
        return self.request_tokens

    def validate_conversation_ids(self, expected: Iterable[str]) -> None:
        self.validate_request_tokens(expected)

    def predict(self, context: ConversationContext) -> AgentDecision:
        request_token = require_string(context.conversation_id, "context.request_token")
        try:
            # Do not let a caller mutate the cached row and affect later
            # predictions in the same evaluation process.
            return copy.deepcopy(self._predictions[request_token])
        except KeyError as exc:
            raise PredictionSchemaError(
                f"prediction missing for request_token {request_token!r}"
            ) from exc
