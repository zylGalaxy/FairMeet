# Context isolation and participant memory

## Product boundary

FairMeet treats every @bot invocation as a new model call over a bounded,
group-scoped rolling conversation. Durable participant memory is supplied
separately and never substitutes for transcript evidence. The model decides semantically whether the
invocation is planning, clarification, memory management, a conversational
response, or no action; there is no command-prefix, keyword, or regular-expression
router for those meanings.

The QQ transport is an adapter. The current deployment uses renka-bot, while
the repository keeps a normalized OneBot v11 text boundary so transport code
does not own planning behavior.

## Context lifecycle

1. Non-bot group text enters an in-memory per-group deque.
2. Messages older than `FAIRMEET_ONEBOT_MAX_WINDOW_AGE_SECONDS` are removed;
   the live default is 7 days.
3. Only an explicit direct @bot message emits a planning slice. `@all` and
   mentions of other members remain ordinary anonymized context and never
   trigger FairMeet by themselves. A direct @bot is a transport wake-up, not
   automatic planning intent: unrelated meal banter is handled semantically as
   `RESPOND` or `IGNORE` without weather, route, or POI calls.
4. An emitted @bot slice initially exposes only
   `FAIRMEET_ONEBOT_PREVIEW_MESSAGES` recent messages. It also reports how many
   older messages remain available for that group and their oldest/newest
   timestamps.
5. If semantic interpretation is unsafe from the preview, the model emits the
   typed `READ_MORE` action. Each request prepends the next older timestamped
   page and starts another model pass. The model may repeat this while history
   remains, but `READ_MORE` cannot write memory or produce an outbound reply.
6. The emitted model call receives a new opaque `planning_context_id`, but this
   does not erase the group conversation.
7. After successful OneBot delivery, FairMeet's reply is retained with
   `role=assistant`. Failed or unacknowledged sends are not added as dialogue.
8. A subsequent @bot invocation starts with the latest messages from the same
   rolling group window. Older messages remain available for model-requested
   paging together with the participants' durable memories.
9. If the model determines that a separate topic or meal begins at a visible
   message, it emits `context_start_message_id`. Local code validates the ID,
   persists the soft boundary, and reruns the current request on that suffix.

Process restarts and window rotation are not part of the user interaction. The
model must infer a need for older context from ordinary discourse, references,
topic continuity, timestamps, and the task itself; users do not need to say
"history" or "before restart". For planning, older messages may establish an
explicitly continued meal, but unrelated old meals must not be merged into a
new plan solely because they are available.

For the live local pilot, each accepted allowlisted text message is appended to
a daily JSONL observation file. On each trigger, FairMeet reads older inbound
messages for that group from those files and makes them available to
`READ_MORE`. `FAIRMEET_ONEBOT_HISTORY_PATHS` can add JSON, JSONL, or tab-separated
TXT exports; it does not fetch unexported server-side QQ history. Raw OneBot
payloads and attachments are not stored.

Defaults are a 12-message preview, 50 messages per requested page, and at most
500 messages from the preceding 7 days. The immediate in-memory deque also
uses a 7-day age bound. These are configurable operational
bounds, not semantic rules about when a meal starts. For dining planning, the
prompt still requires explicit current-meal intent so an older meal is not
silently merged into a new one; history-oriented chat and summary requests may
use the older transcript directly.

## Stored memory

`SQLiteUserMemory` stores three categories:

- `location`
- `cuisine_preference`
- `dietary_restriction`

Each row contains an opaque memory ID, HMAC-derived participant key, value,
use count, first/last use time, and source. It does not contain raw QQ number,
group ID, message ID, or chat text. Location/preference/restriction values are
necessarily stored in clear text so they can be shown to the model and user;
the SQLite file is sensitive local application data and lives under the
Git-ignored `runs/` directory by default.

The identity secret comes from `FAIRMEET_MEMORY_IDENTITY_SECRET` and must be at
least 16 characters. Changing it makes existing identities unreachable; it is
not a database-encryption key.

## Model-visible representation

Before a DeepSeek request, live sender and message IDs are replaced by scoped
IDs. Only memories belonging to senders in the current slice are attached.
Locations are sorted by historical use count, then recency, and only the top
`FAIRMEET_MEMORY_LOCATION_CANDIDATES` are supplied.

The prompt requires confirmation when an origin comes only from memory. A
current explicit statement overrides memory. Memories never contain provider
route, weather, price, availability, or opening-hour facts.

## Mutation boundary

The model emits typed `UPSERT` or `DELETE` operations with current message
evidence. Local validation requires:

- the owner appears in the visible group context;
- every evidence message exists and was authored by that owner;
- categories and sources are allowlisted;
- deletions reference a currently visible memory owned by that participant;
- replaying the same evidence-bound operation is idempotent.

Thus an LLM performs semantic interpretation, while identity ownership and
mutation integrity remain deterministic. A third party cannot update another
participant's memory merely by talking about them.

## Current limitation

This milestone upgrades decision, clarification, response, and memory handling.
The compatibility runtime still executes area ranking through the existing
`PLAN` action and still has a legacy explicit-area restaurant API. Replacing
that API with the full iterative `planner -> tools -> planner` loop, including
cross-area restaurant comparison, remains the next integration step.
