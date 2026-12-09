#!/usr/bin/env python3
"""Dev-only availability audit; never opens any later-date mobile page or BASE JSON."""
import json
from pathlib import Path
import pandas as pd

HERE = Path(__file__).resolve().parent
SCRATCH = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch')
MOBILE = Path('/Users/imac/WongChoiData/Wong Choi Horse Race Analysis/AU_Racing/AU_Mobile_Sectionals')


def main():
    keys = pd.read_csv(HERE.parent / 'stage0b/au_clean_eligible_base_dev_keys.csv', dtype={'date': str, 'meeting': str})
    keys['race_key'] = keys.date + '|' + keys.meeting + '|' + keys.race.astype(str)
    if keys.race_key.duplicated().any():
        raise ValueError('duplicate whitelist')
    a = pd.read_csv(SCRATCH / 't4-gbm/au_dev.csv.gz', low_memory=False)
    b = pd.read_csv(SCRATCH / 'racing-full/racing-stage1-au-raw.csv.gz', low_memory=False)
    for frame in (a, b):
        if frame.duplicated(['race_key', 'horse_number']).any():
            raise ValueError('duplicate runner')
        if (pd.to_datetime(frame.date, errors='raise') > pd.to_datetime(frame.dev_end, errors='raise')).any():
            raise ValueError('non-dev record')
    a = a[a.race_key.isin(keys.race_key)]
    b = b[b.race_key.isin(keys.race_key)]
    joined = a[['race_key', 'horse_number']].merge(b[['race_key', 'horse_number']], on=['race_key', 'horse_number'], how='left', validate='one_to_one', indicator=True)
    if not MOBILE.is_dir():
        raise FileNotFoundError(MOBILE)
    dates = sorted({p.name for p in MOBILE.iterdir() if p.is_dir() and len(p.name) == 10})
    matching = {day: len(list((MOBILE / day).glob('*.json.gz'))) for day in sorted(keys.date.unique())}
    summary = {'whitelist_races':len(keys), 'whitelist_dates':int(keys.date.nunique()), 'whitelist_start':keys.date.min(), 'whitelist_end':keys.date.max(), 'dev_races_found':int(a.race_key.nunique()), 'dev_runners':len(a), 'raw_joined_runners':int((joined._merge == 'both').sum()), 'mobile_store_first_directory':min(dates) if dates else None, 'mobile_store_last_directory':max(dates) if dates else None, 'whitelist_days_with_mobile_files':sum(v > 0 for v in matching.values()), 'whitelist_day_mobile_files':sum(matching.values()), 'raw_columns':list(b.columns), 'status':'blocked_no_matching_mobile_pages' if not any(matching.values()) else 'matching_pages_require_further_audit'}
    (HERE / 'au_sectional_audit.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
