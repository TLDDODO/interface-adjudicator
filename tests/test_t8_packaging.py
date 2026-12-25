"""T8 - zero install and discoverability. Offline: nothing is downloaded or published.

These tests exist because the packaging failures that matter are silent: a console script
pointing at a function that does not exist, a data file left out of the wheel so the web
client answers 500 while /health answers 200 (which is exactly how index.html was found
missing), or a server.json that no registry will accept.
"""
import json
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
SERVER_JSON = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))


# --- the console scripts ------------------------------------------------------------------
@pytest.mark.parametrize("script,target", sorted(PYPROJECT["project"]["scripts"].items()))
def test_every_console_script_points_at_something_importable(script, target):
    module_name, _, attr = target.partition(":")
    import importlib
    module = importlib.import_module(module_name)
    assert callable(getattr(module, attr)), f"{script} -> {target} is not callable"


def test_the_web_entry_point_parses_its_arguments_without_starting_a_server():
    from api import cli
    with pytest.raises(SystemExit) as exc:
        cli.main(["--help"])
    assert exc.value.code == 0


def test_the_web_entry_point_binds_localhost_unless_told_otherwise():
    """A demo command should not put the API on the network by default."""
    source = (ROOT / "api" / "cli.py").read_text(encoding="utf-8")
    assert 'default="127.0.0.1"' in source


# --- what the wheel has to carry --------------------------------------------------------------
def test_the_packaged_data_covers_every_directory_the_code_reads():
    """agent/ resolves these relative to the repository root, so a wheel must carry them."""
    globs = " ".join(PYPROJECT["tool"]["setuptools"]["package-data"]["agent"])
    for needed in ("skills", "cases", "benchmark", "config"):
        assert f"../{needed}/" in globs, f"{needed}/ would be missing from the wheel"


def test_the_web_clients_page_is_packaged():
    """GET / answers 500 without it while /health answers 200 - a silent failure."""
    assert "index.html" in PYPROJECT["tool"]["setuptools"]["package-data"]["api"]
    assert (ROOT / "api" / "index.html").exists()


def test_every_package_the_entry_points_need_is_declared():
    declared = set(PYPROJECT["tool"]["setuptools"]["packages"])
    needed = {t.partition(":")[0].partition(".")[0]
              for t in PYPROJECT["project"]["scripts"].values()}
    assert needed <= declared, f"not packaged: {needed - declared}"


def test_the_optional_retrieval_extras_are_not_core_dependencies():
    """fastembed/faiss are heavy and the pipeline degrades without them, so they stay out."""
    core = " ".join(PYPROJECT["project"]["dependencies"])
    assert "fastembed" not in core and "faiss" not in core
    extra = " ".join(PYPROJECT["project"]["optional-dependencies"]["rag"])
    assert "fastembed" in extra and "faiss-cpu" in extra


def test_requirements_rag_matches_the_declared_extra():
    txt = (ROOT / "requirements-rag.txt").read_text(encoding="utf-8")
    for dep in PYPROJECT["project"]["optional-dependencies"]["rag"]:
        assert dep.split(">")[0] in txt


# --- server.json, against the registry's documented shape ---------------------------------------
def test_the_server_name_follows_the_registry_naming_rule():
    import re
    name = SERVER_JSON["name"]
    assert re.fullmatch(r"[a-zA-Z0-9.-]+/[a-zA-Z0-9._-]+", name), name
    assert name == "io.github.TLDDODO/interface-adjudicator"


def test_the_required_top_level_fields_are_present_and_within_their_limits():
    for field in ("name", "description", "version"):
        assert SERVER_JSON.get(field), f"missing required field {field}"
    assert len(SERVER_JSON["description"]) <= 100


def test_both_transports_are_declared():
    """The step asks for stdio (Claude Desktop) and streamable HTTP (Dify).

    Both are declared on `packages`, not `remotes`. The registry's schema types
    `packages[].transport` as LocalTransport - "for local/package context", and its anyOf
    includes streamable-http - while `remotes` is a RemoteTransport, an endpoint other
    people can reach. This server is started locally and listens on loopback, so a remote
    entry was the wrong field: the registry rejected `http://127.0.0.1:8765/mcp` there with
    invalid-remote-url, which is what failed publish run #2.
    """
    transports = [p["transport"]["type"] for p in SERVER_JSON["packages"]]
    assert "stdio" in transports
    assert "streamable-http" in transports
    assert "remotes" not in SERVER_JSON, "a loopback URL is not a remote; see above"


def test_the_pypi_package_entry_is_specific_and_matches_the_project():
    pkgs = [p for p in SERVER_JSON["packages"] if p["registryType"] == "pypi"]
    assert pkgs
    for pkg in pkgs:                    # there is one entry per transport, and both ship
        assert pkg["registryBaseUrl"] == "https://pypi.org"
        assert pkg["identifier"] == PYPROJECT["project"]["name"]
        assert pkg["version"] == PYPROJECT["project"]["version"] != "latest"
    assert SERVER_JSON["version"] == PYPROJECT["project"]["version"]


def test_the_http_transport_stays_on_localhost():
    """docs/mcp.md promises localhost only by default; the published entry must agree."""
    url = [p["transport"] for p in SERVER_JSON["packages"]
           if p["transport"]["type"] == "streamable-http"][0]["url"]
    assert url.startswith("http://127.0.0.1:") or url.startswith("http://localhost:")


def test_server_json_carries_no_secret_value():
    for var in SERVER_JSON["packages"][0].get("environmentVariables", []):
        assert "value" not in var, f"{var['name']} would publish a value"
        if var["name"].endswith(("KEY", "TOKEN", "SECRET")):
            assert var.get("isSecret") is True


# --- the demo scripts, which is what the step is really about ---------------------------------------
@pytest.mark.parametrize("name", ["start_demo.sh", "stop_demo.sh"])
def test_the_posix_demo_scripts_exist_and_are_executable(name):
    """Only the .bat existed, so Linux and macOS could not run the demo at all."""
    path = ROOT / "scripts" / name
    assert path.exists(), f"{name} is missing"
    assert path.stat().st_mode & 0o111, f"{name} is not executable"


@pytest.mark.parametrize("name", ["start_demo.sh", "stop_demo.sh"])
def test_the_posix_demo_scripts_are_valid_bash(name):
    assert subprocess.run(["bash", "-n", str(ROOT / "scripts" / name)]).returncode == 0


@pytest.mark.parametrize("name", ["start_demo", "stop_demo"])
def test_each_windows_script_has_a_posix_counterpart(name):
    assert (ROOT / "scripts" / f"{name}.bat").exists()
    assert (ROOT / "scripts" / f"{name}.sh").exists()


def test_the_two_start_scripts_drive_the_same_services():
    sh = (ROOT / "scripts" / "start_demo.sh").read_text(encoding="utf-8")
    bat = (ROOT / "scripts" / "start_demo.bat").read_text(encoding="utf-8")
    for url in ("127.0.0.1:8765/mcp", "127.0.0.1:8000/", "host.docker.internal:8765"):
        assert url in sh and url in bat, url
    assert "compose up -d" in sh and "compose up -d" in bat


def test_the_stop_scripts_keep_the_containers_and_their_data():
    sh = (ROOT / "scripts" / "stop_demo.sh").read_text(encoding="utf-8")
    assert "compose stop" in sh and "compose down" not in sh.replace(
        '"docker compose down" by hand', "")


def test_the_posix_start_script_does_not_require_dify():
    """Dify lives outside the repo; the repo's own demo must run without it."""
    sh = (ROOT / "scripts" / "start_demo.sh").read_text(encoding="utf-8")
    assert "--no-dify" in sh and "skipping it" in sh


# --- the built artefact, when there is one ---------------------------------------------------
def _wheel():
    found = sorted((ROOT / "dist").glob("interface_adjudicator-*.whl"))
    return found[-1] if found else None


@pytest.mark.skipif(_wheel() is None,
                    reason="no wheel in dist/ (run: python -m build --wheel)")
def test_the_built_wheel_really_carries_every_file_the_agent_reads_at_run_time():
    """The globs above are a promise; this checks the artefact keeps it.

    Not every one of them is exercised by scripts/measure_cold_start.py - that run reaches
    cases/, benchmark/ and api/index.html, but not skills/ or config/ - so they are checked
    here instead of assumed.
    """
    import zipfile
    names = set(zipfile.ZipFile(_wheel()).namelist())
    for needed in ("api/index.html", "cases/fat10_mad2.yaml", "config/pricing.yaml"):
        assert needed in names, f"{needed} is missing from the wheel"
    for prefix in ("skills/", "benchmark/"):
        assert any(n.startswith(prefix) for n in names), f"no {prefix} files in the wheel"
    for package in PYPROJECT["tool"]["setuptools"]["packages"]:
        assert any(n.startswith(f"{package}/") for n in names), f"{package} is not in the wheel"
