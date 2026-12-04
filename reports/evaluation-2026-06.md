# Contract evaluation

Baselines learned on **2020-01-06 to 2023-12-31**; false alarms replayed weekly on **2024-01-07 to 2026-11-29** (clean data, later period); fault detection measured as of **2026-06-30**.

## What the contracts catch

| Fault | Unit | Level | Detected | By |
|---|---|---:|:--:|---|
| nulls_in_values | share of rows | 0.0005 | **yes** | not_null.value |
| nulls_in_values | share of rows | 0.01 | **yes** | not_null.value |
| nulls_in_values | share of rows | 0.1 | **yes** | not_null.value |
| duplicate_keys | rows | 1 | **yes** | unique_key |
| duplicate_keys | rows | 5 | **yes** | unique_key |
| duplicate_keys | rows | 50 | **yes** | unique_key |
| column_renamed | - | 1 | **yes** | rule.within_declared_range, schema.columns_present, schema.no_unexpected_columns |
| column_type_changed | - | 1 | **yes** | rule.within_declared_range, schema.types |
| column_dropped | - | 1 | **yes** | schema.columns_present |
| column_added | - | 1 | **yes** | schema.no_unexpected_columns |
| stale_usd_series | days without data | 2 | no | - |
| stale_usd_series | days without data | 5 | no | - |
| stale_usd_series | days without data | 6 | **yes** | freshness[dolar] |
| stale_usd_series | days without data | 10 | **yes** | freshness[dolar] |
| stale_usd_series | days without data | 30 | **yes** | freshness[dolar], volume[dolar] |
| usd_volume_drop | share of rows lost | 0.1 | no | - |
| usd_volume_drop | share of rows lost | 0.25 | **yes** | volume[dolar] |
| usd_volume_drop | share of rows lost | 0.5 | **yes** | volume[dolar] |
| usd_volume_drop | share of rows lost | 0.75 | **yes** | freshness[dolar], volume[dolar] |
| value_out_of_range | rows x10 | 1 | **yes** | rule.within_declared_range |
| value_out_of_range | rows x10 | 5 | **yes** | rule.within_declared_range |
| broken_reference | - | 1 | **yes** | relationship.indicator->dim_indicator.code |
| volatility_shift | volatility multiplier | 1.5 | no | - |
| volatility_shift | volatility multiplier | 2 | no | - |
| volatility_shift | volatility multiplier | 3 | **yes** | distribution[dolar] |
| volatility_shift | volatility multiplier | 5 | **yes** | distribution[dolar] |
| slow_drift | percent per day | 0.05 | no | - |
| slow_drift | percent per day | 0.2 | no | - |
| slow_drift | percent per day | 0.5 | no | - |

Smallest level detected per fault: nulls_in_values: 0.0005; duplicate_keys: 1; column_renamed: 1; column_type_changed: 1; column_dropped: 1; column_added: 1; stale_usd_series: 6; usd_volume_drop: 0.25; value_out_of_range: 1; broken_reference: 1; volatility_shift: 3; slow_drift: never.

## False alarms on clean data (test period)

53 of 152 weekly as-of dates raised at least one error-level or volume/distribution alarm.

| Check | Alarms | First dates |
|---|---:|---|
| silver_indicator_values.freshness[ipc] | 42 | 2026-02-15, 2026-02-22, 2026-03-01 |
| fct_indicator_daily.distribution[dolar] | 6 | 2025-01-12, 2025-10-19, 2025-10-26 |
| fct_indicator_daily.distribution[libra_cobre] | 3 | 2025-08-31, 2025-09-07, 2025-09-14 |
| fct_indicator_daily.distribution[euro] | 2 | 2025-10-12, 2026-01-18 |
