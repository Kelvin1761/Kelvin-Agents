import json
import pytest
import sys
from pathlib import Path

NBA = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(NBA))
sys.path.insert(0, str(NBA / 'nba_daily_auto'))

from nba_identity import cross_book_key, player_name_key
from nba_ladbrokes import _write_once, match_event, parse_event_card, quote_sgm


def test_parser():
    card = {'markets': {'m': {'id': 'm', 'name': 'To Score 20+ Points'},
                        'o': {'id': 'o', 'name': 'Player Points O/U - Alex Sarr', 'handicap': 19.5}},
            'entrants': {'a': {'id': 'a', 'market_id': 'm', 'name': 'Alexandre Sarr (Washington Wizards)'},
                         'b': {'id': 'b', 'market_id': 'o', 'name': 'Over'}},
            'prices': {'a:1:': {'odds': {'numerator': 3, 'denominator': 2}},
                       'b:1:': {'odds': {'numerator': 10, 'denominator': 11}}}}
    result = parse_event_card(card)
    assert result['milestones']['points']['Alexandre Sarr']['20']['price'] == 2.5
    assert result['two_way']['points']['Alex Sarr']['line'] == 19.5
    assert result['two_way']['points']['Alex Sarr']['over']['price'] == 1.909
    assert cross_book_key('Alexandre Sarr') == cross_book_key('Alex Sarr')
    assert player_name_key('Alexandre Sarr') == 'alexandre sarr'


def test_match_and_write_once(tmp_path):
    odds = {'away_team': 'Washington Wizards', 'home_team': 'Miami Heat', 'event_start_time': '2026-12-04T01:00:00Z'}
    event = {'away_team': 'WAS', 'home_team': 'MIA', 'advertised_start': '2026-12-04T03:59:00Z'}
    assert match_event(odds, [event]) == event
    assert match_event(odds, [event, event]) is None
    path = tmp_path / 'record.json'
    assert _write_once(path, {'first': True})
    assert not _write_once(path, {'first': False})
    assert json.loads(path.read_text()) == {'first': True}


def test_discovered_clippers_event_matches_sportsbet_with_guards():
    from nba_ladbrokes import discover_events

    node = {'id': 'SportingEvent:123', 'name': 'Miami Heat vs LA Clippers',
            'advertisedStart': '2026-12-19T01:00:00Z',
            'teams': [{'locale': 'HOME', 'name': 'Miami Heat'},
                      {'locale': 'AWAY', 'name': 'LA Clippers'}]}
    body = {'data': {'upcomingEvents': {'events': {'nodes': [node]}}}}

    class Page:
        def on(self, event, callback):
            self.callback = callback
        def goto(self, *args, **kwargs):
            self.callback(type('Response', (), {
                'url': '?operationName=SportingCompetitionScreen',
                'json': lambda self: body,
            })())
        def wait_for_timeout(self, timeout):
            pass
    class Instance:
        def new_page(self, **kwargs):
            return Page()
        def close(self):
            pass
    class Browser:
        def launch(self, **kwargs):
            return Instance()

    events = discover_events(Browser())
    odds = {'away_team': 'LAC', 'home_team': 'MIA',
            'event_start_time': '2026-12-19T00:10:00Z'}
    assert events[0]['away_team'] == 'LAC'
    assert match_event(odds, events) == events[0]
    assert match_event({**odds, 'away_team': 'MIA', 'home_team': 'LAC'}, events) is None
    assert match_event({**odds, 'event_start_time': '2026-12-18T21:59:59Z'}, events) is None
    assert match_event(odds, events + events) is None


def test_quote_batch():
    def get(url, timeout):
        assert timeout == 20 and 'event_selections=' in url
        return {'prices': [{'event_id': 'e', 'odds': {'numerator': 73, 'denominator': 50}}]}
    assert quote_sgm('e', [[{'market_id': 'm', 'entrant_id': 'a'}], []], get=get) == [2.46, None]


def test_paper_arm_selection_and_write_once(tmp_path):
    from dataclasses import dataclass
    from nba_ladbrokes import paper_arm

    @dataclass
    class Leg:
        player: str
        team: str
        stat: str
        line: float
        price: float
        p_final: float

    snapshot = tmp_path / 'snapshot'
    snapshot.mkdir()
    def write(path, value):
        path.write_text(json.dumps(value))
    write(snapshot / 'manifest.json', {'snapshot_role': 'production'})
    write(snapshot / 'Sportsbet_Odds_WAS_MIA.json', {'event_start_time': '2026-12-04T01:00:00Z'})
    write(snapshot / 'nba_game_data_WAS_MIA.json', {'meta': {'season_phase': 'REGULAR'}})
    rows = [Leg('Alex Sarr', 'WAS', 'PTS', 20, 1.5, .8), Leg('Other', 'MIA', 'REB', 5, 1.4, .7)]
    sidelegs = [{'player': l.player, 'market': {'PTS': 'pts', 'REB': 'reb'}[l.stat], 'line': l.line, 'p_final': l.p_final} for l in rows]
    write(snapshot / 'Game_WAS_MIA_Full_Analysis.md.market_legs.json', {'legs': sidelegs, 'combos': [{'combo_id': '1', 'legs': sidelegs, 'sportsbet_sgm_price': 2.1}]})
    write(tmp_path / 'Ladbrokes_Odds_WAS_MIA.json', {'ladbrokes_event_id': 'event', 'milestones': {'points': {'Alexandre Sarr': {'20': {'price': 1.7, 'market_id': 'm1', 'entrant_id': 'e1'}}}, 'rebounds': {'Other': {'5': {'price': 1.6, 'market_id': 'm2', 'entrant_id': 'e2'}}}}})
    def select(legs, phase):
        assert phase == 'REGULAR' and [l.price for l in legs] == [1.7, 1.6]
        return legs, 'c'
    prices = iter([2.4, 2.3])
    def quote(event, combos):   # 一個組合一次報價（唔靠回傳次序）
        assert event == 'event' and len(combos) == 1
        return [next(prices)]
    run = lambda: paper_arm(tmp_path, '2026-12-04', snapshot, build=lambda *_: (rows, {}), select=select, quote=quote)
    assert run()['written'] == ['WAS_MIA']
    record = json.loads((tmp_path / 'Ladbrokes_SGM_WAS_MIA.json').read_text())
    assert record['decision'] == 'BET' and record['odds'] == 2.4
    assert record['legs'][0]['sb_price'] == 1.5 and record['sb_combo']['lb_sgm_odds'] == 2.3
    assert run()['existing'] == ['WAS_MIA']


def test_paper_arm_alias_leg_carries_identity_and_settles(tmp_path):
    """覆核情境：別名球員入 Ladbrokes BET 單，要帶 roster_name／player_id，結算先對得上。"""
    import hashlib
    from dataclasses import dataclass
    from datetime import datetime, timezone
    from nba_ladbrokes import paper_arm
    from nba_engine.slips.settlement import settle

    @dataclass
    class Leg:
        player: str
        team: str
        stat: str
        line: float
        price: float
        p_final: float
        roster_name: object = None
        player_id: object = None

    snapshot = tmp_path / 'snapshot'
    snapshot.mkdir()
    def write(path, value):
        path.write_text(json.dumps(value))
    write(snapshot / 'manifest.json', {'snapshot_role': 'production'})
    write(snapshot / 'Sportsbet_Odds_BKN_HOU.json', {'event_start_time': '2026-12-04T01:00:00Z'})
    write(snapshot / 'nba_game_data_BKN_HOU.json', {'meta': {'season_phase': 'REGULAR'}})
    rows = [Leg('Cam Johnson', 'BKN', 'PTS', 15, 1.5, .8, 'Cameron Johnson', '3138196'),
            Leg('Jabari Smith', 'HOU', 'REB', 5, 1.4, .7, 'Jabari Smith Jr.', '4432639')]
    sidelegs = [{'player': l.player, 'market': {'PTS': 'pts', 'REB': 'reb'}[l.stat], 'line': l.line, 'p_final': l.p_final} for l in rows]
    write(snapshot / 'Game_BKN_HOU_Full_Analysis.md.market_legs.json', {'legs': sidelegs, 'combos': []})
    write(tmp_path / 'Ladbrokes_Odds_BKN_HOU.json', {'ladbrokes_event_id': 'event', 'milestones': {
        'points': {'Cam Johnson': {'15': {'price': 1.7, 'market_id': 'm1', 'entrant_id': 'e1'}}},
        'rebounds': {'Jabari Smith': {'5': {'price': 1.6, 'market_id': 'm2', 'entrant_id': 'e2'}}}}})
    result = paper_arm(tmp_path, '2026-12-04', snapshot, build=lambda *_: (rows, {}),
                       select=lambda legs, phase: (legs, 'c'), quote=lambda event, combos: [2.4])
    assert result['written'] == ['BKN_HOU']
    record = json.loads((tmp_path / 'Ladbrokes_SGM_BKN_HOU.json').read_text())
    assert [(l['roster_name'], l['player_id']) for l in record['legs']] == [
        ('Cameron Johnson', '3138196'), ('Jabari Smith Jr.', '4432639')]

    brief = {'_version': 'RESULTS_BRIEF_V1', 'date': '2026-12-03', 'games': [{
        'away': {'team': 'BKN'}, 'home': {'team': 'HOU'}, 'status': 'Final', 'players': [
            {'name': 'Cameron Johnson', 'team': 'BKN', 'minutes': '31', 'pts': 18},
            {'name': 'Jabari Smith Jr.', 'team': 'HOU', 'minutes': '30', 'reb': 7}]}]}
    raw = json.dumps(brief).encode()
    evidence = {'results_bytes': raw, 'results_sha256': hashlib.sha256(raw).hexdigest(),
                'observed_at': '2026-12-04T12:00:00Z'}
    decision = {'day': '2026-12-04', 'slip_id': 'lb', 'kind': 'sgm',
                'source': {'game_tag': 'BKN_HOU', 'odds': record['odds'], 'legs': record['legs']}}
    out = settle(decision, evidence, datetime(2026, 12, 5, tzinfo=timezone.utc))['source']
    assert out['state'] == 'won' and [l['actual'] for l in out['legs']] == [18, 7]


def test_scheduler_ladbrokes_failure_is_isolated(tmp_path, monkeypatch):
    import nba_daily_schedule as schedule
    monkeypatch.delenv('WC_NBA_LADBROKES_DISABLED', raising=False)   # 呢度測真 launch 路徑（Popen 已 mock）
    class Log:
        def __init__(self):
            self.calls = []
        def step(self, *args, **kwargs):
            self.calls.append((args, kwargs))
    log = Log()
    monkeypatch.setattr(schedule, 'snapshot_manifest', lambda _: {'snapshot_role': 'production'})
    def fail(*args, **kwargs):
        raise OSError('unavailable')
    monkeypatch.setattr(schedule.subprocess, 'Popen', fail)
    schedule._ladbrokes_step('2026-12-04', tmp_path, tmp_path, log)
    assert log.calls[0][0] == ('ladbrokes', 'failed')


def test_paper_arm_quote_failure_writes_nothing(tmp_path):
    from dataclasses import dataclass
    from nba_ladbrokes import paper_arm

    @dataclass
    class Leg:
        player: str
        team: str
        stat: str
        line: float
        price: float
        p_final: float

    snapshot = tmp_path / 'snapshot'
    snapshot.mkdir()
    write = lambda path, value: path.write_text(json.dumps(value))
    write(snapshot / 'manifest.json', {'snapshot_role': 'production'})
    write(snapshot / 'Sportsbet_Odds_WAS_MIA.json', {'event_start_time': '2026-12-04T01:00:00Z'})
    write(snapshot / 'nba_game_data_WAS_MIA.json', {'meta': {}})
    rows = [Leg('A', 'WAS', 'PTS', 20, 1.5, .8)]
    side = [{'player': 'A', 'market': 'pts', 'line': 20, 'p_final': .8}]
    write(snapshot / 'Game_WAS_MIA_Full_Analysis.md.market_legs.json', {'legs': side, 'combos': []})
    write(tmp_path / 'Ladbrokes_Odds_WAS_MIA.json', {'ladbrokes_event_id': 'e', 'milestones': {'points': {'A': {'20': {'price': 1.7, 'market_id': 'm', 'entrant_id': 'x'}}}}})
    def quote(event, combos):
        raise OSError('temporary')
    result = paper_arm(tmp_path, '2026-12-04', snapshot, build=lambda *_: (rows, {}), select=lambda legs, phase: (legs, 'c'), quote=quote)
    assert result['skipped'] == {'WAS_MIA': 'quote_failed_retry_later'}
    assert not (tmp_path / 'Ladbrokes_SGM_WAS_MIA.json').exists()


def test_scheduler_ladbrokes_runs_detached(tmp_path, monkeypatch):
    import nba_daily_schedule as schedule
    monkeypatch.delenv('WC_NBA_LADBROKES_DISABLED', raising=False)   # 呢度測真 launch 路徑（Popen 已 mock）
    calls = []
    class Log:
        def step(self, *args, **kwargs):
            calls.append((args, kwargs))
    class Proc:
        pid = 4242
    seen = {}
    def popen(cmd, **kwargs):
        seen.update(kwargs)
        return Proc()
    monkeypatch.setattr(schedule, 'snapshot_manifest', lambda _: {'snapshot_role': 'production'})
    monkeypatch.setattr(schedule.subprocess, 'Popen', popen)
    schedule._ladbrokes_step('2026-12-04', tmp_path, tmp_path, Log())
    assert calls[0][0] == ('ladbrokes', 'started') and seen['start_new_session'] is True
    assert (tmp_path / 'Ladbrokes_Capture.log').exists()


def test_main_deploys_dashboard_only_when_new_slips_written(tmp_path, monkeypatch):
    import nba_ladbrokes as mod
    snap = tmp_path / 'snap'
    snap.mkdir()
    (snap / 'manifest.json').write_text(json.dumps({'snapshot_role': 'production'}))
    deploys = []
    monkeypatch.setattr(mod, 'capture', lambda *a, **k: {})
    monkeypatch.setattr(mod, '_deploy_dashboard', lambda folder: deploys.append(folder) or 'ok')
    args = ['--folder', str(tmp_path), '--date', '2026-12-04', '--snapshot', str(snap)]
    monkeypatch.setattr(mod, 'paper_arm', lambda *a, **k: {'written': [], 'existing': ['A_B'], 'skipped': {}})
    assert mod.main(args) == 0 and deploys == []
    monkeypatch.setattr(mod, 'paper_arm', lambda *a, **k: {'written': ['A_B'], 'existing': [], 'skipped': {}})
    assert mod.main(args) == 0 and deploys == [tmp_path]
    import signal
    signal.alarm(0)


def test_deploy_dashboard_respects_disable(monkeypatch, tmp_path):
    import nba_ladbrokes as mod
    monkeypatch.setenv('WC_DISABLE_POST_SUCCESS_DEPLOY', '1')
    assert mod._deploy_dashboard(tmp_path) == 'disabled'


def test_capture_isolates_event_card_failures(tmp_path, monkeypatch):
    import json
    from nba_daily_auto import nba_ladbrokes as lb
    for tag in ('A_B', 'C_D'):
        (tmp_path / f'Sportsbet_Odds_{tag}.json').write_text(json.dumps({'tag': tag}))
    monkeypatch.setattr(lb, 'discover_events', lambda browser: [])
    monkeypatch.setattr(lb, 'match_event', lambda odds, events: {'event_id': odds['tag'], 'name': 'x', 'advertised_start': 'x', 'away_team': 'x', 'home_team': 'y'})
    def fetch(event_id, get):
        if event_id == 'A_B':
            raise TimeoutError('failed')
        return {}
    monkeypatch.setattr(lb, 'fetch_event_card', fetch)
    monkeypatch.setattr(lb, 'parse_event_card', lambda card: {})
    result = lb.capture(tmp_path, '2026-12-07', ['A_B', 'C_D'], sleep=lambda _: None)
    assert 'A_B' in result['errors'] and result['written'] == ['C_D']


def test_capture_isolates_parse_failures(tmp_path, monkeypatch):
    from nba_daily_auto import nba_ladbrokes as lb
    for tag in ('A_B', 'C_D'):
        (tmp_path / f'Sportsbet_Odds_{tag}.json').write_text(json.dumps({'tag': tag}))
    monkeypatch.setattr(lb, 'discover_events', lambda browser: [])
    monkeypatch.setattr(lb, 'match_event', lambda odds, events: {'event_id': odds['tag'], 'name': 'x', 'advertised_start': 'x', 'away_team': 'x', 'home_team': 'y'})
    monkeypatch.setattr(lb, 'fetch_event_card', lambda event_id, get: {'prices': None} if event_id == 'A_B' else {})
    def parse(card):
        if card.get('prices', {}) is None:
            raise AttributeError('invalid prices')
        return {}
    monkeypatch.setattr(lb, 'parse_event_card', parse)
    result = lb.capture(tmp_path, '2026-12-07', ['A_B', 'C_D'], sleep=lambda _: None)
    assert 'A_B' in result['errors'] and result['written'] == ['C_D']


def test_scheduler_ladbrokes_disabled_by_test_guard(tmp_path, monkeypatch):
    import nba_daily_schedule as schedule
    calls = []

    class Log:
        def step(self, *args, **kwargs):
            calls.append((args, kwargs))

    def popen(*a, **k):
        raise AssertionError('測試唔准真係開 Ladbrokes 子程序')
    monkeypatch.setattr(schedule, 'snapshot_manifest', lambda _: {'snapshot_role': 'production'})
    monkeypatch.setattr(schedule.subprocess, 'Popen', popen)
    schedule._ladbrokes_step('2026-12-04', tmp_path, tmp_path, Log())          # conftest 已設 WC_NBA_LADBROKES_DISABLED=1
    assert calls[0][0] == ('ladbrokes', 'skipped')


@pytest.fixture
def process_table_available():
    import subprocess
    try:
        subprocess.run(["ps", "-axo", "pid=,ppid="], check=True,
                       capture_output=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        pytest.skip("process-tree integration requires an accessible ps process table")


def test_runtime_limit_hard_kills_when_exception_is_swallowed(tmp_path, process_table_available):
    """2026-12-09：RuntimeLimit 喺 playwright greenlet 被食咗，空轉 25 個鐘。第二段要硬殺。"""
    import subprocess
    import sys
    import time
    here = Path(__file__).resolve().parents[1]
    pidfile = tmp_path / 'kid.pid'
    code = (
        "import sys, subprocess; sys.path.insert(0, %r); sys.path.insert(0, %r)\n"
        "import nba_ladbrokes as L\n"
        # 模擬 chromium：子孫喺另一個 process group
        "kid = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'], start_new_session=True)\n"
        "open(%r, 'w').write(str(kid.pid))\n"
        "L.install_runtime_limit(1, 1)\n"
        "while True:\n"
        "    try:\n"
        "        sum(range(10000))\n"
        "    except BaseException:\n"
        "        pass\n"
    ) % (str(here), str(here.parent), str(pidfile))
    start = time.monotonic()
    proc = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=30,
                          start_new_session=True)
    assert proc.returncode == 124, proc.stderr
    assert time.monotonic() - start < 20
    import os
    kid = int(pidfile.read_text())
    for _ in range(50):
        try:
            os.kill(kid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    else:
        os.kill(kid, 9)
        raise AssertionError('另一個 process group 嘅子孫冇被殺')


def test_runtime_limit_kills_reparented_browser_after_driver_exits(tmp_path, process_table_available):
    """Sol r2：driver（node）喺寬限期先走、chromium 被重新收養，都要殺。"""
    import os
    import subprocess
    import sys
    import time
    here = Path(__file__).resolve().parents[1]
    pidfile = tmp_path / 'gc.pid'
    driver = ("import subprocess, sys, time\n"
              "gc = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'], start_new_session=True)\n"
              "open(%r, 'w').write(str(gc.pid))\n"
              "time.sleep(1.6)\n") % str(pidfile)
    code = (
        "import sys, subprocess; sys.path.insert(0, %r); sys.path.insert(0, %r)\n"
        "import nba_ladbrokes as L\n"
        "subprocess.Popen([sys.executable, '-c', %r])\n"
        "L.install_runtime_limit(1, 2)\n"
        "while True:\n"
        "    try:\n"
        "        sum(range(10000))\n"
        "    except BaseException:\n"
        "        pass\n"
    ) % (str(here), str(here.parent), driver)
    proc = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=30,
                          start_new_session=True)
    assert proc.returncode == 124, proc.stderr
    gc = int(pidfile.read_text())
    for _ in range(50):
        try:
            os.kill(gc, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    else:
        os.kill(gc, 9)
        raise AssertionError('重新收養嘅 browser 冇被殺')


def test_hard_kill_sends_no_signal_when_process_table_unavailable(monkeypatch):
    """Sol r3：查唔到 ps 就唔用舊 PID 殺人（可能已重用），照 _exit(124)。"""
    import nba_ladbrokes as mod
    handlers, killed, exits = {}, [], []
    monkeypatch.setattr(mod.signal, 'signal', lambda sig, fn: handlers.__setitem__(sig, fn))
    monkeypatch.setattr(mod.signal, 'alarm', lambda n: None)
    tables = iter([{4242: (mod.os.getpid(), 'Tue Dec  9 00:00:00 2026')}])

    def table():
        try:
            return next(tables)
        except StopIteration:
            raise OSError('ps unavailable')
    monkeypatch.setattr(mod, '_process_table', table)
    monkeypatch.setattr(mod.os, 'kill', lambda pid, sig: killed.append(pid))

    class Exit(BaseException):
        pass

    def fake_exit(code):
        exits.append(code)
        raise Exit
    monkeypatch.setattr(mod.os, '_exit', fake_exit)
    mod.install_runtime_limit(1, 1)
    with pytest.raises(mod.RuntimeLimit):
        handlers[mod.signal.SIGALRM](None, None)                    # 軟限時：記低 4242
    with pytest.raises(Exit):
        handlers[mod.signal.SIGALRM](None, None)                    # 硬限時：ps 失敗
    assert killed == [] and exits == [124]


def test_complete_production_snapshot_chains_bet_return_after_ladbrokes(tmp_path, monkeypatch):
    """Kelvin 2026-12-13：Bet Return 要同其他 NBA 注單一齊出 —— Ladbrokes 抓完即刻串行行 Bet Return job。"""
    import subprocess
    import nba_daily_schedule as schedule
    monkeypatch.delenv('WC_NBA_LADBROKES_DISABLED', raising=False)
    class Log:
        def step(self, *args, **kwargs):
            pass
    seen = {}
    class Proc:
        pid = 1
    def popen(cmd, **kwargs):
        seen['cmd'] = cmd
        return Proc()
    monkeypatch.setattr(schedule, 'snapshot_manifest', lambda _: {'snapshot_role': 'production'})
    monkeypatch.setattr(schedule.subprocess, 'Popen', popen)
    folder = tmp_path / 'day folder'          # 有空格：證明唔係砌字串
    folder.mkdir()
    schedule._ladbrokes_step('2026-12-04', folder, folder, Log(), then_bet_return=True)
    cmd = seen['cmd']
    marker = str(schedule._side_slip_marker(folder, folder))
    assert cmd[0] == '/bin/sh' and cmd[3].endswith('run_nba_bet_return.sh') and cmd[4] == '2026-12-04'
    assert cmd[5] == marker and cmd[-1] == '--no-deploy'
    assert any(str(part).endswith('nba_ladbrokes.py') for part in cmd[6:])
    # 用假腳本真係行條鏈：先 Ladbrokes（收到原本參數），之後 Bet Return 收到 --date
    out = tmp_path / 'order.txt'
    fake_lb = tmp_path / 'lb.sh'
    fake_lb.write_text(f'#!/bin/sh\necho "lb $*" >> "{out}"\nexit 3\n')
    fake_br = tmp_path / 'br.sh'
    fake_br.write_text(f'#!/bin/sh\necho "br $*" >> "{out}"\n')
    fake_lb.chmod(0o755)
    fake_br.chmod(0o755)
    real = cmd[:3] + [str(fake_br), cmd[4], cmd[5], str(fake_lb), '--folder', str(folder), '--no-deploy']
    monkeypatch.undo()                        # 還原真 Popen 先行條鏈
    subprocess.run(real, check=True)
    assert out.read_text().splitlines() == [f'lb --folder {folder} --no-deploy',
                                            f'br --date 2026-12-04 --deploy-if-marker {marker}']


def test_wait_side_slips_waits_then_writes_marker(tmp_path):
    import subprocess
    import nba_daily_schedule as schedule
    steps = []
    log = type('L', (), {'step': lambda self, *a, **k: steps.append(a)})()
    snap = tmp_path / 'snap1'
    proc = subprocess.Popen(['/bin/sh', '-c', 'exit 0'])
    schedule._wait_side_slips(proc, tmp_path, snap, log, timeout=10)
    assert steps == [('side_slips', 'ok')] and schedule._side_slip_marker(tmp_path, snap).exists()
    steps.clear()
    slow = subprocess.Popen(['/bin/sh', '-c', 'sleep 5'])
    try:
        schedule._wait_side_slips(slow, tmp_path, tmp_path / 'snap2', log, timeout=0.2)
    finally:
        slow.kill()
    assert steps == [('side_slips', 'late')] and schedule._side_slip_marker(tmp_path, tmp_path / 'snap2').exists()


def test_ladbrokes_main_no_deploy_skips_dashboard(tmp_path, monkeypatch):
    import nba_ladbrokes as mod
    snap = tmp_path / 'snap'
    snap.mkdir()
    (snap / 'manifest.json').write_text(json.dumps({'snapshot_role': 'production'}))
    deploys = []
    monkeypatch.setattr(mod, 'install_runtime_limit', lambda: None)
    monkeypatch.setattr(mod, 'capture', lambda *a, **k: {})
    monkeypatch.setattr(mod, 'paper_arm', lambda *a, **k: {'written': ['X_Y']})
    monkeypatch.setattr(mod, '_deploy_dashboard', lambda folder: deploys.append(folder) or 'ok')
    mod.main(['--folder', str(tmp_path), '--date', '2026-12-04', '--snapshot', str(snap), '--no-deploy'])
    assert deploys == []


def test_ladbrokes_main_dry_run_previews_without_writing(tmp_path, monkeypatch, capsys):
    """乾跑要印出「would write」預覽，而且唔寫入真 folder、唔 deploy（審計 hnbatrack #8）。"""
    import nba_ladbrokes as mod
    snap, out = tmp_path / 'snap', tmp_path / 'out'
    snap.mkdir()
    out.mkdir()
    (snap / 'manifest.json').write_text(json.dumps({'snapshot_role': 'production'}))
    deploys = []

    def fake_arm(folder, *a, **k):
        (Path(folder) / 'Ladbrokes_SGM_X_Y.json').write_text('{"decision": "BET"}\n')
        return {'written': ['X_Y']}

    monkeypatch.setattr(mod, 'install_runtime_limit', lambda: None)
    monkeypatch.setattr(mod, 'capture', lambda *a, **k: {})
    monkeypatch.setattr(mod, 'paper_arm', fake_arm)
    monkeypatch.setattr(mod, '_deploy_dashboard', lambda folder: deploys.append(folder) or 'ok')
    assert mod.main(['--folder', str(out), '--date', '2026-12-04', '--snapshot', str(snap), '--dry-run']) == 0
    printed = capsys.readouterr().out
    assert f'would write {out / "Ladbrokes_SGM_X_Y.json"}' in printed
    assert not (out / 'Ladbrokes_SGM_X_Y.json').exists() and deploys == []


def test_default_ladbrokes_step_does_not_chain_bet_return(tmp_path, monkeypatch):
    import nba_daily_schedule as schedule
    monkeypatch.delenv('WC_NBA_LADBROKES_DISABLED', raising=False)
    seen = {}
    class Proc:
        pid = 1
    monkeypatch.setattr(schedule, 'snapshot_manifest', lambda _: {'snapshot_role': 'production'})
    monkeypatch.setattr(schedule.subprocess, 'Popen', lambda cmd, **k: seen.update(cmd=cmd) or Proc())
    schedule._ladbrokes_step('2026-12-04', tmp_path, tmp_path, type('L', (), {'step': lambda *a, **k: None})())
    assert seen['cmd'][0] != '/bin/sh'


def test_discover_events_skips_invalid_nodes_and_handles_null(capsys):
    import nba_ladbrokes as mod

    def discover(nodes):
        body = {'data': {'upcomingEvents': {'events': {'nodes': nodes}}}}
        class Page:
            def on(self, _event, callback):
                self.callback = callback
            def goto(self, *args, **kwargs):
                self.callback(type('Response', (), {
                    'url': '?operationName=SportingCompetitionScreen',
                    'json': lambda self: body,
                })())
            def wait_for_timeout(self, _timeout):
                pass
        class Instance:
            def new_page(self, **kwargs):
                return Page()
            def close(self):
                pass
        class Browser:
            def launch(self, **kwargs):
                return Instance()
        return mod.discover_events(Browser())

    def event(event_id):
        return {'id': event_id, 'name': 'game', 'advertisedStart': '2026-12-14',
                'teams': [{'locale': 'HOME', 'name': 'BOS'}, {'locale': 'AWAY', 'name': 'MIA'}]}

    invalid = [dict(event('bad'), teams=None), dict(event('missing'), name=None),
               dict(event('one'), teams=[{'locale': 'HOME', 'name': 'BOS'}])]
    assert len(discover([invalid[0], event('1'), event('2'), *invalid[1:]])) == 2
    assert 'skipped 3' in capsys.readouterr().err
    with pytest.raises(mod.LadbrokesUnavailable):
        discover(None)


def test_wait_side_slips_records_exit_status(tmp_path):
    import nba_daily_schedule as schedule
    steps = []
    class Log:
        def step(self, *args, **kwargs):
            steps.append((args, kwargs))
    class Proc:
        def __init__(self, code):
            self.returncode = code
        def wait(self, timeout):
            return self.returncode
    for code, status in [(1, 'failed'), (0, 'ok')]:
        schedule._wait_side_slips(Proc(code), tmp_path, tmp_path / 'snap', Log())
        assert steps[-1] == (('side_slips', status), {'exit_code': code})


def test_discover_events_uses_first_nonempty_response():
    """Hydrogen 12-14：第一個回應 nodes=None，第二個有效 → 用第二個。"""
    import nba_ladbrokes as mod
    good = {'id': 'SportingEvent:9', 'name': 'g', 'advertisedStart': 't',
            'teams': [{'locale': 'HOME', 'name': 'BOS'}, {'locale': 'AWAY', 'name': 'MIA'}]}
    bodies = [{'data': {'upcomingEvents': {'events': {'nodes': None}}}},
              {'data': {'upcomingEvents': {'events': {'nodes': [good]}}}}]
    class Page:
        def on(self, _e, cb): self.cb = cb
        def goto(self, *a, **k):
            for b in bodies:
                self.cb(type('R', (), {'url': '?operationName=SportingCompetitionScreen', 'json': lambda self, b=b: b})())
        def wait_for_timeout(self, _t): pass
    class Inst:
        def new_page(self, **k): return Page()
        def close(self): pass
    class Br:
        def launch(self, **k): return Inst()
    assert [e['event_id'] for e in mod.discover_events(Br())] == ['9']


def test_discover_events_merges_responses_dedupes_and_raises_when_none_valid():
    """Sol 12-14：第一個非空回應全壞／部分 → 合併後續回應；按 id 去重；零有效先 raise。"""
    import nba_ladbrokes as mod
    def ev(i):
        return {'id': f'SportingEvent:{i}', 'name': 'g', 'advertisedStart': 't',
                'teams': [{'locale': 'HOME', 'name': 'BOS'}, {'locale': 'AWAY', 'name': 'MIA'}]}
    def run(bodies):
        class Page:
            def on(self, _e, cb): self.cb = cb
            def goto(self, *a, **k):
                for b in bodies:
                    self.cb(type('R', (), {'url': '?operationName=SportingCompetitionScreen', 'json': lambda self, b=b: b})())
            def wait_for_timeout(self, _t): pass
        class Inst:
            def new_page(self, **k): return Page()
            def close(self): pass
        class Br:
            def launch(self, **k): return Inst()
        return mod.discover_events(Br())
    wrap = lambda nodes: {'data': {'upcomingEvents': {'events': {'nodes': nodes}}}}
    bad = dict(ev(0), teams=None)
    assert [e['event_id'] for e in run([wrap([bad]), wrap([ev(1), ev(2)])])] == ['1', '2']
    assert [e['event_id'] for e in run([wrap([ev(1)]), wrap([ev(1), ev(2)])])] == ['1', '2']
    assert [e['event_id'] for e in run([wrap([bad]), wrap([ev(0)])])] == ['0']
    assert [e['event_id'] for e in run([wrap([dict(ev(1), id=[])]), wrap([ev(1)])])] == ['1']
    # A bad response body or an unusable partial ID cannot hide valid later data.
    partial = dict(ev(1), teams=[{'locale': 'HOME', 'name': 'BOS'}])
    assert [e['event_id'] for e in run([None, [], 'bad', {'data': ['upcomingEvents']},
                                         {'data': {'upcomingEvents': [1]}},
                                         wrap([partial]), wrap([ev(1)])])] == ['1']
    # Prefix normalisation cannot turn the same event into two separate matches.
    assert [e['event_id'] for e in run([wrap([ev(1), dict(ev(1), id='1')])])] == ['1']
    swapped = dict(ev(2), teams=list(reversed([
        {'locale': 'AWAY', 'name': 'BOS'}, {'locale': 'HOME', 'name': 'MIA'}])))
    for conflict in (dict(ev(2), advertisedStart='later'), swapped):
        assert [e['event_id'] for e in run([wrap([ev(2), ev(1)]), wrap([conflict, ev(2)])])] == ['1']
    with pytest.raises(mod.LadbrokesUnavailable):
        run([wrap([bad]), wrap(None)])


def test_deploy_failure_alerts_and_returns_nonzero(tmp_path, monkeypatch):
    import nba_ladbrokes as module
    import nba_daily_schedule as schedule
    snapshot = tmp_path / 'snapshot'
    snapshot.mkdir()
    (snapshot / 'manifest.json').write_text('{"snapshot_role":"production"}')
    monkeypatch.setattr(module, 'install_runtime_limit', lambda: None)
    monkeypatch.setattr(module, 'capture', lambda *a, **k: {})
    monkeypatch.setattr(module, 'paper_arm', lambda *a, **k: {'written': ['slip']})
    monkeypatch.setattr(module, '_deploy_dashboard', lambda folder: 'failed')
    calls = []
    monkeypatch.setattr(schedule, 'send_message', lambda message, **kw: calls.append((message, kw)))
    assert module.main(['--folder', str(tmp_path), '--date', '2026-12-18', '--snapshot', str(snapshot)]) == 1
    assert calls and calls[0][1]['audience'] == 'primary'


@pytest.mark.parametrize(('ok', 'detail', 'expected'), [(True, 'deployed', 'ok'), (False, 'queued', 'queued'), (False, 'disabled', 'disabled'), (False, 'auth error', 'failed')])
def test_deploy_dashboard_result_states(monkeypatch, tmp_path, ok, detail, expected):
    import nba_ladbrokes as mod
    import cloudflare_deploy_hook as hook
    monkeypatch.delenv('WC_DISABLE_POST_SUCCESS_DEPLOY', raising=False)
    monkeypatch.setattr(hook, 'run_post_success_cloudflare_deploy_result', lambda **kw: hook.DeployResult(ok, detail))
    assert mod._deploy_dashboard(tmp_path) == expected
