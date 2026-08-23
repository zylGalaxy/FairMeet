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
