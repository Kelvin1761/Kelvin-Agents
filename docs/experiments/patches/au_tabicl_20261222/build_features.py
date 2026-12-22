#!/usr/bin/env python3
"""Dev-only preliminary historical-form features; NOT a current-engine replay."""
import csv, gzip, json, os, re, sys
from collections import Counter
from pathlib import Path

ROOT = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-colab-dev/pack')
OUT = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-tabicl-20261222')
REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / '.agents/skills/au_racing/au_wong_choi_auto/scripts'))
sys.path.insert(0, str(REPO / '.agents/skills/shared_racing/scripts'))
from au_racing_engine.data_prep import _parse_formguide_entries

COLUMNS = ['race', 'date', 'n', 'distance_m', 'barrier', 'weight_kg', 'prior_runs', 'prior_formal_runs', 'prior_finishes_known', 'prior_wins', 'prior_top3', 'days_since_last']
def history(section, name, day, counts):
    entries = _parse_formguide_entries(section, name)
    good = []
    for e in entries:
        d = e.get('date')
        if not d or d >= day:
            counts['excluded_nonprior_or_undated'] += 1
        else:
            good.append(e)
    return sorted(good, key=lambda e: e['date'], reverse=True)

def main():
    if not os.path.ismount('/Volumes/Kelvin Hardisk 1'):
        raise RuntimeError('external volume not mounted')
    dates = json.loads((ROOT / 'dev_dates.json').read_text())
    if len(dates) != 110 or len(set(dates)) != 110 or min(dates) != '2026-08-05' or max(dates) != '2026-11-23':
        raise ValueError('unexpected frozen dev dates')
    allowed = set(dates)
    corpus = ROOT / 'corpus/au_dev_racing'
    OUT.mkdir(parents=True, exist_ok=True)
    counts = Counter(); missing = Counter(); daily = Counter()
    from datetime import date
    with gzip.open(OUT / 'features_preliminary.csv.gz', 'wt', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS); w.writeheader()
        for meeting in sorted(corpus.iterdir()):
            if not meeting.is_dir(): continue
            day = meeting.name[:10]
            if day not in allowed: raise ValueError('non-dev meeting: ' + meeting.name)
            for path in sorted(meeting.glob('Race_*_Logic.json')):
                logic = json.loads(path.read_text(encoding='utf-8'))
                number = int(path.stem.split('_')[1]); race = meeting.name + ':R' + str(number)
                fg = meeting / (day[5:] + ' Race ' + str(number) + ' Formguide.md')
                sections = {}
                if fg.is_file():
                    text = fg.read_text(encoding='utf-8')
                    heads = list(re.finditer(r'^\[(\d+)\]\s+(.+?) \((\d+)\)\s*$', text, re.M))
                    for i, head in enumerate(heads):
                        sections[head.group(1)] = (head.group(2), text[head.end():heads[i+1].start() if i+1 < len(heads) else len(text)])
                horses = logic.get('horses', {}); counts['races'] += 1; daily[day] += 1
                for n, horse in horses.items():
                    if not isinstance(horse, dict): continue
                    name, section = sections.get(str(n), ('', ''))
                    runs = history(section, name, day, counts) if section else []
                    formal = [e for e in runs if not e.get('is_trial')]
                    finishes = [e['finish_pos'] for e in formal if isinstance(e.get('finish_pos'), int)]
                    dist = re.search(r'\d+', str(logic.get('race_analysis', {}).get('distance', '')))
                    row = dict(race=race, date=day, n=n, distance_m=int(dist.group()) if dist else None,
                               barrier=horse.get('barrier'), weight_kg=horse.get('weight'),
                               prior_runs=len(runs) if section else None, prior_formal_runs=len(formal) if section else None,
                               prior_finishes_known=len(finishes) if section else None,
                               prior_wins=sum(v == 1 for v in finishes) if section else None,
                               prior_top3=sum(v <= 3 for v in finishes) if section else None,
                               days_since_last=(date.fromisoformat(day)-date.fromisoformat(runs[0]['date'])).days if runs else None)
                    for k,v in row.items():
                        if v is None or v == '': missing[k] += 1
                    w.writerow(row); counts['runners'] += 1
    summary = dict(counts=counts, days_present=len(daily), first=min(daily), last=max(daily), missing_rate={k: missing[k]/counts['runners'] for k in COLUMNS}, daily=dict(sorted(daily.items())), caveat='Preliminary form features only; no engine replay; PIT not proven')
    (OUT / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    print(json.dumps(summary, ensure_ascii=False))
if __name__ == '__main__': main()
