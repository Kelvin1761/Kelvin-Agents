"""Audit dev replay horse numbers against sectional horse names; never read holdout."""
import gzip, json, sys
from collections import Counter
from pathlib import Path
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing/hkjc_race_extractor/scripts'))
from backfill_history import parse_sectional
ARC = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive')
WORK = ARC / 'scratch/hkjc-1213-fix-20261216/colab/work/data/replay_dev'
BASE = ARC / 'scratch/hkjc-1213-fix-20261216/colab/results/base.jsonl'
RAW = ARC / 'hkjc-history/raw/sectional'
rows=[]; counts=Counter()
for line in BASE.open():
    race=json.loads(line)
    if 'horses' not in race: continue
    date=race['date']
    assert '2020-09-01' <= date <= '2024-07-31'
    secpath=RAW / date[:4] / f"{date}_R{race['race']:02}.html.gz"
    logicpath=WORK / race['meeting'] / f"Race_{race['race']}_Logic.json"
    with gzip.open(secpath, 'rt', encoding='utf-8', errors='ignore') as f: sec=parse_sectional(f.read())
    with logicpath.open() as f: logic=json.load(f)['horses']
    byno={str(int(h['horse_no'])):h for h in sec['horses'] if str(h.get('horse_no','')).isdigit()}
    for h in race['horses']:
        no=str(h['n']); counts['baseline']+=1
        s=byno.get(no); l=logic.get(no)
        if not s or not l: counts['missing']+=1; continue
        same=s.get('name','').strip()==l.get('horse_name','').strip()
        counts['name_match' if same else 'name_mismatch']+=1
        finish=str(s.get('finish','')).split()[0]; pos=h.get('pos')
        differs=finish.isdigit() and pos is not None and int(finish)!=pos
        if differs: counts['finish_mismatch']+=1
        if differs or not same:
            rows.append({'date':date,'race':race['race'],'number':int(no),'sectional_name':s.get('name'),'sectional_code':s.get('code'),'replay_name':l.get('horse_name'),'sectional_finish':finish,'replay_finish':pos,'name_matches':same})
print(json.dumps({'counts':dict(counts),'exceptions':rows},ensure_ascii=False,indent=2))
