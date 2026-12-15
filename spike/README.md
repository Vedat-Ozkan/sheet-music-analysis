# Experiments

Work that shaped the product but is not part of it. Nothing here runs on the server.

- `omr/`: PDF reading. `omr/bench*` are the reading benchmarks: the scripts that build and score each set and its `manifest.json` (which `tools/reading_coverage.py` reads); the PDFs, scores and readings are kept out of git. `omr/compare.py` and `omr/engine_check.py` are the bar-by-bar scorer the benchmarks call. `omr/speed/variants.py` runs a reader variant over the benchmarks, on this machine or spread over the spare home PCs (`omr/speed/farm/`), and writes the readings `tools/reading_coverage.py` checks; `omr/speed/results/bench-production.json` is a full benchmark run of the reader variant named `production` in `variants.py` (5.11.0-sma.2), kept so the results folder exists and as a reference. `omr/truth/` holds reference scores some tests read; it is kept out of git, and test runs in a worktree borrow it from the main checkout.
- `export/`: writing Roman numerals into MusicXML.

The investigation scripts and notes of the 2026-11-04 reading review were removed from the tree on 2026-11-21. They are in git history up to commit 2953d5b (`git show 2953d5b:spike/omr/review-2026-11-04/...`).

The reader research under `omr/speed/` (speed and pitch studies, ceilings, the solver trial, generated launchers, result files, the fork patches), the bench analysis scripts, the triplet evaluation and the first spike's page scripts were removed on 2026-12-15, as the old reader is frozen. They are in git history up to commit 3e7a16b (`git show 3e7a16b:spike/omr/speed/...`).

What each experiment found is in `docs/engineering-log.md`.
