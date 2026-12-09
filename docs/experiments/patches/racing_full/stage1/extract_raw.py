"""Attach available replay-card fields to the pre-existing dev runner table.

This is a coverage diagnostic, not a verified training dataset. In particular,
runner numbers alone do not prove identity and the source leaves retain their
original provenance. The AU whitelist is applied before any card is opened.
"""
import argparse
from pathlib import Path
import re

import pandas as pd


ROOT = Path(__file__).resolve().parents[5]
SCRATCH = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/t4-gbm')
HK = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/hkjc-history/replay_all')
AU = Path('/Users/imac/WongChoiData/Wong Choi Horse Race Analysis/AU_Racing')
WHITELIST = ROOT / 'docs/experiments/patches/racing_full/stage0b/au_clean_eligible_base_dev_keys.csv'


def field(text, pattern):
    m = re.search(pattern, text, re.M | re.I)
    return m.group(1).strip() if m else ''


def hk_card(meeting, race):
    day = meeting[:10]
    cards = list((HK / meeting).glob(f'* Race {race} 排位表.md'))
    if len(cards) != 1:
        return {}
    text = cards[0].read_text(encoding='utf-8')
    race_fields = {k: field(text, r'^' + label + r':[ \t]*([^\n]*)')
                   for k, label in {'distance': '路程', 'surface': '場地', 'class': '班次'}.items()}
    result = {}
    for match in re.finditer(r'^馬號:[ \t]*(\d+)[ \t]*\n(.*?)(?=^馬號:[ \t]*\d+[ \t]*$|\Z)', text, re.M | re.S):
        body = match.group(2)
        result[int(match.group(1))] = {**race_fields, 'source': str(cards[0]), 'date': day,
            **{k: field(body, r'^' + label + r':[ \t]*([^\n]*)') for k, label in
               {'name': '馬名', 'draw': '檔位', 'weight': '負磅', 'jockey': '騎師',
                'trainer': '練馬師', 'sire': '父系'}.items()}}
    return result


def au_card(meeting, race):
    candidates = [p / meeting for p in (AU, AU / 'Archive') if (p / meeting).is_dir()]
    if len(candidates) != 1:
        return {}
    cards = list(candidates[0].glob(f'* Race {race} Racecard.md'))
    if len(cards) != 1:
        return {}
    path = cards[0]
    text = path.read_text(encoding='utf-8')
    forms_path = path.with_name(path.name.replace('Racecard', 'Formguide'))
    forms = forms_path.read_text(encoding='utf-8') if forms_path.exists() else ''
    form_blocks = {int(m.group(1)): m.group(2) for m in re.finditer(
        r'^\[(\d+)\][ \t]+(.+?)(?=^\[\d+\][ \t]+|\Z)', forms, re.M | re.S)}
    race_fields = {'distance': field(text, r'^RACE \d+[^\n]*?[ \t](\d+m)'),
                   'surface': field(text, r'^Track:[ \t]*([^|\n]*)'),
                   'class': field(text, r'^RACE \d+[^\n]*\|[ \t]*([^\n]+)')}
    result = {}
    for m in re.finditer(r'^(\d+)\.[ \t]+(.+?)(?=^\d+\.[ \t]+|\Z)', text, re.M | re.S):
        no, body = int(m.group(1)), m.group(2)
        title = body.splitlines()[0]
        form = form_blocks.get(no, '')
        result[no] = {**race_fields, 'source': str(path),
            'name': re.sub(r'\s*\(\d+\)\s*$', '', title).strip(),
            'draw': field(title, r'\((\d+)\)'), 'weight': field(body, r'Weight:[ \t]*([^|\n]+)'),
            'jockey': field(body, r'Jockey:[ \t]*([^|\n]+)'),
            'trainer': field(body, r'Trainer:[ \t]*([^|\n]+)'),
            'sire': field(form, r'Sire:[ \t]*([^|\n]+)')}
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--platform', required=True, choices=('hkjc', 'au'))
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    # The input was already exported as dev only; never read the original corpus.
    df = pd.read_csv(SCRATCH / f'{args.platform}_dev.csv.gz')
    if args.platform == 'hkjc':
        if (df.date > '2024-07-31').any():
            raise ValueError('HKJC data beyond dev')
        keys = [(r.race_key.rsplit('|', 1)[0], int(r.race_key.rsplit('|', 1)[1]))
                for r in df.itertuples()]
        card = hk_card
    else:
        allowed = pd.read_csv(WHITELIST)
        allowed_keys = {f'{r.date}|{r.meeting}|{r.race}' for r in allowed.itertuples()}
        df = df[df.race_key.isin(allowed_keys)].copy()
        keys = [(r.race_key.split('|')[1], int(r.race_key.rsplit('|', 1)[1]))
                for r in df.itertuples()]
        card = au_card
    cache = {key: card(*key) for key in sorted(set(keys))}
    raw = [cache[key].get(int(number), {}) for key, number in zip(keys, df.horse_number)]
    raw = pd.DataFrame(raw).add_prefix('raw__')
    result = pd.concat([df.reset_index(drop=True), raw], axis=1)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    result.to_csv(args.out, index=False, compression='gzip')
    print(f'{args.platform}: {len(result)} runners, {result.race_key.nunique()} races')
    for col in raw.columns:
        print(f'{col}: {raw[col].fillna("").astype(str).str.strip().ne("").sum()}/{len(raw)}')


if __name__ == '__main__':
    main()
