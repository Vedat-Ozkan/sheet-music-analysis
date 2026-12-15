import sys
from pathlib import Path

from engine import read_homr


def main() -> None:
    reading = read_homr.read_pdf(Path(sys.argv[1]).read_bytes())
    if not all(record["reader"] == "homr" and record["outcome"] == "done" for record in reading.passes):
        sys.exit(f"BUILD STOPPED: homr could not read the test page inside this image: {reading.passes}")
    print(f"homr read the test page without a network: {reading.passes}")


if __name__ == "__main__":
    main()
