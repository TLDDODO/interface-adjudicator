"""The first screen: a one-line positioning, the install command, then the results table.

These pin the shape and the provenance, not the values. Values are generated from result
files by scripts/generate_docs.py; test_s8_docs checks regenerating gives no diff and that
the block falls silent when its result files are unavailable.
"""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")
FIRST_SCREEN = README.split("## Install from source")[0]


def _block(name: str, text: str = README) -> str:
    m = re.search(rf"GENERATED:{name}:START -->\r?\n(.*?)\r?\n<!-- GENERATED:{name}:END",
                  text, re.S)
    assert m, f"GENERATED:{name} markers are missing"
    return m.group(1)


def test_the_order_is_positioning_then_install_then_results():
    install = FIRST_SCREEN.index("## Install and run it in one command")
    results = FIRST_SCREEN.index("## Results")
    title = FIRST_SCREEN.index("# Interface Adjudicator")
    assert title < install < results, "first screen must read: positioning, install, results"


def test_the_install_command_is_the_uvx_one():
    install = FIRST_SCREEN.split("## Install and run it in one command")[1]
    first_block = install.split("```")[1]
    assert "uvx" in first_block, "the one-command install on the first screen must be uvx"


def test_the_positioning_is_one_statement_before_the_install_command():
    lead = FIRST_SCREEN.split("<!-- mcp-name")[0]
    lead = lead.split("badge.svg)](")[-1].split(")\n", 1)[-1].strip()
    assert lead, "there must be a positioning statement above the install command"
    assert len(lead) < 400, "the positioning statement should stay short"
    assert "no agent framework" in lead, \
        "the hand-written loop is the project's main claim and belongs on the first screen"


def test_the_results_table_leads_with_retrieval_recall():
    rows = [r for r in _block("HEADLINE").splitlines() if r.startswith("|")][2:]
    assert len(rows) >= 3, "the first-screen table needs its three rows"
    assert "retrieval recall" in rows[0].lower(), "recall is the headline result"
    assert "cost" in rows[1].lower() and "latency" in rows[1].lower()
    assert "/30" in rows[2], "the third row is the protein-level benchmark verdicts"


def test_every_first_screen_row_carries_a_reproduction_command():
    """CLAUDE.md: every number in README comes from a script in this repo and carries its
    reproduction command."""
    for row in [r for r in _block("HEADLINE").splitlines() if r.startswith("|")][2:]:
        assert re.search(r"`python scripts/\w+\.py", row), f"no reproduce command in: {row}"


def test_the_headline_numbers_match_their_result_files():
    """The block must not drift from the files it claims to read."""
    import json
    sweep = json.loads((ROOT / "results/topk_sweep.json").read_text(encoding="utf-8"))
    change = json.loads((ROOT / "results/benchmark_change.json").read_text(encoding="utf-8"))
    block = _block("HEADLINE")
    lo = min(int(k) for k in sweep["mean"])
    assert f"{sweep['mean'][str(lo)]['unreranked']:.3f}" in block
    assert f"{sweep['mean']['20']['reranked_span_bonus']:.3f}" in block
    after = change["sides"]["agent"]["after"]
    assert f"{after['protein_hits']}/{after['protein_total']}" in block
    assert f"{after['mean_score']:.3f}" in block


def test_the_first_screen_does_not_hide_what_failed():
    """Nothing that did not work may be quietly dropped from the first screen."""
    low = FIRST_SCREEN.lower()
    assert "lower" in low or "no gain" in low or "nothing" in low, \
        "the first screen must still say where something did not improve"


def test_the_credentialed_commands_are_untouched():
    """docs/zero_install.md holds the two commands that need the owner's credentials; the
    first screen links to it and must not inline or pre-run them."""
    doc = (ROOT / "docs/zero_install.md").read_text(encoding="utf-8")
    assert "twine upload" in doc or "uv publish" in doc
    assert "twine upload" not in README and "uv publish" not in README
