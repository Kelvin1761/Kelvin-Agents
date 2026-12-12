"""Forward-only earliest-price seal and result join."""
from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from tennis_wc.select.learning_seal import default_output_root
from tennis_wc.store.db import get_connection
from tennis_wc.store.results import result_agreement_clause

ZONE = ZoneInfo('Australia/Sydney')
START = date(2026, 12, 9)


def _dt(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return parsed.astimezone(timezone.utc) if parsed.tzinfo else None
    except (ValueError, TypeError):
        return None


def _digest(row):
    return hashlib.sha256(json.dumps(row, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()


def _prob(a, b):
    try:
        a, b = float(a), float(b)
        if not math.isfinite(a) or not math.isfinite(b) or a <= 1 or b <= 1:
            return None
        return (1 / a) / (1 / a + 1 / b)
    except (ValueError, TypeError, ZeroDivisionError):
        return None


def _directory(root):
    return default_output_root(root) / 'Earliest_Price_Seals'


def seal_earliest_price(card_date, now, *, root=None, conn=None):
    """Seal exactly what is known now; card_date is the Sydney evening date."""
    day = date.fromisoformat(str(card_date))
    if now.tzinfo is None:
        raise ValueError('aware now required')
    local_day = now.astimezone(ZONE).date()
    if day < START or day != local_day:
        raise ValueError('backfill or future card forbidden')
    cutoff = datetime.combine(day, time(23), ZONE).astimezone(timezone.utc)
    if now.astimezone(timezone.utc) < cutoff:
        raise ValueError('card cutoff has not arrived')
    directory = _directory(root)
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / (day.isoformat() + '.jsonl')
    if destination.exists():
        return destination
    sealed_ids = set()
    for path in sorted(directory.glob('*.jsonl')):
        entries = [json.loads(line) for line in path.read_text().splitlines()]
        for item in entries:
            row = dict(item)
            digest = row.pop('sha256', None)
            if digest != _digest(row):
                raise ValueError(f'invalid seal checksum: {path}')
        if not entries or entries[0].get('count') != len(entries) - 1:
            raise ValueError(f'incomplete seal: {path}')
        sealed_ids.update(item['match_id'] for item in entries[1:])
    own = conn is None
    conn = conn or get_connection()
    try:
        rows = []
        match_columns = {r[1] for r in conn.execute('PRAGMA table_info(matches)')}
        quote_columns = {r[1] for r in conn.execute('PRAGMA table_info(odds_snapshots)')}
        timestamp_col = next((c for c in ('created_at', 'inserted_at', 'recorded_at') if c in quote_columns), None)
        for m in conn.execute('SELECT id, player_a_id, player_b_id, start_time_utc FROM matches '
                              'WHERE julianday(start_time_utc)>julianday(?) AND julianday(start_time_utc)<=julianday(?)',
                              (cutoff.isoformat(), (cutoff + timedelta(days=1)).isoformat())):
            match_id, a, b, raw_start = m
            if 'fixture_status' in match_columns and conn.execute(
                    'SELECT fixture_status FROM matches WHERE id=?', (match_id,)).fetchone()[0] == 'SUPERSEDED':
                continue
            if match_id in sealed_ids:
                continue
            start = _dt(raw_start)
            if not start or not cutoff < start <= cutoff + timedelta(days=1):
                continue
            quotes = []
            for q in conn.execute("SELECT id, fetched_at, player_a_odds, player_b_odds, " + (timestamp_col or "NULL") + " FROM odds_snapshots WHERE match_id=? AND bookmaker='Sportsbet' AND market='match_winner' ORDER BY id", (match_id,)):
                fetched = _dt(q[1])
                if fetched and fetched <= now.astimezone(timezone.utc) and fetched < start:
                    quotes.append((q[0], fetched, _prob(q[2], q[3]), _dt(q[4])))
            decisions = [q for q in quotes if (q[1] <= cutoff and q[3] is not None and q[3] <= cutoff)
                         if timestamp_col] if timestamp_col else [q for q in quotes if q[1] <= cutoff - timedelta(seconds=60)]
            if not decisions:
                continue
            decision = decisions[-1]
            if decision[2] is None:
                continue
            early = quotes[0] if quotes else None
            row = {'card_date': day.isoformat(), 'match_id': match_id, 'player_a_id': a, 'player_b_id': b,
                   'sealed_start': start.isoformat(), 'sealed_at': now.astimezone(timezone.utc).isoformat(),
                   'decision_id': decision[0], 'decision_at': decision[1].isoformat(), 'p_dec': decision[2],
                   'early_id': early[0] if early and early[2] is not None else None,
                   'early_at': early[1].isoformat() if early and early[2] is not None else None,
                   'p_early': early[2] if early else None}
            row['sha256'] = _digest(row)
            rows.append(row)
        # A dated header records an empty card and makes retries idempotent.
        header = {'card_date': day.isoformat(), 'kind': 'card', 'count': len(rows)}
        header['sha256'] = _digest(header)
        data = ''.join(json.dumps(r, sort_keys=True, ensure_ascii=False) + '\n' for r in [header] + rows)
        fd, name = tempfile.mkstemp(dir=directory, prefix='.seal-')
        try:
            with os.fdopen(fd, 'w') as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            try:
                os.link(name, destination)
            except FileExistsError:
                pass
        finally:
            os.unlink(name)
        return destination
    finally:
        if own:
            conn.close()


def outcome_rows(conn, *, root=None):
    """Join verified immutable seals to current consensus results, without rewriting seals."""
    paths = sorted(_directory(root).glob('*.jsonl'))
    if not paths:
        return []
    out = []
    for path in paths:
        entries = [json.loads(line) for line in path.read_text().splitlines()]
        for item in entries:
            row = dict(item)
            digest = row.pop('sha256', None)
            if digest != _digest(row):
                raise ValueError(f'invalid seal checksum: {path}')
        if not entries or entries[0].get('count') != len(entries) - 1:
            raise ValueError(f'incomplete seal: {path}')
        for item in entries[1:]:
            row = dict(item)
            columns = {r[1] for r in conn.execute('PRAGMA table_info(matches)')}
            if 'fixture_status' in columns and conn.execute(
                    "SELECT 1 FROM matches WHERE id=? AND fixture_status='SUPERSEDED'", (row['match_id'],)).fetchone():
                continue
            m = conn.execute('SELECT player_a_id, player_b_id, start_time_utc FROM matches WHERE id=?', (row['match_id'],)).fetchone()
            row['winner_a'] = None
            row['settled_at'] = None
            if not m or tuple(m[:2]) != (row['player_a_id'], row['player_b_id']):
                out.append(row)
                continue
            latest = _dt(m[2])
            start = min(_dt(row['sealed_start']), latest) if latest else _dt(row['sealed_start'])
            if _dt(row['decision_at']) >= start:
                row['decision_id'] = None
            if start < _dt(row['sealed_start']):
                early = None
                for quote in conn.execute("SELECT id, fetched_at, player_a_odds, player_b_odds FROM odds_snapshots WHERE match_id=? AND bookmaker='Sportsbet' AND market='match_winner' ORDER BY id", (row['match_id'],)):
                    fetched = _dt(quote[1])
                    if fetched and fetched < start and fetched <= _dt(row['sealed_at']):
                        early = (quote, fetched)
                        break
                probability = _prob(early[0][2], early[0][3]) if early else None
                row['early_id'] = early[0][0] if probability is not None else None
                row['early_at'] = early[1].isoformat() if probability is not None else None
                row['p_early'] = probability
            results = conn.execute('SELECT winner_player_id, score_json FROM match_results WHERE match_id=?', (row['match_id'],)).fetchall()
            agreement = conn.execute(
                'SELECT ' + result_agreement_clause('m', 'id') + ' FROM matches m WHERE m.id=?',
                (row['match_id'],)).fetchone()[0]
            columns = {r[1] for r in conn.execute('PRAGMA table_info(matches)')}
            disputed = ('fixture_status' in columns and conn.execute(
                'SELECT fixture_status FROM matches WHERE id=?', (row['match_id'],)).fetchone()[0] == 'DISPUTED')
            if results and agreement and not disputed:
                scores = [json.loads(r[1]) if r[1] else {} for r in results]
                if not any(s.get('walkover') or s.get('void') or
                           (s.get('retired') and not s.get('sets')) for s in scores):
                    row['winner_a'] = int(results[0][0] == row['player_a_id'])
                    # The observation log provides a conservative clock for the
                    # current result states; mutable provider timestamps cannot.
                    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='result_observations'").fetchone():
                        observations = conn.execute('''SELECT MAX(o.observed_at), COUNT(DISTINCT r.id)
                            FROM match_results r JOIN result_observations o ON o.result_id=r.id
                            WHERE r.match_id=? AND o.id=(SELECT MAX(o2.id) FROM result_observations o2 WHERE o2.result_id=r.id)
                            AND o.observation_kind != 'DELETED' ''', (row['match_id'],)).fetchone()
                        if observations[1] == len(results):
                            row['settled_at'] = observations[0]
            row['match_week'] = (start.date() - timedelta(days=start.weekday())).isoformat()
            out.append(row)
    return out
