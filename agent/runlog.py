"""Run logging: every agent / debate run appends one JSON line to results/runs.jsonl.

Each line: timestamp, kind, model, goal, number of LLM calls, prompt / completion
tokens (and cache-hit tokens when the API reports them), wall-clock seconds, the
ordered tool list, the verdict, and the cost from config/pricing.yaml.

Set RUNLOG_PATH to write elsewhere (the tests do). A logging failure never breaks
a run; it is reported on stderr instead.
"""
from __future__ import annotations
import json
import os
import sys
import time
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path

from . import metrics

PRICING_PATH = Path(__file__).resolve().parent.parent / "config" / "pricing.yaml"
DEFAULT_LOG = "results/runs.jsonl"

# The record of the most recently finished run in this context (the web client reads the
# run's time and cost from here without changing run()'s return value).
LAST_RECORD: ContextVar[dict | None] = ContextVar("last_run_record", default=None)

# Where this run's line is written. Set per asyncio task (and inherited by the thread it
# hands work to) so concurrent benchmark runs do not interleave in one file; falls back to
# $RUNLOG_PATH, then results/runs.jsonl.
LOG_PATH: ContextVar[str | None] = ContextVar("runlog_path", default=None)


def load_pricing(path: Path = PRICING_PATH) -> dict:
    """pricing.yaml is written as JSON (valid YAML), so the stdlib can read it."""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def cost_usd(model: str, prompt_tokens: int, completion_tokens: int,
             cache_hit_tokens: int = 0, pricing: dict | None = None):
    """Cost in USD, or None when the model has no listed price."""
    try:
        pricing = pricing if pricing is not None else load_pricing()
        p = pricing["models"][model]
    except Exception:
        return None
    hit = cache_hit_tokens or 0
    miss = max(prompt_tokens - hit, 0)
    hit_price = p["input_cache_hit"] if p.get("input_cache_hit") is not None else p["input_cache_miss"]
    return (miss * p["input_cache_miss"] + hit * hit_price
            + completion_tokens * p["output"]) / 1_000_000


# The rule used to turn an exact character count into an approximate token count. Stated here
# once so every report can quote it rather than imply a measured tokenization.
CHARS_PER_TOKEN = 4


class RunRecorder:
    def __init__(self, kind: str, model: str, goal: str, case_id: str | None = None):
        self.kind, self.model, self.goal, self.case_id = kind, model, goal, case_id
        self.timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self._t0 = time.perf_counter()
        self.llm_calls = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.cache_hit_tokens = 0
        self.tools: list[str] = []
        # Per-call detail for the budget check (T9). `tools` keeps its old shape - a plain
        # ordered list of names - because several readers depend on it.
        self.tool_calls: list[dict] = []
        # Why each step was taken, and how the run ended. Only the adaptive loop fills
        # these; a scripted run leaves them empty, which is how the two are told apart in
        # the log.
        self.decisions: list[dict] = []
        self.stop: dict | None = None
        self._activity = metrics.start()          # counts this run's data-source requests

    def llm(self, response) -> None:
        self.llm_calls += 1
        usage = getattr(response, "usage", None)
        if usage is not None:
            self.prompt_tokens += getattr(usage, "prompt_tokens", 0) or 0
            self.completion_tokens += getattr(usage, "completion_tokens", 0) or 0
            self.cache_hit_tokens += getattr(usage, "prompt_cache_hit_tokens", 0) or 0

    def tool(self, name: str, seconds: float | None = None, result=None) -> None:
        self.tools.append(name)
        call = {"tool": name}
        if seconds is not None:
            call["seconds"] = round(seconds, 4)
        if result is not None:
            try:
                size = len(json.dumps(result, ensure_ascii=False))
            except Exception:
                size = len(str(result))
            call["output_chars"] = size
            # An approximation, and labelled as one everywhere it is used: the provider's
            # tokenizer is not available offline, so the budget check measures characters
            # exactly and converts by a fixed, stated rule. Never presented as a token count
            # the API reported - those are the per-run prompt/completion figures above.
            call["approx_output_tokens"] = -(-size // CHARS_PER_TOKEN)
        self.tool_calls.append(call)

    def decision(self, step: int, why, missing, chose) -> None:
        """One step's reasoning: what it chose, why, and what was unsupported at the time."""
        self.decisions.append({"step": step, "why": (why or "")[:400],
                               "missing": list(missing or []), "chose": list(chose or [])})

    def stop_reason(self, loop: str, reason: str, counts: dict, missing) -> None:
        """Which loop ran, how the run ended - submitted, out of budget, or at the step cap -
        and the evidence it ended with. Recorded for both loops so they can be compared;
        `decisions` is what stays empty in a scripted run."""
        self.stop = {"loop": loop, "reason": reason, "evidence_counts": dict(counts or {}),
                     "still_unsupported": list(missing or [])}

    def record(self, verdict) -> dict:
        pricing = None
        try:
            pricing = load_pricing()
        except Exception:
            pass
        return {
            "timestamp": self.timestamp,
            "kind": self.kind,
            "model": self.model,
            "goal": self.goal,
            "case": self.case_id,
            "llm_calls": self.llm_calls,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "cache_hit_tokens": self.cache_hit_tokens,
            "wall_clock_s": round(time.perf_counter() - self._t0, 3),
            "tools": list(self.tools),
            "tool_calls": list(self.tool_calls),
            "decisions": list(self.decisions),
            "stop": self.stop,
            "activity": metrics.summary(self._activity),
            "verdict": verdict,
            "cost_usd": cost_usd(self.model, self.prompt_tokens, self.completion_tokens,
                                 self.cache_hit_tokens, pricing),
            "pricing_last_checked": (pricing or {}).get("last_checked"),
        }

    def finish(self, verdict) -> dict | None:
        try:
            line = self.record(verdict)
            LAST_RECORD.set(line)
            metrics.stop()
            path = Path(LOG_PATH.get() or os.environ.get("RUNLOG_PATH", DEFAULT_LOG))
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")
            return line
        except Exception as exc:
            print(f"[runlog] could not write run log: {type(exc).__name__}: {exc}",
                  file=sys.stderr)
            return None
