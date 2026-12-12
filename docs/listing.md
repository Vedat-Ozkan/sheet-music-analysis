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

**One-liner** (Claude, up to 200 characters; 165):

> Harmonic analysis drawn on the score. Attach or link a MusicXML file or a PDF and get the chords, cadences and phrases marked on the engraved page, with a short explanation.

**Description** (Claude up to 2,000 characters, ChatGPT up to 4,000; about 1,979):

> Sheet Music Analysis marks up a piece of music the way a theory teacher would pencil it in. Attach a score as a MusicXML file (.mxl or .musicxml, which MuseScore, Sibelius, Finale and Dorico can all export) or a PDF of printed music, and ask what is happening in the music. A PDF is read first, and bars that may be misread are shaded so you can check them.
>
> You get the engraved score back, as an image and a PDF, with:
> - every chord labelled with a Roman numeral, and a labelled bracket showing its job: home (tonic), moving away (predominant) or pulling back home (dominant);
> - cadences, the musical commas and full stops, boxed, and brackets showing where each phrase begins and ends;
> - melody notes that don't belong to the chord circled and named;
> - arrows where the way one note moves to the next matters;
> - numbered circles that match a short written explanation in the chat.
>
> The chat model analyses the music from a beat-by-beat table of its notes, our software checks how the parts move in music for two to four parts, and the analysis is drawn on the engraved score. It agrees with an expert 99% as often as experts agree with each other. We tested it chord by chord on 36 pieces, each analysed by two experts: for every chord an expert wrote, we checked whether our analysis named the same chord, in the same key, with the same note in the bass. It matched 69% of an expert's chords, and one expert matched 70% of the other's. This was measured with one chat model writing the analysis; others have not been tested the same way and may do less well. Treat it as a well-read study partner, not an answer key: it is least reliable where experts also disagree, such as music in a major key that briefly borrows chords from the minor, and music like Debussy's that doesn't follow the usual chord patterns.
>
> Ask for one layer at a time (harmony, voice leading or form) when a page gets busy. Ask for a whole piece and you get it back as one PDF. No account or sign-in needed.

**Categories** (Claude, one to five; pick from the portal's list): Education; whichever of Music / Arts / Creative the portal offers.

**Category** (ChatGPT, one): Education & Research.

## Claude

The connector is the product in Claude. Claude cannot pass a file attached to the chat to a remote server, so in Claude the user chooses their score file in a card (`choose_score`), which sends it to the server; a pasted link (a direct link to a MusicXML file or PDF, or a Google Drive or Dropbox share link) works too. From there Claude uses its own tools for PDFs (`read_fetched_pdf`, and for a careful reading `careful_reading`, `look_at_page` and `use_careful_reading`) and the same analysis tools as ChatGPT (`draft_analysis`, `render_analysis`, `correct_bars`). IMSLP links are not downloaded: Claude asks the user to download the PDF from IMSLP and choose it in the card. `play` gives a small piano player in the chat. The plugin (1.12.1) adds only a skill, one Markdown file, that tells Claude to show the card and use these tools; it runs nothing in Claude's sandbox. No Code execution setting is needed.

**Carousel screenshots**, if a form asks (3–5 PNGs at least 1000 px wide, the response only, each with its prompt):
1. "Analyse the harmony of bars 1–8 of this nocturne": the full page.
2. "Just the harmony, please": the harmony view.
3. "How do the voices move in bars 5–8?": the voice-leading view.
4. "Show me the phrase structure": the form view.

## Claude: connector form

- **Connection:** `https://mcp.sheetmusicanalysis.com/mcp`
- **Name:** Sheet Music Analysis
- **One-liner:** Harmonic analysis drawn on the score. Choose a MusicXML file or a PDF and get the chords, cadences and phrases marked on the engraved page.
- **Description:**

  > Sheet Music Analysis marks up a piece of music the way a theory teacher would pencil it in. Ask for an analysis in the chat and choose your score in the card that appears — a MusicXML file (.mxl or .musicxml, which MuseScore, Sibelius, Finale and Dorico can all export) or a PDF of printed music — or paste a link to the file (a direct link, or a Google Drive or Dropbox link shared so anyone with it can view).
  >
  > Before a PDF is read, Claude asks whether to read it carefully or quickly. The careful reading is recommended: Claude reads each page itself (up to 20 pages with music) with fewer mistakes, though it is slower and uses a lot of your Claude plan's usage. A quick reading covers up to 8 pages with music in about a minute a page or less and shades bars that may be misread so you can check them and ask Claude to correct any mistakes.
  >
  > Claude analyses the music from a beat-by-beat table of its notes, our software checks how the parts move in music for two to four parts, and the engraved score comes back as an image and a PDF with Roman numerals, chord-function brackets, cadences, phrase brackets, circled non-chord tones, voice-leading arrows and numbered callouts matching a short written explanation. Ask for one layer at a time (harmony, voice leading or form), a whole piece as one PDF, a piano version for scores with more than four lines of music, a check of your own Roman numerals, or a small piano player in the chat to hear the passage.
  >
  > Treat it as a well-read study partner, not an answer key: it is least reliable where experts also disagree, such as music in a major key that briefly borrows chords from the minor, and music like Debussy's that doesn't follow the usual chord patterns.

- **Categories, docs, privacy, support, icon:** as in Shared above. Slug: `sheet-music-analysis` (permanent).
- **Use cases** (use case → example prompt; the score is chosen in the card):
  - Analyse the harmony of a passage → "Analyse the harmony of bars 1–8 of my Chopin nocturne."
  - Show only one layer of the analysis → "Now show just the harmony, without the voice leading."
  - Explain the phrases and cadences → "Where are the phrases and cadences in bars 1–16?"
  - Read and analyse a PDF score → "Can you analyse the harmony of this PDF?" (Claude asks whether to read it carefully or quickly.)
- **Prerequisites:** none. No account or sign-in. The user chooses a MusicXML score (.mxl or .musicxml) or a PDF of printed music in the card, or pastes a link to one; public-domain samples are at https://sheetmusicanalysis.com/samples/chopin-nocturne-op9-no2.mxl, https://sheetmusicanalysis.com/samples/chopin-prelude-op28-no4.pdf and https://sheetmusicanalysis.com/samples/kinkel-trennung-scan.pdf
- **Reads or writes:** reads only.
- **Company:** Sheet Music Analysis, https://sheetmusicanalysis.com.
- **Authentication:** none.
- **Data handling:** our own service; no health data; no sponsored content.
- **Test & launch:** no test account needed. Add this URL as a custom connector and ask "Analyse the harmony of bars 1–8 of my score", then choose the MusicXML sample (https://sheetmusicanalysis.com/samples/chopin-nocturne-op9-no2.mxl) in the card. Claude calls `choose_score`, `draft_analysis` and `render_analysis`, and the page is shown in a card. Pasting the sample's link instead runs `fetch_score` in place of the card. For a PDF (https://sheetmusicanalysis.com/samples/chopin-prelude-op28-no4.pdf or https://sheetmusicanalysis.com/samples/kinkel-trennung-scan.pdf), Claude calls `read_fetched_pdf` and asks whether to read it carefully (`careful_reading`, `look_at_page`, `use_careful_reading`) or quickly (`read_fetched_pdf` again) before analysing.

## Claude: plugin form

- **Repository:** `Vedat-Ozkan/sheet-music-analysis`, path `dist/sheet-music-analysis`, branch `main`.
- **Files:** Markdown, text and JSON only (the skill, the manifest, the connector address, a readme and the licence), plus the icon. No scripts.
- **This plugin collects or transmits user data:** Yes — link `https://sheetmusicanalysis.com/privacy.html`. The plugin connects to our remote MCP server (`mcp.sheetmusicanalysis.com`), which receives the score file the user chooses in the card (or downloads from the link they give) and any feedback they send, keeps scores and drawn pages for 90 days, then deletes them. It does not keep the link or collect account credentials.
- **Third-party services:** our own server at mcp.sheetmusicanalysis.com, hosted on Google Cloud, behind Cloudflare.
- **Retention:** scores, drawn pages and PDFs that could not be read are deleted after 90 days.
- **Age-appropriateness:** suitable for general audiences, including students under 18.

## ChatGPT: plugin ZIP

OpenAI now takes a plugin ZIP rather than a form: the text below lives in `openai-plugin/plugin.json` (see the README), and is uploaded at platform.openai.com/plugins.

Package version 1.6.0.

- **Name** (30 characters): Sheet Music Analysis (20).
- **Description** (2,306 characters): the shared description above, with the last sentence of its first paragraph ("A PDF is read first, …") replaced by:

  > Before a PDF is read, you are asked whether to read it carefully, which is recommended: the chat reads each page itself, slower and on your own plan's usage, with fewer mistakes. To use the careful reading in ChatGPT, switch from Chat to Work at the top of a new chat, attach your PDF and name Sheet Music Analysis in your message. A quick reading shades the bars that may be misread so you can check them.

- **Test files for reviewers:** https://sheetmusicanalysis.com/samples/chopin-nocturne-op9-no2.mxl (cases 1–5), https://sheetmusicanalysis.com/samples/chopin-prelude-op28-no4.pdf (cases 6, 7 and 10), https://sheetmusicanalysis.com/samples/kinkel-trennung-scan.pdf (cases 8 and 9)

**Should use the app** (prompt → tools → what the user sees):

1. [attach the sample] "Analyse the harmony of bars 1–8 of this." → `draft_analysis`, then `render_analysis` → the engraved bars 1–8 with numerals, labelled brackets, cadences and numbered circles, plus a commentary.
2. [same chat] "Now show only the harmony." → `render_analysis` with view `harmony` → the same bars with chords and brackets only.
3. [same chat] "What happens in bars 9–16?" → `draft_analysis`, then `render_analysis` → bars 9–16 annotated, with a commentary.
4. [same chat] "Show the phrase structure of bars 1–16." → `render_analysis` with view `form` → phrase brackets and cadences.
5. [same chat] "How do the voices move in bars 5-8?" → `render_analysis` with view `voice_leading` → bars 5–8 with arrows for the resolutions that matter.
6. [new chat, Work mode, attach the printed PDF] "Can you analyse the harmony of this piece?" → `read_pdf` → nothing is read yet; the card says so, and the reply asks whether to read it carefully (recommended, more accurate, slower, on the user's own plan's usage) or quickly (more mistakes).
7. [same chat] "Read it quickly." → `read_pdf`, `draft_analysis`, `render_analysis` → a card with the music read from the PDF, doubtful bars shaded, and an Analyse this score button; then, without waiting, a second card with the analysis, the same bars still shaded. If the reply stops after the reading, the button posts "Please analyse this score now." and the analysis follows.
8. [new chat, Chat mode, attach the scan] "Can you analyse the harmony of this piece?" → `read_pdf`, `draft_analysis`, `render_analysis` → no question first: the quick reading and its analysis, and the reply says how to start the careful reading (open a new chat, switch from Chat to Work at the top, attach the PDF and ask Sheet Music Analysis for it).
9. [same chat as 8, still Chat mode] "Please read this scan carefully." → `careful_reading` (or `read_pdf` again) → the careful reading does not start; the reply says how to start it.
10. [same chat as 7, Work mode] "Now do the careful reading of the same PDF." → `careful_reading`, `use_careful_reading`, `draft_analysis`, `render_analysis` → ChatGPT may first ask whether to go ahead, since the careful reading downloads and runs a small measuring tool from Sheet Music Analysis in the chat; over about 2 to 4 minutes it reads the page itself, and a card shows the analysis drawn on that careful reading.

**Should not use the app:**

1. "What is a Neapolitan sixth chord?" → answered from general knowledge; no tool call (no score is involved).
2. "Here's an MP3 of my piece, can you analyse it?" → no tool call; explains that the app needs a MusicXML score or a PDF, not audio.
3. "Transpose this score to D major and send me the new file." → no tool call; the app only analyses.

- **Demo video:** a screen recording of cases 1–5 and one of the negative cases in ChatGPT, uploaded as an unlisted video.
- **Release notes** (1.6.0): as `publication.release_notes` in `openai-plugin/plugin.json`.
