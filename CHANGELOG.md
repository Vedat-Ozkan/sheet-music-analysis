# Changelog

What changed for users, newest first. Numbers in brackets are entries in `docs/engineering-log.md`; #n are pull requests.

## 2026-12-27: server 00082-rfp, website and plugin 1.14.0

### Clean copy and analysis

- You can ask for a clean copy of your score, newly drawn with no analysis on it, with PDF, MusicXML and MIDI downloads. When it is not clear whether you want a copy or the analysis, the chat asks; before, a request for a plain copy was refused. Bars that may be misread are shaded on the card only; the downloaded page names them in a line at its foot. For a copy made from a PDF, scan or photo, you are told what may be missing, and for one made from a MIDI file, that small details may differ from your own score. For every clean piano version you are told what it leaves out, and that its MusicXML and MIDI files hold your original score [347, 360].
- A very long score, such as a piano movement of more than about 200 bars, is analysed and drawn in parts: the first part comes with a note that says which bars it shows and how many parts there are, and you are asked whether to go on. Before, all of it had to be handled in one go. 99 of 585 public scores are that long. You can still ask for the whole score at once, and a clean copy shows all of it unless you name bars [354, 428].
- When the chord names of an analysis mostly do not fit the notes that sound, the chat is asked once to correct them before the page is drawn. If they still do not fit, the page is drawn and the reply says so. This takes about 40 seconds more and is meant above all for ChatGPT's free model: in our own test with 36 pieces, not in real chats, the share of the music with key, chord and bass all as an expert has them rose from 17% to 42%; for the paid model it is 69%. A single melody or a passage under 12 bars gets no such check, and wrong chords can still pass it [388].
- The chat is now also asked once to correct its chord names when it hears mostly the same chords as our own count of the notes but names another key nearly all the way through, for example A minor for a passage in C major. In our test with ChatGPT's free model this finds 5 of the 11 answers that were less than a third right and were drawn all the same; none of about 1,900 answers that were at least half right is asked about because of it. How much better the corrected pages get was not measured [478].
- The chords that the chat is given for such a correction follow each key signature of the piece, and a higher note of the accompaniment is no longer taken for a new bass. In 272 pieces labelled by experts, the share of the music with key, chord and bass all as the expert has them rose from 49.4% to 50.4%. How much of this reaches the finished analysis was not measured [455].
- One drawing can take the whole of a score with many staves; before, the chat was told that it could draw only some bars of it at a time, for example 80 of a symphony movement, which was not so [416].
- A few bars drawn as a piano version keep the key and the section letters that begin before them; before, they were lost, and the chat was told that those bars do not exist [471].
- When none of the marks of an analysis would be on the page, for example because they belong to other bars or a phrase ends where it begins, you no longer get a page without marks; the chat is told why and can ask what you want [347].
- When you ask for some bars only, the chat also names bars that may be misread elsewhere in the MusicXML file, which always holds the whole score; the card, and the note on shaded bars in the chat, speak only of the shaded bars on the pages the card shows [347].
- The notes given to the chat include every note of a bar that is longer than its time signature allows; before, the rest of the bar was left out [334].
- Keys written as "E flat major" or "F sharp minor" are understood, also in an analysis you send to be checked [326].
- 6/16, 9/16 and 12/16 are counted in groups of three sixteenth notes, like 6/8 in eighths [326].

### Drawn pages: notes and signs

- The first page of an analysis explains its signs in plain words, starting with "Begin here": the key, where home moves to when the key changes, the Roman numerals and their small numbers, tonic and dominant, section letters, boxes, circles and arrows, and only those that are drawn. Before, the last page gave only the full names of some short forms. Functions are always written as words (tonic, dominant, pre-dom.), never as T, PD and D [459].
- Clefs stand where the file puts them, and the notes after a new clef in the middle of a bar stand at the right height in every voice [336]. Before, a clef could stand behind the note it belongs to, in front of too many notes, or be missing. In 171 public test scores, the notes that a player would read as another note fell from 167 to 5 [379]. A clef also no longer slides in front of the note before it when both hands of a piano piece change clef at the same moment, as in four bars of Debussy's "Le jet d'eau" [404]. When a file gives one staff two clefs at the same place, the last one, which is the one meant, is drawn; 13 of 1,838 public scores have such a place [434]. Small notes right beside a new clef stand at the right height too: in 1,658 public songs and string quartets, 14 such notes in five pieces read as another note before. A clef that the score file hides is shown where notes need it, and a line no longer begins without its clef because of a hidden one. In the same 1,658 scores 108 notes in seven pieces read as another note before, now one, and 2,609 notes in five pieces stood on lines without a clef, now none [451].
- When a file sets the clef for drums on the staff of another instrument by mistake, the staff keeps its own clef, and the notes get back the sharps and flats that such a file leaves out. In 1,658 public songs and string quartets this happens in two, a quartet by Mozart (K. 465) and one by Fauré (op. 121): 2,937 notes of the first violin stood without a readable clef, and the chat was told a wrong pitch for 1,107 of them; now none. The piano version, the MIDI and the MusicXML download are right too. A part that begins with the drum clef stays as it is, and so does one in which no sharp or flat is printed under that clef, because the mistake cannot be told for sure there [462].
- Bars that came out empty because the file hides one staff of the piano have their notes again, among them most of two lines of Ravel's "Jeux d'eau" (293 notes in the whole piece). A staff that the file hides in places is left out on every line where it only rests, as in print [364].
- Ties join the two notes that the file ties. In 171 public test scores, the ties that were missing fell from 52 to 16, and those that ran to a wrong note from 72 to 2 [397]. A tie that a file begins and never ends, as some older programs write it, is drawn too, and the note is held in playback, in the MIDI file and in the analysis; before, it was struck again. This was so for about 4,700 ties in about 70 of 3,865 public files; in 267 readings of PDFs and scans it adds 2 wrong ties [377]. Of 421 ties at small ornamental notes 356 were wrong, now 85 [365].
- 8va lines (the dashed lines that mean "an octave higher") cover the notes they belong to and end at the last of them. Before, in 1,008 public files, 555 notes stood an octave off with no such line over them, and 585 stood under a line as if it were not there. In our last count, on 172 scores, 4 notes were left, all in one bar by Liszt. Where two voices meet at the first or last moment of a line, it now covers the notes of both [451]. When a scan is misread, a line can still be too long, too short or invented [355, 357, 381].
- Slurs run through fewer notes, stems and beams: in 219 public scores 44 slurs within one staff still did, before 138 [366], and a later repair lowered the number again [401]. Slurs stay on the side the score gives them, except small ones under one beam where the staff has a single voice [336, 407], curve between the two hands [336], and shoot up high above the music less often [366]. A few look worse than before, for example one in Brahms's op. 118 no. 2 that now crosses a note of the melody [407].
- Rests stand clear of the notes and stems of other voices and of the other hand, and rests that last a whole bar do too; before, they often sat on top of another voice's notes [336, 411]. Of the last 36 such rests in our 171 public test scores 33 are now clear; a few other rests still touch a stem or beam [411]. When several voices of a staff rest at the same time for the same length, one rest is drawn [337].
- Loudness marks, crescendo and diminuendo signs and words lie on each other far less often: in 219 public scores 10 times, before 73 times, and on a note, stem or beam 7 times, before 88 times [336, 366]. Words that would run off the right edge of the page are moved back onto it [366].
- More beams are drawn as the file has them. Beams that run over a bar line break off less often: in 153 public scores that have such beams, the notes without their beam fell from 643 to 256 [423]. In files that do not say where a beam ends, as in some Beethoven string quartets, the notes are joined up to the next rest or bar line [412].
- In piano music, a note that belongs to both hands at once, as the first note of a run that passes from one hand to the other, is drawn for both hands, as in print. Before, one of the two was left out together with its accents and the beam of the whole run. In 171 test scores, the notes without their beam fell from 399 to 110; most of those put right are in Debussy's "Pour le piano" [383].
- Notes that sound together stand together more often. In files with irregular groups of notes or several voices on a staff, 10,707 notes in 201 of 1,205 public scores were drawn at another moment than the file gives, now 1,697 in 39 [365]. In some files, among them 14 sets of piano variations by Beethoven, two voices of one staff were drawn one after the other; of 1,045 such notes 104 are left, 69 of them in one fast run in Beethoven's sonata op. 31 no. 1, which is now less exact against the left hand than before [412].
- When the key changes in the middle of a piece, every part gets its own key signature, as instruments such as clarinets and horns need it; before, all staves got the key signature of the first part, in 32 of 3,811 public files. A key that a scan reading gives to one staff by mistake is now seen on that staff [375]. Where a file hides a key signature, the notes get the sharps, flats and naturals they need; before, they read wrong, 267 of them in a song by Bridge [376].
- In scores whose parts have different time signatures at once, such as a voice in 4/4 over a piano in 12/8, each part shows its own, and the parts stay together. Before, all staves showed the time signature of the first part or none, and one part could end early and stand over the wrong notes, in the analysis and the MIDI file too. 41 of 3,866 public scores are of this kind; in one of them, a quartet by Cras, eight bars stay wrong because the file contradicts itself [389].
- Repeat signs, endings, double bar lines and final bar lines that a file gives only in a lower part, for example in the piano under a voice that rests, are drawn, and playback, the MIDI file and the analysis follow them; before, they were left out. Where the parts of a file disagree, nothing is added. In readings of PDFs a sign that was read in the wrong place can now show as well: of 12 signs added in 72 readings that we could check, 8 are right and 4 wrong [384].
- In older editions a natural and a sharp, or a natural and a flat, are printed together to say that a double sharp or double flat is over. Such a note now sounds as printed, in the player, the MIDI file and the analysis; before, it was taken for a natural: 59 notes in 16 of 1,658 public songs and string quartets. And when two different notes stand on one line at the same moment, for example an A and an A sharp, the next note on that line in the bar gets its sign, so that it is clear which one is meant [442].
- A note no longer loses its sharp, flat or natural because the file gives the sign only to a hidden copy of the note; this was so for 102 notes in 12 of 1,205 public scores, 19 of them in Chopin's first Ballade [365].
- More of what a file holds is on the page: slurs that begin or end on a rest, trills and open-string signs that some programs store under another name, repeat endings with their own words, such as "1.-5.", and the sharp or flat of a held note when a passage begins in the middle of it [419]; and words over a staff that rests for a whole line, such as "muta in E" [415]. Not solved yet: in four Beethoven string quartets, some marks that stand both above and below the same staff are drawn only once [413].
- Where two voices share one note head, the note has the stems of both voices; before, the beam of one voice hung over the notes without touching them. This was so in 12 public pieces, among them Chopin's first Ballade and Debussy's "Clair de lune". Five stems still stand slightly beside their note [424].
- When two voices on one staff cross and their notes stand a third or more apart, the notes stand in one column, as in print, where that is safe [343]. Where three voices meet, a note steps aside only if it would touch another, and only as far as it must. Not solved yet: where a sharp, a flat or a dot stands between the notes, they stand further apart than in print; in 1,658 public songs and string quartets there are 699 places where a note stands too far to the right [437].
- The wavy line that tells a pianist to roll a chord is drawn also where the file attaches it to only one note of the chord; before, it was missing there, at 709 of 12,987 such signs in public scores, now at 53 [384].
- A crescendo or diminuendo sign that is followed at once by another reaches up to it, as in print; before, it stopped half a beat early. In playback the change in loudness lasts as long as written too [396].
- A tremolo between two notes (a quick to and fro between them, printed as two notes with thick strokes in between) is drawn with both its notes. Before, a note and the strokes could be missing: this was so for 10 tremolos in 2 of 1,658 public songs and string quartets, by Mahler and Pauline Viardot. In the Mahler song the missing notes were also not heard in playback and not in the MIDI file [444].
- In a few scores, a slur or tie that hangs on a small note nobody can see no longer sends staves, stems or beams far off the page; we know of three such public scores, among them Berg's string quartet op. 3 [426].
- Files made with other notation programs, above all older Sibelius and Finale files, are read better. Loudness signs, crescendo and diminuendo signs and words that belong above a staff stand above it; before, they were drawn below, and where the same sign also stood below, one of the two was lost. In Beethoven's string quartet op. 132 this was so for 26 words and loudness signs and 35 crescendo or diminuendo signs. A slur no longer runs from one player's line into another's: among 2,311 public files this happened 50 times in 9 of them, now in none. Where a file has one slur end too many, the slurs after it are no longer lost. A rest that lasts a whole bar stands in the middle of its bar and no longer makes the bar wider. A word that is sung over several notes goes on with hyphens; in 27 files a line stood there instead. In one file from a very old MuseScore, 37 notes had lost their sharp or flat or had one too many, on the page and in what the chat was told; they now have the pitch the file gives [463].

### Drawn pages: words and labels

- Marks of an analysis stand at the beat they belong to in more places. A cadence that falls in a bar without a chord name is marked in that bar; before, its box could stand a bar too early. A bracket that ends on a cadence includes the closing chord. When one beat has two chord names, such as the same chord read in the old key and in the new, they stand one above the other and no longer push the next names along; the same name twice on a beat is printed once. Where words are sung under the lowest staff, the names below them no longer reach into the next line of music or off the foot of a printed page [461].
- The small labels beside notes (such as PT or SUS) and the words of the arrows no longer stand on notes, stems, beams, slurs or sung words, and the thin line from a label to its note no longer runs through other signs, with a few exceptions. In 360 passages from public scores, labels of these two kinds lay on something printed or on staff lines 86 times on screen, now once; the thin lines ran through a sign 45 times, now twice. The words of the arrows have changed since, see below [456].
- Words over the music are easier to read. Words that a file puts on two lines no longer run together ("trèsléger"), two directions at the same place no longer lie on top of each other, and two equal loudness marks are no longer printed side by side ("f f"). In 2,778 public files there were 570 places of the first kind [385]. A single word beside a loudness mark stands on the side the file gives, "più p" and not "p più"; a few words and longer directions are still on the wrong side [365, 385].
- The line after a held word ("blut____") and the dashes after words such as "cresc." or "rall." run through other signs far less often. On the screen pages of our public test scores, such lines, and 8va lines (the dashed lines that mean "an octave higher"), ran through another sign at 445 places, now at 137. Most of those left are 8va lines for the left hand in a few piano pieces, which still cut through stems and beams between the two staves [439].
- In a song for one singer, the short names of voice and piano ("Vo.", "Pno.") no longer stand before every line; the full names stand before the first. In duets and choirs, where the names say who sings, they stay before every line [443].
- Sung words now hardly ever run into each other ("thoumind"): two words are kept a space apart, and a line takes no more bars than fit. In 1,462 public songs, duets and choirs we counted the places where two words almost touch, that is, where the gap is smaller than about half a space: on the screen they fell from about 6,400 to 149, in the PDF from about 5,100 to 137. A few songs take a page or two more [443, 446].
- A tempo word such as "Allegretto" or "Rit." is printed over the top line of music even when the file attaches it to a singer or instrument who is silent there and is left out. Before, it was missing from the page: 192 such words in 3 of 1,658 public songs and string quartets, 190 of them in Berg's string quartet op. 3 [446].
- A syllable that the file gives twice for the same moment, for example because two voices share it, is printed once; before, it could stand twice, one beside or on the other, in 7 of 1,462 public songs, duets and choirs [446].
- A remark that begins with an empty line in a box is printed again; before, it was missing from the page [449].
- A loudness sign or word that a file places many beats before its own bar is printed at the start of that bar; before, it could stand in an earlier bar or beside the paper, where nobody sees it. 7 of 1,658 public songs and string quartets have such a sign [450].
- On the drawn pages and in the PDF, a long remark over the music is broken into lines, so that all of it can be read and it no longer squeezes the sung words below; before, its beginning or end could be cut off at the edge of the page. We found such remarks in 48 of 1,658 public songs and string quartets. The first picture of a PDF or photo you send, and the picture of a corrected bar, do not have this yet. A long note under the lowest staff, like a footnote, begins at the left and runs across the page when it would otherwise take many short lines. Two of these scores take one printed page more [445]. Words written after a tempo number stay with it: "Moving gently ♩ = about 72" instead of "Moving gently about 72 ♩ =" [440].
- A clean copy shows the pedal marks of your score: "Ped." with a star where the foot comes up, or a line under the music. A page with an analysis and the piano version stay without them, as they would stand among the chord names. A score read from a PDF or a photo has none either, because the reading often finds only half of them. In 648 public scores with pedal marks or words about the pedal, 15,212 of 15,219 marks are on the page, and the scores take 1 to 2 more pages in 100 [457].
- Words about the pedal, such as "con Pedale" or "senza Ped.", are printed on every page, with or without an analysis; before, they were left out when "Pedale" had a capital P. This was so in 39 of 1,818 public scores [457].
- A star that points to a footnote is printed at its note. Before, every star standing alone was taken for the sign that lifts the piano's pedal and left out, so the footnote below had nothing pointing to it. We found such stars in 22 of 1,818 public scores [447].
- A tempo word that is also the title of the movement, such as "Allegro", stays over the first bar and sets the speed of playback; before, it was taken for a second title and left out. 58 of 1,206 public scores are played at another speed for this reason [365].
- Codes that music researchers store as chord names, such as "{" or "Ger6", are no longer printed over the music; chord names such as "Am7" stay. This also leaves out "N6" or "Ger65" when you typed them into your own file as chord names [399].
- Chord names are drawn with real flat and sharp signs (B♭m, not Bbm), and 13th and 11th chords with one number instead of two stacked digits [325].
- On the drawn pages and in the PDF, the boxed rehearsal letters of a score with many parts stand over their own bar. Where the part they belong to rests for a whole line, they used to stand at the start of the line: 28 of 294 such letters in 34 public scores, now none [441].
- A section labelled by a letter is named by a boxed letter where it starts instead of a line over every bar, and an excerpt that starts inside a section shows its name [337].
- A score with long section names over its bars is no longer pressed onto two or three unreadable lines [327].
- An arrow from one note to another now runs as a curve above or below the music instead of a straight line through the notes between, and its words name the two notes, such as "F♯ rises to G". Before, they were often codes such as "7→3" or "LT". Why the move matters stands in the chat's answer. The red marks of the part-writing check look as before [460].
- When a new line begins while the chord from the line before is still sounding, the line starts with that key and chord in grey, the chord in round brackets, such as "C: (V7)". Before, the line began without any chord. Where the notes no longer fit the old chord, nothing is repeated. The explanation on the first page says what the grey brackets mean [460].
- The thin line from a small label such as SUS or PT to its note now rarely passes another chord or a bar line, so it is clearer which note is meant [460].
- A bracket for the left hand of a piano, such as "pedal on E", stands above the music, like all other brackets. Before, it stood between the two hands and could run through notes. In a score for several players, the bracket for one of them still stands at their own staff [460].
- An arrow or line between two notes is drawn also when the second note stands on the next page: each page shows its half. Before, it was missing on both. A mark on a note that two voices share no longer gets lost when the file hides one of its two heads [474].
- An "another reading" bracket that ends with a page no longer leaves a stray chord at the start of the next page [328].
- Three small faults on the page are gone: sung words that a file numbers as the second verse stand close under their staff, thirty-second notes that some files write in a roundabout way are no longer drawn as sixteenths, and names made up by a program, such as "MusicXML Part", are not printed before the staves [399].

### PDF downloads

- The PDF download often needs fewer pages. Lines of music stand closer together, on the screen page too [336]. Where printing the notes up to a tenth smaller saves at least one page, that is done too; otherwise they keep their size. Our 177 test scores take 1,175 pages, against 1,316 with every score at full size [418, 435]. When a score has so many staves that its lines are taller than the paper, the smaller notes also bring more bars onto each line: a symphony movement by Dvořák takes 12 pages, before 21 with half-empty lines [410].
- The PDF made from a reading shades the bars that may be misread, as the card does, and says so at its foot; before, the downloaded copy looked certain [325].
- The PDF of a passage has the same bars on each line as the page on the screen. Before, 26 of 148 test passages of 12 bars were divided differently, sometimes with a single bar alone on a line [398].
- In the PDF download, chord labels on the last page no longer run into the key at the foot; the key gets more room, which can add a page [328].
- The key at the foot of the PDF says that its numbered points are explained in the chat; before, it said "see below" with nothing below [325].

### Reading PDFs, scans and photos

- A scan of more than 4 pages is read by the same reader as a shorter one, which gets more bars right and in our test needed less time, so a long scan ends less often with "took too long" and nothing. As before, the first 8 pages with music are read [405]. If some pages of a scan, long or short, cannot be read in time or at all, you get the others and are told which are missing; before, the reading could start over and end with nothing [352, 405].
- When one page of a scan has no bars that can be read, the other pages are kept and that page is named as missing if it cannot be read in another way; before, the whole scan was read again by a weaker reader. For a page there was no time for, you are now told so in more cases; before, it could be said that it "could not be read" [482].
- When a scan could hardly be read at all, you are told so plainly: "I could not read this scan well enough: most of its bars are probably wrong", with advice on what may work better. Before, you got the same warning as for a reading that is half in doubt. In our test with 125 scans it was said of 17, all with fewer than a third of their bars right; some scans that are just as bad do not get it [359].
- Every page that could not be read is now named. Before, a page of a PDF could be missing without a word when the reader failed on it in a certain way; in our test with 73 PDFs this happened in 2, both scans. After such a lost page, the search for lines and staves missing from the reading did not work; now it does [488].
- When a whole printed line of music is missing from the reading of a PDF, scan or photo, you are told where it stands; before, the page looked complete. Empty staves, such as those behind a title, are not counted [329, 334].
- After a PDF is read, the search for lines of music that are missing from the reading takes a third to half less time: for 8 crowded pages 21 seconds instead of 33 in our test. When it runs out of time on a long PDF, you are still told what is missing on the pages it finished; before, you were told nothing [486].
- A bar read from a PDF is shaded when one of its staves is empty or too short while another staff fills the bar, and bars before the first time signature that was read are checked too; before, such bars looked certain although notes or rests were missing [322].
- When a PDF reading has another key signature or clef for one line only, as happens when the reader misses the sign, the bars of that line are named and shaded; before, its wrong notes looked certain [329].
- In a scan or photo, a bar is also shaded when the reader was unsure of a sharp, flat or natural in it. On 28 old scans, of the 112 wrong bars whose only mistake is such a sign 81 are now shaded, before 53; these are the scans the limit was chosen on [341].
- In a scan or photo, a bar that is shorter than its time signature but makes sense as printed, such as an upbeat, keeps its printed note lengths and is shaded for checking; before, note lengths were changed until the bar was full. On 29 scans, the bars made worse by such changes fell from 61 to 20, but the bars put right by them also fell, from 236 to 185. Plain eighth notes in 3/4 no longer become dotted [340].
- When only some pages of a PDF were read, the note gives the right reason for each missing page: left out to keep the wait short, no time left, or not readable. It also says that a page sent on its own becomes a score of its own. Before, unreadable pages too were said to be left out to keep the wait short, and one note could contradict itself about which pages were read [391, 416, 428].
- In a scan, a note that is held over into another voice or onto the next page is read as held; before, it was struck again, and the bar was not shaded. In 191 scans with a correct score this adds 110 ties; 34 bars became right and 2 wrong [358].
- In a scan, a double sharp (×) that was taken for a natural sign is put right when the × can be seen in the print. In 191 scans with a correct score, 47 of 9,329 bars are better and none is worse; these are the scans the rule was made with [362].
- In a scan, the very lowest notes of the piano (C, B and B flat on five or six short lines under the bass staff) are read at their right place when they can be seen clearly; before, they were mostly read two notes too high. In 191 scans with a correct score, the ones the rule was made with, 22 bars more are right and none is worse; in other scans, 4 bars more and none worse [469].
- In a scan, an 8va line (dashes over the notes that mean "play these an octave higher") now stops where its dashes stop in the print. Before, it often ran on to the end of the row, and every note after the dashes was read an octave too high; the same goes for the line under the notes that means "an octave lower". In 191 scans with a correct score, the ones the rule was made with, 49 bars more are right and 2 fewer; in 67 other scans, 29 more and none fewer (one limit of the rule was corrected after a bar of these 67) [470].
- In a scan, a clef that changes in the middle of a bar, a loudness mark such as *f* and the beginning and end of an 8va line now stand at the moment where they were read. Before, some of them moved to a later or earlier note: in the scans we checked, 671 of 215,157 notes were drawn under the wrong clef, now 5; and of the notes under an 8va line about one in eleven was drawn without it, now 2 of 5,186 [470].
- In a scan, a note that is held while other notes join it is now read as held (tied) more often; before, it was often struck a second time. In 191 scans with a correct score, the ones the rule was made with, 56 bars more are right and 1 fewer; in 67 other scans, 22 more and 4 fewer [475].
- In a scan, two notes of the same pitch under a curve, both with a staccato dot, are read as played twice, no longer as one held note. In the same 191 scans, 21 bars more are right and 1 fewer; in the 67 others, 23 more and 5 fewer [475].
- In a scan, small ornament notes after the last note of a voice stay there. Before, about one small note in ten moved to another voice, often to the other hand at the start of the bar [475].
- When you correct a bar of a scan and give its clef, the clef is written also after a bar in which the clef changes several times; in rare cases it was left out [475].
- Bars get the numbers printed in your copy: a page that starts at bar 105 is numbered from 105, and a short first bar counts as bar 1 or bar 0 as your copy counts it. It works for PDFs, scans and careful readings, when the numbers printed at the line starts agree with each other; otherwise bars are counted from 1 as before. In a file with several movements whose numbers start again, only the first follows the print [323].
- When a PDF opens with a single upbeat note that the reader took for bar 1, that bar is now 0, so the bars after it are no longer numbered one too high [325].
- A score read from a PDF whose top staff is silent has its bar numbers again; before, it had none at all [328].
- Pages with a single line of music, such as songs, chants and solo parts, are read in more cases; before, some were refused because few bar lines showed that the lines do not belong together [334].
- Music without a time signature, such as chant, keeps its printed note lengths, gets no invented time signature, and its correct bars are no longer shaded; a scan of only a few bars gets no invented time signature either [334].
- In a scan of more than one page, no clef or time signature is drawn again in the middle of a line just because a new page begins there; a time signature that the print itself states again, as at a new section, stays [338].
- Music in the middle of a wide, mostly empty page is read at its full size [334].
- A bar that is split over the end of a line counts as one bar, not two, in hymns read from a PDF [323] and in careful readings [331]; in careful readings, so does a bar split at a double bar line where the key changes [400].
- The warning that much of a PDF reading is doubtful comes with the drawn page instead of before it, so that the chat is more likely to go on and draw the page. When a short scan could not be read well enough, the page says so plainly. An answer in words offers to draw the analysis on the score [353, 465].
- When a PDF could not be read because of a fault on our side, "No music could be read from this PDF" is no longer kept as the final answer: the same file sent again is read anew. After a reading that broke off, "still being read" is shown for at most 10 minutes, before 15 [416]. A photo with staff lines but no music on them is answered as not readable; before, the answer was that something went wrong on our side [400].
- When the server is so busy that the reading of a long scan is stopped, it goes on where it was; before, the pages that were left could be missing [492].
- A long scan with much on each page is read to its end as long as page after page is coming; before, the reading was cut off after a fixed time and pages could be missing [496].

### Careful reading and corrections

- A careful reading that stopped goes on when the same person asks for it again, instead of starting at page 1. In Claude this works also when the same file is chosen again in the same browser; in ChatGPT it works for pages already handed in, and for pages still in the same chat's workspace [330].
- In Claude, a finished careful reading is given to you again when you choose the same file in the same browser on a later day; before, the chat asked anew how to read it, and the 15 to 25 minutes of work were done again. Choose the file once more to have it read anew. Nobody else is given your reading [489].
- A bar of a careful reading that was shaded as doubtful is no longer shaded once you have corrected it; before, it stayed shaded on every later page. Bars that were sent along unchanged with the correction stay shaded [489].
- When a long PDF is read carefully a few pages at a time, a correction you made stays with its instrument when more pages are added; before, a correction for the cello could change the violin when a staff was missing from the first pages because it rests there. When the right place cannot be told, you are asked and nothing is changed [433].
- When the next pages of a careful reading change a bar you corrected, for example because its second half stands on the next page, the chat asks you about that correction and makes it anew; before, it tried to repeat the old one, which was refused or could undo newly read notes [472].
- When you correct a note in a careful reading of guitar or tenor music, or under an 8va line, the chat is told how to count the octave; before, the corrected note could end up an octave too high or too low [472].
- When you go on with a careful reading in a new chat, music that the earlier chat read but never drew is drawn too [472].
- When you correct a note, the rest of the bar stays as it is printed: slurs, sung words, beams, triplet brackets, fingerings, small notes and hidden rests. Before, one corrected note rewrote the whole bar, and most of these signs were lost. When you correct the rhythm, only the voice you correct is written anew, and the notes that stay keep their signs. A slur whose first or last note becomes a rest now ends at the nearest note under it [477, 479].
- A correction you ask for goes through more often. Before, it was mostly refused at the first try, because the chat has to write the bar in our own short form and small slips in it were not accepted. The chat can now look at the exact notes of a bar first, sends only the hand or instrument you correct, and is shown the bar as it was, so that it can see when something else changed too. In our own test, with two Claude models standing in for the chat, 20 of 28 first tries were refused; with the change, none of 16 was, and 13 of these 16 ended with exactly the correction asked for. ChatGPT was not tested [481].
- A bar that a scan was read with too few or too many beats can be corrected to the number its time signature asks for; before, a correction had to keep the wrong number. In 17 public scans and PDFs this is so for about 170 of 880 bars [481].
- When you correct a bar, a held (tied) note stays held also when small ornamental notes stand at the end of the bar; and when the notes before bar 1 are made a whole bar for one hand, the other hand stays at its right moment and the bar is no longer shaded. A new time signature can be given for several bars in one line, and the chat no longer says that an accent was left out when it was written [490].
- A wrong note or a wrong rhythm can be corrected in a bar where the clef changes in the middle; before, such a bar was refused. It is still refused when a note of the new rhythm would sound on past the new clef [479].
- In the careful reading of a scan, a key signature that differs from the printed one is noticed and looked at again, also on prints whose flats stand close together; before, such pages could be read a flat short without a warning [337].
- In a careful reading, a page on which a bar has more beats than its time signature allows is sent back once to be read again; if the bar comes back the same, it is shaded and you are told. Before, it was accepted without a word. A bar that is long on purpose, such as a free solo passage, is shaded too [386].
- A careful reading can keep more of what is printed around the notes: trills, pause signs, endings marked "1.2.", words under a tied note, and the exact place of a chord name. Ties that may be missing inside a chord, and a sharp, flat or natural that may be forgotten later in the same bar, are asked about before the reading is accepted [331].
- A correction for one instrument or voice reaches the bar you name. Before, in 23 public test scores with an upbeat or with a bar split by a repeat sign, one part counted its bars differently, in 8 of them for many bars, and another bar was changed [476].
- In a song where the voice and the piano have different time signatures at once, such as 9/8 and 3/4, bars of the voice can be corrected; before, many were refused. The chat is also no longer told that marks were left out of a bar that did not change [476].
- A corrected time signature ends where your score prints a time signature again, even if it is the old one; before, the correction ran on over it [432].
- Some corrections are no longer refused by mistake: one whose first line does not name a key, bars sent back exactly as they were shown, and bars of one part in a score with several parts [391, 400].
- A time signature corrected on bar 1 also holds for the notes before bar 1, and in careful readings and MIDI files the notes are grouped anew for it [326].
- For a score with one part, the bars shown after a correction that did not fit hold their empty staves and closing rests, so the next try is no longer refused for that [326].

### Songs

- In a song with several verses that was saved as MusicXML by Sibelius, each verse stands on its own line under the notes; before, all verses were printed on top of each other and could not be read [406].
- In songs, the words on the first line of music are less crowded; that line is shorter because the names of the parts stand before it, and this is now counted. In 169 test scores, the pairs of words less than 0.6 of a normal space apart fell from 160 to 111; on full lines words can still nearly touch [414].
- In some songs, where a second voice joins the singer's staff for a bar or two, the last word of a bar no longer runs into the first word of the next [406].

### Playback and piano version

- The piano version no longer fails on scores with chord names in the file, or with some unusual tempo and loudness marks: 236 of 794 public scores ended with an error, now none. 10 are refused, and you are told why, and which bar to leave out where one bar is the reason. A score that is already written for piano alone is drawn as it is, and you are told so [370].
- The piano version of a large score keeps its repeats, endings, double bar lines and pause signs, most of its grace notes, the right key and time signatures, and the words of a song when the voice is the highest line for at least half of the time it sings. Before, repeats, endings and double bar lines were left out. The left hand has to reach too far much less often: in about 230 public scores, the moments when it would span more than ten white keys fell from 12,723 to 5,157; in the right hand they rose from 1,322 to 1,675. Some inner notes are let go before their end, and dense orchestral pages are still hard to play [402].
- The piano version is easier to play and closer to your score. A run of quick notes stays in one hand more often. The piano part of a song, and a score that is already set on two staves, are copied as printed, with their voices, dots and accents. Quick swings between two notes keep their short sign, and a sharp, flat or natural is not written twice in a bar. A program compared 2,456 public scores with their piano versions, before and now: runs split between the hands fell from 30,524 to 12,942 (of 264,578), bars of a song's piano part that differ from the print from 6,602 to 209 (of 14,853), missing loudness marks from 16,153 to 3,341 (of 70,748), and signs written twice from 63,622 to 131. Words beside a loudness mark, as in "sempre pp" or "p dolce", are printed too; they were always missing before. The price: where two hands cannot reach all notes, more inner notes are left out, 17,312 of 3.8 million, before 13,642; most of them in string quartets and orchestra scores. The note under a piano version now says so. Some dense bars are still too hard to play as written [438].
- A piano version is no longer refused because of a single bar in most cases. This happened when the score has quick notes in groups of 7, 9, 13 and the like, or two rhythms that do not fit together. Of 17 public scores refused for this reason, 11 now get their piano version, among them string quartets by Debussy, Brahms, Schubert and Beethoven. A few of these bars are crowded. In piano versions, a small 3 that wrongly stood over notes in groups of 7 is left out; such a place then has no number. For a score with only drums you are now told that no piano version can be made; before, it ended with an error [454].
- In a piano version, the lowest note of the music is no longer lost when it is held while other low notes stop: it is struck again as soon as it is the lowest, unless that is for less than a quarter note. A held note that a hand had to let go comes back when a hand is free. Fast repeated notes of the strings keep their sign (short strokes through the stem) where one hand can play them that way: 8,599 of 25,763 such notes in our public test scores, before 1,624; the others are written as held notes, mostly because the same hand also plays the tune or another part. A few bars taken from inside a first or second ending show its bracket [473].
- In a piano version, a mark of the analysis also reaches its note when the piano version writes that key by its other name, such as B for C flat; before, the mark was left out. 138 of 1,876 public scores have places where two instruments write one key in two ways [477].
- A piano version drawn in a view that leaves out some marks, such as the harmony view, is no longer changed by the marks you do not see [477].
- In playback and in the MIDI file, a note that two voices of one instrument share is struck once and held to its later end; before, it was struck twice and often cut off at the earlier end, at 4,503 places in 174 of 939 public scores [383].
- The MIDI file of a piece with several movements, or with "da capo" (go back to the beginning), now plays all of it. Before, it could stop after the first "Fine" or go back into the movement before: in 83 of 2,080 public test scores, mostly string quartets, some bars were never played, 21,041 bars in all; now 2 bars in 2 scores [476]. A repeat or a "da capo" goes back to the beginning of its own movement or trio, also when the file has no sign there: before, about 10,500 bars that nobody would repeat were played again in 63 of 518 public scores with repeats or several movements, almost all of them string quartets [480]. A repeated part keeps its upbeat, and trills and turns sound in every repeat [476].
- In playback and in the MIDI file, the piano pedal is let go where the file ends it, also when that end is not printed, and at each new "Ped.". Before, it could stay down to the end of the piece: of 640 public scores with pedal marks, 42 held it for more than 20 seconds somewhere, now 2 [480].
- In the MIDI file, "D.S." (go back to the sign) goes back to the sign it names, also when a piece has several signs or several "D.S."; before, this went wrong in 2 of 22 public scores with "D.S.". When you play a few bars that begin just where the pedal is let go, they are now heard without the pedal [485].
- A MIDI file of a few bars holds just those bars. Before, it could not be made for 30 of 2,080 public test scores, and for 132 it played other bars too [476].
- In playback and in the MIDI file, a tied note is held, not struck again, also when the tie comes from a small note, from the other hand or from a chord written out note by note: in our public test scores 1,721 such notes were struck again, now 322. When you play a few bars, notes held from the bar before sound too [476].
- In playback, a bar with more beats than its time signature allows, as happens when a PDF is misread, is played to its last note before the next bar begins; before, its end sounded over the next bar, and at the end of a passage its last notes were missing [432].
- A short note no longer sounds long after its place when a grace note stands before a longer note of the same chord, as in bar 25 of Chopin's first Ballade [495].
- The piano player in the chat has its sounds again; for some days it could not load them [497].

### Files you send

- A MusicXML file that leaves out the note types, as files written by small programs often do, is drawn with proper stems, flags and rests; before, every note was a black dot, and notes after a rest were analysed at the wrong beat [327].
- A MusicXML file in which every note of a chord is marked as part of a beam keeps all its notes; before, many were missing from the page and from the analysis, for example 478 of the 599 notes of a Chopin prelude. 12 of 925 public files lost notes this way. Chords that a file writes for both staves are no longer lost either, as at the start of Beethoven's sonata op. 31 no. 2 [355].
- A MusicXML file that changes its unit of time in the middle is analysed with the right note lengths; before, later notes could come out at half their length and chord names in the wrong place [327].
- More files that write something in an unusual way are drawn: time signatures with brackets, as in Berg's string quartet op. 3, numbers in an unusual form [400], a second staff the file never announces [413], and chord names with a damaged part. Such a chord name keeps its sharp or flat, for example "Fm(♯)", and the chat is told that the name is damaged, because it can name another chord than the one meant [420, 441]. We changed one number at a time in five public scores, 410 times in all: 153 of these files could not be drawn before; now 130 of them are, 20 are refused with a plain sentence, and 3 fail as before [400].
- When it is unclear where the first full bar of a MIDI file begins, you are told in more cases; some files whose bars are right get the note too [326].
- In Claude, a MusicXML or MIDI file chosen in the card is found also when the chat first takes it for a PDF; before, the chat could say that no file had been chosen yet [416].
- More damaged files are refused at once, with a plain sentence; none of 2,472 public scores is refused [429].

### The chat

- In ChatGPT and in Claude, the chat is told to end its reply after a page with one suggestion instead of several; in ChatGPT, a later question in the same chat no longer needs the file again [408, 428].
- In Claude, someone who comes back on a later day in the same browser finds the suggestion box under the score open, with the question what should be better, at most once in 30 days and not again after an answer, as in ChatGPT [333].

### Waiting and daily limits

- A long drawing holds other people up far less. Two people can have a score analysed or drawn at the same time; a third waits up to a minute and is then told that the service is busy. In a test, not on our own server, someone who asked to hear 2 bars one second after a 262-bar piece had begun to be drawn waited 17 to 21 seconds before, and now 1 second or less. A drawing that nobody waits for any more is stopped [431].
- A file from which nothing could be read no longer uses up one of the 10 new scores a day (up to 5 tries a day), and from this release on neither does the same file sent again after we improved the reader [334].
- A careful reading that was already counted can be carried on even on a day when the daily limit shared by everyone is reached [433].
- Four messages say what really happened: a photo that takes too long to open is no longer called damaged, a MIDI file with too many tracks is no longer told only about notes and bars, a card that has to wait no longer says that another score is being read, and for an IMSLP link you are told that you can simply send the PDF you downloaded [487].
- While the pages of a careful reading are compared with the print, other people's scores can be drawn; before, two such readings at the same time could make everybody else wait or be told that the service is busy [489].
- A MIDI file or a blank worksheet no longer waits until somebody else's download is made [489].
- When the service is busy, the card says just that; before, it could say that another score was being read when none was [489].
- A reached daily limit says in how many hours it resets, and a picture that failed because its lines could not be told apart no longer gets advice about light [334].
- When reading a PDF fails on our side, your next PDF is read at once; before, it could have to wait for up to ten minutes. A PDF that waits for an earlier one now says that it has not started yet and when to ask again [472].

## 2026-12-23: server 00081-w6x

- A score in which one part has fewer bars than the others, as can happen when a large scan is read, is drawn; the missing bars are filled with rests. Before, some such scores ended with "Something went wrong on our side" [394].
- A score that stops the drawing is answered with what to try, exporting it again or another copy of it; before, the answer was "Something went wrong on our side". Some damaged files are refused at once [403].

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
