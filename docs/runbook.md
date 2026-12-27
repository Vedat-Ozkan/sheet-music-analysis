# Runbook

Google Cloud project `sheet-music-analysis`, region `us-central1`.

## What runs where

| | Cloud Run service | Address |
|---|---|---|
| Production | `sheet-music-analysis` | `https://mcp.sheetmusicanalysis.com/mcp` (the `proxy/` Worker in front of Cloud Run) |
| Staging | `sheet-music-analysis-staging` | its run.app address, sign-in required (a redeploy keeps staging open or closed as it was; only its first deploy sets sign-in) |

The revision serving traffic, and the last few:

```bash
gcloud run services describe sheet-music-analysis --region us-central1 --project sheet-music-analysis --format='value(status.latestReadyRevisionName,status.traffic)'
gcloud run revisions list --service sheet-music-analysis --region us-central1 --project sheet-music-analysis --limit 4
```

Each production deploy tags the commit it deployed `prod-<revision>` (for example `prod-00062-fzf`), so `git tag -l 'prod-*'` lists what has been live.

## Deploy

```bash
SCAN_READER=homr CAREFUL_READING=chatgpt,claude ASK_FOR_FEEDBACK=yes server/deploy.sh sheet-music-analysis   # production, scans and photos read by homr; ASK_FOR_FEEDBACK= until send_feedback is published (below)
server/deploy.sh sheet-music-analysis staging    # staging
```

- Production deploys only from a clean checkout of `origin/main` that CI has passed; the script refuses anything else. "Passed" means a successful full run of the `tests` workflow (all four test groups ran; a text-only run does not count) on any commit with the same files as the commit being deployed, leaving out `docs/engineering-log.md` and `CHANGELOG.md` (`server/ci-passed.sh`). So the pull request's run counts when `main` holds exactly what it tested, and so does the run of an earlier commit on `main` when only those two logs changed since. If `main` differs from the last fully tested files in any other text, start the workflow by hand (GitHub, Actions, tests, Run workflow) on `main`; a manual run is always the full suite. Staging may run a branch.
- Measure and quote any change that adds Cloud Run compute first. Never raise max instances or the daily limits without asking.
- A change to `Dockerfile.base`, `pyproject.toml` or `uv.lock` rebuilds the base image first (a few minutes longer).
- Production has run with `SCAN_READER=homr` since 2026-12-16 (revision 00076-hn7). Every deploy sets the reader again, so a deploy without it takes scans back to our reader and refuses photos. Scans are read by homr only when the deploy names it: `SCAN_READER=homr` before `server/deploy.sh`, for staging or production, with the same checks as any other deploy (logs 301 and 303). **A production deploy that does not name it is refused**: `SCAN_READER=homr`, or `SCAN_READER=` for our reader. On staging, unset means our reader. The first and last lines of the deploy say which reader it sets. homr has its own base image. The image build, on both stages, stops with a line starting `BUILD STOPPED` if homr's weights are not the tested ones, or if homr cannot read `tests/data/chopin-op67-small-page-scan.pdf` inside the new image without a network. In the logs, `passes` of a `read_pdf_work` line names the reader of each page; `"outcome": "given up"` means our reader took over. `reader_exits` on a page says that homr's process ended before that page was read, with its exit code (-9: stopped by the system, in our tests for want of memory); a second process then read the page, unless its outcome says otherwise.
  - Switching on in production, after it was off: the production command above. Check that the new revision's `server imported` line says `"homr_reads_scans": true`, send one public scan and look for `"reader": "homr"` in its `passes`, and only then publish the site, whose credits link to the server's `/source`. The site also says that photos are taken, which is true only while homr is on.
  - Switching off at once, without a build: `gcloud run services update sheet-music-analysis --region us-central1 --project sheet-music-analysis --update-env-vars SCAN_READER=`. It starts a new revision of the same image with our reader; if traffic is pinned to a revision, send it on with `--to-latest` (Roll back, below). Every deploy after that names our reader until homr is wanted again: `SCAN_READER= CAREFUL_READING=chatgpt,claude ASK_FOR_FEEDBACK=yes server/deploy.sh sheet-music-analysis`. Going back to an earlier revision also works: a revision keeps the reader it was deployed with. Photos are refused again from that moment, with a plain sentence, and the tools and the upload card stop naming them; the published texts do not change by themselves and have to be taken back by hand:
    - the site: the sentences on photos in `site/docs.html`, `site/index.html` and `site/privacy.html`, and the credits in `site/terms.html`, which say homr does the reading;
    - the Claude plugin, which needs a plugin release: `plugin/README.md`, `plugin/.claude-plugin/plugin.json` and `skill/SKILL.md` (the description, step 2 and the last part), then their copies in `dist/` with `tools/build_skill.py`;
    - the ChatGPT package, which needs a new upload at OpenAI: `openai-plugin/plugin.json`, and the listing texts for both products in `docs/listing.md`.
  - Either way, scans sent again are read again by the reader now in use, and readings already made keep their score ids. A question asked before the change finds the reading made before or after it.
- The careful reading of PDFs is offered only on the platforms the deploy names: `CAREFUL_READING=chatgpt`, `CAREFUL_READING=claude` or `CAREFUL_READING=chatgpt,claude` before `server/deploy.sh`. Every deploy sets it again. A production deploy with it unset is refused; `CAREFUL_READING=` (set, empty) switches the offer off everywhere. On staging, unset still means off. When it names a platform, the deploy first checks that the kit is on GitHub at the commit being deployed (the chats fetch it from there) and stops if it is not: push the commit first.
  - A platform not named gets no question before a PDF is read and no note about it in the reading result. Claude, not named, is not shown `careful_reading` and `use_careful_reading` at all. ChatGPT always lists both tools and they always work, so OpenAI's reviewer can run them; on every platform the steps `careful_reading` returns begin with the usage warning and a wait for the user's yes, unless the user has already said yes to a careful reading in that chat.
  - For ChatGPT the order is: deploy without `chatgpt` in `CAREFUL_READING`, wait until the plugin's MCPs tab at platform.openai.com/plugins lists `careful_reading` and `use_careful_reading` as published (OpenAI scans the server itself, or press "Rescan" there), and only then add `chatgpt`.
- Returning ChatGPT users are asked for feedback only after a deploy with `ASK_FOR_FEEDBACK=yes`. First deploy with `ASK_FOR_FEEDBACK=` (set, empty) and wait until the plugin's MCPs tab lists `send_feedback` as published: before that the chat has no tool to pass an answer on, and the question counts as asked for 30 days. Days of first use are recorded either way. After that, every deploy names it, and a production deploy with it unset is refused.
- When a release makes the server keep or send something the live privacy page does not name, the site is published first, with the new date on `site/privacy.html`, and the server is deployed after it. The release with the feedback question is such a one: days of first use are recorded from its first deploy, whatever `ASK_FOR_FEEDBACK` says.
- `CHATGPT_APP_NAME` is the app's name as ChatGPT lists it, used in the notes that tell a user in an ordinary turn to start the careful reading at Medium effort or higher (at the end of the first drawn page of a quick reading, and after a yes to `careful_reading`); it defaults to Sheet Music Analysis, and `server/deploy.sh` sets sheet-music-staging on staging.

## Roll back

Find the previous revision with the `revisions list` command above (or the `rollback` revision in the release's log entry), then send all traffic to it:

```bash
gcloud run services update-traffic sheet-music-analysis --region us-central1 --project sheet-music-analysis --to-revisions=sheet-music-analysis-<previous-revision>=100
```

Put the revision's own suffix in place of `<previous-revision>` (it looks like `00064-tcs`); the command does nothing useful until you do.

Only a revision whose image is still in the registry can start. `server/deploy.sh` tags each production image `prod-<revision>` (as the git tag) and keeps that tag on the newest three only; tagged images are never cleaned up, untagged ones are, so the last three production revisions can always be rolled back to, and older ones cannot. Check with `gcloud artifacts docker images list us-central1-docker.pkg.dev/sheet-music-analysis/sheet-music-analysis/server --include-tags`.

Traffic stays pinned to that revision: the next deploy gets none until `gcloud run services update-traffic sheet-music-analysis --region us-central1 --project sheet-music-analysis --to-latest` is run.

## After a deploy

Startup lines and errors of the new revision (a clean start logs `server imported` and `STARTUP TCP probe succeeded`, with only Python and Cloud Trace deprecation warnings):

```bash
gcloud logging read 'resource.type="cloud_run_revision" AND resource.labels.revision_name="sheet-music-analysis-<new-revision>"' --project sheet-music-analysis --limit 30 --order asc
gcloud logging read 'resource.type="cloud_run_revision" AND resource.labels.revision_name="sheet-music-analysis-<new-revision>" AND severity>=ERROR' --project sheet-music-analysis --freshness 1d
```

`<new-revision>` is the suffix the deploy printed, or the first one in the `revisions list` output above.

Tool calls since the deploy: `.venv/bin/python -m tools.usage_report --days 1`. Cost: `.venv/bin/python -m tools.cost_report`.

A PDF read runs inside a request of its own (`POST /read-work`, sent by the server to its own run.app address, `OWN_ADDRESS`, which `server/deploy.sh` sets), so the instance that reads keeps its processor whichever instance the waiting calls reach (log 173). The request names the instance that sent it (`x-read-machine`); another instance answers 409 and the sender asks again, up to four times, then sends it without the name so that any instance takes it (log 223). So a few `POST /read-work` 409 lines before a read are normal. If that request is refused before it starts, the read runs on the instance that got the call, as it did before, and the log has a warning `read_pdf_work was not taken as a request of its own; reading here`. Staging refuses it while sign-in is required, so every staging read logs that warning unless staging is open:

```bash
gcloud logging read 'resource.type="cloud_run_revision" AND resource.labels.service_name="sheet-music-analysis" AND jsonPayload.message:"not taken as a request of its own"' --project sheet-music-analysis --freshness 1d
```

## Only the proxy may call production

Production's own run.app address is public, and the limit of uploads per internet connection lives in the `proxy/` Worker, so a call sent straight to run.app would skip it. The server answers 403 to every request that does not carry the proxy's key in the `x-proxy-key` header, except `/health`. The Worker adds that header to everything it forwards. Staging has no key; it requires sign-in instead.

The key is held in three places that must agree: a version of the Secret Manager secret `proxy-key`, the Worker secret `PROXY_KEY`, and the version number the serving Cloud Run revision is pinned to.

`proxy/set-key.sh sheet-music-analysis` makes a new random key and sets all three without refusing any call. It adds a secret version, gives the service both the new version (`PROXY_KEY`) and the one before it (`PROXY_KEY_PREVIOUS`), deploys the Worker from this checkout with the new key, then removes the old one from the service. Each service step is a new revision with the same image, not tagged `prod-*`. The key is never printed. If the service or Worker step fails, the script puts the service back on the old key, switches the new version off, and nothing has changed. `server/deploy.sh` pins every production deploy to the newest version that is switched on, and refuses to deploy production when there is none.

Turning it on for the first time, from a checkout of `main` that has the Worker change:

1. `proxy/set-key.sh sheet-music-analysis`. The server code then live does not check the key, so nothing is refused yet.
2. `server/deploy.sh sheet-music-analysis`. From this revision on the key is checked.
3. Check: `curl -s -o /dev/null -w '%{http_code}\n' -X POST https://mcp.sheetmusicanalysis.com/mcp` answers anything but 403, and the same request to the run.app address answers 403. Then make one real tool call from Claude or ChatGPT.

If every call starts failing with 403, the copies differ: run `proxy/set-key.sh sheet-music-analysis` again, which sets all three afresh. Rolling back helps only to a revision from before the key was first turned on.

Changing the key later is the same script. It needs a serving revision whose server knows `PROXY_KEY_PREVIOUS` (log 186); on an older one, calls are refused from its Worker step until its last step.

## The proxy sends a refused request once more

Cloud Run itself refuses a request when no instance slot frees up in time: it waits in Cloud Run's queue (20 to 58 seconds in November 2026), then fails with 429 or 500 and "The request was aborted after waiting too long for an available instance" on a log line that has no instance id. Our container never sees it. Every answer our server gives carries the header `x-answered-by: sheet-music-analysis`, so the Worker treats a 429 or 500 without that header as Cloud Run's refusal and sends the same request once more, at once, with the same body; an answer from our server, whatever its status, is passed on and never sent again. A second refusal is passed on as it came.

- Order: the server revision with the header must be serving before the Worker with the retry is deployed, or the Worker would send our own 429s and 500s a second time. `proxy/set-key.sh` deploys the Worker too, so the same order applies to it.
- Each refusal the Worker saw is one line in the Worker's logs (Cloudflare dashboard, Workers, `sheet-music-analysis-mcp`, Logs), `{"event": "cloud_run_refused", "method", "path", "status", "waited_ms", "retry_status", "rescued"}`; nothing else is logged there. Workers Logs keeps them 3 days on the free plan, so count them within that time. Cloud Run's own refusal lines stay in Cloud Logging for 30 days: `gcloud logging read 'resource.type="cloud_run_revision" AND resource.labels.service_name="sheet-music-analysis" AND "waiting too long for an available instance"' --project sheet-music-analysis --freshness 7d`
- `node --test proxy/worker.test.mjs` tests the Worker without the network.

## Our own Claude tests are logged as ours

Claude sends nothing that tells one person from another, so our own Claude calls in production would be counted with users' calls. Our own Claude connector and Claude Code on the owner's PC use a private address, `https://mcp.sheetmusicanalysis.com/own/<secret>/mcp`; users keep `https://mcp.sheetmusicanalysis.com/mcp`.

- The Worker holds the secret as `OWN_TEST_PATH`. On every request it removes the headers `x-own-test` and `x-own-ui-domain`. A request on `/own/<secret>/` goes on to Cloud Run with that prefix removed (Cloud Run and its logs see `/mcp`), `x-own-test: 1`, and `x-own-ui-domain`, the first 32 hex characters of the SHA-256 of the private address. With the secret unset, no address is private. The Worker answers 404 itself to any other path that holds `/own`, and to any request whose address, query included, still holds the secret (also percent-encoded once) after the allowed prefix is removed, so the secret reaches Cloud Run's request logs only in an altered spelling of the secret, which no client we know of sends: clients look for sign-in details at `/.well-known/…/own/<secret>/mcp`.
- The server believes the two headers only when it has a proxy key and the domain is 32 lowercase hex characters. Such a call's log line has `"ours": true`, and so do every `upload` line of a card it opened, refused uploads included (through the card's `scores/{id}.waiting` marker), its `read_pdf_work` lines, and the server's other lines written during the call (such as `rejected arguments`). An upload with no card (`no card`) cannot be told and stays a user's line. Its Claude cards declare `<that hash>.claudemcpcontent.com`, because Claude shows a card only when `ui.domain` matches the hash of the exact connector address. Every other call is answered and logged as before.
- `daily/daily_check.py` leaves out lines with `"ours": true`.
- Finding the address gains an outsider only that their calls drop out of our counts; limits and answers are the same.
- The secret is never printed and never in the repo. It is kept in `~/.config/sheet-music-analysis/own-test-address` on the owner's PC, the Worker secret, the owner's claude.ai connector the user-scope Claude Code server `sheet-music-ours` in `~/.claude.json`, and Claude Code's own log files, `~/.cache/claude-cli-nodejs/<project>/mcp-logs-sheet-music-ours/*.jsonl`, which hold the full address in lines such as `HTTP transport options` and keep it after `claude mcp remove`. Sessions do not read those files, and do not run `claude mcp list` or `claude mcp get sheet-music-ours`, which print the address.

Turning it on, once:

1. Deploy the Worker from a checkout of `main` that has this change: `npx wrangler@4 deploy -c proxy/wrangler.jsonc`. It must come before the server: the Worker before it passes on any `x-own-test` header sent from outside. With the secret still unset, nothing changes.
2. The owner runs `bash proxy/set-own-test-path.sh` (wrangler signed in). It makes the secret, gives it to the Worker and keeps the address in the file above. Calls on the private address then reach the server, but their cards fail until step 3.
3. Deploy the server as usual (`server/deploy.sh`).
4. The owner adds a custom connector in claude.ai, Settings, Connectors, with the address copied from the file, and uses it, not the public one, for his tests. Then `bash proxy/add-own-claude-code.sh`, run in an ordinary terminal (inside a Claude Code session, `!` included, `claude` refuses to read the server from standard input, and the script stops after removing any earlier `sheet-music-ours`), gives Claude Code on this PC the server `sheet-music-ours` at the same address. The plugin's own server, at the public address, stays connected too, with its tools named `mcp__plugin_sheet-music-analysis_sheet-music-analysis__*`. To keep test calls off it, switch it off in `/mcp` in each folder the test sessions run in; Claude Code keeps that choice per project in `~/.claude.json` (code.claude.com/docs/en/mcp). Whether the plugin's skill stays on is not documented.

If `proxy/set-own-test-path.sh` stops before the Worker takes the secret, nothing changes. If it stops after, it says so: the Worker then holds an address the file does not, and running it again makes a fresh one. Running it again always makes a new address. The old one becomes an ordinary user's address, so the connector and step 4 have to be redone. `proxy/set-key.sh` deploys the Worker from its own checkout, so after this change it must be run from a checkout that has it, or the stripping of the headers is lost.

## Instance limits

`server/deploy.sh` sets the revision's limits (`--max-instances=2 --concurrency=12 --min-instances=0`). Twelve calls at once per instance (since entry 265): a careful reading's page calls mostly wait in line and hold a slot without using processor or memory, and at 2 per instance a 20-page reading in Claude made Cloud Run refuse other users' calls. Fewer than 12 refused calls in the load test, and more made Cloud Run put a whole burst on one instance. A setting changed with `gcloud run services update` makes a new revision, but where traffic is pinned to a revision (staging is), it moves only with `gcloud run services update-traffic`. The production service also carries a service-level annotation `run.googleapis.com/maxScale=3`, which `server/deploy.sh` neither sets nor removes; see it with `gcloud run services describe sheet-music-analysis --region us-central1 --project sheet-music-analysis --format='value(metadata.annotations)'`.

## Release history

Each release has an entry in `docs/engineering-log.md` with its pull requests, commit, revision and rollback target (entries 145, 149, 152, 156, 158, 203, 204 and 207), and a `prod-*` tag.
