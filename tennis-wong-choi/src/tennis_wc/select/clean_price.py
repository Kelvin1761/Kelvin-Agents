"""研究用「乾淨賽前價」：任何用舊網球賠率嘅研究一律經呢度攞價（I137）。

每場取第一個合資格嘅賽前快照（MIN(id)；後面嘅可能係走地價），唔合資格就講明原因：
  * no_start    fixture 同原始頁面都冇開波時間 —— 分唔到係咪走地價
  * in_play     最早一個快照已經開咗波
  * disputed    賽果來源互相矛盾，或者 fixture 有爭議
  * no_raw      原始頁面唔見咗／搵唔返嗰場，核對唔到方向
  * suspended   第一個價嗰刻市場暫停或者未啟用
  * identity    原始頁面（投注選項為準）嘅球員對唔上 fixture，或者單打／雙打唔同
  * flipped     原始頁面證實 A/B 賠率調轉（2026-10-09 或之前有 79 行）；唔會幫手反返轉
  * bad_price   價唔合理或者同原始頁面唔一致
同一場有幾個編號會串連成一場，只出一個價；任何一個編號有爭議或者勝方唔同就成場剔走。
只讀資料庫；唔入評分、唔寫檔。
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timedelta, timezone

from tennis_wc.model.features.market import decimal_price as _price
from tennis_wc.sources.name_matching import normalise_player_name
from tennis_wc.store.payload_archive import PayloadArchiveError, read_payload
from tennis_wc.store.results import conflicting_result_matches


def _dt(value):
    try:
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc) if parsed.tzinfo else None


def _raw_event(conn, raw_id, event_id, cache):
    if raw_id not in cache:
        cache.clear()                       # 快照按 id 排，同一頁相連；只留一頁慳記憶體
        found = conn.execute('SELECT response_json FROM raw_api_responses WHERE id=?', (raw_id,)).fetchone()
        try:
            rows = json.loads(read_payload(conn, "raw_response", raw_id, found[0])) if found else []
        except (PayloadArchiveError, TypeError, ValueError):
            rows = []
        rows = rows if isinstance(rows, list) else [rows]
        cache[raw_id] = {}
        for row in rows:
            if isinstance(row, dict) and row.get('market', 'match_winner') == 'match_winner':
                cache[raw_id].setdefault(str(row.get('event_id')), []).append(row)
    found = cache[raw_id].get(str(event_id), [])
    return found[0] if len(found) == 1 else None


def _raw_sides(raw):
    """→ [(名, 價), (名, 價)]：以投注選項為準；冇選項先用頁面標題（標題試過寫錯球員名）。"""
    winner = [m for m in raw.get('markets') or [] if isinstance(m, dict) and m.get('market_key') == 'match_winner']
    selections = winner[0].get('selections') if len(winner) == 1 else None
    if isinstance(selections, list) and len(selections) == 2 and all(isinstance(x, dict) for x in selections):
        return [(x.get('selection_name'), _price(x.get('odds'))) for x in selections]
    return [(raw.get(f'player_{s}_name'), _price(raw.get(f'player_{s}_odds'))) for s in 'ab']


def _same_person(own_name, own_id, name, aliases):
    """只認全名、同一組字、最少兩個字嘅縮短寫法，或者已登記別名；淨係同姓唔算。"""
    if ('/' in str(own_name)) != ('/' in str(name)):
        return False                        # 單打同雙打唔可以撈亂
    own, wanted = normalise_player_name(own_name), normalise_player_name(name)
    if not own or not wanted:
        return False
    if own == wanted or aliases.get(wanted) == own_id:
        return True
    shorter, longer = sorted((Counter(own.split()), Counter(wanted.split())), key=lambda c: sum(c.values()))
    return sum(shorter.values()) >= 2 and not shorter - longer


def _side(row, name, aliases):
    """'a'／'b'／None；兩邊都似或者都唔似就唔估。"""
    hits = [side for side in 'ab' if _same_person(row[f'{side}_name'], row[f'player_{side}_id'], name, aliases)]
    return hits[0] if len(hits) == 1 else None


def _open_market(raw):
    """頁面寫明暫停或者市場未啟用嘅價買唔到，唔算賽前價；舊頁面冇寫就當開住。"""
    inner = raw.get('raw') if isinstance(raw.get('raw'), dict) else {}
    event, market = (inner.get(k) if isinstance(inner.get(k), dict) else {} for k in ('event', 'market'))
    return event.get('status') != 'SUSPENDED' and market.get('active') is not False


def _check(row, raw, min_lead, aliases):
    """→ (原因, 開波時間, A 價, B 價)；原因係 None 即合資格。"""
    fetched = _dt(row['fetched_at'])
    # 兩邊都有開波時間就用早嗰個：改期紀錄可能遲過實際抓價嗰刻知道嘅時間。
    starts = [t for t in (_dt(row['start_time_utc']), _dt((raw or {}).get('start_time_utc'))) if t]
    if not starts or fetched is None:
        return 'no_start', None, None, None
    start = min(starts)
    if fetched >= start - min_lead:
        return 'in_play', start, None, None
    if raw is None:
        return 'no_raw', start, None, None
    if not _open_market(raw):
        return 'suspended', start, None, None
    selections = _raw_sides(raw)
    price = {_side(row, name, aliases): value for name, value in selections}
    if set(price) != {'a', 'b'}:
        return 'identity', start, None, None
    if None in price.values():
        return 'bad_price', start, None, None
    stored = (_price(row['player_a_odds']), _price(row['player_b_odds']))
    page = (price['a'], price['b'])
    # 未連接賽程、或者連去另一個編號嘅快照，存低嘅次序係另一套，只核對係咪同一對價。
    if row['odds_match_id'] == row['match_id'] and stored != page:
        return ('flipped' if stored == page[::-1] else 'bad_price'), start, None, None
    if stored not in (page, page[::-1]):
        return 'bad_price', start, None, None
    return None, start, *page


def _same_match_groups(conn, since, until, aliases):
    """→ ({match_id: 組號}, {event_id: [match_id]}, {match_id: 賽程})。

    同日同一對手，或者同一賽事編號而球員亦對得上，先串連成同一場（可以隔幾個編號）。
    淨係賽事編號相同唔算：舊資料試過一個編號連錯 23 場唔同比賽。
    """
    parent = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    details = {m['match_id']: m for m in conn.execute(
        """SELECT m.id AS match_id, m.match_date, m.player_a_id, m.player_b_id, m.start_time_utc, m.market_event_id,
            pa.name AS a_name, pb.name AS b_name FROM matches m
        JOIN players pa ON pa.id=m.player_a_id JOIN players pb ON pb.id=m.player_b_id
        WHERE date(m.match_date) BETWEEN date(?, '-4 day') AND date(?, '+4 day')""",      # 同場編號實測可以差兩日，留多啲
        (since, until or '9999-12-20'))}
    by_event = {}
    for match_id, m in details.items():
        parent[find(match_id)] = find(('pair', m['match_date'], *sorted((m['player_a_id'], m['player_b_id']))))
        if m['market_event_id']:
            by_event.setdefault(str(m['market_event_id']), set()).add(match_id)
    for match_id, event_id in conn.execute('SELECT DISTINCT match_id, event_id FROM odds_snapshots WHERE match_id IS NOT NULL'):
        if match_id in details:
            by_event.setdefault(str(event_id), set()).add(match_id)
    for ids in by_event.values():
        ids = sorted(ids)
        for i, left in enumerate(ids):
            for right in ids[i + 1:]:
                m = details[right]
                sides = [_side(details[left], m['a_name'], aliases), _side(details[left], m['b_name'], aliases)]
                if set(sides) == {'a', 'b'}:
                    parent[find(right)] = find(left)
    return {match_id: find(match_id) for match_id in details}, by_event, details


def clean_prematch_prices(conn, since: str, until: str | None = None, *, bookmaker: str = 'Sportsbet',
                          min_lead: timedelta = timedelta(0)):
    """→ ({match_id: {odds_id, a, b, p_market, fetched_at, start}}, Counter(剔走原因，以場計))。

    同一場有幾個編號時，首價屬於邊個就用邊個（未連接嘅首價就用球員對得上嘅最細編號）；首價可能喺未連接賽程之前已經抓到。
    首價唔合資格就成場剔走，唔會用第二個快照補：補返嚟嘅可能已經唔係同一個時點。
    """
    if min_lead < timedelta(0):
        raise ValueError('min_lead 唔可以係負數')
    disputed = conflicting_result_matches(conn)
    has_aliases = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='player_aliases'").fetchone()
    aliases = dict(conn.execute('SELECT alias_norm, canonical_player_id FROM player_aliases')) if has_aliases else {}
    groups, by_event, details = _same_match_groups(conn, since, until, aliases)
    members, winners = {}, {}
    for match_id, group in groups.items():
        members.setdefault(group, []).append(match_id)
    # 勝方按「邊個人」比，唔按編號比：同一個人可以有兩個球員編號。跨編號淨係局數唔同就唔剔；
    # 同一編號內部來源互相矛盾，照 store/results.py 嘅共用標準剔（disputed）。
    for match_id, winner in conn.execute('SELECT match_id, winner_player_id FROM match_results'):
        if match_id in groups and winner is not None:
            m, ref = details[match_id], details[min(members[groups[match_id]])]
            name = {m['player_a_id']: m['a_name'], m['player_b_id']: m['b_name']}.get(winner)
            side = 'ab'[winner == ref['player_b_id']] if winner in (ref['player_a_id'], ref['player_b_id']) else _side(ref, name, aliases)
            winners.setdefault(groups[match_id], set()).add(side or winner)
    first, cache = {}, {}
    for odds in conn.execute("""SELECT id AS odds_id, match_id AS odds_match_id, event_id, player_a_odds, player_b_odds,
            raw_response_id, fetched_at FROM odds_snapshots WHERE market='match_winner' AND bookmaker=? ORDER BY id""", (bookmaker,)):
        match_id = odds['odds_match_id']
        if match_id is None:                # 未連接賽程嘅快照：要頁面球員對得上先算係嗰場
            ids = [i for i in by_event.get(str(odds['event_id']), ()) if groups[i] not in first]
            raw = _raw_event(conn, odds['raw_response_id'], odds['event_id'], cache) if ids else None
            names = [name for name, _ in _raw_sides(raw)] if raw else []
            match_id = next((i for i in sorted(ids) if {_side(details[i], n, aliases) for n in names} == {'a', 'b'}), None)
        if match_id in groups:
            first.setdefault(groups[match_id], (match_id, odds))
    prices, dropped = {}, Counter()
    for group, (match_id, odds) in first.items():
        ids = members[group]
        if not since <= details[match_id]['match_date'] <= (until or '9999-12-31'):
            continue
        if not disputed.isdisjoint(ids) or len(winners.get(group, ())) > 1:
            dropped['disputed'] += 1
            continue
        # 同場任何一個編號話開咗波就當開咗。
        starts = [details[i]['start_time_utc'] for i in ids if _dt(details[i]['start_time_utc'])]
        row = {**dict(details[match_id]), **dict(odds), 'start_time_utc': min(starts, key=_dt, default=None)}
        reason, start, a, b = _check(row, _raw_event(conn, odds['raw_response_id'], odds['event_id'], cache), min_lead, aliases)
        if reason:
            dropped[reason] += 1
            continue
        # members：同一場串連埋嘅全部編號（過往賠率實力要靠佢排走今場，唔理首價屬邊日）
        prices[match_id] = {'odds_id': odds['odds_id'], 'a': a, 'b': b, 'p_market': (1 / a) / (1 / a + 1 / b),
                            'fetched_at': odds['fetched_at'], 'start': start.isoformat(), 'members': sorted(ids)}
    return prices, dropped
