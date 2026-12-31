# Decisions and findings

## Decisions

| Decision | Why |
|----------|-----|
| **A contract per dataset, in YAML, validated on load** | Consumers need a written promise; a typo in it must fail loudly (identifier patterns, key and column cross-references, unique rule names) |
| **Checks are driven by the contract, not hard-coded per table** | Adding a dataset is adding a file; the same engine and tests apply |
| **Baselines learned from a training period and committed** | "Normal" is measured, and a change to it is a reviewed diff. Volume bounds = training range ± 10%; distribution threshold = 1.25 × the worst PSI of training (floor 0.10) |
| **Train on the past, measure on the later period** | A threshold tuned on the data it is judged on always looks good |
| **No silent skips** | A missing baseline is a failing warning, a check or rule that cannot run is an `error`, an unreadable dataset stops the rest and says so. A check that cannot run must never look like a check that passed |
| **`as_of` is an input** | History can be replayed week by week from one table without snapshots, and tests do not depend on today |
| **Deterministic rules for what can be exact; statistics only for what cannot** | Null, key, schema and range violations are facts. Volume and distribution are probabilities with a minimum detectable size, and the evaluation says what it is |
| **PSI on the *returns*, not the levels** | Levels trend (the UF always rises), so a level distribution always drifts; returns are roughly stationary |
| **Fault detection = a new failing (dataset, check, group) vs the clean copy** | The clean warehouse already fails the CPI freshness check at later dates; comparing signatures keeps a pre-existing failure from hiding a new one |
| **Messages carry counts and key samples, never rows** | A quality alert must not become a second copy of the data |
| **Incidents deduplicate and auto-resolve** | One incident per (dataset, check, group), "seen again" instead of a new ticket per run, closed when the check runs and passes. A check that did not run leaves its incident open: until December 2026 a missing table closed them all |
| **Additive schema changes are a warning, removals and type changes are errors** | A new column rarely breaks a consumer; a missing or retyped one does |
| **OpenLineage as the lineage format** | An open standard any backend ingests; the dbt manifest already knows the graph, so converting it costs nothing |

## Findings

1. **The CPI series on the source stopped in December 2025.** The only error on the real warehouse as of 2026-12-04. Nothing "failed": loads, dbt tests and the completeness mart were all green. This is the case freshness contracts exist for.
2. **A wrong allowance produced a permanent warning in the orchestrator project.** Running the freshness check, the UTM (a monthly series dated the first of the month) was "3 days old, allowed 0" every day. Its allowance is now 31 days in both projects. An alert that is always on teaches people to ignore alerts.
3. **Statistical checks have a minimum detectable size, and it depends on the date.** Volatility change: ×5 detected as of 2025-06-30, ×3 as of 2026-06-30. Volume loss: 50% on both dates (an earlier version said 25% on the second one: the injector chose rows by physical position, which changes with every build, so it removed 3 to 7 rows instead of 5; found when a CI rerun failed). "Normal" is wider in a turbulent period.
4. **Nothing sees a slow drift.** +0.5% on each of the 20 business days of a month moves the series about 10% with no wrong value and no missing day; the shift in the returns is smaller than the training period's own regime changes. Detection needs an independent reference, not a better threshold.
5. **The distribution check is the noisy one.** Training itself produced PSI up to 0.65 (the 2020 stress), so the threshold is 0.7–0.8; on clean later data it still cried wolf in 11 of 152 weeks (7%) because later volatility regimes differ. Sensitive and quiet cannot both be had with one threshold.
6. **Volume never cried wolf** on clean later data (0 of 152): count windows over business days are stable once the range is widened by 10%.
7. **The orchestrator and the contracts disagree about a stale monthly series.** The orchestrator project treats it as a warning; the contract (one severity per check) as an error. The IPC stall would not have paged there. Per-group severity is the fix.
8. **Detection of a deterministic fault is binary** (0.05% nulls is as visible as 10%), which is why the matrix has "never" only for the statistical and the drift faults.
9. **The contracts needed the real warehouse to be honest.** Tests build it by running the lakehouse project (landing the committed snapshot, then dbt) once per run, so the measured numbers are reproducible and tied to a specific dataset.

## Not done

Per-group severities; automatic re-baselining; seasonality-aware volume baselines; a reference-comparison check (needed for slow drift); anomaly detection by a model; a lineage backend; paging; column-level lineage; contracts as dbt tests (they overlap with dbt's: here they are the consumer-facing promise, independent of how the table is built).
