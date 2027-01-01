"""I513. Record one observed two-sided Sportsbet book per selected game, under the NBA job lock."""
from __future__ import annotations

import json
import re
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import NamedTuple

import nba_market_ledger as ledger
import nba_production_context
from nba_featured_shadow_record import _sealed_tips
from nba_daily_auto import nba_ou_sgm, nba_ou_sgm_ladbrokes
from nba_daily_auto.nba_sgm_edge import _atomic_rows, _eligible_21_snapshot
from services import nba_tracking
from shared_wong_choi.schedule_policy import jobs_for
from shared_wong_choi.scheduler_runtime import LockSpec, lease
from wongchoi_paths import control_state_root, prediction_snapshot_dir


WINDOW = timedelta(minutes=16)


class Game(NamedTuple):
    event_id: str
    tip: datetime
    book_tip: datetime
    season_phase: str | None


def _selected_games(day, folder, analysis, due, log):
    """Join already selected O/U tickets and first-publication featured records to the exact freeze."""
    selected = set()

    def admit(row, *, other_book=False):
        key = (row.get('snapshot_id'), row.get('game_tag'))
        if row.get('day') == day and key in due:
            if other_book or str(row.get('sportsbet_event_id')) == due[key].event_id:
                selected.add(key)
            else:
                log.step('closing_prices', 'skipped', game=key[1], reason='selection_event_id_conflict')

    for filename in (*nba_ou_sgm.FILES.values(), nba_ou_sgm_ladbrokes.FILE):
        for row in nba_tracking._ou_sgm_records([analysis], filename):
            admit(row, other_book=filename == nba_ou_sgm_ladbrokes.FILE)
    if selected != due.keys():
        # Same official records as the featured card, including its cap, backfills and partial-card
        # retries. Its optional bet-price receipt can be missing even when a pick was published.
        try:
            with tempfile.TemporaryDirectory(prefix='nba-closing-card-') as cache:
                card = nba_tracking.export_tracking(
                    folder.parent, cache_dir=cache, cards_only=True, target_date=day,
                    official_featured=True, settle_withdrawn=True)
            if card.get('target_date') != day or card.get('status') not in ('valid', 'stale'):
                raise ValueError('published_card_unavailable')
            for row in card['featured_records']:
                admit(row)
            if card.get('warnings'):
                log.step('closing_card', 'warning', reasons=card['warnings'])
        except Exception as exc:
            log.step('closing_card', 'skipped', reason=str(exc))
    return selected


def _fetch_budget(now, tip):
    """Finish before tip and release the shared lock ahead of scheduled pregame work."""
    local = now.astimezone(ledger.SYDNEY)
    budget = min(45, (tip - now).total_seconds())
    for job in jobs_for('nba'):
        if job.mode == 'pregame':
            for slot in job.times:
                reserved = datetime.combine(local.date(), slot, local.tzinfo).astimezone(timezone.utc)
                seconds = (reserved - now).total_seconds()
                if seconds > -60:  # leave the scheduled minute to its owner
                    budget = min(budget, seconds - 2)
    return budget


def _capture(day, tag, game, snapshot, output, clock, fetch):
    tip = game.tip
    started = clock().astimezone(timezone.utc)
    if not started < tip <= started + WINDOW:
        raise ValueError('capture_window_passed')
    budget = _fetch_budget(started, tip)
    if budget <= 0:
        raise ValueError('reserved_pregame_slot')
    with tempfile.TemporaryDirectory(prefix='nba-closing-') as work:
        path = Path(work) / f'Sportsbet_Odds_{tag}.json'
        result = fetch(day, tag, work, budget)
        if result.returncode:
            raise ValueError(f'sportsbet_exit_{result.returncode}: {result.stdout[-300:]}')
        odds = json.loads(path.read_bytes())
        finished = clock().astimezone(timezone.utc)
        captured = ledger._aware(odds.get('captured_at_utc'))
        if not captured or not started <= captured <= finished < tip:
            raise ValueError('stale_or_post_tip_capture')
        if (str(odds.get('sportsbet_event_id')) != game.event_id or odds.get('target_analysis_date') != day
                or [odds.get('away_team'), odds.get('home_team')] != tag.split('_')
                or ledger._aware(odds.get('event_start_time')) != game.book_tip):
            raise ValueError('sportsbet_game_or_start_changed')
        group = (odds.get('two_way_capture') or {}).get('group_api')
        if group not in ('ok', 'partial', 'no_tabs'):
            raise ValueError(f'sportsbet_event_unconfirmed:{group}')
        rows = [dict(row, snapshot_role='closing', snapshot_id=snapshot, tip_source='sealed_start_utc')
                for row in ledger.price_rows_from_odds(
                    path, day, event_starts={tag: tip}, recorded_at=finished,
                    context='closing', season_phase=game.season_phase, use_utc_capture=True)
                if row['price_source'] == 'ou_two_way']
        if not rows:
            raise ValueError('no_two_sided_prices')
        if clock().astimezone(timezone.utc) >= tip:
            raise ValueError('late_write')
        _atomic_rows(output, rows)  # one file per game; an interrupted attempt cannot seal half a book
        return len(rows)


def record(day, folder, analysis, log, *, clock, fetch):
    root = prediction_snapshot_dir(folder)
    if not root.is_dir():
        return
    now = clock().astimezone(timezone.utc)
    partition = ledger.ledger_path(ledger.ledger_root(), day).parent / 'closing' / day
    due = {}
    expired = {}
    context = None
    for manifest_path in sorted(root.glob('*/manifest.json')):
        snapshot = manifest_path.parent
        if snapshot.name.startswith('.'):
            continue
        try:
            eligible = _eligible_21_snapshot(day, snapshot, now=now, require_current_in_window=False)
            if eligible:
                manifest, created = eligible[:2]
            else:
                # A slow production run can seal after 22:00. Require the actual
                # closed slot receipt to bind this freeze before observing its book.
                manifest = json.loads(manifest_path.read_bytes())
                created = ledger._aware(manifest.get('created_at'))
                if (manifest.get('snapshot_role') != 'production' or manifest.get('target_date') != day
                        or not created or created > now):
                    continue
            if manifest.get('sport') != 'nba' or manifest.get('append_only') is not True:
                raise ValueError('not_a_sealed_nba_snapshot')
            seal = _sealed_tips(snapshot, manifest)
            tags = set(manifest['game_tags']) - set(manifest.get('blocked_game_tags') or [])
        except (OSError, KeyError, TypeError, ValueError) as exc:
            log.step('closing_prices', 'skipped', snapshot=snapshot.name, reason=str(exc))
            continue
        games = {}
        for tag in sorted(tags):
            try:
                game = seal['games'][tag]
                candidate = seal['candidates'][tag]
                event_id = str(candidate['sportsbet_event_id'])
                tip = ledger._aware(game['start_utc'])
                book_tip = ledger._aware(candidate['times']['sportsbet'])
                if (not re.fullmatch(r'[A-Z]{2,3}_[A-Z]{2,3}', tag) or game['event_id'] != tag
                        or not event_id.isdecimal() or not tip or not book_tip or tip > book_tip
                        or tip.astimezone(ledger.SYDNEY).date().isoformat() != day):
                    raise ValueError('inconsistent_game_identity_or_tip')
                tip = tip.astimezone(timezone.utc)
                output = partition / f'{tag}.jsonl'
                if (created < tip <= now + WINDOW and not output.exists()
                        and (tip > now or not output.with_suffix('.missed.json').exists())):
                    phase = (manifest.get('season_context') or {}).get('season_phase')
                    games[snapshot.name, tag] = Game(event_id, tip, book_tip, phase)
            except (KeyError, ValueError, TypeError) as exc:
                log.step('closing_prices', 'skipped', game=tag, reason=str(exc))
        if games and not eligible:
            if context is None:
                context = nba_production_context.collect(day, control_state_root(), log.path.parent, folder, now)
            if context['status'] != 'context_available' or not any(
                    str(snapshot) in run['snapshot_paths']
                    and ledger._aware(run['started_at']) <= created <= ledger._aware(run['completed_at'])
                    for run in context['run_context']):
                log.step('closing_prices', 'skipped', snapshot=snapshot.name, reason='production_run_unverified')
                continue
        for key, game in games.items():
            if game.tip > now:
                due[key] = game
            else:
                expired[key] = game
    # An outstanding coverage check must not delay or change a live book capture.
    if not due:
        due = expired
    if not due:
        return
    if _fetch_budget(now, now + WINDOW) <= 0:
        log.step('closing_prices', 'skipped', reason='reserved_pregame_slot')
        return
    selected = _selected_games(day, folder, analysis, due, log)
    attempted = set()
    for sid, tag in sorted(selected, key=lambda key: (due[key].tip, key)):
        if tag in attempted:
            continue
        attempted.add(tag)
        try:
            if any(due[key] != due[sid, tag] for key in selected if key[1] == tag):
                raise ValueError('conflicting_production_snapshots')
            partition.mkdir(parents=True, exist_ok=True)
            output = partition / f'{tag}.jsonl'
            with lease(LockSpec(output.with_suffix('.lock'))) as acquired:
                if acquired is None:
                    log.step('closing_prices', 'skipped', game=tag, reason='capture_in_progress')
                    continue
                if output.exists():
                    continue
                if due[sid, tag].tip <= now:
                    missed = output.with_suffix('.missed.json')
                    if not missed.exists():
                        _atomic_rows(missed, [dict(target_date=day, game_tag=tag, snapshot_id=sid,
                                                   event_id=due[sid, tag].event_id, tip_off=due[sid, tag].tip.isoformat(),
                                                   checked_at=now.isoformat(), reason='capture_window_passed')])
                        log.step('closing_prices', 'missed', game=tag, snapshot=sid)
                    continue
                count = _capture(day, tag, due[sid, tag], sid, output, clock, fetch)
            if count:
                log.step('closing_prices', 'recorded', game=tag, rows=count)
        except Exception as exc:  # one failed book still leaves the other games eligible
            log.step('closing_prices', 'skipped', game=tag, reason=f'{type(exc).__name__}: {exc}')
