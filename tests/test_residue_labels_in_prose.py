"""No document or comment in this repository may name a FAT10 residue with the wrong letter.

A review caught `L31` written in a code comment, a progress note and a test fixture where the
committed MD data has `K31`. The label passed every existing check because `residue_positions`
reads only the number, so a wrong residue identity could be pinned by a regression test. This
scans the prose and the source for residue labels and checks each against
analysis/md_interface_scores.json, which is the one place those labels come from.
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AA = "ACDEFGHIKLMNPQRSTVWY"
LABEL = re.compile(rf"\b([{AA}])(\d{{1,4}})\b")
SCANNED = ("*.md", "docs/*.md", "results/*.md", "skills/*.md",
           "agent/*.py", "analysis/*.py", "scripts/*.py", "tests/*.py", "api/*.py")
# This file deliberately holds the wrong label as the example the check exists for.
SELF = Path(__file__).name


def _truth() -> dict[int, str]:
    data = json.loads((ROOT / "analysis" / "md_interface_scores.json").read_text(encoding="utf-8"))
    scores = next(iter(data.values()))
    return {int(re.search(r"\d+", k).group()): k[0] for k in scores}


def test_the_md_file_itself_is_well_formed():
    truth = _truth()
    assert truth, "no residue labels found in analysis/md_interface_scores.json"
    assert truth[31] == "K" and truth[60] == "R"        # the two transient UBL1 contacts
    assert {truth[p] for p in (160, 161, 162, 163, 164, 165)} == {"C", "Y", "G", "I"}


def test_no_file_names_a_fat10_residue_with_the_wrong_letter():
    truth = _truth()
    wrong = []
    for pattern in SCANNED:
        for path in sorted(ROOT.glob(pattern)):
            if path.name == SELF:
                continue
            for lineno, text in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                for match in LABEL.finditer(text):
                    aa, pos = match.group(1), int(match.group(2))
                    if pos not in truth or truth[pos] == aa:
                        continue
                    # A wrong label is allowed only where the line also names the right one,
                    # i.e. where the text is recording the mistake rather than making it
                    # ("wrote L31 where the MD data has K31"). Nothing else gets a pass.
                    if f"{truth[pos]}{pos}" in text:
                        continue
                    wrong.append(f"{path.relative_to(ROOT)}:{lineno} wrote "
                                 f"{match.group(0)} but the MD data has {truth[pos]}{pos}")
    assert not wrong, "residue labels contradicting analysis/md_interface_scores.json:\n" + \
                      "\n".join(wrong)


def test_the_scan_would_catch_a_wrong_label(tmp_path):
    """The check is only worth having if it fails on the mistake it was written for."""
    truth = _truth()
    sample = "the dossier reported L31 and R60 as contacts"
    found = [(m.group(0), truth[int(m.group(2))] + m.group(2))
             for m in LABEL.finditer(sample)
             if int(m.group(2)) in truth and truth[int(m.group(2))] != m.group(1)]
    assert found == [("L31", "K31")]


def test_a_line_that_records_the_mistake_is_allowed_but_only_with_the_right_label():
    """Prose documenting the error may quote it, as long as it also gives the correct label."""
    truth = _truth()

    def flagged(text: str) -> bool:
        for m in LABEL.finditer(text):
            aa, pos = m.group(1), int(m.group(2))
            if pos in truth and truth[pos] != aa and f"{truth[pos]}{pos}" not in text:
                return True
        return False

    assert flagged("the dossier reported L31 as a contact")
    assert not flagged("L31 was written where the MD data has K31")
