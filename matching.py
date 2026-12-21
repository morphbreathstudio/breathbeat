"""Metadata-first candidate rules. Acoustic features are supporting evidence only."""
import re
import unicodedata
from functools import lru_cache

@lru_cache(maxsize=65536)
def norm(s):
    s = re.sub(r'(?<=[a-z0-9])(?=[A-Z])', ' ', str(s))
    s = unicodedata.normalize('NFKD', s).encode('ascii','ignore').decode().lower()
    s = s.replace('sourdo','surdo')
    return ' '.join(re.findall(r'[a-z]+|[0-9]+', s))

def has(s, phrase):
    p = norm(phrase)
    return bool(p and (' '+p+' ') in (' '+s+' '))

def any_of(s, alternatives):
    return any(has(s,x) for x in alternatives.split('|') if x)

# instrument evidence; articulation evidence; opposing evidence
RULES = {}
def add(ids, instrument, articulation='', opposing=''):
    for i in ids.split():
        RULES[i]=(instrument,articulation,opposing)

add('kick','kick|bass drum|bd','acoustic|kick|bass drum','808|909|electronic|synth')
add('rim','rim click|side stick|sidestick|cross stick|rim','click|side stick|stick','rimshot|electronic|808|909')
add('snare','snare|sd','center|centre|normal|hit','rimshot|rim shot|electronic|808|909|snare off|flam')
add('clap','clap|hand clap|handclap','','808|909|electronic')
add('snare_rim','snare|rimshot|rim shot','rimshot|rim shot|rim','electronic|808|909')
add('tom_low','tom|floor tom','low|lowest|floor','high|electronic|808|909')
add('tom_floor','tom|floor tom','floor|high floor','rack|electronic|808|909')
add('tom_mid','tom|rack tom','low|mid','floor|electronic|808|909')
add('tom_low_mid','tom|rack tom','low mid|mid','floor|electronic|808|909')
add('tom_high','tom','high','floor|electronic|808|909')
add('tom_highest','tom','highest|high|small','floor|electronic|808|909')
add('hat','hi hat|hihat|hat|hh','closed|close|ch','open|pedal|808|909|electronic|bell|flam')
add('hat_pedal','hi hat|hihat|hat|hh','pedal|foot|chick','open|808|909|electronic')
add('hat_open','hi hat|hihat|hat|hh','open|oh','closed|pedal|808|909|electronic')
add('crash','crash|cymbal','crash','ride|reverse|electronic|808|909')
add('ride','ride|cymbal','ride','crash|electronic|808|909|bell|mute')
add('e_kick_808','kick|bd','808','909|acoustic')
add('e_kick_909','kick|bd','909','808|acoustic')
add('e_kick_soft','kick|bd','soft|round|deep|electronic|synth','acoustic')
add('e_snare','snare|sd','electronic|808|909|synth|digital','acoustic')
add('e_clap','clap|handclap','electronic|808|909|synth','acoustic')
add('e_snap','snap|finger snap','','')
add('e_rim','rim|rimshot|click','electronic|808|909|synth','acoustic')
add('e_hat','hi hat|hihat|hat|hh','closed|close|ch','open|pedal|acoustic')
add('e_hat_open','hi hat|hihat|hat|hh','open|oh','closed|pedal|acoustic')
add('e_hat_pedal','hi hat|hihat|hat|hh','soft|pedal|tick|short','open|acoustic')
add('shaker','shaker|rattle|egg shaker','','')
add('e_tom_low','tom','low|deep|808|909|synth','high|acoustic')
add('e_tom_high','tom','high|808|909|synth','low|acoustic')
add('e_cowbell','cowbell|cow bell','808|electronic','acoustic')
add('e_perc','perc|percussion|blip|metallic','electronic|synth|digital|808|909','acoustic')
add('e_crash','crash|noise cymbal|cymbal','electronic|noise|synth|808|909','acoustic')
for id,art,opp in [('bass','bass|low|center|centre','slap|tone|mute|muted'),('tone','tone|open|edge','bass|slap|mute|muted'),('slap','slap','bass|mute|muted'),('muted','mute|muted|closed','open|bass')]:
    add('djembe_'+id,'djembe|jembe',art,opp)
for drum,alias in [('dundunba','dundunba|dununba|doundounba|dundun|dunun|doundoun'),('sangban','sangban|sangba'),('kenkeni','kenkeni|kenken|kensedeni')]:
    add(drum+'_open',alias,'open|tone|hit','muted|mute|pressed|closed|bell')
    add(drum+'_muted',alias,'muted|mute|pressed|closed','open|bell')
add('bell_high','kenken bell|dunun bell|african bell|gankogui|agogo','high|hi','low|singing bowl')
add('bell_low','kenken bell|dunun bell|african bell|gankogui|agogo','low|lo','high|singing bowl')
add('shekere','shekere|sekere|shekere|axatse|agbe')
add('kese_kese','kese kese|kesekese|kashaka|caxixi|basket rattle')
add('talking_low','talking drum|talkingdrum|tama|dundun talking','low|lo|down','high|hi')
add('talking_high','talking drum|talkingdrum|tama|dundun talking','high|hi|up','low|lo')
for id,art in [('short','short'),('medium','medium|med'),('long','long')]:
    add('inhale_'+id,'inhale|in breath|inbreath|breathing in|inhalation',art,'exhale|sigh|top up')
    add('exhale_'+id,'exhale|out breath|outbreath|breathing out|exhalation',art,'inhale|sigh|very long' if id=='long' else 'inhale|sigh')
add('exhale_very_long','exhale|exhalation|out breath','very long|xl|9s','inhale')
add('inhale_top','inhale|inhalation|top up','top up|second|short','exhale')
add('stroke','kapalabhati|breath stroke|exhale','kapalabhati|stroke|short','inhale')
add('hold_tone','hold marker|hold tone|hold cue|breath hold','marker|tone','tick|release')
add('release_sigh','sigh|release breath|release sigh','release|long','inhale')
add('tingsha','tingsha|tingshas|ting sha|tibetan cymbal|tibetan bells','single|strike|hit','pair|double')
add('tingsha_pair','tingsha|tingshas|ting sha|tibetan cymbal|tibetan bells','pair|double|two','single')
add('bowl','singing bowl|tibetan bowl|crystal bowl|meditation bowl|bowl','soft|mallet|strike|hit','loop|scrape')
add('tick','hold tick|tick|woodblock|wood block|wood click','soft|short|tick|pp','loop')
add('ocean_drum','ocean drum|oceandrum','wash|wave','')
add('surdo1_open','surdo','surdo 1|surdo 01|1 surdo|primeira|primero|low|marcacao','muted|mute|surdo 2|surdo 3|segunda|terceira|cortador')
add('surdo1_muted','surdo|surdochoke','muted|mute|closed|pressed|choke|surdochoke','open|surdo 2|surdo 3|segunda|terceira|cortador')
add('surdo2_open','surdo','surdo 2|surdo 02|2 surdo|segunda|segundo|mid','muted|mute|surdo 1|surdo 3|primeira|terceira|cortador')
add('surdo3_open','surdo','surdo 3|surdo 03|3 surdo|terceira|tercero|cortador|high','muted|mute|surdo 1|surdo 2|primeira|segunda')
add('repinique','repinique|repique','head|open|hit','rim|rimshot|rod')
add('repinique_rim','repinique|repique','rim|rimshot|rod|stick','head')
add('caixa','caixa|samba snare')
add('tamborim','tamborim|tamborin')
add('agogo_high','agogo|agogô','high|hi','low|lo')
add('agogo_low','agogo|agogô','low|lo','high|hi')
add('ganza','ganza|ganzá|metal shaker|shaker')
add('cuica_high','cuica','high|hi','low')
add('cuica_low','cuica','low|lo','high')
add('pandeiro_thump','pandeiro','thump|bass|thumb|low','slap|jingle|shake')
add('pandeiro_slap','pandeiro','slap|edge','bass|jingle|shake')
add('pandeiro_jingle','pandeiro','jingle|shake','bass|slap')
add('tumba_open','tumba|tumbadora','open|hit n|tone|normal','muted|mute|hit fm|slap')
add('conga_open','conga','open|hit n|tone|normal','muted|mute|hit fm|slap|quinto|tumba')
add('conga_slap','conga','slap','muted|mute|quinto|tumba|hit n')
add('conga_muted','conga','muted|mute|hit fm|heel|toe','open|hit n|quinto|tumba')
add('quinto','quinto','open|hit n|tone|normal','muted|mute|hit fm')
add('bongo_macho','bongo|bongos','macho|bongo h|high','hembra|bongo l|low|muted|roll')
add('bongo_hembra','bongo|bongos','hembra|bongo l|low','macho|bongo h|high|muted|roll')
add('clave','clave|claves')
add('guiro','guiro|güiro|scraped gourd')
add('maracas','maracas|maraca')
add('cowbell','cowbell|cowbells|cow bell|bongo bell','','808|electronic')
add('timbale','timbale|timbales')
add('cajon_bass','cajon','bass|center|centre|low','slap|edge|ghost')
add('cajon_slap','cajon','slap|edge','bass|ghost')
add('cajon_ghost','cajon','ghost|finger|soft|pp','bass|slap')
add('cajita','cajita','strike|hit|body','lid')
add('cajita_lid','cajita','lid|clap','body')
add('quijada','quijada|jawbone|jaw bone')
add('bombo_head','bombo leguero|bombo','head|skin|bass|open','rim|aro')
add('bombo_rim','bombo leguero|bombo','rim|aro|wood','head|skin')
add('chajchas','chajchas|chacchas|chajcha|goat hoof')
add('tinya','tinya')
add('frame_low','frame drum|bendir|daf','low|large|bass','small|high')
add('frame_high','frame drum|bendir|daf','high|small','large|low')
add('udu_low','udu|clay pot drum','low|hole|bass','high|body')
add('udu_high','udu|clay pot drum','high|body|tap','low|hole')
add('sabar','sabar')
add('water_drum','water drum|waterdrum|water calabash')
add('swell','swell|reverse cymbal|reverse|reverse crash','rise|swell|reverse','downlifter')
add('riser_short','riser|uplifter|rise','short','long|downlifter')
add('riser_long','riser|uplifter|rise','long','short|downlifter')
add('impact','impact|cinematic hit|boom','soft|deep','riser|downlifter')
add('sub_drop','sub drop|subdrop|bass drop|sub|sub boom','drop|fall','riser')
add('downlifter','downlifter|down lifter|downer|noise fall|fall','down|fall','riser')
add('chime','chime|hand chimes|hand chime|bell tree|ping')
add('gong','gong|tam tam')
add('wind_chimes','windchimes|wind chime|wind chimes|mark tree|mark trees|bell tree','stroke|asc|desc|random','hit')
add('glitch','glitch|digital click|blip','short|click','loop')
add('sub_kick','heartbeat|heart beat|sub kick|kick','soft|sub|heart|low','808|909|acoustic')

def infer(candidate, pad):
    key=pad['Composer name']
    if key not in RULES:
        return None
    instrument,art,opp=RULES[key]
    filename=norm(candidate['stem'])
    folder=norm(candidate['parent'])
    first=str(candidate['path']).split('/')[0] if 'path' in candidate else ''
    combined=filename+' '+folder
    # BreathBeat's numbered archive folders encode sourcing context, not the pad group.
    if pad['Group']==2 and key not in ('shaker','e_snap') and first=='01':
        return None
    if pad['Group']==1 and first=='02':
        return None
    if key in ('e_kick_808','e_kick_909','e_cowbell') and not any_of(combined,{'e_kick_808':'808','e_kick_909':'909','e_cowbell':'808'}[key]):
        return None
    if key=='snare' and any_of(combined,'snare off|flam'):return None
    if key=='snare_rim' and any_of(combined,'caixa|repinique'):return None
    if key=='ride' and any_of(filename,'bell|mute'):return None
    if key=='hat' and any_of(filename,'open|bell|flam|pedal'):return None
    if key=='hat_pedal' and not any_of(filename,'pedal|foot|chick'):return None
    if key=='hat_open' and any_of(filename,'close|closed|pedal'):return None
    if key in ('bell_high','bell_low') and first in ('01','02','04'):return None
    if key in ('kese_kese',) and any_of(combined,'caxixi'):return None
    if key=='conga_slap' and not any_of(filename,'slap'):return None
    if key.startswith(('dundunba_','sangban_','kenkeni_')):
        muted=any_of(filename,'mute|muted|pressed|closed')
        if key.endswith('_muted') != muted:return None
    if key in ('talking_high','talking_low'):
        if key=='talking_high' and any_of(filename,'lo|low'):return None
        if key=='talking_low' and any_of(filename,'hi|high'):return None
        if any_of(filename,'roll|phrase|double|bend|desc'):return None
    # Keep definite instrument identity while requiring separate source or articulation checks.
    if key.startswith('surdo'):
        if 'surdochoke' in filename and key!='surdo1_muted':return None
        if key=='surdo1_muted' and not any_of(filename,'muted|mute|closed|pressed|choke|surdochoke'):return None
        if key=='surdo3_open' and not any_of(combined,'surdo 3|surdo 03|terceira|tercero|cortador'):return None
    if key=='wind_chimes' and any_of(filename,'hit'):return None
    if key in ('shaker','ganza','bongo_macho','bongo_hembra') and any_of(filename,'roll|muted|mute|phrase'):return None
    # Separate filename and folder evidence; folder labels alone can be ambiguous.
    f=any_of(filename,instrument)
    d=any_of(folder,instrument)
    if not (f or d):
        return None
    # Do not use a parent conga folder to disguise different labelled drums.
    if key.startswith('conga_') and any_of(filename,'quinto|tumba'):
        return None
    if key.startswith('dundunba') and any_of(filename,'sangban|kenkeni'):
        return None
    if key.startswith('surdo'):
        combined=filename+' '+folder
        identities=[i for i,terms in [(1,'surdo 1|surdo 01|1 surdo|primeira|primero'),(2,'surdo 2|surdo 02|2 surdo|segunda|segundo'),(3,'surdo 3|surdo 03|3 surdo|terceira|tercero|cortador')] if any_of(combined,terms)]
        if identities and int(key[5]) not in identities:return None
    score=48 if f else 35
    reasons=['instrument in filename' if f else 'instrument in parent folder only']
    a=bool(art and any_of(filename,art))
    nested=bool(art and any_of(folder,art))
    if a: score+=24; reasons.append('articulation/pitch label')
    elif nested: score+=8; reasons.append('articulation/pitch in folder')
    elif art: reasons.append('articulation/pitch unconfirmed')
    else: score+=14
    conflict=bool(opp and any_of(filename,opp))
    if conflict: score-=27; reasons.append('opposing label')
    # Electronic/acoustic is a classification, not an acoustic fact.
    electronic=any_of(filename+' '+folder,'808|909|electronic|synth|drum machine|digital|electro')
    if pad['Group']==2:
        if electronic or first=='02': score+=8; reasons.append('electronic context')
        elif key not in ['shaker','e_snap']: score-=8; reasons.append('electronic context unconfirmed')
    if pad['Group']==1 and electronic: score-=20; reasons.append('electronic context')
    dur=candidate['active_duration_s']
    target=pad.get('Length (s)')
    if target:
        ratio=dur/max(float(target),0.01)
        if 0.8<=ratio<=1.25: score+=12; reasons.append('duration compatible')
        elif .5<=ratio<=2: score+=3; reasons.append('duration may need editing')
        else: score-=20; reasons.append('duration mismatch')
    elif key in ('riser_short','riser_long'):
        lo,hi=(1,2.5) if key=='riser_short' else (4,8.5)
        if lo<=dur<=hi: score+=12; reasons.append('duration compatible')
        else: score-=12; reasons.append('duration mismatch')
    elif pad['Group'] not in (4,8) and dur>5:
        score-=18; reasons.append('long source, check for loops')
    elif dur>45:
        score-=15; reasons.append('long source, extract individual events')
    if candidate.get('loop_label') and key not in ['ocean_drum','swell','riser_short','riser_long','downlifter','wind_chimes']:
        score-=22; reasons.append('loop/phrase label')
    if candidate['silent']: return None
    if candidate['clip_samples']>0: score-=12; reasons.append('near-full-scale samples')
    if candidate['leading_s']>.2: score-=5; reasons.append('leading silence')
    if candidate['channels']>2: score-=10; reasons.append('more than stereo')
    # Only a small supporting bonus/penalty; bass spectrum does not identify drums.
    if key in ('kick','djembe_bass','cajon_bass','bombo_head','udu_low','sub_kick','sub_drop') and candidate.get('low_energy_fraction') is not None:
        if candidate['low_energy_fraction']>.35: score+=5; reasons.append('low-frequency energy')
    if key in ('tingsha','tingsha_pair','hat','hat_open','e_hat','e_hat_open') and (candidate.get('centroid_hz') or 0)>1500:
        score+=4; reasons.append('bright spectrum')
    if score<30 and not (f or (d and not art)): return None
    score=max(score,30)
    confidence='strong metadata' if f and (a or not art) and not conflict and score>=70 else 'review required'
    if key=='surdo1_muted' and 'surdochoke' in filename:
        confidence='review required'; reasons.append('muted surdo; drum identity unconfirmed')
    return round(score,1),confidence,'; '.join(reasons)
