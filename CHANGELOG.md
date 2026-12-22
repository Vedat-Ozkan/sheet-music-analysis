# Changelog

What changed for users, newest first. Numbers in brackets are entries in `docs/engineering-log.md`; #n are pull requests.

## Unreleased

- Not released yet: you can ask for a clean copy of your score, newly drawn with no analysis on it, with PDF, MusicXML and MIDI downloads. When it is not clear whether you want a copy or the analysis, the chat asks; before, a request for a plain copy was refused. Bars that may be misread are shaded on the card only; the downloaded page names them in a line at its foot. For a copy made from a PDF, scan or photo, you are told what may be missing. For every clean piano version you are told what it leaves out, and that its MusicXML and MIDI files hold your original score [347].
- Not released yet: when none of the marks of an analysis would be on the page, for example because they belong to other bars or a phrase ends where it begins, you no longer get a page without marks; the chat is told why and can ask what you want [347].
- Not released yet: when you ask for some bars only, the chat also names bars that may be misread elsewhere in the MusicXML file, which always holds the whole score; the card, and the note on shaded bars in the chat, speak only of the shaded bars on the pages the card shows [347].
- Not released yet: when two voices on one staff cross and their notes stand a third or more apart, the notes stand in one column, as in print, where that is clearly safe: 8 of the 15 such places in our test scores; the other 7 stay as before [343].
- Not released yet: in a scan or photo, a bar is also shaded when the reader was unsure of a sharp, flat or natural in it. On 28 old scans for which we have the correct score, of the 112 wrong bars whose only mistake is a sharp, flat or natural, 81 are now shaded, before 53; 47% of all bars are shaded, before 45%. The limit was chosen on these same scans [341].
- Not released yet: in a scan or photo, a bar that is shorter than its time signature but makes sense as printed, such as an upbeat, keeps its printed note lengths and is shaded for checking; before, note lengths were changed until the bar was full. Two or four notes under one beam are read as "two in the time of three" only in time signatures counted in threes, such as 6/8, so plain eighth notes in 3/4 no longer become dotted. On 29 scans with the correct score, the bars this step made worse fell from 61 to 20; the bars it puts right fell from 236 to 185, because 140 short bars are now left as printed and shaded; notes read right in all stay about the same, 28,003 of 33,441, before 28,029. These are the scans the rule was worked out on [340].
- Not released yet: a section labelled by a letter is named by a boxed letter where it starts instead of a line over every bar, and an excerpt that starts inside a section shows its name; when several voices of a staff rest at the same time for the same length, one rest is drawn [337].
- Not released yet: in the careful reading of a scan, the reader is told when the key signature it wrote differs from the one printed, also on prints whose flats stand close together; before, such pages could be read a flat short without a warning [337].
- Not released yet: drawn pages are easier to read: rests no longer sit on top of the other voice's notes, slurs stay on the side the score gives them and curve between the two hands, crescendo and diminuendo signs no longer overlap, and lines of music stand closer together [336].
- Not released yet: notes after a clef change in the middle of a bar are drawn at the right height in every voice; before, some stood at the wrong height [336].
- Not released yet: pages with a single line of music, such as songs, chants and solo parts, are read in more cases; before, some were refused because few bar lines showed that the lines do not belong together [334].
- Not released yet: in a scan of more than one page, no clef or time signature is drawn again in the middle of a line just because a new page begins there; a time signature that the print itself states again, as at a new section, stays [338]. A scan of only a few bars gets no invented time signature, and its note lengths stay as printed [334].
- Not released yet: music without a time signature, such as chant, keeps its printed note lengths and gets no invented time signature, and correct bars are no longer shaded for it [334].
- Not released yet: music in the middle of a wide, mostly empty page is read at its full size, and when a whole line of a scan or photo could not be read, the user is told where [334].
- Not released yet: the notes given to the chat include every note of a bar that is longer than its time signature allows; before, the rest of the bar was left out [334].
- Not released yet: a file from which nothing could be read no longer uses up one of the 10 new scores a day (up to 5 tries a day), and from this release on neither does the same file sent again after we improved the reader [334].
- Not released yet: a reached daily limit says in how many hours it resets, and a picture that failed because its lines could not be told apart no longer gets advice about light [334].
- Not released yet: in Claude, someone who comes back on a later day in the same browser finds the suggestion box under the score open, with the question what should be better, at most once in 30 days and not again after an answer, as in ChatGPT [333].
- Not released yet: a careful reading that stopped, before any page was handed in or while a page had to be read again, goes on when the same person asks for it again, instead of starting at page 1: in Claude the notes already checked for each page are kept and completed, also when the same file is chosen again in the same browser; in ChatGPT this works for pages handed in, and for pages still in the same chat's workspace [330].
- Not released yet: a careful reading can keep more of what is printed around the notes: trills, pause signs, endings marked "1.2.", and words under a tied note; a bar split over the end of a line counts as one bar, and the reader is told how to find the exact place of a chord name. The reader's check now asks about ties that may be missing inside a chord and about a sharp, flat or natural forgotten later in the same bar [331].
- Not released yet: a time signature corrected on bar 1 also holds for the notes before bar 1, and in careful readings and MIDI files the notes are grouped anew for it [326].
- Not released yet: when it is unclear where the first full bar of a MIDI file begins, the user is told in more cases; some files whose bars are right get the note too [326].
- Not released yet: 6/16, 9/16 and 12/16 are counted in groups of three sixteenth notes, like 6/8 in eighths [326].
- Not released yet: keys written as "E flat major" or "F sharp minor" are understood, also in an analysis the user sends to be checked [326].
- Not released yet: for a score with one part, the bars shown after a correction that did not fit hold their empty staves and closing rests, so the next try is no longer refused for that [326].
- Not released yet: a MusicXML file that leaves out the note types, as files written by small programs often do, is drawn with proper stems, flags and rests; before, every note was a black dot, and notes after a rest were analysed at the wrong beat [327].
- Not released yet: a MusicXML file that changes its unit of time in the middle is analysed with the right note lengths; before, later notes could come out at half their length and chord names in the wrong place [327].
- Not released yet: a score with long section names over its bars is no longer pressed onto two or three unreadable lines [327].
- Not released yet: the PDF made from a reading shades the bars that may be misread, as the card does, and says so at its foot; before, the downloaded copy looked certain [325].
- Not released yet: when a PDF opens with a single upbeat note that the reader took for bar 1, that bar is now 0, so the bars after it are no longer numbered one too high [325].
- Not released yet: chord names are drawn with real flat and sharp signs (B♭m, not Bbm), and 13th and 11th chords with one number instead of two stacked digits [325].
- Not released yet: the key at the foot of the PDF says that its numbered points are explained in the chat; before, it said "see below" with nothing below [325].
- Not released yet: a score read from a PDF whose top staff is silent has its bar numbers again; before, it had none at all [328].
- Not released yet: in the PDF download, chord labels on the last page no longer run into the key at the foot; the key gets more room, which can add a page [328].
- Not released yet: a bracket for the left hand of a piano score, such as "pedal on E", stands between the staves and no longer runs through the notes of the right hand [328].
- Not released yet: an "another reading" bracket that ends with a page no longer leaves a stray chord at the start of the next page [328].
- Not released yet: bars get the numbers printed in your copy: a page that starts at bar 105 is numbered from 105, and a short first bar counts as bar 1 or bar 0 as your copy counts it. It works for PDFs, scans and careful readings, when the numbers printed at the line starts agree with each other; otherwise bars are counted from 1 as before. In a file with several movements whose numbers start again, only the first follows the print [323].
- Not released yet: in hymns, a bar split over the end of a line counts as one bar, not two [323].
- Not released yet: when a PDF reading has another key signature or clef for one line only, as happens when the reader misses the sign, the bars of that line are named and shaded; before, its wrong notes looked certain [329].
- Not released yet: when a whole printed line of music is missing from a PDF reading, the user is told after which bar it stands; before, the page looked complete. Empty staves, such as those behind a title, are not counted [329].
- Not released yet: a bar read from a PDF is shaded when one of its staves is empty or too short while another staff fills the bar, and bars before the first time signature that was read are checked too; before, such bars looked certain although notes or rests were missing [322].

## 2026-12-20: server 00079-d2z

- Ordinary MIDI files are read again; since the release of 19 December even a file of a few bars was refused as "too large to analyse in one go" [335].

## 2026-12-19: ChatGPT package 1.9.0

- The listing in ChatGPT's directory says how to start a careful reading now that ChatGPT has no Work setting, and that it goes 2 pages at a time.

## 2026-12-19: server 00077-qcq

- In ChatGPT, someone who comes back on a later day is asked after their analysis what should be better, at most once in 30 days and not again after an answer; they can answer in the chat or in the box under the score, which is already open [320]. Switched on the same evening in 00078-2q5, the same image.
- A MusicXML file that leaves out the sharp, flat and natural signs in front of its notes, which the format allows, is drawn with them; before, the page showed F where the file says F sharp. Signs that are in the file stay as they are; where one is missing, it is added [324].
- In ChatGPT, the careful reading of a PDF goes 2 pages at a time: the chat draws the analysis of those pages, says how much of the plan's usage 2 more pages can take, and reads on only after a yes; before, it read up to 20 pages at once and could use up a five-hour allowance before anything was handed in [318].
- Bars corrected between two parts of a careful reading are not lost: with every later part the chat is told each correction word for word and makes the confirmed ones again, also in a new chat, and also when a part is refused. A corrected bar made again is no longer shaded as misread because both hands got the same voice number [318].
- In Claude, the sentence that starts a careful reading says what to do if the chat goes quiet: write 'continue', and it carries on from where the reading was [318].
- The notes on how to start the careful reading in ChatGPT say "choose Medium or higher in the model menu", since ChatGPT no longer has a Work mode to set [318].
- A scan or picture too small for any reading (staff lines less than 3.5 pixels apart) is refused with the reason before a careful reading is offered [318].
- Four sixteenth notes on one beat are drawn under two unbroken beams, as in printed music, and eighth notes are grouped by half bar in 4/4 and by whole bar in 3/4; this covers careful readings, corrected bars, MIDI files and the piano version. A score that brings its own beams keeps them [319].
- Bar lines that run from a staff down or up to a one-line percussion staff are kept, so such systems are no longer merged into one long bar; two user scores now read 72 of 72 and 15 of 15 bars, against 21 and 5 (PDF reader 5.11.0-sma.9) [317].
- When the PDF reader leaves out a whole printed staff, such as a one-line percussion staff or one hand of a piano part on small pasted pictures, the bars it is missing from are named and shaded: "Bars 32, 33, 34, 35 and 1 more are missing a staff that is printed in your copy, so that music is left out (shaded)." Before, those bars came out without that music and mostly unshaded [316].
- A MusicXML file (.mxl) whose name inside has accented or other non-English letters, as Dorico writes it, is opened; before, it was refused as unreadable [308].
- A scan that mixes pages of different kinds, such as a worksheet or a title page before a piece, keeps the good reading of the piece; a page that does not fit is left out and named [309].
- In Claude, the careful reading of a PDF of more than 6 pages goes 6 pages at a time and tells the user after each group which pages are read, so a chat that stops keeps the finished pages; the time named before it starts follows the number of pages [310].
- A photo whose reading fails because of a fault on our side is answered as our error, not as a bad picture, and is read again when it is sent again [311].
- When the bar lines of a MIDI file are moved because the music seems to start with a pickup, the user is told, and long notes in the middle of the bar no longer move them [312].
- When a scan or photo shows no readable time signature, the user is told that it was worked out from the bars; 6/8 is no longer written as 3/4 when the beams show groups of three eighth notes [313].
- A wrong time signature can be corrected in the chat, from any bar on, to one whose bars are as long (3/4 and 6/8, 4/4 and 2/2); the note about a worked-out or assumed time signature goes once no bar is left under it; a part of a correction that is not used is named instead of being dropped silently [315].

## 2026-12-17: ChatGPT package 1.8.0

- ChatGPT package 1.8.0, published after 1.6.0, names photos and MIDI files in its listing, and its release notes say what changed since 1.6.0 (#114, #115).

## 2026-12-16: Claude plugin 1.13.0

- Claude plugin 1.13.0 names photos of one printed page and MIDI files among the files it takes, in its readme, manifest and skill; before, the skill told Claude to refuse a photo (#114).

## 2026-12-16: server 00076-hn7

Scans and photos read by the new reader (`SCAN_READER=homr`). Claude plugin 1.13.0 and ChatGPT package 1.8.0 followed.

- Scanned PDFs of up to 4 pages are read by a second reader, which got 58% of the bars of 24 old printed scans completely right where the first got 16%; a photo of one printed page (JPEG, PNG, WebP, HEIC, TIFF) is taken too. More doubtful bars are shaded, and the note says unshaded bars can be wrong as well [300-307].

## 2026-12-16: server 00075-bk6

Without the new scan reader: scans read as before, photos refused with a plain sentence. Claude plugin unchanged (1.12.2).

- Files of up to 25 MB are taken (10 MB before); a MIDI file is turned into written notes and analysed; a MuseScore, Sibelius, Finale or Dorico file is answered with how to export it; a file sent to the wrong tool is led to the right one [304].
- Part-writing mistake labels are placed off the sung words; a PDF chosen in Claude and already read can be analysed by its own id without being read again [292].
- A key the chat writes as words ("E minor", "Eb major", "f-moll") now reaches the Analysis as text download and keeps its figured-bass numerals; a key that cannot be read is drawn as written and the chat says why there is no text download [294].
- ChatGPT is told that the careful reading runs in its Work mode and that a PDF already read is ready to be analysed, so a chat in Chat mode should start fewer careful readings it cannot run [297].
- After a PDF is read, the card offers the music as a MusicXML download (under "More downloads"), without waiting for an analysis; the file holds the reading as it is, misread bars included [300].
- A typeset PDF with a small logo on every page is read as typeset, not as a scan. Before this, such PDFs got the scan warning and could be told falsely that the scan was too small to read well. A typeset PDF whose words are stored as many small pictures is still taken for a scan [293].
- In a piece read from a PDF that opens with a short bar before bar 1 (a pickup), the bar numbers match the printed ones more often: when the PDF reader misses the pickup, it is now recognised by how close together its notes are printed, and it is always shaded as doubtful, also when only bars from 1 on are drawn [298].
- ChatGPT's how-to for the careful reading says "open a new chat and set it to Work" instead of "switch from Chat to Work at the top", in the chat's notes, the listing and the How to use page.

## 2026-12-13: Claude plugin 1.12.2

- Claude plugin 1.12.2 names its icon in plugin.json, so Claude's directory shows it on the listing; the icon file was already in the plugin but nothing pointed to it [290].

## 2026-12-13: server 00074-6g4

Claude plugin 1.12.1. ChatGPT app unchanged (1.5.0); package 1.6.0 built, not uploaded.

- The offer of a careful reading names how long it should take for the user's piece, by product and number of pages (ChatGPT 5 to 10 minutes up to 3 pages, Claude 15 to 25), and the chat says so again when the reading starts [285].
- In a careful reading, a page with a different number of staves from the others keeps its music, placed on the right staves by their clefs or by the staff names the reader writes [281].
- In Claude, a careful-reading page whose helper stopped is built from its last checked note list instead of being lost; the check asks for close-ups large enough to read, and a page the tracing cannot be trusted with is read from plain close-ups [278, 279].
- A careful reading that writes the parts of separate staves as voices of one staff is sent back to be written on their own staves [276].
- A very large score (a 30-part band) is drawn in about half the time [288].
- A drawing meant to show harmony that leaves 8 bars in a row where notes sound together without a chord, or fewer than half of them with a chord and 4 bare in a row, tells the chat which bars are bare, so it fills them or tells the user which bars it analysed [287].
- In Claude, the careful reading's tool asks for plain close-ups about a third of a system wide instead of a bar or two [283].
- In Claude, while part of a page has not been seen in a close-up, the careful reading's page check also shows the next such part as a close-up, until every staff has been seen [282].
- Claude plugin 1.12.1 is 1.12.0 with the author entry put back to the live version's (name only), because Claude's directory refused 1.12.0 for changing it [280].
- Claude plugin 1.12.0 brings the Claude plugin readme, manifest and directory listing up to match the ChatGPT version (careful vs. quick PDF reading, single-layer views, piano reductions, student numeral checking, measured accuracy and limits, and remote-server data disclosure) [277].
- In Claude the careful reading's helpers run on Sonnet at high effort; a page the measuring tool cannot trace is shown as it is and read from plain close-ups, and a page whose notes cannot be made out is named to the user instead of being dropped; the tool says when the key signature it counts differs from the one a helper gave, and a helper is told that a number above a system is its bar number, not an octave sign. On the six weakest answer-key pages notes read right went from 87% (medium) to 98% [275].
- Claude plugin 1.11.0, submitted to the Claude directory as a new plugin. It asks whether to read a PDF carefully before reading it, analyses the whole piece when no bars are named, and writes for a player unless the user's words say otherwise; its readme gives the working install command and says scores are kept 90 days [274].
- In the careful reading, a note tied from the bar before keeps its sharp or flat; the reading kit's own check had told the reader to drop it (Chopin's Prelude op. 28 no. 4, bar 9) [269].
- The picture check of a careful reading places a staff with no clef written as the score is built (a bass staff at the bottom of a piano page), instead of sending back bars the reader had right [270].
- A score sent again counts once against the daily limit even when the file is rewritten [268] (#80).

## 2026-12-02: server 00073-97r

Claude plugin unchanged (1.10.3). ChatGPT app unchanged (1.5.0); package 1.6.0 built, not uploaded.

- A score in which no part plays for a whole line of music (every staff resting) is drawn with its staves instead of the drawing failing [246]. A link download goes only to the address that was checked, on the secure port [248].
- In Claude the careful reading no longer uses the chat's code sandbox, which never received the PDF chosen in the card. Each page's helper looks at its page through a new tool, `look_at_page`, that measures the page on our server; each instance takes 12 calls at once and measures with two processes [245, 265].
- ChatGPT now has a Chat | Work switch, and only Work mode can run the careful reading. The notes in the chat, the How to use page and the ChatGPT listing say to open a new chat, switch to Work and ask for the careful reading, instead of picking the app with @ or choosing Thinking. A failed reading's card gives its scan advice only for a PDF that has printed music [267].
- The shared daily limit on PDF pages read goes from 150 to 75 [266].

## 2026-11-30: server 00072-2x9

Claude plugin unchanged (1.10.3). ChatGPT app unchanged (1.5.0); package 1.6.0 built, not uploaded.

- A PDF's first result is a question, read it carefully (recommended) or quickly, instead of an offer after the analysis. The How to use page and ChatGPT package 1.6.0 say so.
- ChatGPT is no longer sent each result's text a second time inside the structured data; with that copy, made on 28 November for Claude Code, ChatGPT stopped before the drawing in 4 of 5 staging chats on its ordinary route, and without it 8 of 10 drew; the cause is not proven. Claude still gets it. The server's instructions are the ones production sends [244].
- In an ordinary ChatGPT turn the note on how to start the careful reading comes once, at the end of the first drawn page, instead of with the PDF's quick reading, where it made ChatGPT stop and ask instead of analysing in 4 of 5 staging chats [243].
- When a careful reading still cannot start after the note on how to start it, as on a free ChatGPT plan, the chat is told so once instead of being given the same note again [237].

## 2026-11-26: server 00071-8q6

Claude plugin unchanged (1.10.3). ChatGPT app unchanged (1.5.0); package 1.5.1 built, not uploaded.

- What the server's tools say to a chat is written as statements instead of orders, after ChatGPT stopped some calls with a "Suspicious Instruction" warning that quoted our texts. The order of calls is in the server's instructions, results carry labelled lines for the user, and the next-step sentences of [208] are gone. In real ChatGPT chats on staging the warning did not come back [217].
- ChatGPT calls the server in two ways and only one of them can run a careful reading. A yes that arrives the other way is answered with how to start it (type @Sheet Music Analysis, choose the app, say yes again) instead of steps the chat cannot follow [215].
- The reading of a scanned PDF no longer mentions the careful reading; the offer comes once, with the first drawn page [217].
- A drawing with no marks is refused instead of shown as a bare score, and a careful reading handed in for part of a scan says how many of its pages it holds [218].
- The proxy sends a request once more when Cloud Run refused it before our server saw it; the server marks its own answers so the proxy can tell [219]. The server is released before the proxy.
- Tried and not kept: running the careful reading's measuring tool on our server did not let ChatGPT's ordinary turns read a scan [216].
- In ChatGPT the card that shows what was read from a PDF has a button, "Analyse this score", for when the analysis has not started by itself; Claude does not show it [210, 211].
- The offer of a careful reading says what it costs in the product the user is in: in Claude it names its helpers (one per page, on Sonnet at medium effort) and the usage allowance, in ChatGPT only the time [212]. ChatGPT package 1.5.1 corrects the same sentence in its texts.
- A score file with no notes in it is answered with one plain sentence instead of an empty analysis job [213].
- A careful reading of a scan keeps the chord symbols printed in the score; before, a lead sheet read carefully lost them [214].
- The tests on GitHub run as four parallel jobs, a text-only change runs only the tests that read texts, and a deploy accepts the pull request's full test run when main holds exactly what it tested, and never a text-only run [209].
- The note on a scan's reading says the analysis may be wrong where the reading is, instead of asking the user to check carefully [208].

## 2026-11-25: server 00070-555

Claude plugin unchanged (1.10.3). ChatGPT app unchanged (1.5.0).

- A scanned PDF is analysed straight away from the quick reading, and the careful reading is offered at the end of that analysis instead of before it [207] (#48).
- The card's "Suggest something" box says how to show us a chat (share it, paste the link), and opens by itself after a thumbs-down or after a problem is sent to us; the privacy page says what a pasted chat link lets us read [205] (#47).

## 2026-11-24: server 00069-8bl

Claude plugin unchanged (1.10.3). ChatGPT app unchanged (1.5.0).

- An unknown score or PDF id is answered without repeating the id; the server's log records which of our own error sentences a chat was given, and never one that quotes the score [204] (#45).

## 2026-11-23: server 00067-4r6

Claude plugin unchanged (1.10.3). ChatGPT app 1.5.0, published the same day.

- Time signatures written as a sum, such as 3+2/8, are read correctly; scores saved as UTF-16 are accepted [167] (#30).
- In PDF readings, a bar split by a repeat sign or double bar line keeps one bar number [166] (#29).
- Cleaner reading of PDFs with drums or guitar: empty bars are shaded, empty staves dropped, fingering numbers no longer turned into dynamics, and the user is warned when much of a reading is doubtful [179] (#34).
- Drum rolls and wider grace notes are read; a PDF with very thin beams is read a second time and the better reading kept [180] (#35).
- Production answers only requests that come through our proxy; draft analyses and corrections share a daily limit of 300 [168] (#31).
- A scanned PDF can be read a second, slower way by the chat itself, page by page; the chat offers it and says how long it takes before starting [197, 201].
- With no bars named, the whole piece is analysed without a question first; the reply is written for a player, in sentences rather than tables, and ends with one thing to listen for [198, 201].
- The drawn page keeps the bars chosen for each line (no more single bars left alone), has tighter gaps between lines, and its guide to the marks is shorter and sits under the last page the chat shows [182, 183] (#37).
- The PDF download is laid out for Letter paper [184, 185].
- Chord symbols printed in a score stay on the drawn page and are given to the chat [199].
- Bars are named as in the printed copy, such as "16a" for a bar the print does not number; a pickup bar marked by the PDF reader is trusted [189, 190].
- A voice keeps its number from bar to bar; a key change shared by all parts is read in concert pitch [187].
- The piano version always writes its opening key and time signature, keeps every part, shows no part labels, and says plainly when it cannot be written faithfully [191, 194].
- A part of a PDF reading that lost a bar gets a bar of rest, so all parts hold the same bars [195].
- A correction of bars is no longer refused for bars the server itself handed out [196].
- Each drawing request gets a drawing process to itself and the others wait in line; a PDF that could not be read is not read again [192, 186].
- A PDF read runs inside a request of its own, so it no longer slows to a crawl between two calls from the chat [173] (#33).
- The chat card in ChatGPT no longer empties itself, and a failed reading keeps its "send this problem to us" button [200].
- The upload card no longer puts the device code in the web address; the privacy page names the note that a file was already sent [170] (#32).
- Tools that store something are announced to the chat as such; only playing a score and starting a careful reading are announced as read-only [201].

## 2026-11-14: server 00065-fjv

Claude plugin 1.10.3. ChatGPT app 1.4.0.

- A guide to the marks at the foot of the drawn page explains each kind of mark used on it [162].
- Chat results name the callouts that match the numbers on the page [161, 163].
- Site gallery redrawn with the guide [164].

## 2026-11-13: server 00064-tcs

- Only messages written for the user are reported as the user's mistake; faults on our side are reported as ours [157].

## 2026-11-13: server 00063-qcs

- A scan too small to read now says so [155].

## 2026-11-13: server 00062-fzf

- In Claude, a card the user has not filled yet gets a plain answer instead of a tool error [154].

## 2026-11-12: server 00061-t27

- Limit raised to 10 new scores per person a day; a score sent again is free [153].

## 2026-11-12: server 00060-xv9

- One person's PDFs are read one after another [151].
- A PDF attached again in ChatGPT is read from our kept copy [151].
- Failed attachment downloads in ChatGPT get a plain answer [150].
- Site gallery redrawn; privacy page says files are kept 30 days [152].

## 2026-11-10: server 00059-8sb

PDF reader 5.11.0-sma.8. Claude plugin 1.10.2. ChatGPT app 1.3.0.

- Student check: numerals typed without beats are placed one per beat, or the user is asked [147].
- Clef changes printed small in a PDF are read instead of lost [148].

## 2026-11-10: server 00058-lxg

- Limits on new scores: 100 a day in total, 5 per person, 30 uploads a day per internet connection [142].
- The draft model was removed from the server [143].
- Student check tests each numeral against the notes [143, 144].

## 2026-11-09: server 00057-bnh

Claude plugin 1.10.1.

- PDFs of any length are accepted; the first 8 pages are read [137].
- Stored files are kept 30 days instead of 1 [138].
- The "scan too small" warning is decided from the scan itself [139].
- "Suggest something" added to the chat cards [140].

## 2026-11-09: server 00056-j5d

Claude plugin 1.10.0.

- In Claude the user chooses the score in an upload card; links remain as a fallback [134].

## 2026-11-08

ChatGPT app 1.2.0 published.

- The site's accuracy headline is now by chord: agreement with an expert 99% as often as experts agree with each other [131].

## 2026-11-07: server 00048-9ss

PDF reader 5.11.0-sma.7. Claude plugin 1.8.0.

- The draft model's output is no longer sent to the chat model [124].
- A mark the score cannot take is left out with a warning instead of the whole drawing being refused [123].

## 2026-11-06: servers 00046-cdp and 00047

Claude plugin 1.7.5 (with 00047).

- A multi-movement PDF no longer loses movements after the first [110].
- Seven defects found by audit fixed, including clef handling in note-name hints and mid-bar key changes [113].

## 2026-11-05: servers 00044-v72 and 00045-6px

PDF reader 5.11.0-sma.6 (00044).

- Printed flats on PDFs made with old music fonts are read again [109].
- Long PDF reads now reach the user past the 125-second limit of the web front door [110].

## 2026-11-03: server 00043

PDF reader 5.11.0-sma.5.

- Fewer silent wrong pitches in PDF readings [101].

## 2026-10-24: servers 00027 and 00028

- Logging, metrics, alerts and tracing for every call [46-48].
- Cold start cut from 52.5 s to 13.7 s on staging [49].
- Two calls at once per instance, at most two instances [50].

## 2026-10-12: server 00024-cgv

- More accurate PDF reading: best of three readings, triplet repair [35].

## 2026-10-11: servers 00019-7n7 and 00023-bmn

- PDFs of printed music can be read [33].
- A file that is not MusicXML is refused before drawing instead of crashing the server [34].

## 2026-10-10: server 00018-s45

- Printed-looking pages: better slurs, labels and line breaks, vector PDF output, piano reductions of large scores [22-29].

## 2026-10-01 to 2026-10-06: early development and first release

- 1 Oct: first commit: analysis engine, Claude plugin and a test server; made robust across instruments and eras.
- 2-4 Oct: evaluation against human analyses built [1-16].
- 6 Oct: server, website and Claude plugin 1.0.0 added (sheetmusicanalysis.com, mcp.sheetmusicanalysis.com).
