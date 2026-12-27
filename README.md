# Sheet Music Analysis

[![tests](https://github.com/Vedat-Ozkan/sheet-music-analysis/actions/workflows/test.yml/badge.svg)](https://github.com/Vedat-Ozkan/sheet-music-analysis/actions/workflows/test.yml)

See the [changelog](CHANGELOG.md) for what changed in each release.

Attach a score (MusicXML, MIDI, PDF or, where scans are read by homr, a photo of one page) in ChatGPT, or in Claude paste a score link or choose the file in the card and send the message it puts in your reply box, and get back the engraved page with the harmonic analysis drawn on it, the way a theory teacher pencils it in: Roman numerals, cadences, phrases, non-chord tones and voice leading, with numbered callouts that match a written commentary. It can also check a student's own Roman numerals and a chorale's part-writing. Live at **[sheetmusicanalysis.com](https://sheetmusicanalysis.com)**.

![Chopin, Nocturne Op. 9 No. 2, bars 1-8, analysed](site/gallery/chopin-nocturne-op9-no2-all.png)

## Install in Claude

This repository is a plugin marketplace, so you can add the newest version of the plugin straight from it.

- **Web or desktop app:** Open Plugins in the sidebar (or Customize → Plugins), choose Add → Add marketplace, enter `Vedat-Ozkan/sheet-music-analysis`, add *Sheet Music Analysis* (remove any copy from Claude's directory first), then add the connector listed on the plugin's Connectors tab. It then also works in the phone app on the same account.
- **Claude Code:** `/plugin marketplace add Vedat-Ozkan/sheet-music-analysis`, then `/plugin install sheet-music-analysis@sheetmusicanalysis`.

More detail, including Team and Enterprise settings, is on the [How to use](https://sheetmusicanalysis.com/docs.html#install) page.

## Results

Scored on 36 pieces that experts analysed separately, chord by chord (Bach chorales, Mozart and Beethoven sonatas, Chopin mazurkas), covering 1,327 bars in 61 passages. Claude Opus at medium effort worked from the notes in MusicXML files. PDF reading was outside this test. By chord: each of the expert's chords counts once and is agreed when the other reading matches it over more than half of its length; the figure is the share of the expert's chords agreed (recall):

| By chord (recall) | Key, chord and bass all match | Root of the chord matches |
|---|---|---|
| Ours against an expert | **0.694** | 0.885 |
| One expert against the other | 0.697 | 0.907 |

Ours is 99% of the experts' figure at the strict level (0.6939 / 0.6974), using pooled chord counts. Taking the difference piece by piece and weighting by bars gives +1.2 percentage points (95% range from resampling the pieces, −2.7 to +5.2). Precision, the share of our chords an expert agrees with, is 0.720. Scored by duration instead, the strict level is 0.74 for us against 0.70. How the test was run, in plain words: [`site/method.html`](site/method.html). The scores behind these figures, piece by piece: [`eval/results/ladder-multi-opus-medium-multi-alone-table.json`](eval/results/ladder-multi-opus-medium-multi-alone-table.json), read as described in [`eval/results/README.md`](eval/results/README.md).

Where the two experts disagree, matching either one earns us half credit and earns the pair nothing, so the comparison favours us a little on Beethoven and the mazurkas. Other models, including ChatGPT, have not been measured this way.

Every experiment behind these numbers, including the ones that failed, is written up in [`docs/engineering-log.md`](docs/engineering-log.md).

## How it works

```mermaid
flowchart LR
    A[MusicXML, MIDI, PDF<br/>or photo of a page] --> B[Read the notes]
    B --> C[Chat analyses the notes beat by beat]
    C --> D[Draw the marks on the score]
    D --> E[Image and printable PDF]
```

MusicXML contains the notes. A quick PDF reading works from the printed page and shades bars that may contain mistakes. Where careful reading is available, Claude or ChatGPT can read the pages closely using your plan allowance. Compare the result with your copy. If you spot a wrong note, ask for a correction and confirm the redrawn bars.

Name the bars you want or leave them out for the whole piece. A large score may need separate passages. Ask for just the chords, the phrases or the movement of the parts. For scores with more than four staves, the chat offers a piano version after showing the full score. In Claude you can also ask to hear the passage. Downloads can include MusicXML with the chord labels, a blank worksheet, MIDI and the analysis as text.

## Thanks

This project would not exist without [AnalysisGNN](https://github.com/manoskary/analysisgnn), whose chords drafted the analyses while the method was built, and still feed the evaluation scripts in `eval/`; the server no longer runs it (log 143). Our sincere thanks to its authors, **Emmanouil Karystinaios, Johannes Hentschel, Markus Neuwirth and Gerhard Widmer**, for releasing the model, its code and its trained weights openly ([code](https://github.com/manoskary/analysisgnn), [weights](https://huggingface.co/spaces/manoskary/analysisgnn/tree/main/checkpoint)). If you use this project in research, please cite their paper:

> Karystinaios, E., Hentschel, J., Neuwirth, M. and Widmer, G. AnalysisGNN: A Unified Music Analysis Model with Graph Neural Networks. *International Symposium on Computer Music Multidisciplinary Research (CMMR)*, 2025.

## Licence

Our code is under the MIT licence (`LICENSE`), except `engine/homr_read.py`, `engine/homr_staffs.py`, `engine/homr_lengths.py`, `engine/homr_ink.py`, `server/homr_decoder_in_place.py` and `server/check_homr_decoder.py`. They replace functions inside homr while homr runs, so we treat them as a change to homr: they are licensed under AGPL-3.0 (`LICENSES/AGPL-3.0.txt`) with the homr app permission (`LICENSES/homr-app-permission.md`). `engine/read_homr.py` only starts homr as a separate program and stays under MIT. The credits users can find are in `site/terms.html`; the server's `/source` address leads to this repository at the commit that is running.

## Layout

| Path | What it is |
|---|---|
| `engine/` | Parses MusicXML, engraves it with Verovio, draws an annotation list on the page, exports PNG and PDF (vector, through cairo; an image PDF where cairo is missing). |
| `engine/piano.py` | Reduces a large score to two piano staves for a clearer view; the analysis is still made on the original. Uses music21, loaded only when a reduction is asked for. |
| `engine/fonts/`, `tools/build_fonts.py` | Fonts for the text on the page. Score Serif is Liberation Serif with DejaVu's ♭ and ♮ added, so text with a flat never switches typeface; the `ScoreSerif-*.ttf` files are generated, so rebuild them with `.venv/bin/python tools/build_fonts.py` rather than editing them. |
| `docs/annotation-spec.md` | The annotation list format the chat model writes. |
| `examples/` | Hand-written annotation lists: Chopin, Nocturne Op. 9 No. 2, measures 1–8, and in `examples/engraving/` nine passages used by the engraving check. |
| `skill/`, `tools/build_skill.py` | The skill: one `SKILL.md` that tells Claude to show the card where the user chooses the score file (a link as a fallback) and use the connector's tools, plus the method that `server/app.py` also sends with every `draft_analysis` reply. The build script writes the plugin to `dist/` and refuses any file type Claude's plugin directory does not accept (only md, txt, json, yaml, png, jpeg, gif, webp and ico). |
| `plugin/`, `dist/sheet-music-analysis/` | The plugin: its manifest in `plugin/`, and the built plugin (skill plus a pointer to the connector at mcp.sheetmusicanalysis.com) in `dist/`, written by `tools/build_skill.py` and committed because the Claude plugin directory and our own marketplace (`.claude-plugin/marketplace.json`, which lists it by path and leaves the version to `plugin.json`) read it from GitHub. Rebuild after changing `skill/` or `plugin/`. |
| `engine/notes.py` | Compact text form of a score's notes: the bar format `correct_bars` takes, and the draft model's input in `eval/`. |
| `spike/` | Experiments kept for their tests and benchmarks: `spike/omr/` (PDF reading) and `spike/export/` (numerals written into MusicXML). The PDF-reading benchmark keeps its scorer (`spike/omr/compare.py`, `spike/omr/engine_check.py`), reader variants (`spike/omr/speed/variants.py`) and farm scripts, committed as scripts, notes and small result summaries only; PDFs, scores, readings, caches and installs are not. `spike/README.md` lists what is there. |
| `kit/`, `engine/from_notes.py` | The careful reading of a PDF, scanned or typeset, done by the user's own chat: when `read_pdf` or `read_fetched_pdf` reads a PDF on a platform named in the `CAREFUL_READING` setting (off by default; see the runbook), it answers at once, before any reading on the server, with a question: the careful reading or the quick one, with the time for this piece's pages in Claude and the usage, and a reading id for the PDF. A yes is `careful_reading` with that id, and no quick reading runs. Any other answer is the same reading call made again: the server remembers for an hour that it asked this person (or, in Claude, this card's pdf_id) about this file, and the second call reads. In an ordinary ChatGPT turn, whose sandbox has no internet and no helpers, the PDF is read at once and analysed, and the first drawn page of that reading ends, once per PDF and person, with a note telling the user to choose Medium effort or higher and ask for the careful reading (the app's name comes from `CHATGPT_APP_NAME`), and `careful_reading` returns no steps but a note telling the user to do the same, and that the quick analysis goes ahead if it is not drawn yet. Claude is shown the two careful-reading tools only when it is named. `careful_reading` (with the reading id, or the score_id of a quick reading) then returns the steps, starting with the same warning and a wait for the yes unless the user has already said yes to a careful reading in that chat: download the kit (`kit/notetool.py`, a measuring tool that traces staves, labels note heads and checks a note list; `kit/tool.md`, how to use it; `kit/reader.md`, how to read one page) from `/kit/NAME` on the server, or from this repository at the deployed commit where a chat's sandbox cannot reach the server; turn the PDF into page images; start one helper for each page; hand the pages in with `use_careful_reading` and the id `careful_reading` gave for this reading (each reading has its own, which keeps its send-back memory; the PDF's own score_id still works, without that memory). In Claude, a PDF of more than 6 pages is read and handed in 6 pages at a time under that one id; in ChatGPT, where a reading uses much of the plan, a PDF of more than 2 pages goes 2 pages at a time, and the chat draws those pages and asks the user before it reads more: the server keeps one record per page with every answer handed in for it (`server/careful_pages.py`, `scores/<id>.handed`) and works out the score, the next group, the notes and the one charge from that record. The score_id of any careful reading that lacks pages (not handed in, not readable, or over the limit of 20) is marked (`scores/<score_id>.partial`), so that the analysis and its card say which pages it holds. `engine/from_notes.py` joins the pages and builds the score: empty bars filled through the correction step's note writer, with slurs, staccato dots, accents, clefs and sung words. On a hand-in, `engine/picture_check.py` measures each handed-in page of the PDF it kept when the PDF arrived (`scores/pdf-<digest>.pdf`; a quick reading's record names it as `pdf_digest`), with the kit's own measuring code in two worker processes, and sends a page back once where the page has note heads the list lacks; a page it cannot measure in time, or of a kind not yet proven (octave lines, C or octave clefs, staves with their own key signature, more than four staves, a staff count other than the traced one), is taken as it is and logged. `tests/test_careful_reading.py`, `tests/test_picture_check.py`. |
| `server/`, `Dockerfile`, `Dockerfile.base` | The production MCP server (`server/app.py`): the tools ChatGPT and Claude use (`draft_analysis`, `render_analysis` and `correct_bars` for both; `read_pdf` for ChatGPT's attached PDFs; for Claude, `choose_score`, a card from which the user's browser sends the chosen file to `/upload`, and `fetch_score`, which downloads a score from a link the user pastes, refusing non-https, private addresses and IMSLP, both followed by `read_fetched_pdf` for a PDF; `play`, a small piano player, for Claude only), plus `rate_analysis` and `report_problem`, which only the ChatGPT card calls, and `send_suggestion`, which the card calls in both (reads a PDF with Audiveris through `engine/read_pdf.py` and shows the engraved result, then the chat model analyses it straight away with bars that may be misread shaded on both pages; `tests/test_read_pdf.py` runs when `AUDIVERIS` points at an Audiveris launcher), daily limits, storage in a Cloud Storage bucket that deletes stored files after 90 days. `server/deploy.sh PROJECT_ID` builds the image on Cloud Build and deploys it to Cloud Run (two instances at most, twelve calls at once each, 900 s request timeout). Run locally with `.venv/bin/python -m server.app` (port 8080, files under `out/server/`). Deploying, checking and rolling back: [`docs/runbook.md`](docs/runbook.md). |
| `site/`, `wrangler.jsonc` | The website at sheetmusicanalysis.com: landing page, how-to-use, privacy and terms, plus the clef icons the server reports to chat hosts. Static files served by Cloudflare; publish with `npx wrangler@4 deploy`. `site/.assetsignore` keeps local `.uuid` files off the site. `site/piano/` holds the chat player's piano samples; it is not in git, so run `uv run --with soundfile python tools/piano_samples.py` before publishing. |
| `openai-plugin/` | The ChatGPT listing package: `plugin.json` (listing text, icon, review test cases), `mcp.json` (the server address) and icons. Upload it zipped at platform.openai.com/plugins: `cd openai-plugin && zip -r ../out/sheet-music-analysis-openai.zip plugin.json mcp.json assets`. Bump `version` with each upload. |
| `proxy/` | A Cloudflare Worker that serves the Cloud Run server at mcp.sheetmusicanalysis.com, the address given to Claude and ChatGPT. It sends a request once more when Cloud Run refused it before our server saw it (see the runbook). It refuses the server's own `/read-work` route and any body over the server's 25 MB limit. Tested with `node --test proxy/worker.test.mjs`. Publish with `npx wrangler@4 deploy -c proxy/wrangler.jsonc`. |
| `engine/read_pdf.py`, `engine/triplets.py`, `engine/missing_staves.py` | Reading a PDF: Audiveris from our fork (https://github.com/Vedat-Ozkan/audiveris, release `5.11.0-sma.9`, AGPL-3.0; never delete a release, publish a new one), two readings with different settings started together (the second at low priority with its own time budget, stopped when the first is clean), keeping the one with fewest bars that don't add up; a PDF over 8 pages has its first 8 read (log 86), then cleaning and inferring triplets printed without a "3" (log 35). Audiveris reads text such as tempo words only with Tesseract's English data, `eng.traineddata` from https://github.com/tesseract-ocr/tessdata (Apache-2.0, pinned in `Dockerfile.base` and `.github/workflows/test.yml`), in a `tessdata` folder beside its `bin` folder. After a reading, `engine/missing_staves.py` traces the printed staves of each page with the kit's staff tracing and matches them to the staves the reading placed; bars of a system that lacks a printed staff (a five-line one, or a one-line percussion staff joined by bar lines) are named in the notice and shaded (log 316). |
| `engine/read_homr.py`, `engine/homr_pages.py`, `engine/homr_read.py`, `engine/homr_staffs.py`, `engine/homr_lengths.py`, `engine/homr_ink.py`, `engine/homr_right_bars.json` | A second PDF reader, off unless a deploy names it: with `SCAN_READER=homr` every scan is read by homr (https://github.com/liebharc/homr at commit c9e60c0, an unreleased 1.0) and every typeset PDF by `engine/read_pdf.py`. homr runs in its own Python in `/opt/homr`; `homr_read.py` looks for the staves of one page after another and reads the staves side by side, each model on one processor, and reports each page when it is read; `homr_staffs.py` reads one staff, with homr's decoder as `server/homr_decoder_in_place.py` rewrites it when the image is built (the same scores in half the time; `server/check_homr_decoder.py` stops the build if one staff is not read the same); `homr_lengths.py` replaces homr's clean-up of triplets: it chooses the note lengths that fill every bar; `homr_ink.py` looks at the picture again before every natural: homr often takes a printed double sharp (×) for one. It also looks one ledger line below every E1 and D1 of the bass clef: homr hardly ever writes a lower note, and gives C1 as E1 and B0 as D1 (log 469). And it ends every octave line where the printed dashes end: homr writes the start of most lines but the end of fewer than half (log 470). A page homr cannot read is read by `engine/read_pdf.py` alone, and left out and named to the user if that fails or finds another number of staves (log 405); the whole scan is read by `engine/read_pdf.py` only if homr read no page at all or anything else goes wrong. A bar is shaded when its chance of being right, fitted by `tools/fit_homr_right_bars.py`, is under the limit in `homr_right_bars.json`. Its packages are checked against the checksums in `server/homr-requirements.txt` and its weights against `server/homr-weights.sha256` when the image is built. Uses homr (https://github.com/liebharc/homr), licensed under AGPL-3.0; homr model weights by the homr contributors, https://github.com/liebharc/homr, licensed under CC BY-SA 4.0. |
| `engine/file_kind.py`, `engine/pictures.py` | What kind of file arrived, by its first bytes, the one check behind every way a file comes in; and a picture of a page (JPEG, PNG, WebP, HEIC, TIFF) turned into a PDF in a process of its own, with bounded pixels and memory: turned upright, at most 24 million pixels a page, without the facts a phone stores in the picture. Pictures are taken only with `SCAN_READER=homr`; a photo homr cannot read goes to nobody else. HEIC is opened by `pillow-heif` (its own code BSD-3-Clause; the libraries inside its wheel are LGPL-3.0 and GPL-2.0, see the licence file in the package). |
| `engine/midi_score.py` | Rebuilds a MIDI file as MusicXML: bars from its time signatures, a pickup where the notes show one, staves, voices and spelling. What it had to assume is written into the file, and `draft_analysis` tells the user. A file recorded by playing is refused. |
| `engine/beams.py` | Beams the notes of the scores we write ourselves (corrected bars, careful readings, MIDI files, the piano version) by the beats of the time signature. A score's own beams are never touched. |
| `engine/correct.py`, `engine/bar_writer.py` | Replaces misread bars of a reading with corrected bars in the `engine/notes.py` text form, for fixing a PDF reading in the chat. Used by the server's `correct_bars`. The first works out which part and staves the text means, fills in what it leaves out and checks it; the second changes the bar: only the notes that differ, and a voice as a whole only where its rhythm is another. `tools/corrected_bars_check.py` counts what a correction takes out of a bar. |
| `engine/part_writing.py`, `engine/check_analysis.py`, `engine/comparison.py`, `engine/notation.py`, `engine/export.py` | Voice-leading checks for chorale-style scores (the PART-WRITING CHECK in the `draft_analysis` reply); reading a student's numerals and testing each against the notes of its beat (the STUDENT CHECK), and comparing two analyses (`comparison.py`, shared with `eval/`); ABRSM and figured-bass label text; writing the numerals into the user's MusicXML as bass lyrics. All used by the skill and the server. |
| `spike/omr/bench/` | PDF reading benchmark: 23 pieces, 57 PDFs (MuseScore, LilyPond, Verovio, scans), scored at the engine's level by kind of mistake; `bench-heldout*` are unseen sets. Only the scripts are committed: `build.py` rebuilds the pieces and PDFs (some music21 encodings' licences are unverified, so they are not redistributed). |
| `engine/label_fit.py`, `engine/chord_count.py` | Whether the chord labels of a list fit the notes, and which chords a plain count over the notes gives. When the labels of a passage of 12 bars or more fit clearly worse than the counted chords, `render_analysis` once returns that count instead of the page and asks for a corrected list; the next call draws whatever it holds. Silent where the notes do not carry full chords, such as a melody. |
| `engine/draft.py` | The server's stage timings, and, for the evaluation scripts only, running the draft model and condensing its output into chords, cadences, phrase ends and non-chord tones. |
| `engine/jobs.py`, `engine/verovio_workers.py`, `engine/verovio_runner.py` | Every piece of work the server does on a score is a named function in `jobs.py` that takes and gives plain data. The server runs them in two long-lived worker processes, one per call in progress, with Verovio inside the worker. A crash, a job over its time or memory limit, or a call that is given up ends that worker and not the server; a fresh one takes its place at once. After each job a worker returns its unused memory, and one that still holds over 350 MB when its call ends is replaced. Timings, log facts and output-check reports come back with each answer. The skill, tests and tools run the same functions in their own process unless they start the pool. |
| `vendor/analysisgnn/` | Clone of the draft model for the evaluation scripts (not committed; see `.gitignore`). |

## Setup

```bash
uv sync --python 3.11
.venv/bin/python -m playwright install --only-shell chromium
.venv/bin/python -m pytest -q -rs -n auto
```

The PDF tests run only when `AUDIVERIS` points at the launcher of the reader build CI downloads (our fork's `5.11.0-sma.9`, see `.github/workflows/test.yml`); without it they are skipped, and the stock Audiveris release gives wrong results for five of them.

Render the example to `out/`:

```bash
.venv/bin/python -c "
from engine.annotate import render
from engine.annotations import AnnotationList
score = open('tests/data/chopin_nocturne_op9_no2.mxl', 'rb').read()
notes = AnnotationList.model_validate_json(open('examples/chopin_op9_no2_m1-8.json').read())
page = render(score, notes, measures=(1, 8))
open('out/example.png', 'wb').write(page.png(1, width=1600))
open('out/example.pdf', 'wb').write(page.pdf())
"
```

## Robustness

```bash
.venv/bin/python -m tools.robustness            # every score, every stage
.venv/bin/python -m tools.robustness --matching ravel
```

Runs 31 scores through reading, the note table, the note list, engraving, the draft model and rendering: Bach chorales, Classical and Romantic quartets, songs and piano music from the music21 corpus, and impressionist and early twentieth-century piano music (Ravel, Debussy, Satie, Scriabin, Rachmaninoff, Prokofiev, Schoenberg) downloaded on first use into `out/`. The downloaded transcriptions are for local testing and are not committed. Results go to `out/robustness/report.json`.

Two PDFs in `tests/data` also run through Audiveris and then the same stages, with slurs left out as in the server's default reading. Set `AUDIVERIS` to its launcher (the fork's build, as in Setup, with `eng.traineddata` in a `tessdata` folder beside its `bin` folder); when it is unavailable, these cases report `NOT RUN`. The report includes page counts, scan detection, skipped pages and the reading notice.

## Engraving check

```bash
.venv/bin/python -m tools.engraving_check --tag NAME
```

Draws nine analysed passages, from a Bach chorale to Dvořák's full orchestra, with the annotation lists in `examples/engraving/`. It counts labels that overlap or crowd the music, and places where Verovio sets dynamics, words or clef changes on top of notes. Pages go to `out/engraving/NAME/` as PNG and PDF for comparing rounds; the counts are a first filter, and the pages still need looking at.

## Evaluation

```bash
.venv/bin/python -m eval.run                                   # draft model alone, scored against expert chord labels
.venv/bin/python -m eval.review                                # Opus at medium effort reviews each passage, as the skill does
.venv/bin/python -m eval.run --reviewed out/eval/reviewed/opus-medium   # score the reviewed analyses the same way
.venv/bin/python -m eval.judge                                 # compare with what a teacher wrote about each piece
```

`eval/pieces.py` lists 25 pieces from Bach to Ravel, each paired with a published human analysis (how they were chosen is in `docs/archive/reports/Scores with published analyses.md`). Thirteen have a chord-by-chord reading by a human analyst that a script can compare against; the rest have prose only. Scores, labels and results are kept in `out/eval/` and are not committed. The review and judge steps call `claude -p`. With `ANTHROPIC_API_KEY` in `.env` (not committed) they bill to that API key, and each run's cost is added to `out/api-spend.jsonl`; without it they use the account Claude Code is signed in with.

Results, and the problems met along the way, are written up in `docs/engineering-log.md`.

The score for a reading is the share of the piece, by duration, where it agrees with the human labels: on the key, on the chord's root, on the whole chord, on the chord with its bass note, and on all of these together (`full`). `reference_fit` is the share of notes that belong to the human's chord; a low value means the bar numbers of the labels and the file do not line up.

## Draft model

AnalysisGNN drafts chords for the evaluation scripts in `eval/` and `tools/robustness.py`; the server does not run it and its image does not contain it (log 143). It runs in its own environment (`.venv-agnn`, Python 3.11, PyTorch 2.5 CPU) and `engine/draft.py` calls it as a subprocess, so the engine itself needs no ML packages.

```bash
uv venv .venv-agnn --python 3.11 && export VIRTUAL_ENV=$PWD/.venv-agnn
uv pip install torch==2.5.0 --index-url https://download.pytorch.org/whl/cpu
uv pip install pyg-lib torch-scatter torch-sparse torch-cluster -f https://data.pyg.org/whl/torch-2.5.0+cpu.html
uv pip install torch-geometric pytorch-lightning partitura music21 numpy pandas scikit-learn torchmetrics wandb tqdm gitpython scipy requests matplotlib seaborn imbalanced-learn
uv pip install --no-deps "git+https://github.com/manoskary/graphmuse.git@main"   # the PyPI 0.0.5 wheel is too old for the checkpoint
git clone --depth 1 https://github.com/manoskary/analysisgnn vendor/analysisgnn && uv pip install --no-deps -e vendor/analysisgnn
mkdir -p artifacts/models && curl -L -o artifacts/models/model.ckpt \
  https://huggingface.co/spaces/manoskary/analysisgnn/resolve/main/checkpoint/model.ckpt
```

Notes on the weights (checked 2026-10-01):

- The checkpoint comes from the author's public Hugging Face Space `manoskary/analysisgnn`, which is marked MIT. The Weights & Biases artifact named in the upstream README is no longer accessible to ordinary accounts.
- The author has called this public version "effectively deprecated" and said a better model with an open Hugging Face checkpoint will follow once a paper review finishes (quoted in upstream issue #9, May 2026).
- Two upstream quirks are worked around in `engine/models/analysisgnn_runner.py`: the Roman numeral output is decoded with the wrong table, so numerals are rebuilt from the degree, quality and inversion outputs; and the confidences of those outputs are flattened by repeated softmax, which the runner undoes.
- On this machine a full analysis of the 38-bar nocturne takes about 4.5 s and 0.8 GB of memory on CPU, model loading included.

Draft table for a range of measures:

```bash
.venv/bin/python -c "
from engine import draft
from engine.render import load_toolkit
from engine.score import ScoreIndex
score = open('tests/data/chopin_nocturne_op9_no2.mxl', 'rb').read()
print(draft.as_text(draft.draft(ScoreIndex(load_toolkit(score).getMEI())), 1, 8))
"
```

## Test score

`tests/data/chopin_nocturne_op9_no2.mxl` is a community transcription from the MuseTrainer public-domain library (https://github.com/musetrainer/library), with one change: the flat above the turn in bar 2, which printed editions have, was added. Its pedal and trill markings are incomplete, so playback is tested on `tests/data/chopin_nocturne_op9_no2_pdmx.mxl`, the same nocturne from the PDMX dataset (Long et al., CC BY 4.0; score `metadata/4/2208476.json`, marked public domain by its uploader), which marks pedal in 30 of its 35 bars and writes out the turn in bar 2. `tests/data/chopin_prelude_op28_no4_audiveris.mxl` is Audiveris 5.11.0's reading of the Mutopia Project PDF of Chopin's Prelude Op. 28 No. 4 (Mutopia-2016/10/28-468, placed in the public domain by its typesetter), kept with its reading mistakes for `tests/test_read_pdf.py`.

`tests/data/chopin-28-4-mutopia.pdf` is that born-digital public-domain Mutopia PDF (https://www.mutopiaproject.org/cgibin/piece-info.cgi?id=468); `tests/data/chopin-28-4-mutopia.mid` is the MIDI file the same page offers, made by LilyPond from the same source. `tests/data/mozart-k545-1-scan.pdf` contains pages 234–237 of the public-domain Peters edition of Mozart's sonatas, from the archive.org scan https://archive.org/details/31761034110379. Both were copied from the ignored `spike/omr` inputs documented in `spike/omr/RESULTS.md`.

`tests/data/analyses/bach-chorale-8-*.json` are real answers from the evaluation for Bach's chorale BWV 40.8, which the tests take from music21: gpt-6-luna's first list, its corrected list, and gpt-6.2-sol's (`tests/test_label_fit.py`).

MIDI test files (`tests/test_midi_scores.py`): `tests/data/chopin-op10-1-mutopia.mid` (Chopin Op. 10 No. 1, public domain, maintained by Roland Goretzki, https://www.mutopiaproject.org/cgibin/piece-info.cgi?id=914; notes held under restruck ones) and `tests/data/chopin-op9-2-mutopia.mid` (Chopin Op. 9 No. 2, Creative Commons Attribution-ShareAlike 3.0, maintained by Renato Biolcati Rinaldi, https://www.mutopiaproject.org/cgibin/piece-info.cgi?id=1590; an unmarked pickup in 12/8) are the Mutopia Project's own MIDI files, made by LilyPond. `tests/data/bach-bwv862-giantmidi-played.mid` (Bach, Prelude and Fugue in A-flat major, BWV 862, recorded by playing) is from the GiantMIDI-Piano dataset by Qiuqiang Kong, Bochen Li, Jitong Chen and Yuxuan Wang, CC BY 4.0 (https://github.com/bytedance/GiantMIDI-Piano).
