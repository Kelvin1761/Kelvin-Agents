"""歷史引擎回放：PIT 騎練評分擴展去 2019 起嘅舊季（docs/plans/2026-11-13-hkjc-historic-engine-replay.md 第 1 步）。

pit_backtest.load_all_rows 只讀 comprehensive_stats 嘅季（24_25 起），所以 2019–2024 回放時騎練評分全部中性。
呢度將 `_research_old_season_results/*.json`（同 full_day_results.json 同一格式）用同一個
build_comprehensive_stats.result_row 轉做同一 schema，接喺前面。只用喺 harness／回放，live 唔郁。
as-of 由 pit_backtest.inject_as_of 負責（只取賽日之前嘅行），所以多咗舊行唔會前視。
"""
from __future__ import annotations

import json
import gzip
import math
from collections import defaultdict
import sys
from pathlib import Path

import pandas as pd

_HERE = Path(__file__).resolve()
sys.path.insert(0, str(_HERE.parent))
import pit_backtest  # noqa: E402

bcs = pit_backtest.bcs
_ORIGINAL_LOAD_ALL_ROWS = pit_backtest.load_all_rows    # 包裝會換走 pit_backtest.load_all_rows，要留住原版（否則無限遞迴）
OLD_DIR = bcs.HK_RACING / "_research_old_season_results"


def old_season_rows(before: str) -> pd.DataFrame:
    """舊季賽果 → race_results schema；只取 `before` 之前嘅日子（避免同正式季重疊）。"""
    rows = []
    for fp in sorted(OLD_DIR.glob("*.json")):
        day = fp.stem
        if day >= before:
            continue
        try:
            data = json.loads(fp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for race_key, race in data.items():
            if not isinstance(race, dict):
                continue
            header = bcs.race_header(race)
            for row in race.get("results", []):
                rec = bcs.result_row(day, race_key, race, row, header)
                if rec is not None:
                    rows.append(rec)
    df = pd.DataFrame(rows)
    if not df.empty:
        df["Date"] = df["Date"].astype(str)
        df["SeasonTag"] = df["Date"].map(pit_backtest._season_tag)
    return df


# Official horse-page supplements for three truncated old-season result days.
GAP_DAYS = {'2022-12-24', '2023-02-22', '2024-02-15'}


def recover_profile_rows(frame, archive, days=GAP_DAYS):
    """Anchor the official season race index on the available result rows of each day.
    Recover only observed starts; the horse page has no racecard number.
    """
    from hkjc_racing_engine.starts import is_valid_start
    from hkjc_history_replay_build import _iso
    source = frame[frame.Date.isin(days)]
    if source.duplicated(['Date', 'HorseID']).any():
        raise ValueError('duplicate result identity on gap day')
    present = {(r.Date, r.HorseID): r for r in source.itertuples()}
    names = frame[['HorseID', 'Horse']].drop_duplicates().groupby('HorseID').Horse.agg(set)
    by_day = defaultdict(list)
    with gzip.open(archive, 'rt', encoding='utf-8') as stream:
        for horse in map(json.loads, stream):
            code = horse['horse_id'].rsplit('_', 1)[-1]
            for run in horse['runs']:
                day = _iso(run['date'])
                if day in days and is_valid_start(run['pos']):
                    track = run['venue_track']
                    if track.startswith(('沙田', '跑馬地')):
                        by_day[day].append((code, run))
    added = []
    for day in sorted(days):
        seen, offsets = set(), set()
        for code, run in by_day[day]:
            if code in seen:
                raise ValueError(f'duplicate start {day} {code}')
            seen.add(code)
            r = present.get((day, code))
            if r is None:
                continue
            if (int(run['pos']) != r.Rank or float(run['win_odds']) != r.Odds
                    or run['jockey'] != r.Jockey or run['trainer'] != r.Trainer):
                raise ValueError(f'conflicting official results {day} {code}')
            offsets.add(int(run['race_idx']) - int(r.RaceNo))
        if len(offsets) != 1 or not set(source.loc[source.Date == day, 'HorseID']) <= seen:
            raise ValueError(f'missing or conflicting official race index {day}')
        offset = offsets.pop()
        for code, run in by_day[day]:
            if (day, code) in present or not str(run['pos']).isdigit():
                continue
            if code not in names or len(names[code]) != 1:
                raise ValueError(f'missing or ambiguous name {day} {code}')
            venue = '沙田' if run['venue_track'].startswith('沙田') else '跑馬地'
            no = int(run['race_idx']) - offset
            raw = dict(pos=run['pos'], horse_name=next(iter(names[code])), draw=run['draw'],
                       jockey=run['jockey'], trainer=run['trainer'], actual_wt=run['actual_wt'],
                       horse_wt=run['body_wt'], running_positions=run['running_pos'], win_odds=run['win_odds'])
            if no <= 0 or not math.isfinite(float(raw['win_odds'])) or float(raw['win_odds']) < 1:
                raise ValueError(f'invalid official run {day} {code}')
            # Preserve only documented values, in the same schema as a result row.
            # The page uses M.SS.hh; result_row expects M:SS.hh.
            raw['finish_time'] = str(run.get('finish_time') or '').replace('.', ':', 1)
            track = run['venue_track'].removeprefix(venue)
            cls = str(run['class'])
            race_class = f'Class {cls}' if cls in ('1','2','3','4','5') else None
            course = f'草地 - {track[2:]} 賽道' if track.startswith('草地"') else None
            rec = bcs.result_row(day, no, {'race_no': no, 'venue': venue, 'sectional_times': track}, raw,
                                 dict(RaceClass=race_class, Going=run['going'], Course=course))
            rec.update(Distance=int(run['distance']), SeasonTag=pit_backtest._season_tag(day))
            if rec['HorseID'] != code:
                raise ValueError(f'conflicting horse identity {day} {code}')
            added.append(rec)
    return pd.DataFrame(added, columns=frame.columns)


def load_all_rows_extended() -> pd.DataFrame:
    cur = _ORIGINAL_LOAD_ALL_ROWS()
    first = str(cur["Date"].min())
    old = old_season_rows(first)
    if old.empty:
        return cur
    return pd.concat([old, cur], ignore_index=True, sort=False)


if __name__ == "__main__":
    df = load_all_rows_extended()
    print(df.groupby("SeasonTag").agg(rows=("Date", "size"), days=("Date", "nunique"),
                                      first=("Date", "min"), last=("Date", "max")).to_string())
    print("欄位：", list(df.columns))
