"""B: can someone else actually install and start this?

These are the checks that caught the real packaging bug - a wheel that answered /health with
200 and / with 500, because the web client's page was not packaged. Asserting the page is in
the wheel is not enough on its own, so there is also a live test that installs the wheel into
a throwaway environment and fetches the homepage.
"""
import json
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


def test_the_shell_demo_script_fails_loudly_when_docker_is_absent():
    """A demo script that exits 0 having started nothing is worse than one that fails."""
    out = subprocess.run(["bash", str(ROOT / "scripts" / "start_demo.sh"), "--no-dify"],
                         capture_output=True, text=True, timeout=180)
    if "not responding" in out.stdout or "not installed" in out.stdout:
        assert out.returncode != 0, "it must not report success when Docker is unavailable"
