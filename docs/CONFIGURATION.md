# Configuration

## Contract fields (`contracts/*.yaml`)

| Field | Meaning |
|-------|---------|
| `dataset`, `owner` | Table name (lower-case identifier) and the team accountable; the owner receives the incidents |
| `columns.<name>` | `type` (`VARCHAR DATE TIMESTAMP DOUBLE BIGINT INTEGER BOOLEAN`), `nullable` (default true), `allowed` (list), `min`, `max` |
| `allow_extra_columns` | If false (default) an undeclared column is reported as a warning |
| `keys` | Columns that must be unique together |
| `freshness` | `date_column`, optional `group_by`, `allowance_days: {default: n, <group>: n}`; a group with an allowance but no rows is stale; `severity` (default error) |
| `volume` | `date_column`, `window_days`, optional `group_by` and `groups`; compared with the baseline range; `severity` (default error) |
| `distribution` | `column`, `date_column`, `window_days` (≥ 5), optional `group_by`, `groups`, `bins` (3 to 20, default 5); PSI against the baseline; `severity` (default warn) |
| `relationships` | `{column, to: table.column}`: every non-null value must exist in the target |
| `rules` | `{name, sql, severity, description}`: the SQL returns the **violating** rows; any row is a failure |

## Baseline (`baselines/baseline.json`)

| Setting | Where | Default | Effect |
|---------|-------|---------|--------|
| training period | `dq baseline --from --until` | 2020-01-06 to 2023-12-31 weekly | Where "normal" is learned |
| `SLACK_REL`, `SLACK_ABS` | `dq/baseline.py` | 10%, 1 row | Widening of the training volume range |
| `PSI_MARGIN`, `PSI_FLOOR` | `dq/baseline.py` | 1.25, 0.10 | Distribution threshold = max(floor, margin × worst training PSI) |

## Routing and actions (`config/routing.yaml`)

`severity.error` and `severity.warn`: channel and response time in minutes. `actions`: the first thing to do per check family (`schema`, `not_null`, `unique_key`, `freshness`, `volume`, `distribution`, `relationship`, `rule`, `range`, `allowed_values`, `default`); a test checks that every family has an entry.

## Command line

`dq run --db FILE [--as-of DATE] [--state FILE] [--lineage FILE] [--json]` (exit 1 on an error-level failure, 2 on a broken contract) · `dq baseline` · `dq evaluate [--train-from --train-until --test-until --fault-as-of --report]` · `dq lineage-dbt MANIFEST --out FILE` · `dq incidents --state FILE [--resolve ID]` · `dq contracts`. `--contracts DIR` and `--baseline FILE` are global options.

## Fault injection (`dq/faults.py`)

`FAULTS` maps a name to (function, intensities, unit). Add one when a failure mode is new; the README table is checked against it by a test.
