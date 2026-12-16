"""Fits the chance that a bar homr read is right: python -m tools.fit_homr_right_bars BARS.json

BARS.json is a list of {"work": name, "tuning": true or false, "right": true or false, "signs": four numbers}, one for each bar of
the correct score that homr read. Bars are paired with the reading in order, by the pitches they share. "right" means that notes
(staff, pitch, start, length), rests and starts of ties are all the same. "signs" is engine.read_homr.signs_of_doubt of the
certainties homr_read.py wrote into that bar of the page, one list for each part. Left out: bars homr missed, bars of a page our
reader read, and bars of a line whose staves differ in their number of bars, because these are shaded anyway.
The limit is the lowest at which 80% of the unmarked tuning bars are right, each work judged by a fit without it.
The shipped weights, written to engine/homr_right_bars.json, are fitted on every bar given."""
import json
import sys
from pathlib import Path

import numpy as np

FITTED = Path(__file__).parent.parent / "engine" / "homr_right_bars.json"
RIGHT_WHEN_UNMARKED = 0.8
SMALL_WEIGHTS = 1.0


def chances(weights: np.ndarray, signs: np.ndarray) -> np.ndarray:
    return 1 / (1 + np.exp(-weights[0] - signs @ weights[1:]))


def fit(signs: np.ndarray, right: np.ndarray) -> np.ndarray:
    middle, spread = signs.mean(axis=0), signs.std(axis=0)
    inputs = np.column_stack([np.ones(len(signs)), (signs - middle) / spread])
    penalty = SMALL_WEIGHTS * np.diag([0, *np.ones(signs.shape[1])])
    weights = np.zeros(inputs.shape[1])
    for _ in range(30):
        expected = 1 / (1 + np.exp(-inputs @ weights))
        curvature = (inputs * (expected * (1 - expected))[:, None]).T @ inputs + penalty
        weights += np.linalg.solve(curvature, inputs.T @ (right - expected) - penalty @ weights)
    slopes = weights[1:] / spread
    return np.array([weights[0] - slopes @ middle, *slopes])


def main() -> None:
    bars = json.loads(Path(sys.argv[1]).read_text())
    work, tuning, right = (np.array([bar[key] for bar in bars]) for key in ("work", "tuning", "right"))
    signs = np.array([bar["signs"] for bar in bars])
    unseen = np.zeros(len(bars))
    for one in np.unique(work[tuning]):
        unseen[work == one] = chances(fit(signs[tuning & (work != one)], right[tuning & (work != one)]), signs[work == one])
    limit = next(limit for limit in np.arange(0, 1, 0.01) if right[tuning & (unseen >= limit)].mean() >= RIGHT_WHEN_UNMARKED)
    if (~tuning).any():
        unseen[~tuning] = chances(fit(signs[tuning], right[tuning]), signs[~tuning])
    for name, chosen in (("tuning", tuning), ("final", ~tuning)):
        if chosen.any():
            unmarked = chosen & (unseen >= limit)
            print(f"{name}: {unmarked.sum() / chosen.sum():.1%} of {chosen.sum()} bars unmarked, {right[unmarked].mean():.1%} of them right")
    start, *weights = fit(signs, right).round(4).tolist()
    FITTED.write_text(json.dumps({"start": start, "weights": weights, "limit": round(float(limit), 2)}) + "\n")


if __name__ == "__main__":
    main()
