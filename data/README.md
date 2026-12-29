# data: deterministic synthetic seed

`aegean_seed.py` generates everything from seed `20261228`. All names are invented: vessels, engine makers, suppliers, part numbers, error codes and depots. `tests/unit/test_seed.py` checks determinism, a denylist of real names, referential integrity, the scenario fixtures and the wording variety.

| Content | Rows |
|---|---|
| suppliers / vessels / components / parts / substitutes | 8 / 12 / 16 / 36 / 5 |
| inventory (2 depots) | 72 |
| fault reports, with ground truth in `eval.fault_truth` | 1,000 (the approved pipeline cap) |

Scenario fixtures:

- **substitute:** `HP-4471` has no stock; its substitute `HP-4479` has 3;
- **race:** `BR-6620` has exactly 1;
- **exact code:** `STG-417` appears in only 4 reports, worded vaguely.

`load.py` loads it (see `db/README.md` for the order), rebuilds the AGE graph from the relational tables, drives the initial `ai.run()`, measures live intake latency (`bench/results/intake-latency-<date>.csv`) and scores extraction against the ground truth.

**Limitation:** the transcripts come from templates with synonym and phrase variation (1,000 distinct texts and over 50 distinct openings), not from real speech. Clustering and extraction accuracy on real transcripts will differ.
