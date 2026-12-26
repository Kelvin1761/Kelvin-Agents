"""Synthetic-only differential tests against a full-scan implementation."""
import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import random
import sys
import time
import tracemalloc
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import nba_featured_clv as C

NOW = datetime(2026,12,2,tzinfo=timezone.utc)
DAY = '2026-12-01'


def prior_for(pick, day_q, now):
    return C.clv_for(pick, day_q, now)


def prior_annotate(records, by_day):
    try:
        for r in records:
            try:
                pick = {**r, **r['legs'][0]}
                r['clv'] = prior_for(pick,by_day.get(r['day'],{}),NOW)
            except Exception:
                continue
    except Exception:
        pass


def fixtures(players=40, lines=12, n=240):
    q = {}
    for i in range(players):
        for j in range(lines):
            q[json.dumps([f'g{i//5}',f'p{i}','points',10.5+j])] = ['2026-12-01T21:00:00+00:00',1.9,2.0]
    rows = []
    for i in range(n):
        player=i%players
        rows.append({'day':DAY,'legs':[{'game_tag':f'g{player//5}','player':f'p{player}', 'market':'points',
             'ou_line':10.5+i%lines,'side':'over','p_fair':0.51,'start_time_utc':'2026-12-02T00:00:00+00:00',
             'published_at':'2026-12-01T20:00:00+00:00'}]})
    return rows, {DAY:q}


def actual(rows, by_day):
    with patch.object(C,'quotes',return_value=by_day):
        C.annotate(rows,'/synthetic','/synthetic',NOW)


def test_random_differential_malformed_and_order():
    rng=random.Random(6912)
    for trial in range(80):
        rows, by_day = fixtures(players=6,lines=4,n=16)
        items=list(by_day[DAY].items()); rng.shuffle(items); by_day[DAY]=dict(items)
        for row in rows:
            leg=row['legs'][0]
            leg['ou_line']=rng.choice([10.5,12.5,99])
            leg['side']=rng.choice(['over','under'])
            leg['published_at']=rng.choice(['2026-12-01T20:00:00+00:00','2026-12-01T21:30:00+00:00',None])
            if rng.randrange(8)==0: leg['start_time_utc']='2026-12-03T00:00:00+00:00'
        variants = ['bad-json', json.dumps({'not':'array'}), json.dumps(['g0','p0','points']),
                    json.dumps([['nested'],'p0','points',12.5]), json.dumps(['g0','p0','points',12.5,1])]
        if trial%3 == 0: by_day[DAY][rng.choice(variants)] = ['bad',1,2]
        if trial%7 == 0: del rows[0]['legs'][0]['game_tag']
        if trial%11 == 0: rows[1]['legs'][0]['player'] = ['nested']
        old,new=copy.deepcopy(rows),copy.deepcopy(rows)
        prior_annotate(old,by_day);actual(new,by_day)
        assert old == new


def test_duplicate_semantic_key_and_mutation_across_calls():
    rows, days=fixtures(players=2,lines=2,n=4)
    key=next(iter(days[DAY])); equivalent=json.dumps(json.loads(key),separators=(',',':'))
    days[DAY][equivalent]=['2026-12-01T21:05:00+00:00',1.8,2.1]
    old,new=copy.deepcopy(rows),copy.deepcopy(rows)
    prior_annotate(old,days);actual(new,days);assert old==new
    days[DAY].clear()
    old,new=copy.deepcopy(rows),copy.deepcopy(rows)
    prior_annotate(old,days);actual(new,days);assert old==new
    assert all(r['clv']['status']=='unavailable' for r in new)


def test_synthetic_work_and_peak_memory():
    rows, days=fixtures()
    original=json.loads
    def run(fn):
        calls=[0]
        def count(*a,**kw):
            calls[0]+=1
            return original(*a,**kw)
        item=copy.deepcopy(rows)
        tracemalloc.start(); begin=time.perf_counter()
        try:
            json.loads = count
            fn(item,days)
            elapsed=time.perf_counter()-begin
            _,peak=tracemalloc.get_traced_memory()
        finally:
            json.loads = original
            tracemalloc.stop()
        return item,calls[0],peak,elapsed
    old,old_calls,old_peak,old_sec=run(prior_annotate)
    new,new_calls,new_peak,new_sec=run(actual)
    assert old==new
    assert new_calls == 14880
    print(f'CLV synthetic decodes {old_calls}->{new_calls}; peak bytes {old_peak}->{new_peak}; seconds {old_sec:.3f}->{new_sec:.3f}')


def test_same_size_source_correction_visible_on_next_call():
    rows, days = fixtures(players=2, lines=2, n=1)
    first = copy.deepcopy(rows)
    actual(first, days)
    key = next(iter(days[DAY]))
    days[DAY][key] = ['2026-12-01T21:00:00+00:00', 2.0, 1.9]
    old, new = copy.deepcopy(rows), copy.deepcopy(rows)
    prior_annotate(old,days); actual(new,days)
    assert old == new
    assert first[0]['clv'] != new[0]['clv']


def test_invalid_matching_quote_retains_existing_record():
    rows, days = fixtures(players=2,lines=2,n=2)
    key = next(iter(days[DAY]))
    days[DAY][key] = ['bad-clock',1.9,2.0]
    rows[0]['clv'] = {'status':'previous'}
    old,new = copy.deepcopy(rows),copy.deepcopy(rows)
    prior_annotate(old,days); actual(new,days)
    assert old == new
    assert new[0]['clv'] == {'status':'previous'}
    assert new[1]['clv']['status'] == 'same_line'
