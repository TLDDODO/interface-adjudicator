"""T8 - measure, do not estimate, how long it takes to go from nothing to a running demo.

Starts from an empty uv cache (a stand-in for a clean container: the machine has uv and
nothing else of this project) and times the single command a new user runs, stopping the
clock when the web client actually answers 200 at "/" - not when the process starts.

    python scripts/measure_cold_start.py              # from the published PyPI package
    python scripts/measure_cold_start.py --from-wheel # from the local wheel in dist/

Writes results/cold_start.json. README's numbers come from that file, never from a guess.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "results" / "cold_start.json"
PACKAGE = "interface-adjudicator"


def _wheel() -> Path:
    found = sorted((ROOT / "dist").glob("interface_adjudicator-*.whl"))
    if not found:
        raise SystemExit("No wheel in dist/. Build one first:  python -m build --wheel")
    return found[-1]


def _poll(url: str, timeout: float) -> tuple[bool, int | None]:
    """Returns (reachable, status). Keeps trying until the deadline."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=3) as r:
                return True, r.status
        except urllib.error.HTTPError as exc:
            return True, exc.code                      # answered, just not with a 200
        except Exception:
            time.sleep(0.5)
    return False, None


def measure(source: str, port: int, timeout: float) -> dict:
    cache = Path(tempfile.mkdtemp(prefix="coldstart-uv-cache-"))
    # The working directory must NOT be inside the cache directory: uv refuses with
    # "The project directory `.` is inside the cache directory `.`". Two separate temp
    # directories, and the working one is still outside the repo, which is the point.
    workdir = Path(tempfile.mkdtemp(prefix="coldstart-run-"))
    env = dict(os.environ, UV_CACHE_DIR=str(cache))
    env.pop("VIRTUAL_ENV", None)
    cmd = ["uvx", "--from", source, "interface-adjudicator-web", "--port", str(port)]
    started = time.monotonic()
    proc = subprocess.Popen(cmd, env=env, cwd=workdir,     # outside the repo on purpose:
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        ok, status = _poll(f"http://127.0.0.1:{port}/", timeout)
        elapsed = time.monotonic() - started
        health_ok, health_status = (_poll(f"http://127.0.0.1:{port}/health", 5)
                                    if ok else (False, None))
        if proc.poll() is not None:
            ok, status = False, None
    finally:
        proc.terminate()
        try:
            out_text = proc.communicate(timeout=10)[0] or ""
        except subprocess.TimeoutExpired:
            proc.kill()
            out_text = proc.communicate()[0] or ""
        shutil.rmtree(cache, ignore_errors=True)
        shutil.rmtree(workdir, ignore_errors=True)
    tail = [ln for ln in out_text.splitlines() if ln.strip()][-12:]
    return {
        "command": " ".join(cmd),
        "served_index_status": status,
        "served_health_status": health_status,
        "reached_200": ok and status == 200 and health_ok and health_status == 200,
        "seconds_to_first_200": round(elapsed, 1) if ok and status == 200 else None,
        # On failure the child's own output is the evidence; without it the result is just
        # an unexplained "failed".
        "process_output_tail": [] if (ok and status == 200) else tail,
        "process_exit_code": proc.returncode,
    }


def _caveats(from_pypi: bool) -> list[str]:
    """Describe the machine this actually ran on, rather than asserting a machine."""
    out = [f"measured once on {platform.system()} {platform.machine()}, Python "
           f"{platform.python_version()}, on a single host; download speed dominates this "
           "figure, so a slower link will give a larger one",
           f"uv was {'already installed' if shutil.which('uv') else 'not found'} on the "
           "measuring machine, and installing it is not included in the time"]
    if from_pypi:
        out.append("the timed command installs the published PyPI package "
                   f"`{PACKAGE}` into a fresh uv cache")
    else:
        out.append("this run used a locally built wheel; the published PyPI path is "
                   "measured with the default invocation of this script")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--from-pypi", action="store_true",
                    help="install from PyPI (the default; kept so existing commands still work)")
    ap.add_argument("--from-wheel", action="store_true",
                    help="install from the local wheel in dist/ instead of PyPI")
    ap.add_argument("--port", type=int, default=8123)
    ap.add_argument("--timeout", type=float, default=300.0)
    args = ap.parse_args(argv)

    if args.from_pypi and args.from_wheel:
        raise SystemExit("choose either --from-pypi or --from-wheel, not both")

    if not shutil.which("uvx"):
        OUT.write_text(json.dumps({"status": "blocked", "reason": "uvx is not installed"},
                                  indent=2) + "\n", encoding="utf-8")
        print("BLOCKED: uvx is not installed; wrote", OUT)
        return 1

    from_pypi = not args.from_wheel
    source = PACKAGE if from_pypi else str(_wheel())
    run = measure(source, args.port, args.timeout)
    # The step count is the list below, counted - not a number typed into a document.
    if from_pypi:
        steps = ["install uv (curl -LsSf https://astral.sh/uv/install.sh | sh)",
                 f"uvx --from {PACKAGE} interface-adjudicator-web"]
        not_timed = ["installing uv itself",
                     "docker image builds (the container demo is a separate path)"]
    else:
        steps = ["install uv (curl -LsSf https://astral.sh/uv/install.sh | sh)",
                 "git clone + python -m build --wheel",
                 "uvx --from ./dist/*.whl interface-adjudicator-web"]
        not_timed = ["installing uv itself",
                     "building the wheel",
                     "docker image builds (the container demo is a separate path)"]
    out = {
        "status": "ok" if run["reached_200"] else "failed",
        # What the stopwatch covers, so the number is not read as more than it is.
        "timed": "the final command only: resolving and installing the package into a fresh "
                 "environment, starting the server, and polling until GET / answers 200",
        "not_timed": not_timed,
        "caveats": _caveats(from_pypi),
        "measured_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "source": "pypi" if from_pypi else "local wheel",
        "uv_cache": "emptied before the run",
        "steps": steps,
        "step_count": len(steps),
        **run,
    }
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(out, indent=2))
    return 0 if out["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
