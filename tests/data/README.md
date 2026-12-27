# Test data

`local/` is not in git. It holds real scores whose licence does not allow us to pass them on, or for which we found none, in folders with the same names as here. The tests read them from there; without the folder they are skipped and say so. A checkout borrows the folder from the main checkout (`tests/conftest.py`).

`analyses/mozart-k282-2-bars-48-72-free-model-wrong-key.json`: what ChatGPT's free model wrote in our own evaluation for bars 48 to 72 of Mozart, Sonata K. 282, second movement: everything in B flat, though the music is in E flat from bar 52. The score is `local/analyses/mozart-k282-2.mxl`, from the DCML collection (non-commercial licence), its chord labels taken out.

Files named `written-by-us-...` are bars we wrote to hold one habit of a real file that we may not pass on. They are no work of anyone.

`crushed/boulanger-les-lilas-bars-29-42.musicxml`: Lili Boulanger, "Les lilas qui avaient fleuri" (Clairières dans le ciel, no. 9), OpenScore Lieder Corpus, CC0. Bars 29 to 42; pressed onto one line, chords with neighbouring notes stand in each other although the space from chord to chord is wider than a note.

`movements/haydn-op20-4-end-of-the-variations-minuet-and-start-of-the-finale-openscore.mxl`: Joseph Haydn, String Quartet op. 20 no. 4, OpenScore String Quartets, CC0. The last three bars of the second movement, the minuet with its trio and "da capo", and the first four bars of the finale; notes unchanged.

`movements/haydn-op1-1-openscore.mxl`: Joseph Haydn, String Quartet op. 1 no. 1, OpenScore String Quartets, CC0. The whole piece: five movements, two of them minuets with trio and "da capo"; the second half of a movement begins without a start sign, and the first movement ends with a repeat sign.

`movements/mozart-k465-minuet-trio-and-start-of-the-finale-openscore.mxl`: Wolfgang Amadeus Mozart, String Quartet K. 465, OpenScore String Quartets, CC0. The third movement and the first bars of the finale, notes unchanged; "Menuetto D.C." stands there without a "Fine".

`movements/busoni-op26-third-movement-and-start-of-the-finale-openscore.mxl`: Ferruccio Busoni, String Quartet no. 2 op. 26, OpenScore String Quartets, CC0. The third movement and the first bars of the finale, notes unchanged; two different signs to go back to, and a "D.S." that names the first.

`movements/thys-petit-negre-openscore.mxl`: Pauline Thys, "Petit nègre", OpenScore Lieder Corpus, CC0. The whole song; the "D.S." after each verse names a sign that stands before earlier jumps.

`verovio-crashes/chaminade-l-absente-bar-46.musicxml`: Cécile Chaminade, "L'absente", OpenScore Lieder Corpus, CC0. Bar 46 alone; the engraver stops on it.

`local/heads/schulhoff-strait-*` is cut from a print of 1931, which is free in the United States from 1 January 2027. It may come back into git after that day.

## Scans and readings of scans

The music is in the public domain. "Not recorded" means that no note of ours says which print or whose scan it was. The IMSLP numbers are those of the file the piece was cut from; where the source is known only for the piece and not for the cut, it says "for the piece".

| Files | Print | Scan |
|---|---|---|
| `mozart-k545-1-scan.pdf` | Peters | Internet Archive 31761034110379 |
| `mozart-sonatas-peters-title-pages-scan.pdf` | Peters | Internet Archive, University of Toronto |
| `chopin-op67-joseffy-*.pdf`, `chopin-op67-small-page-scan.pdf`, `chopin-op67-one-staff.png`, `homr/chopin-op67-joseffy-p1.musicxml`, `careful/picture/27nov-medium.n1`, `28nov-instant.n1`, `28nov-medium.n1` | edited by Joseffy, 1915 | not recorded |
| `olimpic-6377942-p7-s2-scan-crashed-divisions.pdf` | not recorded | OLiMPiC 1.0, CC BY-SA |
| `careful/dvorak-silhouette-1-*.n1`, `homr/dvorak-op8-1-p1.musicxml` | 1955 | IMSLP59514 |
| `homr/medtner-op26-*`, `heads/medtner-op26-4-*` | not recorded | IMSLP07077 |
| `homr/medtner-op34-1-p3.*` | Muzgiz | IMSLP08811, for the piece |
| `homr/medtner-op35-1-p1.*` | Muzgiz | IMSLP08879, for the piece |
| `homr/medtner-op35-3-p4.musicxml`, `octave_lines/medtner-op35-4-*` | Muzgiz | IMSLP08879, for the piece |
| `octave_lines/bartok-op6-5-*` | not recorded | the scan kept with the DCML Bagatelles, for the piece |
| `homr/mendelssohn-op44-3-*` | Breitkopf & Härtel, 1874 to 1882 | IMSLP10975, for the piece |
| `homr/ravel-jeux-deau-p4-left-edge-cut.pdf` | Demets | IMSLP03175, for the piece |
| `careful/bach-bwv892-prelude-opening.n1` | the old complete edition, 19th century | not recorded |
| `mozart-k545-1-simulated-scan-reading.musicxml` | none: engraved by us and made to look scanned | |
| `homr/bach-bwv269-*`, `homr/corelli-*`, `homr/mozart-k545-1-reading-clef-change.musicxml`, `verovio-crashes/mozart-k545-1-homr-reading-clef-change.musicxml`, `parry-who-can-dwell-false-movement-scan.pdf`, `careful/mozart-k458-*`, `careful/schubert-kraehe-voice-opening.n1` | not recorded | not recorded |
