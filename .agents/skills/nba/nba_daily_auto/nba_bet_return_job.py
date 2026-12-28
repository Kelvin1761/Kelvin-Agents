#!/usr/bin/env python3
"""Independent Bet Return capture and settlement job; never takes the NBA scheduler lock."""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import signal
from datetime import date, timedelta
from pathlib import Path

import nba_daily_schedule as schedule
import racing_telegram  # nba_daily_schedule 已經將 shared_racing/scripts 放入 sys.path
from nba_daily_auto import nba_bonus_sgm as bonus, nba_ladbrokes as ladbrokes
from nba_daily_auto.nba_production_context import PRODUCTION_SLOTS


class CaptureTimeout(BaseException):
    pass


def _alarm(_signum, _frame):
    raise CaptureTimeout()


def _legacy_sent(key):
    """舊版 bet_return_notifications.json 有呢個 key＝當已發（只讀，唔再寫）。"""
    try:
        state = json.loads((schedule.STATE_DIR / 'bet_return_notifications.json').read_text(encoding='utf-8'))
    except FileNotFoundError:
        return False
    if not isinstance(state, dict):
        raise ValueError('invalid legacy notification state')
    return key in state


def notify_once(key, message, *, audience):
    """經共用 racing_telegram.notify_once：佢自己攞每個 key 嘅鎖、讀寫三態狀態。
    回傳 sent／pending／unsent；傳輸用 schedule.send_message（同 NBA 排程同一個出口）。"""
    return racing_telegram.notify_once(
        key, message, audience=audience,
        legacy_sent=False if audience == 'primary' and ':error:' in key else lambda: _legacy_sent(key),
        sender=lambda text, **kw: schedule.send_message(text, **kw))


def _require_sent(status, what):
    """sent 先算完成；unsent 下次會補；pending 唔會自動重發，要人核實（健康檢查有列）。"""
    if status == 'sent':
        return None
    if status == 'pending':
        return f'{what} notification unconfirmed (pending; not resent automatically)'
    return f'{what} notification failed (not sent; will retry)'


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
                if _require_sent(notify_once(f'bet-return:{day}:settled', message, audience='content'), 'settlement'):
                    failures.append(day)
            except Exception:
                failures.append(day)
    if failures:
        raise RuntimeError(f'settlement notification failed: {failures}')


def production_dormant(day):
    """今晚（賽日前一晚 21:00 起）最新一次正式班，係咪已經寫低呢個比賽日冇賽事。"""
    eve = date.fromisoformat(day) - timedelta(days=1)
    first = f"run-{eve:%Y%m%d}-{PRODUCTION_SLOTS[0].replace(':', '')}00"
    for path in sorted(schedule.LOG_DIR.glob('run-*-pregame.json'), reverse=True):
        if path.name < first:
            break
        run = schedule._read_json(path, None)
        if not isinstance(run, dict):
            return False
        if run.get('target_date') != day:
            continue
        steps = run.get('steps')
        if not isinstance(steps, list) or not all(isinstance(s, dict) for s in steps):
            return False
        role = next((s.get('freshness_role') for s in steps if s.get('step') == 'schedule'), None)
        if role in ('warmup', 'final_refresh'):
            continue
        # 未寫到角色（啱開工或者一早死咗）唔估，當未確認
        return (role == 'production' and run.get('status') == 'dormant'
                and any(s.get('step') == 'pregame' and s.get('reason') == 'no_nba_games' and s.get('empty_confirmed') is True for s in steps))
    return False


def run_day(day):
    row = next((r for r in bonus.records()
                if r.get('target_date') == day and r.get('rule') == bonus.RULE), None)
    folder = schedule.live_dir(day)
    if row is not None:
        return publish_frozen(day, row, folder)
    snapshot = schedule.latest_snapshot(folder, role=schedule.FreshnessRole.PRODUCTION, include_partial=True)
    starts, reachable = schedule.load_espn_events(day)
    dormant = snapshot is None and not starts and production_dormant(day)
    if not reachable and not dormant:
        raise RuntimeError('official schedule unavailable')
    if snapshot is None and not starts:
        # 21:00 班冇波打就唔會抓價，冇快照係正常（I226）；但要官方賽程逐場判斷得到，
        # 而且快照資料夾真係空（壞咗、讀唔到都唔算）先當冇賽事。
        # 賽程源斷咗先用正式班嘅紀錄頂住；讀得到就照樣要逐場確認。
        if reachable and schedule.load_espn_events(day, confirm_empty=True) != ({}, True):
            raise RuntimeError('official schedule unavailable')
        root = schedule.prediction_snapshot_dir(folder)
        moved = os.path.lexists(schedule.snapshot_offload_marker(folder, root.name))   # 已搬去外置碟＝開過
        try:
            os.lstat(root)
        except FileNotFoundError:
            if not moved:
                return 'dormant' if dormant else 'no_games'
        else:
            if not moved and root.parent == folder and not root.is_symlink() and not any(root.iterdir()):
                return 'dormant' if dormant else 'no_games'
    if snapshot is None or schedule.snapshot_is_partial(snapshot):
        raise RuntimeError('complete production snapshot unavailable')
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
        problem = _require_sent(notify_once(f'bet-return:{day}:{key}', bonus.card(day, picks), audience='content'),
                                'content')
        if problem:
            failures.append(problem)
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
        state = schedule._read_state_json(path, {})  # 存在但讀壞 → raise，唔 deploy、唔覆寫歷史
        if not isinstance(state, dict):
            raise schedule.StateFileUnreadable(f'{path}: not a JSON object')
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
    error, status = None, 'complete'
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
            if not args.settle and run_day(day) == 'dormant':
                status = 'dormant'      # 同正式班一樣講法：冇賽事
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
    log.finish(status)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
