"""Bind archived WIN runner identities and status, as observed at prediction and settlement."""
from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from datetime import datetime

import pandas as pd

from rebuild import ARCHIVE, AU, MAX_DEV_END, OUT, PACK, START, V3
sys.path.insert(0, str(AU / 'au_wong_choi_auto/scripts'))
from au_bsp import norm
from au_result_identity import normalize_venue_name, venue_alias

REMOVED = {'REMOVED', 'REMOVED_VACANT'}


def timestamp(value):
    if not value:
        return None
    at = datetime.fromisoformat(value.replace('Z', '+00:00'))
    return int(at.timestamp() * 1000) if at.tzinfo is not None else None


def stream(path):
    if path.is_file():
        with path.open() as rows:
            for line in rows:
                if line.strip():
                    yield json.loads(line)


def records(path, *, closed=False):
    rows = {}
    for m in stream(path):
        if closed and m.get('status') != 'CLOSED':
            continue
        rows[m['market']] = m
    return rows


def choose_market(field, markets):
    day, meeting, rn = field.race_id.iloc[0].split('|')
    matched = []
    for m in markets:
        if not re.match(rf'^R{int(rn)}\b', m.get('name','')) or m.get('type','WIN') != 'WIN':
            continue
        if not (normalize_venue_name(meeting) == normalize_venue_name(m.get('venue')) or venue_alias(meeting, m.get('venue'))):
            continue
        if (m.get('start') or '')[:10] != day:
            continue
        names = defaultdict(list)
        for n, horse in zip(field.horse_no, field.horse):
            names[norm(horse)].append(n)
        numbers = {}
        for row in m['runners']:
            match = re.match(r'^(\d+)\.\s*(.+)', row['name'])
            horse_name = norm(row['name'])
            if match:
                n = int(match[1])
            elif len(names[horse_name]) == 1:
                n = names[horse_name][0]
            else:
                continue
            if n in numbers:
                raise ValueError(f"duplicate runner {m['market']} #{n}")
            numbers[n] = horse_name, row['id']
        overlap = [(h, numbers[n]) for n,h in zip(field.horse_no,field.horse) if n in numbers]
        if overlap and all(norm(h) == name for h,(name,_) in overlap):
            matched.append((m,numbers))
    return matched[0] if len(matched) == 1 else None


def at_cutoff(snaps, cutoff, jump):
    """Absent runner is unknown. Conflicting observations at one timestamp fail closed."""
    if cutoff is None or jump is None or cutoff >= jump:
        return {}
    by_runner = {}
    for snap in snaps:
        if snap.get('inplay') is not False or snap.get('status') != 'OPEN' or not 0 < snap['ts'] <= cutoff:
            continue
        for runner in snap['runners']:
            key, state = runner['id'], (snap['ts'],runner['status'])
            last = by_runner.get(key)
            if last and last[0] == state[0] and last != state:
                raise ValueError('conflicting runner status at cutoff')
            if not last or state[0] > last[0]:
                by_runner[key] = state
    return by_runner


def build(features, labels, root=ARCHIVE/'betfair-market-log', au=PACK/'corpus/au_dev_racing'):
    data = features.merge(labels[['race_id','horse_no','finish_pos']], on=['race_id','horse_no'],validate='one_to_one')
    if len(data) != len(features):
        raise ValueError('missing label keys')
    out = []
    for day, group in data.groupby('date'):
        if not START <= day <= MAX_DEV_END:
            raise ValueError('non-dev day')
        folder = root / day
        markets = records(folder / 'catalogue.jsonl')
        if not markets:
            continue
        settlements = records(folder / 'settle.jsonl', closed=True)
        selected = {}
        for rid, field in group.groupby('race_id'):
            result = choose_market(field, markets.values())
            if result:
                market, numbers = result
                _, meeting, rn = rid.split('|')
                if '/' in meeting or meeting[:10] != day:
                    raise ValueError('invalid meeting')
                logic = json.loads((au / meeting / f'Race_{rn}_Logic.json').read_text())
                capture = (logic['race_analysis'].get('full_time_speed') or {}).get('prediction_at')
                selected[rid] = (market, numbers, field, timestamp(capture))
        relevant = {market['market'] for market,*_ in selected.values()}
        snapshots = defaultdict(list)
        for snap in stream(folder/'snapshots.jsonl'):
            if snap['market'] in relevant:
                # No prices survive this projection.
                snapshots[snap['market']].append({**{k:snap.get(k) for k in ('status','inplay','ts')},
                    'runners':[{k:r.get(k) for k in ('id','status')} for r in snap['runners']]})
        for rid,(market,numbers,field,cutoff) in selected.items():
            mid = market['market']
            before = at_cutoff(snapshots[mid], cutoff, timestamp(market['start']))
            after = {r['id']:r['status'] for r in settlements.get(mid,{}).get('runners',[])}
            # A void market does not prove that all its horses withdrew.
            if 'WINNER' not in after.values():
                after = {}
            for n, pos in zip(field.horse_no, field.finish_pos):
                if n not in numbers:
                    continue
                _, runner = numbers[n]
                seen, prior = before.get(runner, (None,None))
                final = after.get(runner)
                if (prior in REMOVED or final in REMOVED) and pd.notna(pos):
                    raise ValueError(f"removed with finish {rid} #{n}")
                if pd.notna(pos) and final in ('WINNER','LOSER') and (pos == 1) != (final == 'WINNER'):
                    raise ValueError(f"winner status contradicted {rid} #{n}")
                if prior in REMOVED and final in ('WINNER','LOSER'):
                    raise ValueError(f"withdrawal contradicted {rid} #{n}")
                out.append(dict(race_id=rid, horse_no=n, market=mid, runner=runner, cutoff_ms=cutoff,
                                seen_ms=seen, prior=prior, settled=final))
    return pd.DataFrame(out)


def card_state(text, number, horse):
    from au_betting import RE_CARD_LINE
    from au_racing_engine.source_alignment import RACECARD_HORSE_RE
    lines = [m[0] for m in RE_CARD_LINE.finditer(text) if int(m[1])==number]
    if not lines:
        return 'absent'
    if len(lines) != 1:
        raise ValueError('duplicate sealed card number')
    parts = re.split(r'\s+-\s*status\s*:\s*',lines[0],maxsplit=1,flags=re.I)
    match = RACECARD_HORSE_RE.fullmatch(parts[0].strip())
    name = match[1] if match else parts[0].split('.',1)[-1].strip()
    if norm(name) != norm(horse):
        return 'name_mismatch'
    return 'removed' if len(parts)==2 and parts[1].strip().casefold()=='scratched' else 'listed'


def card_rosters(features, root):
    from au_betting import _racecard
    cards = annotations = 0
    intersection = []
    for rid,field in features.groupby('race_id'):
        day,meeting,rn = rid.split('|')
        if not START <= day <= MAX_DEV_END or meeting[:10] != day or '/' in meeting or not rn.isdigit():
            raise ValueError('invalid dev racecard key')
        _,removed = _racecard(root/meeting,int(rn))
        cards += bool(removed)
        annotations += len(removed)
        intersection.extend(dict(race_id=rid,horse_no=int(n)) for n in sorted(removed.intersection(field.horse_no)))
    return dict(cards_with_scratches=cards,scratched_runners=annotations,roster_intersection=intersection)


def verify_cards():
    from wongchoi_paths import AU_RACING, prediction_snapshot_dir
    sys.path.append(str(AU.parent/'shared_racing/scripts'))
    from sealed_snapshot import SealedSnapshot, load_manifest
    field = pd.read_csv(OUT/'status_local.csv.gz',dtype={'market':str})
    removed = field[field.settled.isin(REMOVED)].merge(pd.read_csv(V3/'features.csv.gz',usecols=['race_id','horse_no','horse']),
                                                       on=['race_id','horse_no'],validate='one_to_one')
    removed['meeting'] = removed.race_id.str.split('|',regex=False).str[1]
    states = defaultdict(set)
    explicit = []
    for i,(meet,group) in enumerate(removed.groupby('meeting'),1):
        if not START <= meet[:10] <= MAX_DEV_END or '/' in meet:
            raise ValueError('non-dev meeting')
        markets = records(ARCHIVE/'betfair-market-log'/meet[:10]/'catalogue.jsonl')
        folder = AU_RACING/'Archive'/meet
        if not folder.is_dir():
            folder = AU_RACING/meet
        for mp in prediction_snapshot_dir(folder).glob('*/manifest.json'):
            doc,_ = load_manifest(mp)
            at = timestamp(doc.get('created_at'))
            if not at or at>group.cutoff_ms.max() or doc.get('event_id')!=meet or doc.get('domain')!='au' or doc.get('append_only') is not True:
                continue
            snap = SealedSnapshot(mp.parent)
            if not snap.verified:
                continue
            files = {item['name'] for item in doc['files']}
            for row in group.itertuples():
                jump = timestamp(markets[row.market]['start'])
                rn = row.race_id.rsplit('|',1)[1]
                filename = f'{meet[5:10]} Race {rn} Racecard.md'
                if filename not in files or jump is None or not at <= row.cutoff_ms < jump:
                    continue
                state = card_state(snap.read(filename).decode(),row.horse_no,row.horse)
                states[state].add((row.race_id,row.horse_no))
                if state=='removed':
                    explicit.append(dict(race_id=row.race_id,horse_no=row.horse_no,seal=mp.parent.name,at_ms=at))
        if i%10==0:
            print('sealed meetings',i,flush=True)
    result = dict(total=len(removed),meetings=removed.meeting.nunique(),seen_on_prior_cards=len(states['listed']|states['removed']),
                  absent_on_at_least_one_prior_card=len(states['absent']),name_mismatches=len(states['name_mismatch']),explicit=explicit)
    (OUT/'archived-cards-101.json').write_text(json.dumps(result,indent=2))
    print(result)


if __name__ == '__main__':
    if sys.argv[1:] == ['--card-rosters']:
        from prepare import locked_inputs
        result = card_rosters(locked_inputs()[0],PACK/'corpus/au_dev_racing')
        (OUT/'card-rosters.json').write_text(json.dumps(result,indent=2))
        print(result)
        sys.exit(0)
    if sys.argv[1:] == ['--verify-cards']:
        verify_cards()
        sys.exit(0)
    if not ARCHIVE.parent.is_mount():
        raise ValueError('external archive is not mounted')
    OUT.mkdir(exist_ok=True)
    from prepare import locked_inputs
    result = build(*locked_inputs())
    dest = OUT/'status_local.csv.gz'
    tmp = dest.with_suffix('.tmp.gz')
    result.to_csv(tmp,index=False)
    tmp.replace(dest)
    print('matched, pre-removed, settled-removed',len(result),result.prior.isin(REMOVED).sum(),
          result.settled.isin(REMOVED).sum())
