from pathlib import Path
import json
import tempfile
import unittest

import numpy as np
from scipy.io import wavfile
import auditor as a
import build_kit as b


class KitBuilderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root = self.base / 'BREATHBEAT'
        self.root.mkdir()
        self.reports = self.base / 'BREATHBEAT_audit'
        self.pads = {p['Composer name']: p for p in a.load_map(a.MAP_DEFAULT)['pads']}
        self.paths = []
        for name, freq in [('01/Kick.wav', 70), ('04/Surdo 1 open.wav', 115), ('02/808 Kick.wav', 85)]:
            p = self.root / name
            p.parent.mkdir(exist_ok=True)
            t = np.arange(3200) / 32000
            wavfile.write(p, 32000, (np.sin(2*np.pi*freq*t) * 16000).astype(np.int16))
            self.paths.append(p)
        a.scan(self.root, self.reports, a.MAP_DEFAULT, 8)
        self.destination = self.base / 'BREATHBEAT_Kit_R01'

    def tearDown(self):
        self.tmp.cleanup()

    def row(self, composer, path, **kwargs):
        r = dict.fromkeys(b.FIELDS, '')
        r.update(approve='yes', note=self.pads[composer]['Note'], composer=composer,
                 path=path.relative_to(self.root).as_posix(), sha256=a.sha256_file(path))
        r.update(kwargs)
        return r

    def csv(self, name, rows):
        p = self.base / name
        a.csv_out(p, rows, fields=b.FIELDS)
        return p

    def test_copy_multiple_csvs_and_authoritative_grouping(self):
        x, y, z = self.paths
        before = [a.sha256_file(p) for p in self.paths]
        c1 = self.csv('acoustic.csv', [self.row('kick', x), self.row('e_kick_808', z, approve='')])
        c2 = self.csv('world.csv', [self.row('surdo1_open', y)])
        result = b.build(self.root, self.reports, [c1, c2], self.destination)
        self.assertEqual(len(result), 2)
        self.assertEqual({m['file'] for m in result}, {'Kit_01/036_kick.wav', 'Kit_05/100_surdo1_open.wav'})
        self.assertEqual(len([p for p in self.destination.iterdir() if p.is_dir()]), 8)
        self.assertEqual([a.sha256_file(p) for p in self.paths], before)
        for m in result:
            self.assertEqual(m['sha256'], m['source_sha256'])
            self.assertEqual(a.sha256_file(self.destination / m['file']), m['source_sha256'])
        validation = json.loads((self.destination / 'validation.json').read_text())
        self.assertEqual(len(validation['missing_pads']), 117)
        self.assertFalse(validation['complete'])
        with self.assertRaisesRegex(ValueError, 'must not exist'):
            b.build(self.root, self.reports, [c1, c2], self.destination)
        self.assertEqual(b.next_destination(self.root).name, 'BREATHBEAT_Kit_R02')

    def test_layer_rr_and_exact_hash(self):
        rows = [self.row('kick', self.paths[0], velocity_min='1', velocity_max='63', round_robin='1'),
                self.row('kick', self.paths[2], velocity_min='1', velocity_max='63', round_robin='2'),
                self.row('kick', self.paths[0], velocity_min='64', velocity_max='127', round_robin='1')]
        sel = self.csv('layers.csv', rows)
        m = b.build(self.root, self.reports, [sel], self.destination)
        self.assertEqual(len(m), 3)
        self.assertEqual({x['file'] for x in m}, {'Kit_01/036_kick_v001-063_rr01.wav',
                         'Kit_01/036_kick_v001-063_rr02.wav','Kit_01/036_kick_v064-127_rr01.wav'})

    def test_unapproved_stale_or_duplicate_rejected(self):
        row = self.row('kick', self.paths[0], approve='')
        c1 = self.csv('one.csv', [row])
        with self.assertRaisesRegex(ValueError, 'No approved'):
            b.build(self.root, self.reports, [c1], self.destination)
        row['approve'] = 'yes'
        c1 = self.csv('one.csv', [row])
        c2 = self.csv('two.csv', [row])
        with self.assertRaisesRegex(ValueError, 'Duplicate slot'):
            b.build(self.root, self.reports, [c1, c2], self.destination)
        row['sha256'] = '0' * 64
        c1 = self.csv('one.csv', [row])
        with self.assertRaisesRegex(ValueError, 'changed'):
            b.build(self.root, self.reports, [c1], self.destination)
        self.assertFalse(self.destination.exists())

    def test_copy_mode_refuses_edits_and_prepared_explicit(self):
        c1 = self.csv('one.csv', [self.row('kick', self.paths[0], trim_end_s='.05', gain_db='-3')])
        with self.assertRaisesRegex(ValueError, 'Trim/gain requested'):
            b.build(self.root, self.reports, [c1], self.destination)
        self.assertFalse(self.destination.exists())
        m = b.build(self.root, self.reports, [c1], self.destination, prepare=True)
        output = self.destination / m[0]['file']
        metrics = a.analyze(output)
        self.assertEqual(metrics['sr'], 44100)
        self.assertAlmostEqual(metrics['duration_s'], .05, places=3)
        self.assertNotEqual(m[0]['sha256'], m[0]['source_sha256'])

    def test_licence_and_output_safety(self):
        c1 = self.csv('one.csv', [self.row('kick', self.paths[0])])
        with self.assertRaisesRegex(ValueError, 'Licence blocks'):
            b.build(self.root, self.reports, [c1], self.destination, redistributable=True)
        with self.assertRaises(ValueError):
            b.build(self.root, self.reports, [c1], self.root / 'kit')
        self.assertFalse(self.destination.exists())


if __name__ == '__main__':
    unittest.main()
