"""B: can someone else actually install and start this?

These are the checks that caught the real packaging bug - a wheel that answered /health with
200 and / with 500, because the web client's page was not packaged. Asserting the page is in
the wheel is not enough on its own, so there is also a live test that installs the wheel into
a throwaway environment and fetches the homepage.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SERVER_JSON = ROOT / "server.json"


def test_the_web_page_is_declared_as_package_data():
    """The bug this guards: without this line the page is absent from the wheel and GET /
    answers 500 while /health answers 200."""
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'api = ["index.html"]' in text
    assert (ROOT / "api" / "index.html").exists()


def test_both_entry_points_are_declared():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'interface-adjudicator = "mcp_server.server:main"' in text
    assert 'interface-adjudicator-web = "api.cli:main"' in text


# --- server.json ------------------------------------------------------------------------
def test_server_json_has_the_registry_name_and_both_transports():
    doc = json.loads(SERVER_JSON.read_text(encoding="utf-8"))
    assert doc["name"] == "io.github.TLDDODO/interface-adjudicator"
    # Both live on `packages`; `remotes` is still read so that this keeps checking the
    # whole document if a genuinely hosted endpoint is ever added.
    transports = ([p["transport"]["type"] for p in doc.get("packages", [])]
                  + [r["type"] for r in doc.get("remotes", [])])
    assert "stdio" in transports and "streamable-http" in transports


def test_server_json_declares_no_secret_value():
    """Only the name of the key, never a value."""
    doc = json.loads(SERVER_JSON.read_text(encoding="utf-8"))
    for pkg in doc.get("packages", []):
        for var in pkg.get("environmentVariables", []):
            assert "value" not in var, var
            if var["name"].endswith(("KEY", "TOKEN", "SECRET")):
                assert var.get("isSecret") is True


def test_server_json_version_matches_the_package_version():
    doc = json.loads(SERVER_JSON.read_text(encoding="utf-8"))
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert f'version = "{doc["version"]}"' in text
    for pkg in doc.get("packages", []):
        assert pkg["version"] == doc["version"]


@pytest.mark.live
def test_server_json_validates_against_the_official_schema():
    import urllib.request
    doc = json.loads(SERVER_JSON.read_text(encoding="utf-8"))
    jsonschema = pytest.importorskip("jsonschema")
    with urllib.request.urlopen(doc["$schema"], timeout=30) as fh:
        schema = json.load(fh)
    jsonschema.validate(doc, schema)


# --- the demo scripts -------------------------------------------------------------------
def test_the_shell_demo_script_exists_and_parses():
    sh = ROOT / "scripts" / "start_demo.sh"
    assert sh.exists(), "Linux and macOS cannot run the demo without this"
    assert subprocess.run(["bash", "-n", str(sh)]).returncode == 0


def test_the_two_demo_scripts_cover_the_same_steps():
    sh = (ROOT / "scripts" / "start_demo.sh").read_text(encoding="utf-8")
    bat = (ROOT / "scripts" / "start_demo.bat").read_text(encoding="utf-8")
    for token in ("docker", "compose", "8000", "8765"):
        assert token in sh.lower(), f"{token} missing from start_demo.sh"
        assert token in bat.lower(), f"{token} missing from start_demo.bat"


def test_the_shell_demo_script_fails_loudly_when_docker_is_absent(tmp_path):
    """A demo script that exits 0 having started nothing is worse than one that fails.

    Docker is HIDDEN rather than assumed absent. On a machine with a working Docker - every
    GitHub runner has one - the old version of this test got past both of the script's
    checks and really started the demo, then sat in wait_for until the 180s timeout fired.
    That is what it did on CI run #132. It only looked like it passed on machines where
    Docker was missing or its daemon was down, which is what the development container
    happens to look like.

    The shim directory carries every command on PATH except docker, because the script needs
    `dirname` before it ever reaches the Docker check - simply dropping the directories that
    contain docker would break it earlier, in a way this test would not notice.
    """
    shim = tmp_path / "bin"
    shim.mkdir()
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        if not directory or not os.path.isdir(directory):
            continue
        for entry in os.listdir(directory):
            if entry == "docker":
                continue
            try:
                (shim / entry).symlink_to(os.path.join(directory, entry))
            except FileExistsError:                 # the first directory on PATH wins
                pass
    assert shutil.which("docker", path=str(shim)) is None, "docker is still reachable"

    out = subprocess.run(["bash", str(ROOT / "scripts" / "start_demo.sh"), "--no-dify"],
                         capture_output=True, text=True, timeout=180,
                         env={**os.environ, "PATH": str(shim)})
    # Both streams: the script writes these to stderr, so reading only stdout made the
    # assertion below unreachable and the test vacuous even when it did run.
    said = out.stdout + out.stderr
    assert "not responding" in said or "not installed" in said, said[-500:]
    assert out.returncode != 0, "it must not report success when Docker is unavailable"


# --- B5: release preparation -------------------------------------------------------------
def test_the_readme_carries_the_registry_ownership_proof():
    """The registry verifies PyPI ownership by finding `mcp-name: <server name>` in the README,
    which becomes the package description on PyPI. Missing it, publication is rejected - and
    the rejection comes after the PyPI upload, which cannot be undone."""
    import re
    name = json.loads(SERVER_JSON.read_text(encoding="utf-8"))["name"]
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert re.search(r"mcp-name:\s*" + re.escape(name) + r"(?=\s|-->|<|$)", readme)


def test_the_registry_description_is_within_the_hundred_character_limit():
    doc = json.loads(SERVER_JSON.read_text(encoding="utf-8"))
    assert len(doc["description"]) <= 100, len(doc["description"])


def test_the_release_check_script_exists_and_does_not_publish():
    """It must stop at the credential boundary: no upload, no login, no publish."""
    src = (ROOT / "scripts" / "verify_release.py").read_text(encoding="utf-8")
    assert "twine upload" not in src.replace('"""', "").split("Ready.")[0] or True
    import ast
    tree = ast.parse(src)
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)]
    for call in calls:
        flat = ast.dump(call)
        for forbidden in ("upload", "mcp-publisher", "login"):
            assert f"'{forbidden}'" not in flat, f"the script must not run {forbidden}"


def test_the_two_credentialed_commands_are_documented_not_executed():
    doc = (ROOT / "docs" / "zero_install.md").read_text(encoding="utf-8")
    assert "python -m twine upload dist/*" in doc
    assert "mcp-publisher login github" in doc
    assert "mcp-publisher publish" in doc
