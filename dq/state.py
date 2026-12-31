"""History and incidents.

Every run is recorded (so you can see a check flip from pass to fail, and when). A failing ERROR-severity signature opens an
incident for the dataset's owner, routed by severity; the incident closes by itself when the check runs again and passes (a check
that did not run, or could not, proves nothing: the incident stays open). A signature that
keeps failing does not open a new incident every run: it is the same incident, seen again.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import duckdb
import yaml

from .engine import Result

ROOT = Path(__file__).resolve().parent.parent


def load_routing(path: Path | None = None) -> dict:
    return yaml.safe_load((path or ROOT / "config" / "routing.yaml").read_text(encoding="utf-8"))


def action_for(check: str, routing: dict) -> str:
    for prefix, text in routing["actions"].items():
        if check == prefix or check.startswith(prefix + "."):
            return text
    return routing["actions"]["default"]


def subjects(r: Result) -> list[str | None]:
    return list(r.observed) if isinstance(r.observed, dict) and r.check in ("freshness", "volume", "distribution") and r.status == "fail" else [None]


class State:
    def __init__(self, path: str | Path, routing: dict | None = None):
        self.db = duckdb.connect(str(path))
        self.routing = routing or load_routing()
        self.db.sql("""
            create table if not exists dq_runs (run_id varchar, ts timestamp, as_of date, checks integer, failing integer);
            create table if not exists dq_results (run_id varchar, dataset varchar, check_name varchar, status varchar, severity varchar, observed varchar, detail varchar);
            create table if not exists dq_incidents (incident_id varchar primary key, dataset varchar, check_name varchar, subject varchar, severity varchar, owner varchar,
                                                     channel varchar, response_minutes integer, opened_at timestamp, last_seen timestamp, runs_failing integer,
                                                     status varchar, resolved_at timestamp, action varchar, detail varchar);
        """)

    def record(self, results: list[Result], owners: dict[str, str], as_of, now: datetime | None = None) -> dict:
        now = now or datetime.now(timezone.utc)
        run_id = hashlib.sha256(f"{now.isoformat()}{len(results)}".encode()).hexdigest()[:12]
        failing = [r for r in results if r.status != "pass"]
        self.db.execute("insert into dq_runs values (?,?,?,?,?)", [run_id, now.replace(tzinfo=None), as_of, len(results), len(failing)])
        for r in results:
            self.db.execute("insert into dq_results values (?,?,?,?,?,?,?)", [run_id, r.dataset, r.check, r.status, r.severity, json.dumps(r.observed, default=str)[:500], r.detail[:500]])
        seen: set[str] = set()
        opened, resolved = 0, 0
        for r in failing:
            if r.severity != "error" and r.status != "error":
                continue
            for s in subjects(r):
                iid = hashlib.sha256(f"{r.dataset}|{r.check}|{s}".encode()).hexdigest()[:10]
                seen.add(iid)
                route = self.routing["severity"][r.severity if r.status != "error" else "error"]
                row = self.db.execute("select status from dq_incidents where incident_id = ?", [iid]).fetchall()
                if row and row[0][0] == "open":
                    self.db.execute("update dq_incidents set last_seen = ?, runs_failing = runs_failing + 1, detail = ? where incident_id = ?", [now.replace(tzinfo=None), r.detail[:500], iid])
                else:
                    if row:
                        self.db.execute("delete from dq_incidents where incident_id = ?", [iid])
                    self.db.execute("insert into dq_incidents values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                    [iid, r.dataset, r.check, s, r.severity, owners.get(r.dataset, "unassigned"), route["channel"], route["response_minutes"],
                                     now.replace(tzinfo=None), now.replace(tzinfo=None), 1, "open", None, action_for(r.check, self.routing), r.detail[:500]])
                    opened += 1
        ran = {(r.dataset, r.check) for r in results if r.status != "error"}
        ran |= {(ds, "schema") for ds, check in ran if check.startswith("schema.")}      # `schema` itself only appears when the table cannot be read
        for iid, ds, check in self.db.execute("select incident_id, dataset, check_name from dq_incidents where status = 'open'").fetchall():
            if iid not in seen and (ds, check) in ran:
                self.resolve(iid, now)
                resolved += 1
        return {"run_id": run_id, "checks": len(results), "failing": len(failing), "incidents_opened": opened, "incidents_resolved": resolved}

    def resolve(self, iid: str, now: datetime | None = None) -> bool:
        """Also the way to close by hand an incident whose check no longer exists. False if there is no such open incident."""
        ts = (now or datetime.now(timezone.utc)).replace(tzinfo=None)
        return bool(self.db.execute("update dq_incidents set status = 'resolved', resolved_at = ? where incident_id = ? and status = 'open' returning 1", [ts, iid]).fetchall())

    def open_incidents(self) -> list[dict]:
        cols = ["incident_id", "dataset", "check_name", "subject", "severity", "owner", "channel", "response_minutes", "opened_at", "runs_failing", "action", "detail"]
        rows = self.db.execute(f"select {', '.join(cols)} from dq_incidents where status = 'open' order by opened_at, dataset").fetchall()
        return [dict(zip(cols, r)) for r in rows]

    def history(self, dataset: str, check: str) -> list[tuple]:
        return self.db.execute("select r.ts, x.status from dq_results x join dq_runs r using (run_id) where dataset = ? and check_name = ? order by r.ts", [dataset, check]).fetchall()

    def close(self) -> None:
        self.db.close()
