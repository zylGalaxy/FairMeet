# FairMeet TravelMode-50 v0

## Purpose

TravelMode-50 is a frozen, synthetic extraction and routing-policy benchmark
for the Taxi-first feature. Luna Max supplied the schema, quotas, contextual
counterexamples, and validation invariants; the repository generator makes the
result deterministic and auditable. It is independent of FairMeet-Sim-1K and
requires no Amap or other network call.

The benchmark tests the rule that Taxi is selected from the active dining
context and the participant's own committed intent, not from a text match.
Every case contains all four counterexamples: a negated Taxi mention, a Taxi
question, a third-person Taxi statement, and a Taxi statement about another
trip. None is valid travel-mode evidence for the current meal.

## Frozen distribution

| Category | Dev | Validation | Test | Total |
| --- | ---: | ---: | ---: | ---: |
| All Metro | 20 | 5 | 5 | 30 |
| Explicit Taxi | 4 | 3 | 3 | 10 |
| Conditional Taxi | 3 | 1 | 1 | 5 |
| Metro to Taxi correction | 2 | 1 | 0 | 3 |
| Taxi to Metro correction | 1 | 0 | 1 | 2 |
| Total | 30 | 10 | 10 | 50 |

The seed is `20260823`. Surface templates, template-family namespaces, and
conversation-act sequences are isolated between the three splits.

## Labels and visibility

Rows use the existing Sim adapter contract. The model-visible projection has
only an opaque request token, reference time, trigger message ID, and messages.
`gold`, `hidden_space`, generation trace, category, split, schema version, and
sample identity remain scorer-only.

For each participant, the private label records:

- the resolved synthetic origin and Metro access state;
- `primary_mode`, optional `fallback_mode`, and `mode_policy`;
- message IDs that support the final mode and superseded IDs for corrections;
- time, Taxi price, and Taxi distance limits where applicable;
- the expected Transit or Driving provider and fairness burden dimensions.

Conditional Taxi is represented as `metro` primary, `taxi` fallback, and
`conditional` policy. It is deliberately distinct from a fixed Taxi choice.
Taxi-only synthetic origins retain coordinates while explicitly marking Metro
access unavailable.

## Reproduce and validate

```powershell
.venv\Scripts\python.exe scripts\generate_travelmode_50.py
.venv\Scripts\python.exe -m unittest tests.test_travelmode_dataset -v
```

The tests enforce exact quotas, unique IDs, manifest SHA-256 values, contextual
distractor rejection, evidence ownership, correction chronology, provider and
fairness labels, split isolation, label isolation, and byte-identical
regeneration. The generated content is synthetic and contains no live chat,
credential, API key, or live provider response.
