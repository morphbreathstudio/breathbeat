import json
from pathlib import Path
import struct
import tempfile
import unittest

import numpy as np
from scipy.io import wavfile
import extract_fmsi as f
import auditor


def fixture(path, zones, revision=4, trailing=b''):
    title = b'Fixture drums'
    data = bytearray(f.HEADER.pack(f.MAGIC, revision, len(title), 0.75, 0, len(zones)))
    data += title + f.GLOBAL_PARAMS.pack(1., 0., .25)
    for name, left, right, note, layer, low, high, rr in zones:
        b = name.encode()
        data += f.ZONE.pack(len(b), note, note, note, layer, low, high, rr, 0, 44100., len(left))
        data += b + np.asarray(left, dtype='<f4').tobytes() + np.asarray(right, dtype='<f4').tobytes()
    path.write_bytes(data + struct.pack('<f', .5) + trailing)


class ExtractorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        t = np.arange(4410, dtype=np.float32) / 44100
        self.left = (np.sin(2 * np.pi * 90 * t) * .4).astype(np.float32)
        self.right = (np.sin(2 * np.pi * 230 * t) * -.2).astype(np.float32)
        self.z = ('note48_v1_rr1.wav', self.left, self.right, 48, 1, 1, 127, 1)

    def tearDown(self):
        self.tmp.cleanup()

    def test_planar_roundtrip_and_auditor(self):
        path = self.root / 'source.FMSI'
        fixture(path, [self.z])
        before = f.sha256_file(path)
        result = f.extract_tree(self.root)
        self.assertEqual(result['wav_count'], 1)
        self.assertEqual(result['files_skipped'], 0)
        z = result['patches'][0]['samples'][0]
        wav = self.root / '_extracted_wav' / z['output_wav']
        sr, data = wavfile.read(wav)
        self.assertEqual(sr, 44100)
        np.testing.assert_array_equal(data[:, 0].view(np.uint32), self.left.view(np.uint32))
        np.testing.assert_array_equal(data[:, 1].view(np.uint32), self.right.view(np.uint32))
        self.assertEqual(before, f.sha256_file(path))
        self.assertEqual(z['output_sha256'], f.sha256_file(wav))
        a = auditor.analyze(wav)
        self.assertEqual(a['channels'], 2)
        self.assertEqual(a['frames'], len(self.left))
        self.assertFalse(a['silent'])

    def test_layers_round_robins_and_nested_path(self):
        nested = self.root / 'library'
        nested.mkdir()
        zones = [(f'../note48_v{v}_rr{rr}.wav', self.left, self.right, 48, v, lo, hi, rr)
                 for v, lo, hi in [(1, 1, 63), (2, 64, 127)] for rr in (1, 2)]
        fixture(nested / 'same.FSMI', zones)
        fixture(self.root / 'same.fmsi', [self.z])
        r = f.extract_tree(self.root)
        self.assertEqual(r['wav_count'], 5)
        self.assertEqual(len(r['patches']), 2)
        patch = next(p for p in r['patches'] if p['zone_count'] == 4)
        self.assertEqual({(z['velocity_min'], z['velocity_max'], z['round_robin']) for z in patch['samples']},
                         {(1, 63, 1), (1, 63, 2), (64, 127, 1), (64, 127, 2)})
        for p in r['patches']:
            for z in p['samples']:
                self.assertNotIn('..', Path(z['output_wav']).parts)
        with self.assertRaisesRegex(ValueError, 'already exists'):
            f.extract_tree(self.root)

    def test_unknown_revision_truncation_and_trailing(self):
        for name, revision, trailing in [('unknown', 5, b''), ('trailing', 4, b'junk')]:
            fixture(self.root / (name + '.fmsi'), [self.z], revision, trailing)
        broken = self.root / 'broken.fmsi'
        fixture(broken, [self.z])
        broken.write_bytes(broken.read_bytes()[:-17])
        r = f.extract_tree(self.root)
        self.assertEqual(r['files_skipped'], 3)
        self.assertEqual(r['wav_count'], 0)
        self.assertEqual(list((self.root / '_extracted_wav').rglob('*.wav')), [])

    def test_nonfinite_rolls_back_entire_patch(self):
        nz = list(self.z)
        nz[0] = 'bad.wav'
        nz[1] = self.left.copy()
        nz[1][0] = np.nan
        fixture(self.root / 'bad.fmsi', [self.z, nz])
        r = f.extract_tree(self.root)
        self.assertEqual(r['files_skipped'], 1)
        self.assertEqual(r['wav_count'], 0)
        self.assertEqual(list((self.root / '_extracted_wav').rglob('*.wav')), [])

    def test_output_name_validation(self):
        fixture(self.root / 'source.fmsi', [self.z])
        with self.assertRaises(ValueError):
            f.extract_tree(self.root, '../scratch')


if __name__ == '__main__':
    unittest.main()
