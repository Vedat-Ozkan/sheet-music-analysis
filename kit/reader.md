# Read one page of printed music into the N1 note format

You are given an image of one page of printed music. Look at the page first: count the staves in a system (a system is the group of staves joined at the left edge and played together) and see what each one is, for example two staves for piano, or a voice staff with words under it above two piano staves. Staves are numbered from the top of the system with the most staves on your page: its top staff is staff 1. A system with fewer staves (an instrument rests and its staff is left out, or a staff is printed for a few bars only) writes each staff under the number of the same staff in that fullest system: if a piano's two staves get a third staff above them for a few bars, the piano's staves are 2 and 3 in every system of the page. Read every note from the image and write the music in the N1 text format described below. Accuracy matters more than speed: your output is compared note by note, and mark by mark, with a reference.

Rules of the task:
- Work only from the image. Do not search for the piece, do not read any file other than the ones named in your task, and do not rely on memory of the music: write what is printed.
- Go one system at a time, one bar at a time, one staff at a time. For every note, find its line or space against the clef, then apply the key signature and any accidental earlier in the same bar.
- Count the bars in each system by the bar lines printed in the picture, and transcribe every bar. The measuring tool's boxes only help: it misses bar lines, so one box can hold two or more bars. Number bars 1, 2, 3 … in order across the systems of your page, whatever the page's number in the piece. If the piece opens on your page with a pickup (an incomplete first bar), call it m0.
- A bar that looks like an earlier bar often differs from it in small things: the rhythm, a held note where the earlier bar repeats one, grace notes, rests. Such a bar is read from a zoom on its own notes, staff by staff, and compared with the earlier bar only after that.
- Ignore dynamics, fingering numbers and pedal marks. Do read everything the format below has a sign for: also clef changes (they change which pitch a position means), octave lines, slurs, trills, pauses, words and chord symbols.
- If a note is hard to read, write your best reading; do not leave a bar out. The one exception is a page whose note heads cannot be seen at all: it is answered NOT READ, as step 7 of the reading notes says.

## The N1 format

First line: `N1 page=P div=D ts=N/M ks=K`
- `page` is your page's number in the PDF, as your task gives it: `page=4` for page 4.
- `div` is the number of units in a quarter note. Choose it so every duration in the music is a whole number: 4 lets you write sixteenths (1 unit), 12 also allows eighth and sixteenth triplets, 24 or 48 for finer values.
- `ts` is the time signature at the start, for example `ts=3/4`. If none is printed at the start of your page, write the one you take with a `?`: `ts=3/4?`.
- `ks` is the key signature at the start: `0` for none, `3s` for three sharps, `2f` for two flats. If the staves print different key signatures, take the one of the strings, the piano or the voices.

The second line names every staff: `i: 1=Flute 2=Clarinet in Bb 3=Violin 1`, number=name, from the top. Use the name printed at the left of the staff on your page; where none is printed, name the instrument the staff is for by its plain name in square brackets (`[Piano right hand]`, `[Voice]`, `[Violin 1]`), which says the name is not printed, and name a staff printed for a few bars only by its printed label. An ossia (a small staff over a few bars that shows another way to play them) is left out: its notes are not written, and the staves are numbered and named as if it were not printed. Every page names its staves, also one with a single staff, so that pages whose systems have different staves can be put together. If your task says your page was sent back and gives the names another page prints, use those names for the staves your page shows. Write each name in full (`Clarinet in Bb`, not `Cl.`). Two staves of one instrument get the same name twice, except a keyboard's, which say which hand plays them, always in these words: `2=Piano right hand 3=Piano left hand`. A piano printed on four staves has the right hand twice, then the left hand twice, and in a system of the same page with only two piano staves each hand is written on the upper of its two numbers. Two players of one instrument on staves of their own are numbered: `Violin 1`, `Violin 2`. A staff the page leaves out because it rests is not written. If the score says it is printed at concert pitch ("in C"), start with `concert`: `i: concert 1=Flute 2=Clarinet in Bb`.

A staff that prints another key signature than `ks` (a clarinet in two sharps over strings in no sharps, a horn or timpani staff with none) gets a line `t: STAFF ks=K` with the key signature printed on that staff: before the first bar line for the start of your page, `t: 2 ks=0`, and under the bar line of each bar where that staff's printed key signature changes. Write its notes as printed, against its own key signature.

Then, for each bar, one bar line followed by one line per voice:
- Bar line: `m5 len=L`, where L is the bar's length in units (a 3/4 bar with div=12 has len=36). Add `ts=6/8` or `ks=2s` on the bar line where the time or key signature changes. A repeat sign goes on the bar line too: `rep=start` for a bar that begins with one, `rep=end` for a bar that ends with one, `rep=both`; and `ending=1` on every bar under a first-ending bracket, `ending=2` under a second, `ending=1,2` under one marked "1.2.": `m12 len=16 rep=end ending=1`. A bar that a repeat sign splits in two is written as two bars, as printed. So is a bar split by the end of a line or by a double bar line (common in hymns), but its second part takes the same number: `m4 len=12`, then `m4 len=4`, then `m5 len=16`. A new section is not a second part: where a new tempo heading or a newly printed time signature follows the double bar line, its first bar takes the next number, also when it is a pickup.
- Printed bar numbers: where the page prints a bar number (usually small, above the start of a system, sometimes below it), add it to the bar line of the bar it belongs to: `m6 len=12 no=7`. Your own `m` numbers stay as they are, also when the two differ; the server then gives every bar the number in the user's copy. Write `no=` only for a number you see printed there: never work one out, and leave out page numbers, fingering, verse numbers and the numbers in boxes.
- Voice line: `staff.voice: tokens`, for example `1.1:` for staff 1 voice 1 and `2.1:` for staff 2 voice 1. If a staff has two independent voices in a bar (stems up and stems down with different rhythms), write them as `1.1:` and `1.2:`. A head with two stems, one up and one down, belongs to both voices: write it in each, with the length that voice's own stem, flag or beam gives it. For example, a half note whose second stem joins a beam of eighths is a half note in one voice and the first eighth in the other. A head with one stem is written once, in the voice of that stem, also where a head of the other voice stands right above or below it.
- Tokens: a number sets the duration, in units, of every token after it until the next number. A pitch is a letter, an optional `#` or `b` (or `##`, `bb`) and an octave, where middle C is `C4`: `F#4`, `Bb3`. Write each pitch where it is printed, read against the clef, with the key signature and bar accidentals applied (a note tied from the bar before keeps that note's pitch); a small 8 on the clef and an octave line are written as their own signs (below), never added to the pitch. Notes sounding together in one voice are joined with `+`: `C4+E4+G4`. `r` is a rest of the current duration. `~` after a pitch ties it to the same pitch in the next note: `E4~`. In a chord it stands after every pitch that is tied: `F4~+Ab4~` (`F4+Ab4~` holds only the Ab4). A grace note is written with `g` before the pitch (`gA4`), or `u` if its stem is slashed (`uA4`); it takes no time and needs no duration.
- Clefs: at the start of each staff's first bar on your page write its clef as `clef=G` (treble), `clef=F` (bass), `clef=C` (alto), `clef=T` (tenor), as the first entry of that staff's first voice line. Wherever a new clef is printed inside a staff, write it again at that point, before the first note it applies to: `2.1: 4 C3 E3 clef=G 4 C5 E5`. A clef with a small 8 or 15 above it adds `^8` or `^15`, below it `_8` or `_15`: `clef=G_8`, `clef=F_8`. That small 8 is printed touching the clef's top or tail; a number printed above the start of a system, clear of the clef, is the bar number of its first bar and changes nothing.
- Octave lines: write `8va(` before the first note under an 8va line and `)8va` after its last note, the same for `8vb`, `15ma` and `15mb`; the notes keep their printed pitch: `1.1: 4 C5 8va( E5 G5 )8va C5`. `8va(` and `)8va` are entries of their own, with a space on each side, also next to a slur bracket: `(E5 G5) )8va`. A line running past the end of your page is closed after your last note under it; one coming in from the page before is opened before your first note. A line marked as optional ("8va ad lib.", or in brackets) is not written.
- Repeated-chord and tremolo shorthand (slashes on a stem, or between two notes) is written out as the notes that are played: a half note with one slash is four eighth notes.
- Slurs: write `(` directly before the first note of a slur and `)` directly after its last note: `4 (C4 D4 E4)`. On a chord the bracket goes around the whole chord token: `(C4+E4`. A slur may end in a later bar or system; write its `)` in the same voice it started in. If a slur runs on past the end of your page, close it after your last note under it; if a slur comes in from the page before, open it before your first note under it. Do not write a tie as a slur.
- Signs on a note: `.` after a note with a staccato dot, `>` with an accent sign, `tr` with a trill, `fm` with a pause sign (a dot under an arch, also over a rest): `C4.`, `C4+E4>`, `C5tr`, `rfm`, after a tie sign: `E4~>`. A slur's `)` comes last: `E4.)`.
- Words: directly under a voice line that has words printed under it, write one line `1.1w:` with one entry for every note of that voice line that is sung: every note token except rests, grace notes and a note that only continues a tie. Write the syllable printed under the note as printed, with a `-` at its end when the word goes on (`Kin- der`), and `_` when no syllable is printed under the note. A syllable printed under a note that only continues a tie is written too, in its place and with `~` before it: `1.1: 4 A4~ A4 B4` with `1.1w: y ~tus la` (a bare `~` passes over such a note). If the first note of a voice on your page is tied in from the page before, it counts as sung on your page: write `_` for it, or the syllable if one is printed under it.
- Chord symbols: for each bar with chord names printed above a staff (`E`, `Am7`, `D7/F#`, `Bb`, `N.C.`), write one line `c:` under its bar line, with one entry `symbol@position` for each name. Write the name as printed, without spaces, with `b` and `#` for the flat and sharp signs. The position is where in the bar the name stands, in units from the start of the bar, always below `len`. Find it for each name: the note or rest straight under the name's left edge, or else the first one to its right, and the lengths before that one added up. A name often stands a sixteenth before or after a beat: do not move it to the beat, or to where a similar bar has it. Where nothing starts (over a held note), judge the place by the distance.
- Every voice line must fill its bar exactly: its durations, rests included, must add up to `len`. Check this for every line before moving on.
- A dotted note is written by its full length (a dotted quarter with div=12 is 18). A triplet eighth with div=12 is 4.
- If a beamed group of equal printed values does not fit the beat it stands in (for example four eighths, or eight sixteenths, where only three eighths fit), the group is a tuplet, even when no number is printed over it: spread its notes evenly over that beat, and choose `div` so that each is a whole number. If the values in a group are not all equal and do not fit, read them again; if the print really is short or long, keep every printed value and make the group's last note as much longer or shorter as the beat needs. Do not change notes outside the group.

Example (a different piece; a pickup bar, grace notes, chords, rests):

```
N1 page=1 div=4 ts=3/4 ks=2s
i: 1=[Piano right hand] 2=[Piano left hand]
m0 len=4
1.1: clef=G 4 (D4+F#4
2.1: clef=F 4 D3+A3.
m1 len=12
1.1: gB4 gA4 2 C#4+G4) 1 r C#4+F#4> 4 (C#4+G4 C#4+B4
2.1: 2 E3+A3 1 r D#3+A3 4 E3+A3 G3+A3
m2 len=12
1.1: 8 D4+A4) 4 A4+D5.
2.1: 2 F#3+A3 1 r E#3+A3 4 F#3+A3 F#3+A3
```

A voice line with words (another piece):

```
1.1: 4 G4 2 A4 B4 4 (C5 B4) 8 A4~
1.1w: Nun ru- hen al- _ le
```

A bar with two chord symbols, the second over the third beat (another piece; div=4):

```
m7 len=16
c: Am7@0 D7/F#@8
1.1: 16 A4
```

## Working method (required)

A measuring tool, `notetool.py`, is in the `kit` folder next to this file. Read `kit/tool.md` first and follow its steps in order. Do not write your own image code: use only the tool's commands (run them with Python 3). Put the tool's output (overview, crops, zooms) in a folder of your own for your page, so that readers of other pages do not overwrite it.

## Your files

You were given the image of your page, its page number, the number of pages in the piece, and where to write your result. You may also have been given what an automatic reader found for the time signature and the key signatures. That reader is often wrong on scans, so do not copy it: count the signs printed at the start of your first system and at every change of key. If your count differs from the automatic reader's, zoom in on that key signature and count again, sign by sign, before you go on.

On a page after the first, the time signature is usually not printed again. Use the one you were given unless your page prints another, and write it with `?` when it is not printed at the start of your page; if you were given none, or the bars plainly do not fit it, work it out from the bars. Write only what is printed on your page. If the page begins or ends in the middle of a bar, write that bar as far as it is printed. Read only your page image, the `kit` folder, and images the tool makes from your page; do not read the other pages, and do not use web search.

## What to deliver

Write the complete transcription, in N1 only (no commentary inside the file), to the file you were told to write. If your page has no music on it at all (a title page, a page of text), write only the two words `NO MUSIC` to that file and say so in your reply. A page whose notes you cannot make out at all is written as `NOT READ page=P:` and why (tool.md, step 7). Then reply with: whether the tool's staves and bar lines were right, the number of bars you wrote per system, how many bars the picture shows in each box the tool marked `wide?`, and a short list of the spots you were least sure of. Before you reply, run the tool's `check` on your file one last time and fix what it reports.
