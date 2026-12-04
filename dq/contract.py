"""Data contracts: a YAML file per dataset saying what consumers may rely on. Validated before use (a typo in a contract
must not silently disable a check)."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator

TYPES = {"VARCHAR", "DATE", "TIMESTAMP", "DOUBLE", "BIGINT", "INTEGER", "BOOLEAN"}
SEVERITIES = ("error", "warn")

SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["dataset", "owner", "columns"],
    "properties": {
        "dataset": {"type": "string", "pattern": "^[a-z_][a-z0-9_]*$"},
        "owner": {"type": "string", "minLength": 3},
        "description": {"type": "string"},
        "columns": {"type": "object", "minProperties": 1, "propertyNames": {"pattern": "^[a-z_][a-z0-9_]*$"}, "additionalProperties": {
            "type": "object", "additionalProperties": False, "required": ["type"],
            "properties": {"type": {"enum": sorted(TYPES)}, "nullable": {"type": "boolean"}, "allowed": {"type": "array", "minItems": 1},
                           "min": {"type": "number"}, "max": {"type": "number"}}}},
        "allow_extra_columns": {"type": "boolean"},
        "keys": {"type": "array", "minItems": 1, "items": {"type": "string"}},
        "freshness": {"type": "object", "additionalProperties": False, "required": ["date_column", "allowance_days"],
                      "properties": {"date_column": {"type": "string"}, "group_by": {"type": "string"}, "severity": {"enum": list(SEVERITIES)},
                                     "allowance_days": {"type": "object", "required": ["default"], "additionalProperties": {"type": "integer", "minimum": 0}}}},
        "volume": {"type": "object", "additionalProperties": False, "required": ["date_column", "window_days"],
                   "properties": {"date_column": {"type": "string"}, "group_by": {"type": "string"}, "groups": {"type": "array", "items": {"type": "string"}},
                                  "window_days": {"type": "integer", "minimum": 1}, "severity": {"enum": list(SEVERITIES)}}},
        "distribution": {"type": "object", "additionalProperties": False, "required": ["column", "date_column", "window_days"],
                         "properties": {"column": {"type": "string"}, "date_column": {"type": "string"}, "group_by": {"type": "string"},
                                        "groups": {"type": "array", "items": {"type": "string"}}, "window_days": {"type": "integer", "minimum": 5},
                                        "bins": {"type": "integer", "minimum": 3, "maximum": 20}, "severity": {"enum": list(SEVERITIES)}}},
        "relationships": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["column", "to"],
                                                     "properties": {"column": {"type": "string"}, "to": {"type": "string", "pattern": "^[a-z_][a-z0-9_]*\\.[a-z_][a-z0-9_]*$"}}}},
        "rules": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["name", "sql"],
                                             "properties": {"name": {"type": "string", "pattern": "^[a-z_][a-z0-9_]*$"}, "sql": {"type": "string", "minLength": 10},
                                                            "severity": {"enum": list(SEVERITIES)}, "description": {"type": "string"}}}},
    },
}


class ContractError(ValueError):
    pass


@dataclass
class Contract:
    raw: dict
    path: str = ""

    @property
    def dataset(self) -> str:
        return self.raw["dataset"]

    @property
    def owner(self) -> str:
        return self.raw["owner"]

    def get(self, key, default=None):
        return self.raw.get(key, default)


def validate(raw: dict, where: str = "") -> None:
    errors = sorted(Draft202012Validator(SCHEMA).iter_errors(raw), key=lambda e: list(e.path))
    if errors:
        e = errors[0]
        raise ContractError(f"{where}: {'/'.join(str(p) for p in e.path) or '(root)'}: {e.message[:160]}")
    cols = raw["columns"]
    for key in raw.get("keys", []):
        if key not in cols:
            raise ContractError(f"{where}: key '{key}' is not a declared column")
    for section in ("freshness", "volume", "distribution"):
        spec = raw.get(section)
        if not spec:
            continue
        for field_name in ("date_column", "group_by", "column"):
            col = spec.get(field_name)
            if col and col not in cols:
                raise ContractError(f"{where}: {section}.{field_name} '{col}' is not a declared column")
    for rel in raw.get("relationships", []):
        if rel["column"] not in cols:
            raise ContractError(f"{where}: relationship column '{rel['column']}' is not a declared column")
    names = [r["name"] for r in raw.get("rules", [])]
    if len(set(names)) != len(names):
        raise ContractError(f"{where}: rule names must be unique")


def load_dir(directory: Path | str) -> list[Contract]:
    out, seen = [], set()
    for f in sorted(Path(directory).glob("*.yaml")):
        raw = yaml.safe_load(f.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ContractError(f"{f.name}: must contain one mapping")
        validate(raw, f.name)
        if raw["dataset"] in seen:
            raise ContractError(f"{f.name}: dataset {raw['dataset']} already has a contract")
        seen.add(raw["dataset"])
        out.append(Contract(raw, f.name))
    if not out:
        raise ContractError(f"no contracts found in {directory}")
    return out
