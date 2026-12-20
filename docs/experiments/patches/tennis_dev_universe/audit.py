"""Sealed featured-census scope check plus synthetic universe design exercise.

Only the split metadata is read by CLI. No DB, outcomes, market data or
non-featured real rows are read. Synthetic assessment never grants eligibility.
"""
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import json
import sys

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills'))
from shared_wong_choi.learning_split import read_split

CUTOFF = '2026-12-01T00:00:00+00:00'
KEYS_HASH = '67fdb5158f8aa9667f3884d9093ab339f2f8d60d8c34649cff1f078faccc769c'
CONTROL = Path.home() / 'WongChoiData/WongChoiControl'


def inspect_split(control=CONTROL):
    split = read_split(control, 'tennis')
    keys = split.get('keys')
    if (split.get('keys_sha256') != KEYS_HASH or not isinstance(keys, list) or len(keys) != 216
            or len(set(keys)) != 216 or split.get('source_summary', {}).get('source') != 'featured_picks'
            or split['source_summary'].get('settlement_cutoff') != CUTOFF):
        raise ValueError('unexpected featured split')
    return {'sealed_featured_pick_ids': len(keys), 'identity_unit': 'featured_pick_id',
            'selection_scope': 'settled_nonvoid_featured_only', 'cutoff': CUTOFF,
            'complete_dev_match_universe_sealed': False, 'selection_bias_resolved': False,
            'pit_dataset_ready': False, 'screen_authorized': False,
            'blockers': ['full_dev_match_census_not_sealed', 'match_universe_completeness_unverified',
                         'nonfeatured_source_evidence_not_inspected', 'pit_and_derivations_unverified']}


def _utc(value):
    try:
        result = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if result.tzinfo is None or result.utcoffset() is None:
            raise ValueError('timezone required')
        return result.astimezone(timezone.utc)
    except (ValueError, AttributeError, TypeError) as exc:
        raise ValueError('invalid time') from exc


def synthetic_design(universe, evidence):
    """Exercise proposed constraints on caller-supplied synthetic data only.

    Strictly descriptive: no proof of independent clocks, completeness, labels,
    pricing history or derivation, and never authorizes downstream work.
    """
    counts = Counter()
    if not isinstance(universe, list) or not isinstance(evidence, list):
        raise ValueError('lists required')
    if len(universe) > 1000 or len(evidence) > 1000:
        raise ValueError('sample budget')
    if any(not isinstance(x, str) or not x or len(x) > 100 for x in universe):
        raise ValueError('invalid match identity')
    if len(set(universe)) != len(universe):
        raise ValueError('duplicate universe identity')
    allowed = set(universe)
    seen = set()
    for row in evidence:
        if not isinstance(row, dict) or row.get('match_id') not in allowed:
            raise ValueError('out-of-universe evidence')
        key = row['match_id']
        if key in seen:
            raise ValueError('duplicate match evidence')
        seen.add(key)
        try:
            capture, decision, kickoff = map(_utc, (row['raw_captured_at'], row['decision_at'], row['start_at']))
            if not capture < decision < kickoff < _utc(CUTOFF):
                counts['invalid_chronology'] += 1
                continue
            participants = row.get('participants')
            raw_participants = row.get('raw_participants')
            if (not isinstance(participants, list) or len(participants) != 2
                    or any(not isinstance(p, str) or not p for p in participants)
                    or len(set(participants)) != 2 or participants != raw_participants
                    or not row.get('event_id') or row.get('event_id') != row.get('raw_event_id')):
                counts['identity_unverified'] += 1
                continue
            counts['structurally_consistent'] += 1
        except (ValueError, KeyError, TypeError):
            counts['invalid_chronology'] += 1
    counts['evidence_missing'] = len(allowed - seen)
    return {'synthetic_universe_size': len(universe), 'counts': dict(sorted(counts.items())),
            'complete_dev_match_universe_sealed': False, 'pit_dataset_ready': False,
            'screen_authorized': False, 'selection_bias_resolved': False}


if __name__ == '__main__':
    print(json.dumps(inspect_split(), sort_keys=True, indent=2))
