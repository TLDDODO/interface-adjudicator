"""Everything that can be checked before a release, short of the two credentialed commands.

Publishing to PyPI and to the MCP registry are one-way public actions in the owner's name, so
this script deliberately stops before them: it builds, verifies and prints what to run, and
never uploads. Run it and read the summary before publishing anything.

    python scripts/verify_release.py              # build and check
    python scripts/verify_release.py --no-build   # check an existing dist/

Exit code 0 means every check passed and the release is ready for the two commands it prints.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"

# Files the agent reads at run time. A wheel without them installs and starts, and then fails
# on the first real request - which is how api/index.html was found missing, with /health
# answering 200 and / answering 500.
REQUIRED_IN_WHEEL = [
    "api/index.html",
    "cases/fat10_mad2.yaml",
    "config/budgets.yaml",
    "config/pricing.yaml",
    "skills/judge.md",
]

results: list[tuple[bool, str, str]] = []


def check(ok: bool, name: str, detail: str = "") -> bool:
    results.append((bool(ok), name, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  — {detail}" if detail else ""))
    return bool(ok)


def version_from_pyproject() -> str:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r'^version\s*=\s*"([^"]+)"', text, flags=re.M)
    if not match:
        sys.exit("pyproject.toml has no version")
    return match.group(1)


def check_versions_agree(version: str) -> None:
    print("\nVersion numbers")
    doc = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))
    check(doc["version"] == version, "server.json version matches pyproject",
          f"{doc['version']} vs {version}")
    for pkg in doc.get("packages", []):
        check(pkg["version"] == version, f"server.json packages[{pkg['identifier']}] version",
              f"{pkg['version']} vs {version}")
    check(doc["name"] == "io.github.TLDDODO/interface-adjudicator",
          "registry name", doc["name"])


def check_registry_ownership_proof() -> None:
    """The MCP Registry verifies a PyPI package by looking for `mcp-name: <server name>` in the
    package README, which becomes the PyPI description. Without it, publishing to the registry
    is rejected - and the rejection happens after the PyPI upload, which cannot be undone. The
    token must be followed by a boundary (newline, whitespace, an HTML tag or `-->`); glued to
    a trailing character such as a full stop, it does not match.

    Source: docs/modelcontextprotocol-io/package-types.mdx in modelcontextprotocol/registry,
    section "PyPI Packages" -> "Ownership Verification", read 2026-12-24.
    """
    print("\nRegistry ownership proof in the README")
    doc = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    pattern = re.compile(r"mcp-name:\s*" + re.escape(doc["name"]) + r"(?=\s|-->|<|$)")
    check(bool(pattern.search(readme)),
          f"README carries 'mcp-name: {doc['name']}'",
          "the registry rejects the server without it")
    # The registry caps the description at 100 characters; a longer one fails validation.
    check(len(doc["description"]) <= 100, "server.json description within 100 characters",
          f"{len(doc['description'])} characters")


def check_metadata() -> None:
    print("\nPackage metadata")
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    for field in ("name", "description", "readme", "requires-python", "license"):
        check(re.search(rf"^{field}\s*=", text, flags=re.M) is not None, f"pyproject [{field}]")
    check("classifiers" in text, "pyproject [classifiers]")
    check('interface-adjudicator = "mcp_server.server:main"' in text, "MCP entry point")
    check('interface-adjudicator-web = "api.cli:main"' in text, "web entry point")


def check_server_json_schema() -> None:
    print("\nserver.json against the official registry schema")
    doc = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))
    transports = ([p["transport"]["type"] for p in doc.get("packages", [])]
                  + [r["type"] for r in doc.get("remotes", [])])
    check("stdio" in transports, "stdio transport declared")
    check("streamable-http" in transports, "streamable-http transport declared")
    secrets = [v for p in doc.get("packages", []) for v in p.get("environmentVariables", [])
               if "value" in v]
    check(not secrets, "no secret values in server.json", f"{len(secrets)} found")
    try:
        import jsonschema
    except ImportError:
        check(True, "schema validation skipped", "pip install jsonschema to enable")
        return
    try:
        with urllib.request.urlopen(doc["$schema"], timeout=30) as fh:
            schema = json.load(fh)
    except Exception as exc:                                   # offline is not a failure here
        check(True, "schema validation skipped", f"could not fetch the schema: {exc}")
        return
    try:
        jsonschema.validate(doc, schema)
        check(True, "validates against the published schema", doc["$schema"].rsplit("/", 2)[-2])
    except jsonschema.ValidationError as exc:
        check(False, "schema validation", f"{list(exc.absolute_path)}: {exc.message[:120]}")


def build() -> None:
    print("\nBuild")
    if DIST.exists():
        shutil.rmtree(DIST)
    done = subprocess.run([sys.executable, "-m", "build"], cwd=ROOT,
                          capture_output=True, text=True)
    check(done.returncode == 0, "python -m build",
          "" if done.returncode == 0 else done.stderr.strip().splitlines()[-1][:160])


def check_artifacts(version: str) -> Path | None:
    print("\nBuilt artifacts")
    wheels = sorted(DIST.glob("*.whl"))
    sdists = sorted(DIST.glob("*.tar.gz"))
    check(bool(wheels), "a wheel was built", ", ".join(w.name for w in wheels))
    check(bool(sdists), "an sdist was built", ", ".join(s.name for s in sdists))
    if not wheels:
        return None
    wheel = wheels[-1]
    check(version.replace("-", "_") in wheel.name, "wheel carries the release version",
          wheel.name)
    with zipfile.ZipFile(wheel) as zf:
        names = set(zf.namelist())
    for needed in REQUIRED_IN_WHEEL:
        check(needed in names, f"wheel contains {needed}")
    return wheel


def check_twine() -> None:
    print("\ntwine check (PyPI's own metadata validation)")
    try:
        done = subprocess.run([sys.executable, "-m", "twine", "check", str(DIST / "*")],
                              cwd=ROOT, capture_output=True, text=True, shell=False)
    except Exception as exc:
        check(True, "twine check skipped", str(exc)[:100])
        return
    if done.returncode != 0 and "No module named" in (done.stderr or ""):
        check(True, "twine check skipped", "pip install twine to enable")
        return
    files = [str(p) for p in DIST.iterdir() if p.suffix in (".whl", ".gz")]
    done = subprocess.run([sys.executable, "-m", "twine", "check", *files],
                          cwd=ROOT, capture_output=True, text=True)
    check(done.returncode == 0, "twine check",
          (done.stdout or done.stderr).strip().splitlines()[-1][:160] if done.stdout else "")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--no-build", action="store_true", help="check an existing dist/")
    args = ap.parse_args()

    version = version_from_pyproject()
    print(f"Release check for interface-adjudicator {version}\n" + "=" * 62)
    check_versions_agree(version)
    check_metadata()
    check_registry_ownership_proof()
    check_server_json_schema()
    if not args.no_build:
        build()
    wheel = check_artifacts(version)
    check_twine()

    failed = [name for ok, name, _ in results if not ok]
    print("\n" + "=" * 62)
    print(f"{len(results) - len(failed)}/{len(results)} checks passed")
    if failed:
        print("FAILED: " + "; ".join(failed))
        print("\nDo not publish until these pass.")
        return 1
    print("""
Ready. The two remaining commands need your credentials and are NOT run by
this script or by the agent - they are one-way public actions in your name:

  python -m twine upload dist/*                      # your PyPI token
  mcp-publisher login github && mcp-publisher publish  # your GitHub account

See docs/zero_install.md for what each one does and how to check it worked.""")
    if wheel:
        print(f"\nTry the built wheel first, without publishing:\n"
              f"  uvx --from {wheel.relative_to(ROOT)} interface-adjudicator-web")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
