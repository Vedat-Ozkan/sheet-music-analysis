# Sheet Music Analysis: rules for working in this repo

These are the owner's standing rules. Older detail is in the owner's memory notes for the projects folder above this repo; where they disagree, this file wins.

## Before calling anything done
- Find the root cause of every defect, then add a check that runs across the whole test corpus for that kind of defect before fixing it. A second patch round on the same code means stop and fix the design.
- Fix the whole class of bug: search for every other place with the same pattern.
- Run `tools/diff_check.py --base main AREA` for engine changes and read every changed item, not totals.
- Run `tools/page_gate.py BASE` (the branch the change will merge into) for any change to the drawing and read every score it lists as worse or as stopping; `--short` takes about two minutes while working.
- Run `tests/test_awkward.py` and the real-world inputs in `tests/data/` for any change to reading, analysis or drawing. Every file that crashed for a user goes into the test data.
- Look at produced pages full size against the original before reporting that they work. Use real inputs only, never invented demo ones.
- Test in steps: while building, the tests near the change and 2-3 real pieces; on the finished branch the full suite once and, for drawing changes, the whole page check; after a repair the checks it can affect; after each merge the page check; all public scores after about four merges and always before a release. Drop repeats, never a kind of check.
- A different model or agent reviews a branch before it is merged.
- For the full suite, have a helper run it (`.venv/bin/python -m pytest -q -rs -n auto`, about 8 minutes; set `AUDIVERIS` to run the real PDF tests) and report only failures. Report checks that could not run as NOT RUN.

## Deploying
- Production deploys only from a clean, committed tree on `main` that CI has passed. Staging may run a branch.
- Measure and quote any change that adds Cloud Run compute before deploying it. Running cost target is about US$5 a month; the Google Cloud account is a paid account, and its welcome credit ends 2027-01-05, after which costs are real charges.
- Never raise max instances or the daily limits without asking. Daily limits are shared by everyone by design; ask before changing anything about usage counting or limits.
- After a deploy, check the new revision's startup lines and errors in the logs.
- The published Claude plugin is `dist/sheet-music-analysis` on GitHub `main`, read by Claude's directory and by our own marketplace (`.claude-plugin/marketplace.json`): pushing a changed `dist/` is a plugin release. Ask first, rebuild it with `tools/build_skill.py` and bump the version in `plugin/.claude-plugin/plugin.json`.
- OpenAI fetches the server's tool list itself, from time to time and when "Rescan" is pressed on the plugin's MCPs tab at platform.openai.com/plugins. A new or changed tool reaches ChatGPT users once it passes OpenAI's automated checks, without a new plugin version; until then the old definition stays live, and a tool with a finding is held. Keep the server working with the old definitions, and every widget address they point to, until the MCPs tab shows the update as published. A new plugin ZIP version carries only the listing text, the reviewer's test cases and the release notes (read 2026-11-23 at developers.openai.com/plugins/deploy/app-review).
- ChatGPT runs its own stored copy of an app's tool list and card pages, not what the server serves at that moment. After a staging deploy that changes a tool or a card, press "Refresh tools" on the development app (ChatGPT settings, Integrations, Plugins, the app) before judging anything in a chat, wait about ten minutes (a card still ran the old page 7 minutes after a Refresh), and run a chat twice before drawing a conclusion from it. The owner has given a standing yes (2026-11-23) to pressing "Refresh tools" on the development app "sheet-music-staging" and to adding, removing or switching connectors in the owner's Claude and ChatGPT accounts when that is needed to make a test reach staging; the released apps and their settings are not covered.

## Owner decisions
- Choose the next work by where real users stop (counts from the logs, no contents), before faults that helpers find.
- Display, upload or UI choices: show real examples from both Claude and ChatGPT first; the owner decides.
- Public text (site, listings, messages users see) must be clear to someone with very basic music knowledge; explain how a number was measured; no names of software libraries (the PDF reader, the engraver and the like mean nothing to a user). Names of chat models and their effort settings, such as Sonnet at medium, are fine.
- Record problems, fixes and before/after numbers in `docs/engineering-log.md`, honestly.
- Keep agent and evaluation token use low: short fresh briefs, Sonnet for routine work, test on 2-3 pieces first, ask before anything over about US$10.
- Commit with explicit paths; never push, deploy or publish without being asked.
