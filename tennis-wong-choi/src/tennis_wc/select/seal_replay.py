"""Read-only reproduction of a v2 prop seal using captured pricing inputs."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from unittest.mock import patch

from tennis_wc.model.serve import ServeReturnProfile
from tennis_wc.pricing import props
from tennis_wc.select.learning_seal import default_output_root
from tennis_wc.select.featured import _utc
from tennis_wc.select.prop_seal import _legacy_identity_conflict, _published_at


def price_from_evidence(evidence: dict, match_date: str, p_a: float | None) -> list[dict]:
    """Run the original prop pricer with witnessed quotes, serve profiles and weights."""
    inputs, quotes = evidence['replay_inputs'], evidence['pricing_quotes']
    m = props._Match.__new__(props._Match)
    m.conn = None
    m.meta = inputs['meta']
    m.start = m.meta['start_time_utc'] or None
    m.label = f"{m.meta['a_name']} vs {m.meta['b_name']}"
    m.evidence = {**evidence, '_quotes': quotes}
    m._profiles = {int(pid): ServeReturnProfile(**profile) for pid, profile in
                   evidence['profiles']['serve_return'].items()}
    with patch.object(props, '_feature_quality', return_value=1.0 if inputs['quality_ok'] else 0.0), \
         patch.object(props, 'combined_hold', return_value=inputs['hold_sum']):
        return props._price_match(None, m, quotes, match_date, p_a,
                                  lambda family: inputs['weights'].get(family, 0.0))


def replay_seal(seal_id: str, root=None) -> dict:
    if not seal_id or Path(seal_id).name != seal_id or seal_id in ('.', '..'):
        raise ValueError('invalid seal id')
    paths = list(default_output_root(root).glob(f'*/Prop_Seal/{seal_id}/*/prop_seal.json'))
    if len(paths) != 1:
        raise ValueError(f'expected one seal, found {len(paths)}')
    path = paths[0]
    raw = path.read_bytes()
    manifest = json.loads((path.parent / 'manifest.json').read_text())
    if not any(f['name'] == path.name and f['sha256'] == hashlib.sha256(raw).hexdigest()
               for f in manifest['files']):
        raise ValueError('seal hash mismatch')
    seal = json.loads(raw)
    if seal.get('schema_version') != 2:
        raise ValueError('seal lacks v2 replay inputs')
    receipt = _published_at(path.parent, seal)
    events = {event["event_id"]: event for event in seal.get("events", [])}
    results = []
    for row in seal['rows']:
        evidence = row.get('pricing_evidence') or {}
        inputs = evidence.get('replay_inputs')
        quotes = evidence.get('pricing_quotes')
        if not inputs or quotes is None or row.get('model_prob') is None:
            results.append({'market_key': row['market_key'],
                            'status': 'unverified' if receipt is None else 'missing_inputs'})
            continue
        try:
            priced = price_from_evidence(evidence, seal['match_date'], inputs['p_a'])
            matches = [p for p in priced if all(p.get(k) == row.get(k) for k in
                       ('market_key', 'side', 'selection', 'line'))]
            if len(matches) != 1:
                raise ValueError(f'found {len(matches)} matching priced rows')
            actual = matches[0]['model_prob']
            difference = actual - row['model_prob']
            event = events.get(row.get('event_id'), {})
            start = _utc(receipt[1].get(str(row.get('event_id')))) if receipt else None
            verified = bool(receipt and event.get('status') == 'ok' and start and receipt[0] < start)
            status = ('unverified' if not verified else 'mismatch' if not math.isfinite(difference)
                      or abs(difference) > 1e-9 else 'ok')
            results.append({'market_key': row['market_key'], 'side': row['side'], 'status': status,
                            'sealed_model_prob': row['model_prob'], 'replayed_model_prob': actual,
                            'difference': difference})
        except (KeyError, TypeError, ValueError) as exc:
            results.append({'market_key': row.get('market_key'), 'status': 'error', 'error': str(exc)})
    # `status=ok` means mathematical replay matched, not identity/PIT proof.
    # Old seals have no such attestation and must remain explicitly unverified.
    for source, result in zip(seal['rows'], results):
        identity = source.get('identity_status', 'legacy_unverified')
        if 'identity_status' not in source and _legacy_identity_conflict(source):
            identity = 'conflict'
        result['source_identity_status'] = (identity if identity in
            ('consistent', 'conflict', 'unverified', 'legacy_unverified') else 'unverified')
        result['source_identity_verified'] = False
    return {'seal_id': seal_id, 'rows': results}
