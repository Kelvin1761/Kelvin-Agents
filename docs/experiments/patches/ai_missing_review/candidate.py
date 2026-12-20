"""Synthetic, read-only classifier. No filesystem, launch, AI or notifications.

Caller must independently establish artifact inventory and trusted proof; this
prototype neither checks them nor grants permission to execute a retry.
"""
from datetime import date, datetime
from zoneinfo import ZoneInfo


def classify(*, domain, day, now, report, evidence, inventory, config):
    def veto(reason):
        return {'status': 'blocked', 'reason': reason}
    if domain != 'nba':
        return veto('unsupported_domain')
    if not isinstance(now, datetime) or now.utcoffset() is None:
        return veto('invalid_clock')
    try:
        parsed_day = date.fromisoformat(day)
        if parsed_day.isoformat() != day:
            return veto('invalid_day')
    except (ValueError, TypeError):
        return veto('invalid_day')
    if not isinstance(config, dict) or config.get('daily_enabled') is not True:
        return veto('daily_disabled_or_unknown')
    if config.get('research_review_paused') not in (True, False):
        return veto('research_pause_unknown')
    if type(config.get('max_age_days')) is not int or not 1 <= config['max_age_days'] <= 3:
        return veto('invalid_window')
    age = (now.astimezone(ZoneInfo('Australia/Sydney')).date() - parsed_day).days
    if age < 0 or age >= config['max_age_days']:
        return veto('outside_window')
    if not isinstance(inventory, dict):
        return veto('inventory_unknown')
    # Unknown is never equivalent to absent. Include related side effects even
    # when the normal done file is missing: interrupted runs may have written one.
    fields = ('ai_file', 'ai_lock', 'ai_telegram_marker', 'ai_section',
              'investigator_file', 'hypothesis_effects', 'archive_duplicate')
    if any(type(inventory.get(k)) is not bool for k in fields):
        return veto('inventory_unknown')
    if any(inventory[k] for k in fields):
        return veto('prior_or_in_progress_effect')
    if not isinstance(report, dict) or report.get('version') != 'post-review-sports-v1':
        return veto('wrong_schema')
    if report.get('domain') != domain or report.get('date') != day:
        return veto('report_identity')
    try:
        generated = datetime.fromisoformat(report['generated_at'].replace('Z', '+00:00'))
        if generated.utcoffset() is None or generated > now or generated.astimezone(ZoneInfo('Australia/Sydney')).date() < parsed_day:
            return veto('report_clock')
    except (KeyError, TypeError, ValueError, AttributeError):
        return veto('report_clock')
    summary, rec = report.get('summary'), report.get('reconciliation')
    if not isinstance(summary, dict) or not isinstance(rec, dict):
        return veto('wrong_schema')
    legs, settled, pending = summary.get('legs'), rec.get('legs_settled'), rec.get('featured_unsettled')
    if any(type(v) is not int or v < 0 for v in (legs, settled, pending)):
        return veto('wrong_counts')
    if legs == 0:
        return {'status': 'no_numeric_events', 'reason': 'not_a_retry_candidate'}
    if rec.get('ok') is not True or pending != 0 or settled != legs:
        return veto('unverified_reconciliation')
    if not isinstance(evidence, dict) or evidence.get('same_day_verified_postgame') is not True:
        return veto('missing_trusted_proof')
    if evidence.get('report_digest_verified') is not True or evidence.get('no_prior_ai_effects_verified') is not True:
        return veto('missing_trusted_proof')
    return {'status': 'candidate_only', 'reason': 'requires_atomic_recheck_and_authorisation',
            'research_review_paused': config['research_review_paused']}
