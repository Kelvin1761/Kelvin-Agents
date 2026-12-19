"""Read one selected daily manifest and return bounded, anonymous source codes.

No I/O, no health verdict, no recovery decision. `observed_at` is local parser
observation, not independently verified upstream capture or publication time.
"""
from datetime import date, datetime, timezone

_MAX_ITEMS = 64
_MAX_COUNT = 10_000_000
_SOURCE = 'tennisexplorer_history'


def _instant(value):
    if not isinstance(value, str) or len(value) > 64:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return parsed.astimezone(timezone.utc) if parsed.tzinfo is not None else None
    except ValueError:
        return None


def _date(value):
    try:
        return isinstance(value, str) and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _output(code, rows=None, skipped=None):
    return {'code': code, 'parsed_rows': rows, 'parse_skipped': skipped,
            'capture_time': 'not_proven',
            'coverage_proven': False, 'independent_persistence_proven': False}


def _lookup_summary(observations, day, start, end):
    """Keep only the five entries from one provider attempt, with exact date roles."""
    from datetime import timedelta
    sources = ('composite_results', 'other_provider_results',
               'tennismylife_results', 'tennisexplorer_results')
    rows = [o for o in observations if isinstance(o, dict) and o.get('source') in sources]
    if len(rows) != 5:
        return None
    when = _instant(rows[0].get('observed_at'))
    if when is None or not start <= when <= end:
        return None
    raw = {'target_date': day}
    for o in rows:
        src, role = o['source'], o.get('date_role')
        if o.get('target_date') != day or _instant(o.get('observed_at')) != when:
            return None
        if src in sources[:2]:
            if (raw.setdefault('provider', src) != src or role not in ('target', 'previous', 'next')
                    or role in raw):
                return None
            offset = {'target': 0, 'previous': -1, 'next': 1}[role]
            if (date.fromisoformat(day) + timedelta(days=offset)).isoformat() != o.get('date'):
                return None
            raw[role] = o
        else:
            if src in raw or role != 'target' or o.get('date') != day:
                return None
            raw[src] = o.get('state')
            if src == 'tennisexplorer_results' and 'parse_skipped' in o:
                raw['result_rows_skipped'] = o['parse_skipped']
    from shared_wong_choi.daily_data_health import tennis_lookup_summary
    return tennis_lookup_summary(raw, day)


def inspect_manifest(manifest, *, run_start, run_end, day, review_day, source, now):
    """Inspect exactly one selected manifest; caller provides its run window.

    Output says only what the producer recorded, not whether data is complete
    or self-repair should be marked successful.
    """
    if source != _SOURCE or not _date(day) or not _date(review_day):
        return _output('invalid_scope')
    start, end, current = _instant(run_start), _instant(run_end), _instant(now)
    if not start or not end or not current or not start <= end <= current:
        return _output('invalid_run_window')
    if not isinstance(manifest, dict) or manifest.get('domain') != 'tennis' or manifest.get('target_date') != day:
        return _output('invalid_manifest_scope')
    if not isinstance(manifest.get('run_id'), str) or not manifest['run_id'] or len(manifest['run_id']) > 256:
        return _output('invalid_manifest_scope')
    if _instant(manifest.get('started_at')) != start or _instant(manifest.get('completed_at')) != end:
        return _output('run_window_mismatch')
    operations = manifest.get('operations')
    if not isinstance(operations, list) or len(operations) > _MAX_ITEMS:
        return _output('legacy_unverified')
    reviews = []
    for operation in operations:
        if not isinstance(operation, dict):
            return _output('invalid_manifest')
        detail = operation.get('detail')
        payload = detail.get('source_payload') if isinstance(detail, dict) else None
        if not isinstance(payload, dict):
            continue
        analyses = payload.get('source_analyses')
        if analyses is None:
            continue
        if not isinstance(analyses, list) or len(analyses) > _MAX_ITEMS:
            return _output('invalid_manifest')
        reviews.extend(a for a in analyses if isinstance(a, dict) and a.get('stage') == 'review' and a.get('date') == review_day)
    if not reviews:
        return _output('legacy_unverified')
    if len(reviews) != 1:
        return _output('ambiguous_review')
    review = reviews[0]
    errors = review.get('errors')
    if (not isinstance(errors, list) or len(errors) > _MAX_ITEMS
            or type(review.get('error_count')) is not int or review['error_count'] != len(errors)):
        return _output('invalid_manifest')
    relevant_errors = [e for e in errors if isinstance(e, dict) and e.get('source') == source
                       and e.get('date', review_day) == review_day]
    observations = review.get('source_observations')
    if observations is None:
        return _output('legacy_unverified')
    if not isinstance(observations, list) or len(observations) > _MAX_ITEMS:
        return _output('invalid_observation')
    summary = _history_summary(observations, source, review_day, start, end, relevant_errors, review)
    try:
        lookup = _lookup_summary(observations, review_day, start, end)
    except (ValueError, TypeError, OverflowError, ImportError):
        lookup = None
    if lookup:
        summary['lookup'] = lookup
    return summary


def _history_summary(observations, source, review_day, start, end, relevant_errors, review):
    matches = [o for o in observations if isinstance(o, dict) and o.get('source') == source and o.get('date') == review_day]
    if not matches:
        return _output('legacy_unverified')
    if len(matches) != 1:
        return _output('ambiguous_observation')
    o = matches[0]
    observed_text = o.get('observed_at')
    observed = _instant(observed_text)
    try:
        raw_observed = datetime.fromisoformat(observed_text.replace('Z', '+00:00'))
    except (ValueError, AttributeError):
        raw_observed = None
    if not observed or not raw_observed or raw_observed.utcoffset() != timezone.utc.utcoffset(None) or not start <= observed <= end:
        return _output('invalid_observation_time')
    identity, passed, state, ingestion, warning = (o.get(k) for k in
        ('source_identity', 'parser_passed', 'parser_state', 'ingestion_state', 'warning'))
    rows, skipped = o.get('parsed_rows'), o.get('parse_skipped')
    if type(warning) is not bool:
        return _output('invalid_observation')
    if passed is True:
        if ingestion == 'failed_during_store':
            if (warning and relevant_errors and o.get('source_error_code') == 'ingestion_error'
                    and identity == 'requested_url_checked' and type(rows) is int and 0 <= rows <= _MAX_COUNT
                    and type(skipped) is int and 0 <= skipped <= _MAX_COUNT
                    and state == ('nonempty' if rows else 'empty_unconfirmed')):
                return _output('history_store_failed', rows, skipped)
            return _output('invalid_observation')
        if relevant_errors:
            return _output('conflicting_observation')
        if (identity != 'requested_url_checked' or ingestion != 'completed'
                or type(rows) is not int or not 0 <= rows <= _MAX_COUNT
                or type(skipped) is not int or not 0 <= skipped <= _MAX_COUNT
                or state != ('nonempty' if rows else 'empty_unconfirmed')
                or (not rows or skipped) and not warning):
            return _output('invalid_observation')
        if not rows:
            return _output('no_parsed_rows' if skipped else 'empty_unconfirmed', rows, skipped)
        return _output('source_warning' if warning else 'history_store_completed_nonempty', rows, skipped)
    if passed is False:
        if not relevant_errors:
            return _output('conflicting_observation')
        if (identity != 'requested_url_checked' or state != 'failed' or ingestion != 'failed_before_store'
                or not warning or rows is not None or skipped is not None):
            return _output('invalid_observation')
        return _output('parser_failed')
    if passed is not None or rows is not None or skipped is not None or not warning:
        return _output('invalid_observation')
    if (state, ingestion, identity) not in {
        ('not_reached', 'failed_before_store', 'unconfirmed'),
        ('unknown', 'failed_unknown_phase', 'unconfirmed'),
    }:
        return _output('invalid_observation')
    if not relevant_errors:
        return _output('conflicting_observation')
    if state == 'not_reached':
        code = o.get('source_error_code')
        if isinstance(code, str):
            cause = {'cross_host_redirect': 'redirect_detected', 'layout_missing': 'parser_failed',
                     'transport_error': 'connection_failed', 'http_status': 'http_failed'}.get(code)
            if cause:
                return _output(cause)
    # Existing error text is read only to recognise the provider's exact known
    # redirect exception prefix; it is never copied into the output.
    errors = review.get('errors')
    if isinstance(errors, list) and len(errors) <= _MAX_ITEMS:
        for error in errors:
            if not isinstance(error, dict) or error.get('source') != source or error.get('date') != review_day:
                continue
            message = error.get('error')
            if (error.get('phase') == 'fetch' and isinstance(message, str)
                    and message.startswith('SourceLayoutChanged: TennisExplorer redirected to ')):
                return _output('redirect_detected')
    return _output('source_failure_before_parser' if state == 'not_reached' else 'ingestion_failure_unknown_phase')


def _pricing_summary(manifest, day, now):
    """One D+1 analysis in the D 18:00 daily attempt, never another run."""
    from datetime import timedelta
    from shared_wong_choi.daily_data_health import tennis_pricing_summary
    start, end, current = (_instant(manifest.get('started_at')),
                           _instant(manifest.get('completed_at')), _instant(now))
    if not start or not end or not current or not start <= end <= current:
        return None
    operations = manifest.get('operations')
    if not isinstance(operations, list) or len(operations) > _MAX_ITEMS:
        return None
    target = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
    selected = []
    for op in operations:
        if not isinstance(op, dict):
            return None
        detail = op.get('detail')
        payload = detail.get('source_payload') if isinstance(detail, dict) else None
        if not isinstance(payload, dict):
            continue
        analyses = payload.get('source_analyses', [])
        if not isinstance(analyses, list) or len(analyses) > _MAX_ITEMS:
            return None
        for item in analyses:
            if not isinstance(item, dict):
                return None
            if item.get('date') == target and item.get('stage') in (None, 'analysis'):
                selected.append(item)
    if len(selected) != 1 or not isinstance(selected[0].get('imports'), dict):
        return None
    imports = selected[0]['imports']
    return tennis_pricing_summary({'match_date': target,
                                   'priced_serve_freshness': imports.get('priced_serve_freshness'),
                                   'market_coverage': imports.get('market_coverage')}, target)


def inspect_selected_path(path, *, day, review_day, source, now, directory=False, enforce_daily_slot=False):
    """Read one explicitly selected attempt or a single-attempt slot directory.

    Uses the control-plane identity/path contract; no discovery outside the
    selected directory. Any ambiguity or identity mismatch fails closed.
    """
    import json
    import os
    import re
    import stat
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / 'skills'
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from shared_wong_choi.contracts import Domain, RunIdentity
    from shared_wong_choi.control import SCHEMA_VERSION, manifest_path

    if not _date(day) or not _date(review_day) or source != _SOURCE:
        return _output('invalid_scope')
    try:
        selected = Path(path).absolute()
        if directory:
            if selected.is_symlink():
                return _output('invalid_selection')
            if not selected.exists():
                return _output('missing_selection')
            if not selected.is_dir():
                return _output('invalid_selection')
            # Enumerate only attempt candidates, bounded, and refuse retries.
            candidates = []
            for index, item in enumerate(selected.iterdir()):
                if index >= 256:
                    return _output('ambiguous_selection')
                if item.name.startswith('attempt-'):
                    candidates.append(item)
                    if len(candidates) > 1:
                        return _output('ambiguous_selection')
            if not candidates:
                return _output('missing_selection')
            selected = candidates[0]
        if not re.fullmatch(r'attempt-[1-9][0-9]*\.json', selected.name):
            return _output('invalid_selection')
        # Reject symlinks throughout the run index, including the runs root.
        if any(p.is_symlink() for p in (selected, *list(selected.parents)[:5])):
            return _output('invalid_selection')
        fd = os.open(str(selected), os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size > 1024 * 1024:
                return _output('invalid_selection')
            with os.fdopen(fd, 'rb', closefd=False) as stream:
                raw = stream.read(1024 * 1024 + 1)
                final_info = os.fstat(fd)
                if (info.st_size, info.st_mtime_ns, info.st_ino) != (final_info.st_size, final_info.st_mtime_ns, final_info.st_ino):
                    return _output('invalid_selection')
        finally:
            os.close(fd)
        if len(raw) > 1024 * 1024:
            return _output('invalid_selection')
        def unique_pairs(pairs):
            out = {}
            for key, value in pairs:
                if key in out:
                    raise ValueError('duplicate JSON key')
                out[key] = value
            return out
        payload = json.loads(raw, object_pairs_hook=unique_pairs)
        if not isinstance(payload, dict) or payload.get('schema_version') != SCHEMA_VERSION:
            return _output('invalid_manifest')
        slot, attempt = payload.get('scheduled_slot'), payload.get('attempt')
        if (not isinstance(slot, str) or not slot or len(slot) > 128
                or type(attempt) is not int or not 1 <= attempt <= 999999):
            return _output('invalid_manifest')
        identity = RunIdentity(domain=Domain.TENNIS, mode='daily', target_date=date.fromisoformat(day),
                               scheduled_slot=slot, attempt=attempt)
        if (payload.get('domain') != 'tennis' or payload.get('mode') != 'daily'
                or payload.get('target_date') != day or payload.get('idempotency_key') != identity.idempotency_key
                or payload.get('run_id') != identity.run_id or selected.parents[4].name != 'runs'
                or selected != manifest_path(selected.parents[4], identity)):
            return _output('identity_mismatch')
        if enforce_daily_slot:
            from zoneinfo import ZoneInfo
            start = _instant(payload.get('started_at'))
            if start is None:
                return _output('invalid_run_window')
            local_start = start.astimezone(ZoneInfo('Australia/Sydney'))
            if local_start.date().isoformat() != day or (local_start.hour, local_start.minute) < (18, 0):
                return _output('outside_scheduled_day')
        summary = inspect_manifest(payload, run_start=payload.get('started_at'), run_end=payload.get('completed_at'),
                                   day=day, review_day=review_day, source=source, now=now)
        if enforce_daily_slot:
            pricing = _pricing_summary(payload, day, now)
            if pricing:
                summary['pricing'] = pricing
        return summary
    except (OSError, ValueError, TypeError, UnicodeError, IndexError, RecursionError):
        return _output('invalid_selection')


def audit_previous_daily(control_root, now):
    """Audit Sydney D-1 daily / D-2 review from one explicit control root.

    No replay, writes or network. Independent control-result evidence lives
    outside this root in the configured launchd stdout, so this API cannot
    certify current-run evidence and always reports it as unverified.
    """
    import math
    from datetime import timedelta
    from pathlib import Path
    from zoneinfo import ZoneInfo

    try:
        if isinstance(now, datetime):
            if now.tzinfo is None or now.utcoffset() is None:
                raise ValueError('missing timezone')
            instant = now.astimezone(timezone.utc)
        elif type(now) in (int, float) and math.isfinite(now):
            instant = datetime.fromtimestamp(now, timezone.utc)
        else:
            raise ValueError('invalid now')
        current_day = instant.astimezone(ZoneInfo('Australia/Sydney')).date()
        run_day = (current_day - timedelta(days=1)).isoformat()
        review_day = (current_day - timedelta(days=2)).isoformat()
        root = Path(control_root).absolute()
        slot = root / 'runs' / 'tennis' / run_day / 'daily' / '18%3A00'
        observation = inspect_selected_path(slot, day=run_day, review_day=review_day,
            source=_SOURCE, now=instant.isoformat(), directory=True, enforce_daily_slot=True)
        return {**observation, 'run_day': run_day, 'review_day': review_day,
                'current_run_evidence': 'unverified', 'automatic_alert': False}
    except (ValueError, TypeError, OverflowError, OSError):
        return {**_output('invalid_clock_or_root'), 'run_day': None, 'review_day': None,
                'current_run_evidence': 'unverified', 'automatic_alert': False}


def main(argv=None):
    import argparse
    import json
    parser = argparse.ArgumentParser(description='Read one explicitly selected tennis daily attempt (no changes).')
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument('--manifest', help='explicit attempt JSON')
    selection.add_argument('--directory', help='explicit single-attempt slot directory')
    parser.add_argument('--day', required=True, help='manifest target date YYYY-MM-DD')
    parser.add_argument('--review-day', required=True, help='explicit review date YYYY-MM-DD')
    parser.add_argument('--source', default=_SOURCE, choices=[_SOURCE])
    parser.add_argument('--now', help='timezone-aware ISO timestamp; defaults to current UTC')
    args = parser.parse_args(argv)
    result = inspect_selected_path(args.manifest or args.directory, day=args.day,
        review_day=args.review_day, source=args.source,
        now=args.now or datetime.now(timezone.utc).isoformat(), directory=bool(args.directory))
    print(json.dumps({'day': args.day if _date(args.day) else None,
                      'review_day': args.review_day if _date(args.review_day) else None,
                      **result}, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
