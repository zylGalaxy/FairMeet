# QQ Visible Capture JSON Contract

Use this contract for every persisted capture produced by the
`qq-visible-chat-reader` Skill. The file is a minimized local planning artifact,
not a raw QQ export and not an official-platform event.

## Location And Encoding

- Path: `runs/qq-visible/<capture-id>/context.json`
- Encoding: UTF-8 JSON with a final newline
- Repository status: `runs/` must be ignored by Git
- One capture per directory; do not overwrite another capture by default

## Shape

```json
{
  "schema_version": "fairmeet.qq-visible.v1",
  "capture_id": "20260826-000025-conversation-1",
  "source": "qq-visible-window",
  "captured_at": "2026-08-26T00:00:25+08:00",
  "scope": "bounded-history",
  "conversation": {
    "conversation_id": "conversation-1",
    "messages_read": 2,
    "trigger_message_id": null,
    "messages": [
      {
        "message_id": "screen-001",
        "sender": "p1",
        "text": "周末一起吃饭吗",
        "sent_at": null,
        "timestamp_basis": "not-visible",
        "confidence": "exact",
        "uncertain_spans": []
      },
      {
        "message_id": "screen-002",
        "sender": "p2",
        "text": "我在某公共地标，打车过去",
        "sent_at": "2026-08-25T23:47:11+08:00",
        "timestamp_basis": "visible-second",
        "confidence": "partial",
        "uncertain_spans": ["location prefix"]
      }
    ]
  },
  "constraints": {
    "group_size": 2,
    "participants": [
      {
        "id": "p1",
        "origin_raw": null,
        "travel": {
          "primary_mode": null,
          "fallback_mode": null,
          "evidence_message_ids": []
        }
      },
      {
        "id": "p2",
        "origin_raw": "某公共地标",
        "travel": {
          "primary_mode": "taxi",
          "fallback_mode": null,
          "evidence_message_ids": ["screen-002"]
        }
      }
    ],
    "needs": {
      "meal_intent": true,
      "time_raw": "周末",
      "budget_per_person_cny": null,
      "cuisines": [],
      "dietary": [],
      "missing": ["exact_time", "budget", "cuisine", "dietary"]
    }
  },
  "uncertainties": [],
  "shadow_input_ready": false
}
```

## Field Rules

- `capture_id`: local, non-secret, sortable identifier; do not include QQ IDs or
  member names.
- `captured_at`: actual capture time with timezone.
- `scope`: `current-visible` or `bounded-history`.
- `conversation_id`, `sender`, and `message_id`: opaque aliases only.
- `text`: only the planning-relevant visible text. Replace an unreadable span
  with an ellipsis and describe it in `uncertain_spans`; do not guess.
- `sent_at`: timezone-aware ISO 8601 only when visible or user-supplied,
  otherwise `null`.
- `timestamp_basis`: `visible-second`, `visible-minute`, `user-supplied`, or
  `not-visible`.
- `confidence`: `exact` when fully legible, otherwise `partial`.
- `constraints`: derived state for planning. Every explicit Taxi mode and every
  correction must cite `evidence_message_ids`.
- `shadow_input_ready`: `true` only when the capture can be converted to the
  existing `QQContext` without inventing required fields. Missing timestamps
  normally keep this `false`; planning may still consume `constraints`.

Do not add screenshots, avatars, numeric QQ IDs, cookies, tokens, credentials,
exact window titles, unrelated messages, hidden model labels, provider facts,
or invented route/weather/restaurant data.
