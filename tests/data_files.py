from pathlib import Path

DATA = Path(__file__).parent / "data"
LOCAL = DATA / "local"


def data_files(pattern: str) -> list[Path]:
    return sorted({*DATA.glob(pattern), *LOCAL.glob(pattern)})
