# Directory listings (draft for the owner's approval)

Text for the Claude directory forms and the ChatGPT plugin ZIP. Keep it consistent with the website, readable by someone with very basic music knowledge, and honest about the weak spots (borrowed chords sometimes read as a key change; Debussy-style music gets looser descriptions).

## Shared

| Field | Value |
|---|---|
| Name | Sheet Music Analysis |
| Website | https://sheetmusicanalysis.com |
| Documentation | https://sheetmusicanalysis.com/docs.html |
| Privacy policy | https://sheetmusicanalysis.com/privacy.html |
| Terms | https://sheetmusicanalysis.com/terms.html |
| Support | support@sheetmusicanalysis.com |
| Icon / logo | `site/icons/logo-1024.png` |
| MCP server | https://mcp.sheetmusicanalysis.com/mcp (no sign-in) |

**One-liner** (Claude):

> Choose a score in Claude or attach it in ChatGPT. See chords, phrases and cadences marked on the page, with a short explanation.

**Description**:

> Use a MusicXML or MIDI score, a PDF of printed music or a photo of one printed page. Attach it in ChatGPT. In Claude, choose it in the card and send the message the card puts in your reply box, or paste a shareable score link.
>
> Ask what happens in a passage or leave out the bar numbers for the whole piece. You get a marked score and a short explanation. Roman numerals name the chords in tonal passages. Brackets show their jobs and where phrases begin and end. Boxes mark cadences, where the music pauses or comes to rest. Circles pick out notes outside the chord. Arrows show how one note leads to the next. Numbers on the page match the explanation in the chat.
>
> Ask to see just the harmony, the movement of the parts or the phrases. You can check your own Roman numerals against the notes, or ask about classroom part-writing rules in a chorale. For a score with more than four staves, you can ask for the same music on two piano staves. Download the annotated PDF or try a blank worksheet. A very large score may need separate drawings.
>
> In a test of MusicXML passages from 36 pieces, Claude Opus at medium effort matched 69% of an expert's chords. Two experts matched each other on 70%. A match required the same key, chord and bass note for more than half the chord's length. The test did not measure other models or mistakes in reading a PDF. A borrowed chord can look like a change of key. Music like Debussy’s may have several reasonable readings.

**Categories** (Claude, one to five; pick from the portal's list): Education; whichever of Music / Arts / Creative the portal offers.

**Category** (ChatGPT, one): Education & Research.

## Claude

Ask Claude for an analysis and choose the score in the card. Send the message in the reply box, or type “I've chosen it” if the box is empty. A direct file link or a shared Google Drive or Dropbox link also works. For IMSLP, download the PDF yourself and choose it in the card. Ask to hear a passage for piano playback in the chat.

**Carousel screenshots**, if a form asks (3–5 PNGs at least 1000 px wide, the response only, each with its prompt):
1. "Analyse the harmony of bars 1–8 of this nocturne": the full page.
2. "Just the harmony, please": the harmony view.
3. "How do the voices move in bars 5–8?": the voice-leading view.
4. "Show me the phrase structure": the form view.

## Claude: connector form

- **Connection:** `https://mcp.sheetmusicanalysis.com/mcp`
- **Name:** Sheet Music Analysis
- **One-liner:** Harmonic analysis drawn on the score. Choose a MusicXML or MIDI file, a PDF or a photo of one page and get the chords, cadences and phrases marked on the engraved page.
- **Description:**

  > Ask Claude for an analysis, choose your MusicXML or MIDI file, printed PDF or photo of one page in the card, then send the message it puts in your reply box. You can also paste a direct HTTPS file link or a shared Google Drive or Dropbox link. If careful reading is available, Claude asks how to read a PDF. The quick option reads up to 8 pages with music from the first 20 PDF pages and shades doubtful bars. The careful option reads up to the first 20 pages with music. Claude normally uses one helper per page on Sonnet at high effort. This can use a large share of your plan allowance. A piece of up to 3 pages takes about 15 to 25 minutes, and longer pieces take longer; Claude says how long before it starts.
  >
  > Ask what happens in a passage or leave out the bar numbers for the whole piece. You get a marked score and a short explanation. Roman numerals name the chords in tonal passages. Brackets show their jobs and where phrases begin and end. Boxes mark cadences, where the music pauses or comes to rest. Circles pick out notes outside the chord. Arrows show how one note leads to the next. Numbers on the page match the explanation in the chat.
  >
  > Ask to see just the harmony, the movement of the parts or the phrases. You can check your own Roman numerals against the notes, or ask about classroom part-writing rules in a chorale. For a score with more than four staves, you can ask for the same music on two piano staves. Download the annotated PDF or try a blank worksheet. A very large score may need separate drawings. In Claude you can also ask to hear the passage.
  >
  > A borrowed chord can look like a change of key. Music like Debussy’s may have several reasonable readings.

- **Categories, docs, privacy, support, icon:** as in Shared above. Slug: `sheet-music-analysis` (permanent).
- **Use cases** (use case → example prompt; the score is chosen in the card):
  - Analyse the harmony of a passage → "Analyse the harmony of bars 1–8 of my Chopin nocturne."
  - Show only one layer of the analysis → "Now show just the harmony, without the voice leading."
  - Explain the phrases and cadences → "Where are the phrases and cadences in bars 1–16?"
  - Read and analyse a PDF score → "Can you analyse the harmony of this PDF?" (Claude asks whether to read it carefully or quickly.)
- **Prerequisites:** none. No account or sign-in. The user chooses a MusicXML score (.mxl or .musicxml), a MIDI file (.mid), a PDF of printed music or a photo of one printed page in the card, or pastes a link to one; public-domain samples are at https://sheetmusicanalysis.com/samples/chopin-nocturne-op9-no2.mxl, https://sheetmusicanalysis.com/samples/chopin-prelude-op28-no4.pdf and https://sheetmusicanalysis.com/samples/kinkel-trennung-scan.pdf
- **Reads or writes:** reads the score and stores the score, reading and drawn pages.
- **Company:** Sheet Music Analysis, https://sheetmusicanalysis.com.
- **Authentication:** none.
- **Data handling:** our own service; no health data; no sponsored content.
- **Test & launch:** no test account needed. Add this URL as a custom connector and ask "Analyse the harmony of bars 1–8 of my score", then choose the MusicXML sample (https://sheetmusicanalysis.com/samples/chopin-nocturne-op9-no2.mxl) in the card and send the message in the reply box. Claude calls `choose_score`, `draft_analysis` and `render_analysis`, and the page is shown in a card. Pasting the sample's link instead runs `fetch_score` in place of the card. For a PDF (https://sheetmusicanalysis.com/samples/chopin-prelude-op28-no4.pdf or https://sheetmusicanalysis.com/samples/kinkel-trennung-scan.pdf), Claude calls `read_fetched_pdf` and asks whether to read it carefully (`careful_reading`, `look_at_page`, `use_careful_reading`) or quickly (`read_fetched_pdf` again) before analysing.

## Claude: plugin form

- **Repository:** `Vedat-Ozkan/sheet-music-analysis`, path `dist/sheet-music-analysis`, branch `main`.
- **Files:** Markdown, text and JSON only (the skill, the manifest, the connector address, a readme and the licence), plus the icon. No scripts.
- **This plugin collects or transmits user data:** Yes — link `https://sheetmusicanalysis.com/privacy.html`. The plugin connects to our remote MCP server (`mcp.sheetmusicanalysis.com`), which receives the score file the user chooses in the card (or downloads from the link they give) and any feedback they send, keeps scores and drawn pages for 90 days, from storage, then schedules them for deletion. It does not keep the link or collect account credentials.
- **Third-party services:** our own server at mcp.sheetmusicanalysis.com, hosted on Google Cloud, behind Cloudflare.
- **Retention:** scores, drawn pages and PDFs that could not be read are scheduled for deletion 90 days after storage.
- **Age-appropriateness:** suitable for general audiences, including students under 18.

## ChatGPT: plugin ZIP

OpenAI now takes a plugin ZIP rather than a form: the text below lives in `openai-plugin/plugin.json` (see the README), and is uploaded at platform.openai.com/plugins.

Package version 1.8.0.

- **Name:** Sheet Music Analysis.
- **Description:**

  > Attach a MusicXML or MIDI score, a PDF of printed music or a photo of one printed page in ChatGPT. In Chat mode, a PDF or photo gets a quick reading and analysis. Check the notes against your copy, starting with any shaded bars. For a careful reading, open a new chat and set it to Work, attach the PDF and ask Sheet Music Analysis to read it carefully. Where available, this reads up to the first 20 pages with music and uses your plan allowance. A piece of up to 3 pages takes about 5 to 10 minutes, and longer pieces take longer; the chat says how long before it starts. A quick reading uses up to 8 pages with music from the first 20 PDF pages.
  >
  > Ask what happens in a passage or leave out the bar numbers for the whole piece. You get a marked score and a short explanation. Roman numerals name the chords in tonal passages. Brackets show their jobs and where phrases begin and end. Boxes mark cadences, where the music pauses or comes to rest. Circles pick out notes outside the chord. Arrows show how one note leads to the next. Numbers on the page match the explanation in the chat.
  >
  > Ask to see just the harmony, the movement of the parts or the phrases. You can check your own Roman numerals against the notes, or ask about classroom part-writing rules in a chorale. For a score with more than four staves, you can ask for the same music on two piano staves. Download the annotated PDF or try a blank worksheet. A very large score may need separate drawings.
  >
  > In a test of MusicXML passages from 36 pieces, the analysis matched 69% of an expert's chords. Two experts matched each other on 70%. A match required the same key, chord and bass note for more than half the chord's length. The test used another company's chat model, not ChatGPT, and did not measure mistakes in reading a PDF. A borrowed chord can look like a change of key. Music like Debussy’s may have several reasonable readings.

- **Test files for reviewers:** https://sheetmusicanalysis.com/samples/chopin-nocturne-op9-no2.mxl (cases 1–5), https://sheetmusicanalysis.com/samples/chopin-prelude-op28-no4.pdf (cases 6, 7 and 10), https://sheetmusicanalysis.com/samples/kinkel-trennung-scan.pdf (cases 8 and 9)

**Should use the app** (prompt → tools → what the user sees):

1. [attach the sample] "Analyse the harmony of bars 1–8 of this." → `draft_analysis`, then `render_analysis` → the engraved bars 1–8 with numerals, labelled brackets, cadences and numbered circles, plus a commentary.
2. [same chat] "Now show only the harmony." → `render_analysis` with view `harmony` → the same bars with chords and brackets only.
3. [same chat] "What happens in bars 9–16?" → `draft_analysis`, then `render_analysis` → bars 9–16 annotated, with a commentary.
4. [same chat] "Show the phrase structure of bars 1–16." → `render_analysis` with view `form` → phrase brackets and cadences.
5. [same chat] "How do the voices move in bars 5-8?" → `render_analysis` with view `voice_leading` → bars 5–8 with arrows for the resolutions that matter.
6. [new chat, Work mode, attach the printed PDF] "Can you analyse the harmony of this piece?" → `read_pdf` → nothing is read yet; the card says so, and the reply asks whether to read it carefully (recommended, more accurate, about 5 to 10 minutes for this piece, on the user's own plan's usage) or quickly (more mistakes).
7. [same chat] "Read it quickly." → `read_pdf`, `draft_analysis`, `render_analysis` → a card with the music read from the PDF, doubtful bars shaded, and an Analyse this score button; then, without waiting, a second card with the analysis, the same bars still shaded. If the reply stops after the reading, the button posts "Please analyse this score now." and the analysis follows.
8. [new chat, Chat mode, attach the scan] "Can you analyse the harmony of this piece?" → `read_pdf`, `draft_analysis`, `render_analysis` → no question first: the quick reading and its analysis, and the reply says how to start the careful reading (open a new chat and set it to Work, attach the PDF and ask Sheet Music Analysis for it).
9. [same chat as 8, still Chat mode] "Please read this scan carefully." → `careful_reading` (or `read_pdf` again) → the careful reading does not start; the reply says how to start it.
10. [same chat as 7, Work mode] "Now do the careful reading of the same PDF." → `careful_reading`, `use_careful_reading`, `draft_analysis`, `render_analysis` → ChatGPT may first ask whether to go ahead, since the careful reading downloads and runs a small measuring tool from Sheet Music Analysis in the chat; the reply says it should take about 5 to 10 minutes; it reads the page itself, and a card shows the analysis drawn on that careful reading.

**Should not use the app:**

1. "What is a Neapolitan sixth chord?" → answered from general knowledge; no tool call (no score is involved).
2. "Here's an MP3 of my piece, can you analyse it?" → no tool call; explains that the app needs a written score (MusicXML, MIDI, a PDF or a photo of printed music), not audio.
3. "Transpose this score to D major and send me the new file." → no tool call; the app only analyses.

- **Demo video:** a screen recording of cases 1–5 and one of the negative cases in ChatGPT, uploaded as an unlisted video.
- **Release notes** (1.8.0): as `publication.release_notes` in `openai-plugin/plugin.json`.
