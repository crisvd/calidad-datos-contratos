"""CLI.

  python -m dq run --db warehouse.duckdb [--as-of 2026-12-04] [--state dq_state.duckdb] [--lineage lineage/events.jsonl]   exit 1 if an error-level check fails
  python -m dq baseline --db warehouse.duckdb --from 2020-01-06 --until 2023-12-31                                        learn "normal" from a training period
  python -m dq evaluate --db warehouse.duckdb [--report reports/evaluation.md]                                            what the contracts catch and how often they cry wolf
  python -m dq lineage-dbt path/to/manifest.json --out lineage/dbt.jsonl
  python -m dq incidents --state dq_state.duckdb [--resolve ID]
  python -m dq contracts                                                                                                 validate the contract files
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path

import duckdb

from . import baseline as bl
from . import evaluate as ev
from . import lineage
from .contract import ContractError, load_dir
from .engine import failing, run
from .state import State

ROOT = Path(__file__).resolve().parent.parent


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="dq")
    p.add_argument("--contracts", default=str(ROOT / "contracts"))
    p.add_argument("--baseline", default=str(ROOT / "baselines" / "baseline.json"))
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--db", required=True)
    r.add_argument("--as-of", default=None)
    r.add_argument("--state", default=None)
    r.add_argument("--lineage", default=None)
    r.add_argument("--json", action="store_true")
    b = sub.add_parser("baseline")
    b.add_argument("--db", required=True)
    b.add_argument("--from", dest="start", required=True)
    b.add_argument("--until", required=True)
    e = sub.add_parser("evaluate")
    e.add_argument("--db", required=True)
    e.add_argument("--train-from", default="2020-01-06")
    e.add_argument("--train-until", default="2023-12-31")
    e.add_argument("--test-until", default="2026-11-29")
    e.add_argument("--fault-as-of", default="2025-06-30")
    e.add_argument("--report", default=None)
    l = sub.add_parser("lineage-dbt")
    l.add_argument("manifest")
    l.add_argument("--out", required=True)
    i = sub.add_parser("incidents")
    i.add_argument("--state", required=True)
    i.add_argument("--resolve", metavar="ID", help="close by hand an incident whose check was removed from the contract")
    sub.add_parser("contracts")
    a = p.parse_args(argv)

    try:
        contracts = load_dir(a.contracts)
    except ContractError as ex:
        print(f"contract error: {ex}", file=sys.stderr)
        return 2
    if a.cmd == "contracts":
        for c in contracts:
            print(f"ok  {c.dataset}  (owner {c.owner})")
        return 0
    if a.cmd == "lineage-dbt":
        events = lineage.from_dbt_manifest(a.manifest)
        Path(a.out).unlink(missing_ok=True)
        lineage.write(events, a.out)
        print(f"wrote {len(events)} OpenLineage events to {a.out}")
        return 0
    if a.cmd == "incidents":
        st = State(a.state)
        if a.resolve and not st.resolve(a.resolve):
            print(f"no open incident {a.resolve}", file=sys.stderr)
        inc = st.open_incidents()
        for x in inc:
            print(f"{x['incident_id']} [{x['severity'].upper()}] {x['dataset']}.{x['check_name']}{'[' + x['subject'] + ']' if x['subject'] else ''}  owner {x['owner']}  channel {x['channel']}  "
                  f"respond within {x['response_minutes']} min  failing for {x['runs_failing']} run(s)\n   what: {x['detail']}\n   do:   {x['action']}")
        print(f"{len(inc)} open incident(s)")
        st.close()
        return 1 if any(x["severity"] == "error" for x in inc) else 0
    con = duckdb.connect(a.db, read_only=(a.cmd != "baseline"))
    if a.cmd == "baseline":
        base = bl.learn(con, contracts, bl.as_of_dates(date.fromisoformat(a.start), date.fromisoformat(a.until)))
        bl.save(base, a.baseline)
        print(f"baseline written to {a.baseline} ({base['as_of_samples']} as-of dates, {a.start} to {a.until})")
        return 0
    if a.cmd == "evaluate":
        base = bl.load(a.baseline)
        train = (date.fromisoformat(a.train_from), date.fromisoformat(a.train_until))
        test = (date(train[1].year + 1, 1, 7), date.fromisoformat(a.test_until))
        con.close()
        matrix = ev.detection_matrix(Path(a.db), contracts, base, date.fromisoformat(a.fault_as_of))
        replay = ev.false_alarm_replay(Path(a.db), contracts, base, test[0], test[1])
        md = ev.render(matrix, replay, train, test)
        print(md)
        if a.report:
            Path(a.report).write_text(md, encoding="utf-8", newline="\n")
        return 0
    base = bl.load(a.baseline) if Path(a.baseline).is_file() else None
    as_of = date.fromisoformat(a.as_of) if a.as_of else date.today()
    results = run(con, contracts, as_of, base)
    if a.json:
        print(json.dumps([x.to_dict() for x in results], indent=1, default=str))
    else:
        for x in failing(results):
            print(f"{x.severity.upper():5} {x.status:5} {x.dataset}.{x.check}  {x.detail}")
        print(f"{len(results)} checks, {len(failing(results))} not passing ({len(failing(results, 'error'))} at error level)")
    if a.state:
        st = State(a.state)
        summary = st.record(results, {c.dataset: c.owner for c in contracts}, as_of, datetime.now())
        print(json.dumps(summary))
        st.close()
    if a.lineage:
        lost = {x.dataset for x in results if x.check == "schema"}           # emitted only when the table cannot be read
        readable = [c for c in contracts if c.dataset not in lost]
        schemas = {c.dataset: [(r[0], r[1]) for r in con.sql(f"describe {c.dataset}").fetchall()] for c in readable}
        counts = {c.dataset: con.sql(f"select count(*) from {c.dataset}").fetchall()[0][0] for c in readable}
        lineage.write(lineage.from_quality_run(results, schemas, counts), a.lineage)
    con.close()
    return 1 if failing(results, "error") else 0
