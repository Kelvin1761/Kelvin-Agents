#!/usr/bin/env python3
"""Read-only diagnostic, hard-scoped to four candidate dates; never exports training features."""
import csv, datetime as dt, gzip, hashlib, json, os, re, sys
from collections import Counter, defaultdict
from pathlib import Path

AU = Path('/Users/imac/WongChoiData/Wong Choi Horse Race Analysis/AU_Racing/Archive')
HK = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/hkjc-history/replay_all')
OUT = Path(sys.argv[1] if len(sys.argv)>1 else '/private/tmp/racing-full-training-stage0')
if not (str(OUT.resolve()).startswith('/private/tmp/') or str(OUT.resolve()).startswith('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/racing-full-training/')):
    raise SystemExit('output must be scratch or /private/tmp, never data root')
OUT.mkdir(parents=True, exist_ok=True)
files={}; rows=[]; coverage=[]; race_coverage=[]; exclusions=[]; races=[]
def read(p):
    b=p.read_bytes(); files[str(p)]={'sha256':hashlib.sha256(b).hexdigest(),'bytes':len(b)}
    return b.decode('utf-8')
def write(name,data):
    if not data:
        (OUT/name).write_text('',encoding='utf-8'); return
    keys=list(dict.fromkeys(k for r in data for k in r))
    with (OUT/name).open('w',newline='',encoding='utf-8') as f:
        w=csv.DictWriter(f,fieldnames=keys); w.writeheader();w.writerows(data)
def val(s,pat):
    m=re.search(pat.replace(r'\s*', r'[ \t]*').replace(r'\s+', r'[ \t]+'),s,re.M|re.I); return m.group(1).strip() if m else ''
def yes(v): return bool(v and str(v).strip() not in ('-','None','Unknown','N/A','--'))
def hkblocks(s):
    return {m.group(1):m.group(2) for m in re.finditer(r'^馬號:\s*(\d+)\s*\n(.*?)(?=^馬號:\s*\d+\s*$|\Z)',s,re.M|re.S)}

def hk_trials():
    # Date-limited archived trial pages only; a horse link is evidence of presence,
    # not proof of completeness, publication time or eligibility.
    index=defaultdict(list)
    root=HK.parent/'raw'/'trials'
    for path in sorted(root.glob('*.html.gz')):
        date=path.name[:10]
        if not ('2019-07-01' <= date < '2021-09-08'): continue
        b=path.read_bytes(); files[str(path)]={'sha256':hashlib.sha256(b).hexdigest(),'bytes':len(b)}
        html=gzip.decompress(b).decode('utf-8',errors='replace')
        for hid in set(re.findall(r'horseid=(HK_\d{4}_[A-Z]\d{3})',html,re.I)):
            index[hid.upper()].append((date,str(path)))
    return index

def hk():
    trials=hk_trials()
    for date,dirname in [('2021-09-05','2021-09-05_ShaTin'),('2021-09-08','2021-09-08_HappyValley')]:
        p=HK/dirname; day=dt.date.fromisoformat(date)
        for card in sorted(p.glob('* Race * 排位表.md')):
            n=int(re.search(r'Race (\d+)',card.name).group(1)); hist=p/card.name.replace('排位表','賽績')
            c=read(card); h=read(hist) if hist.exists() else ''; cb=hkblocks(c); hb=hkblocks(h)
            for field,pattern in {'date':r'^日期:[ \t]*([^\n]*)','venue':r'^地點:[ \t]*([^\n]*)','surface':r'^場地:[ \t]*([^\n]*)','course_rail':r'^賽道:[ \t]*([^\n]*)','distance':r'^路程:[ \t]*([^\n]*)','class':r'^班次:[ \t]*([^\n]*)'}.items():
                race_coverage.append({'platform':'HKJC','date':date,'race':n,'field':field,'present':int(yes(val(c,pattern))),'source':str(card),'meaning':'result-derived replay; not PIT verified'})
            race={'platform':'HKJC','date':date,'meeting':dirname,'race':n,'candidate_rows':len(cb),'status':'QUARANTINED','reason':'result_selected_field; no independent pre-race card/corrections; actual_weight; decision_time_unknown','card_source':str(card),'history_source':str(hist)};races.append(race)
            exclusions.append({**race,'scope':'race'})
            for no,body in cb.items():
                history=hb.get(no,''); entries=[]
                for m in re.finditer(r'^\s*\[\d+\]\s*(\d\d/\d\d/\d{4})\s*\|([^\n]*)\n([^\n]*)\n([^\n]*)',history,re.M):
                    try: d=dt.datetime.strptime(m.group(1),'%d/%m/%Y').date()
                    except ValueError: continue
                    pos=val(m.group(3),r'名次:\s*([^/|\n]+)')
                    if d<day and pos and not pos.upper().startswith('W') and pos.upper()!='VOID': entries.append((d,pos,m.group(0)))
                entries.sort(reverse=True,key=lambda x:x[0]); prior=entries[0] if entries else None
                values={k:val(body,r'^'+re.escape(k)+r':\s*([^\n]*)') for k in ['馬名','烙號','HKJC馬匹ID','負磅','騎師','練馬師','檔位','評分','評分+/-','排位體重','配備','父系','母系','性別']}
                trial=next(((d,p) for d,p in reversed(trials.get(values['HKJC馬匹ID'].upper(),[])) if d<date),None)
                row={'platform':'HKJC','date':date,'meeting':dirname,'race':n,'horse_no':no,'horse_name':values['馬名'],'horse_id':values['HKJC馬匹ID'],'card_source':str(card),'history_source':str(hist),'last_race_date':prior[0].isoformat() if prior else '', 'last_race_pos':prior[1] if prior else '', 'days_since_last_race':(day-prior[0]).days if prior else '', 'last_history_line':prior[2].splitlines()[0].strip() if prior else '', 'last_trial_date':trial[0] if trial else '', 'last_trial_source':trial[1] if trial else '', 'status':'QUARANTINED','reason':race['reason']}
                rows.append(row)
                coverage.append({'platform':'HKJC','date':date,'race':n,'horse_no':no,'field':'trial_horse_id_link_since_2019_07_01','present':int(bool(trial)),'pit_eligible':0,'source':trial[1] if trial else str(HK.parent/'raw'/'trials'),'meaning':'prior-date trial-page horse link; no publication-time verification; partial period'})
                for k,v in values.items(): coverage.append({'platform':'HKJC','date':date,'race':n,'horse_no':no,'field':k,'present':int(yes(v)),'pit_eligible':0,'source':str(card),'meaning':'nonempty token; current result-derived replay; gear blank unknown'})
                for k,v in {'prior_date':prior[0].isoformat() if prior else '', 'prior_finish':prior[1] if prior else '', 'two_prior_races':str(len(entries)) if len(entries)>=2 else '', 'prior_sectionals':val(prior[2],r'分段時間:\s*([^\n]+)') if prior else '', 'prior_energy':val(prior[2],r'能量:\s*([^|\n]*)') if prior else '', 'prior_comment':val(prior[2],r'短評:\s*([^\n]*)') if prior else '', 'prior_draw':val(prior[2],r'檔位:\s*([^|\n]*)') if prior else '', 'prior_body_weight':val(prior[2],r'馬重:\s*([^|\n]*)') if prior else '', 'prior_carried_weight':val(prior[2],r'負磅:\s*([^|\n]*)') if prior else '', 'prior_jockey':val(prior[2],r'騎師:\s*([^|\n]*)') if prior else '', 'prior_field_size':val(prior[2],r'名次:[^/\n]*/[ \t]*(\d+)') if prior else ''}.items():coverage.append({'platform':'HKJC','date':date,'race':n,'horse_no':no,'field':k,'present':int(yes(v)),'pit_eligible':0,'source':str(hist),'meaning':'latest prior race in replay; event date < race day; publication not proved'})
                if not prior: exclusions.append({'platform':'HKJC','date':date,'meeting':dirname,'race':n,'horse_no':no,'scope':'prior','reason':'no parseable eligible prior race in replay; debut versus missing history unknown'})

def au():
    for date in ('2026-09-01','2026-09-02'):
        day=dt.date.fromisoformat(date)
        for p in sorted(AU.glob(date+' *')):
            for card in sorted(p.glob('* Race * Racecard.md')):
                n=int(re.search(r'Race (\d+)',card.name).group(1)); fp=p/card.name.replace('Racecard','Formguide'); c=read(card); f=read(fp) if fp.exists() else ''
                # Entries without a detailed block (including scratches) remain in the denominator.
                cards={m.group(1):m.group(2) for m in re.finditer(r'^(\d+)\.\s+(.+?)(?=^\d+\.\s|\Z)',c,re.M|re.S)}
                forms={m.group(1):m.group(2) for m in re.finditer(r'^\[(\d+)\]\s+(.+?)(?=^\[\d+\]\s|\Z)',f,re.M|re.S)}
                for field,pattern in {'race_title':r'^RACE \d+[^\n]*\|[ \t]*([^\n]+)','distance':r'^RACE \d+[^\n]*?[ \t](\d+m)','track':r'^Track:[ \t]*([^|\n]*)','weather':r'Weather:[ \t]*([^|\n]*)','rail':r'Rail:[ \t]*([^|\n]*)'}.items():
                    race_coverage.append({'platform':'AU','date':date,'race':n,'field':field,'present':int(yes(val(c,pattern))),'source':str(card),'meaning':'candidate card; timestamp and dev membership not verified'})
                reason='AU_dev_whitelist_not_supplied; independent_card_capture_and_decision_time_not_proved; no_2026-09_first_seen_version'; races.append({'platform':'AU','date':date,'meeting':p.name,'race':n,'candidate_rows':len(cards),'status':'QUARANTINED','reason':reason,'card_source':str(card),'history_source':str(fp)})
                exclusions.append({'platform':'AU','date':date,'meeting':p.name,'race':n,'scope':'race','reason':reason})
                for no,body in cards.items():
                    form=forms.get(no,''); name=body.splitlines()[0].strip(); name=re.sub(r'\s*\(\d+\)\s*$','',name); name=re.sub(r'\s*-\s*status:.*$','',name,flags=re.I)
                    form_name=re.sub(r'\s*\(\d+\)\s*$', '', form.splitlines()[0].strip()) if form else ''
                    name_match=bool(form_name and name.casefold()==form_name.casefold())
                    valid=[]
                    for line in form.splitlines():
                        m=re.search(r'\b(20\d\d-\d\d-\d\d)\b.*?\bfinish:([^/\s]+)',line,re.I)
                        if m and not re.search(r'\btrial\b|jump[ -]out',line,re.I):
                            try: d=dt.date.fromisoformat(m.group(1))
                            except ValueError: continue
                            if d<day and m.group(2).isdigit():valid.append((d,m.group(2),line))
                    valid.sort(reverse=True,key=lambda x:x[0]); prior=valid[0] if valid else None
                    status='scratch_token' if re.search('status:Scratched',body,re.I) else 'detail' if form else 'no_form_detail'
                    row={'platform':'AU','date':date,'meeting':p.name,'race':n,'horse_no':no,'horse_name':name,'form_name':form_name,'name_match':int(name_match) if form else '', 'horse_id':'','card_source':str(card),'history_source':str(fp),'last_race_date':prior[0].isoformat() if prior else '','last_race_pos':prior[1] if prior else '','days_since_last_race':(day-prior[0]).days if prior else '','last_history_line':prior[2] if prior else '', 'status':'QUARANTINED','reason':reason+'; identity_unverified; '+status};rows.append(row)
                    patterns={'draw':r'^.*?\((\d+)\)','trainer':r'Trainer:\s*([^|\n]+)','jockey':r'Jockey:\s*([^|\n]+)','weight':r'Weight:\s*([^|\n]+)','age':r'Age:\s*([^|\n]+)','rating':r'Rating:\s*([^|\n]+)','career_card':r'Career:\s*([^|\n]+)','sire':r'Sire:\s*([^|\n]+)','dam':r'Dam:\s*([^|\n]+)','foaled':r'Foaled:\s*([^|\n]+)','jockey_horse':r'J/H:\s*([^\n]+)','career_form':r'Career:\s*(\S+\s*\S*)','last10':r'(?:Sportsbet last6|Last 10):\s*(\S+)','prize':r'Prize:\s*(\S+)','win_pct':r'Win %:\s*(\S+)','place_pct':r'Place %:\s*(\S+)','track_record':r'^Track:\s*(\S+\s*\S*)','distance_record':r'Distance:\s*(\S+\s*\S*)','track_distance_record':r'Trk/Dist:\s*(\S+\s*\S*)','firm':r'^Firm:\s*(\S+\s*\S*)','good':r'Good:\s*(\S+\s*\S*)','soft':r'Soft:\s*(\S+\s*\S*)','heavy':r'^Heavy:\s*(\S+\s*\S*)','synthetic':r'Synth:\s*(\S+\s*\S*)','first_up':r'^1st Up:\s*(\S+\s*\S*)','second_up':r'2nd Up:\s*(\S+\s*\S*)','third_up':r'3rd Up:\s*(\S+\s*\S*)','12_month':r'12moRec:\s*(\S+\s*\S*)','average_prize':r'Ave \$:\s*(\S+)','trainer_ly':r'T:.*?\(LY:\s*([^)]*)','jockey_ly':r'\|\s*J:.*?\(LY:\s*([^)]*)','trial':r'(\*\*\(TRIAL\)\*\*)','prior_date':r'((?:19|20)\d\d-\d\d-\d\d)','prior_finish':r'finish:(\d+)','prior_margin':r'margin:([^\s]+)','prior_winning_time':r'WinningTime:([^\s]+)','prior_settled':r'(\d+(?:st|nd|rd|th)@Settled)','prior_l600_delta':r'L600 Delta:\s*([^\]]+)'}
                    for k,pat in patterns.items():
                        source=body if k in {'draw','trainer','jockey','weight','age','rating','career_card'} else form
                        v=val(source,pat)
                        coverage.append({'platform':'AU','date':date,'race':n,'horse_no':no,'field':k,'present':int(yes(v)),'pit_eligible':0,'source':str(card if source is body else fp),'meaning':'token present; no date or identity validation; prior tokens may include trials'})
                    for k,v in {'prior_nontrial_date':prior[0].isoformat() if prior else '', 'prior_nontrial_finish':prior[1] if prior else '', 'prior_nontrial_margin':val(prior[2],r'margin:([^\s]+)') if prior else '', 'prior_nontrial_winning_time':val(prior[2],r'WinningTime:([^\s]+)') if prior else '', 'prior_nontrial_l600_delta':val(prior[2],r'L600 Delta:[ \t]*([^\]]+)') if prior else ''}.items():
                        coverage.append({'platform':'AU','date':date,'race':n,'horse_no':no,'field':k,'present':int(yes(v)),'pit_eligible':0,'source':str(fp),'meaning':'latest parseable non-trial race before day; publication and identity not proved'})
                    if form and not name_match: exclusions.append({'platform':'AU','date':date,'meeting':p.name,'race':n,'horse_no':no,'scope':'identity','reason':'card_form_name_mismatch; horse number alone cannot establish identity'})
                    if status!='detail':exclusions.append({'platform':'AU','date':date,'meeting':p.name,'race':n,'horse_no':no,'scope':'runner','reason':status})
                    if not prior:exclusions.append({'platform':'AU','date':date,'meeting':p.name,'race':n,'horse_no':no,'scope':'prior','reason':'no parseable prior non-trial race; debut versus missing history unknown'})

hk();au();write('runners.csv',rows);write('race_exclusions.csv',exclusions);write('races.csv',races)
counts=defaultdict(Counter)
for c in coverage: counts[(c['platform'],c['date'],c['field'],c['meaning'])]['n']+=c['present'];counts[(c['platform'],c['date'],c['field'],c['meaning'])]['denominator']+=1
summary=[{'platform':k[0],'date':k[1],'field':k[2],'present':v['n'],'denominator':v['denominator'],'pct':round(100*v['n']/v['denominator'],2),'pit_proven':0,'meaning':k[3]} for k,v in sorted(counts.items())]
write('coverage.csv',summary)
race_counts=defaultdict(Counter)
for c in race_coverage:
    race_counts[(c['platform'],c['date'],c['field'])]['n']+=c['present']; race_counts[(c['platform'],c['date'],c['field'])]['denominator']+=1
write('race_coverage.csv',[{'platform':k[0],'date':k[1],'field':k[2],'present':v['n'],'denominator':v['denominator'],'pct':round(100*v['n']/v['denominator'],2),'pit_proven':0} for k,v in sorted(race_counts.items())])
output={n:hashlib.sha256((OUT/n).read_bytes()).hexdigest() for n in ['runners.csv','races.csv','race_exclusions.csv','coverage.csv','race_coverage.csv']}
manifest={'schema':'stage0-diagnostic-v1','script_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),'dates':{'HKJC':['2021-09-05','2021-09-08'],'AU_provisional_dev_membership_unverified':['2026-09-01','2026-09-02']},'input_files':files,'outputs':output,'git_sha':os.popen('git rev-parse HEAD').read().strip(),'python':sys.version,'partition_evidence':'HKJC explicit dev date range; AU official keys-only dev whitelist absent','decision_time':'unknown','formal_training_rows':0,'scope':'content evidence only; all candidate races quarantined'}
(OUT/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2,sort_keys=True)+'\n',encoding='utf-8')
print(json.dumps({'output':str(OUT),'races':dict(Counter((x['platform'],x['date']) for x in races)) if False else {f'{p}/{d}':n for (p,d),n in Counter((x['platform'],x['date']) for x in races).items()},'runners':{f'{p}/{d}':n for (p,d),n in Counter((x['platform'],x['date']) for x in rows).items()},'input_files':len(files),'training_rows':0},ensure_ascii=False,indent=2))
