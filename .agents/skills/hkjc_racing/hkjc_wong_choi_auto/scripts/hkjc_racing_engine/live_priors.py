from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo
import os
from pathlib import Path
import re
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[6]
import sys as _sys; _sys.path.insert(0, str(ROOT))
from wongchoi_paths import HK_RACING, is_materialized_file
STATS_ROOT = Path(os.environ.get("WC_HKJC_STATS_ROOT") or HK_RACING / "HKJC_Race_Results_Database" / "comprehensive_stats")
TRAINER_RECENCY_PATH = STATS_ROOT / "experimental" / "trainer_recency_90d_stats.csv"


HKJC_TZ = ZoneInfo("Asia/Hong_Kong")


def hk_today() -> date:
    """Today's date in Hong Kong, where the race date is defined.

    The scheduler runs on a Sydney Mac (3h ahead in AEDT), whose local date
    turns over at 21:00 HK.  A Happy Valley card re-scored by the 23:30 /
    00:30 Sydney slots was then treated as a historical replay and lost every
    jockey/trainer prior mid-meeting (2026-11-11: 85 of 107 ranks moved).
    """
    return datetime.now(HKJC_TZ).date()


def _parse_as_of_date(value) -> date | None:
    text = str(value or "").strip().replace("/", "-")
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


_UNKNOWN_DATE_WARNED = False


def _warn_unknown_race_date() -> None:
    """Flag (once per process) that a race was scored without a race date."""
    global _UNKNOWN_DATE_WARNED
    if _UNKNOWN_DATE_WARNED:
        return
    _UNKNOWN_DATE_WARNED = True
    import sys
    print(
        "⚠️ temporal guard: race_date 未知（Logic 冇 race_date、資料夾冇 YYYY-MM-DD 前綴）"
        " —— 最新季度騎練統計／層級表一律當中性（fail-closed）。",
        file=sys.stderr,
    )


LIVE_CARD_ENV = "WC_HKJC_LIVE_CARD"


class LiveCardDateMismatch(RuntimeError):
    """A run declared as a live card was about to be scored as a replay."""


def _live_card_tripwire(as_of_date) -> None:
    """Fail loudly instead of silently scoring a live card as a replay.

    The scheduler's pre-race / lineup runs set ``WC_HKJC_LIVE_CARD=1``.  On
    those runs the race is by definition live, so "not live" can only mean the
    date logic is wrong (2026-10-07 and 2026-11-11: a Sydney-host date check
    withheld every jockey/trainer prior mid-card and the board published it).
    A failed run keeps the last good board; a wrong run replaces it.
    Replays and research never set the variable and keep the fail-closed path.
    """
    if os.environ.get(LIVE_CARD_ENV) != "1":
        return
    raise LiveCardDateMismatch(
        f"{LIVE_CARD_ENV}=1 但 race_date={as_of_date!r} 被判為非 live"
        f"（香港今日 {hk_today().isoformat()}）—— 拒絕用回放模式評 live 場次"
    )


def is_live_race_date(as_of_date) -> bool:
    """True only for a known race date that is today or later (live card).

    Unknown dates are NOT live: an archived Logic without ``race_date`` used to
    be treated as live and silently read the latest-season snapshots (fail-open,
    EXP-20261015-02).
    """
    requested = _parse_as_of_date(as_of_date)
    if requested is None:
        _warn_unknown_race_date()
        _live_card_tripwire(as_of_date)
        return False
    if requested >= hk_today():
        return True
    _live_card_tripwire(as_of_date)
    return False


def temporal_source_is_safe(source, as_of_date=None) -> bool:
    """Reject current/full-season priors when replaying a historical race.

    Live/current-date scoring may use the latest materialized pre-race files.
    Historical scoring requires an explicitly injected point-in-time source
    whose cutoff matches that meeting date.  An unknown race date is unsafe
    (fail-closed) and is flagged on stderr.
    """
    requested = _parse_as_of_date(as_of_date)
    if requested is None:
        # No date = cannot prove the race is live.  Allowing it let every
        # caller that skipped `race_date` read the full-season snapshot,
        # including the race's own result (騎練分 in-race AUC +0.016,
        # EXP-20261014-10).  Fail closed and say so once per process.
        _warn_missing_as_of_date()
        _live_card_tripwire(as_of_date)
        return False
    if requested >= hk_today():
        # 同日賽後重評：統計已經重建到當日賽果，即係包含呢場自己嘅結果。
        # 來源冇記錄最後賽果日（舊檔、embedded）照舊放行；賽前正常 live
        # （最後賽果日 < 賽日）完全不變。
        latest = _parse_as_of_date(getattr(source, "latest_result_date", None))
        if latest is None or latest < requested:
            return True
        if not getattr(source, "_same_day_warned", False):
            try:
                source._same_day_warned = True
            except AttributeError:
                pass
            print(
                f"⚠️ temporal guard：{type(source).__name__} 最後賽果日 {latest.isoformat()}"
                f" ≥ 賽日 {requested.isoformat()}（已含當日賽果）—— 呢個來源當中性。",
                file=sys.stderr,
            )
        if os.environ.get(LIVE_CARD_ENV) == "1":
            raise LiveCardDateMismatch(
                f"{LIVE_CARD_ENV}=1 但 race_date={as_of_date!r} 嘅騎練統計已含"
                f" {latest.isoformat()} 賽果 —— 拒絕用賽後統計評 live 場次"
            )
        return False
    _live_card_tripwire(as_of_date)
    mode = str(getattr(source, "temporal_mode", "") or "")
    source_date = _parse_as_of_date(getattr(source, "as_of_date", None))
    return mode == "point_in_time" and source_date == requested


_MISSING_AS_OF_WARNED = False


def _warn_missing_as_of_date() -> None:
    global _MISSING_AS_OF_WARNED
    if _MISSING_AS_OF_WARNED:
        return
    _MISSING_AS_OF_WARNED = True
    print(
        "⚠️ HKJC 騎練 prior：race_context 冇 race_date，當歷史場次處理（中性）。"
        "live 評分要經 orchestrator 寫入 race_date。",
        file=sys.stderr,
    )


class EmbeddedLogicPrior:
    """Aggregates embedded in archived Logic files carry no as-of provenance."""

    temporal_mode = "embedded_logic_aggregate"
    as_of_date = None


EMBEDDED_LOGIC_PRIOR = EmbeddedLogicPrior()


class EmptyRatings:
    temporal_mode = "historical_guard_neutral"
    as_of_date = None

    @staticmethod
    def lookup(group: str, raw_name: str):
        del group, raw_name
        return None


class EmptyTrainerSignalPriors:
    temporal_mode = "historical_guard_neutral"
    as_of_date = None

    def __init__(self) -> None:
        self.combo = {}
        self.jockey_distance = {}
        self.trainer_distance = {}
        self.jockey_change = {}


_EMPTY_RATINGS = EmptyRatings()
_EMPTY_TRAINER_SIGNAL_PRIORS = EmptyTrainerSignalPriors()


def empty_trainer_signal_priors() -> EmptyTrainerSignalPriors:
    """Return the shared neutral object used by the historical-date guard."""
    return _EMPTY_TRAINER_SIGNAL_PRIORS

_SEASON_STATS_RE = re.compile(r"^\d{2}_\d{2}$")
_FALLBACK_SEASONS = ("24_25", "25_26")


def _season_stats_dirs(root: Path = STATS_ROOT) -> list[Path]:
    """Return every materialized stats season instead of freezing at 25/26.

    The two historical seasons remain the safe fallback when a cloud-backed
    directory cannot be listed.  Newly generated seasons are picked up by the
    next scoring process without changing model weights.
    """
    try:
        found = sorted(
            path for path in root.iterdir()
            if path.is_dir() and _SEASON_STATS_RE.fullmatch(path.name)
        )
    except OSError:
        found = []
    if found:
        return found
    return [root / season for season in _FALLBACK_SEASONS]


def _general_prior_paths(relative_path: str) -> list[Path]:
    return [season_dir / relative_path for season_dir in _season_stats_dirs()]


GENERAL_PRIOR_FILES = {
    "combo": _general_prior_paths("general_pre_race_priors/jockey_trainer_combo_priors.csv"),
    "jockey_distance": _general_prior_paths("jockey_distance_stats.csv"),
    "trainer_distance": _general_prior_paths("trainer_distance_stats.csv"),
    "jockey_change": _general_prior_paths("general_pre_race_priors/jockey_change_priors.csv"),
    "jockey_draw": _general_prior_paths("jockey_draw_performance.csv"),
}


# 所有已生成賽季 master stats → 逐個騎師/練馬師連續實績評分（取代舊人手層級表做主要來源）。
# ML 驗證（2026-07-08，15賽日/153場 10/5 train-test）：以下參數（A7 組合）
# FULL gold 3.9→6.5 / good 22.9→27.5 / champ 24.8→27.5 / t3c 54.2→55.6 / min 持平，
# 代價 single 87.6→84.3。負面縮放（騎師×0.5、練馬師×0.25＋floor 58）係保 single
# 嘅關鍵；再狠嘅版本 TEST 倒退。
JT_RATING_PARAMS = {
    "k": 100.0,            # EB shrink 樣本
    "a_place": 0.5,        # 上名率超額 → 分數
    "b_win": 0.6,          # 勝率超額 → 分數
    "jockey_neg_scale": 0.5,
    "trainer_neg_scale": 0.25,
    "trainer_floor": 58.0,
    # 兩季 EB：按「季齡」加權（本季、上季），兩季前唔用。
    # 練馬師上季×0.3：馬房狀態季節性強（例：沈集成 24/25 勝率7.8% → 25/26 12.5%
    # 爭榜首），本季加權先反映到；backtest TEST 完全一致、TRAIN 只 1-2 場雜訊差。
    # 騎師唔衰減（測過上季 .5 無得益）。
    # ⚠️ 2026-10-10（EXP-20261010-01）：之前寫死標籤 "24_25" 做舊季，換季之後
    # 25/26 同 26/27 都當 ×1.0、24/25 仲喺度，「本季加權」靜靜失效。
    "season_weights": {"trainer": (1.0, 0.3), "jockey": (1.0, 1.0)},
    # 細樣本×層級先驗 Bayesian blend：預設熄（blend_below=0）。
    # Backtest 證實開咗會蝕 TEST good −3.7pp（主要係布浩榮呢類「有tier但HK數據差」
    # 被拉高）。真正一次性客串本身無 master-stats row → 已自動 fallback 層級表/海外
    # G1 邏輯；有少量數據嘅新騎師交俾 EB shrink（自然貼近60中性）。
    "blend_below": 0.0,
    "blend_k": 100.0,
}

def season_tag_for_date(day) -> str:
    """HKJC season tag ("26_27") for a date; the season turns over in August."""
    if isinstance(day, str):
        day = date.fromisoformat(day[:10])
    start = day.year if day.month >= 8 else day.year - 1
    return f"{start % 100:02d}_{(start + 1) % 100:02d}"


def _current_season_tag() -> str:
    """Season the live snapshot is scored in (patched by replay tests)."""
    return season_tag_for_date(hk_today())


def season_weight(group: str, season_tag: str, current_tag: str) -> float:
    """Weight for one season's J/T record by its age relative to ``current_tag``."""
    weights = JT_RATING_PARAMS["season_weights"][group]
    try:
        age = int(current_tag[:2]) - int(str(season_tag)[:2])
    except (TypeError, ValueError):
        return 0.0
    return float(weights[age]) if 0 <= age < len(weights) else 0.0


def _master_stats_paths(group: str) -> list[tuple[Path, str]]:
    return [
        (season_dir / f"{group}_master_stats.csv", season_dir.name)
        for season_dir in _season_stats_dirs()
    ]


MASTER_STATS_FILES = {
    "jockey": _master_stats_paths("jockey"),
    "trainer": _master_stats_paths("trainer"),
}


def _is_materialized_file(path: Path) -> bool:
    """Compatibility alias for the shared cloud-materialization check."""
    return is_materialized_file(path)


def _read_prior_csv(path: Path, required_columns: tuple[str, ...]) -> pd.DataFrame | None:
    if not _is_materialized_file(path):
        return None
    try:
        frame = pd.read_csv(path, encoding="utf-8-sig")
    except (OSError, UnicodeError, pd.errors.ParserError):
        return None
    if any(column not in frame.columns for column in required_columns):
        return None
    return frame


_PRIOR_SOURCE_MANIFEST: list[dict] | None = None
_PRIOR_SOURCE_MANIFEST_KEY: tuple[str, ...] | None = None


def prior_source_manifest() -> list[dict]:
    """Small reproducibility manifest; never forces a cloud download."""
    global _PRIOR_SOURCE_MANIFEST, _PRIOR_SOURCE_MANIFEST_KEY
    paths = {path for group in GENERAL_PRIOR_FILES.values() for path in group}
    paths.update(path for group in MASTER_STATS_FILES.values() for path, _weight in group)
    cache_key = tuple(sorted(str(path) for path in paths))
    if _PRIOR_SOURCE_MANIFEST is not None and _PRIOR_SOURCE_MANIFEST_KEY == cache_key:
        return [dict(row) for row in _PRIOR_SOURCE_MANIFEST]
    rows = []
    for path in sorted(paths):
        try:
            info = path.stat()
            materialized = _is_materialized_file(path)
            size = info.st_size
            modified_ns = info.st_mtime_ns
        except OSError:
            materialized = False
            size = 0
            modified_ns = 0
        try:
            label = str(path.relative_to(STATS_ROOT))
        except ValueError:
            label = path.name
        rows.append(
            {
                "source": label,
                "materialized": materialized,
                "size": size,
                "modified_ns": modified_ns,
            }
        )
    _PRIOR_SOURCE_MANIFEST = rows
    _PRIOR_SOURCE_MANIFEST_KEY = cache_key
    return [dict(row) for row in rows]


class JockeyTrainerRatings:
    """{name: {score, starts, win_rate, place_rate}}，EB shrink 連續評分。"""

    def __init__(self) -> None:
        self.temporal_mode = "latest_season_snapshot"
        self.as_of_date = None
        self.jockey = self._build("jockey")
        self.trainer = self._build("trainer")
        # build_comprehensive_stats 每季寫 stats_meta.json；取最遲嗰季。
        self.latest_result_date = None
        season_dirs = {path.parent for group in MASTER_STATS_FILES.values() for path, _tag in group}
        for season_dir in sorted(season_dirs):
            meta_path = season_dir / "stats_meta.json"
            if not _is_materialized_file(meta_path):
                continue
            try:
                import json
                value = json.loads(meta_path.read_text(encoding="utf-8")).get("latest_result_date")
            except (OSError, ValueError, AttributeError):
                continue
            parsed = _parse_as_of_date(value)
            if parsed and (self.latest_result_date is None or parsed.isoformat() > self.latest_result_date):
                self.latest_result_date = parsed.isoformat()

    def _build(self, group: str) -> dict[str, dict]:
        p = JT_RATING_PARAMS
        col = "Jockey" if group == "jockey" else "Trainer"
        neg_scale = p["jockey_neg_scale"] if group == "jockey" else p["trainer_neg_scale"]
        floor = 0.0 if group == "jockey" else p["trainer_floor"]
        frames = []
        current = _current_season_tag()
        for path, tag in MASTER_STATS_FILES[group]:
            season_w = season_weight(group, tag, current)
            if season_w <= 0:
                continue
            df_season = _read_prior_csv(path, (col, "Wins", "Starts", "Places"))
            if df_season is None:
                continue
            for c in ("Wins", "Starts", "Places"):
                df_season[c] = pd.to_numeric(df_season[c], errors="coerce").fillna(0.0) * season_w
            frames.append(df_season[[col, "Wins", "Starts", "Places"]])
        if not frames:
            return {}
        df = pd.concat(frames, ignore_index=True)
        df = df.groupby(col)[["Wins", "Starts", "Places"]].sum().reset_index()
        total_starts = float(df["Starts"].sum()) or 1.0
        g_win = float(df["Wins"].sum()) / total_starts
        g_place = float(df["Places"].sum()) / total_starts
        out: dict[str, dict] = {}
        for row in df.to_dict(orient="records"):
            starts = float(row["Starts"] or 0.0)
            if starts <= 0:
                continue
            win_sh = (float(row["Wins"]) + p["k"] * g_win) / (starts + p["k"])
            place_sh = (float(row["Places"]) + p["k"] * g_place) / (starts + p["k"])
            delta = p["b_win"] * (win_sh - g_win) * 100 + p["a_place"] * (place_sh - g_place) * 100
            if delta < 0:
                delta *= neg_scale
            score = 60.0 + delta
            if floor:
                score = max(score, floor)
            out[str(row[col]).strip()] = {
                "score": max(0.0, min(100.0, score)),
                "starts": starts,
                "win_rate": float(row["Wins"]) / starts * 100.0,
                "place_rate": float(row["Places"]) / starts * 100.0,
            }
        return out

    def lookup(self, group: str, raw_name: str) -> dict | None:
        table = self.jockey if group == "jockey" else self.trainer
        name = str(raw_name or "").strip()
        if not name:
            return None
        hit = table.get(name)
        if hit is not None:
            return hit
        for key, value in table.items():
            if key and (key in name or name in key):
                return value
        return None


_JT_RATINGS: JockeyTrainerRatings | None = None
_RECENCY_TRAINER_RATINGS = None


def get_jt_ratings(as_of_date=None):
    global _JT_RATINGS
    if _JT_RATINGS is None:
        _JT_RATINGS = JockeyTrainerRatings()
    if not temporal_source_is_safe(_JT_RATINGS, as_of_date):
        return _EMPTY_RATINGS
    return _JT_RATINGS


class RecencyTrainerRatings:
    """Shadow-only 90-day date-decayed trainer master ratings."""

    temporal_mode = "latest_recency_snapshot"

    def __init__(self) -> None:
        self.as_of_date = None
        self.latest_result_date = None
        self.half_life_days = None
        self.trainer = self._build()

    def _build(self) -> dict[str, dict]:
        required = (
            "Trainer", "Wins", "Starts", "Places", "AsOfDate",
            "LatestResultDate", "HalfLifeDays",
        )
        frame = _read_prior_csv(TRAINER_RECENCY_PATH, required)
        if frame is None or frame.empty:
            return {}
        self.as_of_date = str(frame["AsOfDate"].iloc[0])
        self.latest_result_date = str(frame["LatestResultDate"].iloc[0])
        self.half_life_days = int(float(frame["HalfLifeDays"].iloc[0]))
        for column in ("Wins", "Starts", "Places"):
            frame[column] = pd.to_numeric(frame[column], errors="coerce").fillna(0.0)
        total = float(frame["Starts"].sum()) or 1.0
        global_win = float(frame["Wins"].sum()) / total
        global_place = float(frame["Places"].sum()) / total
        params = JT_RATING_PARAMS
        output = {}
        for row in frame.to_dict("records"):
            starts = float(row["Starts"] or 0.0)
            if starts <= 0:
                continue
            win_shrunk = (float(row["Wins"]) + params["k"] * global_win) / (starts + params["k"])
            place_shrunk = (float(row["Places"]) + params["k"] * global_place) / (starts + params["k"])
            delta = (
                params["b_win"] * (win_shrunk - global_win) * 100.0
                + params["a_place"] * (place_shrunk - global_place) * 100.0
            )
            if delta < 0:
                delta *= params["trainer_neg_scale"]
            score = max(float(params["trainer_floor"]), 60.0 + delta)
            output[str(row["Trainer"]).strip()] = {
                "score": max(0.0, min(100.0, score)),
                "starts": starts,
                "win_rate": float(row["Wins"]) / starts * 100.0,
                "place_rate": float(row["Places"]) / starts * 100.0,
                "as_of_date": self.as_of_date,
                "latest_result_date": self.latest_result_date,
                "half_life_days": self.half_life_days,
            }
        return output

    def lookup(self, raw_name: str) -> dict | None:
        name = str(raw_name or "").strip()
        if not name:
            return None
        hit = self.trainer.get(name)
        if hit is not None:
            return hit
        for key, value in self.trainer.items():
            if key and (key in name or name in key):
                return value
        return None


def get_recency_trainer_rating(raw_name: str, *, as_of_date=None) -> dict | None:
    """Return the registered shadow rating; historical latest-file use is blocked."""
    global _RECENCY_TRAINER_RATINGS
    if _RECENCY_TRAINER_RATINGS is None:
        _RECENCY_TRAINER_RATINGS = RecencyTrainerRatings()
    source = _RECENCY_TRAINER_RATINGS
    if not temporal_source_is_safe(source, as_of_date):
        return None
    return source.lookup(raw_name)


class TrainerSignalPriors:
    def __init__(self) -> None:
        self.temporal_mode = "latest_season_snapshot"
        self.as_of_date = None
        self.combo = self._load_grouped(GENERAL_PRIOR_FILES["combo"], ["Jockey", "Trainer"])
        self.jockey_distance = self._load_grouped(GENERAL_PRIOR_FILES["jockey_distance"], ["Jockey", "Distance"])
        self.trainer_distance = self._load_grouped(GENERAL_PRIOR_FILES["trainer_distance"], ["Trainer", "Distance"])
        self.jockey_change = self._load_jockey_change()
        # 同 JockeyTrainerRatings：同一次 build 寫出，讀同一份 stats_meta.json。
        self.latest_result_date = None
        season_dirs = {
            parent
            for paths in GENERAL_PRIOR_FILES.values()
            for path in paths
            for parent in path.parents
            if _SEASON_STATS_RE.fullmatch(parent.name)
        }
        for season_dir in sorted(season_dirs):
            meta_path = season_dir / "stats_meta.json"
            if not _is_materialized_file(meta_path):
                continue
            try:
                import json
                value = json.loads(meta_path.read_text(encoding="utf-8")).get("latest_result_date")
            except (OSError, ValueError, AttributeError):
                continue
            parsed = _parse_as_of_date(value)
            if parsed and (self.latest_result_date is None or parsed.isoformat() > self.latest_result_date):
                self.latest_result_date = parsed.isoformat()

    def _load_grouped(self, paths: list[Path], keys: list[str]) -> dict[tuple[str, ...], dict]:
        required = tuple(keys) + ("Wins", "Starts", "Places")
        frames = [frame for path in paths if (frame := _read_prior_csv(path, required)) is not None]
        if not frames:
            return {}
        df = pd.concat(frames, ignore_index=True)
        for column in ("Wins", "Starts", "Places"):
            df[column] = pd.to_numeric(df[column], errors="coerce").fillna(0.0)
        if "Distance" in keys:
            # The engine looks up `(name, "1200")`. Since the 2026-10 stats rebuild
            # 25_26/26_27 write `1200.0`, and concat turns every season into float,
            # so 騎師同程／練馬師同程 silently missed every runner from the
            # 2026-10-07 meeting on (EXP-20261018-02). PIT replays already
            # normalised this way (pit_backtest._grouped_priors).
            numeric = pd.to_numeric(df["Distance"], errors="coerce")
            df["Distance"] = [
                str(int(value)) if pd.notna(value) else str(raw).strip()
                for value, raw in zip(numeric, df["Distance"])
            ]
        grouped = df.groupby(keys, dropna=False)[["Wins", "Starts", "Places"]].sum().reset_index()
        records: dict[tuple[str, ...], dict] = {}
        for row in grouped.to_dict(orient="records"):
            starts = float(row.get("Starts", 0.0) or 0.0)
            wins = float(row.get("Wins", 0.0) or 0.0)
            places = float(row.get("Places", 0.0) or 0.0)
            key = tuple(str(row[item]).strip() for item in keys)
            records[key] = {
                "starts": starts,
                "wins": wins,
                "places": places,
                "win_rate": (wins / starts * 100.0) if starts else 0.0,
                "place_rate": (places / starts * 100.0) if starts else 0.0,
            }
        return records

    def _load_jockey_change(self) -> dict[bool, dict]:
        required = ("JockeyChanged", "Wins", "Starts", "Places")
        frames = [
            frame
            for path in GENERAL_PRIOR_FILES["jockey_change"]
            if (frame := _read_prior_csv(path, required)) is not None
        ]
        if not frames:
            return {}
        df = pd.concat(frames, ignore_index=True)
        df["Wins"] = pd.to_numeric(df["Wins"], errors="coerce").fillna(0.0)
        df["Starts"] = pd.to_numeric(df["Starts"], errors="coerce").fillna(0.0)
        df["Places"] = pd.to_numeric(df["Places"], errors="coerce").fillna(0.0)
        grouped = df.groupby("JockeyChanged", dropna=False)[["Wins", "Starts", "Places"]].sum().reset_index()
        records: dict[bool, dict] = {}
        for row in grouped.to_dict(orient="records"):
            changed = str(row["JockeyChanged"]).strip().lower() == "true"
            starts = float(row["Starts"] or 0.0)
            wins = float(row["Wins"] or 0.0)
            places = float(row["Places"] or 0.0)
            records[changed] = {
                "starts": starts,
                "wins": wins,
                "places": places,
                "win_rate": (wins / starts * 100.0) if starts else 0.0,
                "place_rate": (places / starts * 100.0) if starts else 0.0,
            }
        return records
