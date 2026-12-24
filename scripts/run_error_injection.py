"""Run the FAT10-MAD2 injection checks and fold their rates into the evaluation report.

    python scripts/run_error_injection.py [--out results] [--skip-network]

Two checks run:
  * data injection (needs the network: UniProt) - does the validation path catch corrupted
    residue numbering, out-of-range residues, fabricated scores and a wrong accession?
    -> results/error_injection.json
  * network injection (no network needed; the failure is injected locally) - when an upstream
    times out, resets, rate-limits or returns a half-written body, does the tool report it
    rather than crash or invent a value?  -> results/network_injection.json

If results/benchmark.json exists it is re-written with both sections attached and
results/benchmark.md is re-rendered.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agent import benchmark, error_injection  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="results")
    ap.add_argument("--skip-network", action="store_true",
                    help="run only the data-injection check")
    args = ap.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    data = error_injection.run_error_injection()
    (out / "error_injection.json").write_text(json.dumps(data, indent=2, ensure_ascii=False),
                                              encoding="utf-8")
    print(f"data injection: {data['status']}" +
          (f" - {data['summary']['caught']}/{data['summary']['injected']} caught"
           if data.get("summary") else ""))
    if not args.skip_network:
        ni = error_injection.run_network_injection()
        (out / "network_injection.json").write_text(json.dumps(ni, indent=2, ensure_ascii=False),
                                                    encoding="utf-8")
        print(f"network injection: {ni['summary']['degraded']}/{ni['summary']['injected']} "
              f"degraded cleanly, {ni['summary']['crashed']} crashed, "
              f"{ni['summary']['fabricated']} fabricated")
    bj = out / "benchmark.json"
    if bj.exists():
        bench = json.loads(bj.read_text(encoding="utf-8"))
        for key in benchmark.ATTACHED:
            bench.pop(key, None)                        # write_outputs re-attaches the fresh files
        benchmark.write_outputs(bench, args.out)
        print(f"updated {args.out}/benchmark.json and benchmark.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
