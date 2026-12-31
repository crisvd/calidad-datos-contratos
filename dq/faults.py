"""Fault injection: break a COPY of the warehouse in a specific, controlled way and see whether the contracts notice.

Every fault takes (connection, intensity, as_of) and mutates the tables in place (always on a temporary copy of the file).
`INTENSITIES` lists the levels tried; the evaluation reports the SMALLEST fault each check detects, which is the number that
tells you what the contracts can and cannot see.
"""
from __future__ import annotations

from datetime import date, timedelta

DAY = timedelta(days=1)


def _pick(frac: float) -> str:
    """A pseudo-random selection by KEY, so every run injects the same fault. Not by rowid: the physical order of the rows
    changes from one warehouse build to the next, and that made a borderline result (25% volume loss) random."""
    return f"(hash(indicator || '|' || cast(obs_date as varchar)) % 100000) < {int(frac * 100000)}"


def nulls(con, p, as_of):
    con.sql(f"update silver_indicator_values set value = null where {_pick(p)}")


def duplicates(con, n, as_of):
    con.sql(f"insert into silver_indicator_values select * from silver_indicator_values where indicator = 'dolar' order by obs_date desc limit {int(n)}")


def schema_rename(con, _, as_of):
    con.sql("alter table silver_indicator_values rename column value to val")


def schema_type(con, _, as_of):
    con.sql("alter table silver_indicator_values alter column value type varchar")


def schema_drop(con, _, as_of):
    con.sql("alter table silver_indicator_values drop column loaded_at")


def schema_add(con, _, as_of):
    con.sql("alter table silver_indicator_values add column source_note varchar")


def stale(con, days, as_of):
    cutoff = as_of - int(days) * DAY
    for t in ("silver_indicator_values", "fct_indicator_daily"):
        con.sql(f"delete from {t} where indicator = 'dolar' and obs_date > ?", params=[cutoff])


def volume_drop(con, frac, as_of):
    start = as_of - 30 * DAY
    # Exactly `frac` of the month: with about 20 rows, an independent draw per row would remove anything from 15% to 35%.
    days = [d for (d,) in con.sql("select distinct obs_date from silver_indicator_values where indicator = 'dolar' and obs_date > ? "
                                  "and obs_date <= ? order by hash(cast(obs_date as varchar))", params=[start, as_of]).fetchall()]
    lost = days[:round(frac * len(days))]
    for t in ("silver_indicator_values", "fct_indicator_daily"):
        con.sql(f"delete from {t} where indicator = 'dolar' and list_contains(?, obs_date)", params=[lost])


def out_of_range(con, n, as_of):
    con.sql(f"update silver_indicator_values set value = value * 10 where rowid in (select rowid from silver_indicator_values where indicator = 'dolar' and obs_date <= ? order by obs_date desc limit {int(n)})", params=[as_of])


def broken_reference(con, _, as_of):
    con.sql("delete from dim_indicator where code = 'euro'")


def volatility_shift(con, k, as_of):
    """The daily returns of the dollar become k times larger in the last 60 days (a change of regime, not a single bad value)."""
    start = as_of - 60 * DAY
    con.sql("update fct_indicator_daily set pct_change = pct_change * ? where indicator = 'dolar' and obs_date > ? and obs_date <= ?", params=[float(k), start, as_of])


def slow_drift(con, step_pct, as_of):
    """The dollar drifts by step_pct percent per day for the last 30 days: no single value looks wrong."""
    start = as_of - 30 * DAY
    con.sql("""update fct_indicator_daily set pct_change = pct_change + ?
               where indicator = 'dolar' and obs_date > ? and obs_date <= ?""", params=[float(step_pct), start, as_of])


# name -> (function, intensities, unit)
FAULTS = {
    "nulls_in_values": (nulls, [0.0005, 0.01, 0.1], "share of rows"),
    "duplicate_keys": (duplicates, [1, 5, 50], "rows"),
    "column_renamed": (schema_rename, [1], "-"),
    "column_type_changed": (schema_type, [1], "-"),
    "column_dropped": (schema_drop, [1], "-"),
    "column_added": (schema_add, [1], "-"),
    "stale_usd_series": (stale, [2, 5, 6, 10, 30], "days without data"),
    "usd_volume_drop": (volume_drop, [0.1, 0.25, 0.5, 0.75], "share of rows lost"),
    "value_out_of_range": (out_of_range, [1, 5], "rows x10"),
    "broken_reference": (broken_reference, [1], "-"),
    "volatility_shift": (volatility_shift, [1.5, 2, 3, 5], "volatility multiplier"),
    "slow_drift": (slow_drift, [0.05, 0.2, 0.5], "percent per day"),
}
