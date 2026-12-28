#!/usr/bin/env python3
"""建立 Phase 2 額外賽前公開因素表（sidecar tennis_ext.*.csv），嚴格只讀 DB、逐行對齊 tennis2。
用法：
    tennis-wong-choi/.venv/bin/python docs/experiments/patches/tennis_factors_20261228/build_extra_table.py \
        --db /Users/imac/Antigravity-repo/tennis-wong-choi/tennis_wc.db \
        --base <tennis2 表資料夾> \
        --out <輸出資料夾>
注意：產出嘅 z_switch_* / z_fatigue_* / z_extra_* 未入 colab_queue.DOMAIN_COLUMNS['tennis']，
一定要經覆核登記並同步去 scheduler repo 先可以通過 vq.py 守門！
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import sys
import time
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT / 'tennis-wong-choi' / 'src'))
sys.path.insert(0, str(HERE.parent / 'dimension_pair_20261224'))

import tennis_official as TO  # noqa: E402
from tennis_wc.model.features import feature_builder as F  # noqa: E402
from tennis_wc.model.history import clean_history_row  # noqa: E402

SWITCH_COLS = ('z_switch_diff', 'z_switch_surface_streak', 'z_switch_n30_surface')
FATIGUE_COLS = ('z_fatigue_days_gap', 'z_fatigue_m30', 'z_fatigue_svg30', 'z_fatigue_deciding30')
EXTRA_COLS = ('z_extra_df_rate', 'z_extra_hold_rate', 'z_extra_break_rate', 'z_extra_bp_conv',
              'z_extra_deciding', 'z_extra_comeback', 'z_extra_rank_pts')
ALL_NEW_COLS = (*SWITCH_COLS, *FATIGUE_COLS, *EXTRA_COLS)
OUT_COLUMNS = ['match_id', 'date', 'tour', *ALL_NEW_COLS]
CHUNK_ROWS = 24000
MAX_FILE_BYTES = 10_000_000
MAX_DATE = '2026-11-30'


def _mean(values, least=5):
    vals = [float(v) for v in values if v is not None]
    return sum(vals) / len(vals) if len(vals) >= least else None


def extra_facts(rows_strict, rows_recent, current_surface, day, rank_points):
    """純函式：單邊賽前額外特徵（方便單元測試驗證零未來洩漏與邊界）。
    rows_recent：match_date < day 且唔同 tournament_external_id，已按新到舊排好。
    rows_strict：通過 F.as_of_clause() 嘅近 364 日往績。
    """
    surf = (current_surface or '').strip().lower() or None
    near30 = (date.fromisoformat(day) - timedelta(days=30)).isoformat()

    # --- switch（場地轉換）---
    last_surf = (rows_recent[0].get('surface') or '').strip().lower() or None if rows_recent else None
    switch_diff = float(last_surf != surf) if (surf and last_surf) else None
    if surf and rows_recent:
        streak = 0
        for r in rows_recent:
            rs = (r.get('surface') or '').strip().lower() or None
            if rs == surf:
                streak += 1
            else:
                break
        switch_streak = math.log1p(streak)
    else:
        switch_streak = None
    switch_n30 = math.log1p(sum((r.get('surface') or '').strip().lower() == surf for r in rows_recent if r['match_date'] >= near30)) if surf else None

    # --- fatigue（跨週負荷／休息代理；唔等於實際打波日休息）---
    if rows_recent:
        gap_days = max(0, (date.fromisoformat(day) - date.fromisoformat(rows_recent[0]['match_date'])).days)
        fatigue_gap = math.log1p(min(gap_days, 90))
    else:
        fatigue_gap = None
    recent30 = [r for r in rows_recent if r['match_date'] >= near30]
    fatigue_m30 = math.log1p(len(recent30))
    svg_vals = [float(r['service_games_played']) for r in recent30 if r.get('service_games_played') is not None]
    if not recent30:
        fatigue_svg30 = 0.0
    elif svg_vals:
        fatigue_svg30 = math.log1p(sum(svg_vals))
    else:
        fatigue_svg30 = None
    # 注意：ingest_sackmann._deciding_set_won 只要 len(sets)>=3 就非空（BO5 直落三盤亦係非空），所以呢欄實際係「近 30 日打滿 3 盤或以上場數」代理
    fatigue_dec30 = math.log1p(sum(r.get('deciding_set_won') is not None for r in recent30))

    # --- extra（其他 DB 已有、未入 A、經 as_of_clause 嘅賽前統計）---
    df_rates = [float(r['double_fault_count']) / float(r['service_games_played'])
                for r in rows_strict
                if r.get('double_fault_count') is not None and r.get('service_games_played')]
    bp_conv = sum(float(r['break_points_converted']) for r in rows_strict
                  if r.get('break_points_converted') is not None and r.get('break_points_chances'))
    bp_ch = sum(float(r['break_points_chances']) for r in rows_strict
                if r.get('break_points_converted') is not None and r.get('break_points_chances'))
    comebacks = [r.get('comeback_after_losing_first_set') for r in rows_strict if r.get('lost_first_set')]
    return dict(
        z_switch_diff=switch_diff,
        z_switch_surface_streak=switch_streak,
        z_switch_n30_surface=switch_n30,
        z_fatigue_days_gap=fatigue_gap,
        z_fatigue_m30=fatigue_m30,
        z_fatigue_svg30=fatigue_svg30,
        z_fatigue_deciding30=fatigue_dec30,
        z_extra_df_rate=_mean(df_rates, 5),
        z_extra_hold_rate=_mean((r.get('hold_rate') for r in rows_strict), 5),
        z_extra_break_rate=_mean((r.get('break_rate') for r in rows_strict), 5),
        z_extra_bp_conv=(bp_conv / bp_ch if bp_ch >= 20 else None),
        z_extra_deciding=_mean((r.get('deciding_set_won') for r in rows_strict), 5),
        z_extra_comeback=_mean(comebacks, 3),
        _rank_pts=(float(rank_points) if (rank_points is not None and rank_points > 0) else None),
    )


def pair_extra(mine, theirs):
    """主體減對手（反對稱）；任一邊缺就留空。"""
    out = {}
    for col in ALL_NEW_COLS:
        if col == 'z_extra_rank_pts':
            a, b = mine['_rank_pts'], theirs['_rank_pts']
            out[col] = math.log(a / b) if (a is not None and b is not None and a > 0 and b > 0) else None
        else:
            a, b = mine[col], theirs[col]
            out[col] = (a - b) if (a is not None and b is not None) else None
    return out


def fetch_player_rows(conn, player_id, current_tourney, day):
    since = (date.fromisoformat(day) - timedelta(days=364)).isoformat()
    recent = [clean_history_row(r) for r in conn.execute(
        f"""SELECT * FROM player_match_history
            WHERE player_id=? AND match_date>=? AND match_date<?
              AND tournament_external_id!=?
              AND {F.active_clause()}
              AND source_provider IN ('jeff_sackmann','tennismylife_history')""",
        (player_id, since, day, current_tourney),
    ).fetchall()]
    recent.sort(key=lambda r: (r['match_date'], TO.round_order(r['round']), r['id']), reverse=True)
    strict = [clean_history_row(r) for r in conn.execute(
        f"""SELECT * FROM player_match_history
            WHERE player_id=? AND match_date>=? AND match_date<?
              {F.as_of_clause()}
              AND {F.active_clause()}
              AND source_provider IN ('jeff_sackmann','tennismylife_history')""",
        (player_id, since, day, *F.as_of_params(day, None)),
    ).fetchall()]
    strict.sort(key=lambda r: (r['match_date'], TO.round_order(r['round']), r['id']), reverse=True)
    return strict, recent


def find_pair(conn, match_id):
    p = conn.execute('SELECT * FROM player_match_history WHERE id=?', (int(match_id),)).fetchone()
    if p is None:
        raise ValueError(f'DB 搵唔到 match_id={match_id}')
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
        raise ValueError(f'match_id={match_id} 配唔到唯一對手（搵到 {len(others)}）')
    q = others[0]
    p, q = sorted((p, q), key=lambda r: r['player_id'])  # 同 tennis_replay.paired 一樣：player_id 細者先，唔係行號細者（I467）
    if hashlib.sha256(str(int(match_id)).encode()).digest()[0] & 1:
        p, q = q, p
    return p, q


def build(db_path, base_dir, out_dir, *, limit=None):
    began = time.time()
    base_files = sorted(Path(base_dir).glob('tennis.*.csv'))
    if not base_files:
        raise FileNotFoundError('搵唔到 tennis2 輸入表')
    base_rows = []
    for f in base_files:
        with f.open(newline='', encoding='utf-8') as stream:
            base_rows.extend(csv.DictReader(stream))
    if limit:
        base_rows = base_rows[:limit]

    conn = TO.Conn(db_path)
    TO.patch(conn)
    reader = F.RankingReader(conn)
    out_rows = []
    nonnull = {c: 0 for c in ALL_NEW_COLS}
    for i, row in enumerate(base_rows, 1):
        mid = int(row['match_id'])
        day = row['date']
        if day > MAX_DATE:
            raise ValueError(f'見到 dev 截止日之後嘅日期：{day}')
        p, q = find_pair(conn, mid)
        if int(p['won']) != int(float(row['y'])) or p['match_date'] != day or p['tour'].upper() != row['tour'].upper():
            raise ValueError(f'match_id={mid} 主體方向或者日期／巡迴賽同 tennis2 唔一致')
        surface = (p.get('surface') or '').strip().lower() or None
        sides = []
        for side in (p, q):
            strict, recent = fetch_player_rows(conn, side['player_id'], side['tournament_external_id'], day)
            rp = reader.select(side['player_id'], day).get('ranking_points')
            sides.append(extra_facts(strict, recent, surface, day, rp))
        diff = pair_extra(sides[0], sides[1])
        rec = dict(match_id=mid, date=day, tour=row['tour'], **diff)
        for c in ALL_NEW_COLS:
            if diff[c] is not None:
                nonnull[c] += 1
        out_rows.append(rec)
        if i % 2000 == 0 or i == len(base_rows):
            print(i, '/', len(base_rows), day, f'{(time.time() - began) / i:.3f}s/場', flush=True)

    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    files = {}
    for i in range(0, len(out_rows), CHUNK_ROWS):
        p = out_path / f'tennis_ext.{i // CHUNK_ROWS}.csv'
        with p.open('w', newline='', encoding='utf-8') as f:
            w = csv.DictWriter(f, OUT_COLUMNS)
            w.writeheader()
            w.writerows(out_rows[i:i + CHUNK_ROWS])
        size = p.stat().st_size
        if size > MAX_FILE_BYTES:
            raise ValueError(f'{p.name} 超過 10MB（{size} bytes）')
        files[p.name] = dict(bytes=size, sha256=hashlib.sha256(p.read_bytes()).hexdigest())
    assert len(files) <= 20, '輸出超過 20 檔'
    report = dict(
        rows=len(out_rows),
        files=files,
        fill_rate={c: round(nonnull[c] / max(1, len(out_rows)), 4) for c in ALL_NEW_COLS},
        seconds=round(time.time() - began, 1),
    )
    (out_path / 'build-report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return report


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--db', required=True)
    ap.add_argument('--base', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--limit', type=int, default=None)
    args = ap.parse_args()
    rep = build(args.db, args.base, args.out, limit=args.limit)
    print(json.dumps(rep, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
