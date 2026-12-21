# Validation — 1.0.0

Seven automated tests passed on synthetic WAVs in Python 3.12 / Linux (SciPy WAV fallback; SoundFile was not installed in the development environment).

- Complete 128-note mapping and 119 assigned matching rules, nine retained spares.
- Known-frequency, duration, leading silence and signal metrics.
- Recursive scan, unreadable WAV handling, silence, near-full-scale flags, exact-file and decoded-PCM duplicates, licence evidence scoping, content-hash cache and original source hashes unchanged.
- Metadata-first instrument matching, velocity hints, 44.1 kHz/24-bit matched audition reels, peak ceiling and unchanged originals.
- Approved export, licence gate, output rate/depth, missing-pad reporting and existing-directory rejection.
- Rejection of incomplete velocity coverage, noncontiguous RR indices and stale source hashes.
- Path traversal and output-directory protection.

Not yet qualified: native Windows launcher/setup, optional SoundFile decoder path, actual archive performance/coverage, instrument identity by ear, and legal licence decisions. These must be verified with the studio source collection. Synthetic tests are rerun by the Windows setup launcher.
