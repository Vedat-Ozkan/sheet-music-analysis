import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RAVEL = ROOT / "tests/data/local/hidden_staves/ravel-jeux-d-eau.mxl"
SYMPHONY = ROOT / "tests/data/piano/dvorak-9-2.mxl"


@pytest.mark.skipif(not RAVEL.exists(), reason="tests/data/local is not on this computer")
def test_no_line_is_so_full_that_signs_lie_on_the_notes_before_them(tmp_path):
    found = tmp_path / "lines.jsonl"
    subprocess.run([sys.executable, ROOT / "tools/line_fill_check.py", RAVEL, "--out", found], check=True, capture_output=True)
    page = json.loads(found.read_text())
    assert max(fill for fill, bars in zip(page["fills"], page["bars"]) if bars > 1) <= 1.26
    assert sum(page["touching"]) <= 3
    assert page["pages"] < 17


def test_a_score_with_lines_taller_than_the_paper_gets_lines_for_its_wider_printed_page(tmp_path):
    found = tmp_path / "lines.jsonl"
    subprocess.run([sys.executable, ROOT / "tools/line_fill_check.py", SYMPHONY, "--out", found], check=True, capture_output=True)
    page = json.loads(found.read_text())
    assert min(page["fills"][:-1]) > 0.6
    assert page["pages"] < 14
