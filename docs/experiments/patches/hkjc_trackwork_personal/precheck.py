"""Dev-only coverage precheck for EXP-20261222-35; no effect estimation.

Uses the original parsers and pre-2024/25 result files only. Baseline rows outside
this range are never decoded. This precheck does not implement the candidate fits.
"""
import bisect
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / 'docs/experiments/patches/hkjc_trackwork'))
sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing/hkjc_reflector/scripts'))
sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing/hkjc_race_extractor/scripts'))
import features as tw_features  # noqa: E402
import hkjc_history_replay_pit as pit  # noqa: E402

BASE = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/hkjc-history/analysis/replay_all/v4/cons/base_venue_age.jsonl')
END = '2024-09-01'
START = '2022-09-01'


def run():
    df = pit.old_season_rows(END)
    df = df[df.Rank.notna()].copy()
    wanted = set(df.HorseID.dropna())
    original_glob = tw_features.glob.glob
    tw_features.glob.glob = lambda pattern: [p for p in original_glob(pattern) if p.rsplit("_", 1)[-1].split(".")[0] in wanted]
    try:
        tw = tw_features.load_tw()
    finally:
        tw_features.glob.glob = original_glob
    df = df[df.HorseID.isin(tw)].copy()
    df['d'] = df.Date.astype(str).str[:10]
    df = df.sort_values('d')
    last = {}
    counts = defaultdict(lambda: [0, 0])
    byday = defaultdict(list)
    for r in df.itertuples():
        byday[r.d].append(r)
    features = {}
    for day in sorted(byday):
        # Compute entire day before updating any results.
        usable = {}
        for r in byday[day]:
            prior = counts[r.HorseID]
            lr = last.get(r.HorseID)
            rows = tw[r.HorseID]
            dates = [x['date'] for x in rows]
            before = rows[:bisect.bisect_left(dates, day)]
            has = bool(before)
            key = (day, int(r.RaceNo), int(r.Rank))
            value = (has, bool(lr), min(prior) >= 2)
            features[key] = value if key not in features else None
            usable[r.HorseID] = has and bool(lr)
        for r in byday[day]:
            last[r.HorseID] = day
            if usable[r.HorseID]:
                counts[r.HorseID][int(r.Rank > 3)] += 1
    out = Counter()
    date_pattern = re.compile(r'"date"\s*:\s*"(\d{4}-\d\d-\d\d)"')
    with BASE.open(encoding='utf-8') as f:
        for line in f:
            match = date_pattern.search(line)
            if not match or not START <= match.group(1) < END:
                continue
            x = json.loads(line)
            if 'horses' not in x:
                continue
            out['baseline_races'] += 1
            matched = []
            for h in x['horses']:
                if not h.get('pos'):
                    continue
                out['baseline_runners'] += 1
                feat = features.get((x['date'], int(x['race']), int(h['pos'])))
                if feat and feat[0]:
                    matched.append(feat)
            if len(matched) < 4:
                continue
            out['eligible_races'] += 1
            out['covered_runners'] += len(matched)
            out['w2_prev_race'] += sum(f[1] for f in matched)
            out['w1_history'] += sum(f[1] and f[2] for f in matched)
            out['w1_races'] += int(sum(f[1] and f[2] for f in matched) >= 1)
    print(json.dumps(out, ensure_ascii=False, indent=2))

if __name__ == '__main__':
    run()
