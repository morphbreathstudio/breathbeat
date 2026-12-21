#!/usr/bin/env python3
"""Offline keyboard-driven audition and approval for the BreathBeat pad map.

Reads the current local audit, plays ranked alternatives, persists decisions
after each choice and exports a builder-compatible selection CSV. No audio
or source files are changed. Optional curated priority JSON supports explicit
multisample alternatives. Windows playback uses the standard winsound module.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
import tempfile
import time
import wave

import numpy as np

import auditor as a
from build_kit import FIELDS

VERSION = "1.0.1"
PAGE_SIZE = 5
PREVIEW_SECONDS = 12
STATE_NAME = "audition_progress.json"
SELECTION_NAME = "audition_selections.csv"
UNRESOLVED_NAME = "audition_unresolved.csv"


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_context(root, reports):
    a.check_separate(root, reports)
    marker = load_json(reports / ".breathbeat-audit.json")
    if Path(marker["archive"]).resolve() != root:
        raise ValueError("Audit belongs to a different archive. Select the correct reports folder.")
    data = a.load_map(reports / "pad_map_snapshot.json")
    if data["pads"] != a.load_map(a.MAP_DEFAULT)["pads"]:
        raise ValueError("Audit pad map differs from the current contract. Rescan first.")
    pads = sorted((p for p in data["pads"] if p["Load this"] != "Spare"),
                  key=lambda p: (p["Group"], p["Note"]))
    inventory = {r["path"]: r for r in load_json(reports / "inventory.json")}
    docs = load_json(reports / "provenance_documents.json")
    rules = a.license_rules(reports / "licence_decisions.csv")
    return data, pads, inventory, docs, rules


def member(raw, inventory, docs, rules):
    path = raw["path"]
    inv = inventory.get(path)
    if not inv or inv["sha256"] != raw["sha256"]:
        raise ValueError("Priority/approval does not match current inventory: " + path)
    if inv["silent"] or inv["invalid_samples"] or not 1 <= inv["channels"] <= 2:
        raise ValueError("Unusable audio: " + path)
    if a.provenance(path, docs, rules)["licence_status"] == "restricted":
        raise ValueError("Licence blocks selection: " + path)
    lo = int(raw.get("velocity_min") or 1)
    hi = int(raw.get("velocity_max") or 127)
    rr = int(raw.get("round_robin") or 1)
    if not 1 <= lo <= hi <= 127 or not 1 <= rr <= 64:
        raise ValueError("Invalid velocity/RR: " + path)
    return {"path": path, "sha256": inv["sha256"],
            "velocity_min": lo, "velocity_max": hi, "round_robin": rr}


def validate_members(members):
    layers = defaultdict(set)
    for m in members:
        k = (m["velocity_min"], m["velocity_max"])
        if m["round_robin"] in layers[k]:
            raise ValueError("Duplicate velocity/RR within alternative")
        layers[k].add(m["round_robin"])
    bands = sorted(layers)
    if not bands or bands[0][0] != 1 or bands[-1][1] != 127 or any(
            bands[i][1] + 1 != bands[i+1][0] for i in range(len(bands)-1)):
        raise ValueError("Alternative must cover velocities 1–127 without gaps or overlap")
    if any(sorted(rrs) != list(range(1, len(rrs)+1)) for rrs in layers.values()):
        raise ValueError("RR indices must start at one and be contiguous")


def option(raw, inventory, docs, rules):
    rows = raw.get("members") or [raw]
    ms = [member(r, inventory, docs, rules) for r in rows]
    validate_members(ms)
    ms.sort(key=lambda m: (m["velocity_min"], m["velocity_max"], m["round_robin"]))
    return {"rank": int(raw["rank"]), "label": str(raw.get("label") or Path(ms[0]["path"]).name),
            "confidence": str(raw.get("confidence") or "curated"),
            "members": ms}


def load_options(reports, priority, pads, inventory, docs, rules):
    """Curated rows override automatic rows for their pad only."""
    valid_pads = {p["Note"]: p for p in pads}
    base = load_json(reports / "candidates.json")
    curated = load_json(priority) if priority is not None else []
    omitted = set()
    if isinstance(curated, dict):
        omitted = {int(n) for n in curated.get("unresolved_notes", [])}
        if not omitted.issubset(valid_pads):
            raise ValueError("Curated unresolved list contains unassigned note(s)")
        curated = curated["candidates"]
    by_note = defaultdict(list)
    for row in curated:
        note = int(row["note"])
        if note not in valid_pads or valid_pads[note]["Composer name"] != row["composer"]:
            raise ValueError("Curated candidate has invalid pad identity: " + str(note))
        by_note[note].append(row)
    if omitted & set(by_note):
        raise ValueError("Curated note is both auditionable and explicitly unresolved")
    overridden = set(by_note) | omitted
    for row in base:
        note = int(row["note"])
        if note not in overridden:
            by_note[note].append(row)
    options = {}
    excluded = []
    for note, pad in valid_pads.items():
        out, seen = [], set()
        ranks = set()
        for row in sorted(by_note.get(note, []), key=lambda x: int(x["rank"])):
            if row["composer"] != pad["Composer name"]:
                raise ValueError("Candidate pad does not match MIDI map")
            rank = int(row["rank"])
            if rank < 1 or rank in ranks:
                raise ValueError(f"Invalid/duplicate rank for MIDI note {note}: {rank}")
            ranks.add(rank)
            try:
                choice = option(row, inventory, docs, rules)
            except ValueError as exc:
                if note in overridden:
                    raise ValueError(f"Curated note {note}, rank {rank}: {exc}") from exc
                excluded.append({"note": note, "path": row.get("path"), "reason": str(exc)})
                continue
            # Avoid auditioning exact decoded duplicates as competing choices.
            pcm = tuple((inventory[m["path"]]["pcm_sha256"], m["velocity_min"],
                         m["velocity_max"], m["round_robin"]) for m in choice["members"])
            if pcm not in seen:
                seen.add(pcm)
                out.append(choice)
        options[note] = out
    return options, excluded


def identity(choice):
    return tuple((m["path"], m["sha256"], m["velocity_min"], m["velocity_max"], m["round_robin"])
                 for m in choice["members"])


def representative_members(choice):
    """For an explicit bundle, play first RR of each velocity layer; in full
    mode listen to every member, including all RRs. Single WAVs are unchanged."""
    seen, result = set(), []
    for m in choice["members"]:
        band = (m["velocity_min"], m["velocity_max"])
        if band not in seen:
            seen.add(band)
            result.append(m)
    return result


def render_preview(source, inv, target, full=False, fixed_gain=None):
    # Audition ONLY: native master is never edited. Start just before detected
    # activity to avoid long empty lead-ins; full mode preserves source start.
    start = 0 if full else max(0, inv["leading_s"] - .025)
    audio, sr = a.read_segment(source, start, limit_s=None if full else PREVIEW_SECONDS)
    if not np.isfinite(audio).all() or not len(audio):
        raise ValueError("Invalid/empty preview audio")
    audio = a.resample(audio, sr)
    truncated = not full and inv["duration_s"] - start > PREVIEW_SECONDS
    if truncated:
        fade = min(len(audio), int(a.SR_OUT * .04))
        audio[-fade:] *= np.linspace(1., 0., fade, dtype=np.float32)[:, None]
    gain = a.audition_gain(audio, a.SR_OUT, target=-23.)[0] if fixed_gain is None else fixed_gain
    peak = float(np.max(np.abs(audio), initial=0))
    if peak:
        gain = min(gain, 10**(-2/20)/peak)
    audio = np.clip(audio * gain, -1., 1. - 1./32768.)
    # PCM16 is supported by Windows' built-in PlaySound; no extra install.
    # Clamp positive rounding before conversion to prevent 32768 wrap-around.
    pcm = np.clip(np.rint(audio.astype(np.float64)*32768), -32768, 32767).astype("<i2")
    with wave.open(str(target), "wb") as w:
        w.setnchannels(pcm.shape[1]); w.setsampwidth(2); w.setframerate(a.SR_OUT)
        w.writeframes(pcm.tobytes())
    return len(pcm) / a.SR_OUT, truncated


class WindowsPlayer:
    def __init__(self):
        try:
            import winsound
            import msvcrt
        except ImportError as exc:
            raise RuntimeError("Live playback requires Windows. Run Audition_Pads.cmd on your studio computer.") from exc
        self.w = winsound
        self.keys = msvcrt

    def play(self, target, seconds):
        """Asynchronous audio with an Escape-to-stop shortcut. A stopped
        audition is not counted as heard; other keys are ignored during play."""
        self.w.PlaySound(str(target), self.w.SND_FILENAME | self.w.SND_ASYNC | self.w.SND_NODEFAULT)
        stop_at = time.monotonic() + seconds
        try:
            while time.monotonic() < stop_at:
                if self.keys.kbhit():
                    key = self.keys.getwch()
                    if key == "\x1b":
                        return False
                    if key == "\x03":
                        raise KeyboardInterrupt
                    if key in ("\x00", "\xe0") and self.keys.kbhit():
                        self.keys.getwch()
                time.sleep(.025)
            return True
        finally:
            self.w.PlaySound(None, 0)

    def key(self):
        while True:
            k = self.keys.getwch()
            if k == "\x03":
                raise KeyboardInterrupt
            if k in ("\x00", "\xe0"):
                self.keys.getwch()
                continue
            if k.isprintable():
                print(k, flush=True)
                return k.lower()


class Session:
    def __init__(self, root, reports, priority=None):
        self.root = root.resolve()
        self.reports = reports.resolve()
        self.map, self.pads, self.inventory, self.docs, self.rules = read_context(self.root, self.reports)
        if priority is None and (self.reports / "audition_priority.json").is_file():
            priority = self.reports / "audition_priority.json"
        self.options, self.excluded = load_options(self.reports, priority, self.pads, self.inventory, self.docs, self.rules)
        self.state_path = self.reports / STATE_NAME
        self.decisions = {}
        self.stale = []
        if self.state_path.exists():
            state = load_json(self.state_path)
            if state["archive"] != str(self.root) or state["map_sha256"] != self.map["source_sha256"]:
                raise ValueError("Existing audition state belongs to a different archive or pad map.")
            for pad in self.pads:
                key = str(pad["Note"])
                row = state["decisions"].get(key)
                if not row:
                    continue
                if row["status"] == "deferred":
                    self.decisions[key] = row
                    continue
                try:
                    ms = [member(m, self.inventory, self.docs, self.rules) for m in row["choice"]["members"]]
                    validate_members(ms)
                    for m in ms:
                        self.source(m)
                except (ValueError, KeyError, OSError) as exc:
                    self.stale.append({"note": pad["Note"], "reason": str(exc)})
                else:
                    self.decisions[key] = row
        self.save()

    def save(self):
        # State is the source of truth. CSVs are regenerated on every launch
        # and every decision, so interruption cannot lose an already saved choice.
        a.dump_json(self.state_path, {"version": VERSION, "archive": str(self.root),
                    "map_sha256": self.map["source_sha256"], "decisions": self.decisions,
                    "stale_decisions": self.stale, "excluded_candidates": self.excluded})
        rows, pending = [], []
        for p in self.pads:
            note = p["Note"]
            decision = self.decisions.get(str(note))
            if decision and decision["status"] == "approved":
                for m in decision["choice"]["members"]:
                    rows.append({"approve": "yes", "note": note, "composer": p["Composer name"],
                                 **m, "trim_start_s": "", "trim_end_s": "", "gain_db": 0,
                                 "notes": "Human audition choice: " + decision["choice"]["label"]})
            else:
                pending.append({"note": note, "composer": p["Composer name"], "sound": p["Load this"],
                                "kit": p["Group"], "status": ("deferred" if decision else
                                "not auditioned" if self.options[note] else "no candidates"),
                                "candidate_count": len(self.options[note])})
        a.csv_out(self.reports / SELECTION_NAME, rows, FIELDS)
        a.csv_out(self.reports / UNRESOLVED_NAME, pending,
                  ["note", "composer", "sound", "kit", "status", "candidate_count"])

    def source(self, m):
        p = a.safe_source(self.root, m["path"])
        if a.sha256_file(p) != m["sha256"]:
            raise ValueError("Source changed; rescan: " + m["path"])
        return p

    def approve(self, pad, choice):
        for m in choice["members"]:
            self.source(m)
        self.decisions[str(pad["Note"])] = {"status": "approved", "choice": choice}
        self.save()

    def defer(self, pad):
        self.decisions[str(pad["Note"])] = {"status": "deferred"}
        self.save()

    def approved_count(self):
        return sum(x["status"] == "approved" for x in self.decisions.values())

    def duplicate_notes(self, choice, note):
        selected = {self.inventory[m["path"]]["pcm_sha256"] for m in choice["members"]}
        return sorted(int(key) for key, d in self.decisions.items()
                      if int(key) != note and d["status"] == "approved" and any(
                          self.inventory[m["path"]]["pcm_sha256"] in selected for m in d["choice"]["members"]))

    def first_pending(self):
        for i, p in enumerate(self.pads):
            if str(p["Note"]) not in self.decisions and self.options[p["Note"]]:
                return i
        for i, p in enumerate(self.pads):
            if self.options[p["Note"]] and self.decisions.get(str(p["Note"]), {}).get("status") == "deferred":
                return i
        return len(self.pads)


def play_choice(session, player, choice, number, temp, full=False):
    ms = choice["members"] if full else representative_members(choice)
    print(f"  [{number}] {choice['label']}  ({choice['confidence']}; {len(choice['members'])} sample(s))", flush=True)
    fixed_gain = None
    if len(choice["members"]) > 1:
        # One common preview gain for the bundle, preserving its relative
        # layer dynamics except for a safety cap if resampling overshoots.
        metrics = [session.inventory[m["path"]] for m in choice["members"]]
        db = min(24., -23. - max(m["active_rms_dbfs"] for m in metrics),
                 -4. - max(m["peak_dbfs"] for m in metrics))
        fixed_gain = 10**(db/20)
    try:
        for i, m in enumerate(ms, 1):
            src = session.source(m)
            preview = temp / "preview.wav"
            duration, truncated = render_preview(src, session.inventory[m["path"]], preview, full, fixed_gain)
            if len(ms) > 1:
                print(f"       velocity {m['velocity_min']}-{m['velocity_max']}, RR {m['round_robin']}", flush=True)
            if truncated:
                print("       12s preview; use F then candidate number to hear full recording.", flush=True)
            if not player.play(preview, duration):
                print("       playback stopped; replay before choosing.", flush=True)
                return False
            if i < len(ms):
                time.sleep(.16)
        return True
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"       CANNOT PLAY: {exc}", flush=True)
        return False


def run_session(session, player, temp, start_note=None):
    print(f"BreathBeat audition: {len(session.pads)} assigned pads; {session.approved_count()} already approved.")
    print("Start at a comfortable monitor level. Preview gain is approximate level matching, not mastering.")
    missing = sum(not session.options[p["Note"]] for p in session.pads)
    if missing:
        print(f"{missing} pads have no available candidates; listed in audition_unresolved.csv.")
    print("1–5 choose | P replay one | R replay all | F hear full | N more | B back | S defer | Q save/quit")
    if session.stale:
        print(f"{len(session.stale)} stale approvals reopened.")
    i = session.first_pending()
    revisiting_deferred = i < len(session.pads) and str(session.pads[i]["Note"]) in session.decisions
    if start_note is not None:
        i = next((j for j,p in enumerate(session.pads) if p["Note"] == start_note), -1)
        if i < 0:
            raise ValueError("Requested note is not an assigned pad")
    while i < len(session.pads):
        pad = session.pads[i]
        note, key = pad["Note"], str(pad["Note"])
        opts = list(session.options[note])
        prior = session.decisions.get(key)
        if prior and prior["status"] == "approved" and not any(identity(c) == identity(prior["choice"]) for c in opts):
            opts.insert(0, prior["choice"])
        if not opts:
            i += 1
            continue
        print(f"\n{'='*66}\nKit {pad['Group']:02} • Pad {i+1}/{len(session.pads)} • MIDI {note:03} • {pad['Load this']} ({pad['Composer name']})")
        print(f"{session.approved_count()}/{len(session.pads)} approved")
        if prior and prior["status"] == "approved":
            print("Previous choice: " + prior["choice"]["label"] + " (K keeps it)")
        page = 0
        heard = set()
        auto = True
        while True:
            choices = opts[page:page+PAGE_SIZE]
            if auto:
                for number, choice in enumerate(choices, 1):
                    if play_choice(session, player, choice, number, temp):
                        heard.add(identity(choice))
                    time.sleep(.28)
                auto = False
            print(f"Choose 1–{len(choices)} | P replay | R all | F full | N more | B back | S defer | Q quit" +
                  (" | K keep" if prior and prior["status"] == "approved" else ""), flush=True)
            cmd = player.key()
            if cmd == "q":
                return
            if cmd == "b":
                i = max(0, i-1)
                # Back must not get stuck on pads with no candidates.
                while i > 0 and not session.options[session.pads[i]["Note"]]:
                    i -= 1
                break
            if cmd == "s":
                session.defer(pad)
                i += 1
                break
            if cmd == "k" and prior and prior["status"] == "approved":
                i += 1
                break
            if cmd == "n":
                if len(opts) > PAGE_SIZE:
                    page = (page + PAGE_SIZE) % (PAGE_SIZE * ((len(opts)+PAGE_SIZE-1)//PAGE_SIZE))
                    auto = True
                else:
                    print("No additional candidates in this report.")
                continue
            if cmd == "r":
                auto = True
                continue
            if cmd in ("f", "p"):
                print(f"{'Full' if cmd == 'f' else 'Repeat'} playback of which candidate (1–{len(choices)})?")
                idx = player.key()
                if len(idx) == 1 and idx in "12345" and int(idx) <= len(choices):
                    c = choices[int(idx)-1]
                    if play_choice(session, player, c, int(idx), temp, cmd == "f"):
                        heard.add(identity(c))
                continue
            if cmd in "12345" and len(cmd)==1 and int(cmd)<=len(choices):
                c = choices[int(cmd)-1]
                if identity(c) not in heard:
                    print("This alternative has not played successfully. Replay it before approval.")
                    continue
                reused = session.duplicate_notes(c, note)
                if reused:
                    print(f"Same decoded recording already chosen for MIDI note(s) {reused}. Y to approve anyway, any other key cancels.")
                    if player.key() != "y":
                        continue
                try:
                    session.approve(pad, c)
                except (ValueError, OSError) as exc:
                    print("Could not approve: " + str(exc)); continue
                print("Saved: " + c["label"], flush=True)
                i += 1
                break
        # Don't repeatedly nag skipped pads in a single pass. On restart,
        # once new pads are exhausted, deferred choices become eligible again.
        if cmd != "b":
            while i < len(session.pads):
                d = session.decisions.get(str(session.pads[i]["Note"]))
                if not d or (revisiting_deferred and d["status"] == "deferred"):
                    break
                i += 1
    print("\nEnd of audition pass.")


def pick_paths():
    from tkinter import Tk, filedialog
    win = Tk(); win.withdraw(); win.attributes("-topmost", True)
    try:
        preferred = Path(r"F:\MORPHBREATH\BREATHBEAT")
        chosen = filedialog.askdirectory(title="Select the BreathBeat master archive",
                  initialdir=str(preferred if preferred.is_dir() else Path.home()))
        if not chosen:
            return None
        root = Path(chosen).resolve()
        reports = root.with_name(root.name+"_audit")
        if not (reports/"candidates.json").is_file():
            result = filedialog.askdirectory(title="Select the completed auditor reports folder",
                                             initialdir=str(root.parent))
            if not result:
                return None
            reports = Path(result)
        return root, reports
    finally:
        win.destroy()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--archive", type=Path)
    ap.add_argument("--reports", type=Path)
    ap.add_argument("--priority", type=Path, help="Curated candidate JSON; defaults to audition_priority.json in reports if present")
    ap.add_argument("--status", action="store_true", help="Write/refresh progress and selection files without playback")
    ap.add_argument("--note", type=int, help="Re-audition a specific MIDI note")
    args = ap.parse_args(argv)
    session = None
    try:
        picked = (args.archive, args.reports or args.archive.resolve().with_name(args.archive.name+"_audit")) if args.archive else pick_paths()
        if picked is None:
            return 0
        session = Session(*picked, args.priority)
        if not args.status:
            with tempfile.TemporaryDirectory(prefix="breathbeat-listen-") as temp:
                run_session(session, WindowsPlayer(), Path(temp), args.note)
        return 0
    except KeyboardInterrupt:
        print("\nStopped. Your saved approvals are retained.")
        return 0
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        print("ERROR: " + str(exc))
        return 1
    finally:
        if session:
            print(f"Approved {session.approved_count()}/{len(session.pads)} assigned pads.\nSelection CSV: {session.reports / SELECTION_NAME}\nDeferred/missing: {session.reports / UNRESOLVED_NAME}")


if __name__ == "__main__":
    raise SystemExit(main())
