PDF warning regression fixtures are unchanged final production readings and one
correct score from the local OMR benchmarks. No recognition is rerun in these tests.

- `schubert_die_stadt_audiveris.musicxml`: `bench/cache/runs/results-final--schubert-die-stadt--ms.musicxml`.
  Source: https://github.com/OpenScore/Lieder/tree/main/scores/Schubert,_Franz/Schwanengesang,_D.957/11_Die_Stadt/
  Licence: CC0 1.0 (OpenScore)
  SHA256: `c37fd27d053bc9c2f6e0071db2770bfa344ee591b55446ce28ccd131ba5de447`.
- `schubert_die_stadt.mxl`: `bench/truth/schubert-die-stadt.mxl`.
  Source: https://github.com/OpenScore/Lieder/tree/main/scores/Schubert,_Franz/Schwanengesang,_D.957/11_Die_Stadt/
  Licence: CC0 1.0 (OpenScore)
  SHA256: `fe0330f5f21461402df45d8b2de6fd1fa1e6470d8705e4b200eb4c7d22e161cb`.
- `haydn_she_never_told_audiveris.musicxml`: `bench/cache/runs/results-final--haydn-canzonet-she-never-told--ms.musicxml`.
  Source: https://github.com/OpenScore/Lieder/tree/main/scores/Haydn,_Joseph/10_Canzonets/09_She_never_told_her_love,_Hob.XXVIa34/
  Licence: CC0 1.0 (OpenScore)
  SHA256: `b69d67a453fa7f42a4439c74903a8e6002c9440c851c9d07cf43786557250a6d`.
- `lang_auf_der_reise_audiveris.musicxml`: `bench-heldout3/cache/runs/results-final--h3-lang-auf-der-reise--ms.musicxml`.
  Source: https://github.com/OpenScore/Lieder/tree/main/scores/Lang,_Josephine/_/Auf_der_Reise,_Op.22/
  Licence: CC0 1.0 (OpenScore)
  SHA256: `d2f0933220365715b4c7c098c6036486cda5f31d9822ba803250ce91fc18900d`.

Fix round 2 fixtures:

- `haydn_she_never_told.pdf`: unchanged `bench/pdfs/haydn-canzonet-she-never-told--ms.pdf`, same OpenScore source/licence as the Haydn reading above. SHA256: `1f5ae7c5a9ab152179dde319b75507e31b2a3ea36988b6e02e7d1abc4e00036c`.
- `haydn_she_never_told_variant0.mxl`: unchanged `bench/cache/raw/8a4f7a667f301327e52dad69632f4575.mxl`, Audiveris settings variant 0; no skipped pages. Same Haydn source/licence. SHA256: `95e68d319ed19fdb889c0cce0fd0de59606c0978b91c7dfa0151ce591a678b47`.
- `haydn_she_never_told_variant1.mxl`: unchanged `bench/cache/raw/4c7eb9d6699b21f958645b3020c8d137.mxl`, Audiveris settings variant 1; no skipped pages. Same Haydn source/licence. SHA256: `2e6670272e322b9098cf3ce058c9ff001b7dae58913ce88dac4911874dcbba56`.
- `haydn_she_never_told_variant2.mxl`: unchanged `bench/cache/raw/cb8fdad041ea4102bb0ce37588d41006.mxl`, Audiveris settings variant 2; no skipped pages. Same Haydn source/licence. SHA256: `18536e97502d7d8fe0003e0221c1cf55574ce00adb9a2f79bbaa3e58dcc4ada8`.
- `fractional_durations.musicxml`: reviewer reproduction, two voices of four eighth notes in 2/4, divisions=1 and duration=0.5; backup=2. Constructed valid MusicXML, not an OMR output. SHA256: `9b042f405674518caf32e749e26aa8d688abb37a94dde06bb9a99cd77ac7965c`.

Clef-regression chooser fixtures (2026-10-13):

Source: OpenScore Lieder, Kinkel, *Trennung*, Op. 8 No. 5; CC0 1.0. The PDF is the unchanged synthetic scan `bench/pdfs/kinkel-op8-5-trennung--scan.pdf`. The three unchanged raw exports are Audiveris sma.2 settings 0/1/2, with no skipped pages, cache signature `f848f6c52d87abb0`. They replay the actual external reader outputs through `read_pdf`, without mocking its internals.

- `kinkel_trennung_scan.pdf`: SHA256 `416690314bc56dca141a842196fb99a143291075952abfd6542bc5833d3dee08`.
- `kinkel_trennung_variant0.mxl`: SHA256 `12dfd29d76cec336f6b4776ebe205e5f074a9f7209ef1f3923ddcd73afc3b4c5`. Raw cache `c2e2cf60d8dfde0a7efb6dcd1fe863fa.mxl`.
- `kinkel_trennung_variant1.mxl`: SHA256 `54106e8de5e6c1113aff0a3a48b7ac605f4ef16a65f27bf5909c92b9bf7bb831`. Raw cache `2a5ed050d9cfe3a0be5972d04449c5c9.mxl`.
- `kinkel_trennung_variant2.mxl`: SHA256 `6f97d0426556bfb4487120b32bb0f567b97438fced029e1676bbad7454a666bb`. Raw cache `a8ea5e4e834df1abdb19464213a91261.mxl`.

Uneven-parts fixture (2026-11-22):

- `faisst_lied_der_nacht_audiveris.musicxml.gz`: gzip of the unchanged `bench/cache/runs/results-final--faisst-op18-2-lied-der-nacht--vr.musicxml` (read from the Verovio-engraved benchmark PDF `bench/pdfs/faisst-op18-2-lied-der-nacht--vr.pdf`). The reader split its first system into three extra one-staff parts, so its parts hold different bars.
  Source: https://github.com/OpenScore/Lieder/tree/main/scores/Faisst,_Clara_Mathilda/4_Lieder,_Op.18/2_Lied_der_Nacht/
  Licence: CC0 1.0 (OpenScore)
  SHA256 (uncompressed): `b35b61a5bd94d9a1207a4ad88768eb66cafa0b342f82d9fc615f54b1b651ab43`.
- `clara_schumann_polonaise_3_scan_reading.musicxml.gz` (NOT in this repo: kept in the git-ignored `tests/data/users`, because the licence of the encoding it was read from is not verified; its test is skipped where the file is absent): gzip of the unchanged `bench/cache/runs/results-final--clara-schumann-polonaise-3--scan.musicxml` (read from the synthetic scan of the MuseScore engraving). Bar 45 ends with a whole-bar rest written after the bar's notes.
  Source: https://github.com/cuthbertLab/music21/tree/master/music21/corpus/schumann_clara/polonaise_op1n3.mxl
  Licence: work public domain; encoding from the music21 corpus, whose per-file licences are not uniform (not individually verified).
  SHA256 (uncompressed): `4b34ed2c07b3e6c6ead0f2e33c9d7c9010f5609b181aa1d839ef79be5c8739b3`.
- `whole_bar_rest_after_notes.musicxml`: the shape of that bar 45 in a file of its own, so CI checks the rule: one piano part on two staves in 3/4, bar 1 with three quarters above and a half and a quarter below, then a whole-bar rest (no voice, not printed) of 4 quarters written after the notes; bar 2 plain. Constructed valid MusicXML, not an OMR output. SHA256: `607ae441992ebccf421eecc1621c3421c06d4a21dafe4f81ccfaad047a87f9b9`.

Missed-pickup fixture (2026-12-15):

- `chopin_prelude_4_schirmer_scan_reading.musicxml.gz`: gzip of the unchanged stored reading `speed/cache/runs/marks1/bench--chopin-prelude-4--real-scan-schirmer.musicxml`, read from a real scan of Chopin's Prelude Op. 28 No. 4 (G. Schirmer, 1915, public domain in the US). The reader left the pickup unmarked, gave its hands 2.5 and 1 beats, and lost the last bar.
