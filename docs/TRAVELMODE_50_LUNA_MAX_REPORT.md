# TravelMode-50 Luna Max test baseline

Date: 2026-08-23

Dataset: FairMeet-TravelMode-50 v0, frozen `test` split (`10` cases, `30`
participant states)

Executor: one fresh `gpt-5.6-luna` sub-agent with `reasoning_effort=max`

Execution contract SHA-256:
`682FD25554B812E99EB7C2D6AD6119B451800CCF5998461C7D49261ABE44B762`

## Method

The existing Sim adapter exported only shuffled visible JSONL with opaque HMAC
request tokens. The executor received the ten visible rows and the public mode
and default-needs policy inline. It was explicitly forbidden from calling
tools, reading files, or requesting more context. It did not receive the
private token mapping, source rows, Gold, Hidden Space, category, split,
template metadata, or previous predictions.

The executor returned one strict JSON object per visible row. The first pass
was complete and schema-valid: ten unique exact tokens, no omissions, no
extras, and no retry or answer repair. The private scorer then evaluated
origin, mode policy, fallback, evidence ownership, needs, and derived provider
selection. Unlike the generic Sim scorer, it also counts unsupported Taxi
assumptions and missed Taxi intent.

Raw visible rows, private mappings, predictions, and machine-readable scores
remain under ignored `runs/travelmode-50-luna-max-20260823/`. Their audit hashes
for this run are:

| Artifact | SHA-256 |
| --- | --- |
| Visible JSONL | `47E5799957C1AD5FB5EA2C23D4DD9130B201032D47CF90F5E136AF97E099318E` |
| Predictions JSONL | `DF9FE9EE9BC226347B495C203482709924DA0E4E730C936B4456C216591763F4` |
| Score JSON | `72F3112671B164C18CC46135E9C81EBF9581F2775213BA7B9CA3E6C427F1EAAD` |

## Results

| Metric | Result |
| --- | ---: |
| Protocol completeness | 10 / 10 (100%) |
| Action exact | 10 / 10 (100%) |
| Whole-case exact | 10 / 10 (100%) |
| Participant set exact | 10 / 10 (100%) |
| Origin exact | 30 / 30 (100%) |
| Primary/fallback/policy exact | 30 / 30 (100%) |
| Evidence message IDs exact | 30 / 30 (100%) |
| Full travel object exact | 30 / 30 (100%) |
| Needs exact | 30 / 30 (100%) |
| Transit/Driving provider exact | 30 / 30 (100%) |
| Unsupported Taxi assumptions | 0 |
| Missed Taxi intents | 0 |

| Test category | Exact |
| --- | ---: |
| All Metro | 5 / 5 |
| Explicit Taxi | 3 / 3 |
| Conditional Taxi | 1 / 1 |
| Taxi to Metro correction | 1 / 1 |

The executor correctly rejected all four repeated distractor types: negated
Taxi, a Taxi question, third-person Taxi, and Taxi for an unrelated airport
trip. It also retained Taxi as a conditional fallback instead of turning it
into a fixed choice, and the Taxi-to-Metro correction used only the latest
evidence.

## API and measurement accounting

- Amap calls: `0`.
- Other external provider calls: `0`.
- Luna Max executor invocations: `1`.
- Protocol retries: `0`.
- Automatic QQ sends: `0`.
- Model token count, monetary cost, and instrumented executor latency are not
  exposed by the current Codex sub-agent interface, so this report does not
  invent them.

## Limitations and next check

This is a small, templated synthetic test split and must not be generalized to
real QQ acceptance. The frozen test split contains no Metro-to-Taxi correction
case; that category exists in dev and validation. Therefore the 100% whole-case
result does not establish bidirectional correction coverage by itself.

The next check is a label-isolated validation run, with explicit dispatch and
completion timestamps, to cover Metro-to-Taxi correction and produce an
observable wall-clock bound. Model-native token and monetary cost remain
unavailable unless the execution backend exposes usage metadata.
