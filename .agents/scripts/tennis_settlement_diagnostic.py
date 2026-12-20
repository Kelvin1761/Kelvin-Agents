"""Bounded aggregate explanation for Tennis pending rows; never a health gate.

The caller supplies its existing read-only, query-only transaction. Identifiers
are used only for in-memory joins and never returned; the optional breakdown
checks score-field availability without reading prices or settling any bet.
Current fixture/start metadata is not historical proof of maturity.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import sys
import time

MAX_MATCHES = 2000
MAX_RESULT_ROWS = 10000
BATCH = 300
DEADLINE_SECONDS = 2.0


def _aware(value):
    try:
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if dt.tzinfo is None or dt.utcoffset() is None:
            return None
        return dt.astimezone(timezone.utc)
    except (AttributeError, TypeError, ValueError):
        return None


def diagnose(conn: sqlite3.Connection, target_date: str, now: datetime) -> dict:
    """Return mutually exclusive pending row counts and a separate future subset.

    Raised schema/time/budget errors are intentionally handled by the caller;
    no truncated diagnostic can be interpreted as a complete count.
    """
    if not conn.in_transaction or conn.execute('PRAGMA query_only').fetchone()[0] != 1:
        raise ValueError('read-only snapshot transaction required')
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('aware current time required')
    # Validate exact target date without reading any adjacent date or outcome.
    if datetime.strptime(target_date, '%Y-%m-%d').date().isoformat() != target_date:
        raise ValueError('invalid target date')
    deadline = time.monotonic() + DEADLINE_SECONDS
    conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 10000)
    groups = conn.execute('''SELECT match_id,COUNT(*) FROM prop_tracker
        WHERE match_date=? AND result_status='PENDING' GROUP BY match_id LIMIT ?''',
        (target_date, MAX_MATCHES + 1)).fetchall()
    if len(groups) > MAX_MATCHES:
        raise ValueError('pending match limit exceeded')
    ids = [row[0] for row in groups if type(row[0]) is int and row[0] > 0]
    fixtures = {}
    winners = defaultdict(set)
    result_rows = 0
    for offset in range(0, len(ids), BATCH):
        batch = ids[offset:offset+BATCH]
        placeholders = ','.join('?' for _ in batch)
        rows = conn.execute(f'''SELECT id,player_a_id,player_b_id,start_time_utc
            FROM matches WHERE id IN ({placeholders})''', batch).fetchall()
        for mid, first, second, start in rows:
            if mid in fixtures:
                raise ValueError('duplicate fixture identity')
            fixtures[mid] = (first, second, start)
        remaining = MAX_RESULT_ROWS - result_rows
        rows = conn.execute(f'''SELECT match_id,winner_player_id FROM match_results
            WHERE match_id IN ({placeholders}) AND winner_player_id IS NOT NULL LIMIT ?''',
            (*batch, remaining + 1)).fetchall()
        if len(rows) > remaining:
            raise ValueError('result row limit exceeded')
        result_rows += len(rows)
        for mid, winner in rows:
            winners[mid].add(winner)
    counts = {'pending': 0, 'no_winner': 0, 'winner_present': 0,
              'fixture_or_identity_unverified': 0, 'current_start_future': 0, 'current_start_unverified': 0}
    utc_now = now.astimezone(timezone.utc)
    for mid, n in groups:
        counts['pending'] += n
        fixture = fixtures.get(mid)
        if fixture is None:
            counts['current_start_unverified'] += n
            counts['fixture_or_identity_unverified'] += n
            continue
        first, second, start = fixture
        start_time = _aware(start)
        if start_time is None:
            counts['current_start_unverified'] += n
        elif start_time > utc_now:
            counts['current_start_future'] += n
        if (type(first) is not int or type(second) is not int or first <= 0 or second <= 0 or first == second):
            counts['fixture_or_identity_unverified'] += n
        elif not winners[mid]:
            counts['no_winner'] += n
        elif len(winners[mid]) == 1 and winners[mid] <= {first, second}:
            counts['winner_present'] += n
        else:
            counts['fixture_or_identity_unverified'] += n
    return counts


def explain(counts: dict) -> str:
    return (f"待結算 {counts['pending']}：同場無勝方資料 {counts['no_winner']}；"
            f"已有同場勝方但盤種仍待處理 {counts['winner_present']}；"
            f"場次或身份未能核實 {counts['fixture_or_identity_unverified']}；"
            f"當前開賽時間仍未到 {counts['current_start_future']}、時間未可核實 {counts['current_start_unverified']}"
            "（與前項可重疊；時間屬現存紀錄）")


def pending_data_breakdown(conn: sqlite3.Connection, target_date: str, now: datetime) -> dict:
    """Separate optional diagnostic; does not grade, infer outcomes or expose IDs.

    Fields observed are not a settlement-readiness verdict. History fallback,
    exact-score selection, unsupported/legacy scopes and malformed evidence
    remain explicitly unverified. The existing ``diagnose`` contract is intact.
    This call owns and clears the connection's SQLite progress handler.
    """
    try:
        return _pending_data_breakdown(conn, target_date, now)
    except (sqlite3.Error, ImportError, RecursionError, OverflowError):
        return {'status': 'unavailable', 'reason': 'query_incomplete'}
    finally:
        try:
            conn.set_progress_handler(None, 0)
        except sqlite3.Error:
            pass


def _fixture_timing(groups, fixtures, target_date):
    """Count current schedule discrepancies, without inferring cancellation or finality."""
    totals = Counter(same_day=0, different_day=0, unverified_day=0, not_listed=0)
    for mid, _, _, n in groups:
        day, unlisted = fixtures.get(mid, (None, False))
        try:
            parsed = datetime.strptime(day, "%Y-%m-%d").date().isoformat()
            if parsed != day:
                raise ValueError
            key = "same_day" if parsed == target_date else "different_day"
        except (TypeError, ValueError, OverflowError):
            key = "unverified_day"
        totals[key] += n
        if unlisted:
            totals["not_listed"] += n
    return dict(totals)


def _fixture_timing_note(values, pending):
    keys = ("same_day", "different_day", "unverified_day", "not_listed")
    if (not isinstance(values, dict) or type(pending) is not int or pending < 1
            or any(type(values.get(k)) is not int or not 0 <= values[k] <= pending for k in keys)
            or sum(values[k] for k in keys[:3]) != pending):
        return ""
    notes = []
    if values["different_day"]:
        notes.append(f"{values['different_day']} 筆現時賽期同記錄日唔同")
    if values["not_listed"]:
        notes.append(f"{values['not_listed']} 筆現時冇掛牌")
    return ("。" + "、".join(notes) + "（可重疊，唔代表已取消）") if notes else ""


def _pending_data_breakdown(conn: sqlite3.Connection, target_date: str, now: datetime) -> dict:
    if not conn.in_transaction or conn.execute('PRAGMA query_only').fetchone()[0] != 1:
        raise ValueError('read-only snapshot transaction required')
    if not isinstance(now, datetime) or _aware(now.isoformat()) is None:
        raise ValueError('aware current time required')
    if datetime.strptime(target_date, '%Y-%m-%d').date().isoformat() != target_date:
        raise ValueError('invalid target date')
    deadline = time.monotonic() + DEADLINE_SECONDS
    conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 10000)
    needed = {'prop_tracker': {'match_id', 'match_date', 'result_status', 'prop_scope', 'subject_player_id'},
              'matches': {'id', 'player_a_id', 'player_b_id'},
              'match_results': {'id', 'match_id', 'winner_player_id', 'score_json'}}
    for table, names in needed.items():
        columns = {r[1] for r in conn.execute('PRAGMA table_info(' + table + ')')}
        if not names <= columns:
            return {'status': 'unavailable', 'reason': 'schema_missing'}

    src = str(Path(__file__).resolve().parents[2] / 'tennis-wong-choi' / 'src')
    if src not in sys.path:
        sys.path.insert(0, src)
    from tennis_wc.store.results import _dispute_having, score_json_sql
    from tennis_wc.settle.props import _SCORE_ROWS_SQL, _sanitise_score, _scoreline_agrees

    groups = conn.execute('''SELECT match_id, prop_scope, subject_player_id, COUNT(*)
        FROM prop_tracker WHERE match_date=? AND result_status='PENDING'
        GROUP BY match_id, prop_scope, subject_player_id LIMIT ?''',
        (target_date, MAX_RESULT_ROWS + 1)).fetchall()
    if len(groups) > MAX_RESULT_ROWS:
        return {'status': 'unavailable', 'reason': 'pending_group_limit'}
    ids = sorted({row[0] for row in groups if type(row[0]) is int and row[0] > 0})
    if len(ids) > MAX_MATCHES:
        return {'status': 'unavailable', 'reason': 'pending_match_limit'}
    fixtures, sizes, conflicts, summary_gate = {}, defaultdict(list), set(), set()
    fixture_columns = {r[1] for r in conn.execute('PRAGMA table_info(matches)')}
    observe_timing = {'match_date', 'fixture_status'} <= fixture_columns
    extra = (", CASE WHEN typeof(match_date)='text' AND length(CAST(match_date AS BLOB))=10 THEN match_date END,"
             " fixture_status='NOT_LISTED'" if observe_timing else ",NULL,0")
    fixture_timing = {}
    result_rows = total_bytes = 0
    for offset in range(0, len(ids), BATCH):
        if time.monotonic() > deadline:
            return {'status': 'unavailable', 'reason': 'time_limit'}
        batch = ids[offset:offset + BATCH]
        placeholders = ','.join('?' for _ in batch)
        for mid, a, b, recorded_day, unlisted in conn.execute(
                f'SELECT id,player_a_id,player_b_id{extra} FROM matches WHERE id IN ({placeholders})', batch):
            fixture_timing[mid] = (recorded_day, unlisted)
            if mid in fixtures:
                return {'status': 'unavailable', 'reason': 'duplicate_fixture'}
            fixtures[mid] = (a, b)
        rows = conn.execute(f'''SELECT match_id, CASE WHEN length(score_json)>65536 THEN 65537
            ELSE length(CAST(score_json AS BLOB)) END
            FROM match_results WHERE match_id IN ({placeholders}) LIMIT ?''',
            (*batch, MAX_RESULT_ROWS - result_rows + 1)).fetchall()
        result_rows += len(rows)
        if result_rows > MAX_RESULT_ROWS:
            return {'status': 'unavailable', 'reason': 'result_row_limit'}
        for mid, size in rows:
            if size is not None:
                if size > 65536:
                    return {'status': 'unavailable', 'reason': 'result_byte_limit'}
                total_bytes += size
                if total_bytes > 5 * 1024 * 1024:
                    return {'status': 'unavailable', 'reason': 'result_byte_limit'}
            sizes[mid].append(size)
        conflicts.update(row[0] for row in conn.execute(
            f'''SELECT r.match_id FROM match_results r JOIN matches m ON m.id=r.match_id
                WHERE r.match_id IN ({placeholders}) GROUP BY r.match_id
                HAVING {_dispute_having('r', 'm')}''', batch))
        # The resolver currently treats either player-A summary field as a
        # score witness. Reuse its guarded JSON expression; this is an indicator
        # only, not proof that the match was otherwise eligible for a retry.
        source_score = score_json_sql('r')
        summary_gate.update(row[0] for row in conn.execute(
            f'''SELECT DISTINCT r.match_id FROM match_results r
                WHERE r.match_id IN ({placeholders}) AND (
                  json_extract({source_score}, '$.player_a_games') IS NOT NULL OR
                  json_extract({source_score}, '$.player_a_sets') IS NOT NULL)''', batch))
        if 'fixture_status' in fixture_columns:
            conflicts.update(row[0] for row in conn.execute(
                f"SELECT id FROM matches WHERE id IN ({placeholders}) AND fixture_status='DISPUTED'", batch))

    # Existing score ordering and agreement semantics, without calculating any
    # value, winner, line, side, price, stake or settlement.
    scores = {}
    for mid in ids:
        if time.monotonic() > deadline:
            return {'status': 'unavailable', 'reason': 'time_limit'}
        if mid in conflicts or not sizes[mid]:
            continue
        cursor = conn.cursor()
        cursor.row_factory = sqlite3.Row
        merged = None
        for row in cursor.execute(_SCORE_ROWS_SQL, (mid,)):
            if not row['score_json']:
                continue
            try:
                score = json.loads(row['score_json'])
            except (TypeError, ValueError):
                continue
            if not isinstance(score, dict):
                continue
            score = _sanitise_score(score)
            if merged is None:
                merged = dict(score)
            elif _scoreline_agrees(merged, score):
                for key, value in score.items():
                    if value is not None and merged.get(key) is None:
                        merged[key] = value
        scores[mid] = merged or {}

    scope_family = {'match_games': 'match_games', 'player_games': 'player_games',
        'player_win_set': 'player_sets', 'player_first_set': 'first_set',
        'player_first_set_match': 'first_set_match', 'player_first_set_game_margin': 'first_set_margin',
        'player_game_margin': 'player_game_margin', 'player_set_margin': 'player_set_margin',
        'player_double_faults': 'player_double_faults', 'player_exact_set_score': 'exact_set_score',
        'match': 'match_aces', 'player_aces': 'player_aces'}
    counts = defaultdict(lambda: defaultdict(int))
    gaps = {'missing_required_rows': 0, 'summary_indicator_rows': 0,
            'first_set_missing': 0, 'games_missing': 0, 'sets_missing': 0,
            'first_set_missing_with_summary': 0, 'games_missing_with_summary': 0,
            'sets_missing_with_summary': 0}
    for mid, scope, subject, n in groups:
        if time.monotonic() > deadline:
            return {'status': 'unavailable', 'reason': 'time_limit'}
        family = scope_family.get(scope or 'match', 'unknown_scope')
        result = 'unknown_scope' if family == 'unknown_scope' else None
        fixture = fixtures.get(mid)
        if result is None and (fixture is None or any(type(x) is not int or x <= 0 for x in fixture)
                               or fixture[0] == fixture[1]):
            result = 'fixture_unverified'
        if result is None and family not in ('match_games', 'match_aces') and (
                type(subject) is not int or subject <= 0 or subject not in fixture):
            result = 'subject_unverified'
        if result is None and mid in conflicts:
            result = 'conflicting_results'
        if result is None and not sizes[mid]:
            result = 'no_result_row'
        if result is None:
            score = scores.get(mid, {})
            side = 'a' if subject == fixture[0] else 'b'
            fields = {
                'match_games': ('player_a_games', 'player_b_games'),
                'player_games': (f'player_{side}_games',),
                'player_sets': (f'player_{side}_sets',),
                'player_game_margin': ('player_a_games', 'player_b_games'),
                'player_set_margin': ('player_a_sets', 'player_b_sets'),
                'match_aces': ('player_a_aces', 'player_b_aces'),
                'player_aces': (f'player_{side}_aces',),
                'player_double_faults': (f'player_{side}_double_faults',),
                'first_set_match': ('player_a_sets', 'player_b_sets'),
            }.get(family, ())
            if family == 'exact_set_score':
                result = 'selection_unchecked'
            else:
                present = all(score.get(key) is not None for key in fields)
                first_missing = False
                if family in ('first_set', 'first_set_match', 'first_set_margin'):
                    sets = score.get('sets')
                    first = sets[0] if isinstance(sets, list) and sets else None
                    first_missing = not (isinstance(first, dict) and all(first.get('player_' + s + '_games') is not None for s in ('a', 'b')))
                    present = present and not first_missing
                if present:
                    result = 'fields_observed_unverified'
                elif family in ('match_aces', 'player_aces', 'player_double_faults'):
                    result = 'history_fallback_unchecked'
                else:
                    result = 'required_fields_missing'
                    games_missing = family in ('match_games', 'player_games', 'player_game_margin')
                    sets_missing = family in ('player_sets', 'player_set_margin', 'first_set_match') and any(score.get(key) is None for key in fields)
                    gaps['missing_required_rows'] += n
                    if mid in summary_gate:
                        gaps['summary_indicator_rows'] += n
                    for key, missing in (('first_set_missing', first_missing),
                                         ('games_missing', games_missing), ('sets_missing', sets_missing)):
                        if missing:
                            gaps[key] += n
                            if mid in summary_gate:
                                gaps[key + '_with_summary'] += n
        counts[family][result] += n
    return {'status': 'observed', 'scope': 'pending_tracker_rows_current_snapshot',
            'pending_rows': sum(row[3] for row in groups),
            # Count fixture records only if every row resolves to a known
            # integer ID. A missing join must not silently shrink the cohort.
            'fixture_records': (len(fixtures) if all(type(r[0]) is int and r[0] in fixtures
                                                      for r in groups) else None),
            'families': {family: dict(sorted(values.items())) for family, values in sorted(counts.items())},
            'resolver_summary_indicator': gaps,
            'fixture_timing': _fixture_timing(groups, fixture_timing, target_date) if observe_timing else None,
            'note': 'field_presence_is_not_settlement_or_source_verification'}


def resolver_gap_note(data):
    """Optional count-only detail; it does not assert a resolver was attempted."""
    if not isinstance(data, dict) or data.get('status') != 'observed':
        return ''
    gaps = data.get('resolver_summary_indicator')
    keys = ('missing_required_rows', 'summary_indicator_rows', 'first_set_missing', 'games_missing',
            'sets_missing', 'first_set_missing_with_summary', 'games_missing_with_summary',
            'sets_missing_with_summary')
    if (not isinstance(gaps, dict) or any(type(gaps.get(k)) is not int or gaps[k] < 0 for k in keys)
            or type(data.get('pending_rows')) is not int or data['pending_rows'] < gaps['missing_required_rows']
            or gaps['summary_indicator_rows'] > gaps['missing_required_rows']
            or any(gaps[k] > gaps['missing_required_rows'] for k in keys[2:5])
            or any(gaps[k] > gaps['summary_indicator_rows'] for k in keys[5:])
            or any(gaps[k + '_with_summary'] > gaps[k] for k in keys[2:5])):
        return ''
    if not gaps['summary_indicator_rows']:
        return ''
    return (f"其中 {gaps['summary_indicator_rows']} 筆已有比分摘要但欠所需欄位"
            f"（欠首盤 {gaps['first_set_missing_with_summary']}、欠局數 {gaps['games_missing_with_summary']}、"
            f"欠盤數 {gaps['sets_missing_with_summary']}；可重疊）；"
            "摘要可能影響補抓候選，未核實實際嘗試")


def breakdown_note(data, pending):
    """One bounded explanation. Unknown codes and identifiers never reach the board."""
    if (data.get('status') != 'observed' or data.get('pending_rows') != pending
            or not pending or type(pending) is not int):
        return ''
    counts, families = Counter(), Counter()
    for family, row in data['families'].items():
        if any(type(n) is not int or n < 0 for n in row.values()):
            return ''
        counts.update(row)
        families[family] += sum(row.values())
    if sum(counts.values()) != pending:
        return ''
    labels = {'no_result_row': '未收到同場賽果', 'conflicting_results': '賽果有衝突',
              'required_fields_missing': '賽果欠所需欄位', 'fields_observed_unverified': '已有欄位待核對',
              'history_fallback_unchecked': '未核對後備往績'}
    details = [f'{label} {counts[k]}' for k, label in labels.items() if counts[k]]
    fixtures = data.get('fixture_records')
    if type(fixtures) is int and 0 < fixtures <= pending:
        details.insert(0, f'{pending} 個待結盤涉及 {fixtures} 個賽事編號')
    other = pending - sum(counts[k] for k in labels)
    if other:
        details.append(f'其他待核對 {other}')
    names = {'first_set': '首盤', 'player_sets': '取盤', 'player_set_margin': '盤差',
             'first_set_margin': '首盤局差', 'first_set_match': '首盤兼全場',
             'player_games': '個人局數', 'match_games': '總局數', 'player_game_margin': '局差',
             'player_double_faults': '個人雙錯', 'match_aces': '全場發球直接得分',
             'player_aces': '個人發球直接得分', 'exact_set_score': '盤數比數'}
    main = sorted(((n, names[k]) for k, n in families.items() if k in names and n), reverse=True)
    families_text = '、'.join(f'{name} {n}' for n, name in main[:3])
    return ('。' + '、'.join(details) + (f'。主要待結算盤種有{families_text}' if families_text else '')
            + _fixture_timing_note(data.get('fixture_timing'), pending))
