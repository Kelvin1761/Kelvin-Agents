"""Freeze the fixture observations available when a featured run was decided."""
from __future__ import annotations

import json
import hashlib
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from tennis_wc.select.featured import _utc


def seal_run(conn, match_date, run_label, run_id, now, root=None) -> Path | None:
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("aware decision time required")
    if any(not value or Path(value).name != value or value in ('.', '..')
           for value in (match_date, run_id)):
        raise ValueError("unsafe snapshot path")
    output_root = Path(root) if root is not None else Path(os.environ.get(
        'TENNIS_ANALYSIS_OUTPUT_ROOT') or '~/WongChoiData/Wong Choi Tennis Analysis').expanduser()
    picks = []
    for table, arm in (("featured_picks", "'live'"), ("featured_shadow_picks", "arm")):
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
            continue
        rows = conn.execute(
            f"SELECT match_id, prop_id, selection, odds, match_label, {arm} AS arm "
            f"FROM {table} WHERE run_id=? AND match_date=? ORDER BY match_id, prop_id, arm",
            (run_id, match_date)).fetchall()
        for r in rows:
            priced_at = None
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='prop_tracker'").fetchone():
                columns = {col[1] for col in conn.execute("PRAGMA table_info(prop_tracker)")}
                if 'priced_at' in columns:
                    price_row = conn.execute("SELECT priced_at FROM prop_tracker WHERE id=?", (r[1],)).fetchone()
                    priced_at = price_row[0] if price_row else None
            picks.append({"event_id": r[0], "prop_id": r[1], "side": r[2], "price": r[3],
                          "players": r[4], "arm": r[5], "priced_at": priced_at})
    # Carry forward only events whose earlier sealed start had not yet passed.
    event_players = {p['event_id']: p['players'] for p in picks}
    for file in output_root.glob('*/Learning_Snapshots/*/*/learning_seal.json'):
        try:
            raw = file.read_bytes()
            manifest = json.loads((file.parent / 'manifest.json').read_bytes())
            if not any(f.get('name') == file.name and f.get('sha256') == hashlib.sha256(raw).hexdigest()
                       for f in manifest['files']):
                continue
            seal = json.loads(raw)
            if _utc(seal['decided_at']) > now:
                continue
            for event in seal['events']:
                times = [event.get('start_utc'), *event.get('candidate_starts', [])]
                if any(t and _utc(t) > now for t in times):
                    event_players.setdefault(event['event_id'], event.get('players'))
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
    events = []
    for event_id in sorted(event_players, key=str):
        observations = []
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='fixture_observations'").fetchone():
            for oid, raw, observed in conn.execute(
                "SELECT id, fixture_json, observed_at FROM fixture_observations WHERE match_id=?", (event_id,)):
                timestamp = _utc(observed)
                if timestamp is None or timestamp > now:
                    continue
                try:
                    start = _utc(json.loads(raw).get('start_time_utc'))
                except (ValueError, TypeError, AttributeError):
                    start = None
                if start is not None:
                    observations.append((timestamp, oid, start, observed))
        event = {"event_id": event_id, "players": event_players[event_id],
                 "start_utc": None, "status": "missing", "source_observation_id": None, "observed_at": None}
        if observations:
            latest_second = max(o[0].replace(microsecond=0) for o in observations)
            latest = [o for o in observations if o[0].replace(microsecond=0) == latest_second]
            starts = {o[2] for o in latest}
            # At the decision second, replay cannot establish ordering against the prior value.
            prior = [o for o in observations if o[0].replace(microsecond=0) < latest_second]
            if latest_second == now.replace(microsecond=0) and prior:
                prior_second = max(o[0].replace(microsecond=0) for o in prior)
                starts.update(o[2] for o in prior if o[0].replace(microsecond=0) == prior_second)
            event['candidate_starts'] = sorted(s.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z') for s in starts)
            if len(starts) != 1:
                event['status'] = 'conflict'
            else:
                chosen = max(latest, key=lambda o: (o[0], o[1]))
                event.update(start_utc=chosen[2].astimezone(timezone.utc).isoformat().replace('+00:00', 'Z'),
                             status='ok', source_observation_id=chosen[1], observed_at=chosen[3])
        events.append(event)
    payload = {"run_id": run_id, "run_label": run_label, "match_date": match_date,
               "decided_at": now.isoformat(), "events": events, "picks": picks}
    destination = (output_root / match_date / 'Learning_Snapshots' / run_id).resolve()
    skills = Path(__file__).resolve().parents[4] / '.agents' / 'skills'
    if str(skills) not in sys.path:
        sys.path.insert(0, str(skills))
    from shared_wong_choi.immutable_snapshot import create_immutable_snapshot
    with tempfile.TemporaryDirectory(prefix='tennis-learning-seal-') as temporary:
        source = Path(temporary)
        (source / 'learning_seal.json').write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                                                               indent=2) + '\n', encoding='utf-8')
        return create_immutable_snapshot(source, domain='tennis', event_id=match_date,
                                         patterns=['learning_seal.json'], root_name=str(destination), at=now)
