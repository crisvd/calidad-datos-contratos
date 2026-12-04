"""Builds the real warehouse once per test run by running the lakehouse-chile project (landing the committed fixtures, then dbt)."""
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_CACHE: dict = {}


def lakehouse_path() -> Path:
    p = Path(os.environ.get("LAKEHOUSE_PATH", ROOT.parent / "lakehouse-chile"))
    if not (p / "ingest" / "bronze.py").is_file():
        raise RuntimeError(f"lakehouse-chile not found at {p}; set LAKEHOUSE_PATH")
    return p


def build() -> Path:
    """Returns the path of a freshly built warehouse.duckdb (cached for the whole process)."""
    if "db" in _CACHE:
        return _CACHE["db"]
    lh = lakehouse_path()
    tmp = tempfile.mkdtemp(prefix="dq_wh_")
    data = Path(tmp) / "data"
    env = {**os.environ, "LAKEHOUSE_DIR": str(data), "DBT_PROFILES_DIR": str(lh / "dbt_project"), "PYTHONPATH": str(lh)}
    code = ("from ingest.bronze import land_all; from ingest.sources import FixtureTransport, INDICATORS; from datetime import datetime, timezone; "
            f"from pathlib import Path; land_all(Path(r'{data}'), FixtureTransport(), INDICATORS, range(2019, 2027), now=datetime(2026, 12, 4, 12, tzinfo=timezone.utc))")
    subprocess.run([sys.executable, "-c", code], env=env, cwd=str(lh), check=True, capture_output=True)
    r = subprocess.run([sys.executable, "-m", "dbt.cli.main", "build", "--project-dir", str(lh / "dbt_project"), "--target-path", str(data / "dbt_target")],
                       env=env, cwd=str(lh), capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("the lakehouse build failed:\n" + r.stdout[-2000:])
    _CACHE["db"] = data / "warehouse.duckdb"
    _CACHE["manifest"] = data / "dbt_target" / "manifest.json"
    return _CACHE["db"]


def manifest() -> Path:
    build()
    return _CACHE["manifest"]
