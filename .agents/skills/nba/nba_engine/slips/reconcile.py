"""Offline shadow replay and comparison; never writes to the legacy sources."""
import argparse
from copy import deepcopy
from collections import Counter
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import sys
import tempfile

from . import adapters, ledger


def _ladbrokes_expected(folders):
    """Gather game tags and failure details from capture files and scheduler logs."""
    expected, failures = set(), {}
    decoder = json.JSONDecoder()
    for folder in folders:
        for path in folder.glob('Ladbrokes_Odds_*.json'):
            expected.add(path.stem.removeprefix('Ladbrokes_Odds_'))
        log = folder / 'Ladbrokes_Capture.log'
        if not log.is_file():
            continue
        text = log.read_text(encoding='utf-8')
        for line in range(len(text)):
            if text[line] != '{':
                continue
            try:
                entry, _ = decoder.raw_decode(text[line:])
            except ValueError:
                continue
            if not isinstance(entry, dict) or 'capture' not in entry:
                continue
            for section, lists, mappings in (
                (entry.get('capture'), ('written', 'existing', 'unmatched'), ('errors',)),
                (entry.get('paper_arm'), ('written', 'existing'), ('skipped',)),
            ):
                if not isinstance(section, dict):
                    continue
                for key in lists:
                    values = section.get(key, [])
                    if isinstance(values, list):
                        expected.update(tag for tag in values if isinstance(tag, str) and tag)
                        if key == 'unmatched':
                            failures.update({tag: 'unmatched' for tag in values if isinstance(tag, str) and tag})
                for key in mappings:
                    values = section.get(key, {})
                    if isinstance(values, dict):
                        expected.update(tag for tag in values if isinstance(tag, str) and tag)
                        failures.update(values)
    return expected, failures


def _production_games(folders):
    """Expected games = Sportsbet odds in the day's production snapshot (as nba_ladbrokes.main uses)."""
    games, found = set(), False
    for folder in folders:
        for manifest in folder.rglob('manifest.json'):
            try:
                role = json.loads(manifest.read_text(encoding='utf-8')).get('snapshot_role')
            except (OSError, ValueError, AttributeError):
                continue
            if role != 'production':
                continue
            found = True
            games.update(p.stem.removeprefix('Sportsbet_Odds_') for p in manifest.parent.glob('Sportsbet_Odds_*.json'))
    return games, found


def _legacy(day, cache_dir=None):
    repo = Path(__file__).resolve().parents[5]
    sys.path.insert(0, str(repo / 'Horse_Racing_Dashboard'))
    from backend.services.nba_tracking import export_tracking, _tracking_roots
    from nba_daily_auto import nba_bonus_sgm as bonus, nba_market_ledger
    tracking = export_tracking(repo, cache_dir=cache_dir, cards_only=True, target_date=day)
    reasons = []
    if not (nba_market_ledger.read_root() / 'ledger' / (day + '.jsonl')).is_file():
        reasons.append('market ledger source missing for day')
    if day >= '2026-12-09' and not bonus.RECORDS.is_file():
        reasons.append('Bet Return source file missing')
    if tracking.get('status') != 'valid' or day not in tracking.get('covered_dates', []):
        reasons.append('tracking source missing for day')
    reasons.extend(tracking.get('warnings', []))
    if day in tracking.get('ladbrokes_failed_days', []):
        reasons.append('ladbrokes source failed')
    if day >= tracking.get('ladbrokes_inception_date', '9999-12-31') and day not in tracking.get('ladbrokes_scanned_days', []):
        reasons.append('ladbrokes source not scanned for day')
    if (day >= tracking.get('ladbrokes_inception_date', '9999-12-31')
            and day not in tracking.get('ladbrokes_cleared_days', [])):
        folders = [folder for root in _tracking_roots(repo)
                   for folder in root.glob(day + ' NBA Analysis*') if folder.is_dir()]
        if not any(next(folder.glob('Ladbrokes_SGM_*.json'), None) for folder in folders):
            reasons.append('ladbrokes source files missing for day')
        expected, failures = _ladbrokes_expected(folders)
        production, found = _production_games(folders)
        if not found:
            reasons.append('ladbrokes production snapshot unavailable')
        expected.update(production)
        activity = [row for row in tracking.get('ladbrokes_activity', []) if row.get('day') == day]
        records = [row for row in tracking.get('ladbrokes_records', []) if row.get('day') == day]
        expected.update(row.get('game_tag') for row in activity + records if row.get('game_tag'))
        excluded = set(tracking.get('ladbrokes_excluded_ids', []))
        resolved = {row.get('game_tag') for row in records}
        resolved.update(row.get('game_tag') for row in activity if row.get('decision') == 'NO_BET')
        for tag in sorted(expected - resolved):
            if f'nba:{day}:{tag}:ladbrokes_sgm' in excluded:
                continue
            reasons.append(f'ladbrokes incomplete game {tag}: {failures.get(tag, "missing valid SGM result")}')
        if not expected:
            reasons.append('ladbrokes expected games unavailable')
    path = bonus.RECORDS
    cards = bonus.records(path) if path.exists() else []
    matching = [c for c in cards if c.get('target_date') == day]
    if day >= '2026-12-09' and not matching:
        reasons.append('Bet Return frozen card missing')
    if len(matching) > 1:
        reasons.append('duplicate Bet Return frozen cards')
    # The frozen cards must not receive settlement fields. Derive both the
    # outcome and the per-leg evidence from the same verified daily snapshot.
    rows = bonus.verified_rows(nba_market_ledger.read_root(), day) if matching else []
    settled = [{**deepcopy(pick), 'state': bonus.settle_pick(pick, rows)}
               for card in matching for pick in card.get('picks', [])
               if pick.get('target_date') == day]
    leg_results = {}
    for entry in rows:
        leg_results.setdefault(nba_market_ledger._leg_key(entry), entry)
    for pick in settled:
        for leg in pick.get('legs', []):
            key = nba_market_ledger._leg_key({**leg, 'game_tag': pick['game_tag'], 'target_date': day})
            result = leg_results.get(key, {})
            for field in ('outcome', 'actual'):
                if field in result:
                    leg[field] = result[field]
    groups = {'sgm': [r for r in tracking.get('records', []) if r.get('day') == day],
              'featured': [r for r in tracking.get('featured_records', []) if r.get('day') == day],
              'ladbrokes': ([r for r in tracking.get('ladbrokes_records', []) if r.get('day') == day]
                            + [r for r in tracking.get('ladbrokes_activity', [])
                               if r.get('day') == day and r.get('decision') == 'NO_BET']),
              'return': settled}
    return groups, reasons, matching


def _buckets(pairs):
    buckets = {}
    for decision, event in pairs:
        if decision['kind'] == 'return_card' or not event:
            continue
        source, outcome = decision['source'], event['source']
        key = '|'.join(str(x) for x in (decision['kind'], source.get('rule') or source.get('model_version') or 'legacy-unknown', source.get('book') or source.get('platform') or ('ladbrokes' if decision['kind'] == 'ladbrokes' else 'sportsbet')))
        bucket = buckets.setdefault(key, {'slips': 0, 'states': {}, 'bets': 0, 'wins': 0, 'stake': 0., 'profit': 0., 'roi': None})
        bucket['slips'] += 1
        state = outcome.get('state', 'unknown')
        bucket['states'][state] = bucket['states'].get(state, 0) + 1
        value = outcome.get('profit')
        if state in ('won', 'lost', 'one_miss') and isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
            stake = source.get('stake', 1)
            if not isinstance(stake, (int, float)) or isinstance(stake, bool) or not math.isfinite(stake):
                continue
            bucket['bets'] += 1
            bucket['wins'] += state == 'won'
            bucket['stake'] += stake
            bucket['profit'] += value
    for bucket in buckets.values():
        if bucket['stake']:
            bucket['roi'] = bucket['profit'] / bucket['stake']
    return buckets


def _raw_evidence(day):
    from backend.services.nba_tracking import _tracking_roots
    from nba_results_brief import archived_results, current_brief_bytes, observations, partial_index_marker
    repo = Path(__file__).resolve().parents[5]
    folders = [f for root in _tracking_roots(repo) for f in root.glob(day + ' NBA Analysis*') if f.is_dir()]
    name = 'Results_Brief_' + (date.fromisoformat(day) - timedelta(days=1)).isoformat() + '.json'
    paths = [f / name for f in folders]
    errors, availability = [], []
    raw = None
    if any(partial_index_marker(path).exists() for path in paths):
        errors.append('invalid or partial results brief')
    elif contents := [current_brief_bytes(p) for p in paths if p.is_file()]:
        if None in contents:
            errors.append('invalid or partial results brief')
        elif len({hashlib.sha256(x).hexdigest() for x in contents}) != 1:
            errors.append('conflicting results briefs')
        else:
            raw = contents[0]
            try:
                brief = json.loads(raw)
                if not isinstance(brief, dict) or brief.get('_version') != 'RESULTS_BRIEF_V1' or brief.get('index_partial'):
                    errors.append('invalid or partial results brief')
            except (ValueError, UnicodeDecodeError):
                errors.append('invalid results brief')
    else:
        errors.append('results brief missing')
    # 同 nba_tracking 用同一個 `nba_featured_availability.read()`：從未對過盤 = {}；
    # 讀唔到／壞條目／對過盤但正本唔見咗（.last 在）= 記 error，唔可以當冇收盤。
    auto = Path(__file__).resolve().parents[2] / 'nba_daily_auto'
    if str(auto) not in sys.path:
        sys.path.insert(0, str(auto))
    import nba_featured_availability
    for folder in folders:
        path = folder / nba_featured_availability.FILE
        def unavailable(path=path):
            errors.append(f'invalid availability: {path}')
        for tag, entry in nba_featured_availability.read(folder, on_unavailable=unavailable).items():
            if isinstance(entry, dict):
                availability.append({**entry, 'game_tag': tag})
    # Independent checks use raw source snapshots only, never ledger decisions.
    versions, observed_versions = {}, {}
    if raw is not None and not errors:
        try:
            for folder in folders:
                folder_versions = archived_results(folder)
                folder_observations = observations(folder)
                versions.update(folder_versions)
                for sha in folder_versions.keys() & folder_observations.keys():
                    at = folder_observations[sha]
                    if sha not in observed_versions or at < observed_versions[sha]:
                        observed_versions[sha] = at
            current = hashlib.sha256(raw).hexdigest()
            versions.pop(current, None)
            observed_versions.pop(current, None)
        except (OSError, ValueError) as exc:
            versions, observed_versions = {}, {}
            errors.append(f'invalid results archive: {type(exc).__name__}')
    return {'results_bytes': raw, 'results_sha256': hashlib.sha256(raw).hexdigest() if raw else None,
            'previous_results': versions, 'previous_observed_at': observed_versions,
            'observed_at': datetime.now(timezone.utc).isoformat(),
            'availability': availability}, errors


def reconcile(day, root, groups, incomplete=(), cards=(), *, independent=False, evidence=None, as_of=None, pending_only=False, evidence_failed=False):
    date.fromisoformat(day)
    expected, legacy_expected, conflicts = {}, {}, []
    missing_games = {reason.split(':', 1)[0].removeprefix('ladbrokes incomplete game ')
                     for reason in incomplete if reason.startswith('ladbrokes incomplete game ')}
    existing = {row['decision']['slip_id']: row['settlement']
                for row in ledger.project(root, day)} if pending_only else {}
    for kind, rows in groups.items():
        for row in rows:
            decision, event = adapters.adapt(kind, row)
            key = decision['slip_id']
            if key in expected:
                conflicts.append({'slip_id': key, 'reason': 'duplicate legacy slot'})
                continue
            legacy_expected[key] = (decision, event)
            previous = existing.get(key)
            if pending_only and (evidence_failed or (kind == 'ladbrokes' and row.get('game_tag') in missing_games)):
                if previous:
                    expected[key] = (decision, previous)
                continue
            if independent and decision['source'].get('decision') != 'NO_BET':
                from .settlement import settle
                new_event = settle(decision, evidence or {}, as_of or datetime.now(timezone.utc))
                old_source, new_source = event['source'], new_event['source']
                comparisons = [(field, old_source.get(field), new_source.get(field))
                               for field in ('state', 'profit', 'profit_bonus', 'profit_cash')
                               if field in old_source]
                old_legs, new_legs = old_source.get('legs') or [], new_source.get('legs') or []
                if len(old_legs) != len(new_legs):
                    comparisons.append(('legs.length', len(old_legs), len(new_legs)))
                for index, (old_leg, new_leg) in enumerate(zip(old_legs, new_legs)):
                    fields = {'sgm': {'state': 'state', 'actual': 'actual'},
                              'ladbrokes': {'state': 'state', 'actual': 'actual'},
                              'featured': {'state': 'state', 'actual': 'actual'},
                              'return': {'state': 'outcome', 'actual': 'actual'}}[kind]
                    for field, legacy_field in fields.items():
                        if kind == 'featured' and old_source.get('state') == new_source.get('state') == 'void':
                            continue
                        if legacy_field not in old_leg:
                            conflicts.append({'slip_id': key, 'kind': kind, 'game_tag': row.get('game_tag'),
                                              'field': f'legs[{index}].{field}', 'reason': 'legacy comparison field missing'})
                            continue
                        old_value = old_leg[legacy_field]
                        if kind == 'return' and field == 'state':
                            old_value = {'hit': 'won', 'miss': 'lost', 'void': 'void', 'unresolved': 'pending'}.get(old_value, old_value)
                        comparisons.append((f'legs[{index}].{field}', old_value, new_leg.get(field)))
                for field, old, new in comparisons:
                    if isinstance(old, (int, float)) and isinstance(new, (int, float)):
                        equal = math.isclose(old, new, rel_tol=0, abs_tol=1e-9)
                    else:
                        equal = old == new
                    if not equal:
                        conflicts.append({'slip_id': key, 'kind': kind, 'game_tag': row.get('game_tag'),
                                          'field': field, 'legacy': old, 'independent': new,
                                          'legs': new_legs})
                event = new_event
            expected[key] = (decision, event)
            previous_source = (previous or {}).get('source', {})
            if (pending_only and previous and previous_source.get('state') not in (None, 'pending')
                    and not any(leg.get('state') == 'pending' for leg in previous_source.get('legs', [])
                                if isinstance(leg, dict))):
                continue
            result = ledger.append_decision(root, decision)
            if result == 'conflict':
                conflicts.append({'slip_id': key, 'reason': 'decision hash conflict'})
                continue
            ledger.append_settlement(root, event)
    for card in cards:
        version = card.get('rule') or 'legacy-unknown'
        identity = ledger.slip_id(day, version, 'all', 'return:daily-card')
        decision = {'day': day, 'slip_id': identity, 'schema_version': 1,
                    'kind': 'return_card', 'legacy_id': None, 'tracking_kind': None,
                    'roi_scope': 'bet_return', 'source': card}
        event = {'day': day, 'slip_id': identity, 'source': {}}
        if identity in expected:
            conflicts.append({'slip_id': identity, 'reason': 'duplicate legacy card'})
            continue
        previous = existing.get(identity)
        if pending_only and (evidence_failed or previous):
            if previous:
                expected[identity] = (decision, previous)
            legacy_expected[identity] = (decision, event)
            continue
        expected[identity] = (decision, event)
        legacy_expected[identity] = (decision, event)
        if ledger.append_decision(root, decision) == 'conflict':
            conflicts.append({'slip_id': identity, 'reason': 'decision hash conflict'})
        else:
            ledger.append_settlement(root, event)
    projected = ledger.project(root, day)
    actual = {r['decision']['slip_id']: r for r in projected}
    differences = list(conflicts)
    for key, count in Counter(r['decision']['slip_id'] for r in projected).items():
        if count > 1:
            differences.append({'slip_id': key, 'reason': 'duplicate ledger decision'})
    for key in sorted(set(expected) | set(actual)):
        if key not in expected or key not in actual:
            differences.append({'slip_id': key, 'reason': 'missing or extra slip'})
            continue
        decision, event = expected[key]
        observed = actual[key]
        if (ledger.evidence_hash(decision) != ledger.evidence_hash(observed['decision'])
                or ledger.evidence_hash(observed['decision']) != observed['decision'].get('evidence_hash')):
            differences.append({'slip_id': key, 'reason': 'decision mismatch'})
        if (not observed['settlement'] or ledger.evidence_hash(event) != ledger.evidence_hash(observed['settlement'])
                or ledger.evidence_hash(observed['settlement']) != observed['settlement'].get('evidence_hash')):
            differences.append({'slip_id': key, 'reason': 'settlement mismatch'})
    legacy_buckets = _buckets(legacy_expected.values())
    projected_buckets = _buckets((value['decision'], value['settlement']) for value in actual.values())
    if legacy_buckets != projected_buckets:
        differences.append({'reason': 'daily strategy and book totals mismatch'})
    counts = {kind: dict(Counter(str(row.get('state', 'unknown')) for row in rows)) for kind, rows in groups.items()}
    report = {'day': day, 'status': 'incomplete' if incomplete else ('different' if differences else 'matched'),
              'incomplete': list(incomplete), 'differences': differences, 'difference_count': len(differences),
              'legacy_counts': {k: len(v) for k, v in groups.items()}, 'states': counts,
              'return_cards': len(cards), 'legacy_buckets': legacy_buckets, 'projected_buckets': projected_buckets}
    ledger.write_report(root, day, report)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--day', required=True, type=lambda x: date.fromisoformat(x).isoformat())
    parser.add_argument('--root', type=Path)
    parser.add_argument('--independent', action='store_true')
    parser.add_argument('--pending-only', action='store_true')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--dry-run', action='store_true')
    mode.add_argument('--write', action='store_true')
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory(prefix='nba-slips-reconcile-') as tmp:
        try:
            groups, incomplete, cards = _legacy(args.day, cache_dir=Path(tmp) / 'cache')
        except (OSError, ValueError, KeyError, TypeError) as exc:
            groups, cards = {}, []
            incomplete = [f'legacy source unavailable: {type(exc).__name__}: {exc}']
        evidence = None
        evidence_failed = False
        if args.independent:
            try:
                evidence, errors = _raw_evidence(args.day)
                incomplete.extend(errors)
                evidence_failed = bool(errors)
            except (OSError, ValueError, TypeError) as exc:
                incomplete.append(f'raw evidence unavailable: {type(exc).__name__}: {exc}')
                evidence_failed = True
        if not args.write:
            report = reconcile(args.day, tmp, groups, incomplete, cards, independent=args.independent, evidence=evidence, pending_only=args.pending_only, evidence_failed=evidence_failed)
        else:
            from nba_daily_auto import nba_market_ledger
            root = args.root or nba_market_ledger.ledger_root() / 'slips' / 'v1'
            print(f'write root: {root}', file=sys.stderr)
            report = reconcile(args.day, root, groups, incomplete, cards, independent=args.independent, evidence=evidence, pending_only=args.pending_only, evidence_failed=evidence_failed)
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0 if report['status'] == 'matched' else 1


if __name__ == '__main__':
    raise SystemExit(main())
