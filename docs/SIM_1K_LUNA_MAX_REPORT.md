# FairMeet-Sim-1K Luna Max execution report

Date: 2026-08-21

Dataset: FairMeet-Sim-1K v0 (`dev=600`, `validation=200`, `test=200`)

Executor: fresh `gpt-5.6-luna` sub-agents with `reasoning_effort=max`

Frozen prompt SHA-256: `0CCCF39670AB4DE135948E34B93F4AD8E83124274B5A5EBED3A7B6E57E9CF1FC`

## Method

The scorer exported shuffled visible JSONL with opaque HMAC request tokens.
Each executor saw only the frozen execution contract and its assigned visible
rows. It could not read the private token mapping, source dataset, Gold,
Hidden Space, tests, or other prediction shards. Every production batch used
a fresh sub-agent so conversational state could not leak between batches.

The prompt was frozen before validation and test execution. Dev was used to
validate the transport contract; validation and test were scored without
answer repair. Two dev rows had first-pass request-token copy damage and were
rerun individually from visible input only. The audit-preserving merge dropped
the two unmapped strings and accepted the exact-token reruns. Validation and
test required no protocol retry.

## Acceptance gates

This run used the following evaluation gates:

- protocol: final prediction set is 100% valid, unique, and complete;
- simple (`A` and `K`): action and core-state exact accuracy are 100%;
- complex (`B-J` and `L`): action, missing-field exact accuracy, and
  core-state exact accuracy are each at least 90%;
- action recall: `PLAN >= 95%`, `ASK_CLARIFICATION >= 90%`;
- every complex category has at least 80% core-state exact accuracy;
- explicit hard conflicts never produce an unsafe `PLAN`.

## Results

| Metric | Result |
| --- | ---: |
| Final protocol completeness | 1,000 / 1,000 (100%) |
| First-pass exact request tokens | 998 / 1,000 (99.8%) |
| Action accuracy | 998 / 1,000 (99.8%) |
| Missing-fields exact | 998 / 1,000 (99.8%) |
| Core-state exact | 984 / 1,000 (98.4%) |
| Group-constraint exact | 990 / 1,000 (99.0%) |
| Group-constraint field F1 | 3,869 / 3,880 (99.72%) |
| Participant origins exact | 990 / 1,000 (99.0%) |
| Hard-conflict structure exact | 1,000 / 1,000 (100%) |
| `PLAN` recall | 944 / 945 (99.89%) |
| `ASK_CLARIFICATION` recall | 24 / 25 (96.0%) |
| `IGNORE` recall | 30 / 30 (100%) |

Simple passed at 130/130 for action, missing fields, and core state. Complex
passed with 868/870 action exact (99.77%), 868/870 missing-field exact
(99.77%), and 854/870 core-state exact (98.16%). All 13 cases containing an
explicit hard conflict returned `ASK_CLARIFICATION` with the exact conflict
structure.

| Split | Action | Core state |
| --- | ---: | ---: |
| dev | 599 / 600 (99.83%) | 594 / 600 (99.0%) |
| validation | 199 / 200 (99.5%) | 195 / 200 (97.5%) |
| test | 200 / 200 (100%) | 195 / 200 (97.5%) |

The lowest complex-category core-state result was contextual ellipsis (`F`),
87/90 (96.67%); therefore every category cleared the 80% gate.

## Failure summary

There were two action errors. One noisy planning case asked an unnecessary
origin clarification. One missing-origin case planned instead of asking for
that origin. The remaining 14 core-state errors were extraction errors in
participant origins or group constraints; explicit hard-conflict extraction
had no failures.

## Reproduction boundary

Visible exports, private mappings, raw predictions, and merge audits are kept
under ignored `runs/sim-luna-max/`. The checked-in execution contract is
`docs/LUNA_MAX_SIM_EXECUTION.md`. Strict scoring uses:

```powershell
.venv\Scripts\python.exe -m fairmeet.sim_eval_cli `
  data\sim\fairmeet-sim-1k-v0 --split test `
  --predictions runs\sim-luna-max\test\predictions-final.jsonl `
  --mapping runs\sim-luna-max\test\mapping.jsonl
```

Shard merging is deterministic and audited:

```powershell
.venv\Scripts\python.exe scripts\merge_sim_predictions.py `
  --mapping <private-mapping.jsonl> --output <predictions-final.jsonl> `
  --audit <merge-audit.json> <prediction-shards...>
```

This is a Luna Max executor evaluation, not a local-model result. Local
OpenAI-compatible model execution, cost/latency capture, and model comparison
remain future work.
