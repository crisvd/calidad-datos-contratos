# calidad-datos-contratos — Data contracts, freshness, volume and drift checks, incidents and lineage, with a measurement of what they catch and how often they cry wolf

![CI](https://github.com/crisvd/calidad-datos-contratos/actions/workflows/ci.yml/badge.svg)
![DuckDB](https://img.shields.io/badge/DuckDB-2.0-yellow)
![Cost](https://img.shields.io/badge/runs%20at-%240-green)

🇪🇸 Resumen en español: [README.es.md](README.es.md)

> Part 3 of 3. Part 1: [lakehouse-chile](https://github.com/crisvd/lakehouse-chile) (the warehouse these contracts guard). Part 2: [orquestacion-datos](https://github.com/crisvd/orquestacion-datos).

## The problem

"We have data quality checks" is cheap to say. The useful questions are: *what exactly do consumers rely on? what would we catch, and what would we miss? how often do we alert for nothing? who is told, how fast, and what do they do first?* This project answers them with a **contract per dataset**, checks driven by it, a **baseline learned from a training period**, an **incident workflow**, **OpenLineage** events, and an evaluation that **injects faults and replays clean history** to measure detection and false alarms.

```text
 contracts/*.yaml ──► schema · not-null · allowed values · ranges · unique key · relationships · SQL rules · freshness · volume · distribution (PSI)
        │                              ▲
        │                  baselines/baseline.json  (learned on a training period, committed)
        ▼
   dq run ──► results ──► dq_state.duckdb: history + incidents (owner, channel, response time, "do this first"; auto-resolve)
        └────► OpenLineage events (schema + row counts + assertions per dataset)         dq lineage-dbt: the dbt manifest as lineage events
   dq evaluate ──► inject 12 kinds of fault at several intensities into a COPY of the warehouse  +  replay 152 weeks of clean later data
```

## A real finding first

Running the contracts on the real warehouse as of 2026-12-04 fails exactly one check: **`freshness[ipc]`: the CPI series is 368 days old.** The source (the public API) has not updated the monthly CPI since December 2025. Nothing in the pipeline "failed": the loads succeeded, the tests passed, the completeness mart looked fine (it cannot see data that stopped at the end). A freshness contract with a per-indicator allowance caught it, first on 2026-02-15 in the replay. It is not noise: it is the largest source of alarms (42 of the 53 flagged weeks) and is reported as a true positive.

## What the contracts catch (measured)

Warehouse = the real one from lakehouse-chile (11,179 observations). Baselines learned on **2020-01-06 to 2023-12-31**. Faults injected into a copy, as of **2025-06-30**; "detected" = a check fails that did not fail on the clean copy. Full table: [reports/evaluation.md](reports/evaluation.md).

| Fault (`name`) | Levels tried | Smallest level detected | By |
|----------------|--------------|-------------------------|----|
| `nulls_in_values` | 0.05%, 1%, 10% of rows | **0.05%** | `not_null` |
| `duplicate_keys` | 1, 5, 50 rows | **1 row** | `unique_key` |
| `column_renamed`, `column_type_changed`, `column_dropped` | 1 | **detected** | `schema.*` (error) |
| `column_added` | 1 | detected as a **warning** | `schema.no_unexpected_columns` (additive change) |
| `value_out_of_range` | 1, 5 values ×10 | **1 value** | `range` / declared-range rule |
| `broken_reference` | 1 | **detected** | `relationship` |
| `stale_usd_series` | 2, 5, 6, 10, 30 days without data | **6 days** (the allowance is 5) | `freshness` |
| `usd_volume_drop` | 10%, 25%, 50%, 75% of a month's rows | **50%** | `volume` |
| `volatility_shift` | daily returns ×1.5, 2, 3, 5 | **×5** (×3 on another date) | `distribution` (PSI) |
| `slow_drift` | +0.05%, +0.2%, +0.5% per day for 30 days | **never** | nothing sees it |

**What this says honestly.** Deterministic rules (null, key, schema, range, reference) catch the smallest fault. Statistical checks have a *minimum detectable size*, and it moves with the date: re-running with `--fault-as-of 2026-06-30` the volatility check detects ×3 instead of ×5 ([reports/evaluation-2026-06.md](reports/evaluation-2026-06.md)), because "normal" in a calm market is narrower than in a turbulent one. **A slow drift (+0.5% on each of the month's 20 business days, about 10% in total) is invisible** to every check here: no single value is wrong, no day is missing, and the return distribution shifts less than the training period's own regime changes. Catching it would need a comparison against an independent reference (another source, a reconciliation), not a better threshold.

## False alarms (replayed on a later period, clean data)

152 weekly as-of dates, 2024-01-07 to 2026-11-29. 53 raised an alarm, but:

| Alarm | Count | What it is |
|-------|------:|------------|
| `freshness[ipc]` | 42 | **True positive**: the real stalled CPI series |
| `distribution[dolar]` / `[libra_cobre]` / `[euro]` | 6 / 3 / 2 | **False alarms on clean data**: volatility regimes that differ from 2020–2023 (11 of 152 weeks, 7%); they are *warnings* |
| `volume` (any) | **0** | Never cried wolf |

The distribution check is the noisy one: the training period itself produced PSI up to 0.65 (the 2020 market stress), so the calibrated threshold is high (0.7–0.8), which is exactly why it only catches large regime changes. A tighter threshold would alarm more often on the real market. There is no setting that is both sensitive and quiet; this is the trade-off, measured.

## What is in it

| Feature | Detail |
|---------|--------|
| **Contracts** | YAML per dataset: columns (type, nullable, allowed, range), keys, freshness per group with allowances, volume window, distribution drift, relationships, SQL rules, owner. Validated before use: a typo in a contract cannot silently disable a check; identifiers are restricted |
| **No silent skips** | A check, or a single group, without a baseline *fails* (warn) with "run `dq baseline`"; a check or rule that cannot execute (missing or retyped column, missing table) is an `error` and the rest still run; an unreadable dataset stops the other checks and says so |
| **Time is an input** | `--as-of` lets history be replayed and tests ignore today's date |
| **Messages carry counts and key samples, never rows** | A failing uniqueness check shows `('a', 2026-01-01)`, not the values |
| **Incidents** | Failing error-level checks open one incident per dataset/check/group with owner, channel, response time and the first thing to do; the same failure is one incident seen again; it closes by itself when the check runs and passes, never because it did not run; warnings do not page |
| **OpenLineage** | Events with schema, row count and an assertions facet per dataset; the dbt manifest converted to START/COMPLETE events with parents as inputs; required fields validated |
| **Evaluation** | `dq evaluate`: fault injection plus clean replay, with a train/test split of time |

## Run it (free, local)

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt           # Windows: .venv\Scripts\pip
# the warehouse comes from lakehouse-chile (python -m ingest run there), e.g. ../lakehouse-chile/data/warehouse.duckdb
python -m dq contracts
python -m dq run --db ../lakehouse-chile/data/warehouse.duckdb --as-of 2025-12-31 --state dq_state.duckdb --lineage lineage/events.jsonl    # exit 0
python -m dq run --db ../lakehouse-chile/data/warehouse.duckdb --as-of 2026-12-04 --state dq_state.duckdb                                     # exit 1: the stalled CPI
python -m dq incidents --state dq_state.duckdb
python -m dq evaluate --db ../lakehouse-chile/data/warehouse.duckdb --report reports/evaluation.md
python -m dq lineage-dbt ../lakehouse-chile/data/dbt_target/manifest.json --out lineage/dbt.jsonl
pip install -r requirements-test.txt && python -m unittest discover -s tests                                                                     # 48 tests (~40 s)
```

## Limits

- **One warehouse, one source, 11k rows.** The fault matrix and the false-alarm rate are specific to this data; they show the *method* and the trade-offs, not universal numbers.
- **Faults are the ones I thought of.** A fault outside the list (a join that silently fans out, a unit change that stays in range) is not covered by this measurement. Slow drift is shown to be missed.
- **The baseline is a snapshot of "normal" up to 2023.** A real deployment re-baselines on a schedule and after known regime changes; here it is a committed file.
- **Severity is per check.** Freshness has one severity per contract, so a stale *monthly* series (a lag is normal) is an error here but only a warning in the orchestrator project. Splitting severity by group is the obvious next step.
- No lineage backend is run (Marquez/DataHub); the events are produced and validated, not ingested. No UI, no paging integration: routing records *who* and *how fast*, it does not page anyone.

## Documentation

[Decisions and findings](docs/DECISIONS.md) · [Runbook](docs/RUNBOOK.md) · [Configuration](docs/CONFIGURATION.md) · [Risk matrix](docs/risk-matrix.md) · [What companies ask](docs/enterprise-qa.md) · [Evaluation report](reports/evaluation.md) · [How AI was used](AI-USAGE.md)

## License

MIT
