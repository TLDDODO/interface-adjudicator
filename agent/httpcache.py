"""On-disk HTTP cache: sqlite, with a TTL, keyed on the normalised request.

Before this, the only caching anywhere was a single `lru_cache` in `agent/leakage.py`,
cleared at the start of every run, so each run re-fetched everything. UniProt sequences,
UniProt feature tables, PDBe entry lists and PubMed abstracts barely change between runs,
so a benchmark of 5 pairs x 3 runs repeated the same requests fifteen times over.

What is cached is the raw response body. Nothing here decides *whether* a response is
usable - callers parse it exactly as they did before, so a cached run and a live run take
the same code path.

  * key: sha256 of the normalised request (method, lowercased scheme and host, path, query
    parameters sorted, body). Two requests that differ only in parameter order share an
    entry.
  * TTL: per source, overridable with $HTTP_CACHE_TTL (seconds). An expired row is treated
    as a miss and replaced.
  * hit rate: `stats()` returns hits, misses, stores and the rate, overall and per source.
    `python -m agent.httpcache` prints it.
  * $HTTP_CACHE=off disables it entirely; every call then goes to the network.

Cache state lives in `results/http_cache.sqlite` ($HTTP_CACHE_PATH to move it). It holds
only public reference data - no keys, no prompts, no model output.
"""
from __future__ import annotations
import hashlib
import json
import os
import sqlite3
import threading
import time
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PATH = ROOT / "results" / "http_cache.sqlite"

# Reference data that moves slowly; PubMed shorter because new papers appear daily.
DEFAULT_TTL = {"UniProt": 7 * 24 * 3600, "PDBe": 7 * 24 * 3600, "PubMed": 24 * 3600}
FALLBACK_TTL = 24 * 3600

_lock = threading.Lock()
_stats: dict[str, dict[str, int]] = {}
_conn: sqlite3.Connection | None = None
_conn_path: str | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS responses (
    key        TEXT PRIMARY KEY,
    source     TEXT NOT NULL,
    url        TEXT NOT NULL,
    body       BLOB NOT NULL,
    stored_at  REAL NOT NULL,
    expires_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS responses_expires ON responses (expires_at);
"""


def enabled() -> bool:
    return os.environ.get("HTTP_CACHE", "on").strip().lower() not in ("off", "0", "false", "no")


def cache_path() -> Path:
    return Path(os.environ.get("HTTP_CACHE_PATH") or DEFAULT_PATH)


def ttl_for(source: str) -> float:
    override = os.environ.get("HTTP_CACHE_TTL")
    if override:
        try:
            return float(override)
        except ValueError:
            pass
    return DEFAULT_TTL.get(source, FALLBACK_TTL)


def _connect() -> sqlite3.Connection:
    """One connection per process, reopened if $HTTP_CACHE_PATH changes (the tests do)."""
    global _conn, _conn_path
    path = str(cache_path())
    if _conn is not None and _conn_path == path:
        return _conn
    if _conn is not None:
        try:
            _conn.close()
        except Exception:
            pass
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")     # concurrent readers while one writer commits
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(SCHEMA)
    conn.commit()
    _conn, _conn_path = conn, path
    return conn


def close() -> None:
    global _conn, _conn_path
    with _lock:
        if _conn is not None:
            try:
                _conn.close()
            finally:
                _conn, _conn_path = None, None


def normalise(url: str, method: str = "GET", body: bytes | str | None = None) -> str:
    """Canonical request string. Parameter order and host case do not change the key."""
    parts = urllib.parse.urlsplit(url)
    query = urllib.parse.urlencode(sorted(urllib.parse.parse_qsl(parts.query, keep_blank_values=True)))
    canonical = urllib.parse.urlunsplit(
        (parts.scheme.lower(), parts.netloc.lower(), parts.path, query, ""))
    if body is None:
        payload = ""
    elif isinstance(body, bytes):
        payload = body.decode("utf-8", "replace")
    else:
        payload = str(body)
    return f"{method.upper()} {canonical}\n{payload}"


def key(url: str, method: str = "GET", body: bytes | str | None = None) -> str:
    return hashlib.sha256(normalise(url, method, body).encode("utf-8")).hexdigest()


def _count(source: str, field: str) -> None:
    with _lock:
        _stats.setdefault(source, {"hits": 0, "misses": 0, "stores": 0})[field] += 1


def get(url: str, *, source: str, method: str = "GET", body=None) -> bytes | None:
    """The cached body, or None on a miss or an expired row. Counts the hit or miss."""
    if not enabled():
        _count(source, "misses")
        return None
    try:
        with _lock:
            row = _connect().execute(
                "SELECT body, expires_at FROM responses WHERE key = ?", (key(url, method, body),)
            ).fetchone()
    except Exception:
        _count(source, "misses")            # a broken cache must never break a run
        return None
    if row and row[1] > time.time():
        _count(source, "hits")
        return row[0]
    _count(source, "misses")
    return None


def put(url: str, data: bytes, *, source: str, method: str = "GET", body=None,
        ttl: float | None = None) -> None:
    if not enabled() or not data:
        return
    ttl = ttl_for(source) if ttl is None else ttl
    if ttl <= 0:
        return
    now = time.time()
    try:
        with _lock:
            conn = _connect()
            conn.execute(
                "INSERT OR REPLACE INTO responses (key, source, url, body, stored_at, expires_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (key(url, method, body), source, url, sqlite3.Binary(data), now, now + ttl))
            conn.commit()
    except Exception:
        return                              # a failed write is a cache miss next time, nothing more
    _count(source, "stores")


def purge_expired() -> int:
    try:
        with _lock:
            conn = _connect()
            n = conn.execute("DELETE FROM responses WHERE expires_at <= ?", (time.time(),)).rowcount
            conn.commit()
        return max(n, 0)
    except Exception:
        return 0


def entries() -> int:
    try:
        with _lock:
            return _connect().execute("SELECT COUNT(*) FROM responses").fetchone()[0]
    except Exception:
        return 0


def reset_stats() -> None:
    with _lock:
        _stats.clear()


def stats() -> dict:
    """Hits, misses, stores and the hit rate, overall and per source."""
    with _lock:
        by_source = {k: dict(v) for k, v in _stats.items()}
    hits = sum(v["hits"] for v in by_source.values())
    misses = sum(v["misses"] for v in by_source.values())
    looked_up = hits + misses
    for v in by_source.values():
        total = v["hits"] + v["misses"]
        v["hit_rate"] = round(v["hits"] / total, 6) if total else None
    return {"enabled": enabled(), "path": str(cache_path()),
            "hits": hits, "misses": misses, "lookups": looked_up,
            "stores": sum(v["stores"] for v in by_source.values()),
            "hit_rate": round(hits / looked_up, 6) if looked_up else None,
            "by_source": by_source, "entries": entries()}


def format_stats(s: dict | None = None) -> str:
    s = s or stats()
    rate = "n/a" if s["hit_rate"] is None else f"{s['hit_rate']:.1%}"
    head = (f"http cache {'on' if s['enabled'] else 'OFF'}: {s['hits']} hits / {s['lookups']} lookups "
            f"({rate}), {s['stores']} stored, {s['entries']} entries in {s['path']}")
    per = [f"  {src}: {v['hits']}/{v['hits'] + v['misses']} "
           f"({'n/a' if v['hit_rate'] is None else format(v['hit_rate'], '.1%')})"
           for src, v in sorted(s["by_source"].items())]
    return "\n".join([head] + per)


if __name__ == "__main__":
    print(format_stats())
    print(json.dumps(stats(), indent=2))
