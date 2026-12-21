import csv
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import wave

import numpy as np
from scipy.io import wavfile
import auditor as a
from matching import RULES, infer

class AuditorTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.base=Path(self.tmp.name)
        self.root=self.base/'archive';self.root.mkdir()
        self.out=self.base/'audit'
        self.pads=a.load_map(a.MAP_DEFAULT)['pads']
        self.by={p['Composer name']:p for p in self.pads}

    def tearDown(self):self.tmp.cleanup()

    def wav(self,name,freq=120,amplitude=.6,sr=32000):
        target=self.root/name;target.parent.mkdir(parents=True,exist_ok=True)
        t=np.arange(round(sr*.5))/sr
        data=amplitude*np.sin(2*np.pi*freq*t)*np.exp(-8*t)
        data=np.r_[np.zeros(sr//20),data,np.zeros(sr//10)]
        wavfile.write(target,sr,np.rint(data*32767).astype(np.int16))
        return target

    def populate(self):
        p=self.wav('01 Acoustic/Kick.wav',75)
        self.wav('02 Electronic/808 Kick.wav',60)
        self.wav('03 World/Djembe Bass v1 rr1.wav',100)
        self.wav('03 World/Djembe Bass v2 rr1.wav',110,.3)
        self.wav('03 World/Djembe Slap.wav',400)
        self.wav('05 Cuba/CongaHitN1.wav',220)
        self.wav('05 Cuba/CongaHitFM1.wav',280)
        self.wav('04 Brazil/Surdo 1 open rr2.wav',70)
        self.wav('07 Meditation/Tingsha single.wav',1900)
        shutil.copyfile(p,self.root/'01 Acoustic/Kick copy.wav')
        # Distinct container metadata, same decoded signal.
        q=self.root/'01 Acoustic/Kick metadata.wav'
        q.write_bytes(p.read_bytes()+b'JUNK\x04\x00\x00\x00abcd')
        wavfile.write(self.root/'silence.wav',32000,np.zeros(3200,dtype=np.int16))
        wavfile.write(self.root/'clip.wav',32000,np.full(3200,32767,dtype=np.int16))
        (self.root/'bad.wav').write_bytes(b'bad')
        (self.root/'03 World'/'LICENSE.txt').write_text('CC BY 4.0 https://example.org/terms?secret=redact')
        return p

    def do_scan(self,reels=False):
        return a.scan(self.root,self.out,a.MAP_DEFAULT,8,reels)

    def inventory(self):
        return json.loads((self.out/'inventory.json').read_text(encoding='utf-8'))

    def snapshot(self):
        return {p.relative_to(self.root).as_posix():a.sha256_file(p) for p in self.root.rglob('*') if p.is_file()}

    def select(self,composer='kick'):
        pad=self.by[composer]
        rows=a.csv_in(self.out/'selection_template.csv')
        row=next(r for r in rows if r['composer']==composer)
        self.assertEqual(int(row['note']),pad['Note'])
        row['approve']='yes'
        p=self.out/'selections.csv';a.csv_out(p,[row])
        return p,row

    def test_map_contract(self):
        self.assertEqual(len(self.pads),128)
        self.assertEqual({p['Note'] for p in self.pads},set(range(128)))
        self.assertEqual({p['Composer name'] for p in self.pads if p['Load this']!='Spare'},set(RULES))
        self.assertEqual(sum(p['Load this']=='Spare' for p in self.pads),9)

    def test_metrics(self):
        m=a.analyze(self.wav('a.wav',120))
        self.assertEqual(m['sr'],32000)
        self.assertAlmostEqual(m['duration_s'],.65,places=3)
        self.assertAlmostEqual(m['leading_s'],.05,places=2)
        self.assertGreater(m['low_energy_fraction'],.8)
        self.assertTrue(100<m['pitch_candidate_hz']<140)
        self.assertEqual(m['clip_samples'],0)
        self.assertFalse(m['silent'])

    def test_scan_cache_provenance_duplicates(self):
        self.populate();before=self.snapshot()
        summary=self.do_scan()
        self.assertEqual(summary['audio_files'],14)
        self.assertEqual(summary['errors'],1)
        self.assertEqual(summary['analysed'],13)
        self.assertEqual(summary['spare_slots'],9)
        items={x['path']:x for x in self.inventory()}
        self.assertTrue(items['silence.wav']['silent'])
        self.assertGreater(items['clip.wav']['clip_samples'],0)
        self.assertEqual(items['03 World/Djembe Bass v1 rr1.wav']['licence_status'],'review')
        self.assertEqual(items['01 Acoustic/Kick.wav']['licence_status'],'unknown')
        docs=json.loads((self.out/'provenance_documents.json').read_text())
        self.assertEqual(docs[0]['urls'],['https://example.org/terms'])
        dup=json.loads((self.out/'duplicate_review.json').read_text())
        self.assertTrue(any(d['kind']=='identical_file' for d in dup))
        self.assertTrue(any(d['kind']=='identical_decoded_pcm' and len(d['paths'])==3 for d in dup))
        second=self.do_scan()
        self.assertEqual(second['cache_hits'],13)
        self.assertEqual(before,self.snapshot())
        self.assertFalse(any(p.suffix.lower() in a.AUDIO_EXT for p in (self.out/'share_reports').rglob('*')))

    def test_matching_and_reels(self):
        self.populate();before=self.snapshot();self.do_scan(True)
        rows=json.loads((self.out/'candidates.json').read_text())
        def first(k):return next(x for x in rows if x['composer']==k)
        self.assertIn('01 Acoustic',first('kick')['path'])
        self.assertIn('808',first('e_kick_808')['path'])
        self.assertIn('Bass',first('djembe_bass')['path'])
        self.assertIn('HitN',first('conga_open')['path'])
        self.assertIn('HitFM',first('conga_muted')['path'])
        self.assertFalse(any(x['composer']=='surdo2_open' for x in rows))
        reels=json.loads((self.out/'audition_index.json').read_text())
        file=self.out/reels['kick']['wav']
        with wave.open(str(file),'rb') as w:
            self.assertEqual(w.getframerate(),44100);self.assertEqual(w.getsampwidth(),3);self.assertEqual(w.getnchannels(),2)
        self.assertLessEqual(a.analyze(file)['peak_dbfs'],-1.98)
        self.assertEqual(before,self.snapshot())
        self.assertIn('Matched-level audition',(self.out/'review.html').read_text())

    def test_export_and_licence_gate(self):
        self.populate();self.do_scan();before=self.snapshot()
        selection,row=self.select()
        dest=self.base/'export'
        with self.assertRaisesRegex(ValueError,'Licence blocks'):a.export(self.root,self.out,selection,dest,True)
        self.assertFalse(dest.exists())
        a.csv_out(self.out/'licence_decisions.csv',[{'scope':'01 Acoustic','status':'redistributable','licence':'Synthetic test','evidence':'Test fixture','reviewer':'Test','reviewed_date':'2026-12-21'}])
        manifest=a.export(self.root,self.out,selection,dest,True)
        self.assertEqual(len(manifest),1)
        with wave.open(str(dest/manifest[0]['file']),'rb') as w:
            self.assertEqual(w.getframerate(),44100);self.assertEqual(w.getsampwidth(),3)
        self.assertEqual(before,self.snapshot())
        self.assertFalse(json.loads((dest/'validation.json').read_text())['complete'])
        with self.assertRaisesRegex(ValueError,'must not exist'):a.export(self.root,self.out,selection,dest)

    def test_selection_rejection(self):
        source=self.populate();self.do_scan();selection,row=self.select()
        row['velocity_min']='20';a.csv_out(selection,[row])
        with self.assertRaisesRegex(ValueError,'Incomplete velocity'):a.approved_rows(self.root,self.out,selection)
        row['velocity_min']='1';row['round_robin']='2';a.csv_out(selection,[row])
        with self.assertRaisesRegex(ValueError,'contiguous'):a.approved_rows(self.root,self.out,selection)
        row['round_robin']='1';a.csv_out(selection,[row])
        (self.root/row['path']).write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'changed'):a.approved_rows(self.root,self.out,selection)

    def test_cache_connection_closed(self):
        self.wav('kick.wav')
        connections=[]
        original=sqlite3.connect
        def tracked(*args,**kwargs):
            connection=original(*args,**kwargs)
            connections.append(connection)
            return connection
        with patch.object(a.sqlite3,'connect',side_effect=tracked):
            self.do_scan()
            self.do_scan()
        self.assertEqual(len(connections),2)
        for connection in connections:
            with self.assertRaises(sqlite3.ProgrammingError):
                connection.execute('SELECT 1')
        # The cache can be moved after both runs without relying on process exit.
        cache=self.out/'cache.sqlite3'
        cache.rename(self.out/'cache-released.sqlite3')

    def test_archive_label_regressions(self):
        for name in ('04/BRAZILPERC/SOURDO1_HI.AIF.wav','04/BRAZILPERC/SOURDOCHOKE_HI.AIF.wav','04/BRAZILPERC/SOURDO2_HI.AIF.wav','05/WorldPercussion/samples/Claves/01.wav','05/WorldPercussion/samples/Maracas/01_01.wav','07/wood_click_pp_rr1.wav','03/Talking drum/talkingdrum_hi_1.wav','03/Talking drum/talkingdrum_lo_1.wav','01/Kick/Kick 1.wav','01/Hi Hat/Hi Hat Bell 1.wav','01/Snare Off/Snare Off 1.wav','01/Snare On/Snare 1.wav'):
            self.wav(name)
        self.do_scan()
        rows=json.loads((self.out/'candidates.json').read_text(encoding='utf-8'))
        by={r['composer']:r for r in rows if r['rank']==1}
        for key,part in [('surdo1_open','SOURDO1'),('surdo1_muted','SOURDOCHOKE'),('surdo2_open','SOURDO2'),('clave','Claves'),('maracas','Maracas'),('tick','wood_click'),('talking_high','hi_1'),('talking_low','lo_1'),('snare','Snare On')]:
            self.assertIn(part,by[key]['path'])
        for key in ('surdo3_open','e_kick_808','e_kick_909','bell_high','bell_low'):
            self.assertNotIn(key,by)

    def test_output_safety(self):
        self.wav('kick.wav');p=self.root/'forbidden'
        with self.assertRaises(ValueError):a.scan(self.root,p,a.MAP_DEFAULT,8)
        p=self.base/'other';p.mkdir();(p/'precious.txt').write_text('keep')
        with self.assertRaises(ValueError):a.scan(self.root,p,a.MAP_DEFAULT,8)
        self.assertEqual((p/'precious.txt').read_text(),'keep')
        with self.assertRaises(ValueError):a.safe_source(self.root,'../other/precious.txt')

if __name__=='__main__':unittest.main(verbosity=2)
