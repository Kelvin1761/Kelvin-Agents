#!/usr/bin/env python3
"""唯讀盤點網球 DB 欄位、實際覆蓋率、原始 CSV body 有冇未入表嘅 bio 欄、同埋幾場正式引擎對數。
用法：
    tennis-wong-choi/.venv/bin/python docs/experiments/patches/tennis_factors_20261228/audit_tennis_db.py \
        --db /Users/imac/Antigravity-repo/tennis-wong-choi/tennis_wc.db \
        --table <tennis2 表資料夾> \
        --out <audit.json> [--parity-n 6]
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT / 'tennis-wong-choi' / 'src'))
sys.path.insert(0, str(HERE.parent / 'dimension_pair_20261224'))

import tennis_official as TO  # noqa: E402
from tennis_wc.model import elo_history, match as M  # noqa: E402
from tennis_wc.model.features import feature_builder as F  # noqa: E402
from tennis_wc.store.payload_archive import PayloadArchiveError, PayloadArchiveLimit, read_payload  # noqa: E402

SCHEMA_TABLES = ('players', 'player_match_history', 'tournaments', 'tournament_levels', 'rankings_history', 'matches', 'raw_api_responses', 'payload_archive')
BIO_KEYS = ('winner_hand', 'loser_hand', 'winner_age', 'loser_age', 'winner_ht', 'loser_ht', 'winner_ioc', 'loser_ioc', 'minutes')
HIST_COLS = ('service_games_played', 'double_fault_count', 'hold_rate', 'break_rate',
             'break_points_converted', 'break_points_chances', 'deciding_set_won',
             'lost_first_set', 'comeback_after_losing_first_set', 'format', 'surface')


def table_columns(conn, name):
    exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()
    if not exists:
        return None
    return [r[1] for r in conn.execute(f'PRAGMA table_info({name})').fetchall()]


def pair_for_match_id(conn, match_id):
    p = conn.execute('SELECT * FROM player_match_history WHERE id = ?', (int(match_id),)).fetchone()
    if p is None:
        return None
    p = dict(p)
    if p.get('canonical_event_key'):
        rows = conn.execute(
            "SELECT * FROM player_match_history WHERE source_provider=? AND canonical_event_key=? AND history_status='ACTIVE'",
            (p['source_provider'], p['canonical_event_key']),
        ).fetchall()
    else:
        base_ref = str(p['provider_match_id']).removesuffix('-winner').removesuffix('-loser')
        rows = conn.execute(
            "SELECT * FROM player_match_history WHERE source_provider=? AND match_date=? AND player_id IN (?,?) AND opponent_id IN (?,?) AND history_status='ACTIVE'",
            (p['source_provider'], p['match_date'], p['player_id'], p['opponent_id'], p['player_id'], p['opponent_id']),
        ).fetchall()
        rows = [r for r in rows if str(r['provider_match_id']).removesuffix('-winner').removesuffix('-loser') == base_ref]
    others = [dict(r) for r in rows if r['id'] != p['id'] and r['player_id'] == p['opponent_id'] and r['opponent_id'] == p['player_id']]
    if len(others) != 1:
        return None
    q = others[0]
    p, q = sorted((p, q), key=lambda r: r['player_id'])  # 同 tennis_replay.paired 一樣：player_id 細者先，唔係行號細者（I467）
    if hashlib.sha256(str(int(match_id)).encode()).digest()[0] & 1:
        p, q = q, p
    return p, q


def load_tennis2_rows(table_dir):
    rows = []
    for path in sorted(Path(table_dir).glob('tennis.*.csv')):
        with path.open(newline='', encoding='utf-8') as f:
            rows.extend(csv.DictReader(f))
    return rows


def probe_raw_bio(conn):
    found = []
    rows = conn.execute(
        """SELECT id, provider_name, endpoint, entity_external_id, fetched_at, response_json
           FROM raw_api_responses
           WHERE entity_type='match_history' AND provider_name IN ('jeff_sackmann', 'tennismylife_history')
           ORDER BY id DESC LIMIT 6"""
    ).fetchall()
    for r in rows:
        item = dict(id=r['id'], provider=r['provider_name'], ext=r['entity_external_id'], fetched_at=r['fetched_at'])
        try:
            text = read_payload(conn.raw, 'raw_response', r['id'], r['response_json'])
            data = json.loads(text) if text else None
            if isinstance(data, list) and data and isinstance(data[0], dict):
                sample_keys = sorted(data[0].keys())
                item['rows'] = len(data)
                item['bio_keys_present'] = [k for k in BIO_KEYS if k in data[0]]
                item['bio_nonempty_sample'] = {k: sum(bool(str(x.get(k) or '').strip()) for x in data[:200]) for k in item['bio_keys_present']}
                item['total_keys'] = len(sample_keys)
            else:
                item['status'] = 'not_list_or_empty'
        except (PayloadArchiveError, PayloadArchiveLimit, ValueError, TypeError) as exc:
            item['status'] = f'unreadable:{type(exc).__name__}'
        found.append(item)
    return found


def official_v2_logit(conn, a_id, b_id, day, surface, level, rnd, fmt):
    """用正式組件＋player_elo_history_v2（SHADOW_SURFACE_WEIGHT=0.35）重算勝算 logit，核對 tennis2 口徑。"""
    out, comp, p_v1 = TO.official(conn, a_id, b_id, day, surface, level, rnd, fmt)
    a_all = elo_history.start_of_day_rating(conn, a_id, day)
    b_all = elo_history.start_of_day_rating(conn, b_id, day)
    a_surf = elo_history.start_of_day_rating(conn, a_id, day, surface=surface)
    b_surf = elo_history.start_of_day_rating(conn, b_id, day, surface=surface)
    by = {c.name: c for c in comp}
    p_v2 = None
    if a_all is not None and b_all is not None:
        shadow = dict(
            player_a=dict(overall=a_all, surface=a_surf if a_surf is not None else a_all),
            player_b=dict(overall=b_all, surface=b_surf if b_surf is not None else b_all),
        )
        _, _, nudge = M._combine_components(comp)
        pred = M._shadow_prediction({'shadow_backbone': shadow}, nudge)
        p_v2 = pred['player_a_probability'] if pred else None
    return out, by, M._logit(p_v1), (M._logit(p_v2) if p_v2 is not None else None)


def pick_parity_sample(rows, n):
    buckets = {'ATP': [], 'WTA': [], 'CHALLENGER': []}
    for r in rows:
        if r.get('tier') == 'CHALLENGER':
            buckets['CHALLENGER'].append(r)
        elif r.get('tour') == 'ATP':
            buckets['ATP'].append(r)
        elif r.get('tour') == 'WTA':
            buckets['WTA'].append(r)
    chosen = []
    per = max(1, n // 3)
    for k in ('ATP', 'WTA', 'CHALLENGER'):
        pool = buckets[k]
        if pool:
            step = max(1, len(pool) // per)
            chosen.extend(pool[::step][:per])
    return chosen[:n]


def run_audit(db_path, table_dir, parity_n=6, coverage_sample=None):
    rows = load_tennis2_rows(table_dir)
    if coverage_sample:
        step = max(1, len(rows) // coverage_sample)
        sample_rows = rows[::step][:coverage_sample]
    else:
        sample_rows = rows
    conn = TO.Conn(db_path)
    TO.patch(conn)
    schema = {name: table_columns(conn.raw, name) for name in SCHEMA_TABLES}

    # indoor_outdoor 覆蓋率（按 tournaments.external_id = tournament_external_id 連 tournament_levels）
    io_counts = Counter()
    hist_nonnull = Counter()
    overlap_13d = 0
    prior_any_lt_day = 0
    prior_any_strict = 0
    rank_pts_both = 0
    pair_ok = 0
    pair_fail = 0
    orient_mismatch = 0
    reader = F.RankingReader(conn)
    fmt_counts = Counter()

    t_io = {}
    for ext, tour, io_val in conn.execute(
        """SELECT t.external_id, t.tour, tl.indoor_outdoor
           FROM tournaments t JOIN tournament_levels tl ON tl.tournament_id=t.id AND tl.tour=t.tour
           WHERE t.source_provider IN ('jeff_sackmann', 'tennismylife_history')"""
    ):
        if io_val:
            t_io[(ext, tour.upper())] = str(io_val).lower()

    for r in sample_rows:
        mid = int(r['match_id'])
        pair = pair_for_match_id(conn, mid)
        if pair is None:
            pair_fail += 1
            continue
        p, q = pair
        pair_ok += 1
        if int(p['won']) != int(float(r['y'])) or p['match_date'] != r['date'] or p['tour'].upper() != r['tour'].upper():
            orient_mismatch += 1
        day = p['match_date']
        near13 = (date.fromisoformat(day) - timedelta(days=13)).isoformat()
        io_val = t_io.get((p.get('tournament_external_id'), p['tour'].upper()))
        io_counts[io_val or 'MISSING'] += 1
        fmt_counts[str(p.get('format') or 'MISSING')] += 1
        for col in HIST_COLS:
            if p.get(col) is not None and q.get(col) is not None:
                hist_nonnull[col] += 1
        has_lt, has_strict, has_ov = True, True, False
        rp = []
        for side in (p, q):
            r_lt = conn.execute(
                f"SELECT 1 FROM player_match_history WHERE player_id=? AND match_date<? AND tournament_external_id!=? AND {F.active_clause()} AND source_provider IN ('jeff_sackmann','tennismylife_history') LIMIT 1",
                (side['player_id'], day, side['tournament_external_id']),
            ).fetchone()
            r_st = conn.execute(
                f"SELECT 1 FROM player_match_history WHERE player_id=? AND match_date<? {F.as_of_clause()} AND {F.active_clause()} AND source_provider IN ('jeff_sackmann','tennismylife_history') LIMIT 1",
                (side['player_id'], day, *F.as_of_params(day, None)),
            ).fetchone()
            r_ov = conn.execute(
                f"SELECT 1 FROM player_match_history WHERE player_id=? AND match_date>=? AND match_date<? AND tournament_external_id!=? AND {F.active_clause()} AND source_provider IN ('jeff_sackmann','tennismylife_history') LIMIT 1",
                (side['player_id'], near13, day, side['tournament_external_id']),
            ).fetchone()
            has_lt = has_lt and bool(r_lt)
            has_strict = has_strict and bool(r_st)
            has_ov = has_ov or bool(r_ov)
            rk = reader.select(side['player_id'], day)
            rp.append(rk.get('ranking_points'))
        prior_any_lt_day += int(has_lt)
        prior_any_strict += int(has_strict)
        overlap_13d += int(has_ov)
        if all(x is not None and x > 0 for x in rp):
            rank_pts_both += 1

    # 引擎對數（v1 同 v2 同時印出，唔預先假設邊個啱）
    parity = []
    for r in pick_parity_sample(rows, parity_n):
        pair = pair_for_match_id(conn, int(r['match_id']))
        if pair is None:
            parity.append(dict(match_id=r['match_id'], status='pair_missing'))
            continue
        p, q = pair
        surface = (p.get('surface') or '').lower() or None
        level = (p.get('tournament_level') or 'UNKNOWN').upper()
        rnd = TO.base.normalise_round(p['round'])
        _, _, lv1, lv2 = official_v2_logit(conn, p['player_id'], q['player_id'], p['match_date'], surface, level, rnd, p.get('format'))
        csv_m = float(r['z_rating_model']) if r.get('z_rating_model') not in (None, '') else None
        mine, theirs = (TO.raw_facts(conn, x['player_id'], p['match_date'], surface, level) for x in (p, q))
        raw_diffs = {}
        for k in TO.RAW:
            calc = mine[k] - theirs[k] if None not in (mine[k], theirs[k]) else None
            ref_v = float(r[k]) if r.get(k) not in (None, '') else None
            if calc is None and ref_v is None:
                raw_diffs[k] = 0.0
            elif calc is None or ref_v is None:
                raw_diffs[k] = None
            else:
                raw_diffs[k] = round(abs(calc - ref_v), 8)
        parity.append(dict(
            match_id=r['match_id'], date=r['date'], tour=r['tour'], tier=r['tier'],
            csv_z_rating_model=csv_m,
            v1_diff=round(abs(lv1 - csv_m), 8) if csv_m is not None else None,
            v2_diff=round(abs(lv2 - csv_m), 8) if (csv_m is not None and lv2 is not None) else None,
            raw_facts_abs_diff=raw_diffs,
        ))

    bio_probe = probe_raw_bio(conn)
    denom = max(1, pair_ok)
    return dict(
        db=str(db_path),
        table_dir=str(table_dir),
        total_table_rows=len(rows),
        checked_rows=len(sample_rows),
        pair_ok=pair_ok,
        pair_fail=pair_fail,
        orient_mismatch=orient_mismatch,
        schema=schema,
        indoor_outdoor_counts=dict(io_counts),
        format_counts=dict(fmt_counts),
        both_sides_fill_rate={k: round(hist_nonnull[k] / denom, 4) for k in HIST_COLS},
        both_sides_rank_points_fill_rate=round(rank_pts_both / denom, 4),
        prior_match_lt_day_both_rate=round(prior_any_lt_day / denom, 4),
        prior_match_asof_strict_both_rate=round(prior_any_strict / denom, 4),
        any_side_prior_within_13d_rate=round(overlap_13d / denom, 4),
        raw_api_bio_probe=bio_probe,
        engine_parity=parity,
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--db', required=True)
    ap.add_argument('--table', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--parity-n', type=int, default=6)
    ap.add_argument('--coverage-sample', type=int, default=None, help='抽樣加速（留空 = 全量）')
    args = ap.parse_args()
    res = run_audit(args.db, args.table, parity_n=args.parity_n, coverage_sample=args.coverage_sample)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f"pair_ok={res['pair_ok']} pair_fail={res['pair_fail']} orient_mismatch={res['orient_mismatch']}")
    print('indoor_outdoor:', res['indoor_outdoor_counts'])
    print('overlap_13d_rate:', res['any_side_prior_within_13d_rate'], 'rank_points_rate:', res['both_sides_rank_points_fill_rate'])
    print('engine_parity:', [(x['match_id'], x.get('v1_diff'), x.get('v2_diff')) for x in res['engine_parity']])


if __name__ == '__main__':
    main()
