# FairMeet simulated evaluation data

`fairmeet-sim-1k-v0/` is a deterministic, fully synthetic dataset generated
from the two specifications in `docs/datasets/`. It contains no raw QQ export,
credentials, live user location, or live Amap response.

Files:

- `dev.jsonl`: 600 conversation windows.
- `validation.jsonl`: 200 conversation windows.
- `test.jsonl`: 200 conversation windows.
- `manifest.json`: quotas, seed, file hashes, and schema version.

Each JSONL row contains the visible messages, a Hidden Space ground truth,
Gold labels, category/noise metadata, and the pre-surface conversation acts.
The split uses disjoint template-family namespaces.
The manifest also records the noise-ratio denominator, evidence-age target,
correction mix, and split-isolation policy used by semantic validation.

Regenerate and validate from the repository root:

```powershell
.venv\Scripts\python.exe scripts\generate_fairmeet_sim_1k.py
```

The default seed is `20260820`. Synthetic place names use an offline fixture
mapping to canonical stations, so generation performs zero network calls.

`fairmeet-travelmode-50-v0/` is a separate, deterministic travel-mode
evaluation set. It reuses the Sim JSONL boundary but does not modify or append
to the frozen Sim-1K files. Its 50 cases cover all-Metro, explicit Taxi,
conditional Taxi, Metro-to-Taxi correction, and Taxi-to-Metro correction.
Every case includes negation, question, third-person, and unrelated-trip Taxi
mentions so a keyword-only extractor cannot satisfy the labels.

Regenerate it with:

```powershell
.venv\Scripts\python.exe scripts\generate_travelmode_50.py
```

The default seed is `20260823`. See
`docs/TRAVELMODE_50_DATASET.md` for quotas, private labels, and acceptance
checks.
