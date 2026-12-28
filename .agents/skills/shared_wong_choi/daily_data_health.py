"""Read-only daily aggregation of existing health evidence; never changes source data."""
from __future__ import annotations

import fcntl
import json
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

DOMAINS = ('au', 'hkjc', 'nba', 'tennis')
VERSION = 'daily-data-health-v1'


def _time(value):
    try:
        d = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return d if d.tzinfo else None
    except (TypeError, ValueError):
        return None


def _check(id, status, day, count, reason, next_step, details=None):
    return dict(id=id, status=status, date=day, count=count, reason=reason,
                next_step=next_step, details=details or {})


def _read(path):
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else None
    except (OSError, ValueError):
        return None


def _redact(value):
    if isinstance(value, str):
        return re.sub(r'(?<![\w:])(?:~?/)[^\s,，；]+', '[路徑已隱藏]', value)
    if isinstance(value, list):
        return [_redact(v) for v in value]
    if isinstance(value, dict):
        return {k: _redact(v) for k, v in value.items()}
    return value


def tennis_pricing_summary(raw, day):
    """Public counters only. Re-validate at both report and dashboard boundaries."""
    if not isinstance(raw, dict) or raw.get('match_date') != day:
        return None
    out = {'match_date': day}

    def counts(section, fields):
        obj = raw.get(section)
        if (not isinstance(obj, dict) or not all(type(obj.get(k)) is int
                and 0 <= obj[k] <= 10000 for k in fields)):
            return {}
        return {k: obj[k] for k in fields}

    market = counts('market_coverage', ('expected_events', 'verified_events', 'unknown_events'))
    if market and market['expected_events'] == market['verified_events'] + market['unknown_events']:
        source = raw['market_coverage']
        unbound = source.get('unbound_attempts', 0)
        if type(unbound) is int and 0 <= unbound <= 10000:
            expected = ('unverified' if not market['verified_events'] else
                        'partial' if market['unknown_events'] or unbound else 'observed')
            if source.get('code') == expected and (market['expected_events'] or unbound):
                out['market_coverage'] = dict(market, code=expected, unbound_attempts=unbound)
    key = 'priced_serve_freshness'
    sides = counts(key, ('wta_matches', 'match_sides', 'fresh', 'stale',
                         'no_history', 'unknown', 'unknown_tour_matches'))
    if (sides and raw[key].get('status') == 'observed'
            and raw[key].get('scope') == 'emitted_priced_wta_match_sides'
            and sides['wta_matches'] + sides['unknown_tour_matches'] <= 2000
            and sides['match_sides'] == 2 * sides['wta_matches']
            and sides['match_sides'] == sum(sides[k] for k in ('fresh', 'stale', 'no_history', 'unknown'))
            and (sides['match_sides'] or sides['unknown_tour_matches'])):
        out[key] = dict(sides, status='observed', scope='emitted_priced_wta_match_sides')
    return out if len(out) > 1 else None


def tennis_lookup_summary(raw, day):
    """Screen the three provider lookups for one review. No match or player IDs."""
    if (not isinstance(raw, dict) or raw.get('target_date') != day
            or raw.get('provider') not in ('composite_results', 'other_provider_results')):
        return None
    out = {'target_date': day, 'provider': raw['provider']}
    stopped = False
    acquired = discarded = 0
    for role in ('target', 'previous', 'next'):
        item = raw.get(role)
        if not isinstance(item, dict):
            return None
        state, n, lost = (item.get(key) for key in ('state', 'rows', 'discarded_rows'))
        if stopped and state != 'not_attempted':
            return None
        if state in ('empty', 'nonempty'):
            if (type(n) is not int or not 0 <= n <= 10_000_000 or (n == 0) != (state == 'empty')
                    or type(lost) is not int or lost not in (0, n)):
                return None
            acquired += n
            discarded += lost
        elif state in ('failed', 'unknown', 'not_attempted'):
            if n is not None or lost is not None or (state == 'not_attempted' and not stopped):
                return None
            stopped |= state == 'failed'
        else:
            return None
        out[role] = {'state': state, 'rows': n, 'discarded_rows': lost}
    if discarded != (acquired if stopped else 0):
        return None
    out['discarded_rows'] = discarded
    for source in ('tennismylife_results', 'tennisexplorer_results'):
        if raw.get(source) not in ('nonempty', 'empty', 'partial', 'failed', 'unknown'):
            return None
        out[source] = raw[source]
    if 'result_rows_skipped' in raw:
        n = raw['result_rows_skipped']
        if (type(n) is not int or not 0 <= n <= 10_000_000
                or (n and out['tennisexplorer_results'] not in ('partial', 'failed'))):
            return None
        out['result_rows_skipped'] = n
    return out


def source_observation(domain, record, day):
    """Bounded diagnostic context only. No retries, alarm masking or names."""
    if not isinstance(record, dict):
        return None
    if domain == 'tennis':
        review = (day - timedelta(days=2)).isoformat()
        if (record.get('run_day') != (day - timedelta(days=1)).isoformat()
                or record.get('review_day') != review):
            return None
        code = record.get('code')
        approved = ('legacy_unverified', 'redirect_detected', 'parser_failed', 'empty_unconfirmed',
                    'source_warning', 'history_store_completed_nonempty', 'ambiguous_selection',
                    'source_failure_before_parser', 'ingestion_failure_unknown_phase',
                    'no_parsed_rows', 'history_store_failed', 'connection_failed', 'http_failed',
                    'missing_selection', 'check_unavailable')
        out = {'code': code if code in approved else 'check_unavailable',
               'run_day': record['run_day'], 'review_day': review}
        for key in ('parsed_rows', 'parse_skipped'):
            n = record.get(key)
            if type(n) is int and 0 <= n <= 10_000_000:
                out[key] = n
        if out['code'] == 'history_store_completed_nonempty' and not out.get('parsed_rows'):
            out['code'] = 'check_unavailable'
        lookup = tennis_lookup_summary(record.get('lookup'), review)
        if lookup:
            out['lookup'] = lookup
        pricing = tennis_pricing_summary(record.get('pricing'), day.isoformat())
        if pricing:
            out['pricing'] = pricing
        return out
    if domain == 'au' and record.get('code') == 'check_unavailable':
        return {'code': 'check_unavailable'}
    if domain == 'au' and record.get('day') == day.isoformat() and record.get('diagnostic_only') is True:
        n = record.get('races_expected')
        states = record.get('race_states')
        if (type(n) is not int or not 1 <= n <= 10000 or not isinstance(states, dict)
                or not all(type(v) is int and 0 <= v <= n for v in states.values())
                or sum(states.values()) != n or type(record.get('before_cutoff')) is not bool):
            return None
        out = {'day': day.isoformat(), 'diagnostic_only': True,
                'before_cutoff': record['before_cutoff'], 'races_expected': n,
                'race_states': {'verified_fresh': states.get('verified_fresh', 0),
                                'verified_stale': states.get('verified_stale', 0),
                                'evidence_invalid': states.get('evidence_invalid', 0),
                                'other': n - sum(states.get(k, 0) for k in ('verified_fresh','verified_stale','evidence_invalid'))}}
        # This is a separate denominator: clocks among valid seals. It is
        # neither a quoted-price count nor a signal to act on a selection.
        clocks = record.get('sealed_timetable_relation')
        keys = ('same', 'changed', 'abandoned', 'unknown')
        if (isinstance(clocks, dict) and set(clocks) <= set(keys)
                and all(type(v) is int and 0 <= v <= n for v in clocks.values())
                and 0 < sum(clocks.values()) <= n):
            out['sealed_timetable_relation'] = {k: clocks.get(k, 0) for k in keys}
            fresh = record.get('fresh_by_timetable')
            if (isinstance(fresh, dict) and set(fresh) <= set(keys)
                    and all(type(v) is int and 0 <= v <= clocks.get(k, 0) for k, v in fresh.items())
                    and sum(fresh.values()) == states.get('verified_fresh', 0)):
                out['fresh_by_timetable'] = {k: fresh.get(k, 0) for k in keys}
        return out
    return None


def build_report(root, *, now=None):
    root = Path(root)
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError('now must be timezone-aware')
    day = now.astimezone(ZoneInfo('Australia/Sydney')).date()
    yesterday = day - timedelta(days=1)
    result = {'version': VERSION, 'date': day.isoformat(), 'generated_at': now.isoformat(),
              'domains': {d: {'status': 'unknown', 'checks': []} for d in DOMAINS}}
    health = _read(root / 'data_health' / 'latest.json')
    if health and (not _time(health.get('generated_at')) or _time(health['generated_at']) > now or
                   str(health.get('date', '')) > day.isoformat()):
        health = None
    if health:
        summary = health.get('summary') if isinstance(health.get('summary'), dict) else {}
        jobs = health.get('stale_jobs') if isinstance(health.get('stale_jobs'), list) else []
        errors = summary.get('check_errors') if isinstance(summary.get('check_errors'), list) else []
        required = health.get('required_schedules')
        if isinstance(required, dict):
            missing = (required.get('missing') or []) + (required.get('invalid') or [])
            errors = [*errors, *(f'必要排程缺漏或無效：{label}' for label in missing)]
        if any(r.get('domain') == 'system' and r.get('status') == 'error'
               for r in health.get('runtime_checks') or [] if isinstance(r, dict)):
            errors = [*errors, '未能完成運行時間巡查']
        system_shape_ok = (isinstance(health.get('summary'), dict)
                           and isinstance(summary.get('check_errors'), list)
                           and isinstance(health.get('stale_jobs'), list)
                           and isinstance(health.get('sources'), list) and bool(health['sources'])
                           and all(isinstance(item, dict) for item in health['sources']))
        result['system'] = {'status': 'warning' if jobs or errors else 'ok' if system_shape_ok else 'unknown',
                            'stale_jobs': _redact(jobs), 'check_errors': _redact(errors),
                            'source_date': health.get('date')}
        if health.get('date') != day.isoformat():
            result['system']['status'] = 'unknown'
    else:
        result['system'] = {'status': 'unknown', 'stale_jobs': [], 'check_errors': [], 'source_date': None}
    for domain in DOMAINS:
        checks = result['domains'][domain]['checks']
        try:
            all_sources = (health or {}).get('sources')
            sources = [s for s in all_sources if isinstance(s, dict) and s.get('domain') == domain] if isinstance(all_sources, list) else []
            invalid_sources = not isinstance(all_sources, list) or any(not isinstance(s, dict) for s in all_sources)
            if not health or not sources:
                checks.append(_check('sources', 'unknown', None, 0, '未有可用來源健康報告', '檢查每日數據健康總檢'))
            else:
                stale = health.get('date') != day.isoformat()
                bad = [s for s in sources if s.get('status') in ('dead', 'error', 'warn')]
                dormant = all(s.get('status') == 'dormant' for s in sources)
                valid = not invalid_sources and all(s.get('status') in ('ok', 'dormant', 'warn', 'error', 'dead') for s in sources)
                status = 'unknown' if stale else ('warning' if bad else 'unknown' if not valid else ('no_events' if dormant else 'ok'))
                details = {'issues': [{'source': str(s.get('source', ''))[:120],
                                        'status': s.get('status')} for s in bad]}
                checks.append(_check('sources', status, health.get('date'), len(sources),
                    '來源健康報告非今日' if stale else (f'{len(bad)} 個來源有警示' if bad else '來源狀態未確認' if not valid else '來源健康報告已檢查'),
                    '檢查每日數據健康總檢' if stale or bad or not valid else '繼續監察', details))
            if health and health.get('date') == day.isoformat():
                extra = health.get('source_observations')
                key = {'tennis': 'tennis_history', 'au': 'fixed_q'}.get(domain)
                if key and isinstance(extra, dict):
                    note = source_observation(domain, extra.get(key), day)
                    if note:
                        result['domains'][domain]['observation'] = note
                for entry in health.get('runtime_checks') or []:
                    if not isinstance(entry, dict) or entry.get('domain') != domain:
                        continue
                    if entry.get('status') not in ('warn', 'error') and not (entry.get('runtime') or {}).get('unverified_reason'):
                        continue
                    meta = entry.get('runtime') or {}
                    checks.append(_check('runtime', 'failed' if entry['status'] == 'error' else 'warning' if entry['status'] == 'warn' else 'ok',
                        meta.get('date') or health['date'], meta.get('samples'), '例行工作需跟進',
                        '核對賽日輸出及排程耗時', {k: meta.get(k) for k in (
                            'code', 'slot', 'seconds', 'limit', 'locked', 'baseline_seconds', 'recent_seconds', 'issues',
                            'sealed', 'pages', 'moved', 'missing_venues', 'mismatched', 'legacy', 'races', 'unverified_segments',
                            'partial_races', 'partial_missing_horses', 'invalid_cells', 'placeholder_impact',
                            'placeholder_unverified', 'input_error', 'horses',
                            'podiums', 'pending', 'pending_races', 'pending_priced', 'irregular', 'finish_gaps',
                            'stale', 'matched', 'void', 'unpaired', 'missing_place', 'settle_errors',
                            'expected', 'missing_meetings', 'unverified_reason')}))
            field_alerts = (health or {}).get('field_alerts')
            if domain in ('nba', 'tennis'):
                alerts = field_alerts.get(domain) if isinstance(field_alerts, dict) else None
                safe = [{'field': str(a.get('field', ''))[:160], 'kind': a.get('kind'),
                         'detail': str(a.get('detail', ''))[:200]} for a in alerts if isinstance(a, dict)] if isinstance(alerts, list) else []
                field_error = field_alerts.get('error') if isinstance(field_alerts, dict) else None
                invalid = not isinstance(alerts, list) or any(not isinstance(a, dict) for a in alerts) or bool(field_error)
                status = 'unknown' if not health or health.get('date') != day.isoformat() else ('warning' if safe else 'unknown' if invalid else 'ok')
                checks.append(_check('field_alerts', status, (health or {}).get('date'), len(safe),
                    f'{len(safe)} 個現有欄位警示' if status != 'unknown' else '今日欄位警示未確認',
                    '檢查欄位健康及來源' if safe or status == 'unknown' else '繼續監察', {'alerts': safe}))
            review_day = yesterday.isoformat()
            if domain == 'hkjc' and health and health.get('date') == day.isoformat():
                latest_run = next((m for s in sources if '逐駒分段' in str(s.get('source') or '')
                                   and s.get('status') == 'ok'
                                   for m in [re.search(r'應已覆蓋賽日 (\d{4}-\d{2}-\d{2})', str(s.get('active_reason') or ''))
                                   ] if m), None)
                if latest_run:
                    review_day = latest_run.group(1)
            review = _read(root / 'reviews' / domain / (review_day + '.json'))
            generated = _time((review or {}).get('generated_at'))
            if review and (not generated or generated > now or review.get('date') != review_day or
                           (review.get('domain') or review.get('platform')) != domain):
                review = None
            summary = (review or {}).get('summary') or {}
            count = next((summary[k] for k in ('props', 'races', 'games', 'legs') if isinstance(summary.get(k), int)), None)
            no_events = bool(sources) and not invalid_sources and health.get('date') == day.isoformat() and all(s.get('status') == 'dormant' for s in sources)
            review_status = 'ok' if review else ('no_events' if no_events else 'unknown')
            recon = (review or {}).get('reconciliation') or {}
            if review and (recon.get('ok') is False or recon.get('featured_unsettled') or count is None):
                review_status = 'warning'
            elif domain == 'hkjc' and (not health or health.get('date') != day.isoformat()):
                review_status = 'unknown'
            checks.append(_check('review', review_status, review_day, count,
                'HKJC 來源健康非今日，未確認最新賽日' if domain == 'hkjc' and review_status == 'unknown' else
                '已找到相關賽日覆盤' if review else ('來源活動顯示休季或無賽事' if no_events else '覆盤未找到或無法確認；未推斷有否賽事或是否到期'),
                '核對賽程、覆盤時段及排程紀錄' if not review or review_status == 'unknown' else '繼續監察'))
        except Exception:
            checks.append(_check('domain_read', 'unknown', day.isoformat(), None, '資料格式異常', '檢查該域健康資料格式'))
    # Weekly racing gap report already applies retired-field and lag rules.
    gaps = _read(root / 'learning' / 'gap_report.json')
    generated = _time((gaps or {}).get('generated_at'))
    if not generated or generated > now or now - generated > timedelta(days=8) or str((gaps or {}).get('date', '')) > day.isoformat():
        gaps = None
    for domain in ('au', 'hkjc'):
        checks = result['domains'][domain]['checks']
        data = ((gaps or {}).get('domains') or {}).get(domain)
        if (not isinstance(data, dict) or type(data.get('gaps_total')) is not int
                or data['gaps_total'] < 0 or (not isinstance(data.get('gaps'), list) and not data['gaps_total'])):
            checks.append(_check('field_profile', 'unknown', None, 0, '未有可用賽馬欄位健康摘要', '檢查每週改善空間及欄位健康'))
            continue
        items = [{'field': str(x.get('field', ''))[:120], 'n': x.get('n'),
                  'fill_rate': x.get('fill_rate')} for x in (data.get('gaps') if isinstance(data.get('gaps'), list) else []) if isinstance(x, dict)]
        checks.append(_check('field_profile', 'warning' if data['gaps_total'] or items else
            'unknown' if any(not isinstance(x, dict) for x in data['gaps']) else 'ok',
            (gaps or {}).get('date'), data.get('gaps_total'),
            '按現有每週欄位健康規則整理；未代表今日即時狀態',
            '檢查欄位來源及最近欄位健康' if items else '繼續監察',
            {'week': data.get('week'), 'gaps': items}))
    # Sports ledgers are already daily profiles. Reuse their alert rules on the
    # most recent completed day; do not run profilers or scan source databases.
    for domain in ('nba', 'tennis'):
        checks = result['domains'][domain]['checks']
        try:
            import field_health_sports as fields
            import gap_report
            path = root / 'field_health' / (domain + '.jsonl')
            rows = []
            with path.open(encoding='utf-8') as stream:
                for line in stream:
                    try:
                        row = json.loads(line)
                        if isinstance(row, dict) and (yesterday - timedelta(days=fields.BASELINE_DAYS)).isoformat() <= str(row.get('date', '')) <= yesterday.isoformat():
                            rows.append(row)
                    except (ValueError, TypeError):
                        continue
            latest = max((r['date'] for r in rows), default=None)
            today_rows = [r for r in rows if r.get('date') == latest]
            if not latest:
                raise ValueError('empty')
            found = fields.alerts(domain, latest, history=rows)
            details = {'alerts': [{'field': a['field'], 'kind': a['kind'], 'detail': a['detail']} for a in found]}
            if domain == 'tennis':
                round_row = next((r for r in today_rows if r.get('field') == 'evidence.fixture.round'), None)
                if round_row:
                    details['round'] = {'field': 'evidence.fixture.round', 'n': round_row.get('n'),
                                        'fill_rate': round_row.get('fill_rate')}
                    if isinstance(round_row.get('fill_rate'), (int, float)) and round_row['fill_rate'] < gap_report.LOW_FILL:
                        details['round']['low_fill'] = True
            warning = bool(found or details.get('round', {}).get('low_fill'))
            status = 'unknown' if latest != yesterday.isoformat() else ('warning' if warning else 'ok')
            checks.append(_check('field_profile', status, latest, len(today_rows),
                '欄位健康並非昨日' if status == 'unknown' else ('欄位健康有警示或低填充' if warning else '欄位健康已檢查'),
                '檢查欄位來源及當日樣本' if status != 'ok' else '繼續監察', details))
        except FileNotFoundError:
            source_status = next((c['status'] for c in checks if c['id'] == 'sources'), 'unknown')
            status = 'no_events' if source_status == 'no_events' else 'unknown'
            checks.append(_check('field_profile', status, None, 0,
                                 '來源活動顯示休季或無賽事' if status == 'no_events' else '欄位健康資料無法讀取或分析',
                                 '檢查欄位健康紀錄'))
        except Exception:
            checks.append(_check('field_profile', 'unknown', None, 0, '欄位健康資料無法讀取或分析', '檢查欄位健康紀錄'))
    # Inspect only today's midday slot, preserving the control-plane slot identity.
    checks = result['domains']['au']['checks']
    try:
        attempts = []
        invalid_attempt = False
        for path in (root / 'runs' / 'au' / day.isoformat() / 'morning' / '12%3A00').glob('attempt-*.json'):
            row = _read(path)
            stamp = _time((row or {}).get('completed_at'))
            if row and stamp and stamp <= now:
                attempts.append((stamp, row))
            elif not row or not stamp:
                invalid_attempt = True
        if attempts:
            selected_stamp = max(stamp for stamp, _ in attempts)
            latest = [row for stamp, row in attempts if stamp == selected_stamp]
            statuses, blocked = [], False
            states = []
            for row in latest:
                operations = row.get('operations')
                valid_operations = isinstance(operations, list)
                payloads = []
                if valid_operations:
                    for operation in operations:
                        if not isinstance(operation, dict) or not isinstance(operation.get('detail', {}), dict):
                            valid_operations = False
                            continue
                        payload = operation.get('detail', {}).get('source_payload', {})
                        if not isinstance(payload, dict):
                            valid_operations = False
                            continue
                        payloads.append(payload)
                row_blocked = any(p.get('reason') == 'another_run_active_timeout' for p in payloads)
                blocked |= row_blocked
                state = row.get('state')
                state = state if isinstance(state, str) else 'unknown'
                states.append(state)
                status = {'failed': 'failed', 'blocked': 'failed', 'partial': 'warning',
                          'dormant': 'no_events', 'succeeded': 'ok', 'completed': 'ok', 'ok': 'ok'}.get(state, 'unknown')
                if status == 'failed':
                    statuses.append('failed')
                elif row_blocked or status == 'warning':
                    statuses.append('warning')
                elif invalid_attempt or not valid_operations or len(latest) > 1:
                    statuses.append('unknown')
                else:
                    statuses.append(status)
            status = next((value for value in ('failed', 'warning', 'unknown', 'no_events', 'ok')
                           if value in statuses), 'unknown')
            state = states[0] if len(states) == 1 else '同時段多份紀錄'
            checks.append(_check('midday_lock', status,
                day.isoformat(), len(attempts), '午更等鎖超時' if blocked else f'午更最新狀態：{state}',
                '檢查共用鎖及午更重試' if blocked else '核對午更執行結果'))
        else:
            checks.append(_check('midday_lock', 'not_due' if now.astimezone(ZoneInfo('Australia/Sydney')).hour < 12 else 'unknown', day.isoformat(), 0, '午更尚未到時' if now.astimezone(ZoneInfo('Australia/Sydney')).hour < 12 else '未找到可確認的今日午更完成紀錄', '核對午更時段及執行紀錄'))
    except Exception:
        checks.append(_check('midday_lock', 'unknown', day.isoformat(), None, '午更執行紀錄無法核實', '核對午更時段及執行紀錄'))
    for d in DOMAINS:
        statuses = {c['status'] for c in result['domains'][d]['checks']}
        result['domains'][d]['status'] = next((s for s in ('failed', 'warning', 'unknown', 'not_due', 'no_events', 'ok') if s in statuses), 'unknown')
    return _redact(result)


def daily_refresh(root, *, now=None):
    root = Path(root)
    out = root / 'learning' / 'daily_data_health.json'
    out.parent.mkdir(parents=True, exist_ok=True)
    with (out.parent / '.daily_data_health.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        report = build_report(root, now=now)
        fd, name = tempfile.mkstemp(prefix='.daily_data_health.', dir=out.parent)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump(report, f, ensure_ascii=False, sort_keys=True, indent=2)
                f.write('\n')
                f.flush()
                os.fsync(f.fileno())
            os.replace(name, out)
        finally:
            if os.path.exists(name):
                os.unlink(name)
        return report
