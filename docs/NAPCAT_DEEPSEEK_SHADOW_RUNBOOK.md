# NapCat + DeepSeek V4 shadow runbook

This runbook covers the retained OneBot-compatible deployment boundary. The
operator currently supplies QQ group text through renka-bot; older pilot notes
below describe NapCat. DeepSeek V4 plans over a bounded group-scoped conversation, and
FairMeet creates an in-memory unsent
draft. By default it sends nothing. The optional `--send-clarifications` mode
can send a fixed local prompt naming missing input categories. Following the
operator's explicit 2026-08-27 approval, `--send-drafts` directly sends planning
results, ordinary chat and bounded-summary responses, plus a fixed sanitized
fallback when the model or a deterministic tool fails. It still does not send
provider error details, raw model output, attachments, private chats, history
backfill, raw events, or arbitrary Agent tool results.

## Architecture and trust boundary

```text
dedicated QQ account
  -> NapCat (untrusted account transport)
  -> ws://127.0.0.1:8765/onebot/v11/ws + Bearer token
  -> group allowlist + text-only OneBot normalization + local daily JSONL
  -> 12-message preview, optional model-requested expansion to 50, then rotate
  -> pseudonymized ConversationContext + current-participant memories
  -> DeepSeek V4 planner AgentDecision + typed memory operations
  -> tolerant JSON normalization + deterministic identity/constraint checks
  -> RESPOND for chat/summary, or deterministic FairMeet planning
  -> chat/summary response, planning draft, or fixed failure fallback
  -> optional fixed clarification -> same trigger/group -> OneBot receipt
  -> optional direct planning reply -> same trigger/group -> OneBot receipt
```

NapCat documents the reverse-WebSocket client topology and matching token at
<https://napneko.github.io/use/integration>. Its OneBot event fields and message
segments are documented at <https://napneko.github.io/onebot/basic_event>.
FairMeet does not copy or modify NapCat code and never receives its QR code,
cookies, device state, or account files.

The model routing follows DeepSeek's official
[Responses API](https://api-docs.deepseek.com/api/create-response/) and
[Chat Completions API](https://api-docs.deepseek.com/api/create-chat-completion/):
V4 Flash uses `/responses` with JSON Object mode, while V4 Pro uses
`/chat/completions` with the same JSON mode. Common harmless output drift is
normalized locally; identity authorization and hard planning constraints remain
deterministic. Thinking controls follow the official
[thinking-mode guide](https://api-docs.deepseek.com/guides/thinking_mode/).

Pseudonymization removes QQ group, sender, and message identifiers before the
model call, but the bounded message text itself is sent to DeepSeek so it can
extract constraints. Use only a pilot group whose members know this, and do
not discuss credentials, payment data, identity documents, or other sensitive
material in the model-visible window.

The transcript is not converted into a keyword form before the model call.
Natural expressions, corrections, and message order remain intact. DeepSeek is
responsible for semantic state extraction; its JSON output exists only so local
route, weather, and ranking code can consume typed values. Timestamps are shown
to the model in China Standard Time (UTC+8, represented by the conventional
IANA identifier `Asia/Shanghai`) so expressions such as “明晚” can be resolved.
Afterward, FairMeet validates tool prerequisites from the final structured state and
does not treat the model's explanatory `missing_fields` list as ground truth.
Internal area anchors use canonical Chinese station names from the checked-in
L1 snapshot. This is a tool-data compatibility contract, not a keyword rule for
chat input; DeepSeek is instructed to preserve stated Chinese place names rather
than translating them before local routing.

## 1. Account and machine isolation

1. Use only the dedicated QQ account accepted for this experiment. Do not use a
   personal primary account, an account with payment data, or an account that
   owns important groups.
2. Run NapCat and FairMeet under a dedicated Windows user when possible.
3. Keep NapCat WebUI on loopback. Do not expose its default `0.0.0.0:6099`
   listener to the LAN or Internet. Keep its random WebUI token enabled.
4. Disable NapCat plugins, HTTP servers, forward WebSocket servers, file-to-URL
   conversion, debug raw-event output, and automatic updates for the pilot.

This reduces impact but cannot remove QQ account-control or compatibility risk
from an unofficial personal-account transport.

## 2. Local secrets

Never paste any key, token, QR code, cookie, or verification code into chat,
Git, a command argument, or a screenshot. Use three separate secrets:

- `FAIRMEET_DEEPSEEK_API_KEY`: dedicated DeepSeek key.
- `AMAP_WEB_KEY`: Amap Web Service key.
- `FAIRMEET_ONEBOT_ACCESS_TOKEN`: a new random local transport token, unrelated
  to either provider key.
- `FAIRMEET_ONEBOT_SELF_ID`: the dedicated bot QQ number. Events whose
  OneBot `self_id` differs are rejected before entering the chat window.
- `FAIRMEET_MEMORY_IDENTITY_SECRET`: a separate random local value used to
  HMAC-pseudonymize participant QQ identities before persistent memory lookup.

The repository ignores `.env` and `.env.*` except `.env.example`. A local
development `.env` may contain:

```dotenv
AMAP_WEB_KEY=<local secret>
FAIRMEET_DEEPSEEK_API_KEY=<local secret>
FAIRMEET_DEEPSEEK_MODEL=deepseek-v4-flash
FAIRMEET_DEEPSEEK_REASONING_EFFORT=none
FAIRMEET_ONEBOT_ACCESS_TOKEN=<new random local token>
FAIRMEET_ONEBOT_ALLOWED_GROUP_IDS=<one approved QQ group ID>
FAIRMEET_ONEBOT_SELF_ID=<dedicated bot QQ number>
FAIRMEET_MEMORY_IDENTITY_SECRET=<new random local value, at least 16 characters>
FAIRMEET_ONEBOT_LOG_DIR=runs/onebot-live
FAIRMEET_ONEBOT_MAX_WINDOW_AGE_SECONDS=604800
FAIRMEET_ONEBOT_HISTORY_PATHS=
FAIRMEET_ONEBOT_HISTORY_MAX_MESSAGES=500
FAIRMEET_ONEBOT_HISTORY_PAGE_MESSAGES=50
FAIRMEET_ONEBOT_HISTORY_MAX_AGE_SECONDS=604800
```

Restrict the file to the deployment user and keep it out of cloud-synced
folders. For a longer-running deployment, replace `.env` with the operating
system or service manager's secret store.

## 3. NapCat network settings

Create exactly one **WebSocket client / reverse WebSocket** entry:

```json
{
  "enable": true,
  "url": "ws://127.0.0.1:8765/onebot/v11/ws",
  "messagePostFormat": "array",
  "reportSelfMessage": false,
  "reconnectInterval": 5000,
  "token": "<same value as FAIRMEET_ONEBOT_ACCESS_TOKEN>",
  "debug": false
}
```

Use the WebUI or TUI rather than editing account configuration files directly.
Do not enable a NapCat HTTP server or WebSocket server for FairMeet.

## 4. Start in shadow mode

Synchronize the locked environment, then launch the default no-send service:

```powershell
uv sync --locked
uv run --env-file .env fairmeet-onebot-shadow --check-config
uv run --env-file .env fairmeet-onebot-shadow
```

After the no-send smoke succeeds, enable only missing-information prompts when
the pilot operator has explicitly approved that behavior:

```powershell
uv run --env-file .env fairmeet-onebot-shadow --send-clarifications
```

The clarification flag does not enable planning/draft delivery. DeepSeek chooses
the clarification action semantically without a response keyword, while the
outbound text remains a fixed local missing-field prompt. Each reply must target
the same allowlisted group and trigger
message, a trigger is used at most once per process, and NapCat's action receipt
is reported as a boolean `clarification_delivery` status.

To send planning results directly as currently approved, launch both paths:

```powershell
uv run --env-file .env fairmeet-onebot-shadow --send-clarifications --send-drafts
```

Successful OneBot acknowledgement is reported as
`{"status":"draft_delivery","delivered":true}`.

With `--send-drafts`, every accepted non-empty direct @bot request gets a reply.
DeepSeek uses `RESPOND` for ordinary chat and for summaries grounded in the
current rolling group transcript. If the 12-message preview is insufficient for a
summary, it may repeatedly request older timestamped pages of 50 messages, up
to the configured local-history count and age bounds. The user does not need to
name a restart or issue a history command: the controller infers whether older
context is needed from the natural request, references, timestamps, and topic
continuity.
Requests for live facts outside the available tools receive an explicit
capability limitation rather than an invented answer. If DeepSeek, weather,
routing, ranking, or another downstream planning step raises an exception, the
same trigger receives a fixed retry message; provider details and raw model
output are not sent to QQ.

The config check loads only local configuration and the metro snapshot. It
does not bind a port, call DeepSeek/Amap, or connect to QQ. Start FairMeet
before enabling the transport's reverse-WebSocket client. Only new messages
received after the connection is established enter the immediate bounded
window. The model first sees a short preview and can request older pages from
the local daily JSONL, including data written by a previous process. Every
successful Bot reply is retained as an assistant turn, and the group window is
not cleared after a trigger. The default active horizon is 7 days. The model
may persist a newer semantic boundary when it detects a separate topic or meal.
Durable structured memory remains separate from transcript history.

Startup output contains only the loopback URL, model name, allowed-group count,
and whether clarification/draft sending is enabled. Trigger processing by mentioning the QQ bot account in the allowlisted
group. Every accepted allowlisted text message and every successfully delivered FairMeet
reply is appended to the local daily `messages-YYYY-MM-DD.jsonl` with an
`inbound` or `outbound` direction; connection, rejection, context, planning,
and delivery events go to `audit-YYYY-MM-DD.jsonl` and are echoed to the terminal.
Both files live under `FAIRMEET_ONEBOT_LOG_DIR`. Attachments and raw OneBot
payloads are still not retained. `--print-drafts` additionally prints the full
generated draft to the terminal; the normal audit output only records whether a
reply was available. Expected OneBot lifecycle and 30-second heartbeat frames
are silently counted and do not create `event_rejected` entries. A failed
DeepSeek call records only its sanitized local failure category; other tool or
planning exceptions use the generic `tool_or_planning_failure` category.

To import an existing local export, set `FAIRMEET_ONEBOT_HISTORY_PATHS` to one
or more files or directories (semicolon-separated on Windows). Supported files
are `.json`, `.jsonl`, and `.txt`. JSON is an array or an object with a
`messages` array; JSONL contains one object per line. Each object needs
`group_id`, `sender_id`, `message_id`, `message_at` (timezone-aware ISO 8601),
and `content`. TXT uses those five values in that order, separated by tabs.
Only same-group inbound records inside the configured age/count bounds are
loaded. This is local-file backfill, not a remote QQ history API.

To follow the current day's files in PowerShell:

```powershell
$day = Get-Date -Format yyyy-MM-dd
Get-Content "runs\onebot-live\audit-$day.jsonl" -Wait
Get-Content "runs\onebot-live\messages-$day.jsonl" -Wait
```

The current live service queries Amap weather only after DeepSeek returns a
complete all-Metro planning request. Chat, summary, clarification, and Taxi
requests make no weather call; Taxi requests can still return
`needs_live_routing` until the full live mixed-route workflow is connected to
this service. With `--send-drafts`, a provider failure causes only the fixed
sanitized fallback reply, and the terminal reports a sanitized `failed` status.

## 5. Acceptance before account login

Run these without any live credential:

```powershell
.venv\Scripts\python.exe -m unittest tests.test_deepseek -v
.venv\Scripts\python.exe -m unittest tests.test_onebot_sidecar -v
.venv\Scripts\python.exe -m unittest tests.test_onebot_shadow -v
```

The checks cover secret-free configuration representations, fixed DeepSeek and
loopback endpoints, sender/message pseudonymization, tolerant JSON repair,
unknown-ID dropping, token-authenticated WebSocket handshake, group allowlist,
bounded memory, attachment dropping, no raw record, and no outbound frame.
The default-mode test proves no outbound frame. Separate opt-in tests cover
clarification and planning `send_group_msg` actions plus OneBot acknowledgement.

## 6. Rollback and rotation

1. Stop `fairmeet-onebot-shadow`.
2. Disable the NapCat WebSocket client entry.
3. Remove the bot account from the pilot group if required.
4. Rotate the OneBot token after any unexpected listener exposure.
5. Revoke and replace the DeepSeek or Amap key after suspected disclosure.
6. Delete only explicitly approved local sensitive run/terminal records; the
   service itself writes none.
