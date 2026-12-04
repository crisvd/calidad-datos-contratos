"""OpenLineage events (the open standard for data lineage), written as JSON lines.

Two sources:
  * from a dbt `manifest.json`: one START/COMPLETE pair per model, inputs = its parents, output = the model
  * from a quality run: a COMPLETE (or FAIL) event per contract with the dataset's schema, row count and a data-quality
    assertions facet (one assertion per check)
Any OpenLineage backend (Marquez, DataHub, OpenMetadata) can ingest the file. This module only produces the events and
validates their required shape; it does not run a backend.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

PRODUCER = "https://github.com/crisvd/calidad-datos-contratos"
SCHEMA_URL = "https://openlineage.io/spec/2-0-2/OpenLineage.json#/$defs/RunEvent"
NAMESPACE = "duckdb://lakehouse-chile"


class LineageError(ValueError):
    pass


def event(event_type: str, job: str, inputs: list[dict], outputs: list[dict], *, run_id: str | None = None, ts: datetime | None = None,
          run_facets: dict | None = None) -> dict:
    return {"eventType": event_type, "eventTime": (ts or datetime.now(timezone.utc)).isoformat(timespec="seconds"),
            "run": {"runId": run_id or str(uuid.uuid4()), "facets": run_facets or {}},
            "job": {"namespace": NAMESPACE, "name": job}, "inputs": inputs, "outputs": outputs, "producer": PRODUCER, "schemaURL": SCHEMA_URL}


def dataset(name: str, facets: dict | None = None) -> dict:
    return {"namespace": NAMESPACE, "name": name, "facets": facets or {}}


def validate(e: dict) -> None:
    """The fields every backend needs; a malformed event would be dropped silently by some of them."""
    for k in ("eventType", "eventTime", "run", "job", "producer", "schemaURL"):
        if k not in e:
            raise LineageError(f"missing {k}")
    if e["eventType"] not in ("START", "RUNNING", "COMPLETE", "ABORT", "FAIL", "OTHER"):
        raise LineageError(f"bad eventType {e['eventType']}")
    datetime.fromisoformat(e["eventTime"])
    uuid.UUID(e["run"]["runId"])
    if not e["job"].get("namespace") or not e["job"].get("name"):
        raise LineageError("job needs a namespace and a name")
    for d in e.get("inputs", []) + e.get("outputs", []):
        if not d.get("namespace") or not d.get("name"):
            raise LineageError("datasets need a namespace and a name")


def from_dbt_manifest(manifest_path: Path | str, ts: datetime | None = None) -> list[dict]:
    m = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    nodes = {**m["nodes"], **m.get("sources", {})}
    events = []
    for uid, node in sorted(m["nodes"].items()):
        if node["resource_type"] not in ("model", "seed"):
            continue
        parents = [p for p in m["parent_map"].get(uid, []) if p in nodes and nodes[p]["resource_type"] in ("model", "seed", "source")]
        inputs = [dataset(nodes[p]["name"]) for p in parents]
        out = dataset(node["name"], {"schema": {"_producer": PRODUCER, "_schemaURL": "https://openlineage.io/spec/facets/1-1-1/SchemaDatasetFacet.json",
                                                "fields": [{"name": c, "type": (meta.get("data_type") or "")} for c, meta in node.get("columns", {}).items()]}})
        rid = str(uuid.uuid5(uuid.NAMESPACE_URL, f"dbt/{uid}"))
        for t in ("START", "COMPLETE"):
            events.append(event(t, f"dbt.{node['name']}", inputs, [out], run_id=rid, ts=ts))
    for e in events:
        validate(e)
    return events


def from_quality_run(results, schemas: dict[str, list[tuple[str, str]]], row_counts: dict[str, int], ts: datetime | None = None) -> list[dict]:
    by_ds: dict[str, list] = {}
    for r in results:
        by_ds.setdefault(r.dataset, []).append(r)
    events = []
    for ds, rs in sorted(by_ds.items()):
        failed = [r for r in rs if r.status != "pass"]
        facets = {"schema": {"_producer": PRODUCER, "_schemaURL": "https://openlineage.io/spec/facets/1-1-1/SchemaDatasetFacet.json",
                             "fields": [{"name": n, "type": t} for n, t in schemas.get(ds, [])]},
                  "dataQualityMetrics": {"_producer": PRODUCER, "_schemaURL": "https://openlineage.io/spec/facets/1-0-2/DataQualityMetricsInputDatasetFacet.json",
                                         "rowCount": row_counts.get(ds)},
                  "dataQualityAssertions": {"_producer": PRODUCER, "_schemaURL": "https://openlineage.io/spec/facets/1-0-1/DataQualityAssertionsDatasetFacet.json",
                                            "assertions": [{"assertion": r.check, "success": r.status == "pass"} for r in rs]}}
        e = event("FAIL" if any(r.severity == "error" and r.status != "pass" for r in failed) else "COMPLETE", f"dq.contract.{ds}", [dataset(ds, facets)], [], ts=ts)
        validate(e)
        events.append(e)
    return events


def write(events: list[dict], path: Path | str) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8", newline="\n") as f:
        for e in events:
            f.write(json.dumps(e, ensure_ascii=False, sort_keys=True) + "\n")
