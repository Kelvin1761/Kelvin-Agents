#!/usr/bin/env python3
"""Daily triage of evidence-checked investigator findings; does not change models."""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import date, datetime, timedelta
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from zoneinfo import ZoneInfo

try:
    from .investigator_design import relabel, LABEL
except ImportError:
    from investigator_design import relabel, LABEL

DOMAINS = ('au', 'hkjc', 'nba', 'tennis')
TYPES = {'extraction_error', 'data_gap', 'model_misuse'}
SEEDS = [
    dict(id='AU-DATAGAP-NOISE', domain='au', title='Facts 空 going 被誤報',
         regex=r'(?=.*facts)(?=.*going)(?=.*(?:空|缺|missing|empty))', types=['data_gap'], status='open'),
    dict(id='AU-FACTS-GOING', domain='au', title='步速圖缺地況',
         regex=r'(?:going.*(?:空|缺|missing|empty)|(?:空|缺).*going|步速圖.*(?:地況|going))', types=[], status='open'),
    # 12-14：舊 regex 見「試閘」就中，夾埋試閘分／備戰分等其他問題，令已修 bug 假「再出現」。
    dict(id='AU-FORMLINE-DUP', domain='au', title='賽績線對手後續賽事重複計',
         regex=r'(?=.*(?:賽績線|formline|對手|followup))(?=.*(?:重複|兩次|三次|去重|計兩|計三))', types=[], status='open'),
    dict(id='AU-FORMLINE-TRIAL', domain='au', title='試閘 First Start 負名次',
         regex=r'(?:負名次|first\s*start.{0,40}(?:負|-\s*\d))', types=[], status='open'),
    dict(id='AU-CLASS-LABEL', domain='au', title='班次獎金標籤',
         regex=r'\sau_facts_prize_column_mislabeled$', types=[], status='open'),
    dict(id='AU-STRONG-RATIO-LABEL', domain='au', title='強組比例標籤',
         regex=r'強組比例', types=[], status='open'),
    # --- Known repeating clusters (2026-12-09 sample triage) ---
    dict(id='AU-JOCKEY-FALLBACK', domain='au', title='騎師／人馬組合用 fallback',
         regex=r'(?:jockey_horse_fit|jockey_missing_neutral|人馬(?:配搭|合拍|合作|夾檔)|騎師.*fallback|jockey_score.*(?:fallback|退[返回]))',
         types=['data_gap'], status='hypothesis'),
    dict(id='AU-DISTANCE-MISMATCH', domain='au', title='距離分佈／同程紀錄與賽績表矛盾',
         regex=r'(?:距離分佈|距離紀錄|距離統計|距離摘要|同程(?:成績|戰績|紀錄|數字|場數)|同程.*(?:矛盾|不符|唔一致|對唔上|漏計|未跑過)|頭馬距離序列|未有頭馬紀錄|未跑過且無相近近績|無相近近績|歸入\s*\d+m|併入\s*\d+m|計入\s*\d+m|winrange)',
         types=['extraction_error'], status='open'),
    dict(id='AU-DEBUT-NEUTRAL', domain='au', title='初出／早期生涯馬多項退返中性或 fallback',
         regex=r'(?:初出馬|debut|early_career|生涯(?:[僅只得]|都只出賽)*\s*[01](?!\d)\s*場|(?<!\d)[01]\s*場?正式賽(?:績|事)|(?:僅[得跑出戰]*|只有|均得)\s*1(?!\d)\s*場|(?:無|冇)正式賽(?:績|事)|consistency_fallback|fallback_composite|form_quality_fallback)',
         types=['data_gap'], status='hypothesis'),
    dict(id='AU-SECTIONAL-MISSING', domain='au', title='段速／L600／PF 數據缺失退返中性',
         regex=r'(?:sectional_score|pace_figure_score|pace\s*figure|l600/rt|pf\s*l600|早段步速.*(?:缺|空|未知)|段速.*(?:缺|未知|中性|60))',
         types=['data_gap'], status='hypothesis'),
    dict(id='AU-PACE-SETTLE-CONFLICT', domain='au', title='步速圖走位與跑法矛盾',
         regex=r'(?:official_settle|speedpos|blended_settle|our_settle|settled.*(?:矛盾|跑法)|跑法(?:分類|判斷).*矛盾|錯歸入\s*on_pace|列為\s*on_pace.*守中)',
         types=['extraction_error', 'data_gap'], status='open'),
    dict(id='AU-PACE-UNCLASSIFIED', domain='au', title='步速圖 predicted_pace 未明／多駒 unclassified',
         regex=r'(?:predicted_pace.*未明|未明.*pace_confidence|pace_confidence.*(?:low|clear)|unclassified|步速(?:預測|圖).*(?:未明|無領放|冇領放|信心低))',
         types=['data_gap', 'extraction_error'], status='open'),
    dict(id='AU-RATING-FALLBACK', domain='au', title='缺官方評分 rating_score 用 class_proxy fallback',
         regex=r'(?:rating_score.*(?:fallback|class_proxy|底值|退[返回]|中性)|class_proxy|缺[少乏]?.*評分.*rating_score)',
         types=['data_gap'], status='hypothesis'),
    dict(id='AU-EFFORT-UNKNOWN', domain='au', title='近 3 仗走位消耗未知退返預設 2.5',
         regex=r'(?:走位消耗.*(?:未知|缺|空|2\.5)|加權(?:累積)?消耗.*2\.5|近\s*[3三]\s*仗消耗.*未知)',
         types=['data_gap'], status='hypothesis'),
    dict(id='AU-CLASS-MISSING', domain='au', title='Formguide 缺今仗班次致 class_score 退返 60',
         regex=r'(?:class_score.*(?:60|退[返回]|中性)|class:\s*-.*class_score|缺.*班次.*class_score)',
         types=['data_gap'], status='open'),
    dict(id='AU-HYP-PACE-BARRIER-ONLY', domain='au', title='pace_map_score 僅按大場檔位忽略步速跑法',
         regex=r'(?:barrier_rank_big_field|pace_map_score|大場次?檔位|細場.*檔位)',
         types=['model_misuse'], status='hypothesis'),
    dict(id='AU-HYP-PACE-FIG-CONTEXT', domain='au', title='pace_figure_score 用全場 RaceL600 未校場地敗距',
         regex=r'(?:pace_figure_score|racel600|sportsbet_race_context|l600\s*delta|l600\s*環境分)',
         types=['model_misuse'], status='hypothesis'),
    dict(id='AU-HYP-CLASS-WEIGHT-FLAT', domain='au', title='降班或頂磅旗標未反映入 class／weight 分數',
         regex=r'(?:class_score.*(?:60|中性)|(?:class_drop|降班).*class_score|weight_score.*(?:60|中性)|top_weight.*weight_score)',
         types=['model_misuse'], status='hypothesis'),
    dict(id='AU-HYP-SPELL-FORM-MIX', domain='au', title='久休復出／form_flattered 仍沿用休前賽績推高分數',
         regex=r'(?:休前往績|休前賽績|休前後?.*分開睇|久休.*(?:首仗|復出)|form_flattered|休\s*\d+\s*日後?復出)',
         types=['model_misuse'], status='hypothesis'),
    dict(id='AU-HYP-FORMLINE-WEIGHT', domain='au', title='賽績線高分與本馬近績背離',
         regex=r'(?:form_?line|賽績線)',
         types=['model_misuse'], status='hypothesis'),
    dict(id='HKJC-TRACKWORK-UNUSED', domain='hkjc', title='晨操已提取但 trackwork 分數仍劃一中性 60',
         regex=r'(?:trackwork|晨操.*(?:60|中性|冇反映|未反映|劃一))',
         types=['model_misuse'], status='hypothesis'),
]


def _seed_entry(seed):
    return dict(
        id=seed['id'],
        domain=seed['domain'],
        title=seed['title'],
        regex=seed['regex'],
        types=list(seed['types']),
        status=seed.get('status', 'open'),
        commit=None,
        reason=None,
        first_seen=None,
        last_seen=None,
        count=0,
        daily_counts={},
    )

def root():
    return Path(os.environ.get('WONGCHOI_CONTROL_STATE_ROOT') or Path.home() / 'WongChoiData/WongChoiControl')

def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, prefix='.' + path.name, delete=False) as f:
            name = f.name
            json.dump(value, f, ensure_ascii=False, indent=2)
            f.write('\n')
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        if name and os.path.exists(name):
            os.unlink(name)

@contextmanager
def locked(base):
    directory = base / 'bugs'
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / '.registry.lock').open('a') as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield

def registry(base):
    path = base / 'bugs/registry.json'
    if path.exists():
        data = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(data, dict) or not isinstance(data.get('bugs'), list):
            raise ValueError('registry.json 格式錯誤')
        existing_ids = {b.get('id') for b in data['bugs'] if isinstance(b, dict)}
        added = False
        # 種子嘅 regex／types 係唯一真源：改咗就同步落登記冊（計數、狀態保留）。
        by_id = {s['id']: s for s in SEEDS}
        for b in data['bugs']:
            seed = by_id.get(b.get('id')) if isinstance(b, dict) else None
            if seed and (b.get('regex') != seed['regex'] or b.get('types') != list(seed['types'])):
                b['regex'], b['types'] = seed['regex'], list(seed['types'])
                added = True
        for seed in SEEDS:
            if seed['id'] not in existing_ids:
                data['bugs'].append(_seed_entry(seed))
                existing_ids.add(seed['id'])
                added = True
        if added:
            atomic_json(path, data)
        return data
    data = {'version': 1, 'bugs': [_seed_entry(seed) for seed in SEEDS]}
    atomic_json(path, data)
    return data

def match_bug(bugs, domain, finding):
    # Match the claim and field, never quoted evidence: unrelated citations are common.
    content = ' '.join(str(finding.get(k) or '') for k in ('claim', 'field'))
    for bug in bugs:
        if bug['domain'] != domain or (bug.get('types') and finding['type'] not in bug['types']):
            continue
        if bug.get('regex') and re.search(bug['regex'], content, re.I):
            return bug
        if bug.get('keywords') and all(str(x).lower() in content.lower() for x in bug['keywords']):
            return bug
    return None

def normalize(s):
    s = re.sub(r'\d+(?:\.\d+)?|[０-９]+', '', s.lower())
    s = re.sub(r'[^\w\u3400-\u9fff]+', '', s, flags=re.UNICODE)
    return s or '（無文字）'

def read_findings(base, day):
    found, missing = [], []
    for domain in DOMAINS:
        path = base / 'reviews' / domain / (day + '.investigate.json')
        if not path.exists():
            missing.append(domain)
            continue
        data = json.loads(path.read_text(encoding='utf-8'))
        for case in data.get('cases', []):
            for item in case.get('findings_kept', []):
                if isinstance(item, dict) and item.get('type') in TYPES:
                    found.append((domain, relabel(domain, item)))
    return found, missing

def render(result, limit=10, new_domains=None):
    lines = [f"每日問題板 {result['date']}：新發現 {result['total']} 條"]
    if new_domains:
        lines.insert(0, '新到調查檔：' + '、'.join(new_domains))
        without_candidates = [d for d in new_domains if not any(c['domain'] == d for c in result['candidates'])]
        if without_candidates:
            lines.insert(1, '新到調查檔無未分類候選：' + '、'.join(without_candidates))
    if result['missing_domains']:
        lines.append('未有調查檔（可能無賽事，未核實）：' + '、'.join(result['missing_domains']))
    wontfix_count = result.get('wontfix_count', 0)
    hypothesis_count = result.get('hypothesis_count', 0)
    bugs = []
    for bug in result['matched']:
        status = bug.get('status')
        if status == 'wontfix':
            if 'wontfix_count' not in result:
                wontfix_count += bug.get('count', 0)
            continue
        if status == 'hypothesis':
            if 'hypothesis_count' not in result:
                hypothesis_count += bug.get('count', 0)
            continue
        bugs.append(bug)
    lines.append('已知問題：')
    for bug in bugs:
        suffix = f"，未修 {bug['open_days']} 日" if bug['status'] == 'open' else ''
        if bug['status'] == 'fixed' and bug.get('fixed_reappeared'):
            suffix = '，🚩修咗但仲出現'
        lines.append(f"・{bug['id']} {bug['title']}：{bug['count']} 條（{bug['status']}{suffix}）")
    if not bugs:
        lines.append('・無')
    if hypothesis_count:
        lines.append(f'假設（已入帳）：{hypothesis_count} 條')
    if wontfix_count:
        lines.append(f'已知唔修 {wontfix_count} 條')
    lines.append('未分類新候選：')
    candidates = result['candidates']
    if new_domains:
        # 新到 domain 至少各保一條，再排喺前面，免被截斷搞到「已發」但睇唔到。
        firsts = [next(g for g in candidates if g['domain'] == d) for d in new_domains
                  if any(g['domain'] == d for g in candidates)]
        candidates = firsts + [g for g in candidates if g not in firsts]
    for group in candidates[:max(limit, len(new_domains or ()))]:
        lines.append(f"・{group['domain']} {group['example']}：{group['count']} 條")
    if not result['candidates']:
        lines.append('・無')
    return '\n'.join(lines)

LOOKBACK_DAYS = 3

def _commit_date(commit):
    """舊 fixed bug 冇 fixed_on：用 commit 日期（YYYY-MM-DD）補；攞唔到就 None（唔標 reappeared）。"""
    if not commit:
        return None
    try:
        out = subprocess.run(['git', '-C', str(Path(__file__).resolve().parents[3]), 'show', '-s', '--format=%cI', commit],
                             capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    try:  # 提交者時區可以同悉尼唔同日，轉返悉尼先取日期
        return datetime.fromisoformat(out.stdout.strip()).astimezone(ZoneInfo('Australia/Sydney')).date().isoformat()
    except ValueError:
        return None

class LookbackResults(list):
    """回看結果；errors = {日: 錯誤訊息}。"""
    errors = None

def _sydney_now():
    return datetime.now(ZoneInfo('Australia/Sydney'))

def _write_heartbeat(base, today, started, status):
    atomic_json(base / 'bugs/last_run.json', {'date': today, 'started_at': started,
                                             'completed_at': _sydney_now().isoformat(), 'status': status})

def _load_state(base):
    path = base / 'bugs/telegram_state.json'
    state = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    state.setdefault('sent_dates', [])
    state.setdefault('sent_domains', {})
    return path, state

def _send(text):
    """發 primary Telegram；回傳 True = 真發出（disabled／dry_run 唔算）。"""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'shared_racing/scripts'))
    import racing_telegram
    response = racing_telegram.send_message(text, audience='primary')
    if not response.get('ok'):
        raise RuntimeError(f'Telegram 發送失敗：{response.get("status")}')
    return response.get('status') not in ('disabled', 'dry_run')

def _available(result):
    return [d for d in DOMAINS if d not in result['missing_domains']]

def _sent_before(state, day):
    """呢日（賽日）已發過邊啲 domain。舊 sent_dates 係「執行日」語義（嗰陣讀錯咗今日嘅調查檔，
    發出去嘅唔係嗰個賽日嘅結果），所以回看模式唔當佢已發。"""
    return set(state['sent_domains'].get(day, ()))

def _run_day(day, base, telegram, force_telegram):
    """單日（--date）：行為同舊版一樣，一日最多發一次。"""
    result = _run_locked(day, base)
    if telegram:
        path, state = _load_state(base)
        if force_telegram or day not in state['sent_dates'] and day not in state['sent_domains']:
            before = _sent_before(state, day)
            new = [d for d in _available(result) if d not in before]
            if not _send(render(result, 5, new_domains=new)):
                return result  # 冇真發出：唔記已發，下次照推
            state['sent_domains'][day] = sorted(set(_available(result)) | _sent_before(state, day))
            atomic_json(path, state)
    return result

def _run_lookback(today, base, telegram):
    """冇 --date：處理今日前 LOOKBACK_DAYS 日＋今日（舊到新）；多日合併成一條 Telegram。"""
    today_date = date.fromisoformat(today)
    days = [(today_date - timedelta(days=n)).isoformat() for n in range(LOOKBACK_DAYS, -1, -1)]
    results = LookbackResults()
    results.errors = {}
    for day in days:
        try:
            results.append(_run_locked(day, base))
        except Exception as exc:  # 一日壞檔唔好拖死其他日
            results.errors[day] = f'{type(exc).__name__}: {exc}'
    if telegram:
        path, state = _load_state(base)
        due = [(r, [d for d in _available(r) if d not in _sent_before(state, r['date'])]) for r in results]
        due = [(r, new) for r, new in due if new]
        if due and _send('\n\n'.join(render(r, 5, new_domains=new) for r, new in due)):
            for r, _new in due:
                state['sent_domains'][r['date']] = sorted(set(_available(r)) | _sent_before(state, r['date']))
            atomic_json(path, state)
    return results

def run(day, base, telegram=False, force_telegram=False):
    """day=None → 回看模式（回傳 result 列表）；否則單日（回傳 result）。"""
    if day is not None and day != date.fromisoformat(day).isoformat():
        raise ValueError('日期必須為 YYYY-MM-DD')
    with locked(base):
        today = _sydney_now().date().isoformat()
        started = _sydney_now().isoformat()
        try:
            if day is None:
                out = _run_lookback(today, base, telegram)
            else:
                out = _run_day(day, base, telegram, force_telegram)
        except Exception:
            if day is None or day == today:
                _write_heartbeat(base, today, started, 'failed')
            raise
        if day is None or day == today:
            _write_heartbeat(base, today, started, 'failed' if day is None and out.errors else 'succeeded')
        return out

def _run_locked(day, base):
    day_date = date.fromisoformat(day)
    findings, missing = read_findings(base, day)
    data = registry(base)
    counts = Counter()
    groups = defaultdict(list)
    design_count = 0
    for domain, item in findings:
        if item.get('label') == LABEL:
            design_count += 1
            continue
        bug = match_bug(data['bugs'], domain, item)
        if bug:
            counts[bug['id']] += 1
        else:
            claim = str(item.get('claim') or item.get('field') or '（無文字）')
            groups[(domain, normalize(claim))].append(claim)
    matched = []
    seen_ids = set()
    wontfix_count = 0
    hypothesis_count = 0
    fixed_suppressed_count = 0
    for bug in data['bugs']:
        # Reruns replace only available domains, keeping data from missing sources intact.
        if bug['domain'] not in missing:
            days = bug.setdefault('daily_counts', {})
            if counts[bug['id']]:
                days[day] = counts[bug['id']]
            else:
                days.pop(day, None)
            bug['count'] = sum(days.values())
            bug['first_seen'] = min(days, default=None)
            bug['last_seen'] = max(days, default=None)
        hit_count = counts[bug['id']]
        if not hit_count or bug['id'] in seen_ids:
            continue
        seen_ids.add(bug['id'])
        status = bug.get('status')
        if status == 'wontfix':
            wontfix_count += hit_count
            continue
        if status == 'hypothesis':
            hypothesis_count += hit_count
            continue
        reappeared = False
        if status == 'fixed':
            if not bug.get('fixed_on'):
                bug['fixed_on'] = _commit_date(bug.get('commit'))
            fixed_on = bug.get('fixed_on')
            if fixed_on and day <= fixed_on:
                fixed_suppressed_count += hit_count
                continue
            reappeared = bool(fixed_on) and day > fixed_on
        first_seen = bug.get('first_seen') or day
        age = max(0, (day_date - date.fromisoformat(first_seen)).days)
        matched.append(dict(id=bug['id'], title=bug['title'], status=status,
                            count=hit_count, open_days=age,
                            fixed_reappeared=reappeared, domain=bug['domain']))
    candidates = sorted((dict(domain=d, normalized=n, example=v[0], count=len(v))
                         for (d, n), v in groups.items()), key=lambda x: (-x['count'], x['domain'], x['normalized']))  # 唔喺度截：截斷只喺 render，先保到新到 domain
    unmatched = sum(len(v) for v in groups.values())
    result = dict(date=day, total=len(findings) - design_count, design_count=design_count, unmatched=unmatched,
                  wontfix_count=wontfix_count, hypothesis_count=hypothesis_count,
                  fixed_suppressed_count=fixed_suppressed_count,
                  missing_domains=missing, matched=matched, candidates=candidates)
    atomic_json(base / 'bugs/registry.json', data)
    atomic_json(base / 'bugs/daily' / (day + '.json'), result)
    (base / 'bugs/daily' / (day + '.md')).write_text(render(result) + '\n', encoding='utf-8')
    return result

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('run')
    p.add_argument('--date', default=None, help='只處理呢日；冇俾 = 回看今日前 3 日＋今日')
    p.add_argument('--telegram', action='store_true')
    p.add_argument('--force-telegram', action='store_true', help='同一日期再次發送（需要 --telegram）')
    sub.add_parser('list')
    p = sub.add_parser('mark')
    p.add_argument('--id', required=True)
    p.add_argument('--status', required=True, choices=('open', 'fixed', 'wontfix', 'hypothesis'))
    p.add_argument('--commit')
    p.add_argument('--reason')
    args = parser.parse_args()
    base = root()
    if args.command == 'run':
        if args.force_telegram and not args.telegram:
            parser.error('--force-telegram 需要 --telegram')
        if args.force_telegram and args.date is None:
            parser.error('--force-telegram 需要 --date（只限單日模式）')
        out = run(args.date, base, args.telegram, args.force_telegram)
        print('\n\n'.join(render(r) for r in out) if isinstance(out, list) else render(out))
        if isinstance(out, LookbackResults) and out.errors:
            print('\n處理失敗嘅日子：\n' + '\n'.join(f'・{d}：{e}' for d, e in out.errors.items()))
            sys.exit(1)
        return
    with locked(base):
        data = registry(base)
        if args.command == 'list':
            print(json.dumps(data['bugs'], ensure_ascii=False, indent=2))
            return
        if args.status == 'fixed' and not re.fullmatch(r'[0-9a-fA-F]{7,40}', args.commit or ''):
            parser.error('fixed 需要 --commit SHA（7–40 個十六進位字元）')
        if args.status == 'wontfix' and not (args.reason or '').strip():
            parser.error('wontfix 需要 --reason')
        bug = next((b for b in data['bugs'] if b['id'] == args.id), None)
        if bug is None:
            parser.error('未知 bug id')
        bug.update(status=args.status, commit=args.commit if args.status == 'fixed' else None,
                   fixed_on=_sydney_now().date().isoformat() if args.status == 'fixed' else None,
                   reason=args.reason if args.status == 'wontfix' else None)
        atomic_json(base / 'bugs/registry.json', data)
        print(f"{bug['id']}: {bug['status']}")

if __name__ == '__main__':
    main()
