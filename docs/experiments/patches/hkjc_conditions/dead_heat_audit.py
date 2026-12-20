"""Pinned dev-only aggregate dead-heat coverage. Never reads dividends."""
from collections import Counter, defaultdict
import gzip
import json
from pathlib import Path
import re
from urllib.parse import parse_qs, urlparse
from bs4 import BeautifulSoup
import dataset

historic = dataset.replay.base.historic


def inspect(html, race, card, *, include_details=False):
    """Require official identity and exact starter/code/finish correspondence."""
    marker = re.search(r'''<div\b[^>]*class=["'][^"']*\bperformance\b[^"']*["'][^>]*>''', html)
    heading = re.search(r'''<div\b[^>]*class=["'][^"']*\braceMeeting_select\b[^"']*["'][^>]*>''', html)
    if not marker or not heading or heading.start() >= marker.start():
        raise ValueError('missing_heading_or_performance')
    end = html.find('</table>', marker.end())
    if end < 0:
        raise ValueError('truncated_performance')
    head = BeautifulSoup(html[heading.start():marker.start()], 'lxml')
    venue = race['venue'].replace('AWT', '')
    if not historic._page_identity(head, race['date'], race['race'], venue):
        raise ValueError('heading_mismatch')
    if race.get('awt'):
        tab = head.select_one('.race_tab')
        if not tab or historic.race_conditions(tab.get_text(' ', strip=True))[1] != '全天候跑道':
            raise ValueError('surface_mismatch')
    table = BeautifulSoup(html[marker.start():end+8], 'lxml').select('.performance table')
    if len(table) != 1:
        raise ValueError('performance_table_count')
    ids, numbers, positions, labels = set(), set(), {}, {}
    starters = 0
    withdrawn = 0
    uncertain_starters = False
    for tr in table[0].select('tr'):
        cells = tr.find_all('td', recursive=False)
        c = [x.get_text(' ', strip=True) for x in cells]
        if not c or c[:2] == ['名次', '馬號']:
            continue
        if len(c) < 3 or not re.fullmatch(r'[1-9][0-9]*', c[1]):
            raise ValueError('missing_or_invalid_horse_number')
        n = int(c[1])
        if n in numbers:
            raise ValueError('duplicate_number')
        numbers.add(n)
        links = cells[2].find_all('a', href=True)
        if len(links) != 1:
            raise ValueError('missing_horse_identity')
        values = parse_qs(urlparse(links[0]['href']).query).get('horseid', [])
        if len(values) != 1 or not re.fullmatch(r'HK_[0-9]{4}_[A-Z][0-9]{3}', values[0]):
            raise ValueError('invalid_horse_identity')
        code = values[0].rsplit('_', 1)[1]
        if not re.search(r'\(' + re.escape(code) + r'\)\s*$', c[2]):
            raise ValueError('visible_code_mismatch')
        if values[0] in ids:
            raise ValueError('duplicate_horse_identity')
        ids.add(values[0])
        if n not in card or card[n].get('HKJC馬匹ID') != values[0] or card[n].get('烙號') != code:
            raise ValueError('card_identity_mismatch')
        match = re.fullmatch(r'([1-9][0-9]*)(\s+平頭馬)?', c[0])
        if match:
            positions[n] = int(match[1]); labels[n] = bool(match[2]); starters += 1
        elif c[0].upper() in {'UR', 'PU', 'F', 'DNF'}:
            starters += 1
        elif c[0].upper() == 'TNP':
            uncertain_starters = True
        elif c[0].upper() in {'WV', 'WX', 'WV-A', 'WX-A', 'VOID', '退出'}:
            withdrawn += 1
        else:
            raise ValueError('unknown_nonfinish_status')
    if numbers != set(card):
        raise ValueError('card_roster_mismatch')
    expected = {h['n']: h['pos'] for h in race['horses']}
    if len(expected) != len(race['horses']) or expected != positions:
        raise ValueError('runner_or_position_mismatch')
    grouped = defaultdict(list)
    for n, pos in positions.items():
        grouped[pos].append(n)
    place = 1
    for position, runners in sorted(grouped.items()):
        if position != place:
            raise ValueError('inconsistent_finish_gaps')
        if any(labels[n] != (len(runners) > 1) for n in runners):
            raise ValueError('inconsistent_dead_heat_labels')
        place += len(runners)
    from hkjc_benter_place import places
    paid = places(starters) if starters >= 4 else 0
    ties = {p: len(ns) for p, ns in grouped.items() if len(ns) > 1}
    if not ties:
        raise ValueError('no_dead_heat')
    ambiguous = uncertain_starters or (starters == 6 and withdrawn > 0)
    result = {'win_tie': 1 in ties, 'place_boundary_tie': None if ambiguous else any(p <= paid < p + count for p, count in ties.items())}
    if include_details:
        result.update(positions=positions, starters=starters, withdrawn=withdrawn, uncertain_starters=uncertain_starters)
    return result


def run(root, raw, supplement):
    root, raw, supplement = map(Path, (root, raw, supplement))
    src = dataset.pinned(root / 'results/base.jsonl')
    cards = [json.loads(x) for x in src.read_bytes().splitlines()]
    bundle = dataset.pinned(root / 'dev_bundle.tar.gz')
    targets = {}
    for r in cards:
        pos = [h['pos'] for h in r['horses'] if type(h.get('pos')) is int and h['pos'] > 0]
        if len(pos) != len(set(pos)):
            targets[(r['date'], r['race'])] = r
    results = Counter(total_duplicate_races=len(targets))
    for race in targets.values():
        try:
            dataset.replay.base.declared_gap(race)
        except (KeyError, ValueError, TypeError, OverflowError):
            results['duplicates_invalid_card'] += 1
    for key, header, card in dataset.cards_from_bundle(bundle, cards):
        if key not in targets:
            continue
        race = targets[key]
        try:
            dataset.replay.base.declared_gap(race)
            card_class = 'valid_card'
        except (KeyError, ValueError, TypeError, OverflowError):
            card_class = 'invalid_card'
        if header.get('地點') != race['venue'].replace('AWT', ''):
            results['excluded_card_venue_mismatch'] += 1
            continue
        path = raw / f'{key[0]}_{key[1]}.html.gz'
        if not path.is_file():
            path = supplement / path.name
        try:
            if path.is_symlink() or path.stat().st_size > 8_000_000:
                raise ValueError('invalid_page')
            with gzip.open(path, 'rt', encoding='utf8') as fh:
                html = fh.read(8_000_001)
            if len(html) > 8_000_000:
                raise ValueError('oversize_page')
            details = inspect(html, race, card)
            results['verified'] += 1
            results['verified_' + card_class] += 1
            results['win_dead_heat'] += details['win_tie']
            results['place_boundary_unknown'] += details['place_boundary_tie'] is None
            results['place_boundary_dead_heat'] += details['place_boundary_tie'] is True
            results['both_boundaries'] += details['win_tie'] and details['place_boundary_tie'] is True
        except (OSError, EOFError, UnicodeError, KeyError, TypeError, ValueError) as e:
            reason = str(e) if isinstance(e, ValueError) else type(e).__name__
            results['excluded_' + reason] += 1
            results['excluded_' + card_class] += 1
    return dict(results)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('root'); parser.add_argument('raw'); parser.add_argument('supplement')
    args = parser.parse_args()
    print(json.dumps(run(args.root, args.raw, args.supplement), ensure_ascii=False, sort_keys=True))
