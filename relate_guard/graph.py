"""Opening the single-file Relate store and running named Cypher queries."""
from __future__ import annotations

import os
import time
import re
from pathlib import Path

import relate

ROOT = Path(__file__).resolve().parents[1]
QUERY_DIR = ROOT / "queries"
DEFAULT_STORE = ROOT / "store" / "code_impact.rl"


def store_path(override: str | None = None) -> Path:
    return Path(override or os.environ.get("RELATE_GUARD_STORE") or DEFAULT_STORE)


def connect(path: Path | str | None = None, read_only: bool = True, wait_s: float | None = None):
    """Open the store in-process. Analysis commands use read_only=True so an
    agent can never mutate the graph while triaging.

    A single-file store has one writer at a time, and while it is open for
    writing even readers get `storage locked`. Several agents (each with its own
    hook process) share the store, so every connection is short-lived and we
    retry with backoff here: Relate serializes the agents, we just wait our turn."""
    target = str(store_path(path) if path is None else path)
    if wait_s is None:
        wait_s = float(os.environ.get("RELATE_GUARD_LOCK_WAIT_S", "15"))
    deadline, delay = time.monotonic() + wait_s, 0.02
    while True:
        try:
            return relate.connect(target, read_only=read_only)
        except relate.OperationalError as exc:
            if "locked" not in str(exc) or time.monotonic() > deadline:
                raise
            time.sleep(delay)
            delay = min(delay * 2, 0.5)


def transact(work, path: Path | str | None = None, wait_s: float | None = None):
    """Run `work(db)` as ONE write transaction and commit it; returns (result, bookmark).

    Opening a single-file store can succeed while another agent's process is idle;
    the file lock is taken at the first write. So under contention the *whole* unit
    of work is retried (fresh connection, fresh reads), never half of it. Relate
    serializes the writers; this loop just waits its turn."""
    if wait_s is None:
        wait_s = float(os.environ.get("RELATE_GUARD_LOCK_WAIT_S", "15"))
    deadline, delay = time.monotonic() + wait_s, 0.02
    while True:
        db = connect(path, read_only=False, wait_s=max(0.0, deadline - time.monotonic()))
        try:
            db.autocommit = False
            result = work(db)
            return result, db.commit()
        except relate.OperationalError as exc:
            try:
                db.rollback()
            except Exception:
                pass
            if "locked" not in str(exc) or time.monotonic() > deadline:
                raise
        finally:
            db.close()
        time.sleep(delay)
        delay = min(delay * 2, 0.5)


def rows(db, cypher: str, params: dict | None = None) -> list[dict]:
    return [dict(r) for r in db.execute(cypher, params or {})]


def load_query(name: str) -> str:
    """Query text of queries/<name>.cypher (trailing ';' removed for the Python driver)."""
    return (QUERY_DIR / f"{name}.cypher").read_text(encoding="utf-8").rstrip().rstrip(";")


def run_named(db, name: str, params: dict | None = None) -> list[dict]:
    return rows(db, load_query(name), params)


def query_meta(name: str) -> dict:
    """Read the `// key: value` header lines of a .cypher file."""
    meta = {}
    for line in load_query(name).splitlines():
        m = re.match(r"^//\s*(\w+):\s*(.*)$", line)
        if not m:
            if line.strip() and not line.startswith("//"):
                break
            continue
        meta[m.group(1)] = m.group(2).strip()
    return meta


def list_queries() -> list[str]:
    return sorted(p.stem for p in QUERY_DIR.glob("*.cypher"))
