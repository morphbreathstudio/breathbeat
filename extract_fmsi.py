#!/usr/bin/env python3
"""Conservative offline extractor for observed Fantasia FMSINST1 revision 4 files.

Audio is stored as two consecutive little-endian float32 sample planes in both
verified Soleria fixtures. This is an observed format, not an official SDK.
Unknown revisions/layouts are rejected; sources are never edited.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import struct
import tempfile
from dataclasses import dataclass

import numpy as np
from scipy.io import wavfile

MAGIC = b"FMSINST1"
REVISION = 4
VERSION = "1.0.0"
HEADER = struct.Struct("<8sIHfHH")
GLOBAL_PARAMS = struct.Struct("<3f")
ZONE = struct.Struct("<H8BdI")
MAX_ZONES = 1024
MAX_TEXT = 4096
MAX_ZONE_BYTES = 256 * 1024 * 1024
MAX_FILE_BYTES = 2 * 1024 * 1024 * 1024 + 1024 * 1024


@dataclass(frozen=True)
class Zone:
    index: int
    sample_name: str
    key_fields: tuple[int, int, int]
    velocity_layer: int
    velocity_min: int
    velocity_max: int
    round_robin: int
    unknown_flag: int
    sample_rate: int
    frames: int
    offset: int

    @property
    def data_bytes(self) -> int:
        return self.frames * 8


@dataclass(frozen=True)
class Patch:
    title: str
    revision: int
    header_float: float
    header_unknown: int
    global_params: tuple[float, float, float]
    footer_float: float
    zones: tuple[Zone, ...]


def exact(f, count):
    if count < 0:
        raise ValueError("Negative read length")
    b = f.read(count)
    if len(b) != count:
        raise ValueError("Truncated file")
    return b


def decode_text(f, count):
    if not 1 <= count <= MAX_TEXT:
        raise ValueError("Invalid text field length")
    name = exact(f, count).decode("utf-8", errors="strict")
    if not name.strip() or any(ord(c) < 32 for c in name):
        raise ValueError("Invalid text field")
    return name


def parse(path: Path) -> Patch:
    """Validate the complete binary structure before extracting any audio."""
    size = path.stat().st_size
    if size > MAX_FILE_BYTES:
        raise ValueError("File exceeds conservative FMSI size limit")
    with path.open("rb") as f:
        magic, revision, title_len, header_float, header_unknown, count = HEADER.unpack(exact(f, HEADER.size))
        if magic != MAGIC or revision != REVISION:
            raise ValueError(f"Unsupported FMSI signature/revision: {magic!r} / {revision}")
        if not 1 <= count <= MAX_ZONES:
            raise ValueError(f"Invalid zone count: {count}")
        title = decode_text(f, title_len)
        gp = GLOBAL_PARAMS.unpack(exact(f, GLOBAL_PARAMS.size))
        if not all(math.isfinite(x) for x in (header_float, *gp)):
            raise ValueError("Non-finite patch header parameters")
        zones = []
        for index in range(1, count + 1):
            nlen, k1, k2, k3, vl, vmin, vmax, rr, flag, sr, frames = ZONE.unpack(exact(f, ZONE.size))
            name = decode_text(f, nlen)
            if Path(name).suffix.lower() not in {".wav", ".wave", ".aif", ".aiff", ".flac"}:
                raise ValueError(f"Unexpected embedded sample name at zone {index}: {name!r}")
            if any(k > 127 for k in (k1, k2, k3, vmin, vmax)) or vmin > vmax:
                raise ValueError(f"Invalid key or velocity fields at zone {index}")
            if not math.isfinite(sr) or not 8000 <= sr <= 384000 or sr != round(sr):
                raise ValueError(f"Unsupported sample rate at zone {index}: {sr}")
            if frames < 1 or frames * 8 > MAX_ZONE_BYTES:
                raise ValueError(f"Invalid or oversized sample at zone {index}: {frames} frames")
            start = f.tell()
            end = start + frames * 8
            if end > size - 4:
                raise ValueError(f"Zone {index} exceeds file boundaries")
            zones.append(Zone(index, name, (k1, k2, k3), vl, vmin, vmax, rr, flag, int(sr), frames, start))
            f.seek(end)
        # Do not guess where another record starts or ignore unexplained bytes.
        if f.tell() != size - 4:
            raise ValueError(f"Layout not confirmed: {size - f.tell()} trailing bytes; expected 4")
        footer, = struct.unpack("<f", exact(f, 4))
        if not math.isfinite(footer):
            raise ValueError("Non-finite footer")
        return Patch(title, revision, header_float, header_unknown, gp, footer, tuple(zones))


def read_audio(f, zone: Zone):
    """Preserve the two original planes, converting layout only to interleaved WAV."""
    f.seek(zone.offset)
    raw = exact(f, zone.data_bytes)
    values = np.frombuffer(raw, dtype="<f4")
    if not np.isfinite(values).all():
        raise ValueError(f"Non-finite audio in zone {zone.index}")
    # Empirically verified against all 145 zones in the supplied files.
    # Planar WAV data is transposed: no numerical gain or resampling.
    planes = values.reshape(2, zone.frames)
    return np.ascontiguousarray(planes.T, dtype=np.float32)


def clean_component(s, cap=75):
    # No embedded names are interpreted as paths. Safe on Windows too.
    s = re.sub(r"[^A-Za-z0-9_-]+", "_", s).strip("_.-")[:cap]
    return s or "sample"


def sha256_file(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def patch_audio_report(source, source_root, destination, patch):
    # Separate directory for every patch, including creative variants with shared names.
    source_hash = sha256_file(source)
    rel = source.relative_to(source_root).as_posix()
    identity = hashlib.sha256(rel.encode("utf-8")).hexdigest()[:10]
    stem = clean_component(source.stem, 55)
    folder = destination / f"{stem}__{identity}"
    folder.mkdir(exist_ok=False)
    report = []
    with source.open("rb") as f:
        for z in patch.zones:
            a = read_audio(f, z)
            # Patch stem is included so instrument identity survives generic internal names.
            raw_stem = Path(z.sample_name.replace("\\", "/")).stem
            name = f"{stem}__{z.index:04d}__{clean_component(raw_stem, 60)}.wav"
            path = folder / name
            wavfile.write(str(path), z.sample_rate, a)
            # Round-trip validation is lossless, including channel arrangement.
            rate, check = wavfile.read(str(path))
            if rate != z.sample_rate or check.dtype != np.float32 or check.shape != a.shape or not np.array_equal(check.view(np.uint32), a.view(np.uint32)):
                raise ValueError(f"WAV verification failed for zone {z.index}")
            peak = float(np.max(np.abs(a)))
            report.append({
                "source_fmsi": rel,
                "source_fmsi_sha256": source_hash,
                "patch_title": patch.title,
                "patch_stem": source.stem,
                "zone": z.index,
                "embedded_sample_name": z.sample_name,
                "key_fields_raw": list(z.key_fields),
                "midi_note_if_unambiguous": z.key_fields[0] if len(set(z.key_fields)) == 1 else None,
                "velocity_layer": z.velocity_layer,
                "velocity_min": z.velocity_min,
                "velocity_max": z.velocity_max,
                "round_robin": z.round_robin,
                "unknown_zone_flag": z.unknown_flag,
                "sample_rate": z.sample_rate,
                "frames": z.frames,
                "channels": 2,
                "source_audio_layout": "planar_float32_le",
                "sample_data_offset": z.offset,
                "sample_data_bytes": z.data_bytes,
                "duration_seconds": z.frames / z.sample_rate,
                "peak_absolute": peak,
                "over_full_scale": peak > 1.0,
                "output_wav": path.relative_to(destination).as_posix(),
                "output_sha256": sha256_file(path),
                "licence_status": "review",
                "licence_note": "Match embedded sample and patch to original attribution and licence documents. Extraction is not permission to redistribute."
            })
    if sha256_file(source) != source_hash:
        raise ValueError("Source changed during extraction")
    return folder, {
        "source_fmsi": rel, "sha256": source_hash, "title": patch.title,
        "revision": patch.revision, "zone_count": len(patch.zones),
        "header_float_raw": patch.header_float, "header_unknown_raw": patch.header_unknown,
        "global_parameters_raw": list(patch.global_params), "footer_float_raw": patch.footer_float,
        "samples": report,
    }


def is_linklike(path):
    return path.is_symlink() or getattr(path, "is_junction", lambda: False)()


def discover(root):
    result = []
    for folder, dirs, files in os.walk(root, followlinks=False):
        cwd = Path(folder)
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not d.startswith("_extracted_wav") and not is_linklike(cwd / d))
        for file in sorted(files):
            p = cwd / file
            if p.suffix.lower() in {".fmsi", ".fsmi"} and not is_linklike(p) and p.resolve().is_relative_to(root):
                result.append(p)
    return result


def extract_tree(root: Path, output_name="_extracted_wav"):
    root = root.resolve()
    if not root.is_dir():
        raise ValueError("Choose an extracted library folder")
    if not re.fullmatch(r"_extracted_wav(?:_[A-Za-z0-9-]+)?", output_name):
        raise ValueError("Output name must be _extracted_wav or _extracted_wav_SUFFIX")
    dest = root / output_name
    if dest.exists() or dest.is_symlink():
        raise ValueError(f"Output already exists: {dest}; choose a new --output-name. Nothing overwritten.")
    sources = discover(root)
    if not sources:
        raise ValueError("No FMSI/FSMI files found in the selected library")
    patches, errors = [], []
    stage = Path(tempfile.mkdtemp(prefix=".fmsi-extract-", dir=root))
    try:
        for idx, source in enumerate(sources, 1):
            prefix = clean_component(source.stem, 55)
            ID = hashlib.sha256(source.relative_to(root).as_posix().encode("utf-8")).hexdigest()[:10]
            patch_folder = stage / f"{prefix}__{ID}"
            try:
                patch = parse(source)
                _, report = patch_audio_report(source, root, stage, patch)
                patches.append(report)
                print(f"[{idx}/{len(sources)}] {source.name}: {len(patch.zones)} WAVs verified", flush=True)
            except Exception as ex:
                if patch_folder.exists():
                    shutil.rmtree(patch_folder)
                errors.append({"source": source.relative_to(root).as_posix(), "error": str(ex)})
                print(f"[{idx}/{len(sources)}] {source.name}: SKIPPED: {ex}", flush=True)
        summary = {
            "extractor_version": VERSION, "supported_observed_revision": REVISION,
            "source_folder_name": root.name,
            "files_discovered": len(sources), "files_extracted": len(patches),
            "files_skipped": len(errors), "wav_count": sum(len(x["samples"]) for x in patches),
            "layout_assumption": "FMSINST1 revision 4, two planar float32 channels; observed on supplied Soleria files",
            "metadata_notes": "Velocity and RR fields correspond to named Bobobo zones. Key fields are raw unless identical; no patch DSP parameters applied.",
            "patches": patches, "errors": errors,
        }
        (stage / "fmsi_extraction_manifest.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
        # A new directory only: refuse any unexpected destination appearance.
        if dest.exists() or dest.is_symlink():
            raise ValueError("Output destination appeared during extraction; refusing overwrite")
        stage.rename(dest)
        print(f"Done: {summary['wav_count']} verified WAVs, {len(errors)} skipped. Output: {dest}", flush=True)
        return summary
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source", type=Path, help="Extracted Soleria library directory")
    ap.add_argument("--output-name", default="_extracted_wav", help="New directory within the library (never overwritten)")
    args = ap.parse_args()
    if args.source is None:
        from tkinter import Tk, filedialog
        win = Tk()
        win.withdraw()
        chosen = filedialog.askdirectory(title="Select the Soleria African Percussion folder")
        win.destroy()
        if not chosen:
            print("Cancelled.")
            return 0
        args.source = Path(chosen)
    try:
        summary = extract_tree(args.source, args.output_name)
        return 1 if summary["files_skipped"] else 0
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
