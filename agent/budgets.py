"""Per-tool and per-run budgets (T9), checked against what the run log actually recorded.

A budget here is a regression alarm, not an aspiration: it is set above what the committed
runs measured, so it fires when a tool starts taking much longer or returning much more text
for the model to read. Nothing in this module estimates anything - it reads
`results/runs.jsonl`, which the agent writes as it runs, and compares.

The one approximation is named as one wherever it appears: a tool's output is measured in
characters (exact) and converted to tokens by the fixed rule in `agent.runlog.CHARS_PER_TOKEN`,
because the provider's tokenizer is not available offline. The per-run token figures are the
API's own usage numbers and are exact.
"""
from __future__ import annotations

import datetime as dt

import json
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
BUDGET_PATH = ROOT / "config" / "budgets.yaml"
LOG_PATH = ROOT / "results" / "runs.jsonl"


def load(path: Path = BUDGET_PATH) -> dict:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    data.setdefault("defaults", {})
    data.setdefault("tools", {})
    data.setdefault("run", {})
    return data


def read_runs(path: Path = LOG_PATH) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue                      # a truncated line is skipped, never guessed at
    return out


@dataclass
class Violation:
    scope: str          # "tool" or "run"
    name: str
    metric: str
    observed: float
    budget: float
    where: str = ""

    def line(self) -> str:
        return (f"{self.scope} {self.name}: {self.metric} {self.observed:g} exceeds budget "
                f"{self.budget:g}{f' ({self.where})' if self.where else ''}")


@dataclass
class Observation:
    """What the log actually shows for one tool, so a budget can be set from evidence."""
    calls: int = 0
    max_seconds: float | None = None
    max_approx_out_tokens: int | None = None
    timed_calls: int = 0
    sized_calls: int = 0


def observe(runs: list[dict]) -> dict[str, Observation]:
    seen: dict[str, Observation] = {}
    for run in runs:
        for call in run.get("tool_calls") or []:
            name = call.get("tool")
            if not name:
                continue
            o = seen.setdefault(name, Observation())
            o.calls += 1
            if call.get("seconds") is not None:
                o.timed_calls += 1
                o.max_seconds = max(o.max_seconds or 0.0, float(call["seconds"]))
            if call.get("approx_output_tokens") is not None:
                o.sized_calls += 1
                o.max_approx_out_tokens = max(o.max_approx_out_tokens or 0,
                                              int(call["approx_output_tokens"]))
    return seen


def budget_for(budgets: dict, tool: str) -> dict:
    return {**budgets.get("defaults", {}), **(budgets.get("tools", {}).get(tool) or {})}


def check(runs: list[dict], budgets: dict, *, strict: bool = False) -> dict:
    """Compare every recorded call against its budget. Returns a report; raises nothing."""
    violations: list[Violation] = []
    unbudgeted: set[str] = set()
    checked_calls = 0

    for run in runs:
        where = f"{run.get('case') or run.get('kind', 'run')} {run.get('timestamp', '')}".strip()
        for call in run.get("tool_calls") or []:
            name = call.get("tool")
            if not name:
                continue
            if name not in budgets.get("tools", {}):
                unbudgeted.add(name)
            limits = budget_for(budgets, name)
            checked_calls += 1
            if call.get("seconds") is not None and limits.get("max_seconds") is not None:
                if float(call["seconds"]) > float(limits["max_seconds"]):
                    violations.append(Violation("tool", name, "seconds", float(call["seconds"]),
                                                float(limits["max_seconds"]), where))
            got = call.get("approx_output_tokens")
            cap = limits.get("max_approx_out_tokens")
            if got is not None and cap is not None and int(got) > int(cap):
                violations.append(Violation("tool", name, "approx_output_tokens", int(got),
                                            int(cap), where))

        run_limits = budgets.get("run", {})
        for metric, key in (("prompt_tokens", "max_prompt_tokens"),
                            ("completion_tokens", "max_completion_tokens"),
                            ("wall_clock_s", "max_wall_clock_s"),
                            ("llm_calls", "max_llm_calls")):
            cap, got = run_limits.get(key), run.get(metric)
            if cap is not None and got is not None and float(got) > float(cap):
                violations.append(Violation("run", run.get("kind", "run"), metric, float(got),
                                            float(cap), where))

    if strict and unbudgeted:
        for name in sorted(unbudgeted):
            violations.append(Violation("tool", name, "has no budget entry", 1, 0,
                                        "--strict"))

    # A breach stays in the run log for good, so without this every later check would fail on
    # it and the check would stop meaning anything. `enforced_from` in config/budgets.yaml
    # names the point from which the current code is held responsible; anything earlier is
    # still reported, under `fixed_breaches`, with the timestamp that puts it before the
    # line. Nothing is dropped, and raising `enforced_from` to silence a current breach would
    # show up as a moved date in the diff.
    since = str(budgets.get("enforced_from") or "")

    def _before(v: Violation) -> bool:
        """Only a violation whose `where` ends in a real timestamp can be before the line.
        A `--strict` violation has where == "--strict", which sorts below any ISO date, so
        without this check the waiver would reclassify an unbudgeted tool as a pre-
        enforcement breach and let the run pass. The waiver is about dates and nothing else.
        """
        if not since or not v.where:
            return False
        stamp = v.where.split()[-1]
        try:
            dt.datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            return False
        return stamp < since

    fixed = [v for v in violations if _before(v)]
    violations = [v for v in violations if v not in fixed]

    return {
        "status": "ok" if not violations else "over_budget",
        "runs_checked": len(runs),
        "tool_calls_checked": checked_calls,
        "violations": [v.__dict__ for v in violations],
        "enforced_from": since or None,
        "fixed_breaches": [v.__dict__ for v in fixed],
        "tools_without_a_budget": sorted(unbudgeted),
        # Said plainly so a green check is not read as more than it is.
        "note": ("A pass means no recorded call since `enforced_from` exceeded its budget. "
                 "Runs that were never logged are not checked, and calls logged before "
                 "per-call timing existed carry no seconds or size and are skipped rather "
                 "than guessed at. `fixed_breaches` lists breaches from before that date: "
                 "they happened, they are kept in the log and reported here, and the change "
                 "that stopped them recurring is named in config/budgets.yaml."),
    }
