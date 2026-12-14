"""Read-only Ladbrokes NBA event-card capture.

Paper tracking only; never places bets. Manual dry run:
python3 .agents/skills/nba/nba_daily_auto/nba_ladbrokes.py --folder "<day folder>" --date 2026-12-04 --snapshot "<snapshot dir>" --dry-run
"""
from __future__ import annotations

from datetime import datetime, timezone
import ast
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import signal
import sys
import tempfile
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nba_schedule import canonical_team_abbr

BASE = 'https://api.ladbrokes.com.au/v2/sport/'
HEADERS = {'User-Agent': 'WongChoi-research/1.0 (personal, read-only)',
           'Accept': 'application/json', 'Content-Type': 'application/json'}
PAGE = 'https://www.ladbrokes.com.au/sports/basketball/usa/nba'
MAX_RUNTIME_S = 300
HARD_KILL_GRACE_S = 60


class RuntimeLimit(BaseException):   # BaseException：唔會被任何 except Exception／OSError 食咗（Sol 第二輪）
    pass


def _process_table() -> dict[int, tuple[int, str]]:
    """{pid: (ppid, 啟動時間)}；啟動時間用嚟核身份（PID 重用唔會殺錯人）。"""
    import subprocess
    out = subprocess.run(['ps', '-A', '-o', 'pid=,ppid=,lstart='], capture_output=True, text=True, timeout=10,
                         check=True).stdout
    table = {}
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
            table[int(parts[0])] = (int(parts[1]), parts[2].strip())
    return table


def _descendants(table: dict[int, tuple[int, str]], root: int) -> dict[int, str]:
    """root 嘅所有子孫（唔理 process group：playwright 將 chromium 放喺另一組）→ {pid: 啟動時間}。"""
    children: dict[int, list[int]] = {}
    for pid, (ppid, _start) in table.items():
        children.setdefault(ppid, []).append(pid)
    found: dict[int, str] = {}
    stack = [root]
    while stack:
        for kid in children.get(stack.pop(), []):
            if kid not in found and kid != root:
                found[kid] = table[kid][1]
                stack.append(kid)
    return found


def install_runtime_limit(seconds: int = MAX_RUNTIME_S, grace: int = HARD_KILL_GRACE_S) -> None:
    """兩段限時：夠鐘先拋 RuntimeLimit（俾 playwright 嘅 with 關瀏覽器）；再過 grace 秒仲未走就硬殺。

    2026-12-09 發現：RuntimeLimit 喺 playwright sync greenlet 入面被食咗，個進程 100% CPU 空轉咗 25 個鐘
    （連 node driver 同 chrome-headless）。所以：
    * 軟限時：記低當刻全部子孫 {pid: 啟動時間}（唔理 process group —— chromium 喺另一組）。
    * 硬限時（唔拋例外）：合併「而家嘅子孫」同「軟限時記低、而家仲喺度兼啟動時間一樣」嘅（driver 先走、
      chromium 被重新收養都捉到；PID 重用唔會殺錯），逐個 SIGKILL，再 os._exit(124) —— 冇嘢食得咗（Sol r1–r2）。"""
    recorded: dict[int, str] = {}

    def _hard_kill(_signum, _frame):
        try:
            sys.stderr.write(f'nba_ladbrokes still alive {grace}s after RuntimeLimit; hard kill\n')
            sys.stderr.flush()
        except Exception:  # noqa: BLE001
            pass
        try:
            table = _process_table()
            targets = _descendants(table, os.getpid())
            for pid, started in recorded.items():
                if pid in table and table[pid][1] == started:
                    targets.setdefault(pid, started)
        except Exception:  # noqa: BLE001 — 核唔到身份就唔發 signal（PID 可能已重用），自己照走（Sol r3）
            targets = {}
        for pid in targets:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        os._exit(124)

    def _timeout(_signum, _frame):
        try:
            recorded.update(_descendants(_process_table(), os.getpid()))
        except Exception:  # noqa: BLE001
            pass
        signal.signal(signal.SIGALRM, _hard_kill)
        signal.alarm(grace)
        raise RuntimeLimit(f'nba_ladbrokes exceeded {seconds}s')
    signal.signal(signal.SIGALRM, _timeout)
    signal.alarm(seconds)


STATS = {'Points': 'points', 'Rebounds': 'rebounds', 'Assists': 'assists',
         'Three Point FG': 'threes_made', 'Threes': 'threes_made'}


@lru_cache(maxsize=1)
def _team_names():
    # The extractor owns the full-name mapping; read its literal without importing
    # its optional curl dependency or executing its module-level side effects.
    source = Path(__file__).resolve().parents[1] / 'nba_data_extractor/scripts/claw_sportsbet_odds.py'
    tree = ast.parse(source.read_text(encoding='utf-8'))
    names = next(ast.literal_eval(node.value) for node in tree.body
                 if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'TEAM_NAMES' for t in node.targets))
    return names


def _team_abbr(value):
    return canonical_team_abbr(_team_names().get(str(value), value))


class LadbrokesUnavailable(RuntimeError):
    pass


def _get(url, timeout=20):
    with urlopen(Request(url, headers=HEADERS), timeout=timeout) as response:
        return json.load(response)


def discover_events(browser=None):
    """One ordinary mobile Chromium page load; browser may be injected for tests."""
    captured = []
    def response_seen(response):
        if 'operationName=SportingCompetitionScreen' not in response.url:
            return
        try:
            body = response.json()
            if 'upcomingEvents' in (body.get('data') or {}):
                captured.append(body)
        except Exception:
            pass
    def run(chromium):
        instance = chromium.launch(headless=True)
        try:
            page = instance.new_page(viewport={'width': 414, 'height': 900}, is_mobile=True)
            page.on('response', response_seen)
            page.goto(PAGE, wait_until='load', timeout=60000)
            page.wait_for_timeout(10000)
        finally:
            instance.close()
    try:
        if browser is None:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as playwright:
                run(playwright.chromium)
        else:
            run(browser)
        # Hydrogen／Sol 12-14：可能收到幾個回應（有啲 nodes=None、有啲只得部分場次）——
        # 合併所有回應嘅節點、按 id 去重；一場有效都冇先 raise（唔好靜靜當今日冇場）。
        nodes, seen_ids = [], set()
        for body in captured:
            batch = (((body.get('data') or {}).get('upcomingEvents') or {}).get('events') or {}).get('nodes')
            for node in batch if isinstance(batch, list) else []:
                key = node.get('id') if isinstance(node, dict) else None
                if key is not None and key in seen_ids:
                    continue
                if key is not None:
                    seen_ids.add(key)
                nodes.append(node)
        events = []
        skipped = 0
        for node in nodes:
            if (not isinstance(node, dict) or not isinstance(node.get('teams'), list)
                    or not all(node.get(key) for key in ('id', 'name', 'advertisedStart'))
                    or not isinstance(node['id'], str)):
                skipped += 1
                continue
            teams = {t['locale']: _team_abbr(t['name']) for t in node['teams']
                     if isinstance(t, dict) and t.get('locale') in ('HOME', 'AWAY') and t.get('name')}
            if not teams.get('HOME') or not teams.get('AWAY'):
                skipped += 1
                continue
            events.append({'event_id': node['id'].removeprefix('SportingEvent:'),
                           'name': node['name'], 'advertised_start': node['advertisedStart'],
                           'home_team': teams['HOME'], 'away_team': teams['AWAY']})
        if skipped:
            print(f'Ladbrokes event discovery skipped {skipped} invalid node(s)', file=sys.stderr)
        if not events:
            raise ValueError(f'no valid Ladbrokes events (responses={len(captured)}, skipped={skipped})')
        return events
    except Exception as exc:
        raise LadbrokesUnavailable(f'Ladbrokes event discovery unavailable: {exc}') from exc


def fetch_event_card(event_id, get=_get):
    return get(BASE + 'event-card?' + urlencode({'id': event_id}), timeout=20)


def _decimal(value):
    try:
        odds = value['odds']
        price = round(1 + odds['numerator'] / odds['denominator'], 3)
        return price if price > 1 else None
    except (KeyError, TypeError, ZeroDivisionError):
        return None


def parse_event_card(card):
    milestones, two_way = {}, {}
    prices = {}
    for key, value in card.get('prices', {}).items():
        price = _decimal(value)
        if price is not None:
            prices.setdefault(key.split(':')[0], price)
    entrants = {}
    for entrant in card.get('entrants', {}).values():
        entrants.setdefault(entrant.get('market_id'), []).append(entrant)
    for market in card.get('markets', {}).values():
        name = market.get('name', '')
        match = re.fullmatch(r'(To Score|To Have|To Make) (\d+)\+ (Points|Rebounds|Assists|Three Point FG)', name)
        ou = re.fullmatch(r'Player (Points|Rebounds|Assists|Threes) O/U - (.+)', name)
        if not (match or ou):
            continue
        for entrant in entrants.get(market['id'], []):
            price = prices.get(str(entrant['id']))
            if price is None:
                continue
            value = {'price': price, 'market_id': market['id'], 'entrant_id': entrant['id']}
            if match:
                player = re.sub(r' \([^()]*\)$', '', entrant['name'])
                milestones.setdefault(STATS[match[3]], {}).setdefault(player, {})[match[2]] = value
            elif entrant['name'].lower() in ('over', 'under'):
                player = two_way.setdefault(STATS[ou[1]], {}).setdefault(ou[2], {'line': market.get('handicap')})
                player[entrant['name'].lower()] = value
    return {'milestones': milestones, 'two_way': two_way}


def _instant(value):
    parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        raise ValueError('event time has no timezone')
    return parsed


def match_event(odds, events):
    """Reject ambiguous matches instead of guessing."""
    try:
        start = _instant(odds['event_start_time'])
        matches = [event for event in events
                   if event['away_team'] == _team_abbr(odds['away_team'])
                   and event['home_team'] == _team_abbr(odds['home_team'])
                   and abs((_instant(event['advertised_start']) - start).total_seconds()) <= 10800]
        return matches[0] if len(matches) == 1 else None
    except (ValueError, KeyError, TypeError):
        return None


def _write_once(path, data):
    """Publish complete JSON atomically without overwriting an existing record."""
    path = Path(path)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix='.ladbrokes-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
        try:
            os.link(temp, path)
            return True
        except FileExistsError:
            return False
    finally:
        os.unlink(temp)


def capture(folder, target_date, tags, *, odds_folder=None, get=_get, browser=None, sleep=time.sleep):
    folder = Path(folder)
    pending = [tag for tag in tags if not (folder / f'Ladbrokes_Odds_{tag}.json').exists()]
    result = {'written': [], 'unmatched': [], 'existing': sorted(set(tags) - set(pending)), 'errors': {}}
    if not pending:
        return result
    events = discover_events(browser)
    calls = 0
    for tag in pending:
        try:
            odds = json.loads((Path(odds_folder or folder) / f'Sportsbet_Odds_{tag}.json').read_text())
            event = match_event(odds, events)
        except (OSError, ValueError):
            event = None
        if event is None:
            result['unmatched'].append(tag)
            continue
        if calls:
            sleep(1)
        try:
            card = fetch_event_card(event['event_id'], get=get)
            parsed = parse_event_card(card)
        except Exception as exc:
            result['errors'][tag] = f'{type(exc).__name__}: {exc}'
            calls += 1
            continue
        calls += 1
        payload = {'source': 'ladbrokes_event_card', 'schema_version': 1,
                   'captured_at': datetime.now(timezone.utc).isoformat(), 'target_date': target_date,
                   'tag': tag, 'ladbrokes_event_id': event['event_id'], 'event_name': event['name'],
                   'advertised_start': event['advertised_start'], 'away_team': event['away_team'],
                   'home_team': event['home_team'], **parsed}
        if _write_once(folder / f'Ladbrokes_Odds_{tag}.json', payload):
            result['written'].append(tag)
        else:
            result['existing'].append(tag)
    return result


def quote_sgm(event_id, combos, *, get=_get):
    if not combos:
        return []
    selections = [{'event_id': event_id, 'selections': combo} for combo in combos]
    query = urlencode({'event_selections': json.dumps(selections, separators=(',', ':'))})
    data = get(BASE + 'sport-v2/BatchGetSGMPrices?' + query, timeout=20)
    prices = data.get('prices') or []
    return [_decimal(prices[i]) if i < len(prices) and prices[i].get('event_id') == event_id else None
            for i in range(len(combos))]


def paper_arm(folder, target_date, snapshot, *, quote=quote_sgm, build=None, select=None):
    """Create write-once paper records from a production snapshot."""
    from nba_identity import cross_book_key
    from nba_engine.legs import MARKET, build_legs
    from nba_engine.banker import select_c
    from nba_engine.books import ODDS_KEY, bettable, reprice   # 同 Sportsbet 穩膽同一套（Kelvin 2026-12-03）

    folder, snapshot = Path(folder), Path(snapshot)
    manifest = json.loads((snapshot / 'manifest.json').read_text())
    if manifest.get('snapshot_role') != 'production':
        raise ValueError('Ladbrokes paper arm requires production snapshot')
    build, select = build or build_legs, select or select_c
    reverse_market = {v: k for k, v in MARKET.items()}
    results = {'written': [], 'existing': [], 'skipped': {}}
    for source in sorted(snapshot.glob('Sportsbet_Odds_*.json')):
        tag = source.stem.removeprefix('Sportsbet_Odds_')
        output = folder / f'Ladbrokes_SGM_{tag}.json'
        if output.exists():
            results['existing'].append(tag)
            continue
        try:
            odds = json.loads(source.read_text())
            package = json.loads((snapshot / f'nba_game_data_{tag}.json').read_text())
            side = json.loads((snapshot / f'Game_{tag}_Full_Analysis.md.market_legs.json').read_text())
            lb = json.loads((folder / f'Ladbrokes_Odds_{tag}.json').read_text())
            legs, _ = build(odds, package)
            expected = sorted((l.player, MARKET[l.stat], l.line, None if l.p_final is None else round(l.p_final, 4)) for l in legs)
            actual = sorted((l['player'], l['market'], l['line'], l.get('p_final')) for l in side['legs'])
            if expected != actual:
                results['skipped'][tag] = 'snapshot_leg_mismatch'
                continue
            lookup = {}
            for stat, players in lb.get('milestones', {}).items():
                for player, lines in players.items():
                    for line, value in lines.items():
                        key = (cross_book_key(player), stat, int(line))
                        if key in lookup:
                            lookup[key] = None  # ambiguous names are not joined
                        else:
                            lookup[key] = value
            def key(player, stat, line):
                return cross_book_key(player), ODDS_KEY[stat], int(line)
            matching = {key(l.player, l.stat, l.line): lookup.get(key(l.player, l.stat, l.line)) for l in legs}
            lb_legs = reprice(legs, lambda l: (matching[key(l.player, l.stat, l.line)] or {}).get('price'))
            selected, _ = select(lb_legs, (package.get('meta') or {}).get('season_phase'))
            sb_combo = next((c for c in side.get('combos', []) if str(c.get('combo_id')) == '1'), None)
            sb_legs = (sb_combo or {}).get('legs') or []
            sb_values = [lookup.get(key(l['player'], reverse_market[l['market']], l['line'])) for l in sb_legs]
            combos, labels = [], []
            def selections(values):
                return [{'market_id': x['market_id'], 'entrant_id': x['entrant_id']} for x in values]
            if selected:
                combos.append(selections([matching[key(l.player, l.stat, l.line)] for l in selected])); labels.append('lb')
            if sb_legs and all(sb_values):
                combos.append(selections(sb_values)); labels.append('sb')
            # 一個組合一次 GET：唔靠回傳次序配價（Sol 2026-12-03）
            quoted = {}
            for label, combo in zip(labels, combos):
                try:
                    quoted[label] = (quote(lb['ladbrokes_event_id'], [combo]) or [None])[0]
                except Exception:
                    quoted[label] = None
            price = quoted.get('lb')
            if selected and price is None:
                # 暫時報價失敗唔寫檔：唔好永久鎖成 NO_BET；同一晚再行 production 會再試
                results['skipped'][tag] = 'quote_failed_retry_later'
                continue
            reason = 'no_c_combo' if not selected else None if bettable(price) else 'quote_under_2'
            sb_prices = {key(l.player, l.stat, l.line): l.price for l in legs}
            rows = [{'player': l.player, 'team': l.team, 'market': MARKET[l.stat], 'line': l.line,
                     'side': 'over', 'lb_price': l.price, 'sb_price': sb_prices[key(l.player, l.stat, l.line)],
                     'p_final': l.p_final} for l in selected]
            payload = {'rule': 'banker-c-ms2-ladbrokes-v1', 'schema_version': 1, 'target_date': target_date,
                       'tag': tag, 'snapshot_id': snapshot.name, 'captured_at': datetime.now(timezone.utc).isoformat(),
                       'ladbrokes_event_id': lb['ladbrokes_event_id'], 'event_start_time': odds.get('event_start_time'),
                       'decision': 'NO_BET' if reason else 'BET', 'no_bet_reason': reason, 'odds': price, 'legs': rows,
                       'sb_combo': {'legs': sb_legs, 'sb_sgm_odds': (sb_combo or {}).get('sportsbet_sgm_price'),
                                    'lb_sgm_odds': quoted.get('sb')},
                       'legs_considered': len(legs), 'lb_coverage': {'matched': len(lb_legs), 'total': len(legs)}}
            (results['written'] if _write_once(output, payload) else results['existing']).append(tag)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            results['skipped'][tag] = f'{type(exc).__name__}: {exc}'
    return results


def main(argv=None):
    import argparse
    import shutil
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--folder', required=True)
    parser.add_argument('--date', required=True)
    parser.add_argument('--snapshot', required=True)
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--no-deploy', action='store_true', help='由 pregame 主 deploy 一次過出（Bet Return 鏈）')
    args = parser.parse_args(argv)
    install_runtime_limit()   # 背景子程序自己限時；playwright 嘅 with 會關瀏覽器，關唔到就硬殺
    snapshot = Path(args.snapshot)
    if json.loads((snapshot / 'manifest.json').read_text()).get('snapshot_role') != 'production':
        raise ValueError('production snapshot required')
    tags = [p.stem.removeprefix('Sportsbet_Odds_') for p in snapshot.glob('Sportsbet_Odds_*.json')]
    def run(folder):
        capture_result = capture(folder, args.date, tags, odds_folder=snapshot)
        arm_result = paper_arm(folder, args.date, snapshot)
        print(json.dumps({'capture': capture_result, 'paper_arm': arm_result}, indent=2))
        return bool(arm_result.get('written'))
        if args.dry_run:
            for path in sorted(Path(folder).glob('Ladbrokes_*.json')):
                if not (Path(args.folder) / path.name).exists():
                    print(f'would write {Path(args.folder) / path.name}: {path.read_text()}')
    if args.dry_run:
        with tempfile.TemporaryDirectory() as tmp:
            for p in Path(args.folder).glob('Ladbrokes_*.json'):
                shutil.copy2(p, tmp)
            run(Path(tmp))
    else:
        written = run(Path(args.folder))
        if written and not args.no_deploy:
            signal.alarm(0)   # deploy 有自己嘅 lock 同限時；唔好喺中途被截
            print(json.dumps({'dashboard': _deploy_dashboard(Path(args.folder))}))
    return 0


def _deploy_dashboard(folder):
    """寫咗新 Ladbrokes 注單就 deploy 一次 dashboard（背景子程序通常喺主 pregame deploy 之後先完成）。

    同一個 cloudflare_deploy_hook／publish lock，所以唔會同主 deploy 撞；失敗只記 log。"""
    if os.environ.get('WC_DISABLE_POST_SUCCESS_DEPLOY', '').strip().lower() in {'1', 'true', 'yes', 'on'}:
        return 'disabled'
    try:
        root = Path(__file__).resolve().parents[4]
        sys.path.insert(0, str(root / '.agents' / 'skills' / 'shared_racing' / 'post_success_hooks' / 'scripts'))
        from cloudflare_deploy_hook import run_post_success_cloudflare_deploy
        ok = run_post_success_cloudflare_deploy(source='NBA Ladbrokes SGM paper slips', target_dir=folder, allow_failure=True)
        return 'ok' if ok else 'failed'
    except Exception as exc:  # noqa: BLE001 — dashboard 失敗唔影響已寫好嘅紀錄
        return f'failed: {type(exc).__name__}: {exc}'


if __name__ == '__main__':
    raise SystemExit(main())
