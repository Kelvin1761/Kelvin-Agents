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
        columns = {col[1] for col in conn.execute(f"PRAGMA table_info({table})")}
        evidence = 'frozen_evidence_json' if 'frozen_evidence_json' in columns else 'NULL'
        rows = conn.execute(
            f"SELECT match_id, prop_id, selection, odds, match_label, {arm} AS arm, {evidence} "
            f"FROM {table} WHERE run_id=? AND match_date=? ORDER BY match_id, prop_id, arm",
            (run_id, match_date)).fetchall()
        for r in rows:
            priced_at = None
            try:
                prop = json.loads(r[6])['prop']
                if prop['decimal_odds'] == r[3]:
                    priced_at = prop.get('priced_at')
            except (TypeError, ValueError, KeyError):
                pass
            picks.append({"event_id": r[0], "prop_id": r[1], "side": r[2], "price": r[3],
                          "players": r[4], "arm": r[5], "priced_at": priced_at})
    # Keep sealed events until their tracked props have all settled.
    event_players = {p['event_id']: p['players'] for p in picks}
    event_props = {}
    for pick in picks:
        event_props.setdefault(pick['event_id'], set()).add(pick['prop_id'])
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
            for pick in seal.get('picks', []):
                event_props.setdefault(pick['event_id'], set()).add(pick['prop_id'])
            for event in seal['events']:
                event_players.setdefault(event['event_id'], event.get('players'))
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='prop_tracker'").fetchone():
        columns = {col[1] for col in conn.execute("PRAGMA table_info(prop_tracker)")}
        if {'id', 'result_status', 'settled_at'} <= columns:
            for event_id in list(event_players):
                props = event_props.get(event_id, set())
                statuses = [conn.execute("SELECT result_status, settled_at FROM prop_tracker WHERE id=?", (prop_id,)).fetchone() for prop_id in props]
                if statuses and all(row and row[0] not in (None, 'PENDING') and row[1] for row in statuses):
                    del event_players[event_id]
    events = []
    for event_id in sorted(event_players, key=str):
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
        event = {"event_id": event_id, "players": event_players[event_id],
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
