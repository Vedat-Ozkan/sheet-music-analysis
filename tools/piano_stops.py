"""Makes the piano version of every whole score, loads it into the engraver without drawing it, and groups the scores that stop
with an error by cause. Counted apart: a refusal with a message for the user, and a score written for piano, which is given as it
is. Reads tests/data without tests/data/users, or the scores named in --list. Each score has its own process, so one that crashes
it or takes longer than --seconds is counted too.
    PYTHONPATH=. .venv/bin/python tools/piano_stops.py --list scores.txt --out stops.json"""
import argparse
import json
import subprocess
import sys
import traceback
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from engine import annotate
from engine.annotations import AnnotationList
from engine.errors import UserError
from engine.piano import is_for_solo_piano
from tools.piano_check import DATA, _data, scores


def made(path: Path) -> tuple[str, str]:
    try:
        if is_for_solo_piano(_data(path)):
            return "written for piano, given as it is", ""
        annotate._piano_version(_data(path), AnnotationList(annotations=[]), None)
    except UserError as error:
        return "refused", str(error)
    except Exception as error:
        place = [frame.name for frame in traceback.extract_tb(error.__traceback__) if "/engine/" in frame.filename or frame.name == "made"][-1]
        return f"error: {type(error).__name__} in {place}", str(error)[:150]
    return "made", ""


def watched(path: str, seconds: int) -> tuple[str, str]:
    try:
        run = subprocess.run([sys.executable, __file__, "--one", path], capture_output=True, text=True, timeout=seconds)
    except subprocess.TimeoutExpired:
        return f"not finished in {seconds} seconds", ""
    return json.loads(run.stdout.splitlines()[-1]) if run.returncode == 0 else (f"crash: exit code {run.returncode}", run.stderr[-150:])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--list", type=Path, help="a file with one score path per line")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--seconds", type=int, default=600)
    args = parser.parse_args()
    paths = args.list.read_text().splitlines() if args.list else [str(p) for p in scores() if "users" not in p.relative_to(DATA).parts]
    found = defaultdict(dict)
    with ThreadPoolExecutor(2) as pool:
        for done in as_completed(jobs := {pool.submit(watched, path, args.seconds): path for path in paths}):
            result, message = done.result()
            found[result][jobs[done]] = message
            args.out.write_text(json.dumps(found, indent=1))
    print("\n".join(f"{len(paths)} {result}" for result, paths in sorted(found.items(), key=lambda item: -len(item[1]))))


if __name__ == "__main__":
    print(json.dumps(made(Path(sys.argv[2])))) if sys.argv[1:2] == ["--one"] else main()
