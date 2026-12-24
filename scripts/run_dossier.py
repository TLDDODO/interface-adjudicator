"""Build the one-page interface dossier (T3) and commit it as a result file.

    python scripts/run_dossier.py [--case fat10_mad2] [--out results]

Writes results/t3_dossier.json and results/t3_dossier.md. Needs the network (UniProt, PDBe,
PubMed); anything unreachable is reported as `pending` in the dossier itself rather than
filled in from memory, so the output is always honest about what could not be checked.

`python -m analysis.build_report` writes the same dossier to outputs/, which is gitignored.
This script exists so the dossier is a committed, citable artifact like every other result
in this repository.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agent import cases as cases_mod  # noqa: E402
from analysis.build_report import gather_dossier, render_dossier  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--case", default=None, help="case id (default: the repository's default case)")
    ap.add_argument("--out", default="results")
    args = ap.parse_args(argv)

    case = cases_mod.find_case(args.case) if args.case else cases_mod.default_case()
    d = gather_dossier(case)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "t3_dossier.json").write_text(json.dumps(d, indent=2, ensure_ascii=False) + "\n",
                                         encoding="utf-8")
    (out / "t3_dossier.md").write_text(render_dossier(d), encoding="utf-8")
    print(f"wrote {out}/t3_dossier.json and t3_dossier.md")
    print(f"verdict: {d['verdict']['verdict']} - {d['n_sourced']} sourced, {d['n_pending']} pending")
    return 0


if __name__ == "__main__":
    sys.exit(main())
