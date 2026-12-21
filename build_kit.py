#!/usr/bin/env python3
"""Assemble BreathBeat kit folders from approved selection CSVs, entirely offline.

Default: exact byte-for-byte WAV copies and format-only conversion of other audio.
No gain, trimming or resampling in default mode. Optional
--prepare explicitly renders 44.1 kHz/24-bit WAVs and applies approved edits.
No source files or reports are altered; output is a new sibling directory.
"""
from __future__ import annotations

import argparse
import csv
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import tempfile

import numpy as np
import soundfile as sf

import auditor as a

VERSION = "1.0.1"
FIELDS = ["approve", "note", "composer", "path", "sha256", "velocity_min",
          "velocity_max", "round_robin", "trim_start_s", "trim_end_s", "gain_db", "notes"]
REQUIRED = {"approve", "note", "composer", "path", "sha256"}


def merge_selections(files, target):
    """Validate headers and merge approvals, not candidates, across kit CSVs."""
    count = 0
    seen = set()
    with target.open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        for path in files:
            resolved = path.resolve()
            if resolved in seen:
                raise ValueError(f"Selection file supplied twice: {path.name}")
            seen.add(resolved)
            with path.open(encoding="utf-8-sig", newline="") as inp:
                reader = csv.DictReader(inp)
                headers = reader.fieldnames or []
                if len(headers) != len(set(headers)) or not REQUIRED.issubset(headers):
                    raise ValueError(f"Missing or duplicate selection headers: {path.name}")
                for row in reader:
                    if None in row or any(value is None for value in row.values()):
                        raise ValueError(f"Malformed CSV row in {path.name}, line {reader.line_num}")
                    if row["approve"].strip().lower() not in {"yes", "true", "1", "y"}:
                        continue
                    # The auditor's Excel-safe CSV writer prefixes negative
                    # numeric strings with an apostrophe. Decode only numeric
                    # fields; never reinterpret paths or spreadsheet formulas.
                    for field in ("note", "velocity_min", "velocity_max", "round_robin", "trim_start_s", "trim_end_s", "gain_db"):
                        value = row.get(field, "")
                        if value.startswith("'"):
                            try:
                                float(value[1:])
                            except ValueError:
                                pass
                            else:
                                row[field] = value[1:]
                    writer.writerow(row)
                    count += 1
    if not count:
        raise ValueError("No approved selections. Mark approved rows yes; proposals alone are never copied.")
    return count


def next_destination(root):
    for i in range(1, 10000):
        dest = root.with_name(f"{root.name}_Kit_R{i:02}")
        if not dest.exists() and not dest.is_symlink():
            return dest
    raise ValueError("No free kit revision directory")


def build(root, reports, selections, destination, prepare=False, redistributable=False):
    root, reports, destination = root.resolve(), reports.resolve(), destination.resolve()
    a.check_separate(root, reports)
    a.check_separate(root, destination)
    if a.contained(destination, reports) or a.contained(reports, destination):
        raise ValueError("Choose a destination separate from the audit reports")
    if destination.exists() or destination.is_symlink():
        raise ValueError("Destination must not exist; previous kits are never overwritten")
    if not reports.is_dir():
        raise ValueError("Audit reports directory not found. Run the auditor first.")
    pad_data = a.load_map(reports / "pad_map_snapshot.json")
    original_map = a.load_map(a.MAP_DEFAULT)
    if pad_data["pads"] != original_map["pads"]:
        raise ValueError("Audit pad map differs from the current pad contract. Rescan before building.")
    groups = sorted({p["Group"] for p in pad_data["pads"]})
    if groups != list(range(1, 9)):
        raise ValueError("Expected the authoritative eight kit groups")
    if not selections:
        raise ValueError("Choose at least one approved selection CSV")
    selection_records = [{"name": p.name, "sha256": a.sha256_file(p)} for p in selections]
    # Merge into a temporary file: source approvals and reports are never edited.
    with tempfile.TemporaryDirectory(prefix="breathbeat-approvals-") as temp:
        merged = Path(temp) / "approved.csv"
        merge_selections(selections, merged)
        chosen = a.approved_rows(root, reports, merged, redistributable)
    if any(a.sha256_file(p) != record["sha256"] for p, record in zip(selections, selection_records)):
        raise ValueError("A selection file changed during validation")
    if not prepare:
        for row, src, pad, inv, lic, lo, hi, rr, start, end, gain in chosen:
            if start != 0 or end is not None or gain != 0:
                raise ValueError(f"Trim/gain requested for {row['path']}. Use --prepare for approved edits; copy mode does not modify audio.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".breathbeat-kit-", dir=destination.parent))
    manifest = []
    try:
        counts = {}
        for row, src, pad, inv, lic, lo, hi, rr, start, end, gain in chosen:
            counts[pad["Note"]] = counts.get(pad["Note"], 0) + 1
        for g in groups:
            (stage / f"Kit_{g:02}").mkdir()
        for row, src, pad, inv, lic, lo, hi, rr, start, end, gain in sorted(
                chosen, key=lambda x: (x[2]["Group"], x[2]["Note"], x[5], x[7])):
            note = pad["Note"]
            stem = f"{note:03}_{pad['Composer name']}"
            if counts[note] > 1 or (lo, hi, rr) != (1, 127, 1):
                stem += f"_v{lo:03}-{hi:03}_rr{rr:02}"
            rel = Path(f"Kit_{pad['Group']:02}") / (stem + ".wav")
            output = stage / rel
            if output.exists():
                raise ValueError(f"Output filename collision: {rel}")
            exact_copy = not prepare and src.suffix.lower() in {".wav", ".wave"} and inv["format"].upper() in {"WAV", "WAVEX", "RF64"}
            mode = "prepared_44100_pcm24" if prepare else ("exact_copy" if exact_copy else "format_only")
            if prepare:
                length = (inv["duration_s"] if end is None else end) - start
                if length > 120:
                    raise ValueError(f"Trim long recording to <=120 s: {row['path']}")
                audio, rate = a.read_segment(src, start, end)
                audio = a.resample(audio, rate) * 10 ** (gain / 20)
                if not len(audio) or not np.isfinite(audio).all() or np.max(np.abs(audio)) > 1:
                    raise ValueError(f"Prepared audio would clip or be invalid: {row['path']}. Adjust approved gain.")
                a.write_pcm24(output, audio)
                sample_rate, channels, subtype = a.SR_OUT, audio.shape[1], "PCM_24"
                duration = len(audio) / a.SR_OUT
            elif exact_copy:
                shutil.copyfile(src, output)
                sample_rate, channels, subtype = inv["sr"], inv["channels"], inv["subtype"]
                duration = inv["duration_s"]
            else:
                info = sf.info(src)
                audio, rate = sf.read(src, dtype="float64", always_2d=True)
                if not len(audio) or not np.isfinite(audio).all():
                    raise ValueError(f"Invalid source audio: {row['path']}")
                subtype = {"PCM_S8": "PCM_16", "PCM_U8": "PCM_16", "PCM_16": "PCM_16", "PCM_24": "PCM_24", "PCM_32": "PCM_32", "FLOAT": "FLOAT", "DOUBLE": "DOUBLE"}.get(info.subtype, "DOUBLE")
                sf.write(output, audio, rate, format="WAV", subtype=subtype)
                check, check_rate = sf.read(output, dtype="float64", always_2d=True)
                if check_rate != rate or not np.array_equal(audio, check):
                    raise ValueError(f"Format conversion verification failed: {row['path']}")
                sample_rate, channels, duration = rate, audio.shape[1], len(audio) / rate
            digest = a.sha256_file(output)
            if (exact_copy and digest != row["sha256"]) or a.sha256_file(src) != row["sha256"]:
                raise ValueError(f"Source changed or copy verification failed: {row['path']}")
            manifest.append({
                "kit": pad["Group"], "note": note, "cubase_name": pad["Cubase name"],
                "composer": pad["Composer name"], "pad_name": pad["Load this"], "pad_setting": pad["Pad setting"],
                "velocity_min": lo, "velocity_max": hi, "round_robin": rr,
                "file": rel.as_posix(), "sha256": digest, "source_path": row["path"], "source_sha256": row["sha256"],
                "sample_rate": sample_rate, "channels": channels, "subtype": subtype, "duration_s": a.r(duration),
                "trim_start_s": start, "trim_end_s": end, "gain_db": gain,
                "mode": mode,
                **lic
            })
            print(f'{rel.as_posix()}  <-  {row["path"]}', flush=True)
        assigned = {m["note"] for m in manifest}
        missing = [{"kit": p["Group"], "note": p["Note"], "composer": p["Composer name"], "pad_name": p["Load this"]}
                   for p in pad_data["pads"] if p["Load this"] != "Spare" and p["Note"] not in assigned]
        a.dump_json(stage / "kit_manifest.json", manifest)
        a.csv_out(stage / "kit_manifest.csv", manifest)
        a.dump_json(stage / "pad_map_snapshot.json", pad_data)
        a.dump_json(stage / "validation.json", {
            "builder_version": VERSION, "created_utc": datetime.now(timezone.utc).isoformat(),
            "mode": "prepared_44100_pcm24" if prepare else "copy_or_format_only",
            "selection_files": selection_records, "kit_groups": groups,
            "assigned_pads": len(assigned), "sample_files": len(manifest),
            "missing_pads": missing, "complete": not missing, "redistributable_only": redistributable,
            "licence_status_counts": dict(Counter(m["licence_status"] for m in manifest)),
            "licence_notice": "Local assembly only. Approval of sound/slot is not permission to redistribute.",
        })
        if destination.exists() or destination.is_symlink():
            raise ValueError("Destination appeared during build; refusing overwrite")
        stage.rename(destination)
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    print(f"Built {len(manifest)} files for {len(assigned)} pads; {len(missing)} assigned pads missing. Output: {destination}", flush=True)
    return manifest


def interactive():
    from tkinter import Tk, filedialog
    window = Tk()
    window.withdraw()
    window.attributes("-topmost", True)
    try:
        preferred = Path(r"F:\MORPHBREATH\BREATHBEAT")
        root = filedialog.askdirectory(title="Select BreathBeat master sample archive",
                                       initialdir=str(preferred if preferred.is_dir() else Path.home()))
        if not root:
            return None
        root = Path(root).resolve()
        reports = root.with_name(root.name + "_audit")
        if not (reports / "inventory.json").is_file():
            selected = filedialog.askdirectory(title="Select the auditor reports folder", initialdir=str(root.parent))
            if not selected:
                return None
            reports = Path(selected)
        picks = filedialog.askopenfilenames(title="Choose one or more APPROVED selection CSVs",
                                            initialdir=str(reports), filetypes=[("CSV", "*.csv")])
        if not picks:
            return None
        return root, reports, [Path(p) for p in picks]
    finally:
        window.destroy()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--archive", type=Path)
    ap.add_argument("--reports", type=Path)
    ap.add_argument("--selection", type=Path, action="append", help="Repeat for each approved selection CSV")
    ap.add_argument("--destination", type=Path)
    ap.add_argument("--prepare", action="store_true", help="Explicitly render 44.1 kHz/24-bit WAVs and apply approved edits")
    ap.add_argument("--redistributable-only", action="store_true", help="Require manually cleared licence status for every source")
    args = ap.parse_args(argv)
    try:
        if args.archive is None:
            chosen = interactive()
            if chosen is None:
                print("Cancelled."); return 0
            root, reports, selections = chosen
        else:
            root = args.archive.resolve()
            reports = args.reports or root.with_name(root.name + "_audit")
            selections = args.selection or []
        destination = args.destination or next_destination(root)
        build(root, reports, selections, destination, args.prepare, args.redistributable_only)
        return 0
    except (OSError, ValueError, KeyError, csv.Error) as exc:
        print(f"ERROR: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
