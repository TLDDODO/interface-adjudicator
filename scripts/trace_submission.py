"""Run one benchmark case and print the evidence the agent saw and the region it submitted.

    python scripts/trace_submission.py --case rash_raf1 [--uniprot P04049]

Diagnostic only: it runs the real agent on a real case and dumps the transcript's evidence
items next to the final submission, so a wrong predicted interval can be attributed to the
evidence itself or to the step that turned evidence into an interval. Needs DEEPSEEK_API_KEY.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agent import cases as case_mod, run_agent                              # noqa: E402


def brief(value, limit=600) -> str:
    text = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
    return text if len(text) <= limit else text[:limit] + f" ... (+{len(text) - limit} chars)"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--case", required=True)
    ap.add_argument("--uniprot", help="only show evidence mentioning this accession")
    ap.add_argument("--out", help="also write the transcript here as JSON")
    args = ap.parse_args(argv)

    case = case_mod.find_case(args.case)
    truth = (case.ground_truth or {}).get("interface_residues", {})
    # run() does `case = case or default_case()`, so the case MUST be passed in: setting the
    # active case around the call is not enough - run() would override it with FAT10-MAD2 and
    # the trace would show FAT10 tools answering a benchmark goal.
    result, transcript = run_agent.run(case.goal, case=case)

    transcript = transcript or []
    print(f"=== {case.id}: {len(transcript)} transcript entries\n")
    for i, step in enumerate(transcript):
        name = step.get("tool") or step.get("name")
        if not name:
            continue
        payload = step.get("result", step.get("output"))
        blob = json.dumps(payload, ensure_ascii=False) if payload is not None else ""
        if args.uniprot and args.uniprot not in blob and args.uniprot not in json.dumps(
                step.get("args") or step.get("arguments") or {}):
            continue
        print(f"--- [{i}] {name}({brief(step.get('args') or step.get('arguments') or {}, 160)})")
        print(f"    -> {brief(payload)}\n")

    regions = (result or {}).get("predicted_regions")
    print("=== submitted predicted_regions:")
    print(json.dumps(regions, indent=2))
    print("\n=== against the ground truth (never shown to the agent):")
    for acc, residues in truth.items():
        if args.uniprot and acc != args.uniprot:
            continue
        mine = [r for r in (regions or []) if r.get("uniprot") == acc]
        print(f"  {acc}: submitted {mine}")
        print(f"         true {min(residues)}-{max(residues)} "
              f"({len(residues)} residues, span {max(residues) - min(residues) + 1})")
    if args.out:
        Path(args.out).write_text(
            json.dumps({"result": result, "transcript": transcript}, indent=2, default=str),
            encoding="utf-8")
        print(f"\nwrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
