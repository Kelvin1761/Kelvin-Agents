"""Read-only AU dev snapshot identity inventory; no results or betting files."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
from itertools import islice
from pathlib import Path
import re
import sys
import tempfile

REPO = Path(__file__).resolve().parents[4]
for p in (REPO, REPO / '.agents/skills/au_racing/au_wong_choi_auto/scripts',
          REPO / '.agents/skills/shared_racing/race_reflector/scripts'):
    sys.path.insert(0, str(p))
from inventory import load
from wongchoi_paths import prediction_snapshot_dir, SnapshotArchiveOffline
import unified_reflector_core as core
from au_sectional_audit import Seal, _json, _time, _unique, _registered
from shared_wong_choi.evidence import EvidenceConflictError
from shared_wong_choi.immutable_snapshot import bounded_regular_read


def seal_manifest(meeting, folder):
    """Validate manifest identity/content signature; receipt is not checked here."""
    path = folder / 'manifest.json'
    if folder.is_symlink() or path.is_symlink():
        raise ValueError('symlink')
    meta = _json(bounded_regular_read(path))
    if meta.get('domain') != 'au' or meta.get('event_id') != meeting.name or meta.get('append_only') is not True or meta.get('schema_version') != 'wong-choi-prediction-snapshot/v1':
        raise ValueError('identity')
    signature = hashlib.sha256(json.dumps({'files':meta['files'], 'recommendations':meta['recommendations']}, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
    created = _time(meta['created_at'])
    complete = _time(meta['sealed_completed_at']) if 'sealed_completed_at' in meta else None
    if signature != meta.get('signature') or (complete and complete < created) or folder.name != created.strftime('%Y%m%dT%H%M%S.%f%z') + '-' + signature[:12]:
        raise ValueError('signature or clock')
    files = _unique([(item['name'], item) for item in meta['files']])
    if any(not n or n in ('.','..') or Path(n).name != n for n in files):
        raise ValueError('unsafe name')
    return Seal(folder, created, complete, files)


def names_match(rows, predicted):
    def norm(x):
        return ' '.join(x.casefold().split()) if isinstance(x,str) else ''
    expected = {(r.get('n'),norm(r.get('name'))) for r in rows}
    actual = {(r.get('horse_no'),norm(r.get('horse_name'))) for r in predicted}
    return bool(expected) and len(expected) == len(rows) and len(actual) == len(predicted) and expected == actual


def audit(races, root, overflow_only=False):
    grouped = defaultdict(list)
    for race in races:
        grouped[race['meeting']].append(race)
    c = Counter(dev_meetings=len(grouped), dev_races=len(races), dev_runners=sum(len(r['rows']) for r in races))
    for meeting_name, group in grouped.items():
        if not re.fullmatch(r'\d{4}-\d\d-\d\d [^/]+ Race 1-\d+', meeting_name):
            c['invalid_meeting_name'] += 1
            continue
        options = [root / 'Archive' / meeting_name, root / meeting_name]
        existing = [p for p in options if p.is_dir()]
        if len(existing) != 1:
            c['meeting_missing_or_ambiguous'] += 1
            c['races_meeting_missing_or_ambiguous'] += len(group)
            continue
        meeting = existing[0]
        try:
            roots = [prediction_snapshot_dir(meeting, name) for name in core.SNAPSHOT_DIRS]
            # High-volume histories are isolated from this lightweight scan.
            overflow = any(p.is_dir() and len(list(islice(p.iterdir(), 17))) > 16 for p in roots)
            if overflow and not overflow_only:
                c['snapshot_inventory_over_budget'] += 1
                c['races_snapshot_inventory_over_budget'] += len(group)
                continue
            if overflow_only and not overflow:
                c['not_overflow_not_retried'] += 1
                c['races_not_overflow_not_retried'] += len(group)
                continue
            snap, created, cutoff = core.select_prerace_snapshot(meeting, 'au')
        except SnapshotArchiveOffline:
            c['snapshot_archive_offline'] += 1
            c['races_snapshot_archive_offline'] += len(group)
            continue
        except (OSError, ValueError, TypeError):
            c['snapshot_selection_error'] += 1
            c['races_snapshot_selection_error'] += len(group)
            continue
        if snap is None:
            c['no_canonical_snapshot'] += 1
            c['races_no_canonical_snapshot'] += len(group)
            continue
        c['canonical_snapshot_selected'] += 1
        try:
            seal = seal_manifest(meeting, snap)
            if seal.created != created:
                raise ValueError('selection race')
        except (OSError, ValueError, TypeError, KeyError):
            c['invalid_manifest'] += 1
            c['races_invalid_manifest'] += len(group)
            continue
        c['coherent_manifest'] += 1
        try:
            raw_manifest = bounded_regular_read(snap / 'manifest.json')
            _registered(meeting, snap / 'manifest.json', raw_manifest, created)
            receipt = True
            c['registered_receipt_meetings'] += 1
        except FileNotFoundError:
            receipt = False
            c['receipt_missing_meetings'] += 1
        except (OSError, ValueError, KeyError, TypeError, EvidenceConflictError):
            receipt = False
            c['receipt_invalid_meetings'] += 1
        try:
            starts = _json(bounded_regular_read(meeting / 'Race_Start_Times.json')).get('races') or {}
        except (OSError, ValueError, TypeError, AttributeError):
            starts = {}
        if seal.completed is None:
            c['completion_missing'] += 1
        elif seal.completed >= cutoff:
            c['completion_not_before_1130'] += 1
        else:
            c['completion_before_1130'] += 1
        # Only read selected race score CSV bytes after per-file verification.
        for race in group:
            rn = race['race']
            if receipt:
                c['registered_receipt_races'] += 1
                if created < cutoff:
                    c['receipt_created_before_1130_races'] += 1
                if seal.completed is not None and seal.completed < cutoff:
                    c['receipt_completion_before_1130_races'] += 1
            try:
                start = float(starts[str(rn)])
                if not 0 < start < 1e11:
                    raise ValueError('invalid start')
                post = datetime.fromtimestamp(start, timezone.utc)
                from zoneinfo import ZoneInfo
                if post.astimezone(ZoneInfo('Australia/Sydney')).date().isoformat() != race['date']:
                    raise ValueError('wrong race date')
                c['race_start_timestamp_present'] += 1
                if receipt and created < post:
                    c['receipt_created_before_advertised_start_races'] += 1
                if receipt and seal.completed is not None and seal.completed < post:
                    c['receipt_completion_before_advertised_start_races'] += 1
            except (KeyError, TypeError, ValueError, OverflowError, OSError):
                c['race_start_timestamp_missing_or_invalid'] += 1
            name = f'Race_{rn}_Auto_Scoring.csv'
            if name not in seal.files:
                c['race_score_missing_manifest'] += 1
                continue
            try:
                raw = seal.verified(name)
                # Parse the exact bytes checked against the manifest.
                with tempfile.TemporaryDirectory(prefix='au-dev-snapshot-') as temp:
                    path = Path(temp) / name
                    path.write_bytes(raw)
                    preds = core.prediction_rows_from_csvs([path]).get(rn, [])
            except (OSError, ValueError, TypeError, KeyError):
                c['race_score_invalid'] += 1
                continue
            c['race_score_verified'] += 1
            if names_match(race['rows'], preds):
                c['race_exact_name_number_match'] += 1
                c['matched_runners'] += len(preds)
            else:
                c['race_field_mismatch'] += 1
    c['proven_actual_prestart_races'] = 0
    return dict(sorted(c.items()))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--dev', required=True)
    p.add_argument('--au-root', required=True)
    p.add_argument('--overflow-only', action='store_true')
    a = p.parse_args()
    print(json.dumps(audit(load(a.dev), Path(a.au_root), a.overflow_only), indent=2, sort_keys=True))

if __name__ == '__main__':
    main()
