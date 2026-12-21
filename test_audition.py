from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch
import wave

import numpy as np
from scipy.io import wavfile

import auditor as a
import audition as q
import build_kit as b


class FakePlayer:
    def __init__(self, keys, succeeds=True):
        self.keys = iter(keys)
        self.succeeds = succeeds
        self.played = 0

    def play(self, path, duration):
        assert path.is_file()
        assert duration > 0
        self.played += 1
        return self.succeeds

    def key(self):
        return next(self.keys)


class AuditionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root = self.base / "master"
        self.root.mkdir()
        self.reports = self.base / "master_audit"
        self.preview = self.base / "preview"
        self.preview.mkdir()
        self.pads = {p["Composer name"]: p for p in a.load_map(a.MAP_DEFAULT)["pads"]}
        self.wavs = []
        for i in range(7):
            p = self.root/f"Kick {i+1}.wav"
            t = np.arange(1600)/32000.
            wavfile.write(p, 32000, (.4*np.sin(2*np.pi*(70+i*9)*t)*32767).astype(np.int16))
            self.wavs.append(p)
        a.scan(self.root, self.reports, a.MAP_DEFAULT, 8)
        # Limit auto recommendations to one assigned pad, making keyboard
        # flow deterministic; actual pad contract remains unchanged.
        cs = a.load_map(a.MAP_DEFAULT)
        inv = json.loads((self.reports/"inventory.json").read_text())
        self.inventory = {r["path"]: r for r in inv}
        rows = [{"note": 36, "composer": "kick", "rank": i+1, "path": p.name,
                 "sha256": a.sha256_file(p), "confidence": "fixture"} for i,p in enumerate(self.wavs)]
        a.dump_json(self.reports/"candidates.json", rows)

    def tearDown(self):
        self.tmp.cleanup()

    def session(self, priority=None):
        return q.Session(self.root, self.reports, priority)

    def test_five_choices_replay_number_and_persist(self):
        s = self.session()
        self.assertEqual(len(s.pads), 119)
        player = FakePlayer(["p", "2", "3"])
        with patch.object(q.time, "sleep"):
            q.run_session(s, player, self.preview)
        self.assertEqual(player.played, 6)
        self.assertEqual(s.approved_count(), 1)
        approved = a.csv_in(self.reports/q.SELECTION_NAME)
        self.assertEqual(approved[0]["path"], "Kick 3.wav")
        self.assertEqual(approved[0]["note"], "36")
        self.assertEqual(len(a.csv_in(self.reports/q.UNRESOLVED_NAME)), 118)
        self.assertEqual(self.session().approved_count(), 1)
        # Exact selection CSV consumed by the existing kit builder.
        m = b.build(self.root, self.reports, [self.reports/q.SELECTION_NAME], self.base/"kit")
        self.assertEqual(m[0]["file"], "Kit_01/036_kick.wav")
        self.assertEqual(m[0]["sha256"], a.sha256_file(self.wavs[2]))

    def test_more_page_and_resume_deferred(self):
        s = self.session()
        with patch.object(q.time, "sleep"):
            q.run_session(s, FakePlayer(["s"]), self.preview)
        self.assertEqual(s.approved_count(), 0)
        s2 = self.session()
        player = FakePlayer(["n", "2"])
        with patch.object(q.time, "sleep"):
            q.run_session(s2, player, self.preview)
        self.assertEqual(player.played, 7)
        self.assertEqual(a.csv_in(self.reports/q.SELECTION_NAME)[0]["path"], "Kick 7.wav")

    def test_failed_playback_cannot_approve(self):
        s = self.session()
        player = FakePlayer(["1", "q"], False)
        with patch.object(q.time, "sleep"):
            q.run_session(s, player, self.preview)
        self.assertEqual(s.approved_count(), 0)
        self.assertFalse(a.csv_in(self.reports/q.SELECTION_NAME))

    def test_priority_bundle_and_locked_hashes(self):
        priority = self.reports/"audition_priority.json"
        members = [{"path": p.name, "sha256": a.sha256_file(p), "velocity_min": lo,
                    "velocity_max": hi, "round_robin": rr}
                   for p,lo,hi,rr in [(self.wavs[0],1,63,1), (self.wavs[1],1,63,2), (self.wavs[2],64,127,1)]]
        a.dump_json(priority, {"candidates":[{"note":36,"composer":"kick","rank":1,"label":"bundle","members":members}]})
        s = self.session()
        self.assertEqual(len(s.options[36]), 1)
        self.assertEqual(len(q.representative_members(s.options[36][0])), 2)
        player = FakePlayer(["f", "1", "1"])
        with patch.object(q.time, "sleep"):
            q.run_session(s, player, self.preview)
        self.assertEqual(player.played, 5)
        self.assertEqual(len(a.csv_in(self.reports/q.SELECTION_NAME)), 3)
        self.wavs[0].write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Source changed"):
            s.approve(self.pads["kick"], s.options[36][0])

    def test_preview_preserves_source_and_prevents_clipping(self):
        p = self.wavs[0]
        out = self.preview/"preview.wav"
        before = a.sha256_file(p)
        duration, truncated = q.render_preview(p, self.inventory[p.name], out)
        self.assertFalse(truncated)
        self.assertGreater(duration, 0)
        with wave.open(str(out), "rb") as w:
            self.assertEqual(w.getsampwidth(), 2)
            self.assertEqual(w.getframerate(), 44100)
        self.assertLessEqual(a.analyze(out)["peak_dbfs"], -1.98)
        self.assertEqual(a.sha256_file(p), before)

    def test_explicit_unresolved_suppresses_automatic(self):
        p = self.reports/"audition_priority.json"
        a.dump_json(p, {"candidates": [], "unresolved_notes": [36]})
        s = self.session()
        self.assertEqual(s.options[36], [])
        self.assertEqual(s.first_pending(), len(s.pads))
        self.assertEqual(len(a.csv_in(self.reports/q.UNRESOLVED_NAME)), 119)

    def test_invalid_priority_identity_rejected(self):
        p = self.reports/"bad_priority.json"
        a.dump_json(p,[{"note":36,"composer":"snare","rank":1,"path":self.wavs[0].name,"sha256":a.sha256_file(self.wavs[0])}])
        with self.assertRaisesRegex(ValueError,"invalid pad identity"):
            self.session(p)


if __name__ == "__main__":
    unittest.main()
