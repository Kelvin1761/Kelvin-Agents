#!/usr/bin/env python3
"""Independent Bet Return capture and settlement job; never takes the NBA scheduler lock."""
from __future__ import annotations

import argparse
import fcntl
import os
import signal
import subprocess
from datetime import date, datetime, time, timedelta
from pathlib import Path

import nba_daily_schedule as schedule
from nba_daily_auto import nba_bonus_sgm as bonus, nba_ladbrokes as ladbrokes
from nba_daily_auto.nba_production_context import PRODUCTION_SLOTS

PRODUCTION_RUN_LIMIT_MINUTES = 180      # 分析一步已經容許兩個鐘；行程死咗靠主鎖紀錄即刻認出，呢個只係後備


class CaptureTimeout(BaseException):
    pass


class SnapshotWaiting(Exception):
    """未有完整正式快照，但知道等緊乜而唔係系統壞。照樣唔出注。"""

    def __init__(self, kind, message):
        self.kind = kind
        super().__init__(message)


def _alarm(_signum, _frame):
    raise CaptureTimeout()


def notify_once(key, message, *, audience):
    """Keep H2 dedup state separate from concurrent NBA scheduler writes.

    全程持有獨立鎖：21:00 鏈同 21:50 launchd 可以重疊，錯誤通知又喺主鎖外發，
    唔鎖就會讀舊狀態覆蓋人哋啱寫嘅成功紀錄、之後重發（Astra 2026-12-13）。"""
    path = schedule.STATE_DIR / 'bet_return_notifications.json'
    with (schedule.STATE_DIR / 'bet_return_notifications.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = schedule._read_json(path, {})
        if not isinstance(state, dict):
            state = {}
        if key in state:
            return {'ok': True, 'status': 'duplicate_skipped'}
        result = schedule.send_message(message, audience=audience)
        if isinstance(result, dict) and result.get('ok') and result.get('status') == 'sent':
            state[key] = {'audience': audience, 'status': 'sent'}
            schedule._write_json(path, state)
        return result


def settle_recent(today):
    """Retry settled frozen cards from the last seven calendar days."""
    first = (date.fromisoformat(today) - timedelta(days=6)).isoformat()
    days = sorted({r['target_date'] for r in bonus.records()
                   if r.get('rule') == bonus.RULE and r.get('picks')
                   and first <= r.get('target_date', '') <= today}, reverse=True)
    failures = []
    for day in days:
        message = bonus.postgame_text(day)
        if message:
            try:
                result = notify_once(f'bet-return:{day}:settled', message, audience='content')
                if not isinstance(result, dict) or not result.get('ok'):
                    failures.append(day)
            except Exception:
                failures.append(day)
    if failures:
        raise RuntimeError(f'settlement notification failed: {failures}')


def _production_run(day, first):
    """呢個比賽日最新一次正式班嘅 run log；冇就 None。"""
    midnight = datetime.combine(date.fromisoformat(day), time(), schedule.SYDNEY)
    paths = [p for d in (first.date(), midnight.date()) for p in schedule.LOG_DIR.glob(f'run-{d:%Y%m%d}-*-pregame.json')]
    for path in sorted(paths, reverse=True):
        run = schedule._read_json(path, None)
        if not isinstance(run, dict):
            return {'status': f'{path.name} 讀唔到'}
        if run.get('target_date') != day:
            continue
        role = next((s.get('freshness_role') for s in run.get('steps') or [] if s.get('step') == 'schedule'), None)
        # 未行到賽程嗰步就未寫角色：睇開工時間分返係唔係正式班
        if role == 'production' or (role is None and first <= datetime.fromisoformat(run['started_at']) < midnight):
            return run
    return None


def missing_snapshot(day, starts):
    """未有完整正式快照時點解：等緊嘅回 SnapshotWaiting，其他一律當真故障。"""
    def fault(reason):
        return RuntimeError(f'complete production snapshot unavailable: {reason}')

    now = schedule.now_sydney()
    first, last = (datetime.combine(date.fromisoformat(day) - timedelta(days=1), time.fromisoformat(slot), schedule.SYDNEY)
                   for slot in (PRODUCTION_SLOTS[0], PRODUCTION_SLOTS[-1]))
    holder = schedule.read_holder(schedule.STATE_DIR / 'nba_daily_schedule.lock')      # 要喺讀 run log 之前讀
    run = _production_run(day, first)
    if run is None:
        if now < last:
            return SnapshotWaiting('slot', f'等緊正式班（{first:%H:%M}／{last:%H:%M}）開工')
        return fault(f'正式班（{first:%H:%M}／{last:%H:%M}）冇開過工')
    status = run.get('status')
    if status == 'running':
        began = datetime.fromisoformat(run['started_at'])
        minutes = round((now - began).total_seconds() / 60)
        # 正式班成個 run 揸住主鎖：揸鎖行程死咗，或者之後有另一個 run 攞咗鎖，即係佢已經冇咗。
        gone = holder and (not holder['alive'] or datetime.fromisoformat(holder['since']) > began)
        if not gone and 0 <= minutes <= PRODUCTION_RUN_LIMIT_MINUTES:
            return SnapshotWaiting('running', f'等緊 {began:%H:%M} 開始嘅正式班跑完')
        return fault(f'{began:%H:%M} 開始嘅正式班冇完成紀錄（{minutes} 分鐘），可能中斷咗')
    # 等開盤嘅賽事由正式班自己寫低；同一次 run 有其他場過唔到檢查就唔算等開盤。
    unopened = set(run.get('waiting_games') or [])
    missing = set(unopened)
    for step in run.get('steps') or []:
        if step.get('step') == 'orchestrator' and step.get('status') == 'waiting':
            result = subprocess.CompletedProcess([], step.get('exit_code'), step.get('stdout_tail') or '', '')
            unopened.update(schedule.waiting_game_markets(result) or schedule.waiting_player_games(result))
    errors = [str(e) for e in run.get('errors') or []]
    for error in errors:
        if error.startswith('games_blocked:'):
            missing.update(error.split(':')[1].split(','))
    if missing and missing <= unopened:
        started = sorted(tag for tag in missing if tag in starts and starts[tag] <= now)
        if started:
            return fault(f'{", ".join(started)} 已經開賽，正式班都未抓到盤口')
        tail = '' if now < last else '；今晚正式班已經跑晒，唔會再自動重抓，要出就人手補跑正式班'
        return SnapshotWaiting('markets', f'等緊 Sportsbet 開盤：{", ".join(sorted(missing))}{tail}')
    if missing - unopened:
        return fault(f'{", ".join(sorted(missing - unopened))} 過唔到正式版檢查')
    return fault('；'.join(errors)[:300] or f'正式班狀態 {status}，但搵唔到完整快照')


def run_day(day):
    row = next((r for r in bonus.records()
                if r.get('target_date') == day and r.get('rule') == bonus.RULE), None)
    folder = schedule.live_dir(day)
    if row is not None:
        return publish_frozen(day, row, folder)
    snapshot = schedule.latest_snapshot(folder, role=schedule.FreshnessRole.PRODUCTION, include_partial=True)
    starts, reachable = schedule.load_espn_events(day)
    if not reachable:
        raise RuntimeError('official schedule unavailable')
    if snapshot is None and not starts:
        # 21:00 班冇波打就唔會抓價，冇快照係正常（I226）；但要官方賽程逐場判斷得到，
        # 而且快照資料夾真係空（壞咗、讀唔到都唔算）先當冇賽事。
        if schedule.load_espn_events(day, confirm_empty=True) != ({}, True):
            raise RuntimeError('official schedule unavailable')
        root = schedule.prediction_snapshot_dir(folder)
        moved = os.path.lexists(schedule.snapshot_offload_marker(folder, root.name))   # 已搬去外置碟＝開過
        try:
            os.lstat(root)
        except FileNotFoundError:
            if not moved:
                return 'no_games'
        else:
            if not moved and root.parent == folder and not any(root.iterdir()):
                return 'no_games'
    if snapshot is None and schedule.no_prediction.scope(folder).whole_date:
        return 'no_prediction'      # 已經寫低成日冇預測，正式班永遠唔會補快照
    if snapshot is None or schedule.snapshot_is_partial(snapshot):
        raise missing_snapshot(day, starts)
    tags = [p.stem.removeprefix('Sportsbet_Odds_') for p in snapshot.glob('Sportsbet_Odds_*.json')]
    if not tags:
        raise RuntimeError('snapshot has no odds')
    previous = signal.signal(signal.SIGALRM, _alarm)
    signal.alarm(ladbrokes.MAX_RUNTIME_S)
    try:
        capture = ladbrokes.capture(folder, day, tags, odds_folder=snapshot)
        excluded = set(capture.get('errors', {})) | set(capture.get('unmatched', []))
        result = bonus.select_day(day, snapshot, folder, event_starts=starts,
                                  excluded_tags=excluded, exclude_failed_games=True)
        failures = {'quote_unavailable', 'ladbrokes_unavailable', 'invalid_snapshot', 'missing_official_start'}
        errors = {n: {tag: reason for tag, reason in games.items() if reason in failures}
                  for n, games in result.get('game_reasons', {}).items()}
        failed_tags = set(capture.get('errors', {})) | set(capture.get('unmatched', []))
        failed_tags.update(tag for games in errors.values() for tag in games)
        if not result.get('picks') and set(tags) <= failed_tags:
            raise RuntimeError(f'all games failed: {errors}; capture: {capture}')
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
    row = bonus.freeze(day, result)
    return publish_frozen(day, row, folder)


def publish_frozen(day, row, folder):
    """Retry independent publication steps using the original frozen picks."""
    picks = row.get('picks', [])
    key = 'card' if picks else 'empty'
    failures = []
    try:
        sent = notify_once(f'bet-return:{day}:{key}', bonus.card(day, picks), audience='content')
        if not isinstance(sent, dict) or not sent.get('ok'):
            failures.append('content notification failed')
    except Exception as exc:
        failures.append(f'content notification failed: {exc}')

    if failures:
        raise RuntimeError('; '.join(failures))
    return 'complete'


def deploy_frozen(day, *, mark=True):
    """Deploy outside the H2 lock; serialize retries with a separate lock.

    mark=False：21:00 鏈尾只係補 Ladbrokes（Bet Return 未凍結），唔好標全日 deployed，
    否則 21:50 補抓成功都會跳過部署（Astra 2026-12-13）。"""
    with (schedule.STATE_DIR / 'nba_bet_return_deploy.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('deployment already in progress')
        path = schedule.STATE_DIR / 'bet_return_deployments.json'
        state = schedule._read_json(path, {})
        if not isinstance(state, dict):
            state = {}
        if mark and state.get(day) == 'deployed':
            return
        # 唔好加 SIGALRM timeout：父層逾時退出會放咗共用發布鎖，但 deploy.sh 子程序
        # 仍會上傳，可以蓋過原流程較新嘅 Dashboard（Sol r5）。H2 鎖已經喺部署前放咗。
        try:
            result = schedule._deploy('NBA Bet Return', schedule.live_dir(day))
            if result != 'ok':
                raise RuntimeError(f'deploy returned {result}')
            if mark:
                state[day] = 'deployed'
        except Exception as exc:
            state[day] = {'status': 'failed', 'error': str(exc)}
            schedule._write_json(path, state)
            raise RuntimeError(f'deployment failed: {exc}') from exc
        schedule._write_json(path, state)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--date', help='Sydney game date (default: pregame target)')
    parser.add_argument('--settle', action='store_true', help='only retry settlement summaries')
    parser.add_argument('--deploy-if-marker', help='21:00 鏈用：marker 存在（主 pregame deploy 已開始、包唔到）先自己 deploy')
    args = parser.parse_args()
    now = schedule.now_sydney()
    day = date.fromisoformat(args.date).isoformat() if args.date else schedule.pregame_target(now).isoformat()
    schedule.STATE_DIR.mkdir(parents=True, exist_ok=True)
    log = schedule.RunLog('bet-return', day)
    error = waiting = None
    with (schedule.STATE_DIR / 'nba_bet_return.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            # 另一個 Bet Return run 揸住鎖；21:00 鏈尾照要補 Ladbrokes 嘅 deploy（佢用咗 --no-deploy）。
            if args.deploy_if_marker and Path(args.deploy_if_marker).exists():
                try:
                    deploy_frozen(day, mark=False)
                except Exception as exc:
                    log.finish('failed', error=str(exc))
                    return 1
            return 0
        try:
            settlement_error = None
            try:
                settle_recent(now.date().isoformat())
            except Exception as exc:
                settlement_error = exc
            if not args.settle:
                try:
                    run_day(day)
                except SnapshotWaiting as exc:
                    waiting = exc
            if settlement_error is not None:
                raise settlement_error
        except CaptureTimeout:
            error = '抓價逾時（300 秒）'
        except Exception as exc:
            error = f'{type(exc).__name__}: {exc}'
    # The freeze and notification are protected above. Deployment must never
    # hold that lock, even if the content notification failed.
    frozen = not args.settle and any(r.get('rule') == bonus.RULE and r.get('target_date') == day
                                     for r in bonus.records())
    if args.deploy_if_marker and not Path(args.deploy_if_marker).exists():
        # 主 pregame deploy 未開始 = 佢會包埋 Ladbrokes＋Bet Return，唔使自己 deploy。
        # 唔標 deployed：主 deploy 萬一失敗，21:50 launchd 仲會補一次。
        log.step('deploy', 'deferred_to_pregame')
    elif frozen or args.deploy_if_marker:
        # 鏈尾補 deploy：就算 Bet Return 失敗，Ladbrokes 紙上注單（--no-deploy）都要上 dashboard。
        try:
            deploy_frozen(day, mark=frozen)
        except Exception as exc:
            error = f'{error}; {exc}' if error else str(exc)
    if error:
        log.finish('failed', error=error)
        notify_once(f'bet-return:{day}:error:{error}', f'⚠️ NBA Bet Return 失敗：{error}', audience='primary')
        return 1
    if waiting is not None:
        log.finish('waiting', waiting_for=waiting.kind, reason=str(waiting))
        if waiting.kind == 'markets':      # 另外兩種下一轉自己會有結果，唔洗版
            notify_once(f'bet-return:{day}:waiting:markets',
                        f'⏳ NBA Bet Return｜{day}\n未出注，{waiting}\n唔係系統壞；要齊晒先出。', audience='primary')
        return 0
    log.finish('complete')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
