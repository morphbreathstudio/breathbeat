# BreathBeat Sample Auditor 1.0.2

An offline, non-destructive sample inventory, acoustic quality audit, candidate matching and human approval tool for the MorphBreath / BreathBeat percussion library.

## Start here — Windows

1. Keep the original sample collection somewhere on your computer (outside the Git checkout). Extract the archives; retain their original pack folders and names, licence/README files and SFZ mappings. Do **not** flatten everything into one folder. Keep original masters unchanged.
2. Download or clone this repository, extract it if needed, then open its folder. Install 64-bit Python 3.11 or 3.12 from [python.org](https://www.python.org/downloads/) if you do not have Python.
3. Double-click `Setup_Auditor.cmd`. This creates a local virtual environment, installs the three Python dependencies, and runs the synthetic tests. This initial dependency installation needs internet access; the actual auditor has no network calls.
4. Double-click `Run_Auditor.cmd`. Choose whether to generate audition reels, then select the **master sample archive folder**, not an individual pack.
5. Wait for the completion message. Open the new sibling folder named `<archive name>_audit`, then open `review.html` in your browser. It is a local file, not a website. Use the group and instrument filters to review candidates.
6. If you want collaborative review, inspect and share **only** the contents of `share_reports` (e.g. ZIP that folder and send it privately). It contains relative filenames and metadata, not audio. Review those filenames, licence evidence and error strings for sensitive information first. Nothing is automatically uploaded or committed.

Re-running the scan against the same archive reuses the content-hash cache. You can add packs over time. Keep the reports folder separate from the originals. A nonempty output folder must already be an audit of that same archive. Version 1.0.2 separates the acoustic-cache version from the matching-rule version and can reuse the 1.0.0 metrics.

## What it measures

- Recursive WAV inventory and supported FLAC/AIFF/other formats via SoundFile/libsndfile; undecodable files are reported, not deleted. Unextracted archives are not unpacked automatically.
- Byte SHA-256, decoded float32 PCM SHA-256 (including channel count, sample rate and frame count), format, rate, channels, duration, peak, RMS, active RMS, crest factor, near-full-scale sample count, DC-independent stereo correlation and balance.
- Approximate 10 ms envelope: active duration, leading/trailing silence, attack to maximum envelope, decay after maximum, approximate transient count; an inactive-section RMS **proxy** for noise floor, where enough inactive audio exists.
- Spectral centroid, band energy, low-frequency fraction and tentative pitch/periodicity from an active excerpt (up to 12 seconds). Inharmonic drums may not have a meaningful pitch. Near-full-scale samples do not prove clipping, quiet tails can be missed, and measured noise/attack are not artistic diagnoses.
- Exact byte duplicates, exact decoded-PCM duplicates and potential near-duplicates from coarse envelope/spectral similarity. The latter are review flags, not proof of identical recordings.
- Filename-based velocity/round-robin hints and per-slot shortlist. Matching is metadata-first with modest acoustic support, not a trained instrument-recognition model. An opaque filename, unlabelled articulation or a badly labelled pack may require manual listening and mapping. SFZ documents are inventoried for review, not parsed into a full sampler mapping.

### Binding pad contract

`pad_map.json` is the exact user-supplied **BreathBeat Groove Agent kit (128 pads).xlsx** map, with original fields, source worksheet and file hash. The 119 assigned slots have rules; nine spares are retained. The spreadsheet's eight groups are authoritative, not the earlier seven sourcing folders. Every archive folder is searched for every assigned pad. The engine does not renumber notes or infer spare assignments.

### Report files

| File | Purpose |
|---|---|
| `review.html` | Offline review interface, shortlist and optional audition audio |
| `summary.json` | Counts, cache, slot coverage, licence status |
| `inventory.csv/.json` | Complete per-recording analysis and source hash |
| `candidates.csv/.json` | Ranked unique candidates per assigned MIDI note, confidence and reasons; up to 8 by default |
| `coverage.csv` | Missing, ambiguous, candidate and spare slots |
| `not_shortlisted_review.csv` | Analysed audio not selected into any shortlist; **not a deletion list** |
| `duplicate_review.csv/.json` | Exact and similarity flags |
| `provenance_documents.json` | Licence/readme/SFZ paths, hashes, limited textual hints and URLs; no full licence text |
| `licence_review.csv`, `licence_scope_review.csv` | Per-file status and suggested source-folder review |
| `licence_decisions.csv` | Your manual source-scoped decisions, preserved on rerun |
| `errors.csv` | Files that could not be analysed |
| `selection_template.csv` | Candidate approval worksheet, initially unapproved |
| `auditions/` | Optional local audition WAVs and timestamp indexes |
| `share_reports/` | Metadata-only review subset; check before sending |

## Audition and approval

The optional reels concatenate the first three shortlisted candidates per slot (up to 20 seconds per candidate), with a 0.5 second gap. Each excerpt is approximately level-matched using active high-pass RMS, peak-capped at -2 dBFS, and has a short tail fade for audition only. This is **not** a calibrated LUFS measurement. No changes are applied to the original WAVs, and actual dynamics/velocity relationships are not inferred from the reel. Listen to full original samples, especially bowls, long effects and multi-hit recordings. Use the CSV timestamps to identify each candidate. Long recordings such as a tingsha performance may need manually selected hit excerpts before assignment.

Copy `selection_template.csv` to a new file named `selections.csv` in the audit directory before editing; a new scan regenerates the template, but never the copied decisions file. Set `approve` to `yes` only for chosen rows. You may add a manually identified inventory path and matching SHA-256 with the correct MIDI note and composer name. Leave velocity/RR blank for a single sample (defaults 1–127, RR1); for layers specify inclusive velocity ranges covering 1–127 without gaps or overlaps, and contiguous RR indices starting at 1 for each band. Ensure heard timbre/dynamics correspond to the intended velocity, not just filename hints. Optional start/end in seconds and gain in dB are applied **only** on export. Default gain 0, preservation of source start/end. No peak-normalization is applied to final kit WAVs by default.

## Licence policy

A free download, royalty-free music licence, or apparent Creative Commons text does not automatically allow redistribution as a sample library. By default every file is `unknown` or `review`. Local analysis does not establish any licence permissions. Preserve original documentation. Review the original publisher's terms for the precise pack/recording, including attribution, derivative and redistribution conditions. The tool does not explore the internet or issue legal determinations.

Fill `licence_decisions.csv` using scope relative to the archive (a folder or exact file path, or `.` for an explicitly verified global scope), status, licence, evidence, reviewer, reviewed_date and notes. More specific scope wins. Valid statuses: `unknown`, `review`, `private_use_only`, `music_only`, `redistributable`, `restricted`. `redistributable` requires licence, evidence, reviewer and date. Use that only after checking redistribution rights including any conditions; keep attribution and licence notices separately. Rescan to update reports.

An approved local export blocks explicitly restricted records; unknown/review and music-only records are **not certified for any use**. A rights-cleared export requires the extra `--redistributable-only` option and blocks any record not manually cleared. This flag is a mechanical gate, not legal verification, and does not produce licence notices or automatically upload anything. Do not publish source WAVs, audition clips, or exported kit WAVs without permission. A public Git repository is intended for code and non-sensitive project documentation only.

## Command line (optional)

In Windows PowerShell, from this repository folder:

```powershell
.\.venv\Scripts\python.exe auditor.py scan --archive "D:\BreathBeat_Master" --reels
.\.venv\Scripts\python.exe auditor.py reels --archive "D:\BreathBeat_Master" --output "D:\BreathBeat_Master_audit" --count 5 --max-seconds 30
.\.venv\Scripts\python.exe auditor.py export --archive "D:\BreathBeat_Master" --output "D:\BreathBeat_Master_audit" --selection "D:\BreathBeat_Master_audit\selections.csv" --destination "D:\BreathBeat_Kit_R01"
```

Set `--top 20` on scan to expand candidates. Use `--output` to choose a distinct location. Export only after listening, matching and approval. It writes 44.1 kHz/24-bit PCM WAVs, preserving mono or stereo, consistent with Will's studio sample rate. The new folder includes the complete approved pad/layer/RR manifest, hashes, provenance and a missing-pad validation report. It never overwrites an existing destination. No original audio is deleted, moved, normalized, or renamed. This is a sample preparation/mapping deliverable; it does not create a proprietary Groove Agent preset or automate Cubase loading.

## Validation and limitations

Run `python -m unittest -v test_auditor` in the installed environment. Tests use synthetic WAVs only, not your sample archive. The initial Windows setup installed dependencies and ran the functional operations, but four tests failed during temporary-folder cleanup because SQLite connections remained open. Version 1.0.1 explicitly closes them and adds a regression test. Requalification on Windows is pending. Acoustic measurements and label matching are decision support; final timbre, musical suitability, tuning, layer consistency, and licence approval require human review. No real archive analysis has taken place before you run it.

## Two companion Windows tools

These launchers reuse the existing auditor .venv. Download the latest repository ZIP, extract it, and copy the files into your existing auditor directory (retain the .venv folder). No new dependencies are necessary.

### 1. Extract Soleria instruments locally

Double-click **Extract_Soleria.cmd** and select the extracted Soleria African Percussion library directory within source folder 03. It recursively finds .fmsi and .fsmi files and creates a new _extracted_wav directory inside that library. All original containers are untouched. The extractor supports the observed FMSINST1 revision 4 binary structure, verified against the two supplied patches, not every conceivable Fantasia format. Unsupported, truncated or non-finite patches are skipped with reasons. It writes native-rate stereo IEEE float32 WAVs without resampling or gain processing, with bit-for-bit round-trip checks and a fmsi_extraction_manifest.json containing original patch names, embedded sample names, zone metadata, raw key fields, velocity layers, round robins and hashes. It does not recreate patch DSP or infer articulations. Preserve attribution documents and review sample-specific licences.

Then run Run_Auditor.cmd on the complete master folder again. Send the new share_reports and the extraction manifest (not the WAVs) for mapping review. Re-extraction cannot overwrite an existing output; choose a fresh output name using the CLI if necessary. Avoid scanning duplicate extraction revisions together.

### 2. Assemble the final kit from approved selections

Double-click **Build_Kit.cmd**. Select the master archive (for Will: F:\MORPHBREATH\BREATHBEAT), then choose one or more CSVs with explicitly approved rows. The corresponding sibling _audit directory is used automatically, or select it if prompted. The selections must refer to the latest inventory and verified source SHA-256 hashes. Proposed rows with blank approve are not copied. The builder checks MIDI note/composer identity, source integrity, licence decisions, complete velocity coverage and RR ordering; duplicates or stale rows abort before publishing output.

The default is an exact byte-for-byte WAV copy and rename, not a render. It creates the next available sibling directory BREATHBEAT_Kit_R01, R02, etc., with Kit_01 through Kit_08. These are the **eight destination pad groups in the spreadsheet**, not the seven source collection folders. For example Kit_01/036_kick.wav, Kit_02/052_e_kick_808.wav and Kit_05/100_surdo1_open.wav. Multisamples add velocity and RR suffixes so every WAV has a unique mapping. The kit includes kit_manifest.csv, kit_manifest.json, validation.json and pad_map_snapshot.json. Partial builds are permitted and missing assigned pads listed. Nine spares remain unassigned. Existing kits, source samples, and reports are never overwritten.

For optional explicit 44.1 kHz/24-bit preparation and approved trim/gain edits (rather than exact copies), use build_kit.py --prepare. Prepared audio exceeding full scale is rejected rather than silently clipped. The earlier auditor.py export command also remains available; the new builder is the simpler copy-and-rename path. Local Windows launchers:

```bat
.venv\Scripts\python.exe extract_fmsi.py --source "F:\MORPHBREATH\BREATHBEAT\03\Soleria African Percussion"
.venv\Scripts\python.exe build_kit.py --archive "F:\MORPHBREATH\BREATHBEAT" --selection "F:\MORPHBREATH\BREATHBEAT_audit\selections.csv"
```

Repeat --selection for separate approved group CSVs, optionally supply --destination for a new folder, and use --redistributable-only when every source has an independently reviewed redistributable licence determination. As always, local sample assembly is not permission to distribute sample recordings. No audio is sent to GitHub or external services by either tool.

## Keyboard audition — approve the correct samples before building

Double-click **Audition_Pads.cmd** after completing a scan. If the standard F:\MORPHBREATH\BREATHBEAT archive and its sibling reports exist, the launcher opens them automatically. Otherwise choose the archive folder. It reads the local candidates.json and inventory.json rather than requiring another scan or opening WAVs manually. No new Python packages are needed. On Windows the built-in winsound player uses temporary 44.1 kHz PCM16 previews; the originals are unchanged and no preview WAVs are kept.

Each assigned pad appears in spreadsheet group/note order, and up to five ranked, distinct candidates play automatically one at a time with their number displayed. Candidates without valid audio or with explicitly restricted licences are unavailable. Nine spares and pads without a candidate are omitted from playback. Automatic matching is still metadata-first and not guaranteed to identify instruments; send the current share_reports for a curated priority review before starting if needed.

- **1–5** choose that numbered candidate and immediately advance. One key is enough; no Enter.
- **R** replay the current group of up to five.
- **P**, then 1–5, replay one candidate.
- **F**, then 1–5, hear that candidate's full original-duration recording (preview level matching still applies). Escape during playback stops it. Only successfully played options can be approved.
- **N** show the next page of candidates, if any.
- **B** return to the previous playable pad; **K** keep a previously approved choice.
- **S** defer a pad without approving it.
- **Q** save and quit (Ctrl+C also exits safely).

Every decision immediately writes audition_progress.json, audition_selections.csv (approved rows only, ready for Build_Kit.cmd), and audition_unresolved.csv in the audit reports directory. Rerun to resume; previously approved pads are skipped, and deferred pads become eligible again once the new pads have been heard. If a source changes or disappears, its approval is reopened. The tool warns before approving the same decoded sample on a different pad. Do not assemble until missing/deferred pads have been reviewed. The builder will still independently verify source hashes and licence status.

Default previews remove detected leading silence and last up to 12 seconds, using approximate active high-pass RMS matching with a safety peak ceiling. Full playback retains the beginning and duration. This is preview-only gain, not final sample mastering.

Optional curated priority: place **audition_priority.json** in the report directory, or use --priority PATH. It is a JSON array (or object with a candidates array) carrying note, composer, rank, path and sha256 per choice. For a specific pad, the curated list replaces the initial automatic shortlist; other pads retain their automatic shortlist. For intentionally curated multisample alternatives, provide members (path, sha256, velocity_min, velocity_max, round_robin) in place of path/sha256; all members must form a valid full-velocity mapping. The normal audition plays one representative per velocity band with a common approximate preview gain, and F plays every member. A number approves the entire explicitly defined bundle. Automatic candidates otherwise approve one WAV per note; velocity layers are never inferred from a choice. Use --note MIDI_NUMBER to revisit an already approved pad, or --status to refresh progress without playing audio. This is a local studio workflow; no audio or selections are uploaded automatically.

Audition 1.0.1 also accepts an explicit unresolved_notes array of assigned MIDI note numbers in the priority JSON. These notes have no playable choices and never fall back to the older automatic shortlist. A note cannot coexist in both candidates and unresolved_notes. This avoids presenting known incorrect matches when a curated review identifies a genuine gap.
