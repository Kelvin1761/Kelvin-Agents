#!/usr/bin/env python3
"""Read-only HKJC coverage audit. U means historical evidence insufficient, not zero.

Uses the same current meeting Logic files as field_health; snapshots are inspected
separately and never substitute a later version for the measured file.
"""
import csv
import datetime as dt
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
from wongchoi_paths import prediction_snapshot_dir, SnapshotArchiveOffline

DATA = Path.home() / 'WongChoiData/Wong Choi Horse Race Analysis/HK_Racing'
WEEKS = {40, 41, 42, 48, 49, 50, 51}
TARGET = {'2026-10-07', '2026-12-09', '2026-10-11'}

def facts_sections(path):
    if not path.is_file():
        return {}
    text = path.read_text(encoding='utf-8')
    return {m.group(1): m.group(2) for m in re.finditer(
        r'^### 馬號\s*(\d+)\s*—[^\n]*\n(.*?)(?=^### 馬號\s*\d+\s*—|\Z)', text, re.M | re.S)}

def history(section, jockey, present):
    block = section.split('人馬組合統計', 1)
    if len(block) < 2:
        return 'U:沒有可核對人馬來源', '', ''
    block = block[1].split('全段速剖面', 1)[0]
    full, _, recent = block.partition('近6場騎師歷史')
    pat = re.compile(r'^\s*\|\s*([^|]+)\|\s*(\d+)\s*\|', re.M)
    starts = sum(int(n) for name, n in pat.findall(full) if name.replace('← 今場', '').strip() == jockey)
    rows = re.findall(r'^\s*\|\s*\d+\s*\|[^|]*\|\s*([^|]+)\|\s*([^|]+)\|', recent, re.M)
    count = sum(1 for name, finish in rows if name.strip() == jockey and re.search(r'[1-9]', finish))
    if present:
        cat = '有輸出'
    elif rows and not count and starts:
        cat = 'E:近六仗截斷'
    elif rows and not count:
        cat = 'A:近六仗零次'
    elif not rows and not starts:
        cat = 'A:來源無紀錄'
    else:
        cat = 'U:需核對引擎實際輸入'
    return cat, str(count), str(starts)

def main():
    writer = csv.writer(sys.stdout)
    writer.writerow(['日期','場','馬號','馬','騎師','練馬師','邏輯檔','騎練來源清單','來源仗數','人馬來源檔','引擎組合輸出','組合分類','人馬分類','近六次數','全表次數'])
    meetings = []
    for base in (DATA, DATA / 'Archive'):
        if base.is_dir():
            meetings.extend(p for p in base.iterdir() if p.is_dir() and re.match(r'2026-\d\d-\d\d_', p.name))
    for meeting in sorted(meetings):
        day = meeting.name[:10]
        if dt.date.fromisoformat(day).isocalendar().week not in WEEKS:
            continue
        counts = Counter()
        try:
            snap = prediction_snapshot_dir(meeting, 'Prediction_Snapshots')
            snapshots = len(list(snap.iterdir())) if snap.is_dir() else 0
        except SnapshotArchiveOffline:
            snapshots = 'OFFLINE'
        for path in sorted(meeting.glob('Race_*_Logic.json')):
            race = re.search(r'Race_(\d+)_Logic', path.name).group(1)
            try:
                data = json.loads(path.read_text(encoding='utf-8'))
            except (OSError, ValueError) as exc:
                print(f'ERROR {path}: {exc}', file=sys.stderr)
                continue
            facts = meeting / f'{day[5:]} Race {race} Facts.md'
            manifest = [r.get('source', '') for r in (data.get('python_auto_run_contract') or {}).get('prior_sources', []) if 'jockey_trainer_combo_priors.csv' in r.get('source', '')]
            sections = facts_sections(facts) if day in TARGET else {}
            for no, horse in (data.get('horses') or {}).items():
                if not isinstance(horse, dict):
                    continue
                auto = horse.get('python_auto') or {}
                if not auto.get('feature_scores'):
                    continue
                adj = (auto.get('trainer_signal_detail') or {}).get('adjustments') or []
                combo = next((x for x in adj if isinstance(x, dict) and x.get('factor') == '騎練組合'), None)
                hist = next((x for x in adj if isinstance(x, dict) and x.get('factor') == '人馬歷史'), None)
                counts['n'] += 1
                counts['combo'] += bool(combo)
                counts['history'] += bool(hist)
                if day in TARGET:
                    hc, recent, full = history(sections.get(str(no), ''), horse.get('jockey',''), bool(hist))
                    # Aggregate priors are not stored in Logic/Facts. Missing evidence
                    # cannot establish A, B, C, or D, even if today's CSV exists.
                    category = '有輸出' if combo else 'U:當時騎練來源未保存或未找到'
                    counts[category] += 1
                    counts['history:'+hc] += 1
                    writer.writerow([day,race,no,horse.get('horse_name',''),horse.get('jockey',''),horse.get('trainer',''),path,';'.join(manifest) or '未記錄', '未知' if not combo else (re.search(r'拍檔(\d+)仗', combo.get('evidence', '')).group(1) if re.search(r'拍檔(\d+)仗', combo.get('evidence', '')) else '未知'),facts if sections else '', json.dumps(combo,ensure_ascii=False) if combo else '無',category,hc,recent,full])
        print(f'{day} week={dt.date.fromisoformat(day).isocalendar().week} combo={counts["combo"]}/{counts["n"]} history={counts["history"]}/{counts["n"]} snapshots={snapshots} categories={dict(counts)}',file=sys.stderr)

if __name__ == '__main__':
    main()
