# Sheet Music Analysis

Harmonic analysis of sheet music, drawn on the engraved score, for music students and composers.

## Use it

In Claude Code: `/plugin marketplace add Vedat-Ozkan/sheet-music-analysis`, then `/plugin install sheet-music-analysis@sheetmusicanalysis`. On the web and in the desktop app, see https://sheetmusicanalysis.com/docs.html#install.

Add the plugin and the connector it lists on its Connectors tab. Then ask Claude to analyse a passage, for example "Analyse bars 1–8 of my score and show me the annotated page", and choose your score file in the card that appears: a MusicXML file (`.mxl` or `.musicxml`; MuseScore, Dorico, Sibelius and Finale can export one), a MIDI file (`.mid`), a PDF of printed music or a photo of one printed page, up to 25 MB. Press Enter to send the message the card puts in your reply box. If the box is empty, type “I’ve chosen it” and send that. Files attached to the chat cannot reach the connector, so if you attached one, choose the same file again in the card. You can also paste a link to the file instead (a direct link, or a Google Drive or Dropbox share link set so that anyone with the link can view it).

Claude returns the engraved score back as an image and a PDF, with:
- chords in tonal passages labelled with a Roman numeral, and a labelled bracket showing its job: home (tonic), moving away (predominant) or pulling back home (dominant);
- cadences, the musical commas and full stops, boxed, and brackets showing where each phrase begins and ends;
- melody notes that don't belong to the chord circled and named;
- arrows where the way one note moves to the next matters;
- numbered circles that match a short written explanation in the chat.

Ask for one layer at a time (harmony, voice leading or form) when a page gets busy. Ask for a whole piece (or name no bars) and Claude analyses it passage by passage, then normally returns it as one PDF. Very large scores may need separate drawings. For a score with more than four lines of music (such as an orchestra or band), Claude draws the full score first and offers a piano version that condenses every instrument onto two lines. Include your own Roman numerals to have them checked beat by beat. Ask to hear the music and a small piano player appears in the chat.

When careful PDF reading is available, Claude asks how you want the music read. The quick option reads up to the first 8 pages with music it finds in the first 20 PDF pages. Shading flags some possible mistakes. Photos and old scans tend to have more mistakes than a PDF from music software. The careful option reads up to the first 20 pages with music. Claude normally uses one helper per page on Sonnet at high effort. This can use a large share of your plan allowance. A piece of up to 3 pages takes about 15 to 25 minutes, and longer pieces take longer; Claude says how long before it starts. If you spot a mistake, ask Claude to fix the bar and confirm it against your copy.

In a test of MusicXML passages from 36 pieces, Claude Opus at medium effort matched 69% of an expert's chords. Two experts matched each other on 70%. A match required the same key, chord and bass note for more than half the chord's length. The test did not measure other models or mistakes in reading a PDF. A borrowed chord can look like a change of key. Music such as Debussy’s can also have several reasonable readings.

## How it works

Claude works through the notes beat by beat and explains the numbered marks it draws on the score. For chorale-style music in two to four parts, you can ask where the parts break classroom rules. The card offers an image and a printable PDF. Other downloads can include MusicXML with the chord labels, a blank worksheet, MIDI and the analysis as text.

## Data

The service receives the score you choose or link, and any suggestion you submit. Score files, PDF readings and drawn pages are scheduled for deletion 90 days after storage. Anyone you share a download link with can open that file. Privacy policy: https://sheetmusicanalysis.com/privacy.html

## More

- Website and how-to guide: https://sheetmusicanalysis.com
- Support: support@sheetmusicanalysis.com
