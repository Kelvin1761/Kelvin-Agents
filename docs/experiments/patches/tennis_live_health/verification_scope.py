"""Synthetic, read-only incident evidence classifier; never changes verification.

Manifest negative evidence follows current tennis source_analyses structure.
Positive evidence is a PROPOSED input contract, not produced by current daily.
Returns aggregate reason codes only. Caller supplies all inputs; no I/O.
"""
from datetime import datetime, timezone


def _time(value):
    if not isinstance(value, str):
        return None
    try:
        out = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return out.astimezone(timezone.utc) if out.tzinfo is not None else None
    except ValueError:
        return None


def classify(manifest, freshness, deployed_at, *, target_date, source, evidence=()):
    """Classify one run/target/source. Positive input is hypothetical evidence.

    `evidence` items must bind to this run_id, target_date and source and carry
    aware observed_at plus explicit provenance flags. No raw messages returned.
    """
    result = lambda state, reason: {'state': state, 'reason': reason}
    if not isinstance(manifest, dict) or not isinstance(freshness, dict):
        return result('unknown', 'missing_manifest')
    started, completed, deployed = map(_time, (manifest.get('started_at'), manifest.get('completed_at'), deployed_at))
    if not all((started, completed, deployed)) or completed < started:
        return result('unknown', 'invalid_run_clock')
    if started < deployed:
        return result('unknown', 'pre_deployment_run')
    if freshness.get('current_run_evidence') is not True or freshness.get('fresh_manifest') is not True:
        return result('unknown', 'not_current_fresh_run')
    if manifest.get('state') not in ('succeeded', 'ok', 'complete', 'completed') or freshness.get('last_exit') != 0:
        return result('unknown', 'run_not_successful')
    run_id = manifest.get('run_id')
    if not isinstance(run_id, str) or not run_id:
        return result('unknown', 'missing_run_identity')
    operations = manifest.get('operations')
    if not isinstance(operations, list):
        return result('unknown', 'missing_operations')
    matched_review = False
    for operation in operations:
        if not isinstance(operation, dict):
            continue
        detail = operation.get('detail')
        payload = detail.get('source_payload') if isinstance(detail, dict) else None
        if not isinstance(payload, dict):
            continue
        analyses = payload.get('source_analyses')
        if not isinstance(analyses, list):
            continue
        for analysis in analyses:
            if not isinstance(analysis, dict) or analysis.get('date') != target_date or analysis.get('stage') != 'review':
                continue
            matched_review = True
            errors = analysis.get('errors')
            if not isinstance(errors, list) or type(analysis.get('error_count')) is not int or analysis['error_count'] != len(errors):
                return result('unknown', 'unattributed_review_errors')
            for entry in errors:
                if not isinstance(entry, dict) or not isinstance(entry.get('source'), str):
                    return result('unknown', 'unattributed_review_errors')
                if entry['source'] == source:
                    return result('blocked', 'target_source_error')
            warnings = analysis.get('warnings', [])
            warning_count = analysis.get("warning_count", len(warnings) if isinstance(warnings, list) else None)
            if not isinstance(warnings, list) or type(warning_count) is not int or warning_count != len(warnings):
                return result('unknown', 'unattributed_review_warnings')
            for entry in warnings:
                if not isinstance(entry, dict) or not isinstance(entry.get('source'), str):
                    return result('unknown', 'unattributed_review_warnings')
                if entry['source'] == source:
                    return result('blocked', 'target_source_warning')
    if not matched_review:
        return result('unknown', 'target_review_missing')
    if not isinstance(evidence, (list, tuple)):
        return result('unknown', 'malformed_evidence')
    matches = []
    for item in evidence:
        if not isinstance(item, dict) or item.get('run_id') != run_id or item.get('date') != target_date or item.get('source') != source:
            continue
        observed = _time(item.get('observed_at'))
        if observed is None or not started <= observed <= completed:
            return result('unknown', 'evidence_outside_run')
        matches.append((observed, item))
    if not matches:
        return result('unknown', 'source_success_evidence_missing')
    matches.sort(key=lambda pair: pair[0])
    if len(matches) > 1 and matches[-1][0] == matches[-2][0]:
        return result('unknown', 'retry_order_ambiguous')
    latest = matches[-1][1]
    if latest.get('outcome') == 'error':
        return result('blocked', 'latest_source_error')
    if (latest.get('outcome') == 'validated_data' and latest.get('source_validated') is True
            and type(latest.get('valid_rows')) is int and latest['valid_rows'] > 0
            and latest.get('source_identity_bound') is True):
        return result('candidate_recovered', 'validated_source_data')
    # An empty result requires independent target-specific corroboration, but is
    # not positive proof of repaired data retrieval under this prototype.
    return result('unknown', 'empty_or_unverified_source')
