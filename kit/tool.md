# Reading notes with notetool.py

The tool measures; you look and write. Do not write your own image code. Follow the steps in order, one image at a time.

## 1. Layout

    python3 kit/notetool.py layout IMAGE overview.png

View `overview.png`. It is a map of the page, too small to read notes from: every note is read from the crops and close-ups. Staves are traced in blue and named SYSTEM.STAFF (`2.1` is the top staff of system 2). In the note list the same two numbers mean STAFF.VOICE, with staves numbered by the page's fullest system: in a page whose systems all have the same staves, the third staff from the top is `3.1` in every system; in a system with fewer staves, write each staff under the number it has in the fullest system, whatever the tool calls it. The bar lines the tool found are red, and each box between them has a red number.

- Check that every staff is traced and that every printed bar line is red. The tool misses bar lines and can take a stem for one, so a box is not always one bar: it can hold two or more. Count the bars of each system in the picture, by the printed bar lines, and write every one of them, each with its own notes. Remember which box holds more than one.
- A box marked `wide?` (the printed list says so too) is much wider than most bars on the page. Look in the picture for bar lines inside it. A single bar can be long: count more than one only where you see a bar line.
- The tool numbers bars from 1 in every system, and its bar 1 starts at the left edge (clef and key signature included). Your own bar numbers run on across systems and images; a pickup is m0.
- If the tool found no staves, or its staves or bar lines are plainly wrong, read on in step 7 before you go further.
- Write down for each system: the clef of each staff, the key signature (count the sharps or flats), the time signature, and any clef that changes inside a staff, with the x where the new clef is printed.

## 2. Labels

    python3 kit/notetool.py label IMAGE crops --clefs G,F --key 2# --change 2.2@1450=G,3.2@900=F

`--clefs` names the clef of each staff of a system from top to bottom: `G` treble, `F` bass, `C` alto, `T` tenor. If the page's systems have different numbers of staves, give one list for each number, separated by semicolons: `G,F;G,G,F` (each system takes the list with as many clefs as it has staves). For a clef with a small 8 or 15, give the plain clef: the labels name the printed line or space, and the 8 goes into the note list as its own sign (`clef=G_8`). `--change SYSTEM.STAFF@X=CLEF` switches a staff to another clef from that x on. A change stays in force in the following systems until the next change, as in print. The first printed line of each system shows the clefs used: compare them with the clef printed at the start of that system.

`--key` gives the key signature you counted at the start of the page, as the number of sharps or flats: `--key 2#`, `--key 3b`, `--key 0`. Where the key signature changes, add `SYSTEM@X=KEY` with the x where the new one is printed: `--key 4#,2@672=5b`. The labels then carry the key signature: with two sharps, `F#4`. A staff that prints a key signature of its own (a clarinet, a horn) gets the same labels: on that staff, take only the letter and octave from a label, then apply that staff's own key signature. The first printed line of each system shows the key signature used: compare it with the one printed at the start of that system.

The tool writes enlarged crops (`crops/s1_1.png`, …) and prints, for each bar and staff, the filled note heads from left to right, for example `x1242 D4+D5 | x1356 E4?(touching)+E5`. Heads joined by `+` are at the same x (a chord, or two voices). `x` is the position in the original image. On the crops, faint blue lines mark the ledger positions.

View every crop. Read one bar at a time, one staff at a time, comparing the printed list with the crop.

If the tool prints `system N: SKIPPED`, it made no crops for that system: it traced a number of staves no clef list has (add one if the count is right), or its staves cross in the tracing. Read that system from zooms: take the rows of its staves from the `staff N.M: rows` lines the layout printed, and give `zoom` the clef of the staff you are reading.

## 3. What to trust

- A blue label is a measured line or space. Take its letter and octave as they are.
- A label is the line or space with the key signature from `--key`. You add the accidentals printed in the bar yourself: a natural before a note takes the key signature off (`F#4` becomes `F4`).
- A blue label outside the staff was counted against the printed ledger lines and is as good as one inside.

## 4. What never to trust

- Red labels (`?` in the list). `off`: the head is not centred on a line or space. `ledger`: the ledger lines could not be counted. `touching`: heads touch, as in stacked chords and seconds; such heads can also be mislabelled, doubled or missing. Zoom on every one.
- Heads without a label. The tool does not label hollow heads (half and whole notes), grace notes, and now and then a filled head. Read them in a zoom. The first grace note of a group may be a chord.
- Labels on things that are not notes: clefs, key and time signatures, text. Ignore them.
- Accidentals, dots, ties, slurs, staccato dots, accents, trills, pauses, words, chord symbols, rests, beams, flags, the triplet 3, clef changes: the tool sees none of these. Read them by eye, and zoom when a sign is small or crowded.
- A note printed between the staves is listed under the nearer staff, in that staff's clef.

## 5. Zoom

    python3 kit/notetool.py zoom IMAGE X0 X1 Y0 Y1 zoom.png --clef F

A wide area comes as several close-ups, from the left; the tool prints each one's name and x range. The four numbers are original image pixels: read them from the rulers on the crop (`x…` along the top, `y…` down the left). Keep the box small: one chord or a few notes, with the nearest staff lines inside. At the right edge the close-up names every staff line (green) and every ledger position (red, with a thin blue guide line across) of the nearest staff, in the clef you gave.

Rules that settle doubtful heads:

- Inside the staff, follow the printed line to its name: a head with a staff line through its middle is on that line; a head between two lines is in the space.
- Outside the staff, count the printed ledger lines, not the guides (printed ledger lines are often spaced a little wider). A head with a ledger line through its middle is on that line. A head sitting on top of its last ledger line (above the staff), or hanging under it (below the staff), is in the space beyond.
- Two heads on the same side of the stem that touch are a third apart. In a second, the lower head is left of the stem and the upper head is right of it.
- A hollow head is read like a filled one: find the line through its middle or the two lines that enclose it.
- If a whole stretch of labels makes no sense for the staff, look for a small clef printed inside the staff and run `label` again with `--change`.

## 6. Write and check

- Pitch: label (key signature included), then any accidental printed before the note or earlier in the same bar on the same line or space (it lasts to the bar line and only in that octave). A natural sign cancels the key signature. A note tied from the bar before keeps that note's pitch, accidental included, though none is printed again.
- Rhythm: read it from the crop (stems, flags, beams, dots, rests). With div=12: quarter 12, eighth 6, sixteenth 3, dotted quarter 18, triplet eighth 4. Each voice line must add up to the bar's `len`.
- A tie joins two heads of the same pitch and is written `~`. An arc between different pitches is a slur: `(` before its first note and `)` after its last.

After every system:

    python3 kit/notetool.py check YOUR_FILE

The check uses the same rules as the server that builds the score from your file. Each error says where it is and what to fix; fix every one.

- `adds up to`: the voice does not fill its bar. Read the rhythm again. Never change `len` to make it fit.
- `NOTE len=…`: allowed only for a pickup bar, the two parts of a bar that a repeat sign, a double bar line or the end of a line splits, a bar that the page turn splits (at the end or the start of your page), and the last bar and the pickup where one section ends and another begins. A longer bar is right only where the print leaves the beat, as in a cadenza in small notes; elsewhere a bar line was missed or a run of notes is a tuplet.
- `departs from the key signature`: point to the printed accidental for each one (on the note or earlier in the bar). A note tied from the note before is not listed: it keeps that note's pitch. Each staff is compared with its own key signature, the one its latest `t:` line gives or else `ks=`. If there is no accidental, the pitch is wrong, or the staff prints another key signature and needs its `t:` line (reader.md).
- `entries for … sung notes`: the words line does not have one entry for each sung note of its voice. Count again.
- `cannot be written as one note`: no single printed note has that length. Read the note value again; a note held across a beat is written as tied notes.

## 7. When the tool cannot trace your page

If the tool finds no staves on your page, or its tracing is plainly wrong for a system (a printed staff not traced, a staff traced where none is printed, most bar lines missing), read that system without the tool's tracing:

    python3 kit/notetool.py plain IMAGE page.png

shows the whole page as printed, with rulers (a tall page comes in parts, from the top down: look at every one), and

    python3 kit/notetool.py plain IMAGE plain.png --area X0 X1 Y0 Y1

an enlarged close-up of one area, with its X and Y read from the rulers. Make each area about a third of the system wide and as high as the system. Look again at a smaller area for a sign you can name as doubtful, or where the wider close-up is too unclear to read. Nothing is named in these pictures: find each note's line or space against the printed staff lines and the clef yourself, one bar at a time, and run `check` as usual. First count the systems on the whole page, in every part of its picture, and write that number down; then read them all, from the top down. Your note list ends with the last bar of the last system: a page handed in with systems left out loses that music without anyone being told.

`NOT READ` is only for a page whose note heads cannot be seen at all, even in a plain close-up of a single bar. A grey, soft or small picture is not a reason, and neither is a tracing the tool got wrong: if a close-up of one bar shows the staff lines and the note heads, read the page bar by bar from such close-ups, however many it takes. Never guess, and never fill bars with made-up notes. Only if close-ups of single bars in three different systems show no note you can place, write only `NOT READ page=P:` and a few words on why, for example `NOT READ page=3: too blurred to make out the note heads`. The user is then told that this page is not in the reading.

