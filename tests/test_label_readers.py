import json
import re
from pathlib import Path

import pytest

from engine import comparison, harmony, output_checks
from engine.score import read_key
from tests.conftest import MAIN, ROOT

PAIRS = [tuple(line.split("\t")) for line in (Path(__file__).parent / "data" / "label_pairs_in_use.tsv").read_text().splitlines()]
EXTENSION = re.compile(r"(9|11|13)(?=/|$)")
FLAT_THIRD_IN_MINOR = re.compile(r"b[iI]{3}(?![iIvV])")


def intended_difference(key: str, label: str) -> str | None:
    if EXTENSION.search(label.replace("/o", "ø").split("/")[0] + "/"):
        return "the engine reader drops 9ths, 11ths and 13ths"
    if key[0].islower() and FLAT_THIRD_IN_MINOR.match(label):
        return "music21 flattens the natural-minor third again, the engine reader flattens the major one"
    return None


def readings(key: str, label: str):
    ours, theirs = harmony.chord(key, label), comparison.sounding(key, label)
    return (ours.tones, ours.bass), (theirs.tones, theirs.bass) if theirs else None


def test_both_readers_agree_outside_the_intended_differences():
    unreadable, unintended = [], []
    for key, label in PAIRS:
        ours, theirs = readings(key, label)
        if theirs is None:
            unreadable.append(f"{key}: {label}")
        elif ours != theirs and not intended_difference(key, label):
            unintended.append(f"{key}: {label}")
    assert not unreadable, f"music21 cannot read {len(unreadable)}: {unreadable}"
    assert not unintended, f"readers disagree on {len(unintended)}: {unintended}"


@pytest.mark.parametrize("written, key", [
    ("E", "E"), ("e", "e"), ("E:", "E"), ("bb", "bb"), ("B-", "Bb"), ("G\u266f", "G#"), ("E minor", "e"), ("e minor", "e"), ("E Minor", "e"),
    ("E min", "e"), ("e major", "E"), ("Eb major", "Eb"), ("E\u266d major", "Eb"), ("E- major", "Eb"), ("Em", "e"), ("C#m", "c#"), ("Bbm", "bb"),
    ("e-moll", "e"), ("es-moll", "eb"), ("As-dur", "Ab"), ("b-moll", "bb"), ("B-dur", "Bb"), ("H-moll", "b"), ("fis-moll", "f#"), ("Cis-Dur", "C#"),
    ("E-flat minor", "eb"), ("E flat major", "Eb"), ("F sharp minor", "f#"), ("A-flat major", "Ab"), ("c Sharp minor:", "c#"), ("B flat", "Bb"),
    ("E flattened", None), ("E-major", None), ("CM", None), ("H", None), ("Cb#", None), ("D / modal", None), ("C major or A minor", None), ("", None),
])
def test_a_key_is_read_as_it_is_written(written, key):
    assert read_key(written) == key


def harmony_keys(node) -> list[str]:
    if isinstance(node, list):
        return [key for child in node for key in harmony_keys(child)]
    if not isinstance(node, dict):
        return []
    own = [node["key"]] if node.get("type") == "harmony" and node.get("key") else []
    return own + [key for child in node.values() for key in harmony_keys(child)]


def test_every_key_in_every_stored_analysis_is_read():
    folders = [ROOT / "tests" / "data", ROOT / "examples", ROOT / "eval" / "results", MAIN / "out" / "eval" / "reviewed"]
    written = {key for key, _ in PAIRS}
    for folder in folders:
        for path in folder.rglob("*.json"):
            written.update(harmony_keys(json.loads(path.read_text())))
    assert len(written) > 20
    assert sorted(key for key in written if read_key(key) is None) == []
    assert all(read_key(key) == key for key in written if re.fullmatch(r"[A-Ga-g][#b]*", key))


def test_every_key_in_every_stored_text_download_of_a_real_call_is_read():
    downloads = sorted((ROOT / "tests" / "data" / "users").rglob("*.rntxt"))
    if not downloads:
        pytest.skip("users' files are kept out of the repository")
    assert [path.name for path in downloads if not all(output_checks.romantext_keys(path.read_text()))] == []
