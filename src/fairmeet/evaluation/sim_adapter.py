"""Boundary adapter for FairMeet-Sim-1K JSONL files.

Only ``context`` is visible to a model or extractor.  Gold labels, Hidden
Space, and generation traces are retained on the evaluation case for scoring
and audit, but the runner never places them in the model input.
"""

from __future__ import annotations

import copy
import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from ..conversation import ConversationContext, ConversationMessage


SIM_ACTIONS = ("PLAN", "ASK_CLARIFICATION", "IGNORE")
DEFAULT_SPLITS = ("dev", "validation", "test")
FORBIDDEN_VISIBLE_FIELDS = frozenset(
    {
        "gold",
        "hidden_space",
        "generation_trace",
        "category",
        "noise_level",
        "template_family",
        "sample_id",
        "split",
        "schema_version",
        "source",
        "conversation_id",
    }
)


class SimDatasetError(ValueError):
    """Raised when a Sim-1K input cannot be adapted safely."""


@dataclass(frozen=True, slots=True)
class SimGold:
    """Scoring labels kept outside the model-visible conversation."""

    expected_action: str
    missing_required_fields: tuple[str, ...]
    constraints: Mapping[str, Any]
    hard_conflicts: tuple[Mapping[str, Any], ...]
    raw: Mapping[str, Any]

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any], *, sample_id: str) -> "SimGold":
        expected_action = payload.get("expected_action")
        if expected_action not in SIM_ACTIONS:
            raise SimDatasetError(
                f"{sample_id}: gold.expected_action must be one of {', '.join(SIM_ACTIONS)}"
            )
        missing = payload.get("missing_required_fields", ())
        if not isinstance(missing, list) or not all(isinstance(item, str) for item in missing):
            raise SimDatasetError(f"{sample_id}: gold.missing_required_fields must be a list of strings")
        constraints = payload.get("constraints", {})
        if not isinstance(constraints, dict):
            raise SimDatasetError(f"{sample_id}: gold.constraints must be an object")
        conflicts = payload.get("hard_conflicts", ())
        if not isinstance(conflicts, list) or not all(isinstance(item, dict) for item in conflicts):
            raise SimDatasetError(f"{sample_id}: gold.hard_conflicts must be a list of objects")
        raw = copy.deepcopy(dict(payload))
        return cls(
            expected_action=expected_action,
            missing_required_fields=tuple(missing),
            constraints=copy.deepcopy(constraints),
            hard_conflicts=tuple(copy.deepcopy(item) for item in conflicts),
            raw=raw,
        )


@dataclass(frozen=True, slots=True)
class SimMetadata:
    """Non-label bookkeeping for reporting split/category metrics."""

    sample_id: str
    split: str
    category: str
    noise_level: int
    schema_version: str
    template_family: str


@dataclass(frozen=True, slots=True)
class SimEvaluationCase:
    """One benchmark case with a strict visible/label boundary."""

    context: ConversationContext
    gold: SimGold
    hidden_space: Mapping[str, Any]
    generation_trace: Mapping[str, Any]
    metadata: SimMetadata

    @property
    def sample_id(self) -> str:
        return self.metadata.sample_id

    @property
    def split(self) -> str:
        return self.metadata.split


def _parse_datetime(value: Any, *, field: str, sample_id: str) -> datetime:
    if not isinstance(value, str):
        raise SimDatasetError(f"{sample_id}: {field} must be an ISO timestamp string")
    try:
        result = datetime.fromisoformat(value)
    except ValueError as exc:
        raise SimDatasetError(f"{sample_id}: {field} is not a valid ISO timestamp") from exc
    if result.tzinfo is None:
        raise SimDatasetError(f"{sample_id}: {field} must include a timezone")
    return result


def _adapt_record(payload: Mapping[str, Any], *, expected_split: str | None = None) -> SimEvaluationCase:
    sample_id = payload.get("sample_id")
    if not isinstance(sample_id, str) or not sample_id.strip():
        raise SimDatasetError("sample_id is required")
    split = payload.get("split")
    if not isinstance(split, str) or not split.strip():
        raise SimDatasetError(f"{sample_id}: split is required")
    if expected_split is not None and split != expected_split:
        raise SimDatasetError(f"{sample_id}: split={split!r} does not match requested {expected_split!r}")
    raw_messages = payload.get("messages")
    if not isinstance(raw_messages, list) or not raw_messages:
        raise SimDatasetError(f"{sample_id}: messages must be a non-empty list")
    messages: list[ConversationMessage] = []
    for index, item in enumerate(raw_messages, 1):
        if not isinstance(item, dict):
            raise SimDatasetError(f"{sample_id}: messages[{index}] must be an object")
        try:
            message_id = item["message_id"]
            sender_id = item["sender_id"]
            content = item["content"]
            message_type = item.get("type", "text")
        except KeyError as exc:
            raise SimDatasetError(f"{sample_id}: messages[{index}] missing {exc.args[0]}") from exc
        if not all(isinstance(value, str) for value in (message_id, sender_id, content, message_type)):
            raise SimDatasetError(f"{sample_id}: messages[{index}] identifiers/content/type must be strings")
        try:
            messages.append(
                ConversationMessage(
                    message_id=message_id,
                    sender_id=sender_id,
                    content=content,
                    timestamp=_parse_datetime(
                        item.get("timestamp"),
                        field=f"messages[{index}].timestamp",
                        sample_id=sample_id,
                    ),
                    message_type=message_type,
                )
            )
        except ValueError as exc:
            raise SimDatasetError(f"{sample_id}: messages[{index}] {exc}") from exc
    reference_time = _parse_datetime(payload.get("reference_time"), field="reference_time", sample_id=sample_id)
    trigger_message_id = payload.get("trigger_message_id")
    if not isinstance(trigger_message_id, str) or not trigger_message_id.strip():
        raise SimDatasetError(f"{sample_id}: trigger_message_id is required")
    if not any(message.message_id == trigger_message_id for message in messages):
        raise SimDatasetError(f"{sample_id}: trigger_message_id does not identify a message")
    gold_payload = payload.get("gold")
    hidden_payload = payload.get("hidden_space")
    trace_payload = payload.get("generation_trace")
    if not isinstance(gold_payload, dict):
        raise SimDatasetError(f"{sample_id}: gold must be an object")
    if not isinstance(hidden_payload, dict):
        raise SimDatasetError(f"{sample_id}: hidden_space must be an object")
    if not isinstance(trace_payload, dict):
        raise SimDatasetError(f"{sample_id}: generation_trace must be an object")
    category = payload.get("category")
    schema_version = payload.get("schema_version")
    template_family = payload.get("template_family")
    noise_level = payload.get("noise_level")
    if not all(isinstance(value, str) for value in (category, schema_version, template_family)):
        raise SimDatasetError(f"{sample_id}: category, schema_version, and template_family must be strings")
    if not isinstance(noise_level, int):
        raise SimDatasetError(f"{sample_id}: noise_level must be an integer")
    metadata = SimMetadata(sample_id, split, category, noise_level, schema_version, template_family)
    try:
        context = ConversationContext(
            conversation_id=sample_id,
            messages=tuple(messages),
            reference_time=reference_time,
            trigger_message_id=trigger_message_id,
            source="sim",
        )
    except ValueError as exc:
        raise SimDatasetError(f"{sample_id}: invalid conversation context: {exc}") from exc
    return SimEvaluationCase(
        context=context,
        gold=SimGold.from_payload(gold_payload, sample_id=sample_id),
        hidden_space=copy.deepcopy(hidden_payload),
        generation_trace=copy.deepcopy(trace_payload),
        metadata=metadata,
    )


def _load_file(path: Path, *, expected_split: str | None = None) -> list[SimEvaluationCase]:
    if not path.is_file():
        raise SimDatasetError(f"dataset file not found: {path}")
    cases: list[SimEvaluationCase] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise SimDatasetError(f"cannot read dataset file {path}: {exc}") from exc
    for line_number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            raise SimDatasetError(f"{path}:{line_number}: invalid JSON: {exc.msg}") from exc
        if not isinstance(payload, dict):
            raise SimDatasetError(f"{path}:{line_number}: each JSONL row must be an object")
        try:
            cases.append(_adapt_record(payload, expected_split=expected_split))
        except SimDatasetError as exc:
            raise SimDatasetError(f"{path}:{line_number}: {exc}") from exc
    if not cases:
        raise SimDatasetError(f"dataset file is empty: {path}")
    return cases


def load_sim_split(path: str | Path, split: str | None = None) -> tuple[SimEvaluationCase, ...]:
    """Load one Sim split from a JSONL file or a dataset directory."""

    path = Path(path)
    if path.is_dir():
        if split is None:
            raise SimDatasetError("split is required when loading a dataset directory")
        path = path / f"{split}.jsonl"
    elif split is None:
        split = path.stem
    return tuple(_load_file(path, expected_split=split))


def load_sim_dataset(
    path: str | Path,
    splits: Sequence[str] = DEFAULT_SPLITS,
) -> tuple[SimEvaluationCase, ...]:
    """Load requested splits in stable split/file order."""

    path = Path(path)
    requested = tuple(splits)
    if not requested:
        raise SimDatasetError("at least one split is required")
    if path.is_file():
        if len(requested) != 1:
            raise SimDatasetError("a JSONL file can provide only one split")
        return tuple(_load_file(path, expected_split=requested[0]))
    if not path.is_dir():
        raise SimDatasetError(f"dataset directory not found: {path}")
    cases: list[SimEvaluationCase] = []
    for split in requested:
        if split not in DEFAULT_SPLITS:
            raise SimDatasetError(f"unsupported split {split!r}; expected one of {', '.join(DEFAULT_SPLITS)}")
        cases.extend(_load_file(path / f"{split}.jsonl", expected_split=split))
    return tuple(cases)


class SimDatasetLoader:
    """Reusable loader object for callers that prefer dependency injection."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def load(self, splits: Sequence[str] = DEFAULT_SPLITS) -> tuple[SimEvaluationCase, ...]:
        return load_sim_dataset(self.path, splits)


@dataclass(frozen=True, slots=True)
class RequestTokenMapping:
    """Private scorer-only mapping between opaque request tokens and samples."""

    token_to_conversation_id: Mapping[str, str]

    def __post_init__(self) -> None:
        token_map = dict(self.token_to_conversation_id)
        if not token_map:
            raise SimDatasetError("request-token mapping is empty")
        if any(
            not isinstance(token, str)
            or not token.strip()
            or not isinstance(conversation_id, str)
            or not conversation_id.strip()
            for token, conversation_id in token_map.items()
        ):
            raise SimDatasetError("request-token mapping keys and values must be non-empty strings")
        if len(set(token_map.values())) != len(token_map):
            raise SimDatasetError("request-token mapping contains duplicate conversation ids")
        object.__setattr__(self, "token_to_conversation_id", token_map)

    @property
    def conversation_to_token(self) -> dict[str, str]:
        return {conversation_id: token for token, conversation_id in self.token_to_conversation_id.items()}

    @property
    def request_tokens(self) -> tuple[str, ...]:
        return tuple(self.token_to_conversation_id)

    def validate_conversation_ids(self, expected: Iterable[str]) -> None:
        expected_list = list(expected)
        expected_set = set(expected_list)
        actual_set = set(self.token_to_conversation_id.values())
        if len(expected_list) != len(expected_set):
            raise SimDatasetError("dataset contains duplicate conversation ids")
        missing = sorted(expected_set - actual_set)
        extra = sorted(actual_set - expected_set)
        if missing or extra:
            details: list[str] = []
            if missing:
                details.append(f"mapping missing samples: {', '.join(missing)}")
            if extra:
                details.append(f"mapping has extra samples: {', '.join(extra)}")
            raise SimDatasetError("; ".join(details))


def _salt_bytes(run_salt: str | bytes | None) -> bytes:
    if run_salt is None:
        return secrets.token_bytes(32)
    if isinstance(run_salt, str):
        if not run_salt:
            raise SimDatasetError("run_salt must not be empty")
        return run_salt.encode("utf-8")
    if isinstance(run_salt, bytes) and run_salt:
        return run_salt
    raise SimDatasetError("run_salt must be a non-empty string or bytes")


def _request_token(conversation_id: str, salt: bytes) -> str:
    """Derive an opaque, non-sequential token using a private run salt."""

    return hmac.new(salt, conversation_id.encode("utf-8"), hashlib.sha256).hexdigest()


def _visible_row(case: SimEvaluationCase, request_token: str) -> dict[str, Any]:
    """Build precisely the four fields permitted in model-visible input."""

    return {
        "request_token": request_token,
        "reference_time": case.context.reference_time.isoformat(),
        "trigger_message_id": case.context.trigger_message_id,
        "messages": [
            {
                "message_id": message.message_id,
                "sender_id": message.sender_id,
                "content": message.content,
                "timestamp": message.timestamp.isoformat(),
                "type": message.message_type,
            }
            for message in case.context.messages
        ],
    }


def visible_context_record(
    case: SimEvaluationCase,
    request_token: str | None = None,
    *,
    run_salt: str | bytes | None = None,
) -> dict[str, Any]:
    """Return one label-free row; no sample identity is serialized.

    Callers normally use :func:`export_visible_cases`, which supplies a
    stable token and private mapping.  The optional arguments keep this
    helper convenient for isolated contract tests.
    """

    salt = _salt_bytes(run_salt) if request_token is None else None
    token = request_token or _request_token(case.context.conversation_id, salt)  # type: ignore[arg-type]
    if not isinstance(token, str) or not token.strip():
        raise SimDatasetError("request_token must be a non-empty string")
    return _visible_row(case, token)


def export_visible_cases(
    cases: Sequence[SimEvaluationCase],
    output: str | Path,
    mapping: str | Path,
    *,
    run_salt: str | bytes | None = None,
) -> int:
    """Write shuffled opaque visible rows plus a private token mapping."""

    destination = Path(output)
    mapping_destination = Path(mapping)
    case_list = list(cases)
    sample_ids = [case.sample_id for case in case_list]
    if len(set(sample_ids)) != len(sample_ids):
        raise SimDatasetError("visible export cannot contain duplicate sample ids")
    salt = _salt_bytes(run_salt)
    rows_with_tokens = [
        (case, _request_token(case.context.conversation_id, salt))
        for case in case_list
    ]
    tokens = [token for _, token in rows_with_tokens]
    if len(set(tokens)) != len(tokens):
        raise SimDatasetError("request-token derivation produced duplicate tokens")
    # Sorting by HMAC-derived token creates a stable pseudorandom permutation;
    # it does not preserve the dataset's category/sample ordering.
    rows_with_tokens.sort(key=lambda item: item[1])
    rows = [
        json.dumps(_visible_row(case, token), ensure_ascii=False, sort_keys=True)
        for case, token in rows_with_tokens
    ]
    mapping_rows = [
        json.dumps(
            {"request_token": token, "conversation_id": case.context.conversation_id},
            ensure_ascii=False,
            sort_keys=True,
        )
        for case, token in rows_with_tokens
    ]
    try:
        destination.write_text("\n".join(rows) + "\n", encoding="utf-8")
        mapping_destination.write_text("\n".join(mapping_rows) + "\n", encoding="utf-8")
    except OSError as exc:
        raise SimDatasetError(
            f"cannot write visible dataset or mapping ({destination}, {mapping_destination}): {exc}"
        ) from exc
    return len(rows)


def export_visible_contexts(
    dataset: str | Path,
    output: str | Path,
    mapping: str | Path | None = None,
    *,
    splits: Sequence[str] = DEFAULT_SPLITS,
    run_salt: str | bytes | None = None,
) -> int:
    """Load Sim-1K labels privately and export opaque visible contexts.

    A separate mapping path is mandatory because it is the only place where
    opaque request tokens are associated with benchmark sample ids.
    """

    if mapping is None:
        raise SimDatasetError("mapping path is required for visible export")
    return export_visible_cases(
        load_sim_dataset(dataset, splits),
        output,
        mapping,
        run_salt=run_salt,
    )


# A descriptive alias for callers that treat this as a dataset operation.
export_sim_visible = export_visible_contexts


def load_request_token_mapping(path: str | Path) -> RequestTokenMapping:
    """Read the private JSONL token map used only by the scorer."""

    source = Path(path)
    if not source.is_file():
        raise SimDatasetError(f"request-token mapping not found: {source}")
    mapping: dict[str, str] = {}
    conversations: set[str] = set()
    try:
        lines = source.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise SimDatasetError(f"cannot read request-token mapping {source}: {exc}") from exc
    for line_number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            raise SimDatasetError(f"{source}:{line_number}: invalid JSON: {exc.msg}") from exc
        if not isinstance(payload, dict) or set(payload) != {"request_token", "conversation_id"}:
            raise SimDatasetError(
                f"{source}:{line_number}: mapping row must contain request_token and conversation_id only"
            )
        token = payload["request_token"]
        conversation_id = payload["conversation_id"]
        if not isinstance(token, str) or not token.strip() or not isinstance(conversation_id, str) or not conversation_id.strip():
            raise SimDatasetError(f"{source}:{line_number}: mapping values must be non-empty strings")
        if token in mapping:
            raise SimDatasetError(f"{source}:{line_number}: duplicate request_token {token!r}")
        if conversation_id in conversations:
            raise SimDatasetError(f"{source}:{line_number}: duplicate conversation_id {conversation_id!r}")
        mapping[token] = conversation_id
        conversations.add(conversation_id)
    if not mapping:
        raise SimDatasetError(f"request-token mapping is empty: {source}")
    return RequestTokenMapping(mapping)


def _visible_context_from_payload(payload: Mapping[str, Any], *, line_number: int) -> ConversationContext:
    """Parse one opaque exported row without reintroducing private labels."""

    if set(payload) != {"request_token", "reference_time", "trigger_message_id", "messages"}:
        raise SimDatasetError(
            f"visible JSONL:{line_number}: expected request_token, reference_time, trigger_message_id, messages only"
        )
    if any(field in payload for field in FORBIDDEN_VISIBLE_FIELDS):
        raise SimDatasetError(f"visible JSONL:{line_number}: private identity/label fields are not allowed")
    request_token = payload.get("request_token")
    if not isinstance(request_token, str) or not request_token.strip():
        raise SimDatasetError(f"visible JSONL:{line_number}: request_token must be a non-empty string")
    reference_time = payload.get("reference_time")
    trigger = payload.get("trigger_message_id")
    if trigger is not None and not isinstance(trigger, str):
        raise SimDatasetError(f"visible JSONL:{line_number}: trigger_message_id must be string or null")
    messages_payload = payload.get("messages")
    if not isinstance(messages_payload, list) or not messages_payload:
        raise SimDatasetError(f"visible JSONL:{line_number}: context.messages must be a non-empty list")
    messages: list[ConversationMessage] = []
    for index, item in enumerate(messages_payload, 1):
        if not isinstance(item, dict):
            raise SimDatasetError(f"visible JSONL:{line_number}: messages[{index}] must be an object")
        if set(item) != {"message_id", "sender_id", "content", "timestamp", "type"}:
            raise SimDatasetError(f"visible JSONL:{line_number}: invalid message fields")
        if not all(isinstance(item[field], str) for field in item):
            raise SimDatasetError(f"visible JSONL:{line_number}: message fields must be strings")
        try:
            messages.append(
                ConversationMessage(
                    message_id=item["message_id"],
                    sender_id=item["sender_id"],
                    content=item["content"],
                    timestamp=_parse_datetime(
                        item["timestamp"],
                        field=f"messages[{index}].timestamp",
                        sample_id=request_token,
                    ),
                    message_type=item["type"],
                )
            )
        except (TypeError, ValueError) as exc:
            raise SimDatasetError(f"visible JSONL:{line_number}: invalid message: {exc}") from exc
    if trigger is not None and trigger not in {message.message_id for message in messages}:
        raise SimDatasetError(f"visible JSONL:{line_number}: trigger_message_id does not identify a message")
    try:
        return ConversationContext(
            conversation_id=request_token,
            messages=tuple(messages),
            reference_time=_parse_datetime(
                reference_time,
                field="reference_time",
                sample_id=request_token,
            ),
            trigger_message_id=trigger,
            source="visible",
        )
    except (TypeError, ValueError) as exc:
        raise SimDatasetError(f"visible JSONL:{line_number}: invalid context: {exc}") from exc


def load_visible_contexts(path: str | Path) -> tuple[ConversationContext, ...]:
    """Load an exporter output without ever creating a Gold-bearing case."""

    source = Path(path)
    if not source.is_file():
        raise SimDatasetError(f"visible dataset file not found: {source}")
    contexts: list[ConversationContext] = []
    seen: set[str] = set()
    try:
        lines = source.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise SimDatasetError(f"cannot read visible dataset {source}: {exc}") from exc
    for line_number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            raise SimDatasetError(f"visible JSONL:{line_number}: invalid JSON: {exc.msg}") from exc
        if not isinstance(payload, dict):
            raise SimDatasetError(f"visible JSONL:{line_number}: each row must be an object")
        context = _visible_context_from_payload(payload, line_number=line_number)
        if context.conversation_id in seen:
            raise SimDatasetError(f"visible JSONL:{line_number}: duplicate request_token {context.conversation_id!r}")
        seen.add(context.conversation_id)
        contexts.append(context)
    if not contexts:
        raise SimDatasetError(f"visible dataset file is empty: {source}")
    return tuple(contexts)
