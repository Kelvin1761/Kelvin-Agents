"""Freeze the fixture observations available when a featured run was decided."""
from __future__ import annotations

import json
import hashlib
import math
import os
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tennis_wc.select.featured import _utc


def pricing_evidence(value):
    """Preserve captured pricing inputs, marking quotes without shared provenance unverified."""
    try:
        evidence = json.loads(value) if isinstance(value, str) else value
    except (TypeError, ValueError):
        evidence = None
    evidence = dict(evidence) if isinstance(evidence, dict) else {}
    quote = evidence.get('quote') or {}
    quotes = evidence.get('pricing_quotes')
    response_id, fetched_at = quote.get('raw_response_id'), quote.get('fetched_at')
    verified = (isinstance(quotes, list) and len(quotes) >= 2 and quote in quotes
                and response_id is not None and bool(fetched_at)
                and str(quote.get('source_provider') or '').lower() == 'sportsbet'
                and all(isinstance(q, dict) and q.get('raw_response_id') == response_id
                        and q.get('fetched_at') == fetched_at
                        and str(q.get('source_provider') or '').lower() == 'sportsbet' for q in quotes))
    if not verified:
        evidence['pricing_quotes'] = None
        evidence['two_sided_unverified'] = True
    return evidence


def _player_names(conn, match_id, a_id, b_id):
    """(A name, B name) from matches/players, only if the row still has the frozen player ids.

    The seal runs right after pricing, so this is the pricing-time identity; a mismatch gives
    (None, None) rather than a guess.
    """
    try:
        row = conn.execute('SELECT m.player_a_id, m.player_b_id, pa.name, pb.name FROM matches m '
                           'JOIN players pa ON pa.id = m.player_a_id JOIN players pb ON pb.id = m.player_b_id '
                           'WHERE m.id=?', (match_id,)).fetchone()
    except sqlite3.Error:
        return None, None
    if not row or a_id is None or b_id is None or (row[0], row[1]) != (a_id, b_id):
        return None, None
    return row[2], row[3]


def default_output_root(root=None) -> Path:
    if root is not None:
        return Path(root)
    repo = Path(__file__).resolve().parents[4]
    if str(repo) not in sys.path:
        sys.path.insert(0, str(repo))
    from wongchoi_paths import tennis_analysis_root
    return tennis_analysis_root()


def resolve_event_start(conn, event_id, now) -> dict:
    """The kick-off time knowable at ``now`` from fixture_observations (observed_at <= now).

    Same-second or multi-candidate observations give ``status='conflict'``; none = ``missing``.
    Shared by the 精選 learning seal and the full-slate prop seal.
    """
    observations = []
    ambiguous = False
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='fixture_observations'").fetchone():
        for oid, raw, observed in conn.execute(
            "SELECT id, fixture_json, observed_at FROM fixture_observations WHERE match_id=?", (event_id,)):
            timestamp = _utc(observed)
            if timestamp is None:
                continue
            if timestamp.replace(microsecond=0) == now.replace(microsecond=0):
                ambiguous = True
            if timestamp > now:
                continue
            try:
                start = _utc(json.loads(raw).get('start_time_utc'))
            except (ValueError, TypeError, AttributeError):
                start = None
            if start is not None:
                observations.append((timestamp, oid, start, observed))
    event = {"event_id": event_id,
             "start_utc": None, "status": "missing", "source_observation_id": None, "observed_at": None}
    if observations:
        latest_time = max(o[0] for o in observations)
        latest = [o for o in observations if o[0] == latest_time]
        starts = {o[2] for o in latest}
        if ambiguous:
            prior = [o for o in observations if o[0].replace(microsecond=0) < now.replace(microsecond=0)]
            if prior:
                prior_time = max(o[0] for o in prior)
                starts.update(o[2] for o in prior if o[0] == prior_time)
        event['candidate_starts'] = sorted(s.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z') for s in starts)
        if len(starts) != 1 or ambiguous:
            event['status'] = 'conflict'
        else:
            chosen = max(latest, key=lambda o: (o[0], o[1]))
            event.update(start_utc=chosen[2].astimezone(timezone.utc).isoformat().replace('+00:00', 'Z'),
                         status='ok', source_observation_id=chosen[1], observed_at=chosen[3])
    return event


def earliest_known_start(conn, event_id, moment):
    """Earliest start reported by the time of sealing, including earlier schedules."""
    starts = []
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='fixture_observations'").fetchone():
        return None
    for raw, observed in conn.execute(
            'SELECT fixture_json, observed_at FROM fixture_observations WHERE match_id=?', (event_id,)):
        seen = _utc(observed)
        if seen is None or seen > moment:
            continue
        try:
            start = _utc(json.loads(raw).get('start_time_utc'))
        except (TypeError, ValueError, AttributeError):
            start = None
        if start is not None:
            starts.append(start)
    return min(starts) if starts else None


def seal_run(conn, match_date, run_label, run_id, now, root=None, *, sealed_at=None, published_clock=None) -> Path | None:
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("aware decision time required")
    sealed_at = sealed_at or datetime.now(timezone.utc)
    if sealed_at.tzinfo is None or sealed_at.utcoffset() is None or sealed_at < now:
        raise ValueError('aware sealing time at or after decision required')
    if any(not value or Path(value).name != value or value in ('.', '..')
           for value in (match_date, run_id)):
        raise ValueError("unsafe snapshot path")
    output_root = default_output_root(root)
    picks = []
    for table, arm in (("featured_picks", "'live'"), ("featured_shadow_picks", "arm")):
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
            continue
        columns = {col[1] for col in conn.execute(f"PRAGMA table_info({table})")}
        evidence = 'frozen_evidence_json' if 'frozen_evidence_json' in columns else 'NULL'
        model_prob = 'model_prob' if 'model_prob' in columns else 'NULL'
        rows = conn.execute(
            f"SELECT match_id, prop_id, selection, odds, match_label, {arm} AS arm, {evidence}, {model_prob} "
            f"FROM {table} WHERE run_id=? AND match_date=? ORDER BY match_id, prop_id, arm",
            (run_id, match_date)).fetchall()
        for r in rows:
            priced_at = None
            quote_at = None
            projection = {}
            names = (None, None)
            try:
                frozen = json.loads(r[6])
                prop = frozen['prop']
                pricing = pricing_evidence(prop.get('pricing_evidence_json'))
                fixture = pricing.get('fixture') or {}
                match = frozen.get('match') or {}
                quote = pricing.get('quote') or {}
                # Only recover identity from the immutable row referenced by the frozen receipt.
                # Never substitute a later quote for missing or inconsistent evidence.
                quote_event_id = None
                try:
                    row = conn.execute('SELECT event_id, match_id, market_key, market_name, '
                                       'selection_name, line, odds, fetched_at, created_at '
                                       'FROM market_odds_snapshots WHERE id=?', (quote.get('id'),)).fetchone()
                    fields = ('match_id', 'market_key', 'market_name', 'selection_name',
                              'line', 'odds', 'fetched_at', 'created_at')
                    if row and all(quote.get(k) == row[i + 1] for i, k in enumerate(fields)):
                        quote_event_id = row[0]
                except sqlite3.Error:
                    pass
                # The match-win prediction pricing used = latest row written no later than the
                # pricing clock (pricing reads MAX(id); rows are append-only, created_at = write time).
                prediction = None
                try:
                    if pricing.get('priced_at'):
                        prediction = conn.execute(
                            'SELECT id, created_at, feature_set_version FROM predictions '
                            'WHERE match_id=? ORDER BY id DESC', (r[0],)).fetchall()
                        priced = _utc(pricing['priced_at'])
                        if 'match_prediction_id' in pricing:         # 定價嗰刻封印咗就唔使用時間估
                            prediction = next((x for x in prediction if x[0] == pricing['match_prediction_id']), None)
                        else:
                            prediction = next((x for x in prediction
                                               if _utc(x[1]) is not None and priced is not None
                                               and _utc(x[1]) <= priced), None)
                except sqlite3.Error:
                    prediction = None
                match_prediction = None
                if prediction:
                    try:
                        result = conn.execute('SELECT pricing_json FROM predictions WHERE id=?', (prediction[0],)).fetchone()
                        match_prediction = json.loads(result[0]) if result and result[0] else None
                    except (sqlite3.Error, ValueError, TypeError):
                        pass
                names = _player_names(conn, r[0], match.get('player_a_id'), match.get('player_b_id'))
                probability = prop.get('model_prob_raw')
                if (type(probability) not in (int, float) or not math.isfinite(probability)
                        or not 0 < probability < 1 or probability != r[7]):
                    probability = None
                projection = {
                    'pricing_evidence': pricing, 'match_prediction': match_prediction,
                    'model_prob_raw': probability, 'model_version': prop.get('model_version'),
                    'is_point_in_time': prop.get('is_point_in_time'),
                    'market_key': prop.get('market_key'), 'line': prop.get('line'),
                    'direction': prop.get('side'), 'selection': prop.get('selection'),
                    'prop_scope': prop.get('prop_scope'), 'subject_player_id': prop.get('subject_player_id'),
                    'prediction_at': pricing.get('priced_at'),
                    'match_prediction_id': prediction[0] if prediction else None,
                    'match_prediction_at': prediction[1] if prediction else None,
                    'match_feature_set_version': prediction[2] if prediction else None,
                    'feed_market_key': prop.get('feed_market_key'),
                    'feed_market_name': prop.get('feed_market_name'),
                    'feed_selection_name': prop.get('feed_selection_name'),
                    'feed_line': prop.get('feed_line'),
                    'sportsbet_event_id': fixture.get('market_event_id'),
                    'player_a_id': match.get('player_a_id'), 'player_b_id': match.get('player_b_id'),
                    'fixture_player_a_id': fixture.get('player_a_id'),
                    'fixture_player_b_id': fixture.get('player_b_id'),
                    'player_a_name': names[0], 'player_b_name': names[1],
                    'dependency_times': [f.get('created_at') for f in pricing.get('features', [])],
                    'quote': {k: quote.get(k) for k in ('event_id', 'match_id', 'market_key',
                              'market_name', 'selection_name', 'line', 'odds',
                              'source_provider', 'bookmaker', 'fetched_at', 'created_at')} | {'event_id': quote_event_id},
                }
                if prop['decimal_odds'] == r[3]:
                    priced_at = prop.get('priced_at')
                    if quote.get('odds') == r[3]:
                        quote_at = quote.get('created_at')
            except (TypeError, ValueError, KeyError, AttributeError):
                pass
            picks.append({"event_id": r[0], "prop_id": r[1], "side": r[2], "price": r[3],
                          "players": r[4], "arm": r[5], "priced_at": priced_at, "quote_at": quote_at,
                          **projection})
    # Track recent sealed events independently of settlement, including corrections.
    event_players = {p['event_id']: p['players'] for p in picks}
    current_events = set(event_players)
    previous = {}
    for file in output_root.glob('*/Learning_Snapshots/*/*/learning_seal.json'):
        try:
            raw = file.read_bytes()
            manifest = json.loads((file.parent / 'manifest.json').read_bytes())
            if not any(f.get('name') == file.name and f.get('sha256') == hashlib.sha256(raw).hexdigest()
                       for f in manifest['files']):
                continue
            seal = json.loads(raw)
            decided = _utc(seal['decided_at'])
            if decided is None or not now - timedelta(days=14) <= decided <= now:
                continue
            for event in seal['events']:
                event_id = event['event_id']
                event_players.setdefault(event_id, event.get('players'))
                if seal.get('schema_version') == 3:
                    skills = Path(__file__).resolve().parents[4] / '.agents' / 'skills'
                    if str(skills) not in sys.path:
                        sys.path.insert(0, str(skills))
                    from shared_wong_choi.tennis_learning_receipt import receipt_for_path, validate_receipt
                    receipt, receipt_manifest = receipt_for_path(file, seal)
                    try:
                        completed = validate_receipt(seal, (file.parent / 'manifest.json').read_bytes(), event_id, receipt, receipt_manifest, file.parent.name)
                        earliest = _utc(event.get('earliest_start_at_seal') or event.get('start_utc'))
                        if earliest is None or completed >= earliest:
                            continue
                    except (ValueError, OSError):
                        continue
                if event_id not in previous or decided > previous[event_id][0]:
                    previous[event_id] = (decided, event)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
    events = []
    for event_id in sorted(event_players, key=str):
        event = resolve_event_start(conn, event_id, now)
        earliest = earliest_known_start(conn, event_id, sealed_at)
        if event_id in current_events and earliest is not None and sealed_at >= earliest:
            event['status'] = 'conflict'
            event['seal_invalid_reason'] = 'started_before_seal'
        event['earliest_start_at_seal'] = earliest.isoformat() if earliest else None
        event["players"] = event_players[event_id]
        old = previous.get(event_id)
        fields = ('status', 'start_utc', 'candidate_starts')
        if event_id in current_events or old is None or any(event.get(k) != old[1].get(k) for k in fields):
            events.append(event)
    payload = {"schema_version": 3, "run_id": run_id, "run_label": run_label, "match_date": match_date,
               "decided_at": now.isoformat(), "sealed_at": sealed_at.isoformat(), "events": events, "picks": picks}
    destination = (output_root / match_date / 'Learning_Snapshots' / run_id).resolve()
    skills = Path(__file__).resolve().parents[4] / '.agents' / 'skills'
    if str(skills) not in sys.path:
        sys.path.insert(0, str(skills))
    from shared_wong_choi.immutable_snapshot import create_immutable_snapshot
    with tempfile.TemporaryDirectory(prefix='tennis-learning-seal-') as temporary:
        source = Path(temporary)
        (source / 'learning_seal.json').write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                                                               indent=2) + '\n', encoding='utf-8')
        sealed = create_immutable_snapshot(source, domain='tennis', event_id=match_date,
                                           patterns=['learning_seal.json'], root_name=str(destination), at=now)
    published = (published_clock or (lambda: datetime.now(timezone.utc)))()
    if published.tzinfo is None or published.utcoffset() is None or published < sealed_at:
        raise ValueError('aware publication time at or after sealing required')
    results = {}
    for event in events:
        earliest = earliest_known_start(conn, event['event_id'], published)
        invalid = earliest is None or published >= earliest or event['status'] != 'ok'
        results[str(event['event_id'])] = {
            'earliest_start_utc': earliest.isoformat() if earliest else None,
            'status': 'invalid' if invalid else 'ok',
            'reason': ('missing_start' if earliest is None else
                       'started_before_seal' if published >= earliest else
                       'fixture_' + event['status'] if event['status'] != 'ok' else None),
        }
    receipt = {'run_id': run_id, 'match_date': match_date, 'seal_dir': sealed.name,
               'seal_manifest_sha256': hashlib.sha256((sealed / 'manifest.json').read_bytes()).hexdigest(),
               'published_at': published.isoformat(), 'events': results}
    with tempfile.TemporaryDirectory(prefix='tennis-learning-receipt-') as temporary:
        source = Path(temporary)
        (source / 'learning_seal_receipt.json').write_text(
            json.dumps(receipt, sort_keys=True, indent=2) + '\n', encoding='utf-8')
        create_immutable_snapshot(source, domain='tennis', event_id=match_date,
                                  patterns=['learning_seal_receipt.json'],
                                  root_name=str((output_root / match_date / 'Learning_Seal_Receipt' / run_id).resolve()),
                                  at=published)
    return sealed
