#!/usr/bin/env python3
"""Identity coverage gate for EXP-20261223-04. Model and evaluation are not implemented."""
import argparse
import json
import re
from collections import Counter
from pathlib import Path

START, END = '2020-09-01', '2024-07-31'


def card_identities(text):
    """Use the HKJC brand as canonical identity, whether or not an ID is present."""
    identities, duplicates = {}, set()
    for block in re.split(r'(?m)^馬號:\s*', text)[1:]:
        n = re.match(r'(\d+)', block)
        official = re.search(r'(?m)^HKJC馬匹ID:\s*(HK_\d{4}_([A-Z]\d{3}))\s*$', block)
        brand = re.search(r'(?m)^烙號:\s*([A-Z]\d{3})\s*$', block)
        if not n:
            continue
        number = int(n.group(1))
        if number in identities:
            duplicates.add(number)
            continue
        if official and brand and official.group(2) != brand.group(1):
            duplicates.add(number)
            continue
        if official or brand:
            identities[number] = official.group(2) if official else brand.group(1)
    for number in duplicates:
        identities.pop(number, None)
    return identities


def identity_coverage(base, corpus):
    count = matched = races = 0
    problems = Counter()
    examples = []
    with base.open(encoding='utf-8') as stream:
        for line in stream:
            x = json.loads(line)
            if 'horses' not in x:
                continue
            if not START <= x['date'] <= END:
                raise ValueError('Baseline contains a date outside the registered development window')
            races += 1
            meeting = x['meeting']
            if Path(meeting).name != meeting or not meeting.startswith(x['date'] + '_'):
                raise ValueError('Invalid meeting identifier')
            files = list((corpus / 'replay' / meeting).glob(f"* Race {int(x['race'])} 排位表.md"))
            ids = card_identities(files[0].read_text(encoding='utf-8')) if len(files) == 1 else {}
            if len(files) != 1:
                problems['missing_or_ambiguous_card'] += 1
            # A duplicate identity inside one race is ambiguous, even if the numbers differ.
            repeated = {v for v, n in Counter(ids.values()).items() if n > 1}
            for horse in x['horses']:
                count += 1
                ident = ids.get(horse['n'])
                if ident and ident not in repeated:
                    matched += 1
                else:
                    problems['missing_or_ambiguous_identity'] += 1
                    if len(examples) < 12:
                        examples.append([meeting, x['race'], horse['n']])
    return {'races': races, 'horses': count, 'matched': matched,
            'rate': matched / count if count else 0.0,
            'problems': dict(problems), 'examples': examples}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--base', type=Path, required=True)
    p.add_argument('--corpus', type=Path, required=True)
    a = p.parse_args()
    result = identity_coverage(a.base, a.corpus)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result['rate'] >= 0.99 else 1


if __name__ == '__main__':
    raise SystemExit(main())
