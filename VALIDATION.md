# Validation — 1.0.2

Nine automated tests passed on synthetic WAVs in Python 3.12 / Linux (SciPy WAV fallback; SoundFile was not installed in the development environment).

- Complete 128-note mapping and 119 assigned matching rules, nine retained spares.
- Known-frequency, duration, leading silence and signal metrics.
- Recursive scan, unreadable WAV handling, silence, near-full-scale flags, exact-file and decoded-PCM duplicates, licence evidence scoping, content-hash cache and original source hashes unchanged.
- Metadata-first instrument matching, velocity hints, 44.1 kHz/24-bit matched audition reels, peak ceiling and unchanged originals.
- Approved export, licence gate, output rate/depth, missing-pad reporting and existing-directory rejection.
- Rejection of incomplete velocity coverage, noncontiguous RR indices and stale source hashes.
- Path traversal and output-directory protection.

- Regression: both scan and cached rescan explicitly close SQLite connections; the database is movable without process exit.

Windows 1.0.0 studio evidence (2026-12-21): Python 3.12, NumPy 2.5.5, SciPy 1.18.1 and SoundFile 0.14.0 installed successfully. All seven functional test bodies reached completion; four tests reported errors during tearDown because Windows could not unlink the open cache.sqlite3. One deliberately corrupt synthetic WAV was correctly reported. No source archive was involved. This is a resource lifetime bug, not an audio-analysis failure.

1.0.1 explicitly closes each SQLite connection after its transaction scope, including exceptional exits. A regression test verifies that connections reject queries after scans and that the cache can be moved. All eight tests passed in Linux; Windows rerun is required before confirming full setup qualification. Actual archive performance, instrument identity by ear and legal licence decisions remain unqualified.

1.0.2: the first studio inventory exposed false matches and missed labels, including SOURDO filenames, numbered claves and maracas, wood clicks, talking drum hi/lo, snare-off versus snare-on and electronic candidates from acoustic folders. Corrected the rules, added a regression test, preserved the 128-note contract, and reused 1.0.0 acoustic metrics. Human audition and source verification remain required.
