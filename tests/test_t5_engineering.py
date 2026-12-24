"""T5 - engineering base: on-disk cache, retrying fetch, bounded concurrency, and
degradation under network failure.
"""
import asyncio
import http.client
import io
import json
import socket
import threading
import time
import urllib.error
from pathlib import Path

import pytest

from agent import benchmark, cases, error_injection, httpcache, net

ROOT = Path(__file__).resolve().parent.parent


# --- the cache ---------------------------------------------------------------------------
def test_the_test_cache_is_not_the_repository_cache(http_cache):
    """A test must never read or write results/http_cache.sqlite: a fixture body stored
    under a real URL would be served to a later real run as if it were real data."""
    assert Path(httpcache.cache_path()) == http_cache
    assert httpcache.cache_path() != httpcache.DEFAULT_PATH


def test_a_stored_body_is_served_back():
    url = "https://rest.uniprot.org/uniprotkb/P00000.fasta"
    assert httpcache.get(url, source="UniProt") is None
    httpcache.put(url, b">sp|P00000\nMACDEF", source="UniProt")
    assert httpcache.get(url, source="UniProt") == b">sp|P00000\nMACDEF"


def test_parameter_order_and_host_case_do_not_change_the_key():
    a = "https://www.ebi.ac.uk/pdbe/search/pdb/select?q=x&rows=5"
    b = "https://WWW.EBI.AC.UK/pdbe/search/pdb/select?rows=5&q=x"
    assert httpcache.key(a) == httpcache.key(b)
    httpcache.put(a, b"body", source="PDBe")
    assert httpcache.get(b, source="PDBe") == b"body"


def test_a_different_query_is_a_different_entry():
    base = "https://rest.uniprot.org/uniprotkb/P1.json"
    httpcache.put(base + "?fields=a", b"A", source="UniProt")
    assert httpcache.get(base + "?fields=b", source="UniProt") is None


def test_an_expired_entry_is_a_miss():
    url = "https://eutils.ncbi.nlm.nih.gov/x"
    httpcache.put(url, b"old", source="PubMed", ttl=0.01)
    assert httpcache.get(url, source="PubMed") == b"old"
    time.sleep(0.05)
    assert httpcache.get(url, source="PubMed") is None


def test_a_zero_ttl_is_not_stored():
    url = "https://eutils.ncbi.nlm.nih.gov/y"
    httpcache.put(url, b"x", source="PubMed", ttl=0)
    assert httpcache.get(url, source="PubMed") is None


def test_the_cache_can_be_turned_off_entirely(monkeypatch):
    monkeypatch.setenv("HTTP_CACHE", "off")
    url = "https://rest.uniprot.org/uniprotkb/P2.fasta"
    httpcache.put(url, b"x", source="UniProt")
    assert httpcache.get(url, source="UniProt") is None
    assert httpcache.stats()["enabled"] is False


def test_the_hit_rate_is_reported_overall_and_per_source():
    httpcache.reset_stats()
    httpcache.put("https://rest.uniprot.org/a", b"1", source="UniProt")
    httpcache.get("https://rest.uniprot.org/a", source="UniProt")      # hit
    httpcache.get("https://rest.uniprot.org/b", source="UniProt")      # miss
    httpcache.get("https://eutils.ncbi.nlm.nih.gov/c", source="PubMed")  # miss

    s = httpcache.stats()
    assert (s["hits"], s["misses"], s["lookups"]) == (1, 2, 3)
    assert s["hit_rate"] == pytest.approx(1 / 3)
    assert s["by_source"]["UniProt"]["hit_rate"] == 0.5
    assert s["by_source"]["PubMed"]["hit_rate"] == 0.0
    assert "hits" in httpcache.format_stats(s)


def test_expired_rows_can_be_purged():
    httpcache.put("https://rest.uniprot.org/old", b"x", source="UniProt", ttl=0.01)
    httpcache.put("https://rest.uniprot.org/new", b"y", source="UniProt", ttl=600)
    assert httpcache.entries() == 2
    time.sleep(0.05)
    assert httpcache.purge_expired() == 1
    assert httpcache.entries() == 1


def test_a_ttl_override_applies(monkeypatch):
    monkeypatch.setenv("HTTP_CACHE_TTL", "1234")
    assert httpcache.ttl_for("UniProt") == 1234
    monkeypatch.setenv("HTTP_CACHE_TTL", "not a number")
    assert httpcache.ttl_for("UniProt") == httpcache.DEFAULT_TTL["UniProt"]


# --- the retrying fetch --------------------------------------------------------------------
@pytest.fixture
def real_attempt_count(monkeypatch):
    """conftest caps attempts at 1 for offline tests; these tests exercise the retry logic
    itself, so they need the real default back."""
    monkeypatch.delenv("HTTP_RETRIES", raising=False)


class _Resp:
    def __init__(self, body=b"ok"):
        self.body = body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _flaky(failures, exc_factory, body=b"ok"):
    """An opener that fails `failures` times, then succeeds. Records the timeouts it saw."""
    state = {"calls": 0, "timeouts": []}

    def opener(url, timeout=None):
        state["calls"] += 1
        state["timeouts"].append(timeout)
        if state["calls"] <= failures:
            raise exc_factory()
        return _Resp(body)

    return opener, state


def test_backoff_grows_and_is_capped():
    delays = [net.backoff_delay(i) for i in range(1, 8)]
    assert delays[:4] == [0.5, 1.0, 2.0, 4.0]
    assert delays == sorted(delays)
    assert max(delays) == net.BACKOFF_MAX


def test_a_timeout_is_retried_and_then_succeeds(real_attempt_count):
    opener, state = _flaky(2, lambda: socket.timeout("slow"))
    slept = []
    body = net.fetch("https://rest.uniprot.org/r1", source="UniProt", opener=opener,
                     sleep=slept.append, jitter=False, use_cache=False)
    assert body == b"ok"
    assert state["calls"] == 3
    assert slept == [0.5, 1.0]                      # exponential, no jitter


def test_later_attempts_get_a_longer_timeout(real_attempt_count):
    opener, state = _flaky(2, lambda: ConnectionResetError("reset"))
    net.fetch("https://rest.uniprot.org/r2", source="UniProt", opener=opener,
              sleep=lambda _: None, jitter=False, use_cache=False)
    assert state["timeouts"] == list(net.TIMEOUTS)
    assert state["timeouts"] == sorted(state["timeouts"])


def test_a_429_honours_retry_after_capped(real_attempt_count):
    calls = {"n": 0}

    def opener(url, timeout=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise urllib.error.HTTPError(url, 429, "slow down", {"Retry-After": "3"}, None)
        return _Resp()

    slept = []
    net.fetch("https://rest.uniprot.org/r3", source="UniProt", opener=opener,
              sleep=slept.append, jitter=False, use_cache=False)
    assert slept == [3.0]                           # the header, not the backoff


def test_an_absurd_retry_after_is_capped(real_attempt_count):
    def opener(url, timeout=None):
        raise urllib.error.HTTPError(url, 429, "slow down", {"Retry-After": "99999"}, None)

    slept = []
    with pytest.raises(net.UpstreamUnavailable):
        net.fetch("https://rest.uniprot.org/r4", source="UniProt", opener=opener,
                  sleep=slept.append, jitter=False, use_cache=False)
    assert max(slept) <= net.RETRY_AFTER_MAX


def test_a_404_is_not_retried(real_attempt_count):
    calls = {"n": 0}

    def opener(url, timeout=None):
        calls["n"] += 1
        raise urllib.error.HTTPError(url, 404, "no such accession", {}, io.BytesIO(b""))

    with pytest.raises(urllib.error.HTTPError) as exc:
        net.fetch("https://rest.uniprot.org/NOPE.fasta", source="UniProt", opener=opener,
                  sleep=lambda _: None, use_cache=False)
    assert exc.value.code == 404
    assert calls["n"] == 1                          # a bad accession will not fix itself


@pytest.mark.parametrize("factory", [
    lambda: socket.timeout("t"),
    lambda: ConnectionResetError("reset"),
    lambda: http.client.IncompleteRead(b"half"),
    lambda: urllib.error.URLError("unreachable"),
])
def test_exhausted_attempts_raise_upstream_unavailable(factory, real_attempt_count):
    opener, state = _flaky(99, factory)
    with pytest.raises(net.UpstreamUnavailable) as exc:
        net.fetch("https://rest.uniprot.org/r5", source="UniProt", opener=opener,
                  sleep=lambda _: None, use_cache=False)
    assert state["calls"] == len(net.TIMEOUTS)
    pending = exc.value.as_pending()
    assert pending["status"] == "pending" and pending["real"] is False
    assert pending["source"] == "UniProt" and pending["attempts"] == len(net.TIMEOUTS)


def test_a_successful_fetch_is_cached_and_the_next_one_makes_no_request(real_attempt_count):
    opener, state = _flaky(0, lambda: None, body=b"sequence")
    url = "https://rest.uniprot.org/cached.fasta"
    assert net.fetch(url, source="UniProt", opener=opener, sleep=lambda _: None) == b"sequence"
    assert net.fetch(url, source="UniProt", opener=opener, sleep=lambda _: None) == b"sequence"
    assert state["calls"] == 1


def test_the_attempt_count_can_be_capped_from_the_environment(monkeypatch):
    monkeypatch.setenv("HTTP_RETRIES", "1")
    opener, state = _flaky(99, lambda: socket.timeout("t"))
    with pytest.raises(net.UpstreamUnavailable):
        net.fetch("https://rest.uniprot.org/r6", source="UniProt", opener=opener,
                  sleep=lambda _: None, use_cache=False)
    assert state["calls"] == 1


# --- degradation under each injected network failure ---------------------------------------
@pytest.mark.parametrize("case_id", [c["id"] for c in error_injection.network_cases()])
def test_each_injected_network_failure_degrades_instead_of_crashing(case_id):
    """One test per failure mode: timeout, reset, 429, truncated body, incomplete read."""
    case = next(c for c in error_injection.network_cases() if c["id"] == case_id)
    residues = list(error_injection.real_scores())
    with error_injection._injected(case["opener"]):
        try:
            out = error_injection._probe(case["probe"], residues)
        except BaseException as exc:                 # a crash is a failure, not an error here
            out = exc
    outcome, evidence = error_injection.judge_network(out)
    assert outcome == "degraded", (case_id, evidence)
    assert evidence["reported_failure"] is True
    assert evidence["n_validated_ok"] == 0 and evidence["n_features"] == 0


def test_a_tool_that_invented_a_value_would_be_counted_as_fabricated():
    """The judge must not call everything degraded."""
    fabricated = {"uniprot": "O15205", "sequence_length": 165,
                  "validated": [{"residue": "I163", "valid": True}]}
    assert error_injection.judge_network(fabricated)[0] == "fabricated"
    assert error_injection.judge_network(RuntimeError("boom"))[0] == "crashed"


def test_the_committed_network_injection_result_has_no_crash_and_no_fabrication():
    path = ROOT / "results" / "network_injection.json"
    if not path.exists():
        pytest.skip("results/network_injection.json not generated yet")
    ni = json.loads(path.read_text(encoding="utf-8"))
    assert ni["summary"]["crashed"] == 0 and ni["summary"]["fabricated"] == 0
    assert ni["summary"]["degraded"] == ni["summary"]["injected"]


# --- bounded concurrency ---------------------------------------------------------------------
def test_concurrency_defaults_and_is_overridable(monkeypatch):
    monkeypatch.delenv("BENCHMARK_CONCURRENCY", raising=False)
    assert benchmark.resolve_concurrency(None, dry_run=False) == benchmark.DEFAULT_CONCURRENCY
    assert benchmark.resolve_concurrency(7, dry_run=False) == 7
    monkeypatch.setenv("BENCHMARK_CONCURRENCY", "2")
    assert benchmark.resolve_concurrency(None, dry_run=False) == 2
    monkeypatch.setenv("BENCHMARK_CONCURRENCY", "nonsense")
    assert benchmark.resolve_concurrency(None, dry_run=False) == benchmark.DEFAULT_CONCURRENCY
    assert benchmark.resolve_concurrency(0, dry_run=False) == 1          # never zero


def test_a_dry_run_is_forced_to_one_at_a_time():
    """The dry run injects fake clients by replacing module-level functions, which cannot
    be done safely from several runs at once."""
    assert benchmark.resolve_concurrency(8, dry_run=True) == 1


def test_gather_respects_the_concurrency_limit(monkeypatch, tmp_path):
    live = {"now": 0, "max": 0}
    lock = threading.Lock()

    def fake_one(arm, case, model, max_steps, log_path, dry_run):
        with lock:
            live["now"] += 1
            live["max"] = max(live["max"], live["now"])
        time.sleep(0.02)
        with lock:
            live["now"] -= 1
        Path(log_path).write_text(json.dumps({"kind": arm, "case": case.id}) + "\n",
                                  encoding="utf-8")
        return {"arm": arm, "error": None, "per_protein": {}, "score": 0.0}

    monkeypatch.setattr(benchmark, "_one", fake_one)
    monkeypatch.setattr(benchmark, "_case_block",
                        lambda case, runs: {"id": case.id, **runs})

    bench_cases = cases.load_benchmark()
    shared = tmp_path / "runs.jsonl"
    out = asyncio.run(benchmark._gather(bench_cases, 3, "m", 4, shared, False, 3))

    assert live["max"] <= 3
    assert live["max"] > 1                                   # it really did overlap
    assert len(out) == len(bench_cases)
    for block in out:
        assert [r["run"] for r in block["agent"]] == [1, 2, 3]       # order restored
    # every run's log line reached the shared log
    assert len(shared.read_text(encoding="utf-8").strip().splitlines()) == len(bench_cases) * 3 * 2


def test_each_run_writes_to_its_own_log_before_being_merged(monkeypatch, tmp_path):
    """Concurrent runs must not read each other's run-log line."""
    seen = []

    def fake_one(arm, case, model, max_steps, log_path, dry_run):
        seen.append(Path(log_path).name)
        Path(log_path).write_text(json.dumps({"kind": arm}) + "\n", encoding="utf-8")
        return {"arm": arm, "error": None, "per_protein": {}, "score": 0.0}

    monkeypatch.setattr(benchmark, "_one", fake_one)
    monkeypatch.setattr(benchmark, "_case_block", lambda case, runs: {"id": case.id, **runs})
    bench_cases = cases.load_benchmark()[:2]
    asyncio.run(benchmark._gather(bench_cases, 2, "m", 4, tmp_path / "runs.jsonl", False, 4))

    assert len(seen) == len(set(seen)) == len(bench_cases) * 2 * 2     # all distinct files


def test_a_dry_run_still_produces_a_full_report_and_records_concurrency(tmp_path):
    data = benchmark.run_benchmark(cases.load_benchmark()[:1], 1, dry_run=True,
                                   log_path=tmp_path / "runs.jsonl")
    assert data["status"] == "ok" and data["dry_run"] is True
    assert data["concurrency"] == 1
    assert data["wall_clock_total_s"] >= 0
    assert "http_cache" in data and "hit_rate" in data["http_cache"]
    assert len(data["cases"]) == 1
