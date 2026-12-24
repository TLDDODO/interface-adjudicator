"""Run the terminal-proximity trap check (agent/structures.terminal_proximity_check)
on the FAT10-MAD2 MD interface and record the result.

    python scripts/run_terminal_check.py [--window 15] [--out results]

Writes results/terminal_proximity.json. The sequence length comes from a live UniProt
call; if UniProt is unreachable it falls back to the length recorded by an earlier live
call in results/error_injection.json, and says which was used. No number is typed by hand.
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agent.cases import default_case  # noqa: E402
from agent.structures import TERMINAL_WINDOW, terminal_proximity_check  # noqa: E402
from agent.tools import validate_residues  # noqa: E402

COMMITTED_LENGTH = ROOT / "results" / "error_injection.json"


def sequence_length(uniprot: str, labels: list[str]) -> tuple[int | None, str, int | None]:
    """(length, provenance, n_mismatches) - live UniProt first, committed file as fallback."""
    v = validate_residues(uniprot, labels)
    if not v.get("error"):
        return v["sequence_length"], f"UniProt {uniprot} .fasta (live)", v["n_mismatches"]
    try:
        ev = json.loads(COMMITTED_LENGTH.read_text(encoding="utf-8"))
        ctrl = ev["control"]["evidence"]
        return (ctrl["sequence_length"],
                "results/error_injection.json control case (committed, from an earlier live "
                f"UniProt call); live call failed with {v['error']}",
                ctrl.get("n_mismatches"))
    except Exception:
        return None, f"unavailable: live call failed with {v['error']} and no committed length", None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--window", type=int, default=TERMINAL_WINDOW)
    ap.add_argument("--out", default="results")
    args = ap.parse_args(argv)

    case = default_case()
    scores = json.loads(Path(case.md_scores).read_text(encoding="utf-8"))
    method, occupancy = next(iter(scores.items()))
    labels = list(occupancy)

    length, provenance, n_mismatches = sequence_length(case.uniprot_a, labels)
    check = terminal_proximity_check(labels, length, window=args.window)

    data = {"generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "case": case.id, "uniprot": case.uniprot_a, "evidence": method,
            "md_scores_file": case.md_scores, "interface_residues": labels,
            "sequence_length_source": provenance,
            "residue_label_mismatches_vs_sequence": n_mismatches,
            "check": check}
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "terminal_proximity.json").write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                                                 encoding="utf-8")
    print(f"{case.id}: status={check['status']} "
          f"near_terminus={check.get('n_near_terminus')}/{check.get('n_interface_residues')} "
          f"window={check['window']}")
    print(f"wrote {out}/terminal_proximity.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
