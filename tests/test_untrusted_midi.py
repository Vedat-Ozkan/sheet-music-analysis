import io
import json
import random
import struct
import subprocess
import sys
import time
from pathlib import Path

import anyio
import pytest
from mcp.client.client import Client
from music21 import converter
from PIL import Image

from engine import midi_score
from engine.errors import UserError
from server import app

DATA = Path(__file__).parent / "data"
SEEDS = sorted(DATA.glob("*.mid"))


def number(value: int) -> bytes:
    out = [value & 0x7F]
    value >>= 7
    while value:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    return bytes(reversed(out))


def track(events, end: bool = True) -> bytes:
    body = b"".join(number(delta) + event for delta, event in events) + (b"\x00\xff\x2f\x00" if end else b"")
    return b"MTrk" + struct.pack(">I", len(body)) + body


def header(kind: int = 1, tracks: int = 1, ticks: int = 480) -> bytes:
    return b"MThd" + struct.pack(">IHHH", 6, kind, tracks, ticks)


def on(pitch: int, channel: int = 0) -> bytes:
    return bytes([0x90 | channel, pitch, 64])


def off(pitch: int, channel: int = 0) -> bytes:
    return bytes([0x80 | channel, pitch, 0])


def meter(count: int, power: int) -> bytes:
    return bytes([0xFF, 0x58, 4, count, power, 24, 8])


SCALE = [(0, on(60)), (480, off(60))] * 8


def notes(count: int, gap: int = 120) -> list:
    return [event for i in range(count) for event in ((0, on(40 + i % 40)), (gap, off(40 + i % 40)))]


REFUSED = {
    "random bytes after the header mark": (b"MThd" + random.Random(1).randbytes(4000), midi_score.NotMidi),
    "a header and nothing else": (header(), midi_score.NotMidi),
    "a cut-off track": ((header() + track(SCALE))[:-20], midi_score.NotMidi),
    "a track longer than the file": (header() + b"MTrk" + struct.pack(">I", 0xFFFFFFF0) + b"\x00\x90\x3c\x40", midi_score.NotMidi),
    "0 ticks a beat": (header(ticks=0) + track(SCALE), midi_score.NotMidi),
    "frames a second instead of ticks a beat": (header(ticks=0xE728) + track(SCALE), midi_score.NotMidi),
    "more tracks declared than present": (header(tracks=65535) + track(SCALE), midi_score.NotMidi),
    "two tracks in a one-track file": (header(kind=0, tracks=2) + track(SCALE) + track(SCALE), midi_score.NotMidi),
    "independent patterns": (header(kind=2) + track(SCALE), midi_score.NotMidi),
    "a time signature of 0 beats": (header() + track([(0, meter(0, 2))] + SCALE), midi_score.NotMidi),
    "a beat of 2 to the 255th": (header() + track([(0, meter(4, 255))] + SCALE), midi_score.NotMidi),
    "a bar of 255 whole notes": (header() + track([(0, meter(255, 0))] + SCALE), midi_score.NotMidi),
    "a time signature cut short": (header() + track([(0, b"\xff\x58\x01\x04")] + SCALE), midi_score.NotMidi),
    "a key of 9 sharps": (header() + track([(0, b"\xff\x59\x02\x09\x00")] + SCALE), midi_score.NotMidi),
    "a key neither major nor minor": (header() + track([(0, b"\xff\x59\x02\x00\x05")] + SCALE), midi_score.NotMidi),
    "a system message longer than the file": (header() + track([(0, b"\xf0\x8f\xff\xff\x7f")] + SCALE), midi_score.NotMidi),
    "a text longer than the file": (header() + track([(0, b"\xff\x01\x8f\xff\xff\x7f")] + SCALE), midi_score.NotMidi),
    "a length of five bytes": (header() + track([(0, b"\xff\x01\x8f\xff\xff\xff\x7f")] + SCALE), midi_score.NotMidi),
    "a note with no message before it": (header() + track([(0, bytes([60, 64]))]), midi_score.NotMidi),
    "a pitch above 127": (header() + track([(0, bytes([0x90, 200, 64])), (480, bytes([0x80, 200, 0]))]), midi_score.NotMidi),
    "note-offs only": (header() + track([(120, off(60 + i % 12)) for i in range(200)]), midi_score.NoNotes),
    "notes never released": (header() + track([(0, on(60 + i % 12)) for i in range(5000)]), midi_score.NoNotes),
    "drums only": (header() + track([(0, on(36, 9)), (480, off(36, 9))] * 8), midi_score.NoNotes),
    "2000 time signatures and no notes": (header() + track([(0, meter(3 + i % 5, 2)) if i % 2 else (480, b"\xff\x01\x00") for i in range(4000)]), midi_score.NoNotes),
    "one note after a huge silence": (header() + track([(0, on(60)), (480, off(60)), (0x0FFFFFFF, on(62)), (480, off(62))]), midi_score.PlayedIn),
    "notes one tick apart": (header() + track(notes(9000, 1)), midi_score.PlayedIn),
    "a note held for a huge time": (header() + track([(0, on(60)), (0x0FFFFFFF, off(60))]), midi_score.TooLarge),
    "300,000 notes": (header() + track(notes(300_000)), midi_score.TooLarge),
    "an 88-note chord every 16th, 2000 times": (header() + track([e for _ in range(2000) for e in [(0, on(p)) for p in range(21, 109)] + [(120, off(21))] + [(0, off(p)) for p in range(22, 109)]]), midi_score.TooLarge),
    "9,000 notes in more than 1,000 bars": (header() + track(notes(9000, 240)), midi_score.TooLarge),
    "40 parts": (header(tracks=40) + b"".join(track(SCALE) for _ in range(40)), midi_score.TooLarge),
    "four held notes in each of 32 tracks over 990 bars": (header(tracks=32) + b"".join(track(
        [(240 if v else 0, on(40 + t + 12 * v)) for v in range(4)] + [(480 * 4 * 990, off(40 + t))] + [(240, off(40 + t + 12 * v)) for v in range(1, 4)])
        for t in range(32)), midi_score.TooLarge),
    "2,001 time signatures in one track": (header() + track([(1, meter(3, 2)) for _ in range(2001)] + SCALE), midi_score.TooLarge),
    "10,001 notes struck and never released but one": (header() + track([(0, on(60)) for _ in range(10_001)] + [(480, off(60))]), midi_score.TooLarge),
    "9,900 notes in triplets with rests between": (header() + track([e for i in range(9900) for e in ((70 * (i % 3), on(30 + i * 7 % 60)), (10, off(30 + i * 7 % 60)))]), midi_score.TooLarge),
}

REBUILT = {
    "running status": header() + track([(0, on(60)), (480, bytes([60, 0])), (0, bytes([62, 64])), (480, bytes([62, 0]))]),
    "one track": header(kind=0) + track(SCALE),
    "no end mark on the track": header() + track(SCALE, end=False),
    "bytes after the last track": header() + track(SCALE) + b"\x00\x00\x00",
    "a tempo of 0": header() + track([(0, b"\xff\x51\x03\x00\x00\x00")] + SCALE),
    "a tempo of 60 million beats a minute": header() + track([(0, b"\xff\x51\x03\x00\x00\x01")] + SCALE),
    "the slowest tempo": header() + track([(0, b"\xff\x51\x03\xff\xff\xff")] + SCALE),
    "pitches 0 and 127": header() + track([(0, on(0)), (0, on(127)), (480, off(0)), (0, off(127))] * 4),
    "the same pitch struck again while held": header() + track([(0, on(60)), (240, on(60)), (240, off(60)), (240, off(60))] * 4),
    "a key signature cut short": header() + track([(0, b"\xff\x59\x01\x02")] + SCALE),
    "a bar of a 64th note": header() + track([(0, meter(1, 6))] + SCALE),
    "program changes and pressure": header() + track([(0, bytes([0xC0, 5])), (0, bytes([0xD0, 9]))] + SCALE),
    "the only time signature after the last note": header() + track(SCALE + [(480 * 400, meter(3, 2))]),
    "32 parts": header(tracks=32) + b"".join(track(notes(30, 240)) for _ in range(32)),
}


@pytest.mark.parametrize("name", REFUSED)
def test_a_hostile_midi_file_is_refused_plainly_and_quickly(name):
    data, refusal = REFUSED[name]
    started = time.monotonic()
    with pytest.raises(refusal):
        midi_score.rebuild(data)
    assert time.monotonic() - started < 5


def test_a_midi_file_that_takes_too_much_memory_is_refused_before_it_takes_it():
    signatures = track([(1, meter(3 + i % 5, 2)) for i in range(1999)])
    tracks = 24_000_000 // len(signatures)
    with pytest.raises(midi_score.TooLarge, match="memory"):
        midi_score.rebuild_apart(header(tracks=tracks + 1) + signatures * tracks + track(SCALE))


PNG = io.BytesIO()
Image.new("L", (800, 600), 255).save(PNG, "PNG")


@pytest.mark.parametrize("module, work, data", [("midi_score", "rebuild(data)", header() + track(SCALE)), ("pictures", "_converted(data, 'PNG')", PNG.getvalue())], ids=["MIDI", "picture"])
def test_a_small_file_takes_one_thread_and_under_half_of_the_memory_its_process_may_take(module, work, data):
    code = f"import sys; from engine import {module}; data = sys.stdin.buffer.read(); {module}.{work}; print(open('/proc/self/status').read(), 'Limit:', {module}.MEMORY)"
    shown = subprocess.run([sys.executable, "-c", code], input=data, capture_output=True, check=True, cwd=DATA.parent.parent).stdout.decode()
    taken = {name.strip(): value.split()[0] for name, _, value in (line.partition(":") for line in shown.splitlines()) if value.strip()}
    assert int(taken["Threads"]) == 1
    assert int(taken["VmPeak"]) * 1024 < int(taken["Limit"]) / 2


@pytest.mark.parametrize("name", REBUILT)
def test_an_odd_but_readable_midi_file_is_rebuilt(name):
    assert midi_score.rebuild(REBUILT[name])


def mutated(data: bytes, rng: random.Random) -> bytes:
    changed = bytearray(data)
    for _ in range(rng.choice((1, 2, 4, 16))):
        if not changed:
            break
        at = rng.randrange(len(changed))
        kind = rng.randrange(5)
        if kind == 0:
            changed[at] = rng.randrange(256)
        elif kind == 1:
            changed[at:at] = rng.randbytes(rng.randrange(1, 8))
        elif kind == 2:
            del changed[at:at + rng.randrange(1, 8)]
        elif kind == 3:
            changed[at] = rng.choice((0x00, 0x7F, 0x80, 0xFF, 0xF0, 0xF7, 0x2F, 0x51, 0x58, 0x59))
        else:
            del changed[at:]
    return bytes(changed)


@pytest.mark.parametrize("seed", SEEDS, ids=lambda path: path.name)
def test_a_damaged_real_midi_file_is_rebuilt_or_refused_plainly(seed):
    rng = random.Random(seed.name)
    for _ in range(60):
        started = time.monotonic()
        try:
            midi_score.rebuild(mutated(seed.read_bytes(), rng))
        except UserError:
            pass
        assert time.monotonic() - started < midi_score.SECONDS


def test_a_midi_file_too_large_to_analyse_gets_one_sentence_and_the_log_says_which_limit(monkeypatch, tmp_path, capsys):
    attached = {"notes": REFUSED["300,000 notes"][0], "bars": REFUSED["a note held for a huge time"][0]}

    async def download(url):
        return attached[url]

    monkeypatch.setattr(app, "store", app.LocalStore(tmp_path))
    monkeypatch.setattr(app, "download", download)

    async def go(url):
        async with Client(app.mcp) as client:
            return await client.call_tool("draft_analysis", {"score_file": {"download_url": url, "file_id": url}})

    for url in attached:
        result = anyio.run(go, url)
        assert result.is_error
        assert " ".join(part.text for part in result.content if part.type == "text") == app.MIDI_REFUSED[midi_score.TooLarge]
    causes = [json.loads(line).get("cause") for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    assert f"more than {midi_score.MAX_NOTES:,} notes" in causes and f"more than {midi_score.MAX_BARS:,} bars" in causes


def covers_every_note(bars: list, played: list) -> bool:
    lengths = {bar.label: midi_score.Meter(bar.start, *map(int, bar.label.split("/"))).bar_length for bar in bars}
    return (bars[0].start == 0 and bars[-1].end >= max(n.end for n in played) > bars[-1].start
            and all(a.end == b.start for a, b in zip(bars, bars[1:]))
            and all(0 < bar.end - bar.start <= lengths[bar.label] for bar in bars))


def generated(rng: random.Random) -> bytes:
    events = []
    for _ in range(rng.randrange(0, 6)):
        events.append((rng.randrange(0, 40) * 240, meter(rng.randrange(1, 8), rng.randrange(1, 4))))
    for _ in range(rng.randrange(1, 40)):
        start, pitch = rng.randrange(0, 60) * 120, rng.randrange(36, 90)
        events += [(start, on(pitch)), (start + rng.randrange(1, 16) * 120, off(pitch))]
    events.sort(key=lambda event: event[0])
    return header() + track([(at - before, event) for (at, event), before in zip(events, [0] + [at for at, _ in events])])


@pytest.mark.parametrize("seed", range(300))
def test_bar_lines_cover_every_note_for_any_time_signatures(seed):
    events = midi_score.read_events(generated(random.Random(seed)))
    played = [n for notes in events.tracks for n in notes]
    bars, _ = midi_score.bars_of(events.meters, played)
    assert covers_every_note(bars, played)


@pytest.mark.parametrize("path", SEEDS, ids=lambda path: path.name)
def test_bar_lines_of_a_real_midi_file_cover_every_note(path):
    events = midi_score.read_events(path.read_bytes())
    played = [n for notes in events.tracks for n in notes]
    bars, _ = midi_score.bars_of(events.meters, played)
    assert covers_every_note(bars, played)


def test_time_before_the_first_time_signature_is_in_4_4_and_not_called_assumed():
    rebuilt = midi_score.rebuild(header() + track(SCALE[:8] + [(0, meter(3, 2))] + SCALE))
    bars = list(converter.parse(rebuilt, format="musicxml").parts[0].getElementsByClass("Measure"))
    assert [bar.duration.quarterLength for bar in bars] == [4, 3, 3, 3]
    assert [len(bar.notes) for bar in bars] == [4, 3, 3, 2]
    assert midi_score.METER_ASSUMED not in midi_score.assumed_in(rebuilt.decode())
