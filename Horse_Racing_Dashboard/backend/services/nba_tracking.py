"""Read-only $1 model tracking from verified, immutable NBA publications.

One first formal or steady research candidate per date/game. Never reprice a record.
The market ledger supplies only verified final outcomes, never recommendations.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import os
import re
from pathlib import Path
import sys
from types import SimpleNamespace

from .nba_published_analysis import _time, first_publications, verified_published_reports
from .multisport_exporter import _read_json, leg_identity


TRACKING_START_DATE = "2026-10-25"
STEADY_POLICIES = {"banker-steady-b2-v1", "banker-steady-c-ms2-v1"}


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _verified_settlement(row):
    try:
        settled = datetime.fromisoformat(str(row.get('settled_at')).replace('Z', '+00:00'))
    except (TypeError, ValueError):
        return False
    return (settled.tzinfo is not None and settled <= datetime.now(timezone.utc)
            and re.fullmatch(r'[0-9a-f]{64}', str(row.get('results_sha256') or '')) is not None
            and (row.get('outcome') == 'void' or _number(row.get('actual'))))


def _key(tag, leg):
    market = str(leg.get('stat') or leg.get('market') or '').lower().replace('3pm', 'fg3m')
    line = leg.get('line')
    return (tag, leg.get('player'), market, float(line) if _number(line) else None, leg.get('side') or 'over')


# EXP-20261129-10 修訂 2 (Kelvin 2026-11-29「use it for tonight's analysis for tmr's games」): on the switch day a
# morning refresh under C may replace (or, after a B2 NO BET, create) the slip of a B2 21:00 publication. One direction
# only: a C publication is never replaced by a B2 refresh. The record then carries C's rule and stop-loss policy.
SGM_UPGRADES = {('banker-b2-v1', 'banker-c-ms2-v1')}
SGM_SWITCH_DAY = '2026-11-30'   # the only target date whose B2 21:00 slips may be upgraded by a C morning refresh


# Kelvin 2026-12-01：「唔要朝早換注單，多數注前一晚已經落咗。」由呢個賽日起，21:00 已出嘅 SGM 注單
# 唔會被朝早 final refresh 替換或者作廢；之前嘅賽日照舊（唔改寫已記錄歷史，包括 11-30 C 取代 B2）。
NO_MORNING_CHANGE_FROM = '2026-12-02'


def _upgrade(published_rule, refresh_rule, day, role):
    return role == 'final_refresh' and day == SGM_SWITCH_DAY and (published_rule, refresh_rule) in SGM_UPGRADES


def _slip_profit(state, odds):
    from .nba_payout import profit
    value = profit(state, odds)
    return round(value, 2) if state == 'won' and value is not None else value


def settle_sgm(odds, states):
    """Apply the dashboard's whole-slip void and settlement policy."""
    state = ('void' if 'void' in states else 'unpriced' if not _number(odds)
             else 'lost' if 'lost' in states else 'pending' if 'pending' in states else 'won')
    profit = _slip_profit(state, odds)
    return state, profit


def _research_card(sidecar, odds, day, tag, published):
    from .nba_latest_analysis import _review_price
    import hashlib
    for candidate in sidecar.get('review_candidates', []):
        if (not isinstance(candidate, dict) or candidate.get('candidate_id') != 'steady'
                or not isinstance(candidate.get('version'), str) or not candidate['version'].strip()
                or candidate.get('analysis_only') is not True or candidate.get('decision') != 'OBSERVE'):
            continue
        legs = candidate.get('legs')
        if (not isinstance(legs, list) or not 2 <= len(legs) <= 4
                or any(not isinstance(l, dict) or not l.get('player') or not _number(l.get('line'))
                       or l['line'] <= 0 or not (l.get('market') or l.get('category')) for l in legs)):
            continue
        price, _ = _review_price(candidate, odds)
        quote = candidate.get('sgm_quote') or {}
        try:
            captured = datetime.fromisoformat(str(quote.get('captured_at')).replace('Z', '+00:00'))
            if captured > datetime.fromisoformat(published):
                price = None
        except (TypeError, ValueError):
            price = None
        identity = hashlib.sha256(json.dumps(legs, sort_keys=True).encode()).hexdigest()[:16]
        return {'id':f'nba:{day}:{tag}:research:{identity}', 'event_name':tag.replace('_', ' @ '),
                'odds':price, 'tracking_kind':'research', 'model_version':candidate['version'],
                'model_probability':candidate.get('model_probability'),
                'legs':[{**l, 'stat':l.get('category') or str(l.get('market')).upper()} for l in legs]}
    return None


FEATURED_START_DATE = "2026-11-11"   # EXP-20261110-01: first forward target date


def _valid_pick(pick):
    return (isinstance(pick, dict) and pick.get('side') in ('over', 'under') and pick.get('player')
            and pick.get('market') in ('pts', 'reb', 'ast', 'fg3m') and _number(pick.get('ou_line'))
            and not float(pick['ou_line']).is_integer() and _number(pick.get('price')) and pick['price'] > 1
            and _number(pick.get('edge')))


def _ladbrokes_joint(legs):
    """Use the report's joint calculation on probabilities frozen in the slip."""
    if not legs or any(not _number(leg.get('p_final')) or not 0 <= leg['p_final'] <= 1 for leg in legs):
        return None
    nba = Path(__file__).resolve().parents[3] / '.agents' / 'skills' / 'nba'
    if str(nba) not in sys.path:
        sys.path.insert(0, str(nba))
    from nba_engine.report import joint
    return round(joint([SimpleNamespace(p_final=leg['p_final']) for leg in legs]), 10)


def _featured_engine():
    nba = Path(__file__).resolve().parents[3] / '.agents' / 'skills' / 'nba'
    if str(nba) not in sys.path:
        sys.path.insert(0, str(nba))
    from nba_engine import featured
    return featured


def _daily_top(picks):
    return _featured_engine().daily_top(picks)


def _withdrawn(sources, *, legacy=False, filename=None, on_unavailable=None, strict=False):
    """game_tag → availability entry for 精選 whose Sportsbet O/U was pulled before tip-off."""
    auto = Path(__file__).resolve().parents[3] / '.agents' / 'skills' / 'nba' / 'nba_daily_auto'
    if str(auto) not in sys.path:
        sys.path.insert(0, str(auto))
    import nba_featured_availability as availability
    return availability, availability.withdrawn(sources, filename=filename or ('Featured_Availability_Legacy.json' if legacy else availability.FILE), on_unavailable=on_unavailable, strict=strict)


WITHDRAWN_NOTE = '開賽前已收盤，照計'


def _featured_records(day, day_picks, actuals, sources=(), *, settlements=None, availability_filename=None, on_unavailable=None, guard_unavailable=False, strict_availability=False, shadow_tags=(), settle_withdrawn=False):
    """First verified publication per game, then the same-day cap; settled from the box score.

    settle_withdrawn=False（預設，舊口徑 Kelvin 2026-11-17）：開波前 Sportsbet 收咗盤 = void 不計。
    凍結 forward 評估器、shadow 臂、learning_split 都用預設，判決口徑不變。
    settle_withdrawn=True（D32，Kelvin 2027-01-01）：收盤只做資料（withdrawn_at + 標籤），有實數就照
    21:00 原線原價計輸贏；冇上陣（賽果 void）先 void；未有賽果 = pending。只由正式出口（dashboard、
    postgame／ROI 板、精選 card、覆盤）打開。
    """
    if day < FEATURED_START_DATE or not day_picks:
        return []
    unavailable = False
    def read_failed():
        nonlocal unavailable
        unavailable = True
        if on_unavailable:
            on_unavailable()
    availability, pulled = _withdrawn(sources, filename=availability_filename, on_unavailable=read_failed, strict=strict_availability)
    if shadow_tags:
        from nba_featured_shadow_record import availability_file
        _, shadow_pulled = _withdrawn(sources, filename=availability_file('v3_card'),
                                      on_unavailable=read_failed, strict=strict_availability)
        pulled = {**{tag: info for tag, info in pulled.items() if tag not in shadow_tags},
                  **{tag: info for tag, info in shadow_pulled.items() if tag in shadow_tags}}
    meta = {id(p): (tag, report, odds, published) for p, tag, report, odds, published in day_picks}
    out = []
    for pick in _daily_top([{**p, 'game_tag': tag} for p, tag, *_ in day_picks]):
        tag = pick['game_tag']
        _, report, odds, published = next(v for k, v in meta.items() if v[0] == tag)
        row = actuals.get((tag, pick['player'], pick['market']), {})
        exact = (settlements or {}).get(_key(tag, {**pick, 'line': pick['ou_line']}), {})
        gone = pulled.get(tag) if availability.matches(pulled.get(tag), pick) else None
        if row.get('outcome') == 'void' or (gone and not settle_withdrawn):
            state, actual = 'void', 'void'
        elif unavailable and guard_unavailable and not settle_withdrawn:
            state, actual = 'pending', None
        elif _number(row.get('actual')):
            actual = row['actual']
            won = actual > pick['ou_line'] if pick['side'] == 'over' else actual < pick['ou_line']
            state = 'won' if won else 'lost'
        else:
            state, actual = 'pending', None
        settled, start = _time(exact.get('settled_at')), _time(odds.get('event_start_time'))
        minutes = None
        if (settled and start and settled > start and exact.get('actual') == actual
                and exact.get('side') == pick['side'] and (state, exact.get('outcome')) in
                {('won', 'hit'), ('lost', 'miss')}):
            minutes = exact.get('minutes')
        profit = _slip_profit(state, pick['price'])
        why = _featured_why(report, pick)
        buffer = _featured_buffer(report, pick)
        out.append({'id': f'nba:{day}:{tag}:featured', 'day': day, 'event_name': tag.replace('_', ' @ '),
                    'game_tag': tag, 'start_time_utc': odds.get('event_start_time'), 'published_at': published,
                    'sportsbet_event_id': odds.get('sportsbet_event_id'),
                    'snapshot_id': report.parent.name,
                    **({'snapshot_published_at': pick['snapshot_published_at']} if 'snapshot_published_at' in pick else {}),
                    'odds': pick['price'], 'stake': 1,
                    'tracking_kind': 'featured', 'rule': pick.get('rule'),
                    'edge': pick['edge'], 'p_model': pick.get('p_model'), 'p_fair': pick.get('p_fair'),
                    **({k: pick.get(k) for k in ('official_source', 'official_reason', 'ev')}
                       if 'official_source' in pick else {}),
                    # EXP-20261231-01：只有開關開咗嘅封存先有（退回現行新底嘅原因）
                    **({'absence_status': pick['absence_status']} if 'absence_status' in pick else {}),
                    'state': state, 'profit': profit,
                    **({'availability_unverified': True} if guard_unavailable and unavailable and not gone and state != 'void' and not settle_withdrawn else {}),
                    **({'void_reason': 'market_withdrawn', 'withdrawn_at': gone.get('withdrawn_at')} if gone and not settle_withdrawn else
                       {'void_reason': row['void_reason']} if row.get('void_reason') else {}),
                    **({'withdrawn_at': gone.get('withdrawn_at'), 'withdrawn_note': WITHDRAWN_NOTE} if gone and settle_withdrawn else {}),
                    'legs': [{'player': pick['player'], 'team': pick.get('team') or '', **leg_identity(pick), 'market': pick['market'],
                              'stat': pick.get('stat'), 'ou_line': pick['ou_line'], 'side': pick['side'],
                              'price': pick['price'], 'state': state, 'actual': actual, 'signed_buffer': buffer,
                              'minutes': minutes, 'mu': pick.get('mu'), 'median': pick.get('median'),
                              'p_over_model': pick.get('p_over_model'),
                              'settled_at': row.get('settled_at'), 'why': why}],
                    'settled_at': row.get('settled_at')})
    return out


BACKFILL_RULE = 'nba-featured-ou-backfill-v1'
BACKFILL_RULES = (BACKFILL_RULE, 'nba-featured-ou-backfill-v2')   # v2 = 得分緩衝 1.5（EXP-20261223-14）
# 規則 21:00 之後先批，得呢一注由人手（開波前）補記；其他一律唔認
BACKFILL_MANUAL = ('2026-12-23', 'DET_OKC', 'John Collins', 'pts', 14.5, 'under', 1.8)


def _backfill_pick(roots, day, tag, report, sidecar, odds, published):
    """(補位注, 發佈時間)；冇就 (None, None)。人手補記一定要對得上封存快照同早過開波。"""
    for pick in sidecar.get('featured_backfill') or []:
        if _valid_pick(pick) and pick.get('rule') in BACKFILL_RULES:
            return pick, published
    if (day, tag) != BACKFILL_MANUAL[:2]:
        return None, None
    tip = datetime.fromisoformat(str(odds['event_start_time']).replace('Z', '+00:00'))
    found = False
    for root in roots:
        path = Path(root) / 'forward' / 'featured_backfill_manual_v1.jsonl'
        if not path.is_file():
            continue
        found = True
        for line in path.read_text(encoding='utf-8').splitlines():
            row = json.loads(line) if line.strip() else {}
            if (row.get('day'), row.get('game_tag'), row.get('snapshot_id')) != (day, tag, Path(report).parent.name):
                continue
            at = datetime.fromisoformat(row['recorded_at'].replace('Z', '+00:00'))
            pick = row.get('pick') or {}
            if (at < tip and _valid_pick(pick) and pick.get('rule') == BACKFILL_RULE
                    and tuple(pick.get(k) for k in ('player', 'market', 'ou_line', 'side', 'price')) == BACKFILL_MANUAL[2:]):
                return pick, row['recorded_at']
    if not found:
        # 只有 BACKFILL_MANUAL 指明嗰場先預期有呢個檔；成個唔見咗唔可以靜靜當冇補位
        raise FileNotFoundError(f'featured_backfill_manual_v1.jsonl missing for {day}:{tag}')
    return None, None


def _featured_buffer(report, pick):
    """Display the same pre-tip signed projection used by the shadow selector."""
    nba = Path(__file__).resolve().parents[3] / '.agents' / 'skills' / 'nba'
    if str(nba) not in sys.path:
        sys.path.insert(0, str(nba))
    from nba_engine.featured_strategy_shadow import signed_buffer
    try:
        sidecar = json.loads(Path(str(report) + '.market_legs.json').read_text())
        return signed_buffer(pick, sidecar.get('legs') or [])
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def _featured_why(report, pick):
    """Kelvin 2026-12-02：精選都要有「點解揀」。O/U 線借同一球員同一 stat 嘅 milestone 腿（featured.py：
    over X.5 == ceil(X.5)+），所以分析數據就係嗰條腿嘅 explain／機率。只顯示，唔影響揀注或結算。"""
    return _milestone_why(_read_json(Path(str(report) + '.market_legs.json')), pick)


def _milestone_why(sidecar, pick):
    row = next((l for l in sidecar.get('legs') or [] if isinstance(l, dict)
                and l.get('player') == pick.get('player') and l.get('market') == pick.get('market')
                and _number(l.get('line')) and _number(pick.get('milestone_line'))
                and float(l['line']) == float(pick['milestone_line'])), None)
    why = _why(row, sidecar, pick)
    if why is not None and pick.get('official_source') == 'new_base':
        why.update(p_official=row.get('p_official'), p_new_base=row.get('p_new_base'))
    elif why is not None and pick.get('official_source') == 'new_base_absence':    # EXP-20261231-01
        why.update(p_official=row.get('p_official'), p_new_base=row.get('p_new_base'),
                   p_new_base_absence=row.get('p_new_base_absence'), p_official_new_base=row.get('p_official_new_base'))
    return why


MIN_SGM_PRICE = 2.0   # 同 nba_engine.books.MIN_SGM_PRICE（兩間莊家共用；test 核對兩邊一致）
MILESTONE_STATS = {'pts': 'PTS', 'reb': 'REB', 'ast': 'AST', 'fg3m': '3PM'}


def _estimate_fields(row, sidecar, leg=None):
    """Join by ESPN ID when present. Older non-alias legs only store name and team."""
    from nba_identity import roster_player_matches
    leg = leg or row
    if leg.get('team') and leg['team'] != row.get('team'):
        return {}
    if row.get('official_source') == 'excluded':
        return {}
    if row.get('official_source') == 'legacy':
        return {'new_base_unavailable': True}
    block = sidecar.get('new_base_estimates')
    if not isinstance(block, dict) or not row.get('player') or not row.get('team'):
        return {}
    matches = []
    for pid, info in block.items():
        if not isinstance(info, dict) or not pid or not info.get('model_id') or info.get('team') != row['team']:
            continue
        if any(src.get('player_id') and str(src['player_id']) != pid for src in (row, leg)):
            continue
        if roster_player_matches(row['player'], {'name': info.get('player'), 'player_id': pid}):
            matches.append(info)
    if len(matches) == 1 and all(_number(matches[0].get(k)) and matches[0][k] >= 0 for k in MILESTONE_STATS):
        return {'new_base_estimates': {k: matches[0][k] for k in MILESTONE_STATS}}
    return {}


# 賽前預計對實際（Kelvin 2026-12-29）：只顯示，唔郁揀注、結算。一個定義：其他地方要用就 import 呢兩個函數。
PROJECTION_STATS = ('pts', 'reb', 'ast', 'fg3m', 'min')
PROJECTION_WINDOW_DAYS = 14
PROJECTION_SOURCE = {
    'pts': 'new_base_estimates', 'reb': 'new_base_estimates', 'ast': 'new_base_estimates', 'fg3m': 'new_base_estimates',
    'min': 'pts_leg_explain_expect_minutes', 'actual': 'nba_market_ledger_settlement'}
DNP_STATUS = '↩️ VOID_DNP'   # verify_props_hits.participation 判嘅冇上陣；結算行原樣寫低


def projection_pairs(day, tag, sidecar, actuals):
    """一場（出單嗰刻嘅封存 sidecar）：每個有封存腿嘅球員，每項 (預計, 實際)。

    預計：得分／籃板／助攻／三分 = sidecar `new_base_estimates`（同「點解揀」一樣經 `_estimate_fields` 對身份）；
    上場時間 = 該球員得分腿 `explain.expect.minutes`（出單時賽季擬合上場時間；新底冇上場時間）。
    實際：`actuals`（盤口帳已核實結算，同一場、同一球員、同一項）。只計球員有封存腿嗰幾項。
    冇封存值或者未結算 = None，唔當 0；冇上陣另出一行 `dnp`；成場作廢唔計。"""
    nba = Path(__file__).resolve().parents[3] / '.agents' / 'skills' / 'nba'
    if str(nba) not in sys.path:
        sys.path.insert(0, str(nba))
    from nba_reflector.scripts.verify_props_hits import parse_minutes
    by_player = {}
    for leg in sidecar.get('legs') or []:
        if isinstance(leg, dict) and leg.get('player') and leg.get('market') in MILESTONE_STATS:
            by_player.setdefault(leg['player'], {}).setdefault(leg['market'], leg)
    out = []
    for player, legs in by_player.items():
        settled = {m: actuals.get((tag, player, m)) or {} for m in legs}
        if any(r.get('verify_status') == '↩️ VOID_GAME' for r in settled.values()):
            continue
        if any(r.get('verify_status') == DNP_STATUS for r in settled.values()):
            out.append({'day': day, 'game_tag': tag, 'player': player, 'dnp': True})
            continue
        estimates = _estimate_fields(legs.get('pts') or next(iter(legs.values())), sidecar).get('new_base_estimates') or {}
        played = {m: r for m, r in settled.items() if r.get('outcome') in ('hit', 'miss')}
        for market in legs:
            actual = played.get(market, {}).get('actual')
            out.append({'day': day, 'game_tag': tag, 'player': player, 'stat': market,
                        'pred': estimates.get(market), 'actual': actual if _number(actual) else None})
        if 'pts' in legs:
            minutes = ((legs['pts'].get('explain') or {}).get('expect') or {}).get('minutes')
            actual = parse_minutes(played['pts'].get('minutes')) if 'pts' in played else None
            out.append({'day': day, 'game_tag': tag, 'player': player, 'stat': 'min',
                        'pred': minutes if _number(minutes) and minutes >= 0 else None,
                        'actual': actual if _number(actual) else None})
    return out


def projection_summary(pairs):
    """`projection_pairs` 嘅行 → 每日同近 14 日：平均預計、平均實際、平均差（絕對值）、球員場數。

    兩邊都有數先入平均；缺一邊入 `missing`（頁面寫「未有」）。近 14 日 = 最近一個有完整數嘅賽日往前 14 日（包埋嗰日）。"""
    def block(rows):
        stats = {}
        for stat in PROJECTION_STATS:
            rows_of = [r for r in rows if r.get('stat') == stat]
            done = [r for r in rows_of if r['pred'] is not None and r['actual'] is not None]
            n = len(done)
            mean = (lambda f: round(sum(f(r) for r in done) / n, 2)) if n else (lambda f: None)
            stats[stat] = {'n': n, 'missing': len(rows_of) - n, 'pred': mean(lambda r: r['pred']),
                           'actual': mean(lambda r: r['actual']), 'abs_error': mean(lambda r: abs(r['pred'] - r['actual']))}
        return {'stats': stats, 'dnp': sum(1 for r in rows if r.get('dnp'))}
    complete = [r['day'] for r in pairs if r.get('pred') is not None and r.get('actual') is not None]
    if not complete:
        return {'status': 'empty', 'source': PROJECTION_SOURCE, 'days': [], 'trailing': None}
    end = max(complete)
    start = (datetime.strptime(end, '%Y-%m-%d') - timedelta(days=PROJECTION_WINDOW_DAYS - 1)).strftime('%Y-%m-%d')
    window = [r for r in pairs if start <= r['day'] <= end]
    return {'status': 'valid', 'source': PROJECTION_SOURCE, 'window': {'from': start, 'to': end},
            'trailing': block(window),
            'days': [{'day': day, **block([r for r in window if r['day'] == day])}
                     for day in sorted({r['day'] for r in window}, reverse=True)]}


def _why(row, sidecar, leg=None, *, include_estimates=True):
    """What this leg was priced and picked from, for the dashboard's「點解揀」panel. Display only."""
    if not isinstance(row, dict):
        return None
    out = {k: row.get(k) for k in ('price', 'p_market', 'p_s', 'p_c', 'p_final', 'p_l10_base_rate', 'hit_l5', 'cov',
                                    'p_s2', 'p_s3', 'p_s4', 'minutes_ratio', 'minutes_ratio_m2', 'minutes_ratio_m3', 'pool_persist', 'first_game_out_pool', 'returning_pool')}
    out.update(row.get('explain') or {})
    identity = str(row.get('probability_model_id') or '')
    if not identity.startswith('nba_engine:ms2m3:'):
        out.update(p_s4=None, minutes_ratio_m3=None, first_game_out_pool=None, returning_pool=None)
    if not identity.startswith(('nba_engine:ms2m2:', 'nba_engine:ms2m3:')):
        out.update(p_s3=None, minutes_ratio_m2=None)   # 回退 v2 嘅報告唔顯示 M2 數字（Sol 12-03）
    out['rule'] = (sidecar.get('selection_diagnostics') or {}).get('rule')
    if include_estimates:
        out.update(_estimate_fields(row, sidecar, leg))
    return out


def _market(leg):
    """'Player PTS' (formal cards) and 'pts' (research records) are the same market."""
    name = str(leg.get('market') or leg.get('category') or '').lower().replace('player', '').strip()
    return {'3pm': 'fg3m', 'threes': 'fg3m', 'threes_made': 'fg3m'}.get(name, name)


def _legset(legs):
    return sorted((str(l.get('player')), _market(l), float(l.get('line') or 0)) for l in legs or [])


def _slip(record):
    """What a slip was, for the morning-update note: legs, price, publication time."""
    return {'odds':record.get('odds'), 'published_at':record.get('published_at'),
            'legs':[{'player':l.get('player'), 'team':l.get('team'), 'market':_market(l),
                     'category':l.get('category'), 'line':l.get('line')} for l in record.get('legs') or []]}


def _featured_v2(ledger_root, cache_dir=None):
    """EXP-20261120-60 paper arm: picks straight from the frozen evaluator, never published."""
    try:
        import importlib.util
        script = Path(__file__).resolve().parents[3] / 'docs' / 'experiments' / 'patches' / 'nba_featured_v2' / 'evaluate.py'
        spec = importlib.util.spec_from_file_location('nba_featured_v2_evaluate', script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        root = Path(ledger_root)
        rows = module.records(root / 'ledger', cache_dir=cache_dir if cache_dir is not None else root / 'reports')
        return {'status':'valid', 'experiment':module.EXPERIMENT, 'start':module.START, 'records':rows}
    except Exception as exc:  # noqa: BLE001 — a paper arm must never break tracking
        return {'status':'unavailable', 'error':f'{type(exc).__name__}: {exc}', 'records':[]}



def _recal_forward(ledger_root, cache_dir=None):
    """Paper calibration monitoring must never interrupt tracking."""
    try:
        import importlib.util
        script = Path(__file__).resolve().parents[3] / 'docs' / 'experiments' / 'patches' / 'nba_recal_forward' / 'evaluate.py'
        spec = importlib.util.spec_from_file_location('nba_recal_forward_evaluate', script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        root = Path(ledger_root)
        return {'status': 'valid', **module.dashboard(root / 'ledger', cache_dir=cache_dir if cache_dir is not None else root / 'reports')}
    except Exception as exc:  # noqa: BLE001 — monitoring must never break tracking
        return {'status': 'unavailable', 'error': f'{type(exc).__name__}: {exc}'}


def _featured_forward_counts():
    base = Path(os.environ.get('WONGCHOI_CONTROL_STATE_ROOT') or Path.home() / 'WongChoiData' / 'WongChoiControl')
    path = Path(os.environ.get('WC_FORWARD_BOARD_ROOT') or base / 'forward_tests') / 'nba.json'
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding='utf-8'))
        return {row['key']: row.get('count') for row in payload['tests']
                if row.get('key') in ('featured_250', 'featured_1000', 'featured_v2_rollback', 'featured_v3_points', 'sgm_buffer',
                                      'ou_sgm_buffer', 'ou_sgm_value', 'ou_sgm_ladbrokes', 'ou_sgm_over')}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def ladbrokes_summary(records):
    settled = [r for r in records if r.get('state') in ('won', 'lost')]
    profit = round(sum(r.get('profit') or 0 for r in settled), 2)
    return {'bets': len(settled), 'wins': sum(r['state'] == 'won' for r in settled),
            'profit': profit, 'roi': profit / len(settled) * 100 if settled else None,
            'pending': sum(r.get('state') == 'pending' for r in records)}


def _bet_return_days(ledger_root, reports=None):
    """Read frozen paper cards and annotate their current settlement, without ROI aggregation.

    reports: {(target_date, game_tag): [verified published report paths]}，只用嚟畀每條腿加「點解揀」（顯示用）。"""
    nba = Path(__file__).resolve().parents[3] / '.agents' / 'skills' / 'nba'
    if str(nba) not in sys.path:
        sys.path.insert(0, str(nba))
    from nba_daily_auto import nba_bonus_sgm, nba_market_ledger
    days = nba_bonus_sgm.records()
    result = []
    for day in days:
        rows = nba_bonus_sgm.verified_rows(Path(ledger_root), day['target_date'])
        result.append({**day, 'picks': [{**p, 'state': nba_bonus_sgm.settle_pick(p, rows),
                                         'legs': _bet_return_leg_why(p, _bet_return_leg_results(p, rows, nba_market_ledger._leg_key),
                                                                     (reports or {}).get((day['target_date'], p.get('game_tag')), []))}
                                        for p in day.get('picks', [])]})
    return result


def _with_ou_leg_why(records, reports, *, estimates_only=False):
    """大細腿借同一球員嘅 milestone 腿（over X.5 == ceil(X.5)+）嘅賽前分析。

    只認同一份快照、同一個模型機率（容差 1e-4，紀錄有四捨五入）；對唔上就冇，唔估。"""
    out = []
    for record in records:
        report = next((p for p in reports.get((record.get('day'), record.get('game_tag')), [])
                       if Path(p).parent.name == record.get('snapshot_id')), None)
        sidecar = _read_json(Path(str(report) + '.market_legs.json')) if report else {}
        legs = []
        for leg in record.get('legs') or []:
            why = leg.get('why')
            line = leg.get('ou_line', leg.get('line'))
            probability = leg.get('p_model', leg.get('p_final'))
            if sidecar and _number(line) and _number(probability) and (why is None or estimates_only):
                matched = _milestone_why(sidecar, {**leg, 'milestone_line': math.ceil(line)})
                p = (matched or {}).get('p_final')
                side_p = (1 - p if leg.get('side') == 'under' else p) if _number(p) else None
                if side_p is not None and abs(side_p - probability) <= 1e-4:
                    if estimates_only:
                        fields = {k: matched[k] for k in ('new_base_estimates', 'new_base_unavailable') if k in matched}
                        if fields:
                            why = {**(why or {}), **fields}
                    else:
                        why = matched
            legs.append({**leg, 'why': why} if why is not None or not estimates_only else leg)
        out.append({**record, 'legs': legs})
    return out


def _bet_return_leg_why(pick, legs, reports):
    """Kelvin 2026-12-13：Bet Return 都要好似 SGM 咁有「點解揀」。用同日同場已驗證發佈嘅 sidecar，
    只認 p_final 同凍結卡一模一樣嗰條腿（即係揀注用嘅同一份快照）；對唔上就唔顯示，唔估。只顯示，唔影響結算。"""
    tag = pick.get('game_tag')
    sidecars = []
    production = []
    quoted = _time(pick.get('quoted_at'))
    for report in reports:
        try:
            sidecar = json.loads(Path(str(report) + '.market_legs.json').read_text())
        except (OSError, ValueError, TypeError):
            continue
        if isinstance(sidecar, dict):
            source = (sidecar, {_key(tag, l): l for l in sidecar.get('legs') or [] if isinstance(l, dict)})
            sidecars.append(source)
            if quoted:
                manifest = _read_json(Path(report).parent / 'manifest.json')
                created = _time(manifest.get('created_at'))
                if manifest.get('snapshot_role') == 'production' and created and created <= quoted:
                    production.append(source)
    out = []
    for leg in legs:
        why = None
        for sidecar, priced in sidecars:
            row = priced.get(_key(tag, leg))
            if (isinstance(row, dict) and _number(row.get('p_final')) and _number(leg.get('p_final'))
                    and abs(float(row['p_final']) - float(leg['p_final'])) < 1e-9):
                why = _why(row, sidecar, leg, include_estimates=False)
                break
        if why:
            # Bet Return doesn't freeze a snapshot ID. Equal p_final alone can't identify its new PMF.
            if len(production) == 1:
                sealed, priced = production[0]
                row = priced.get(_key(tag, leg))
                if row and _number(row.get('p_final')) and abs(row['p_final'] - leg['p_final']) < 1e-9:
                    why.update(_estimate_fields(row, sealed, leg))
            why['rule'] = None   # 入選條件係 Bet Return 自己嘅（同穩膽腿池，但唔係嗰張 SGM 嘅門檻），唔顯示穩膽剔號
            if str(leg.get('price_book') or pick.get('platform') or '').lower() != 'sportsbet':
                why.pop('price', None)
                why.pop('p_market', None)
        out.append({**leg, 'why': why})
    return out


def _bet_return_leg_results(pick, rows, key):
    """Per-leg outcome for display only; the card's state still comes from settle_pick."""
    settled = {}
    for row in rows:
        if row.get('row_type') == 'settlement':
            settled.setdefault(key(row), row)
    states = {'hit': 'won', 'miss': 'lost', 'void': 'void'}
    legs = []
    for leg in pick.get('legs', []):
        row = settled.get(key({**leg, 'game_tag': pick.get('game_tag'), 'target_date': pick.get('target_date')}))
        state = states.get((row or {}).get('outcome'), 'pending')
        actual = (row or {}).get('actual') if state in ('won', 'lost') else None
        legs.append({**leg, 'state': state, 'actual': actual})
    return legs


def _sgm_buffer_records(roots):
    paths = [Path(root) / 'forward' / 'sgm_buffer_v1.jsonl' for root in roots]
    found = [path for path in paths if path.is_file()]
    if len(found) != 1:
        return []
    try:
        import logging
        logger = logging.getLogger(__name__)
        rows = []
        for line in found[0].read_text().splitlines():
            try:
                row = json.loads(line)
                if not isinstance(row, dict) or not isinstance(row.get('day'), str) or not row.get('row_type'):
                    raise ValueError('invalid shadow row')
                if row['row_type'] in ('decision', 'settlement') and not row.get('ticket_id'):
                    raise ValueError('missing ticket identity')
                if row['row_type'] == 'decision' and row.get('status') == 'selected' and (
                    not row.get('game_tag') or not isinstance(row.get('legs'), list) or not row['legs']
                    or any(not _number(row.get(field)) for field in ('price', 'p_joint', 'p_joint_adj', 'ev_raw', 'ev_adj'))
                    or any(not isinstance(leg, dict) or not leg.get('player') or not leg.get('market')
                           or any(not _number(leg.get(field)) for field in ('line', 'signed_buffer', 'nb_median'))
                           for leg in row['legs'])
                ):
                    raise ValueError('missing ticket legs')
                rows.append(row)
            except (ValueError, TypeError):
                logger.warning('Skipping malformed SGM buffer shadow row')
        settled = {(r['day'], r['ticket_id']): r for r in rows if r.get('row_type') == 'settlement'}
        output = []
        for row in rows:
            if row.get('row_type') != 'decision' or row.get('status') != 'selected':
                continue
            result = settled.get((row['day'], row['ticket_id']), {})
            output.append({**row, 'state': {'hit': 'won', 'miss': 'lost', 'void': 'void'}.get(result.get('outcome'), 'pending'),
                           'profit': result.get('pnl')})
        return output
    except (OSError, ValueError, TypeError):
        return []


def _sgm_buffer_baseline(roots, ledger_root, records):
    if not records:
        return None
    paths = [Path(root) for root in roots if (Path(root) / 'forward' / 'sgm_buffer_v1.jsonl').is_file()]
    if len(paths) != 1:
        return None
    try:
        import importlib.util
        script = Path(__file__).resolve().parents[3] / 'docs/experiments/patches/nba_sgm_buffer/forward_eval.py'
        spec = importlib.util.spec_from_file_location('nba_sgm_buffer_dashboard_eval', script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        days, details = module._baseline(Path(ledger_root) / 'ledger', paths[0], start=module.START)
        end = max([row['day'] for row in records] + [day['day'] for day in days] +
                  details.get('pending', []) +
                  [item.get('day', '') for item in details.get('skipped', [])])
        used = [row for day in days if module.START <= day['day'] <= end for row in day['live']]
        incomplete = (any(module.START <= d <= end for d in details.get('pending', [])) or
                      any(module.START <= d.get('day', '') <= end for d in details.get('skipped', [])))
        return {'bets': len(used), 'wins': sum(bool(row['win']) for row in used),
                'roi': sum(row['pnl'] for row in used) / len(used) if used else None,
                'incomplete': incomplete,
                'days': [{'day': day['day'], 'bets': len(day['live']),
                          'wins': sum(bool(row['win']) for row in day['live']),
                          'profit': sum(row['pnl'] for row in day['live'])}
                         for day in days if module.START <= day['day'] <= end],
                'incomplete_days': [d for d in details.get('pending', []) if module.START <= d <= end] +
                                   [d['day'] for d in details.get('skipped', []) if module.START <= d.get('day', '') <= end]}
    except Exception:  # Optional comparison must not block the dashboard.
        return None


def _ou_sgm_records(roots, filename):
    paths = [Path(root) / 'forward' / filename for root in roots]
    found = [path for path in paths if path.is_file()]
    if len(found) != 1:
        return []
    try:
        import logging
        logger = logging.getLogger(__name__)
        rows = []
        for line in found[0].read_text(encoding='utf-8').splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                if not isinstance(row, dict) or not isinstance(row.get('day'), str) or not row.get('row_type'):
                    raise ValueError('invalid ou sgm row')
                if row['row_type'] in ('decision', 'settlement') and not row.get('ticket_id'):
                    raise ValueError('missing ticket identity')
                if row['row_type'] == 'decision' and row.get('status') == 'selected' and (
                    not row.get('game_tag') or not isinstance(row.get('legs'), list) or len(row['legs']) != 3
                    or any(not _number(row.get(field)) for field in ('price', 'p_win', 'p_one_miss', 'ev', 'ev_return'))
                    or any(not isinstance(leg, dict) or not leg.get('player') or not leg.get('market')
                           or leg.get('side') not in ('over', 'under')
                           or any(not _number(leg.get(field)) for field in ('ou_line', 'p_model', 'p_fair', 'edge', 'price'))
                           or (leg.get('signed_buffer') is not None and not _number(leg.get('signed_buffer')))
                           for leg in row['legs'])
                ):
                    raise ValueError('missing ou sgm decision fields')
                rows.append(row)
            except (ValueError, TypeError):
                logger.warning('Skipping malformed O/U SGM paper row')
        settled = {(r['day'], r['ticket_id']): r for r in rows if r.get('row_type') == 'settlement'}
        output = []
        for row in rows:
            if row.get('row_type') != 'decision' or row.get('status') != 'selected':
                continue
            result = settled.get((row['day'], row['ticket_id']), {})
            ticket_state = result.get('ticket_state')
            if ticket_state in ('won', 'one_miss', 'lost', 'void'):
                state = ticket_state
            else:
                outcome = result.get('outcome')
                pnl = result.get('pnl')
                if outcome == 'hit':
                    state = 'won'
                elif outcome == 'void':
                    state = 'void'
                elif outcome == 'miss':
                    state = 'one_miss' if (_number(pnl) and abs(pnl + 0.3) < 1e-6) else 'lost'
                else:
                    state = 'pending'
            output.append({
                **row,
                'state': state,
                'profit': result.get('pnl'),
                'leg_outcomes': result.get('leg_outcomes'),
                'settled_at': result.get('settled_at'),
            })
        return output
    except (OSError, ValueError, TypeError):
        return []


BET_RETURN_PICK_START = '2026-12-23'
BET_RETURN_MIN_ODDS = 2.0


def _milestone_ticket(day, pick):
    """`bet_return_sgm_v1` 嘅 Sportsbet 三腳單轉做同大細 SGM 一樣嘅形狀；欄位唔齊就唔參選。"""
    legs, usable = pick.get('legs'), lambda price: _number(price) and price > 1
    if (pick.get('rule') != 'bet_return_sgm_v1' or pick.get('platform') != 'Sportsbet' or pick.get('leg_count') != 3 or not isinstance(legs, list) or len(legs) != 3
            or not pick.get('game_tag') or any(not _number(pick.get(k)) for k in ('odds', 'p_win', 'p_one_miss', 'ev_bonus')) or pick['odds'] < BET_RETURN_MIN_ODDS
            or any(not isinstance(leg, dict) or not leg.get('player') or not leg.get('market')
                   or any(not _number(leg.get(k)) for k in ('line', 'p_final')) for leg in legs)):
        return None
    state = {'void_refund': 'void'}.get(pick.get('state'), pick.get('state'))
    if state not in ('won', 'one_miss', 'lost', 'void'):
        state = 'pending'
    price = pick['odds']
    return {'day': day, 'source': 'milestone', 'game_tag': pick['game_tag'], 'ticket_id': f"milestone:{pick['game_tag']}",
            'price': price, 'p_win': pick['p_win'], 'p_one_miss': pick['p_one_miss'],
            'ev': pick['p_win'] * price - 1, 'ev_return': pick['ev_bonus'], 'state': state,
            'quoted_at': pick.get('quoted_at'),
            'legs': [{'player': leg['player'], 'team': leg.get('team'), 'market': leg['market'], 'side': 'over',
                      'milestone': leg['line'], 'p_model': leg['p_final'], 'why': leg.get('why'),
                      # 單腿價只作顯示；上游容許缺失，總價係獨立嘅真 SGM 報價
                      'price': leg['price'] if usable(leg.get('price')) else None,
                      'edge': leg['p_final'] - 1 / leg['price'] if usable(leg.get('price')) else None} for leg in legs],
            'leg_outcomes': [{'outcome': leg.get('state'), 'actual': leg.get('actual')} for leg in legs]}


def _was_written_off(row, no_prediction):
    return any(day == row.get('day') and (tag is None or tag == row.get('game_tag'))
               for day, tag in no_prediction)


def _mark_written_off_days(days, no_prediction):
    return [{**d, 'picks': [{**p, 'written_off': True} if _was_written_off(
        {'day': d.get('target_date'), 'game_tag': p.get('game_tag')}, no_prediction) else p
        for p in d.get('picks') or []]} for d in days]


def featured_clv_summary(records):
    auto = Path(__file__).resolve().parents[3] / '.agents' / 'skills' / 'nba' / 'nba_daily_auto'
    if str(auto) not in sys.path:
        sys.path.insert(0, str(auto))
    import nba_featured_clv
    return nba_featured_clv.summary(records)


def _bet_return_picks(records, days):
    """每個賽日一張 Bet Return 精選：大細高緩衝「只揀大」（Kelvin 12-22：大先，細觀望）同里程碑三腳之中，連退款 EV 最高、真報價 ≥2 倍
    （EXP-20261222-13，Kelvin 12-22 批；唯一定義，只睇賽前欄位）。"""
    pool, checked = {}, set()
    for row in records:
        pool.setdefault(row['day'], []).append({**row, 'source': 'ou'})
    for item in days:
        day = item.get('target_date')
        if not isinstance(day, str) or day < BET_RETURN_PICK_START:
            continue
        checked.add(day)
        for pick in item.get('picks') or []:
            ticket = _milestone_ticket(day, pick)
            if ticket:
                pool.setdefault(day, []).append(ticket)
    out = []
    for day in sorted(pool):
        rows = [r for r in pool[day] if day >= BET_RETURN_PICK_START and r['price'] >= BET_RETURN_MIN_ODDS]
        if rows:
            best = min(rows, key=lambda r: (-r['ev_return'], r['game_tag'], r['ticket_id']))
            # 普通 ROI（Kelvin 12-22）：錯一腳照計輸一注，退款唔計入
            profit = {'won': best['price'] - 1, 'one_miss': -1.0, 'lost': -1.0, 'void': 0.0}.get(best['state'])
            out.append({**best, 'profit': profit, 'provisional': day not in checked,
                        'compared': sorted({r['source'] for r in rows})})
    return out


def _mark_bet_return_pick(records, picks):
    chosen = {(p['day'], p['ticket_id']) for p in picks if p['source'] == 'ou'}
    return [{**row, 'bet_return_pick': (row['day'], row['ticket_id']) in chosen} for row in records]


LADBROKES_TWO_WAY = {'pts': 'points', 'reb': 'rebounds', 'ast': 'assists', 'fg3m': 'threes_made'}

# ff523be2 之前嘅解析器會將第二條線嘅價配落第一條線，嗰批檔唔可以攞嚟比價。
LADBROKES_SINGLE_FROM = datetime(2026, 12, 22, 2, tzinfo=timezone.utc)


def _with_ladbrokes_single(records, sources):
    """精選同一條線、同一邊喺 Ladbrokes 嘅單注價（Kelvin 2026-12-22）。只顯示；損益照計 Sportsbet 價。"""
    nba = Path(__file__).resolve().parents[3] / '.agents' / 'skills' / 'nba'
    if str(nba) not in sys.path:
        sys.path.insert(0, str(nba))
    from nba_identity import cross_book_key
    out = []
    for row in records:
        found = {}
        for folder in sources:
            try:
                book = json.loads((Path(folder) / f"Ladbrokes_Odds_{row['game_tag']}.json").read_text())
                captured = datetime.fromisoformat(book['captured_at'].replace('Z', '+00:00'))
                tip = datetime.fromisoformat(row['start_time_utc'].replace('Z', '+00:00'))
                if book.get('tag') != row['game_tag'] or book.get('target_date') != row['day'] or not LADBROKES_SINGLE_FROM <= captured < tip:
                    continue
                leg = row['legs'][0]
                players = book['two_way'][LADBROKES_TWO_WAY[leg['market']]]
                names = [name for name in players if cross_book_key(name) == cross_book_key(leg['player'])]
                if len(names) != 1:   # 冇呢個球員，或者兩個人名撞咗：唔估
                    continue
                item = players[names[0]]
                price = item[leg['side']]['price']
                if _number(price) and price > 1 and _number(item['line']) and float(item['line']) == float(leg['ou_line']):
                    if not found or captured > found['at']:
                        found = {'at': captured, 'price': price}
            except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
                continue
        out.append({**row, 'ladbrokes_price': found['price'], 'ladbrokes_captured_at': found['at'].isoformat()} if found else row)
    return out


def _with_ladbrokes_price(records, roots):
    """同一張 Sportsbet 單喺 Ladbrokes 嘅真報價（EXP-20261222-08 cross_quote），畀 Kelvin 揀高價嗰邊。"""
    paths = [Path(root) / 'forward' / 'ou_sgm_buffer_ladbrokes_v1.jsonl' for root in roots]
    found = [path for path in paths if path.is_file()]
    if len(found) != 1:
        return records
    prices = {}
    try:
        for line in found[0].read_text(encoding='utf-8').splitlines():
            row = json.loads(line) if line.strip() else {}
            if row.get('row_type') == 'cross_quote' and row.get('status') == 'quoted' and _number(row.get('ladbrokes_price')):
                prices[(row.get('day'), row.get('ticket_id'))] = row['ladbrokes_price']
    except (OSError, ValueError, AttributeError):
        return records
    return [{**r, 'ladbrokes_price': prices.get((r['day'], r['ticket_id']))} for r in records]


def _ou_sgm_baseline(roots, ledger_root, records, filename):
    if not records:
        return None
    paths = [Path(root) for root in roots if (Path(root) / 'forward' / filename).is_file()]
    if len(paths) != 1:
        return None
    try:
        import importlib.util
        script = Path(__file__).resolve().parents[3] / 'docs/experiments/patches/nba_ou_sgm/forward_eval.py'
        spec = importlib.util.spec_from_file_location('nba_ou_sgm_dashboard_eval', script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        days, details = module._baseline(Path(ledger_root) / 'ledger', paths[0], start=module.START)
        end = max([row['day'] for row in records] + [day['day'] for day in days] +
                  details.get('pending', []) +
                  [item.get('day', '') for item in details.get('skipped', [])])
        used = [row for day in days if module.START <= day['day'] <= end for row in day['live']]
        incomplete = (any(module.START <= d <= end for d in details.get('pending', [])) or
                      any(module.START <= d.get('day', '') <= end for d in details.get('skipped', [])))
        return {'bets': len(used), 'wins': sum(bool(row['win']) for row in used),
                'roi': sum(row['pnl'] for row in used) / len(used) if used else None,
                'incomplete': incomplete,
                'days': [{'day': day['day'], 'bets': len(day['live']),
                          'wins': sum(bool(row['win']) for row in day['live']),
                          'profit': sum(row['pnl'] for row in day['live'])}
                         for day in days if module.START <= day['day'] <= end],
                'incomplete_days': [d for d in details.get('pending', []) if module.START <= d <= end] +
                                   [d['day'] for d in details.get('skipped', []) if module.START <= d.get('day', '') <= end]}
    except Exception:  # Optional comparison must not block the dashboard.
        return None


def _sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def _ledger_rows(path, day, cache_dir):
    """逐行讀盤口帳，只交出當日嘅賽果同「冇預測」行（I208）。

    九成幾係盤口行，但壞行一定要發現，所以唔可以按字串跳過。改為記住「成個檔逐 byte 一樣、
    之前已經逐行解讀過而且冇壞行」嘅結果：對得返 sha256 先用快取，差一個 byte 都由頭逐行解讀。
    壞帳、讀緊時有人寫入都唔會入快取；快取壞咗或者寫唔到就當冇快取。
    """
    digest = _sha256(path)
    cache_path = Path(cache_dir) / f'{day}.json'
    try:
        cached = json.loads(cache_path.read_text(encoding='utf-8'))
        rows = cached['rows']
        if (cached['ledger_sha256'] == digest
                and cached['rows_sha256'] == hashlib.sha256(json.dumps(rows).encode()).hexdigest()):
            yield from rows
            return
    except (OSError, ValueError, TypeError, KeyError):
        pass
    kept = []
    # Stream large all-market ledgers; only small settlement rows survive.
    with path.open(encoding='utf-8') as stream:
        for line in stream:
            row = json.loads(line)
            if row.get('target_date') == day and row.get('row_type') in ('settlement', 'no_prediction'):
                kept.append(row)
                yield row
    temporary = cache_path.with_name(f'.{day}.{os.getpid()}.tmp')
    try:
        if _sha256(path) != digest:
            return
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps({
            'ledger_sha256': digest, 'rows': kept,
            'rows_sha256': hashlib.sha256(json.dumps(kept).encode()).hexdigest()}), encoding='utf-8')
        os.replace(temporary, cache_path)
    except OSError:
        try:
            temporary.unlink()
        except OSError:
            pass


def build_tracking(roots, ledger_root, firewall, clv_cache_dir=None, cache_dir=None, *,
                   cards_only=False, target_date=None, guard_unavailable=False, official_featured=False,
                   settle_withdrawn=False):
    """Reuse publication and settlement checks for date-local operational readers.

    Date-scoped exports are explicitly marked, never a replacement for the full
    dashboard or cumulative ROI. Keep the same closing quotes and Ladbrokes data.
    """
    if target_date is not None:
        if (not cards_only or not isinstance(target_date, str) or
                datetime.strptime(target_date, '%Y-%m-%d').date().isoformat() != target_date):
            raise ValueError('a canonical target date requires cards_only')
    from .multisport_exporter import nba_combos, nba_report_sidecar
    ledger_root = Path(ledger_root)
    folders = {}
    warnings = []
    bet_return_reports = {}
    for root in roots:
        for folder in Path(root).glob('????-??-?? NBA Analysis*'):
            day = folder.name[:10]
            try:
                datetime.strptime(day, '%Y-%m-%d')
            except ValueError:
                continue
            if day >= TRACKING_START_DATE and (target_date is None or day == target_date):
                folders.setdefault(day, []).append(folder)
    records, featured_records, ladbrokes_records, ladbrokes_activity = [], [], [], {}
    ladbrokes_seen, ladbrokes_scanned_days, ladbrokes_failed_days = set(), set(), set()
    ladbrokes_read_ids, ladbrokes_failed_ids, ladbrokes_excluded_ids, ladbrokes_cleared_days = set(), set(), set(), set()
    no_prediction = []      # 正式核銷：[賽日, 場]；場係 None 即全日
    ledger_days = set()
    for path in (ledger_root / 'ledger').glob('????-??-??.jsonl'):
        day = path.stem
        try:
            canonical = datetime.strptime(day, '%Y-%m-%d').date().isoformat() == day
        except ValueError:
            continue
        if canonical and day >= TRACKING_START_DATE and (target_date is None or day == target_date):
            ledger_days.add(day)
    featured_trial = None
    featured_bases = {}
    published_tags = set()
    projection = []
    for day in sorted(set(folders) | ledger_days):
        sources = folders.get(day, [])
        settlements, actuals, excluded = {}, {}, set()
        path = ledger_root / 'ledger' / f'{day}.jsonl'
        try:
            for row in _ledger_rows(path, day, Path(cache_dir or ledger_root / 'reports') / 'nba-ledger-rows'):
                if row['row_type'] == 'no_prediction':
                    excluded.add(row.get('game_tag'))
                elif row.get('outcome') in {'hit','miss','void'} and _verified_settlement(row):
                    key = _key(row.get('game_tag'), row)
                    first = settlements.setdefault(key, row)
                    actuals.setdefault(key[:3], row)
                    if first is not row and any(first.get(k) != row.get(k) for k in ('actual', 'outcome', 'minutes')):
                        # Settlement still follows the first verified result. Conflicting evidence cannot supply minutes.
                        settlements[key] = {**first, 'minutes': None}
        except FileNotFoundError:
            warnings.append(f'settlement_file_missing:{day}')
        except (OSError, ValueError, TypeError, AttributeError):
            warnings.append(f'settlement_unavailable:{day}')
            settlements, actuals = {}, {}
        no_prediction.extend([day, tag] for tag in sorted(excluded, key=str))
        ladbrokes_excluded_ids.update(f'nba:{day}:{tag}:ladbrokes_sgm' for tag in excluded if tag is not None)
        if None in excluded:
            if day >= '2026-12-04':
                ladbrokes_scanned_days.add(day)
                ladbrokes_cleared_days.add(day)
            continue
        publications = []
        for folder in sources:
            publications.extend(verified_published_reports(
                folder, day, firewall, all_publications=True,
                on_unavailable=lambda tag: warnings.append(f"publication_read_warning:{day}:{tag}")))
        if not cards_only:
            for tag, report, _o, _p in publications:
                bet_return_reports.setdefault((day, tag), []).append(report)
        if sources and day >= '2026-12-04':
            ladbrokes_scanned_days.add(day)
            # 「點解揀」用返 Sportsbet production sidecar（同一個模型、同一條腿）—— 同 SGM 卡共用 _why
            reports = {(report.parent.name, tag): report for tag, report, _o, _p in publications}
            for folder in sources:
                sgm_files = sorted(folder.glob('Ladbrokes_SGM_*.json'))
                if sgm_files:
                    ladbrokes_scanned_days.add(day)
                for file in sgm_files:
                    read_ok = False
                    file_id = f'nba:{day}:{file.stem.removeprefix("Ladbrokes_SGM_")}:ladbrokes_sgm'
                    try:
                        data = json.loads(file.read_text())
                        if not isinstance(data, dict):
                            raise ValueError('invalid Ladbrokes payload')
                        read_ok = True
                        tag = data.get('tag')
                        odds = data.get('odds')
                        identity = f'nba:{day}:{tag}:ladbrokes_sgm'
                        decision = data.get('decision')
                        valid_bet = (decision == 'BET' and _number(odds)
                                     and odds >= MIN_SGM_PRICE and bool(data.get('legs')))
                        if not tag or tag in excluded or data.get('target_date') != day:
                            continue
                        if decision != 'NO_BET' and not valid_bet:
                            continue
                        # 報價一定要喺開波前（EXP-20261203-41；Sol 2026-12-03）；時間格式壞咗＝讀取失敗，交外層處理。
                        quoted_at = datetime.fromisoformat(str(data.get('captured_at')).replace('Z', '+00:00'))
                        tip_at = datetime.fromisoformat(str(data.get('event_start_time')).replace('Z', '+00:00'))
                        if quoted_at.tzinfo is None or tip_at.tzinfo is None or quoted_at >= tip_at:
                            continue
                        activity_row = {
                            'id': identity, 'day': day, 'game_tag': tag,
                            'event_name': tag.replace('_', ' @ '),
                            'decision': decision, 'no_bet_reason': data.get('no_bet_reason'),
                            'odds': odds if _number(odds) else None,
                            'captured_at': data.get('captured_at'),
                            'lb_coverage': data.get('lb_coverage'),
                        }
                        if not valid_bet:
                            ladbrokes_activity.setdefault(identity, activity_row)
                            continue
                        if identity in ladbrokes_seen:
                            continue
                        sidecar, priced = {}, {}
                        report = reports.get((data.get('snapshot_id'), tag))
                        if report is not None:
                            try:
                                sidecar = json.loads(Path(str(report) + '.market_legs.json').read_text())
                                priced = {_key(tag, l): l for l in sidecar.get('legs', []) if isinstance(l, dict)}
                            except (OSError, ValueError):
                                sidecar, priced = {}, {}
                        legs = []
                        for leg in data['legs']:
                            result = settlements.get(_key(tag, leg), {})
                            why = _why(priced.get(_key(tag, leg)), sidecar, leg)
                            if why:
                                why.pop('price', None)
                                why.pop('p_market', None)
                            legs.append({**{k: leg.get(k) for k in ('player', 'team', 'market', 'line', 'lb_price', 'p_final')},
                                         **leg_identity(leg),
                                         'price_book': 'ladbrokes', 'price': leg.get('lb_price'),
                                         'stat': MILESTONE_STATS.get(leg.get('market'), leg.get('market')),
                                         'why': why,
                                         'state': {'hit': 'won', 'miss': 'lost', 'void': 'void'}.get(result.get('outcome'), 'pending'),
                                         'actual': result.get('actual')})
                        state, profit = settle_sgm(odds, [leg['state'] for leg in legs])
                        event_name = tag.replace('_', ' @ ')   # 標題同其他 NBA 卡一致；Ladbrokes 名只用嚟砌連結
                        try:
                            lb_name = json.loads((folder / f'Ladbrokes_Odds_{tag}.json').read_text()).get('event_name')
                        except (OSError, ValueError, AttributeError):
                            lb_name = None
                        combo = data.get('sb_combo') or {}
                        ladbrokes_records.append({'id': identity, 'day': day, 'game_tag': tag, 'event_name': event_name,
                            'book': 'ladbrokes', 'tracking_kind': 'formal', 'ladbrokes_event_id': data.get('ladbrokes_event_id'),
                            'ladbrokes_event_name': lb_name,
                            'start_time_utc': data.get('event_start_time'), 'odds': odds, 'stake': 1, 'rule': data.get('rule'),
                            'model_probability': _ladbrokes_joint(data['legs']),
                            'state': state, 'profit': profit, 'legs': legs, 'sb_combo_lb_odds': combo.get('lb_sgm_odds'),
                            'sb_combo_sb_odds': combo.get('sb_sgm_odds')})
                        ladbrokes_seen.add(identity)
                        ladbrokes_activity[identity] = activity_row
                    except (OSError, ValueError, TypeError, AttributeError):
                        warnings.append(f'ladbrokes_unavailable:{day}:{file.name}')
                        read_ok = False
                        ladbrokes_failed_days.add(day)
                        ladbrokes_failed_ids.add(file_id)
                    finally:
                        if read_ok:
                            ladbrokes_read_ids.add(file_id)
        selected, day_picks, production_rules = {}, [], {}
        featured_baseline, backfill_picks, shadow_tags = [], [], set()
        def publication_order(row):
            try:
                role = json.loads((row[1].parent / 'manifest.json').read_text()).get('snapshot_role')
                captured = datetime.fromisoformat(row[3].replace('Z', '+00:00'))
                return (0 if role == 'production' else 1, captured, str(row[1]))
            except (OSError, ValueError, TypeError, AttributeError):
                return (2, datetime.max.replace(tzinfo=timezone.utc), str(row[1]))

        # Featured tracking keeps its chronological selection independently of SGM.
        first = first_publications(publications)
        for tag, report, odds_path, published in first.values():
            if tag in excluded:
                continue
            try:
                sidecar = nba_report_sidecar(report)
                if not sidecar:
                    warnings.append(f'publication_read_warning:{day}:{tag}')
                    continue
                if not cards_only:   # 賽前預計對實際：用第一份已核實發佈（出單嗰刻）；壞咗都唔影響精選
                    try:
                        projection.extend(projection_pairs(day, tag, sidecar, actuals))
                    except (ImportError, ValueError, TypeError, KeyError, AttributeError, OSError):
                        warnings.append(f'projection_unavailable:{day}:{tag}')
                odds = json.loads(odds_path.read_text())
                if featured_trial and day > featured_trial['day']:
                    featured_trial = None
                if target_date:
                    published_tags.add(tag)
                if 'featured_official' in sidecar:
                    if official_featured:
                        official = sidecar['featured_official']
                        featured_bases.setdefault(day, {})[tag] = _featured_engine().base_disclosure(official, sidecar.get('legs') or [])
                        sidecar = official
                    else:
                        shadow_tags.add(tag)
                for pick in sidecar.get('featured') or []:
                    if _valid_pick(pick):
                        day_picks.append((pick, tag, report, odds, published))
                for pick in sidecar.get('featured_v1_shadow', sidecar.get('featured')) or []:
                    if _valid_pick(pick):
                        featured_baseline.append({**pick, 'game_tag': tag})
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                warnings.append(f'publication_read_warning:{day}:{tag}')
                continue
            # 補位（EXP-20261222-42）獨立處理：壞欄位唔可以影響正式精選同每日頭十場排名
            try:
                if not sidecar.get('featured'):
                    pick, at = _backfill_pick(roots, day, tag, report, sidecar, odds, published)
                    if pick:
                        backfill_picks.append(({**pick, 'snapshot_published_at': published}, tag, report, odds, at))
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                warnings.append(f'featured_backfill_unavailable:{day}:{tag}')

        admitted = _featured_engine().published_baseline(
            featured_baseline, {tag: _time(row[3]) for tag, row in first.items()},
            {row[1] for row in day_picks + backfill_picks})
        allowed_featured_tags = {p['game_tag'] for p in admitted}
        day_picks = [row for row in day_picks if row[1] in allowed_featured_tags]
        backfill_picks = [row for row in backfill_picks if row[1] in allowed_featured_tags]

        if official_featured and any(row[0].get('official_source') in ('new_base', 'new_base_absence')
                                     for row in day_picks + backfill_picks):
            # 唯一標籤定義喺 nba_engine.featured（EXP-20261231-01 開咗就係「新模型＋傷停名單」）
            featured_trial = {'day': day, **_featured_engine().trial_badge([row[0] for row in day_picks + backfill_picks])}

        # 生效日前保持原有排序（published 字串，唔改寫歷史）；生效日起 production 先（Sol 2026-12-02）。
        sgm_order = publication_order if day >= NO_MORNING_CHANGE_FROM else (lambda r: (r[3], str(r[1])))
        for tag, report, odds_path, published in sorted(publications, key=sgm_order):
            if tag in excluded:
                continue
            try:
                sidecar = json.loads(Path(str(report)+'.market_legs.json').read_text())
                odds = json.loads(odds_path.read_text())
                role = json.loads((report.parent / 'manifest.json').read_text()).get('snapshot_role')
                if day >= NO_MORNING_CHANGE_FROM and role != 'production':
                    continue  # Featured picks above remain independent of SGM policy.
                rule = sidecar.get('sgm_rule') or 'banker-b2-v1'
                if role == 'production':
                    production_rules.setdefault(tag, rule)
                elif role == 'final_refresh' and production_rules.get(tag) != rule and not _upgrade(production_rules.get(tag), rule, day, role):
                    continue
                # Formal combos only from a sidecar bound to this exact report.
                cards = nba_combos(sidecar, day, tag, []) if nba_report_sidecar(report) else []
                # EXP-20261027-21: under the steady policy combo 1 IS the B2
                # selection and carries a disclosed negative EV.
                steady = sidecar.get('strategy_profile') in STEADY_POLICIES
                card = next((c for c in cards if c['id'].endswith(':combo:1')
                             and c.get('decision') == 'BET' and c.get('odds_status') == 'sportsbet_sgm_quoted'
                             and _number(c.get('odds')) and c['odds'] >= MIN_SGM_PRICE
                             and _number(c.get('metrics',{}).get('expected_value'))
                             and (steady or c['metrics']['expected_value'] > 0)), None)
                if card:
                    card['tracking_kind'] = 'formal'
                # Track the steady research arm when no steady formal combo was
                # published (legacy EV-gated days, or a stop-loss pause).
                if not (steady and card):
                    card = _research_card(sidecar, odds, day, tag, published) or card
                prior = selected.get(tag)
                if prior is not None and day >= NO_MORNING_CHANGE_FROM:
                    continue   # Kelvin 2026-12-01：21:00 已出嘅注單朝早唔換、唔作廢
                if prior is not None:
                    # Kelvin 2026-11-11: a morning refresh that changes a slip replaces it;
                    # the record keeps what the 21:00 slip was. Same legs = no update.
                    # （只適用 2026-12-02 之前嘅賽日，保持已記錄歷史不變。）
                    old = records[prior]
                    cross = rule != old['rule']
                    if cross and not _upgrade(old['rule'], rule, day, role):
                        continue
                    first = (old.get('morning_update') or {}).get('from') or _slip(old)
                    if not card:
                        if cross:   # a C NO BET never voids the B2 slip it would have replaced
                            continue
                        if not (old.get('morning_update') or {}).get('cancelled'):
                            records[prior] = {**old, 'state':'void', 'profit':None,
                                              'morning_update':{'at':published, 'from':first, 'cancelled':True}}
                        continue
                    if _legset(card['legs']) == _legset(old['legs']) and not (old.get('morning_update') or {}).get('cancelled'):
                        continue
                if not card:
                    continue
                legs = []
                teams = {leg.get('player'):leg.get('team') for leg in sidecar.get('legs',[]) if isinstance(leg,dict)}
                # Team comes from the verified game-data/sidecar leg, not market family keys.
                raw = next((c for c in sidecar.get('combos',[]) if str(c.get('combo_id'))=='1'), {})
                priced = {_key(tag, l): l for l in sidecar.get('legs',[]) if isinstance(l,dict)}
                for leg in card['legs']:
                    result = settlements.get(_key(tag,leg), {})
                    team_match = next((l.get('team') for l in raw.get('legs',[])
                                       if l.get('player')==leg.get('player')), None)
                    team = team_match or teams.get(leg.get('player'))
                    if team not in tag.split('_'):
                        team = ''
                    legs.append({**leg, 'team':team, 'why':_why(priced.get(_key(tag,leg)), sidecar, leg),
                                 'state':{'hit':'won','miss':'lost','void':'void'}.get(result.get('outcome'),'pending'),
                                 'actual':result.get('actual'), 'settled_at':result.get('settled_at')})
                states = [leg['state'] for leg in legs]
                if not states:
                    continue
                # Any void leg makes the whole slip 作廢, even beside a lost leg: kept
                # as a record, never counted as a bet (no assumed refund, no repriced
                # win) — Kelvin 2026-11-03.
                state, profit = settle_sgm(card.get('odds'), states)
                records.append({'id':card['id'], 'day':day, 'event_name':card['event_name'], 'game_tag':tag,
                                'start_time_utc':odds.get('event_start_time'), 'published_at':published,
                                'sportsbet_event_id':odds.get('sportsbet_event_id'),
                                'snapshot_id':report.parent.name, 'odds':card['odds'], 'stake':1,
                                'tracking_kind':card['tracking_kind'], 'model_version':sidecar.get('sgm_rule') or card.get('model_version'),
                                'rule': sidecar.get('sgm_rule') or 'banker-b2-v1',
                                # Stop-loss scope (EXP-20261027-21) is the formal policy in force at publication.
                                'strategy_profile': ('banker-steady-c-ms2-v1' if sidecar.get('sgm_rule') == 'banker-c-ms2-v1' else 'banker-steady-b2-v1') if sidecar.get('strategy_profile') in STEADY_POLICIES else sidecar.get('strategy_profile'),
                                'model_probability':card.get('model_probability', card.get('metrics',{}).get('model_probability')),
                                'state':state, 'profit':profit, 'legs':legs,
                                'settled_at':max((l.get('settled_at') or '' for l in legs),default='') or None})
                if prior is None:
                    selected[tag] = len(records) - 1
                else:
                    records[prior] = {**records.pop(), 'morning_update':{'at':published, 'from':first}}
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                warnings.append(f'publication_unavailable:{day}:{tag}')
        # 正選同補位各自讀一次收盤檔（同基準一樣）；guard_unavailable 只由 dashboard 出口打開。
        read_warning = lambda: warnings.append(f"publication_read_warning:{day}:availability")
        featured_records.extend(_with_ladbrokes_single(_featured_records(day, day_picks, actuals, sources, settlements=settlements, on_unavailable=read_warning, guard_unavailable=guard_unavailable, shadow_tags=shadow_tags, settle_withdrawn=settle_withdrawn), sources))
        # 補位（EXP-20261222-42，Kelvin 2026-12-22 批）：計入正式精選同 ROI 板；tracking_kind 分開，
        # 等凍結咗嘅 v1／v2 forward 評估照舊只讀原本嗰批。
        featured_records.extend({**row, 'id': row['id'] + '-backfill', 'tracking_kind': 'featured_backfill'}
                                for row in _with_ladbrokes_single(_featured_records(day, backfill_picks, actuals, sources, settlements=settlements, on_unavailable=read_warning, guard_unavailable=guard_unavailable, shadow_tags=shadow_tags, settle_withdrawn=settle_withdrawn), sources))
    featured_clv = None
    try:
        auto = Path(__file__).resolve().parents[3] / '.agents' / 'skills' / 'nba' / 'nba_daily_auto'
        if str(auto) not in sys.path:
            sys.path.insert(0, str(auto))
        import nba_featured_clv
        nba_featured_clv.annotate(featured_records, ledger_root / 'ledger', clv_cache_dir or cache_dir or ledger_root / 'reports')
        featured_clv = nba_featured_clv.summary(featured_records)
    except Exception:
        pass
    from nba_engine.featured import ABSENCE_LABEL, ABSENCE_SOURCE, probability_label
    trial_source = (ABSENCE_SOURCE if featured_trial and featured_trial.get('label') == ABSENCE_LABEL
                    else bool(featured_trial))
    result = {'schema_version':2, 'inception_date':TRACKING_START_DATE, 'basis':'first_verified_formal_or_steady_research', 'stake_dollars':1,
            'status':'valid' if folders else 'unavailable', 'generated_at':datetime.now(timezone.utc).isoformat(),
            'covered_dates':sorted(folders), 'records':records, 'no_prediction': no_prediction,
            # EXP-20261110-01 大細盤精選 paper bets: kept apart so the ROI board, the steady
            # stop-loss and the SGM views (which all read `records`) never see them.
            'model_label':probability_label(trial_source),
            'model_tooltip':featured_trial['tooltip'] if featured_trial else '取自已發佈嘅里程碑模型機率',
            **({'featured_bases': featured_bases} if featured_bases else {}),
            **({'featured_trial': featured_trial} if featured_trial else {}),
            'featured_records':featured_records, 'featured_clv':featured_clv, 'featured_inception_date':FEATURED_START_DATE,
            'ladbrokes_records': ladbrokes_records, 'ladbrokes_activity': list(ladbrokes_activity.values()),
            'ladbrokes_scanned_days': sorted(ladbrokes_scanned_days),
            'ladbrokes_failed_days': sorted(ladbrokes_failed_days),
            'ladbrokes_failed_ids': sorted(ladbrokes_failed_ids - ladbrokes_read_ids - ladbrokes_excluded_ids),
            'ladbrokes_excluded_ids': sorted(ladbrokes_excluded_ids),
            'ladbrokes_read_ids': sorted(ladbrokes_read_ids),
            'ladbrokes_cleared_days': sorted(ladbrokes_cleared_days),
            'ladbrokes_summary': ladbrokes_summary(ladbrokes_records),
            'ladbrokes_inception_date': '2026-12-04',
            'warnings':sorted(set(warnings))}
    if cards_only:
        return {**result, 'cards_only': True, 'target_date': target_date,
                **({'featured_published_tags': sorted(published_tags)} if target_date else {})}
    try:
        result['bet_return_days'] = _bet_return_days(ledger_root, bet_return_reports)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        warnings.append(f'bet_return_unavailable:{type(exc).__name__}')
        result['bet_return_days'] = []
        result['warnings'] = sorted(set(warnings))
    result['featured_forward_counts'] = _featured_forward_counts()
    result['sgm_buffer_records'] = _sgm_buffer_records(roots)
    result['sgm_buffer_baseline'] = _sgm_buffer_baseline(roots, ledger_root, result['sgm_buffer_records'])
    result['ou_sgm_buffer_records'] = _with_ladbrokes_price(_ou_sgm_records(roots, 'ou_sgm_buffer_v2.jsonl'), roots)
    over = _ou_sgm_records(roots, 'ou_sgm_over_v1.jsonl')
    eligible_over = [r for r in over if not _was_written_off(r, no_prediction)]
    eligible_days = [{**d, 'picks': [p for p in d.get('picks') or [] if not _was_written_off(
        {'day': d.get('target_date'), 'game_tag': p.get('game_tag')}, no_prediction)]}
        for d in result['bet_return_days']]
    result['bet_return_days'] = _mark_written_off_days(result['bet_return_days'], no_prediction)
    result['bet_return_picks'] = _bet_return_picks(eligible_over, eligible_days)
    result['ou_sgm_over_records'] = _mark_bet_return_pick(eligible_over, result['bet_return_picks'])
    result['ou_sgm_ladbrokes_records'] = [{**r, 'book': 'ladbrokes'} for r in _ou_sgm_records(roots, 'ou_sgm_buffer_ladbrokes_v1.jsonl')]
    # Kelvin 2026-12-22：Bet Return 同大細 SGM 每隻腳都要有「點解揀」（只顯示）
    for name in ('bet_return_picks', 'ou_sgm_over_records', 'ou_sgm_buffer_records', 'ou_sgm_ladbrokes_records'):
        result[name] = _with_ou_leg_why(result[name], bet_return_reports)
    result['ou_sgm_value_records'] = _ou_sgm_records(roots, 'ou_sgm_value_v1.jsonl')
    if bet_return_reports:
        for name in ('sgm_buffer_records', 'ou_sgm_value_records'):
            result[name] = _with_ou_leg_why(result[name], bet_return_reports, estimates_only=True)
    result['ou_sgm_buffer_baseline'] = _ou_sgm_baseline(roots, ledger_root, result['ou_sgm_buffer_records'], 'ou_sgm_buffer_v2.jsonl')
    result['ou_sgm_value_baseline'] = _ou_sgm_baseline(roots, ledger_root, result['ou_sgm_value_records'], 'ou_sgm_value_v1.jsonl')
    result['featured_v2'] = _featured_v2(ledger_root, cache_dir)
    result['recal_forward'] = _recal_forward(ledger_root, cache_dir)
    result['projection_review'] = projection_summary(projection)
    return result


def _tracking_roots(repo_root):
    """The runtime, workspace and archive roots used by tracking."""
    roots = [Path(repo_root)]
    added = str(Path(repo_root) / '.agents' / 'skills')
    sys.path.insert(0, added)
    try:
        from shared_wong_choi.release_automation import production_roots
        runtime = production_roots().get('nba')
        if runtime:
            roots.append(Path(runtime))
        roots.append(Path(os.environ.get('WONGCHOI_NBA_DATA_ROOT') or Path.home() / 'WongChoiData' / 'Wong Choi NBA Analysis'))
        return list(dict.fromkeys(roots))
    finally:
        sys.path.remove(added)


def export_tracking(repo_root, clv_cache_dir=None, cache_dir=None, *, cards_only=False, target_date=None,
                    guard_unavailable=False, official_featured=False, settle_withdrawn=False):
    """Locate installed runtime and archives, never production data during tests.

    settle_withdrawn：見 `_featured_records`。預設 False = 舊口徑（凍結評估器用）；正式出口要明確傳 True。"""
    ledger = os.environ.get('WONGCHOI_NBA_MARKET_LEDGER_ROOT')
    if 'pytest' in sys.modules and not ledger:
        return {'schema_version':1,'status':'unavailable','records':[], 'warnings':['test_isolation']}
    roots = [Path(repo_root)] if 'pytest' in sys.modules else _tracking_roots(repo_root)
    return build_tracking(roots, ledger or Path.home()/'WongChoiData'/'NBA_Market_Eval',
                          _firewall(), clv_cache_dir, cache_dir,
                          cards_only=cards_only, target_date=target_date,
                          guard_unavailable=guard_unavailable, official_featured=official_featured,
                          settle_withdrawn=settle_withdrawn)


def _firewall():
    from .multisport_exporter import nba_publication_firewall
    return nba_publication_firewall
