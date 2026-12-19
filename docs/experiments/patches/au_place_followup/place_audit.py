"""Isolated place settlement diagnostic; no production files or settlement writes.

The caller must independently verify forecast/source evidence and ledger
uniqueness. Booleans here are attestations, not proof checked by this module.
The output is not a correction, a verdict, or permission to update a ledger.
"""
from __future__ import annotations
import json
import re
import sys
import tempfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills/au_racing/au_wong_choi_auto/scripts'))
import au_benter_stage2 as stage2  # noqa: E402


def _result(reason, replay='not_run'):
    return {'reason': reason, 'live_replay_status': replay, 'source_proven_here': False,
            'forecast_proven_here': False, 'ledger_update_authorized': False}


def _replay(prediction, result):
    """Run deployed rule with a fresh isolated ledger, never returning names."""
    keys = ('day', 'meeting', 'race', 'arm', 'k', 'field', 'pi', 'f', 'p', 'coefficients')
    record = {key: prediction[key] for key in keys}
    with tempfile.TemporaryDirectory(prefix='au-place-synthetic-') as directory:
        root = Path(directory)
        pred_file, out_file = root / 'prediction.jsonl', root / 'result.jsonl'
        pred_file.write_text(json.dumps(record, allow_nan=False) + '\n', encoding='utf-8')
        stage2._settle_places(record['day'], root / record['meeting'], {},
                              {record['race']: result}, pred_file, out_file)
        lines = out_file.read_text(encoding='utf-8').splitlines()
        if len(lines) != 1:
            raise ValueError('unexpected replay count')
        value = json.loads(lines[0]).get('status')
        if value not in ('matched', 'void', 'settle_error'):
            raise ValueError('unexpected replay status')
        return value


def classify(prediction, existing, result, evidence):
    """Classify one caller-supplied race and replay where evidence is attested.

    `existing` is None or a single status record for this key; caller must
    attest no duplicate records. `result` uses the deployed core loader's
    single-race shape. `evidence` contains day/meeting/race, SHA-256 strings,
    forecast_verified/source_verified/unique_ledger booleans and late_scratch
    as 'none', 'present', or 'unknown'. No file/network reader is provided.
    """
    try:
        if not all(isinstance(x, dict) for x in (prediction, evidence)):
            return _result('malformed_input')
        day, meeting, race, arm, k = (prediction.get(x) for x in ('day', 'meeting', 'race', 'arm', 'k'))
        if (not isinstance(day, str) or date.fromisoformat(day).isoformat() != day
                or not isinstance(meeting, str) or not meeting or Path(meeting).name != meeting
                or meeting in ('.', '..') or type(race) is not int or race < 1
                or arm != 'sb_place_early' or type(k) is not int or k not in (2, 3)):
            return _result('invalid_prediction_identity')
        if any(evidence.get(key) != prediction.get(key) for key in ('day', 'meeting', 'race')):
            return _result('evidence_identity_mismatch')
        if evidence.get('unique_ledger') is not True:
            return _result('ledger_uniqueness_unknown')
        if existing is not None:
            if not isinstance(existing, dict) or any(existing.get(key) != prediction.get(key)
                    for key in ('day', 'meeting', 'race', 'arm')):
                return _result('ledger_identity_mismatch')
            if existing.get('status') != 'settle_error':
                return _result('existing_not_settle_error')
        if evidence.get('forecast_verified') is not True or not re.fullmatch(r'[0-9a-f]{64}', str(evidence.get('forecast_sha256') or '')):
            return _result('forecast_evidence_unverified')
        if result is None:
            return _result('result_missing')
        if evidence.get('source_verified') is not True or not re.fullmatch(r'[0-9a-f]{64}', str(evidence.get('source_sha256') or '')):
            return _result('source_evidence_unverified')
        if not isinstance(result, dict) or not isinstance(result.get('results'), list):
            return _result('result_malformed')
        field, pi = prediction.get('field'), prediction.get('pi')
        if (not isinstance(field, dict) or not field or not isinstance(pi, dict)
                or len(field) != len(pi) or set(field.values()) != set(pi)
                or any(not isinstance(n, str) or not n or not isinstance(v, str) or not v for n, v in field.items())
                or len(set(stage2.normalise_name(v) for v in field.values())) != len(field)):
            return _result('prediction_field_invalid')
        # Validate probabilities by feeding the live rule a fabricated complete
        # matching result. It is a control input only, never a real result.
        control = {'results': [{'horse_no': n, 'horse_name': name, 'placing': i}
                               for i, (n, name) in enumerate(field.items(), 1)]}
        if _replay(prediction, control) != 'matched':
            return _result('prediction_probability_or_schema_invalid')
        rows = result['results']
        if not rows:
            return _result('result_empty')
        if any(not isinstance(row, dict) for row in rows):
            return _result('result_malformed')
        counts = {number: [r for r in rows if str(r.get('horse_no')) == number] for number in field}
        if any(not hits for hits in counts.values()):
            # Withdrawals are checked below before declaring a missing runner.
            scratch_numbers = {str(n) for n in (result.get('scratched_horse_numbers') or [])}
            scratch_names = {stage2.normalise_name(str(n)) for n in (result.get('scratched_horse_names') or [])}
            if not any(n in scratch_numbers or stage2.normalise_name(name) in scratch_names for n, name in field.items()):
                return _result('runner_missing')
        if any(len(hits) > 1 for hits in counts.values()):
            return _result('runner_duplicate')
        if any(hits and stage2.normalise_name(str(hits[0].get('horse_name') or '')) != stage2.normalise_name(field[n])
               for n, hits in counts.items()):
            return _result('runner_identity_mismatch')
        live_status = _replay(prediction, result)
        if live_status == 'void':
            return _result('withdrawal', live_status)
        late = evidence.get('late_scratch')
        if late == 'present':
            return _result('late_scratch_requires_review', live_status)
        if late != 'none':
            return _result('late_scratch_unknown', live_status)
        if live_status == 'settle_error':
            return _result('podium_or_result_incomplete', live_status)
        return _result('replay_matched_caller_attested', live_status)
    except (ValueError, TypeError, KeyError, OSError, OverflowError, AttributeError):
        return _result('input_or_replay_error')
