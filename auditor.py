#!/usr/bin/env python3
"""BreathBeat offline sample auditor. Originals are opened read-only."""
from __future__ import annotations
import argparse
import csv
from collections import defaultdict, Counter
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hashlib
import html
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import sys
import tempfile
import wave
from urllib.parse import urlsplit, urlunsplit

import numpy as np
from scipy import signal, spatial
from scipy.io import wavfile
from matching import RULES, norm, any_of, infer

VERSION = '1.0.2'
# Acoustic metrics are unchanged since 1.0.0. Reuse existing content-hash measurements.
METRICS_VERSION = '1.0.0'
HERE = Path(__file__).resolve().parent
AUDIO_EXT = {'.wav','.wave','.flac','.aif','.aiff','.ogg','.mp3','.au','.caf','.m4a','.w64'}
LICENSE_STATES = {'unknown','review','private_use_only','music_only','redistributable','restricted'}
BLOCK = 65536
SR_OUT = 44100
MAP_DEFAULT = HERE/'pad_map.json'

def sha256_file(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1<<20),b''): h.update(b)
    return h.hexdigest()

def db(x):
    return float(20*np.log10(max(float(x),1e-8)))

def r(x,n=6): return round(float(x),n)

def dump_json(p,obj):
    p.parent.mkdir(parents=True,exist_ok=True)
    tmp=p.with_name(p.name+'.tmp')
    tmp.write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    tmp.replace(p)

def csv_out(p,rows,fields=None,excel_safe=True):
    p.parent.mkdir(parents=True,exist_ok=True)
    fields=fields or list(dict.fromkeys(k for row in rows for k in row))
    tmp=p.with_name(p.name+'.tmp')
    with tmp.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore')
        w.writeheader()
        for row in rows:
            out={}
            for k,v in row.items():
                if isinstance(v,(list,dict)): v=json.dumps(v,ensure_ascii=False)
                # Prevent formula execution when opening untrusted sample filenames in Excel.
                if excel_safe and isinstance(v,str) and v[:1] in ('=','+','-','@','\t','\r'): v="'"+v
                out[k]=v
            w.writerow(out)
    tmp.replace(p)

def csv_in(p):
    with p.open(encoding='utf-8-sig',newline='') as f: return list(csv.DictReader(f))

def contained(p,root):
    return p==root or root in p.parents

def safe_source(root,rel):
    raw=PurePosixPath(rel)
    if raw.is_absolute() or any(x in ('..','.') for x in raw.parts) or '\\' in rel or ':' in rel:
        raise ValueError('unsafe relative source path: '+rel)
    p=root.joinpath(*raw.parts)
    if not contained(p.resolve(),root) or p.is_symlink() or not p.is_file():
        raise ValueError('missing or unsafe source: '+rel)
    return p

def check_separate(root,out):
    if contained(out,root) or contained(root,out):
        raise ValueError('Choose an output directory separate from the archive (not inside it or its parent).')
    if not root.is_dir(): raise ValueError('Archive directory does not exist.')

def load_map(p):
    data=json.loads(p.read_text(encoding='utf-8'))
    pads=data['pads']
    if len(pads)!=128 or {x['Note'] for x in pads}!=set(range(128)) or len({x['Composer name'] for x in pads})!=128:
        raise ValueError('Pad contract must contain each MIDI note 0–127 exactly once and unique composer names.')
    if any(not re.fullmatch(r'[a-zA-Z0-9_]+',x['Composer name']) for x in pads):
        raise ValueError('Invalid composer identifier.')
    return data

def wav_float(a):
    if a.dtype.kind=='f': return np.asarray(a,dtype=np.float32)
    if a.dtype.kind=='u': return ((a.astype(np.float64)-2**(a.dtype.itemsize*8-1))/2**(a.dtype.itemsize*8-1)).astype(np.float32)
    return (a.astype(np.float64)/2**(a.dtype.itemsize*8-1)).astype(np.float32)

@contextmanager
def reader(p):
    # SoundFile decodes WAV/FLAC/AIFF and more where libsndfile supports them.
    # SciPy fallback ensures WAV processing remains available.
    try:
        import soundfile as sf
    except ImportError:
        sf=None
    if sf:
        try: f=sf.SoundFile(str(p))
        except Exception: f=None
        if f is not None:
            with f:
                yield {'sr':f.samplerate,'frames':len(f),'channels':f.channels,'format':f.format,'subtype':f.subtype,'decoder':'soundfile'}, lambda start,count: (f.seek(start),f.read(count,dtype='float32',always_2d=True))[1]
            return
    if p.suffix.lower() not in ('.wav','.wave','.w64'):
        raise ValueError('Format unsupported by installed decoders. Install soundfile or convert a local copy to WAV.')
    try: sr,a=wavfile.read(p,mmap=True)
    except ValueError: sr,a=wavfile.read(p,mmap=False)
    if a.ndim==1: a=a[:,None]
    yield {'sr':int(sr),'frames':len(a),'channels':a.shape[1],'format':'WAV','subtype':str(a.dtype),'decoder':'scipy'},lambda start,count:wav_float(a[start:start+count])

def spectrum(x,sr):
    if len(x)<16 or np.max(np.abs(x))<1e-8: return {}
    # Welch average over at most 12 seconds rather than pretending to analyse every instant.
    f,p=signal.welch(x,fs=sr,nperseg=min(len(x),4096))
    p=np.maximum(p,0); total=float(p.sum())
    if total<1e-20:return {}
    centroid=float(np.sum(f*p)/total)
    edges=[0,80,160,320,640,1280,2560,5120,10000,float('inf')]
    bands=[float(p[(f>=a)&(f<b)].sum()/total) for a,b in zip(edges,edges[1:])]
    # Rough pitch candidate: only emit when autocorrelation has a prominent periodic peak.
    # Pitches in inharmonic percussion are not a reliable tuning measurement.
    seg=x[:min(len(x),sr//2)]
    seg=seg-np.mean(seg)
    f0=None; confidence=None
    if len(seg)>sr/30 and np.any(seg):
        ac=signal.correlate(seg,seg,mode='full',method='fft')[len(seg)-1:]
        ac=ac/max(float(ac[0]),1e-20)
        lo=max(1,sr//2000); hi=min(len(ac)-1,sr//30)
        peaks,_=signal.find_peaks(ac[lo:hi])
        if len(peaks):
            i=int(peaks[np.argmax(ac[peaks+lo])]+lo); c=float(ac[i])
            if c>.45:
                f0=r(sr/i,2); confidence=r(c,3)
    return {'centroid_hz':r(centroid,2),'low_energy_fraction':r(float(p[f<200].sum()/total)),
            'spectral_bands': [r(b) for b in bands], 'pitch_candidate_hz':f0,'pitch_periodicity':confidence}

def analyze(p):
    with reader(p) as (info,read):
        sr,frames,ch=info['sr'],info['frames'],info['channels']
        if sr<=0 or frames<=0 or ch<=0: raise ValueError('Empty audio or invalid format')
        # Full-file streaming metrics, PCM hash and 10 ms energy envelope.
        step=max(1,round(sr*.01)); block=max(step,(BLOCK//step)*step)
        energy=[]; env_peak=[]; total=0.; peak=0.; clip=0; invalid=0; pcm=hashlib.sha256(f'{sr}:{ch}:{frames}:'.encode())
        sums=np.zeros(ch); sq=np.zeros(ch); stereo_cross=0.; processed=0
        for start in range(0,frames,block):
            a=read(start,min(block,frames-start))
            if a.shape!=(min(block,frames-start),ch): raise ValueError('Unexpected decoder frame count')
            invalid+=int(np.count_nonzero(~np.isfinite(a)))
            a=np.nan_to_num(a,nan=0,posinf=0,neginf=0)
            pcm.update(np.ascontiguousarray(a,dtype='<f4').tobytes())
            abs_a=np.abs(a); peak=max(peak,float(abs_a.max()));clip+=int(np.count_nonzero(abs_a>=.999))
            b=a.astype(np.float64); total+=float(np.sum(b*b)); sums+=b.sum(axis=0);sq+=(b*b).sum(axis=0)
            if ch==2: stereo_cross+=float(np.sum(b[:,0]*b[:,1]))
            full=(len(a)//step)*step
            if full:
                chunks=b[:full].reshape(-1,step,ch)
                energy.extend(np.sqrt(np.mean(chunks*chunks,axis=(1,2))).tolist())
                env_peak.extend(np.max(np.abs(chunks),axis=(1,2)).tolist())
            if full<len(a):
                energy.append(float(np.sqrt(np.mean(b[full:]**2))));env_peak.append(float(np.max(np.abs(b[full:]))))
            processed+=len(a)
        env=np.array(energy); emax=float(env.max()); threshold=max(emax*10**(-45/20),10**(-75/20))
        active=np.flatnonzero(env>=threshold)
        silent=not len(active)
        first,last=(int(active[0]),int(active[-1])) if not silent else (0,0)
        peak_i=int(np.argmax(env))
        leading=first*step/sr if not silent else frames/sr
        active_end=min(frames,(last+1)*step)/sr if not silent else leading
        active_duration=max(0,active_end-leading)
        attack=max(0,(peak_i-first)*step/sr) if not silent else 0
        decay=max(0,active_end-(peak_i*step/sr)) if not silent else 0
        active_rms=float(np.sqrt(np.mean(env[first:last+1]**2))) if not silent else 0
        inactive=np.concatenate((env[:first],env[last+1:])) if not silent else env
        noise=db(np.median(inactive)) if len(inactive)>=3 else None
        # Onset estimate, not an articulation classifier.
        novelty=np.maximum(0,np.diff(np.r_[0,env]))
        onset_idx,_=signal.find_peaks(np.r_[0,novelty,0],height=max(emax*.09,1e-6),distance=max(1,int(.08*sr/step)))
        start_frame=min(frames-1,first*step)
        # Energy spectrum of first active window, or 12 seconds around the principal peak.
        if active_duration>12: start_frame=max(start_frame,peak_i*step-sr)
        sample=read(start_frame,min(sr*12,frames-start_frame))
        sample=np.nan_to_num(sample,nan=0,posinf=0,neginf=0)
        # use the most energetic channel to avoid anti-phase cancellation
        x=sample[:,int(np.argmax(np.mean(sample.astype(float)**2,axis=0)))]
        spec=spectrum(x,sr)
        # Coarse envelope and spectral signature for NEAR-duplicate review only.
        active_env=env[first:last+1] if not silent else np.zeros(1)
        shape=np.interp(np.linspace(0,max(0,len(active_env)-1),24),np.arange(len(active_env)),active_env)/max(emax,1e-8)
        corr=None; balance=None
        if ch==2:
            var=sq-sums*sums/processed
            if min(var)>1e-20:
                corr=r(np.clip((stereo_cross-sums[0]*sums[1]/processed)/np.sqrt(var[0]*var[1]),-1,1))
            balance=r(db(np.sqrt(sq[0]/processed))-db(np.sqrt(sq[1]/processed)),3)
        warnings=[]
        if silent:warnings.append('silent')
        if invalid:warnings.append('nonfinite_audio')
        if clip:warnings.append('near_full_scale_samples')
        if leading>.2:warnings.append('leading_silence')
        if ch>2:warnings.append('multichannel')
        if corr is not None and corr<-.5:warnings.append('negative_stereo_correlation')
        if frames/sr>45:warnings.append('long_recording')
        return {**info,'duration_s':r(frames/sr),'peak_dbfs':r(db(peak),3),'rms_dbfs':r(db(np.sqrt(total/(frames*ch))),3),
                'active_rms_dbfs':r(db(active_rms),3),'crest_db':r(db(peak)-db(active_rms),3),
                'clip_samples':clip,'clip_fraction':r(clip/(frames*ch),8),'invalid_samples':invalid,
                'active_duration_s':r(active_duration),'leading_s':r(leading),'trailing_s':r(max(0,frames/sr-active_end)),
                'attack_s':r(attack),'decay_s':r(decay),'noise_floor_proxy_dbfs':None if noise is None else r(noise,3),
                'onset_estimate':int(len(onset_idx)),'silent':silent,'stereo_correlation':corr,'stereo_balance_db':balance,
                'pcm_sha256':pcm.hexdigest(),'envelope_signature':[r(z) for z in shape],'flags':warnings,**spec}

def walk(root):
    for d,dirs,files in os.walk(root,followlinks=False):
        dirs[:]=sorted(x for x in dirs if x not in ('.git','__MACOSX','.venv') and not (Path(d)/x).is_symlink() and not getattr(Path(d)/x,'is_junction',lambda:False)())
        for name in sorted(files):
            p=Path(d)/name
            if not p.is_symlink() and contained(p.resolve(),root):
                yield p

def gather_docs(root,paths):
    docs=[]
    for p in paths:
        n=p.name.lower()
        if not (re.search(r'licen[cs]e|copying|copyright|terms|readme|credit|attribution|\.sfz$',n)):continue
        rel=p.relative_to(root).as_posix()
        try: digest=sha256_file(p); size=p.stat().st_size
        except OSError as exc:
            docs.append({'path':rel,'type':'unreadable','error':str(exc),'hints':[]});continue
        row={'path':rel,'sha256':digest,'size_bytes':size,
             'type':'sfz' if p.suffix.lower()=='.sfz' else 'licence_or_readme','hints':[]}
        if p.suffix.lower() in ('.txt','.md','.rst','.html','.sfz','') and p.stat().st_size<2_000_000:
            s=p.read_text(encoding='utf-8',errors='replace')
            row['hints']=[x for x,pat in [('CC0',r'\bcc\s*0\b|creative commons zero'),('CC BY',r'\bcc[ -]?by\b|creative commons attribution'),('noncommercial',r'non.?commercial|cc.by.nc'),('royalty-free',r'royalty.?free'),('redistribution',r'redistribut'),('public domain',r'public domain')] if re.search(pat,s,re.I)]
            urls=list(dict.fromkeys(re.findall(r'https?://[^\s<>"\)]+',s)))
            public=[]
            for url in urls:
                try:
                    u=urlsplit(url)
                    if u.hostname and not u.username and not u.password:
                        public.append(urlunsplit((u.scheme,u.netloc,u.path,'','')))
                except ValueError:pass
            row['urls']=list(dict.fromkeys(public))[:20]
        docs.append(row)
    return docs

def license_rules(p):
    if not p.exists():return []
    rows=csv_in(p)
    seen=set()
    for row in rows:
        scope=row.get('scope','').strip().strip('/')
        parts=PurePosixPath(scope).parts
        if not scope or '\\' in scope or ':' in scope or '..' in parts or scope in seen: raise ValueError('Invalid/duplicate licence scope: '+scope)
        seen.add(scope)
        status=row.get('status','').strip().lower()
        if status not in LICENSE_STATES: raise ValueError('Invalid licence status: '+status)
        if status=='redistributable' and not all(row.get(k,'').strip() for k in ('licence','evidence','reviewer','reviewed_date')):
            raise ValueError('Redistributable requires licence, evidence, reviewer and reviewed_date: '+scope)
        row['scope']=scope;row['status']=status
    return sorted(rows,key=lambda x:len(x['scope']),reverse=True)

def provenance(rel,docs,rules):
    parent=PurePosixPath(rel).parent
    ancestors=set(parent.parents)|{parent}
    # Include only same/ancestor folder docs, not unrelated sibling pack licences.
    associated=[d['path'] for d in docs if d['type']!='sfz' and PurePosixPath(d['path']).parent in ancestors]
    match=next((x for x in rules if x['scope']=='.' or rel==x['scope'] or rel.startswith(x['scope']+'/')),None)
    return {'licence_status':match['status'] if match else ('review' if associated else 'unknown'),
            'licence':match.get('licence','') if match else '',
            'licence_scope':match['scope'] if match else '',
            'licence_evidence':match.get('evidence','') if match else '',
            'licence_reviewer':match.get('reviewer','') if match else '',
            'licence_reviewed_date':match.get('reviewed_date','') if match else '',
            'licence_docs':associated}

def duplicates(items):
    result=[]
    byte_groups=defaultdict(list); pcm_groups=defaultdict(list)
    for a in items:
        byte_groups[a['sha256']].append(a['path'])
        pcm_groups[a['pcm_sha256']].append(a['path'])
    for kind,groups in [('identical_file',byte_groups),('identical_decoded_pcm',pcm_groups)]:
        for h,ps in groups.items():
            if len(ps)>1:result.append({'kind':kind,'hash':h,'paths':ps})
    # Efficient nearest-neighbour search, no O(n^2) all-pairs comparison.
    valid=[a for a in items if not a['silent'] and a.get('spectral_bands') and a['active_duration_s']<=20]
    if len(valid)>1:
        vec=np.array([a['envelope_signature']+list(np.sqrt(a['spectral_bands']))+[math.log(max(.01,a['active_duration_s']))] for a in valid])
        tree=spatial.cKDTree(vec); k=min(7,len(valid)); distances,idx=tree.query(vec,k=k)
        seen=set()
        for i in range(len(valid)):
            for dist,j in zip(distances[i],idx[i]):
                j=int(j)
                if j==i or not np.isfinite(dist) or dist>.13:continue
                pair=tuple(sorted((i,j)))
                if pair in seen:continue
                seen.add(pair)
                a,b=valid[i],valid[j]
                if a['pcm_sha256']==b['pcm_sha256']:continue
                ratio=a['active_duration_s']/max(b['active_duration_s'],.001)
                if .95<=ratio<=1.05:
                    result.append({'kind':'similarity_review','distance':r(dist),'paths':[a['path'],b['path']]})
    return result

def sample_hints(stem):
    text=norm(stem)
    v=re.search(r'(?:^| )v(?:l)? (\d+)(?: |$)',text)
    rr=re.search(r'(?:^| )rr (\d+)(?: |$)',text)
    dyn=re.search(r'(?:^| )(ppp|pp|p|mp|mf|f|ff|fff)(?: |$)',text)
    return {'velocity_label':('v'+v.group(1)) if v else (dyn.group(1) if dyn else ''),
            'round_robin_label':rr.group(1) if rr else '', 'loop_label':any_of(text,'loop|loops|phrase|groove|ensemble|improv|improvisation')}

def shortlist(pads,items,top):
    result=[]; coverage=[]
    for pad in pads:
        key=pad['Composer name']; note=pad['Note']
        if pad['Load this']=='Spare':
            coverage.append({'note':note,'composer':key,'sound':pad['Load this'],'group':pad['Group'],'status':'spare','candidate_count':0,'shortlisted':0})
            continue
        ranked=[]
        for a in items:
            if a['invalid_samples']:continue
            ans=infer(a,pad)
            if ans:
                score,conf,reasons=ans
                ranked.append((score,conf,reasons,a))
        ranked.sort(key=lambda q:(-q[0],q[3]['licence_status']!='redistributable',q[3]['path'].casefold()))
        # Keep different recordings and, when possible, distinct labelled layers/round robins.
        unique=[]; audio_seen=set()
        for q in ranked:
            h=q[3]['pcm_sha256']
            if h not in audio_seen:
                unique.append(q);audio_seen.add(h)
        count=len(unique)
        chosen=unique[:1]
        labels={(q[3]['velocity_label'],q[3]['round_robin_label']) for q in chosen}
        if unique:
            for q in unique[1:]:
                label=(q[3]['velocity_label'],q[3]['round_robin_label'])
                if len(chosen)>=top:break
                if any(label) and label not in labels and q[0]>=unique[0][0]-12:
                    chosen.append(q);labels.add(label)
        chosen_ids={q[3]['pcm_sha256'] for q in chosen}
        chosen.extend(q for q in unique if q[3]['pcm_sha256'] not in chosen_ids)
        chosen=chosen[:top]
        for i,(score,conf,why,a) in enumerate(chosen,1):
            result.append({'note':note,'composer':key,'sound':pad['Load this'],'group':pad['Group'],'rank':i,'score':score,'confidence':conf,'reasons':why,
                           'path':a['path'],'sha256':a['sha256'],'pcm_sha256':a['pcm_sha256'],'duration_s':a['duration_s'],
                           'active_rms_dbfs':a['active_rms_dbfs'],'peak_dbfs':a['peak_dbfs'],'velocity_label':a['velocity_label'],'round_robin_label':a['round_robin_label'],
                           'licence_status':a['licence_status'],'flags':a['flags']})
        status='missing' if not chosen else ('candidate(s), confirm by ear' if chosen[0][1]=='strong metadata' else 'weak/ambiguous evidence, review')
        coverage.append({'note':note,'composer':key,'sound':pad['Load this'],'group':pad['Group'],'status':status,'candidate_count':count,'shortlisted':len(chosen)})
    return result,coverage

def write_html(out,summary,coverage,cands,reels=None):
    e=lambda x:html.escape(str(x),quote=True)
    grouped=defaultdict(list)
    for c in cands:grouped[c['composer']].append(c)
    links=reels or {}
    parts=['<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>BreathBeat sample audit</title>',
           '<style>body{font:15px system-ui;margin:0;background:#101820;color:#e6edf1}main{max-width:1150px;margin:auto;padding:28px}h1{font-size:32px}h2{font-size:19px;margin:0}p{color:#bac8d0}a{color:#8de2cf}section{border:1px solid #40535f;border-radius:10px;padding:16px;margin:12px 0}summary{cursor:pointer;display:flex;gap:14px;align-items:center;flex-wrap:wrap}summary strong{color:#8de2cf}table{width:100%;border-collapse:collapse;font-size:13px}td,th{text-align:left;border-bottom:1px solid #394954;padding:9px 6px;overflow-wrap:anywhere}td:first-child{width:42%}input,select{background:#24323d;color:#fff;border:1px solid #57707a;padding:9px;border-radius:6px}audio{width:min(100%,480px)}.status{color:#ffd08b}.stats{display:flex;gap:12px;flex-wrap:wrap}.stat{padding:13px 20px;background:#20303a;border-radius:9px}small{color:#bac8d0}</style><main>',
           '<h1>BreathBeat sample audit</h1><p>Local review only. Scores are metadata-led suggestions, not artistic approvals. No originals changed.</p><div class="stats">']
    for label,k in [('Audio files','audio_files'),('Analysed','analysed'),('Errors','errors'),('Slots with candidates','slots_with_candidates'),('Missing slots','missing_slots')]:
        parts.append(f'<div class="stat"><strong>{e(summary[k])}</strong><br><small>{label}</small></div>')
    parts+=['</div><p><a href="inventory.csv">Inventory CSV</a> · <a href="candidates.csv">Candidates CSV</a> · <a href="coverage.csv">Coverage CSV</a> · <a href="licence_review.csv">Licence review CSV</a> · <a href="selection_template.csv">Selection template</a></p>',
            '<label>Filter pads <input id="q" placeholder="Instrument or MIDI number"></label> <label>Group <select id="g"><option value="">All groups</option>']
    for i in range(1,9):parts.append(f'<option>{i}</option>')
    parts.append('</select></label>')
    for row in coverage:
        key=row['composer']; recs=grouped[key]; attrs=e(f"{row['note']} {key} {row['sound']} {row['status']}")
        parts.append(f'<section data-search="{attrs.lower()}" data-group="{row["group"]}"><details><summary><strong>{row["note"]:03}</strong><h2>{e(row["sound"])}</h2><span>Group {row["group"]}</span><span class="status">{e(row["status"])}</span><small>{row["candidate_count"]} unique candidates</small></summary>')
        if key in links:
            parts.append(f'<p>Matched-level audition: <a href="{e(links[key]["index"])}">sequence and timestamps</a></p><audio controls preload="none" src="{e(links[key]["wav"])}"></audio>')
        if recs:
            parts.append('<table><thead><tr><th>Candidate</th><th>Score / evidence</th><th>Duration / layer</th><th>Licence / flags</th></tr></thead><tbody>')
            for c in recs:
                parts.append(f'<tr><td>{c["rank"]}. {e(c["path"])}</td><td>{c["score"]} — {e(c["confidence"])}<br><small>{e(c["reasons"])}</small></td><td>{c["duration_s"]:.2f}s<br>{e(c["velocity_label"])} RR {e(c["round_robin_label"])}</td><td>{e(c["licence_status"])}<br><small>{e(", ".join(c["flags"]))}</small></td></tr>')
            parts.append('</tbody></table>')
        parts.append('</details></section>')
    parts.append("""<script>const q=document.getElementById('q'),g=document.getElementById('g');function filter(){document.querySelectorAll('section').forEach(s=>s.hidden=!(s.dataset.search.includes(q.value.toLowerCase())&&(!g.value||s.dataset.group===g.value)))}q.addEventListener('input',filter);g.addEventListener('change',filter);</script></main></html>""")
    (out/'review.html').write_text('\n'.join(parts),encoding='utf-8')

def scan(root,out,map_path,top,make_reels=False):
    root=root.resolve();out=out.resolve();check_separate(root,out)
    marker=out/'.breathbeat-audit.json'
    if out.exists() and any(out.iterdir()):
        if not marker.is_file():raise ValueError('Nonempty output is not a BreathBeat audit directory; choose a new output.')
        if json.loads(marker.read_text(encoding='utf-8')).get('archive')!=str(root):raise ValueError('Audit directory belongs to a different archive.')
        if any(p.is_symlink() or getattr(p,'is_junction',lambda:False)() for p in out.rglob('*')):raise ValueError('Audit directory contains links; choose a clean output.')
    out.mkdir(parents=True,exist_ok=True)
    dump_json(marker,{'archive':str(root)})
    map_data=load_map(map_path);pads=map_data['pads']
    paths=list(walk(root)); audio=[p for p in paths if p.suffix.lower() in AUDIO_EXT]
    docs=gather_docs(root,paths)
    rulefile=out/'licence_decisions.csv'
    if not rulefile.exists():
        csv_out(rulefile,[],['scope','status','licence','evidence','reviewer','reviewed_date','notes'])
    rules=license_rules(rulefile)
    items=[];errors=[];cached=0
    print(f'Found {len(audio)} audio files. Analysing locally...',flush=True)
    # SQLite's connection context manager commits/rolls back but does not close.
    # Explicit closure is required for Windows to release the database file handle.
    with closing(sqlite3.connect(out/'cache.sqlite3')) as con, con:
        con.execute('CREATE TABLE IF NOT EXISTS analysis (sha TEXT, version TEXT, metrics TEXT, PRIMARY KEY(sha,version))')
        for i,p in enumerate(audio,1):
            rel=p.relative_to(root).as_posix()
            try:
                h=sha256_file(p);old=con.execute('SELECT metrics FROM analysis WHERE sha=? AND version=?',(h,METRICS_VERSION)).fetchone()
                if old:
                    a=json.loads(old[0]);cached+=1
                else:
                    a=analyze(p)
                    if sha256_file(p)!=h:raise ValueError('Source changed while analysing; rescan.')
                    con.execute('INSERT OR REPLACE INTO analysis VALUES (?,?,?)',(h,METRICS_VERSION,json.dumps(a,allow_nan=False)));con.commit()
                a={**a,'path':rel,'stem':p.stem,'parent':PurePosixPath(rel).parent.as_posix(),
                   'size_bytes':p.stat().st_size,'sha256':h,**sample_hints(p.stem),**provenance(rel,docs,rules)}
                items.append(a)
            except Exception as exc:errors.append({'path':rel,'error':str(exc)})
            if i%50==0 or i==len(audio):print(f'{i}/{len(audio)} analysed; {len(errors)} errors; {cached} cache hits',flush=True)
    exact=duplicates(items)
    cands,coverage=shortlist(pads,items,top)
    summary={'version':VERSION,'created_utc':datetime.now(timezone.utc).isoformat(),'map_source_sha256':map_data.get('source_sha256'),
             'audio_files':len(audio),'analysed':len(items),'errors':len(errors),'cache_hits':cached,'source_bytes':sum(a['size_bytes'] for a in items),
             'slots_with_candidates':sum(row['shortlisted']>0 for row in coverage),'missing_slots':sum(row['status']=='missing' for row in coverage),
             'spare_slots':sum(row['status']=='spare' for row in coverage),'duplicate_groups':sum(x['kind']!='similarity_review' for x in exact),
             'near_duplicate_pairs':sum(x['kind']=='similarity_review' for x in exact),'licence_counts':dict(Counter(a['licence_status'] for a in items))}
    dump_json(out/'summary.json',summary);dump_json(out/'inventory.json',items);dump_json(out/'candidates.json',cands)
    dump_json(out/'duplicate_review.json',exact);dump_json(out/'provenance_documents.json',docs);dump_json(out/'pad_map_snapshot.json',map_data)
    csv_out(out/'inventory.csv',items,fields=[k for k in dict.fromkeys(k for a in items for k in a) if k not in ('envelope_signature','spectral_bands') ] or ['path','sha256'])
    csv_out(out/'candidates.csv',cands,fields=list(cands[0]) if cands else ['note','composer','path','score','confidence'])
    csv_out(out/'coverage.csv',coverage)
    csv_out(out/'errors.csv',errors,['path','error'])
    csv_out(out/'duplicate_review.csv',exact,['kind','hash','distance','paths'])
    csv_out(out/'licence_review.csv',[{k:a[k] for k in ('path','sha256','licence_status','licence','licence_scope','licence_evidence','licence_reviewer','licence_reviewed_date','licence_docs')} for a in items],
            ['path','sha256','licence_status','licence','licence_scope','licence_evidence','licence_reviewer','licence_reviewed_date','licence_docs'])
    # Snapshot suggested selections, never overwrite the user's separate decisions file.
    template=[{'approve':'','note':c['note'],'composer':c['composer'],'path':c['path'],'sha256':c['sha256'],'velocity_min':'','velocity_max':'','round_robin':'','trim_start_s':'','trim_end_s':'','gain_db':'0','notes':''} for c in cands]
    csv_out(out/'selection_template.csv',template,['approve','note','composer','path','sha256','velocity_min','velocity_max','round_robin','trim_start_s','trim_end_s','gain_db','notes'])
    selected_paths={c['path'] for c in cands}
    csv_out(out/'not_shortlisted_review.csv',[{'path':a['path'],'sha256':a['sha256'],'flags':a['flags'],'licence_status':a['licence_status']} for a in items if a['path'] not in selected_paths],['path','sha256','flags','licence_status'])
    scopes=defaultdict(list)
    for a in items:
        nearest=max(a['licence_docs'],key=lambda x:len(PurePosixPath(x).parent.parts),default=None)
        scope=PurePosixPath(nearest).parent.as_posix() if nearest else (PurePosixPath(a['path']).parts[0] if '/' in a['path'] else '.')
        scopes[scope].append(a)
    csv_out(out/'licence_scope_review.csv',[{'scope_suggestion':scope,'file_count':len(rows),'statuses':dict(Counter(a['licence_status'] for a in rows)),'licence_docs':sorted({d for a in rows for d in a['licence_docs']})} for scope,rows in sorted(scopes.items())],['scope_suggestion','file_count','statuses','licence_docs'])
    # Machine-readable share bundle contains no audio; review paths and evidence before sharing.
    share=out/'share_reports';share.mkdir(exist_ok=True)
    for name in ['summary.json','inventory.json','candidates.json','coverage.csv','duplicate_review.json','provenance_documents.json','licence_review.csv','licence_scope_review.csv','not_shortlisted_review.csv','errors.csv','pad_map_snapshot.json']:
        shutil.copyfile(out/name,share/name)
    write_html(out,summary,coverage,cands)
    if make_reels:reels(root,out,3,20)
    print(f'Finished: {summary["analysed"]} analysed, {summary["slots_with_candidates"]} of {128-summary["spare_slots"]} assigned slots have candidates. Review {out/"review.html"}',flush=True)
    return summary

def resample(a,sr,target=SR_OUT):
    if sr==target:return a
    gcd=math.gcd(sr,target)
    return signal.resample_poly(a,target//gcd,sr//gcd,axis=0).astype(np.float32)

def write_pcm24(p,a,sr=SR_OUT):
    if not np.isfinite(a).all():raise ValueError('Invalid audio values')
    if np.max(np.abs(a),initial=0)>1:raise ValueError('Output would clip; reduce approved gain.')
    vals=np.rint(np.clip(a,-1,1-1/8388608)*8388608).astype(np.int32).reshape(-1)
    b=np.column_stack((vals&255,(vals>>8)&255,(vals>>16)&255)).astype(np.uint8)
    with wave.open(str(p),'wb') as w:w.setnchannels(a.shape[1]);w.setsampwidth(3);w.setframerate(sr);w.writeframes(b.tobytes())

def read_segment(p,start_s=0,end_s=None,limit_s=None):
    with reader(p) as (info,read):
        sr=info['sr']; start=max(0,round(start_s*sr)); end=info['frames'] if end_s is None else round(end_s*sr)
        if start>=end or end>info['frames']:raise ValueError('Invalid trim boundaries.')
        if limit_s is not None:end=min(end,start+round(limit_s*sr))
        return read(start,end-start),sr

def audition_gain(a,sr,target=-23.):
    # Approximate perceptual level matching: broad high-pass then ACTIVE RMS.
    # Not a calibrated BS.1770 LUFS implementation. No compression or limiter.
    if len(a)>sr*.03:
        sos=signal.butter(2,70,btype='highpass',fs=sr,output='sos')
        filt=signal.sosfilt(sos,a,axis=0)
    else:filt=a
    step=max(1,sr//100); full=len(filt)//step*step
    if full:
        v=np.sqrt(np.mean(filt[:full].reshape(-1,step,a.shape[1])**2,axis=(1,2)))
        v=v[v>=max(float(v.max())*.01,1e-7)]
        rms=float(np.sqrt(np.mean(v*v))) if len(v) else 1e-8
    else:rms=float(np.sqrt(np.mean(filt*filt)))
    gain=min(target-db(rms),24.,-2.-db(np.max(np.abs(a),initial=0)))
    return float(10**(gain/20)),r(gain,3)

def reels(root,out,count,max_s):
    root=root.resolve();out=out.resolve();check_separate(root,out)
    candidates=json.loads((out/'candidates.json').read_text(encoding='utf-8')); inventory={a['path']:a for a in json.loads((out/'inventory.json').read_text(encoding='utf-8'))}
    grouped=defaultdict(list)
    for c in candidates: grouped[c['composer']].append(c)
    result={}; reel_errors=[]
    folder=out/'auditions';folder.mkdir(exist_ok=True)
    for key,cs in grouped.items():
        clips=[]; index=[];cursor=0.
        for c in cs[:count]:
            try:
                p=safe_source(root,c['path'])
                if sha256_file(p)!=c['sha256']:raise ValueError('Source changed; rescan')
                meta=inventory[c['path']]
                if meta['channels']>2:raise ValueError('Multichannel, manual audition')
                start=max(0,meta['leading_s']-.01)
                a,sr=read_segment(p,start,limit_s=max_s)
                a=resample(a,sr)
                if a.shape[1]==1:a=np.repeat(a,2,axis=1)
                if len(a)>882:
                    fade=min(882,len(a)//8);a[-fade:]*=np.linspace(1,0,fade)[:,None]
                gain,gain_db=audition_gain(a,SR_OUT)
                a=a*gain
                duration=len(a)/SR_OUT
                index.append({'rank':c['rank'],'path':c['path'],'start_s':r(cursor,3),'end_s':r(cursor+duration,3),'source_offset_s':r(start,3),'preview_gain_db':gain_db,'truncated':meta['duration_s']-start>max_s,'method':'active high-pass RMS; -2 dBFS peak cap'})
                clips.extend([a,np.zeros((SR_OUT//2,2),dtype=np.float32)])
                cursor+=duration+.5
            except Exception as exc:reel_errors.append({'composer':key,'path':c['path'],'error':str(exc)})
        if clips:
            name=f'{cs[0]["note"]:03}_{key}'
            wavname=folder/(name+'.wav');csvname=folder/(name+'.csv')
            # Resampling overshoot is accounted for by audition_gain.
            write_pcm24(wavname,np.concatenate(clips[:-1]))
            csv_out(csvname,index)
            result[key]={'wav':wavname.relative_to(out).as_posix(),'index':csvname.relative_to(out).as_posix()}
    dump_json(out/'audition_index.json',result);csv_out(out/'audition_errors.csv',reel_errors,['composer','path','error'])
    summary=json.loads((out/'summary.json').read_text(encoding='utf-8'));coverage=csv_in(out/'coverage.csv')
    for row in coverage:
        for k in ['note','group','candidate_count','shortlisted']:row[k]=int(row[k])
    write_html(out,summary,coverage,candidates,result)
    print(f'Created {len(result)} local audition reels; {len(reel_errors)} errors.',flush=True)

def approved_rows(root,out,selection,redistributable=False):
    data=load_map(out/'pad_map_snapshot.json');pad_by={a['Note']:a for a in data['pads']}
    inventory={a['path']:a for a in json.loads((out/'inventory.json').read_text(encoding='utf-8'))}
    rules=license_rules(out/'licence_decisions.csv')
    docs=json.loads((out/'provenance_documents.json').read_text(encoding='utf-8'))
    chosen=[];seen=set();ranges=defaultdict(set)
    for row in csv_in(selection):
        if row.get('approve','').strip().lower() not in ('yes','true','1','y'):continue
        note=int(row['note']); pad=pad_by.get(note)
        if not pad or pad['Composer name']!=row['composer'] or pad['Load this']=='Spare':raise ValueError(f'Invalid pad assignment {note}: {row["composer"]}')
        if row['path'] not in inventory and row['path'][:1]=="'" and row['path'][1:2] in ('=','+','-','@','\t','\r'):
            row['path']=row['path'][1:]
        p=safe_source(root,row['path']);a=inventory.get(row['path'])
        if not a or a['sha256']!=row['sha256'] or sha256_file(p)!=row['sha256']:raise ValueError('Source not in inventory or changed: '+row['path'])
        if a['invalid_samples'] or a['silent'] or a['channels']>2:raise ValueError('Source unusable without external editing: '+row['path'])
        lic=provenance(row['path'],docs,rules)
        if lic['licence_status']=='restricted' or (redistributable and lic['licence_status']!='redistributable'):
            raise ValueError('Licence blocks export: '+row['path'])
        lo=int(row['velocity_min'] or 1); hi=int(row['velocity_max'] or 127); rr=int(row['round_robin'] or 1)
        if not 1<=lo<=hi<=127 or not 1<=rr<=64:raise ValueError('Invalid velocity or round-robin range')
        k=(note,lo,hi,rr)
        if k in seen:raise ValueError(f'Duplicate slot/layer/RR: {k}')
        seen.add(k);ranges[note].add((lo,hi))
        start=float(row['trim_start_s'] or 0); end=float(row['trim_end_s']) if row['trim_end_s'] else None;gain=float(row['gain_db'] or 0)
        if not math.isfinite(start) or start<0 or (end is not None and (not math.isfinite(end) or not start<end<=a['duration_s']+1e-6)) or start>=a['duration_s'] or not math.isfinite(gain) or abs(gain)>36:
            raise ValueError('Invalid trim/gain: '+row['path'])
        chosen.append((row,p,pad,a,lic,lo,hi,rr,start,end,gain))
    for note,rs in ranges.items():
        rs=sorted(rs)
        if any(rs[i][1]>=rs[i+1][0] for i in range(len(rs)-1)):raise ValueError(f'Overlapping velocity bands on note {note}')
        if rs[0][0]!=1 or rs[-1][1]!=127 or any(rs[i][1]+1!=rs[i+1][0] for i in range(len(rs)-1)):
            raise ValueError(f'Incomplete velocity coverage on note {note}')
        for lo,hi in rs:
            indices=sorted(k[3] for k in seen if k[:3]==(note,lo,hi))
            if indices!=list(range(1,len(indices)+1)):raise ValueError(f'Round-robin indices must start at 1 and be contiguous for {note} {lo}-{hi}')
    if not chosen:raise ValueError('No approved rows in selection CSV.')
    return chosen

def export(root,out,selection,destination,redistributable=False):
    root=root.resolve();out=out.resolve();destination=destination.resolve();check_separate(root,out);check_separate(root,destination)
    if contained(destination,out) or contained(out,destination):raise ValueError('Choose an export directory separate from the reports directory.')
    if destination.exists():raise ValueError('Export destination must not exist; use a new folder.')
    chosen=approved_rows(root,out,selection,redistributable)
    destination.parent.mkdir(parents=True,exist_ok=True)
    stage=Path(tempfile.mkdtemp(prefix='.breathbeat-export-',dir=destination.parent))
    manifest=[]
    try:
        for row,p,pad,a,lic,lo,hi,rr,start,end,gain in chosen:
            # Full recording export is allowed only after human approval; long sources must be trimmed.
            length=(a['duration_s'] if end is None else end)-start
            if length>120:raise ValueError('Trim approved long recording to <=120 s: '+row['path'])
            audio,sr=read_segment(p,start,end); audio=resample(audio,sr)*10**(gain/20)
            filename=f'{pad["Note"]:03}_{pad["Composer name"]}_v{lo:03}-{hi:03}_rr{rr:02}.wav'
            rel=f'Group_{pad["Group"]:02}/{filename}'; dest=stage/rel;dest.parent.mkdir(exist_ok=True)
            write_pcm24(dest,audio)
            if sha256_file(p)!=row['sha256']:raise ValueError('Source changed during export: '+row['path'])
            manifest.append({'note':pad['Note'],'cubase_name':pad['Cubase name'],'composer':pad['Composer name'],'sound':pad['Load this'],'group':pad['Group'],
                             'pad_setting':pad['Pad setting'],'velocity_min':lo,'velocity_max':hi,'round_robin':rr,'file':rel,'sha256':sha256_file(dest),
                             'source_path':row['path'],'source_sha256':row['sha256'],'trim_start_s':start,'trim_end_s':end,'gain_db':gain,
                             'sample_rate':SR_OUT,'channels':audio.shape[1],'bit_depth':24,'duration_s':r(len(audio)/SR_OUT),**lic})
        dump_json(stage/'kit_manifest.json',manifest);csv_out(stage/'kit_manifest.csv',manifest)
        assigned={m['note'] for m in manifest}
        pads=load_map(out/'pad_map_snapshot.json')['pads'];missing=[{'note':p['Note'],'composer':p['Composer name'],'sound':p['Load this']} for p in pads if p['Load this']!='Spare' and p['Note'] not in assigned]
        dump_json(stage/'validation.json',{'assigned_pads':len(assigned),'sample_files':len(manifest),'missing_pads':missing,'complete':not missing,'redistributable_only':redistributable})
        stage.rename(destination)
    except BaseException:
        shutil.rmtree(stage,ignore_errors=True);raise
    print(f'Exported {len(manifest)} approved WAVs to {destination}. {len(missing)} assigned pads still missing.')
    return manifest

def choose_folder():
    try:
        import tkinter as tk
        from tkinter import filedialog
        win=tk.Tk();win.withdraw();win.attributes('-topmost',True)
        p=filedialog.askdirectory(title='Select the extracted BreathBeat master sample archive')
        win.destroy()
        if not p:raise SystemExit('No folder selected.')
        return Path(p)
    except (ImportError, RuntimeError):
        return Path(input('Archive folder: ').strip().strip('"'))

def main(argv=None):
    p=argparse.ArgumentParser(description='BreathBeat local sample auditor (no uploads or original-file changes).')
    sub=p.add_subparsers(dest='command',required=True)
    s=sub.add_parser('scan');s.add_argument('--archive',type=Path);s.add_argument('--output',type=Path);s.add_argument('--map',type=Path,default=MAP_DEFAULT);s.add_argument('--top',type=int,default=8);s.add_argument('--reels',action='store_true')
    a=sub.add_parser('reels');a.add_argument('--archive',type=Path,required=True);a.add_argument('--output',type=Path,required=True);a.add_argument('--count',type=int,default=3);a.add_argument('--max-seconds',type=float,default=20)
    x=sub.add_parser('export');x.add_argument('--archive',type=Path,required=True);x.add_argument('--output',type=Path,required=True);x.add_argument('--selection',type=Path,required=True);x.add_argument('--destination',type=Path,required=True);x.add_argument('--redistributable-only',action='store_true')
    args=p.parse_args(argv)
    try:
        if args.command=='scan':
            root=(args.archive or choose_folder()).resolve()
            out=args.output or root.with_name(root.name+'_audit')
            if not 1<=args.top<=100:raise ValueError('--top must be 1–100')
            scan(root,out,args.map,args.top,args.reels)
        elif args.command=='reels':
            if not 1<=args.count<=20 or not 1<=args.max_seconds<=120:raise ValueError('Invalid reel count/length')
            reels(args.archive,args.output,args.count,args.max_seconds)
        else:export(args.archive,args.output,args.selection,args.destination,args.redistributable_only)
    except (ValueError,OSError,sqlite3.Error) as exc:
        print('ERROR:',exc,file=sys.stderr);return 1
    return 0

if __name__=='__main__':raise SystemExit(main())
