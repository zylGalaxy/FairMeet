"""Merge sharded Sim-1K predictions against a private token mapping.

Unknown tokens are never guessed or repaired.  They are omitted from the
merged prediction file and recorded in an audit file; a separately rerun row
must provide every expected token before the merge can succeed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from fairmeet.evaluation import (
    FileDecisionBackend,
    PredictionSchemaError,
    load_request_token_mapping,
)


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON field {key!r}")
        result[key] = value
    return result


def merge_predictions(
    *,
    mapping_path: Path,
    input_paths: list[Path],
    output_path: Path,
    audit_path: Path,
) -> dict[str, Any]:
    token_map = load_request_token_mapping(mapping_path)
    expected = tuple(token_map.token_to_conversation_id)
    expected_set = set(expected)
    accepted: dict[str, str] = {}
    sources: dict[str, str] = {}
    dropped: list[dict[str, Any]] = []

    for path in input_paths:
        if not path.is_file():
            raise ValueError(f"prediction shard not found: {path}")
        for row_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                payload = json.loads(line, object_pairs_hook=_no_duplicate_keys)
            except (json.JSONDecodeError, ValueError) as exc:
                raise ValueError(f"{path}:{row_number}: invalid JSON: {exc}") from exc
            if not isinstance(payload, dict):
                raise ValueError(f"{path}:{row_number}: prediction must be an object")
            token = payload.get("request_token")
            if not isinstance(token, str) or not token:
                raise ValueError(f"{path}:{row_number}: request_token must be a non-empty string")
            if token not in expected_set:
                dropped.append(
                    {
                        "source": str(path),
                        "row": row_number,
                        "request_token": token,
                        "line_sha256": hashlib.sha256(line.encode("utf-8")).hexdigest(),
                        "reason": "token_not_in_mapping",
                    }
                )
                continue
            if token in accepted:
                raise ValueError(
                    f"duplicate expected request_token {token!r} in "
                    f"{sources[token]} and {path}:{row_number}"
                )
            accepted[token] = line
            sources[token] = f"{path}:{row_number}"

    missing = [token for token in expected if token not in accepted]
    if missing:
        raise ValueError(f"missing {len(missing)} expected request tokens")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    merged_text = "\n".join(accepted[token] for token in expected) + "\n"
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            delete=False,
            dir=output_path.parent,
            prefix=f".{output_path.name}.",
            suffix=".tmp",
        ) as temporary:
            temporary.write(merged_text)
            temporary_name = temporary.name
        FileDecisionBackend(temporary_name, expected_request_tokens=expected)
        os.replace(temporary_name, output_path)
        temporary_name = None
    finally:
        if temporary_name is not None:
            Path(temporary_name).unlink(missing_ok=True)

    audit = {
        "mapping": str(mapping_path),
        "output": str(output_path),
        "input_files": [str(path) for path in input_paths],
        "expected_rows": len(expected),
        "written_rows": len(accepted),
        "dropped_rows": dropped,
        "output_sha256": hashlib.sha256(merged_text.encode("utf-8")).hexdigest(),
    }
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    audit_path.write_text(
        json.dumps(audit, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return audit


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mapping", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--audit", required=True, type=Path)
    parser.add_argument("inputs", nargs="+", type=Path)
    args = parser.parse_args()
    try:
        audit = merge_predictions(
            mapping_path=args.mapping,
            input_paths=args.inputs,
            output_path=args.output,
            audit_path=args.audit,
        )
    except (OSError, PredictionSchemaError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(audit, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
