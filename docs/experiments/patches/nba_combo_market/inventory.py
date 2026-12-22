#!/usr/bin/env python3
"""只讀已落地 NBA 賠率 JSON；按路徑日期先過濾，再逐檔載入。"""
import collections, json, os, re
from pathlib import Path

ROOTS = [Path.home() / 'WongChoiData' / 'Wong Choi NBA Analysis',
         Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/gdrive-export-20261121/Antigravity/Wong Choi NBA Analysis'),
         Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/nba')]
DATE = re.compile(r'(?<!\d)(20\d\d-\d\d-\d\d)(?!\d)')
NAME = re.compile(r'^(Sportsbet|Ladbrokes)_Odds_.*\.json$')
PAT = re.compile(r'\b(?:PRA|PR|PA|RA|double[ -]double|steals?|blocks?)\b|(?:points?|pts)\s*(?:\+|and|&)\s*(?:rebounds?|reb|assists?|ast)|(?:rebounds?|reb)\s*(?:\+|and|&)\s*(?:assists?|ast)', re.I)

def matches(obj):
    if isinstance(obj, dict):
        for k,v in obj.items():
            if PAT.search(str(k)): yield str(k)
            yield from matches(v)
    elif isinstance(obj, list):
        for v in obj: yield from matches(v)
    elif isinstance(obj,str) and PAT.search(obj): yield obj

def main():
    stats=collections.Counter(); games=collections.defaultdict(set); days=collections.defaultdict(set); hits=[]; errors=[]
    for root in ROOTS:
        if not root.is_dir():
            print('根目錄不可讀或不存在:',root); continue
        for path, dirs, files in os.walk(root, followlinks=False):
            m=DATE.search(path)
            if not m or m.group() > '2026-12-07': continue
            day=m.group()
            for name in files:
                book=NAME.fullmatch(name)
                if not book: continue
                book=book.group(1); p=Path(path)/name
                try:
                    with p.open(encoding='utf8') as f: obj=json.load(f)
                except (OSError,ValueError) as e:
                    errors.append((str(p),type(e).__name__)); continue
                declared=obj.get('target_analysis_date') or obj.get('target_date')
                if declared and declared != day:
                    stats['日期不符排除']+=1; continue
                stats[book+' 檔案']+=1; games[book].add((day,name)); days[book].add(day)
                for field in ('research_markets','research_source_capture'):
                    if field in obj: stats[book+' '+field]+=1
                found=sorted(set(matches(obj)))
                if found: hits.append((str(p),found[:20]))
    for book in ('Sportsbet','Ladbrokes'):
        ds=sorted(days[book]); print(f'{book}: JSON檔={stats[book+" 檔案"]}; 唯一日/賽事={len(games[book])}; 賽日={len(ds)}; 首尾={ds[0] if ds else "無"} 至 {ds[-1] if ds else "無"}; research_markets={stats[book+" research_markets"]}; research_source_capture={stats[book+" research_source_capture"]}')
    print('日期不符排除:',stats['日期不符排除']);print('疑似命中檔:',len(hits));
    for path,strings in hits[:40]: print('疑似:',path,repr(strings))
    print('讀取錯誤:',len(errors));
    for e in errors[:20]: print('錯誤:',*e)
    print('根目錄:',*(str(x) for x in ROOTS),sep='\n  ')
    print('範圍限制: 僅以上明列根、路徑帶日期且 <=2026-12-07、Sportsbet_Odds / Ladbrokes_Odds JSON；不查其他命名或壓縮檔。')
if __name__=='__main__': main()
