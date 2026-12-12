# Sheet Music Analysis

Harmonic analysis of sheet music, drawn on the engraved score, for music students and composers.

## Use it

In Claude Code: `/plugin marketplace add Vedat-Ozkan/sheet-music-analysis`, then `/plugin install sheet-music-analysis@sheetmusicanalysis`. On the web and in the desktop app, see https://sheetmusicanalysis.com/docs.html#install.

Add the plugin and the connector it lists on its Connectors tab. Then ask Claude to analyse a passage, for example "Analyse bars 1–8 of my score and show me the annotated page", and choose your score file in the card that appears: a MusicXML file (`.mxl` or `.musicxml`; MuseScore, Dorico, Sibelius and Finale can export one) or a PDF of printed music, up to 10 MB. Choosing it starts the analysis. Files attached to the chat cannot reach the connector, so if you attached one, choose the same file again in the card. You can also paste a link to the file instead (a direct link, or a Google Drive or Dropbox share link set so that anyone with the link can view it).

Claude returns the engraved score back as an image and a PDF, with:
- every chord labelled with a Roman numeral, and a labelled bracket showing its job: home (tonic), moving away (predominant) or pulling back home (dominant);
- cadences, the musical commas and full stops, boxed, and brackets showing where each phrase begins and ends;
- melody notes that don't belong to the chord circled and named;
- arrows where the way one note moves to the next matters;
- numbered circles that match a short written explanation in the chat.

Ask for one layer at a time (harmony, voice leading or form) when a page gets busy. Ask for a whole piece (or name no bars) and Claude analyses it passage by passage, then returns it as one PDF. For a score with more than four lines of music (such as an orchestra or band), Claude draws the full score first and offers a piano version that condenses every instrument onto two lines. Include your own Roman numerals to have them checked beat by beat. Ask to hear the music and a small piano player appears in the chat.

Before a PDF is read, Claude asks whether to read it carefully or quickly. The careful reading is recommended: Claude reads each page itself (up to 20 pages with music) with fewer mistakes, though it is slower and uses a lot of your Claude plan's usage. The quick reading reads up to 8 pages with music in about a minute a page or less, makes more mistakes, and shades bars that may be misread so you can check them against your copy and ask Claude to correct any mistakes.

Works with any Claude model; the analysis is most accurate with Claude Opus, since Claude makes the analysis itself from the notes. Tested chord by chord on 36 digital score files (MusicXML) each analysed by two experts (checking whether the analysis named the same chord, in the same key, with the same note in the bass), it agreed with an expert 99% as often as experts agree with each other: it matched 69% of an expert's chords, and one expert matched 70% of the other's. This was measured with Claude Opus writing the analysis; other models have not been tested the same way and may do less well, and a PDF has to be read off the page first so mistakes in that reading are not counted in this figure. Treat it as a well-read study partner, not an answer key: it is least reliable where experts also disagree, such as music in a major key that briefly borrows chords from the minor, and music like Debussy's that doesn't follow the usual chord patterns.

## How it works

The connector receives the file you choose in the card (or downloads it from your link), reads it, and returns the notes beat by beat. Claude analyses them (and for a careful PDF reading, reads each page through the connector's page tool), our software checks how the parts move in music for two to four parts, and the connector draws the analysis on the engraved page. Claude does not download, open or search for files itself, and nothing runs on your computer or in Claude's code sandbox.

## Data

The connector receives only the file you choose in the card, or downloads it from the link you give, and keeps the score and the pages it draws for 90 days, then deletes them. Privacy policy: https://sheetmusicanalysis.com/privacy.html

## More

- Website and how-to guide: https://sheetmusicanalysis.com
- Support: support@sheetmusicanalysis.com
