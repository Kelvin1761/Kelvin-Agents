#!/usr/bin/env python3
"""AU 通用假設 forward（shadow）引擎 —— 每個預先登記嘅假設係一個 arm（自學循環 P0，Kelvin 2026-11-26）。

同 `au_h1_forward.py`（EXP-20261125-11）同一套做法，只係將「加咩 shift」抽出嚟做 arm 規格，之後自學循環
（docs/plans/2026-11-26-self-learning-loop.md L4）提出嘅假設都喺 `ARMS` 加一行就得，唔使逐個寫新腳本。
H1 唔搬過嚟（已預先登記，code 唔郁）。

每個 arm：
    候選 ability = live ability + Σ w_k · term_k
    term 兩種：
      * `z:<leaf>`          場內標準化（(x − 場均) / 場內母體 SD；SD < 1e-9 → 0），leaf 讀快照 `Race_*_Auto_Scoring.csv`
      * `ind:<field><op><v>` 指示變數（0／1），field 讀快照 `Race_N_Logic.json` 嘅**原始欄位**（`LOGIC_FIELDS`：
                             days_since_last／prep_runs 讀 `python_auto.preparation_cycle`；venue_poor／trip_cut 由
                             `_data.track_stats_line`、`form_quality_runs`＋`race_analysis` 叫引擎同標籤同一個函數推導；
                             唔讀 `tags`（舊快照冇）；冇值 = 0，即唔喺組別）
    w 嚟自 arm 嘅 frozen.json（`docs/experiments/patches/au_hyp_forward/fit_frozen.py` 一次過 fit），載入時核對 sha256。
live 排名完全唔郁：只讀已發佈嘅賽前快照、喺記憶體入面加 shift。

數據、配對、判法、判決鎖、盲測全部同 H1（見 au_h1_forward docstring）：
  * 賽前快照 = `unified_reflector_core.select_prerace_snapshot`；冇就成個場次唔要。
  * 候選 shift 喺**成個賽前快照場**計好先 join 賽果。
  * cutoff = START 起第一次同時夠 target_days 同 target_races；之前嘅快照場次只做 walk-forward 校準。
  * 判法（合約 m3 追市場軌）：排名尺 v2 PASS 而且 `windowed_gap_change` 點估計 ≤ 0。
  * 判決鎖 `<資料根>/WongChoiControl/forward_verdicts/<arm id>.json`，判一次就凍結。
  * 未判：只報數量，`outcomes_visible=false`。

    python3 au_hypothesis_forward.py status   --arm EXP-… --output STATUS.json
    python3 au_hypothesis_forward.py evaluate --arm EXP-… --output STATUS.json
    python3 au_hypothesis_forward.py nightly  --work-dir DIR [--arm EXP-…]   # status，夠數就 evaluate 一次
    python3 au_hypothesis_forward.py list                                    # 列出 arm（排程逐個跑、各自逾時）
  判決只准喺生產語料（wongchoi_paths.AU_RACING）封；--output 唔准指去判決鎖目錄。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import operator
import os
import re
import sys
import tempfile
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

SCRIPT_DIR = Path(__file__).resolve().parent
SKILLS = SCRIPT_DIR.parents[2]
REPO = SKILLS.parents[1]
for _p in (str(SCRIPT_DIR), str(SKILLS / "shared_racing"), str(SKILLS / "shared_racing" / "scripts"), str(SKILLS / "shared_wong_choi"), str(REPO)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import learning_sealed_extract  # noqa: E402
import learning_snapshot_observer as observer  # noqa: E402
from immutable_snapshot import bounded_regular_read  # noqa: E402

from engine_score import engine_score, require_complete_delta  # noqa: E402  （混合排名：紙上測試一律用純引擎分）
import au_h1_forward as H1  # noqa: E402  （共用：race_z、_core、_float、meeting_list、_atomic_write）

CALIBRATION_SINCE = H1.CALIBRATION_SINCE
PATCH_DIR = REPO / "docs" / "experiments" / "patches" / "au_hyp_forward"
SOURCE_TAG = "prerace_snapshot"
OPS = {">=": operator.ge, "<=": operator.le, ">": operator.gt, "<": operator.lt, "==": operator.eq}


# ---------------------------------------------------------------- 欄位：全部由賽前快照 Race_N_Logic.json 嘅**原始欄位**抽
# 唔讀 `python_auto.tags`（舊快照冇）。組別定義一律叫引擎／覆盤本身嘅函數（一樣嘢只准一個標準）：
#   venue_poor → au_racing_engine.tags.venue_poor_from_raw（標籤「同場未上過名」同一個函數）
#   trip_cut   → au_racing_engine.stability.trip_change_from_runs（入分扣 −5 同標籤「大幅縮程」同一個函數）
#   prep_runs  → python_auto.preparation_cycle.completed_prep_runs（休後第三仗 ⇔ 2；引擎 preparation_cycle 輸出）
#   days_since_last + Term.bin → shared_racing/cohort_defs.days_bin（覆盤「隔 36–89 日」同一個函數）
def _field_venue_poor(horse: dict, race: dict):
    from au_racing_engine.source_alignment import clean_identity
    from au_racing_engine.tags import venue_poor_from_raw
    data = horse.get("_data") if isinstance(horse.get("_data"), dict) else {}
    prof = race.get("track_profile") if isinstance(race.get("track_profile"), dict) else {}
    mi = race.get("meeting_intelligence") if isinstance(race.get("meeting_intelligence"), dict) else {}
    venue = clean_identity(prof.get("venue") or mi.get("venue"))      # 同引擎 `_current_venue_name`
    got = venue_poor_from_raw(data.get("track_stats_line"), venue)
    return None if got is None else float(got)


def _field_trip_cut(horse: dict, race: dict):
    from au_racing_engine import stability
    data = horse.get("_data") if isinstance(horse.get("_data"), dict) else {}
    today = stability.distance_m(race.get("distance"))
    runs = data.get("form_quality_runs")
    if not today or not isinstance(runs, list) or not runs or not isinstance(runs[0], dict):
        return None
    _delta, change, last = stability.trip_change_from_runs(runs, float(today))
    if last is None:
        return None
    return 1.0 if change == "縮程" else 0.0


def _field_trial_1_frac(horse: dict, race: dict):
    """今輪（上一次正式賽之後；初出 = 全部）最近一課試閘嘅「名次 ÷ 試閘馬匹數」；冇今輪試閘／名次不明 = None。
    `fg_trials`／`fg_last_formal_date` 由引擎 `data_prep.refresh_trial_runs` 賽前寫低（只收今場之前嘅日期）。"""
    data = horse.get("_data") if isinstance(horse.get("_data"), dict) else {}
    trials, last = data.get("fg_trials"), str(data.get("fg_last_formal_date") or "")
    if not isinstance(trials, list):
        return None
    prep = [t for t in trials if isinstance(t, dict) and str(t.get("date") or "") > last]
    if not prep:
        return None
    latest = max(prep, key=lambda t: str(t["date"]))          # 同日兩課：取排喺前面嗰課
    pos, n = H1._float(latest.get("finish_pos")), H1._float(latest.get("starters"))
    if pos is None or n is None or not 1 <= pos <= n:         # 最近一課名次不明唔會退去再舊嗰課
        return None
    return pos / n


LOGIC_FIELDS = {
    "days_since_last": ("python_auto", "preparation_cycle", "days_since_last_run"),
    "prep_runs": ("python_auto", "preparation_cycle", "completed_prep_runs"),
    "venue_poor": _field_venue_poor,
    "trip_cut": _field_trip_cut,
    "trial_1_frac": _field_trial_1_frac,
}


@dataclass(frozen=True)
class Term:
    key: str            # frozen.json weights 嘅 key
    kind: str           # "z" | "ind" | "gap"（本駒值 − 同場有值馬平均；冇值／同場少過兩匹有值 = 0）
    name: str           # leaf（z）或者 LOGIC_FIELDS key（ind／gap）
    op: str = ""
    value: float = 0.0
    lower_exclusive: float | None = None   # ind：另加 name > lower_exclusive（例：0 < 日數 ≤ 14）
    bin: str = ""       # ind：非空 = 用 cohort_defs.days_bin(v) == bin（覆盤同一個相隔日數分段），唔睇 op／value

    def indicator(self, v) -> float:
        if v is None:
            return 0.0
        if self.bin:
            from cohort_defs import days_bin
            return 1.0 if days_bin(v) == self.bin else 0.0
        if self.lower_exclusive is not None and not v > self.lower_exclusive:
            return 0.0
        return 1.0 if OPS[self.op](v, self.value) else 0.0


@dataclass(frozen=True)
class Arm:
    id: str
    title: str
    source: str
    frozen: str          # PATCH_DIR 入面嘅檔名
    sha256: str
    start: str
    target_days: int
    target_races: int
    terms: tuple[Term, ...]
    # 自學登記 arm（SL-PR3c-2）先有；靜態 arm 全部留空，行為不變。
    registered_at: str = ""   # UTC ISO：只收呢個時間之後發佈嘅賽前快照
    end_date: str = ""        # 悉尼日期：過咗仍未夠數 = 封「未定」
    family_id: str = ""       # 自學家族（Holm）
    frozen_abs: str = ""      # learning/frozen/<id>/<sha>.json 絕對路徑
    drop_started: bool = False  # 快照發佈嗰刻已開跑嘅場次唔收（11:30 截止之外多一關；2026-12-24 起新 arm 先開）

    @property
    def registered(self) -> bool:
        return bool(self.registered_at)

    @property
    def frozen_path(self) -> Path:
        return Path(self.frozen_abs) if self.frozen_abs else PATCH_DIR / self.frozen

    @property
    def z_leaves(self) -> tuple[str, ...]:
        return tuple(t.name for t in self.terms if t.kind == "z")

    @property
    def logic_fields(self) -> tuple[str, ...]:
        return tuple(sorted({t.name for t in self.terms if t.kind in ("ind", "gap")}))


# 登記：加 arm = code 改動（要 Sol 覆核＋保存）。sha256 喺 fit 完之後先填，唔准之後改。
ARMS: dict[str, Arm] = {
    "EXP-20261126-01": Arm(
        "EXP-20261126-01", "H2 騎師＋練馬師分加重", "EXP-20261125-06 H2",
        "EXP-20261126-01.frozen.json", "669259094c0d2ee4bdb80d1bb5fdd9f82002e49ac39f1c1f7465d55cba75c76c", "2026-11-27", 60, 2000,
        (Term("jockey_score", "z", "jockey_score"), Term("trainer_score", "z", "trainer_score"))),
    "EXP-20261126-02": Arm(
        "EXP-20261126-02", "H3 休後狀態曲線（休 ≥90 日、隔 ≤14 日）", "EXP-20261125-06 H3",
        "EXP-20261126-02.frozen.json", "ac287683f5584635dc69d2cef6573aa53db2224dbc1a0af77ae94cfa7d5caf5b", "2026-11-27", 60, 2000,
        (Term("spell90", "ind", "days_since_last", ">=", 90.0),
         Term("backup14", "ind", "days_since_last", "<=", 14.0, lower_exclusive=0.0))),

    # ---- 2026-12-01 起四個「修正 arm」（EXP-20261201-05…08；自學循環假設帳 4 個 model_over／model_under 假設，
    #      Kelvin 2026-12-01）。term 只有一個 ind，欄位由快照原始欄位抽（見上面 LOGIC_FIELDS，唔讀 tags）。
    #      w 嚟自 fit_frozen.py（sha256 封印；fit 一次、唔准重 fit）。
    "EXP-20261201-05": Arm(
        "EXP-20261201-05", "同場未上過名 修正（venue_poor，模型高估）", "H-au-2026-11-26-1",
        "EXP-20261201-05.frozen.json", "0cd1ec087a6be6cad30a7fbe8e9a915361899c16ca2f154b11c697e731301070", "2026-12-01", 60, 2000,
        (Term("venue_poor", "ind", "venue_poor", ">=", 1.0),)),
    "EXP-20261201-06": Arm(
        "EXP-20261201-06", "休後第三仗 修正（completed_prep_runs = 2，模型低估）", "H-au-2026-11-26-2",
        "EXP-20261201-06.frozen.json", "c0086080676ec7df6e058bcada7343f974be6ff7c6134d6254ee16ecb5553c8a", "2026-12-01", 60, 2000,
        (Term("third_up", "ind", "prep_runs", "==", 2.0),)),
    "EXP-20261201-07": Arm(
        "EXP-20261201-07", "隔 36–89 日 修正（days_bin，模型高估）", "H-au-2026-11-26-3",
        "EXP-20261201-07.frozen.json", "3d4912cbae606eba1af39503a86cbc994112acb88ccfe757a28bc005b85dfd25", "2026-12-01", 60, 2000,
        (Term("days36_89", "ind", "days_since_last", bin="隔 36–89 日"),)),
    "EXP-20261201-08": Arm(
        "EXP-20261201-08", "大幅縮程 修正（trip_change 縮程，模型高估）", "H-au-2026-11-27-1",
        "EXP-20261201-08.frozen.json", "83300b01911b644717ee75a707381f69f31df4797c9d864dbcf014561e9bd502", "2026-12-01", 60, 2000,
        (Term("trip_cut", "ind", "trip_cut", ">=", 1.0),)),

    # ---- 今輪試閘名次（Kelvin 2026-12-24 批 D10；獨立 arm，唔入任何家族；只判一次、過關都要再問先入分）
    "EXP-20261224-46": Arm(
        "EXP-20261224-46", "今輪最近一課試閘名次（對同場有試閘嘅馬）", "EXP-20261224-22／D10",
        "EXP-20261224-46.frozen.json", "0be4c6bc10375f6fb7c9af91f18a42e337ad798a789184da674fdb0523fdc78b", "2026-12-26", 80, 2500,
        (Term("trial_1_frac", "gap", "trial_1_frac"),), drop_started=True),
}


# ---------------------------------------------------------------- 自學登記 arm（SL-PR3c-2）
# 由 learning registry（hash chain＋manifest＋frozen 權重）讀出，鎖內逐筆驗；單 arm 壞只隔離嗰個，
# 鏈斷 = 成個登記來源停（靜態 ARMS 照跑），由 runner 推 primary。永遠只寫 shadow，唔郁 live。
REGISTERED_LIST_FILE = "au-hyp-registered.json"
REGISTERED_FAMILIES: dict[str, dict] = {}   # registered() 填：family_id → 已驗封存家族（members／alpha／quarter）
SYDNEY_TZ = "Australia/Sydney"


def learning_root() -> Path:
    sys.path.insert(0, str(SKILLS / "shared_wong_choi"))
    from hypothesis_judge import control_root
    return Path(control_root())


def registered(root: Path | None = None) -> tuple[dict[str, Arm], list[dict], str | None]:
    """→ (登記 arm, 被隔離嘅 arm [{arm_id, reason}], 鏈錯誤或 None)。"""
    from zoneinfo import ZoneInfo
    try:
        root = Path(root) if root is not None else learning_root()
        import au_registered_arm as R          # 鏈檔唔見咗都要驗雙頭（Chain.verify：頭在檔無 = 錯）
        good, rejected = R.registered_arms(root)
    except Exception as exc:  # noqa: BLE001 — 鏈／鎖／import 壞 = 停登記來源，唔拖死靜態 arm
        return {}, [], f"{type(exc).__name__}: {exc}"
    arms: dict[str, Arm] = {}
    for item in good:
        m, c = item["manifest"], item["compiled"]
        REGISTERED_FAMILIES[m.get("family_id")] = item["family"]
        try:
            aid, dsl, sha = m["arm_id"], m["dsl"], m["power_report"]["frozen"]["sha256"]
            if c.same_mechanism_as in ('EXP-20261201-05', 'EXP-20261201-06', 'EXP-20261201-08') and c.same_mechanism_as in ARMS:
                raise ValueError('same mechanism already running: ' + c.same_mechanism_as)
            if aid in ARMS or aid in arms:
                raise ValueError("arm ID 撞咗")
            at = datetime.fromisoformat(m["registered_at"].replace("Z", "+00:00"))
            if at.tzinfo is None:
                raise ValueError("registered_at 冇時區")
            start = at.astimezone(ZoneInfo(SYDNEY_TZ)).date().isoformat()
            datetime.strptime(dsl["end_date"], "%Y-%m-%d")
            arms[aid] = Arm(aid, f"自學 {m.get('hypothesis_id')}（{c.term.bin or c.term.key}，{dsl['direction']}）",
                            f"learning:{m.get('hypothesis_id')}", sha + ".json", sha, start,
                            int(dsl["min_days"]), int(dsl["N"]), (c.term,),
                            registered_at=at.astimezone(timezone.utc).isoformat(), end_date=dsl["end_date"],
                            family_id=m["family_id"],
                            frozen_abs=str(root / "learning" / "frozen" / aid / (sha + ".json")))
        except (KeyError, TypeError, ValueError) as exc:
            rejected.append({"arm_id": m.get("arm_id"), "reason": f"{type(exc).__name__}: {exc}"})
    return arms, rejected, None


def all_arms(root: Path | None = None) -> dict[str, Arm]:
    return {**ARMS, **registered(root)[0]}


def write_registered_list(work_dir: Path, arms: dict[str, Arm], rejected: list, error: str | None) -> dict:
    """runner 同 tracker 共讀嘅同一份清單（tracker 唔自己再讀 registry）。"""
    doc = {"arms": [{"id": a.id, "title": a.title, "target_races": a.target_races, "target_days": a.target_days,
                     "end_date": a.end_date, "family_id": a.family_id, "frozen_sha256": a.sha256,
                     "status_file": status_file_name(a)} for a in arms.values()],
           "rejected": rejected, "registry_error": error,
           "generated_at": datetime.now(timezone.utc).isoformat()}
    H1._atomic_write(Path(work_dir) / REGISTERED_LIST_FILE, doc)
    return doc


def forward_sample(arm: Arm, races: list[dict]) -> list[dict]:
    """計數同判決共用嘅唯一樣本（Sol r1）：登記 arm = 登記後發佈、去重、forward 窗只到 end_date；靜態 arm 原樣。"""
    if not arm.registered:
        return races
    return [r for r in _after_registration(arm, races) if r["date"] < arm.start or r["date"] <= arm.end_date]


def _registration_sample(arm: Arm, races: list[dict]) -> tuple[list[dict], dict]:
    groups = defaultdict(list)
    for r in races:
        groups[(r["date"], r["meeting"], r["race"])].append(r)
    out, batch = [], []
    for key, entries in sorted(groups.items()):
        if key[0] < arm.start:
            out.append(entries[0])
        elif key[0] <= arm.end_date:
            for r in entries:
                batch.append({"entity_key": {"meeting": r["meeting"], "race": r["race"]},
                              "manifest_bytes": r.get("manifest_bytes"), "sources": r.get("sealed_sources", {}),
                              "comparison_only": not r.get("selected", True)})
    result = learning_sealed_extract.extract_racing_samples(
        "au", None, batch, registered_at=datetime.fromisoformat(arm.registered_at))
    accepted = {(e["entity_key"]["meeting"], e["entity_key"]["race"], e["manifest_sha256"])
                for e in result["samples"]}
    for key, entries in sorted(groups.items()):
        if not arm.start <= key[0] <= arm.end_date:
            continue
        eligible = [r for r in entries if r.get("selected", True) and (r["meeting"], r["race"], r.get("manifest_sha256")) in accepted]
        if eligible:
            out.append(max(eligible, key=lambda r: datetime.fromisoformat(r["published_at"])))
    return out, {k: v for k, v in result["excluded"].items() if v}



def _after_registration(arm: Arm, races: list[dict]) -> list[dict]:
    if not arm.registered:
        return races
    return _registration_sample(arm, races)[0]


def sydney_today() -> str:
    from zoneinfo import ZoneInfo
    if os.environ.get("WC_AU_RUN_DAY"):        # 夜間 run 跨午夜都用開工嗰日
        return datetime.fromisoformat(os.environ["WC_AU_RUN_DAY"]).date().isoformat()
    return datetime.now(ZoneInfo(SYDNEY_TZ)).date().isoformat()


class FrozenParamsChanged(RuntimeError):
    """frozen.json 唔係登記嗰份。"""


class AlreadyJudged(RuntimeError):
    """呢個 arm 已經判過。"""


def load_frozen(arm: Arm) -> dict:
    raw = arm.frozen_path.read_bytes()
    got = hashlib.sha256(raw).hexdigest()
    if got != arm.sha256:
        raise FrozenParamsChanged(f"{arm.frozen_path}: sha256 {got} ≠ 登記 {arm.sha256}")
    w = json.loads(raw)["weights"]
    if set(w) != {t.key for t in arm.terms}:
        raise FrozenParamsChanged(f"{arm.id}: frozen weights {sorted(w)} 同 terms 唔夾")
    return {k: float(v) for k, v in w.items()}


def term_values(arm: Arm, field: list[dict]) -> dict[str, np.ndarray]:
    """→ 每個 term 喺成個賽前場嘅值（z 已場內標準化）。fit 同 forward 共用，保證同一個定義。"""
    out = {}
    for t in arm.terms:
        if t.kind == "z":
            out[t.key] = H1.race_z([x[t.name] for x in field])
        elif t.kind == "ind":
            out[t.key] = np.array([t.indicator(x.get(t.name)) for x in field], float)
        elif t.kind == "gap":
            v = np.array([np.nan if x.get(t.name) is None else float(x[t.name]) for x in field], float)
            ok = np.isfinite(v)
            out[t.key] = np.where(ok, v - v[ok].mean(), 0.0) if ok.sum() >= 2 else np.zeros(len(field))
        else:
            raise ValueError(f"唔識 term kind {t.kind}")
    return out


def score_field(arm: Arm, field: list[dict], weights: dict) -> None:
    vals = term_values(arm, field)
    shift = sum(weights[k] * v for k, v in vals.items())
    for x, s in zip(field, np.broadcast_to(shift, (len(field),))):
        x["cand_ability"] = float(x["ability"] + s)


def candidate(races: list[dict]) -> list[dict]:
    return H1.candidate(races)


# ---------------------------------------------------------------- 判決鎖

def verdict_path(arm: Arm) -> Path:
    from wongchoi_paths import DATA_ROOT
    return Path(DATA_ROOT) / "WongChoiControl" / "forward_verdicts" / f"{arm.id}.json"


def verdict_storage_path(arm: Arm) -> Path:
    if arm.registered:
        return registered_family_lock_path(arm.family_id)
    return family_lock_path() if arm.id in CORRECTION_FAMILY else verdict_path(arm)


def load_verdict(arm: Arm) -> dict | None:
    family = verdict_storage_path(arm)
    if arm.registered:
        if not family.exists():
            return None
        record = json.loads(family.read_text(encoding="utf-8"))["arms"].get(arm.id)
        return {"experiment": arm.id, **record} if record else None
    if arm.id in CORRECTION_FAMILY and family.exists():
        record = json.loads(family.read_text(encoding="utf-8"))["arms"][arm.id]
        return {"experiment": arm.id, **record}
    p = verdict_path(arm)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def write_verdict_once(arm: Arm, evaluation: dict) -> Path:
    path = verdict_path(arm)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{arm.id}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"experiment": arm.id, "frozen_sha256": arm.sha256, "evaluation": evaluation},
                      fh, ensure_ascii=False, indent=1)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.link(tmp, path)
        except FileExistsError as exc:
            raise AlreadyJudged(f"{path} 已經有判決") from exc
    finally:
        os.unlink(tmp)
    return path


# ---------------------------------------------------------------- 讀賽前快照 + 賽果

def _logic_value(horse: dict, field: str, race: dict | None = None):
    spec = LOGIC_FIELDS[field]
    if callable(spec):
        try:
            return spec(horse, race or {})
        except Exception:  # noqa: BLE001 — 欄位讀唔到 = 唔喺組別（None），唔令成個場次死
            return None
    cur = horse
    for k in spec:
        cur = cur.get(k) if isinstance(cur, dict) else None
    return H1._float(cur) if cur not in (None, "") else None


NEEDS_FORM_QUALITY_RUNS = ("trip_cut",)


def _backfill_form_quality_runs(doc: dict, snapshot: Path, meeting_date: str, race_num: int) -> None:
    """舊快照（≈2026-10 中之前）冇存 `_data.form_quality_runs`（引擎賽前由 Formguide 即場重算，嗰陣未落盤）。
    要補就叫引擎自己嗰個 `refresh_form_quality`（同 live／au_dump_engine_leaves 一份 code），喺記憶體 copy 重算；
    只讀選定快照內封存嘅 Formguide，並只用 date < 賽日 嘅往績；冇封存來源就記缺值。"""
    import copy
    from au_racing_engine.data_prep import refresh_form_quality
    fresh = copy.deepcopy(doc)
    refresh_form_quality(fresh, Path(snapshot) / f"{meeting_date[5:]} Race {race_num} Facts.md",
                         meeting_date=meeting_date)
    for key, h in (doc.get("horses") or {}).items():
        d = h.get("_data") if isinstance(h, dict) else None
        if isinstance(d, dict) and "form_quality_runs" not in d:       # 已經存咗嘅馬唔郁
            d["form_quality_runs"] = ((fresh["horses"].get(key) or {}).get("_data") or {}).get("form_quality_runs") or []
        elif isinstance(h, dict) and not isinstance(d, dict):
            h["_data"] = {"form_quality_runs": ((fresh["horses"].get(key) or {}).get("_data") or {}).get("form_quality_runs") or []}


def load_logic_fields(snapshot: Path, race_num: int, fields: tuple[str, ...], meeting_dir: Path | None = None,
                      reader=None, witnessed=False) -> dict[int, dict]:
    """→ {馬號: {field: 值或 None}}；冇 Logic 檔 = {}（之後成場唔要）。
    `meeting_dir` 有畀 + 該場有馬冇 `form_quality_runs` 欄 → 先喺記憶體補（歷史快照；live 新快照已存，唔會觸發）。"""
    if not fields:
        return {}
    p = Path(snapshot) / f"Race_{race_num}_Logic.json"
    if reader is not None:                       # 判決路徑：只讀已驗 bytes（Sol r8）
        raw = reader(Path(snapshot), p.name)
        if raw is None:
            return {}
        doc = json.loads(raw.decode("utf-8"))
    else:
        if not p.exists():
            return {}
        doc = json.loads(p.read_text(encoding="utf-8"))
    horses = (doc.get("horses") or {})
    race = doc.get("race_analysis") if isinstance(doc.get("race_analysis"), dict) else {}
    out = {}
    for key, h in horses.items():
        try:
            n = int(float(h.get("horse_number") or key))
        except (TypeError, ValueError):
            continue
        out[n] = {f: _logic_value(h, f, race) for f in fields}
        if meeting_dir is not None:
            from learning_sealed_extract import au_atom_value
            atoms = {'venue_poor': 'venue:同場未上過名', 'prep_runs': 'prep:休後第三仗', 'trip_cut': 'trip:大幅縮程'}
            for f in set(fields) & atoms.keys():
                try:
                    matched = au_atom_value(h, race, Path(meeting_dir).name, atoms[f], witnessed=witnessed)
                    out[n][f] = None if matched is None else ((2.0 if matched else 0.0) if f == 'prep_runs' else float(matched))
                except (ValueError, TypeError, KeyError, AttributeError):
                    out[n][f] = None
    return out


def snapshot_start_times(snapshot: Path, meeting_dir: Path) -> dict[int, datetime]:
    """場號 → 開跑時間（UTC）；三份時間表逐場取**最早**，錯咗嘅遲時間遮唔住真開跑時間。冇檔／讀唔明 = 冇嗰場（只靠 11:30 截止）。

    同封存程序一樣，馬場當地日期唔係賽日嘅時間當壞資料唔收；誤用咗其他場嘅早時間只會少收一場，同賽果無關。
    認唔到馬場就用悉尼日期。
    """
    from au_venue_state import STATE_TIMEZONES, venue_state_exact
    venue = re.sub(r" Race \d+-\d+$", "", meeting_dir.name[10:].strip())
    local = ZoneInfo(STATE_TIMEZONES.get(venue_state_exact(venue), SYDNEY_TZ))
    out: dict[int, datetime] = {}
    for path in (snapshot / "Race_Start_Times.sealed.json", snapshot / "Race_Start_Times.json",
                 meeting_dir / "Race_Start_Times.json"):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))["races"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        for key, value in (raw.items() if isinstance(raw, dict) else ()):
            try:
                when = datetime.fromtimestamp(float(value), timezone.utc) if str(value).replace(".", "", 1).isdigit() \
                    else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
                when = when if when.tzinfo is not None else when.replace(tzinfo=local)
                if when.astimezone(local).date().isoformat() == meeting_dir.name[:10]:
                    out[int(key)] = min(when, out.get(int(key), when))
            except (ValueError, TypeError, OverflowError, OSError):
                continue
    return out


def snapshot_ready_at(snapshot: Path, created: datetime) -> datetime:
    """快照真正完成嘅時間：封存完成遲過建立就用封存完成。"""
    sealed = json.loads(bounded_regular_read(snapshot / "manifest.json")).get("sealed_completed_at")
    return max(created, datetime.fromisoformat(sealed)) if sealed else created


def collect_meeting(arm: Arm, meeting_dir: Path, core, weights: dict) -> tuple[list[dict], dict]:
    from live_record_exclusions import is_excluded
    from wongchoi_paths import SnapshotArchiveOffline

    info = {"source": "snapshot", "skipped_races": 0}
    if is_excluded("au", meeting_dir.name):
        return [], dict(info, source="excluded")
    results_file = core.find_existing_results_file("au", meeting_dir)
    if not results_file:
        return [], dict(info, source="no_results")
    try:
        snapshot, created, cutoff = (core.select_prerace_snapshot(
            meeting_dir, "au", calibration=meeting_dir.name[:10] < arm.start,
            registered_at=arm.registered_at if meeting_dir.name[:10] >= arm.start else None)
            if isinstance(core, StrictJudgeCore) else core.select_prerace_snapshot(meeting_dir, "au"))
    except SnapshotArchiveOffline:
        return [], dict(info, source="offline")
    if snapshot is None or created is None or cutoff is None or created >= cutoff:
        return [], dict(info, source="no_snapshot")
    ready = snapshot_ready_at(Path(snapshot), created) if arm.drop_started else created
    if ready >= cutoff:                                            # 截止前建立、截止後先封存完：唔收
        return [], dict(info, source="no_snapshot")
    candidates = []
    if arm.registered and meeting_dir.name[:10] >= arm.start:
        if isinstance(core, StrictJudgeCore):
            candidates = core.snapshot_candidates(meeting_dir)
        else:
            path = Path(snapshot)
            manifest_bytes = bounded_regular_read(path / "manifest.json")
            manifest = json.loads(manifest_bytes)
            names = {x.get("name") for x in manifest.get("files", [])}
            sources = {name: (path / name).read_bytes() for name in ("Race_Start_Times.sealed.json", "Race_Start_Times.json") if name in names}
            candidates = [(created, manifest_bytes, sources)]
    if arm.registered:
        selected_sha = hashlib.sha256(bounded_regular_read(Path(snapshot) / "manifest.json")).hexdigest()
    results = core.load_structured_results("au", Path(results_file))
    preds = core.load_prediction_rows(Path(snapshot), "au")
    date_s = meeting_dir.name[:10]
    starts = snapshot_start_times(Path(snapshot), meeting_dir) if arm.drop_started else {}
    races = []
    for race_num in sorted(results):
        try:
            require_complete_delta(preds.get(race_num, []))
        except (ValueError, TypeError):
            info["skipped_races"] += 1
            continue
        if int(race_num) in starts and ready >= starts[int(race_num)]:
            info["skipped_races"] += 1
            continue
        scratched = set(results[race_num].get("scratched_horse_numbers") or [])
        actual = {r["horse_no"]: r for r in results[race_num].get("results") or []
                  if r.get("horse_no") and r["horse_no"] not in scratched and 0 < int(r.get("placing") or 0) < 90}
        witnessed = False
        if "venue_poor" in arm.logic_fields:
            try:
                manifest_raw = bounded_regular_read(Path(snapshot) / "manifest.json")
                manifest = json.loads(manifest_raw)
                names = {x["name"] for x in manifest["files"]}
                sources = {n: bounded_regular_read(Path(snapshot) / n) for n in
                           ("Race_Start_Times.sealed.json", "Race_Start_Times.json") if n in names}
                ok, _, evidence = learning_sealed_extract.validate_sealed_extract(
                    "au", None, {"meeting": meeting_dir.name, "race": int(race_num)},
                    manifest_bytes=manifest_raw, sources=sources, extractor_id="au-v1")
                witnessed = bool(ok and evidence.get("observed_at"))
            except observer.WitnessOffline:
                # A missing observer is different from one race with no usable evidence.
                raise
            except (OSError, ValueError, KeyError, TypeError):
                witnessed = False
        logic = load_logic_fields(Path(snapshot), int(race_num), arm.logic_fields, meeting_dir,
                                  reader=getattr(core, "read_verified", None),
                                  witnessed=witnessed)
        field = []
        for p in sorted(preds.get(race_num, []), key=lambda q: q["horse_no"]):
            fs = p.get("factor_scores") or {}
            if p.get("ability_score") is None or any(fs.get(f) is None for f in arm.z_leaves) \
                    or (arm.logic_fields and p["horse_no"] not in logic):
                field = None
                break
            row = {"n": p["horse_no"], "name": p.get("horse_name"), "ability": engine_score(p)}
            row.update({f: float(fs[f]) for f in arm.z_leaves})
            row.update(logic.get(p["horse_no"], {}))
            field.append(row)
        if field and any(x.get(t.name) is None for x in field for t in arm.terms
                         if t.kind == "ind" and (arm.registered or t.name in {"venue_poor", "trip_cut"})):
            field = None
        if not field:
            info["skipped_races"] += 1
            continue
        score_field(arm, field, weights)
        rows = [dict(x, pos=int(actual[x["n"]]["placing"]), sp=H1._float(actual[x["n"]].get("odds")))
                for x in field if x["n"] in actual]
        field_ns = [x["n"] for x in field]
        # 逐個馬號對（Sol 2026-11-26）：重複馬號唔准、每匹有賽果嘅馬都要喺快照場入面
        if len(rows) < 2 or len(set(field_ns)) != len(field_ns) or set(actual) - set(field_ns):
            info["skipped_races"] += 1
            continue
        row = {"date": date_s, "meeting": meeting_dir.name, "race": int(race_num), "rows": rows,
                      "source": SOURCE_TAG, "snapshot": Path(snapshot).name, "published_at": created.isoformat(),
                      }
        if arm.registered and candidates:
            races.extend(dict(row, published_at=when.isoformat(), manifest_bytes=manifest, sealed_sources=sources,
                              manifest_sha256=hashlib.sha256(manifest).hexdigest(), selected=(when == created and hashlib.sha256(manifest).hexdigest() == selected_sha)) for when, manifest, sources in candidates)
        else:
            races.append(row)
    return races, info


def collect(arm: Arm, meetings, weights: dict, core=None) -> tuple[list[dict], dict]:
    core = core or (StrictJudgeCore(H1._core()) if arm.registered else H1._core())
    races, sources, skipped, offline = [], defaultdict(int), 0, []
    for m in meetings:
        got, info = collect_meeting(arm, Path(m), core, weights)
        sources[info["source"]] += 1
        skipped += info["skipped_races"]
        if info["source"] == "offline":
            offline.append(Path(m).name)
        races.extend(got)
    races = [r for r in races if r.get("source") == SOURCE_TAG]
    return sorted(races, key=lambda r: (r["date"], r["meeting"], r["race"])), \
        {"meetings": dict(sources), "skipped_races": skipped, "offline": offline}


# ---------------------------------------------------------------- 計數（盲）同判決

def forward_counts(arm: Arm, races: list[dict]) -> dict:
    fwd = [r for r in H1._eligible(forward_sample(arm, races)) if r["date"] >= arm.start]
    by_day = defaultdict(int)
    for r in fwd:
        by_day[r["date"]] += 1
    cutoff, days, total = None, 0, 0
    for d in sorted(by_day):
        days += 1
        total += by_day[d]
        if days >= arm.target_days and total >= arm.target_races:
            cutoff = d
            break
    excluded = _registration_sample(arm, races)[1] if arm.registered else {}
    return {"excluded": excluded, "races": len(fwd), "days": len(by_day), "cutoff": cutoff,
            "races_at_cutoff": total if cutoff else None, "days_at_cutoff": days if cutoff else None}


def status(arm: Arm, races: list[dict], sources: dict, weights: dict) -> dict:
    c = forward_counts(arm, races)
    fwd = [r for r in forward_sample(arm, races) if r["date"] >= arm.start]
    shift = [abs(x["cand_ability"] - x["ability"]) for r in fwd for x in r["rows"] if "cand_ability" in x]
    sealed_expiry = bool(arm.registered and registered_expiry_path(arm).exists())
    ready = c["cutoff"] is not None and not sealed_expiry      # 盲封咗到期 = 永遠唔再報夠數（Sol r3）
    expired = bool(arm.registered and not ready and (sealed_expiry or sydney_today() > arm.end_date))
    extra = {"registered_at": arm.registered_at, "end_date": arm.end_date, "family_id": arm.family_id,
             "expired": expired} if arm.registered else {}
    return {**extra, "experiment": arm.id, "title": arm.title, "source": arm.source, "start_date": arm.start,
            "target_races": arm.target_races, "target_days": arm.target_days,
            "races_collected": c["races"], "race_days": c["days"], "ready": ready,
            "cutoff_date": c["cutoff"], "frozen_sha256": arm.sha256, "weights": weights,
            "data_source": "賽前快照 select_prerace_snapshot：Race_*_Auto_Scoring.csv＋Race_N_Logic.json",
            "sources": sources, "excluded": c.get("excluded", {}),
            "interim": {"mean_abs_shift": float(np.mean(shift)) if shift else None,
                        "note": "盲測：未判之前只報數量（shift 唔睇賽果）"},
            "outcomes_visible": False, "state": "ready" if ready else "expired" if expired else "collecting",
            "generated_at": datetime.now(timezone.utc).isoformat()}


def evaluate(arm: Arm, races: list[dict], *, nnull: int = 200) -> dict:
    import au_logloss_ruler as L
    import market_ruler as M

    if any(r.get("source") != SOURCE_TAG for r in races):
        raise ValueError("evaluate 只收賽前快照場次")
    races = forward_sample(arm, races)
    c = forward_counts(arm, races)
    if c["cutoff"] is None:
        raise ValueError("未夠數，唔准判")
    cutoff = c["cutoff"]
    base = H1._eligible([r for r in races if r["date"] <= cutoff])
    cand = candidate(base)
    keys = lambda rs: [(r["date"], r["meeting"], r["race"], tuple(x["n"] for x in r["rows"]),  # noqa: E731
                        tuple(x["pos"] for x in r["rows"]), tuple(x["sp"] for x in r["rows"])) for r in rs]
    if keys(base) != keys(cand):
        raise AssertionError("baseline／candidate 未配對")
    full = L.calibrations

    def forward_only(rs, version="v1"):
        return {d: v for d, v in full(rs, version).items() if d >= arm.start}

    scored = sorted(forward_only(base, "v2"))
    if not scored or scored[0] < arm.start or scored[-1] > cutoff:
        raise AssertionError(f"計分賽日唔喺 [{arm.start}, {cutoff}]")
    if len(scored) != c["days_at_cutoff"]:      # 校準日唔夠 → 頭幾個 forward 日會靜靜變咗校準，唔准當夠數判
        raise AssertionError(f"校準資料不足：夠數 {c['days_at_cutoff']} 日，但只計到 {len(scored)} 日")
    L.calibrations = forward_only
    try:
        rank = L.evaluate(base, cand, nnull=nnull, version="v2")
    finally:
        L.calibrations = full
    market = M.evaluate(base, cand, price_key="sp", since=CALIBRATION_SINCE, score_window=(arm.start, cutoff))
    gap = H1.windowed_gap_change(base, cand, arm.start, cutoff)
    gap_point = gap.get("dll_per_race")
    keep = rank["verdict"] == "PASS" and gap_point is not None and gap_point <= 0
    a = (market.get("arms") or {}).get("candidate") or {}
    return {"rule": "m3 追市場軌：排名尺 v2 PASS 而且 windowed gap_change 點估計 ≤ 0",
            "cutoff_date": cutoff, "forward_races": c["races_at_cutoff"], "forward_days": c["days_at_cutoff"],
            "scored_days": [scored[0], scored[-1], len(scored)],
            "verdict": "PASS" if keep else "FAIL", "ranking_ruler": rank,
            "market_ruler": {"gap_change": gap,
                             "paired_judge": {k: (market.get("paired") or {}).get(k)
                                              for k in ("verdict", "checks", "win_positive_blocks")},
                             "candidate_has_info_beyond_market": a.get("has_info_beyond_market"),
                             "candidate_arm": {k: a.get(k) for k in ("win", "top3", "gap_to_market")},
                             "common_races": market.get("common_races"), "version": market.get("version")},
            "next": "PASS = Kelvin 決定上唔上線（另一個改動＋model-regression-gate）；FAIL = 記錄，唔准同一批數據重試",
            "evaluated_at": datetime.now(timezone.utc).isoformat()}


# ---------------------------------------------------------------- 修正 arm 家族（Holm，預先登記 2026-12-01）
# 四個 arm（EXP-20261201-05…08）係**同一批賽日、同一個家族**：
#   * 家族主指標 = 各 arm 排名尺 v2 嘅單邊賽日 cluster bootstrap p（H0：Δlogloss ≥ 0；`p_dlogloss_ge0_boot`），m 固定 = 4。
#   * Holm step-down，家族 α = 0.05（調整後 p ≤ 0.05 先算家族層面成立）。
#   * arm 要 PASS，**三樣同時成立**：Holm 成立 ∧ 原有 arm 層判決（排名尺 v2 PASS ∧ windowed gap_change 點估計 ≤ 0，即 v2 護欄＋市場差距閘）。
#   * 家族一次過判：四個 arm 全部夠數（各自 cutoff）先判，一次原子封存四個 arm 完整評估喺家族鎖；之前任何 arm 都唔單獨封判決，
#     所以唔存在「睇晒結果先揀邊個 PASS」。同一批數據唔准重判。
#   * 功效 < 50%（power_precheck，EXP-20261201-05 §功效）嘅 arm 標 low_power，照留喺家族（m 唔減），PASS 率低係預期。
CORRECTION_FAMILY = ("EXP-20261201-05", "EXP-20261201-06", "EXP-20261201-07", "EXP-20261201-08")
FAMILY_ID = "EXP-20261201-FAMILY"
FAMILY_ALPHA = 0.05
# power_precheck（2026-12-01，S2_LIVE，seeds 5）：以「發現窗外」實測組別差做預期效應（唔用發現窗入面嗰個，免贏家詛咒）——
# 05 0.78pp／06 0.63pp／07 0.13pp 通過率全部 0%；08 5.69pp 通過率 60%。所以 05／06／07 = 低功效。登記後唔准改。
LOW_POWER_ARMS: frozenset = frozenset({"EXP-20261201-05", "EXP-20261201-06", "EXP-20261201-07"})


from holm import holm  # shared calculation; retain the AU public API


def family_verdicts(evals: dict[str, dict], alpha: float = FAMILY_ALPHA) -> dict[str, dict]:
    """四個 arm 嘅 evaluate() 結果 → 家族判決。缺 arm／缺 p = 該 arm 當 p=1（唔會令其他 arm 變易過）。"""
    if set(evals) != set(CORRECTION_FAMILY):
        raise ValueError(f"家族要齊 {CORRECTION_FAMILY}，收到 {sorted(evals)}")
    pv = {}
    for k, ev in evals.items():
        p = ((ev.get("ranking_ruler") or {}).get("p_dlogloss_ge0_boot"))
        pv[k] = float(p) if p is not None and np.isfinite(p) and 0 <= p <= 1 else 1.0
    h = holm(pv, alpha)
    out = {}
    for k, ev in evals.items():
        arm_level = ev["verdict"]
        passed = arm_level == "PASS" and h[k]["reject"]
        out[k] = dict(ev, verdict="PASS" if passed else "FAIL", arm_level_verdict=arm_level,
                      family={"id": FAMILY_ID, "m": len(evals), "alpha": alpha, "method": "Holm step-down（單邊 bootstrap p，Δlogloss<0）",
                              "p": h[k]["p"], "p_holm": h[k]["p_holm"], "holm_reject": h[k]["reject"],
                              "all_p": {a: h[a]["p"] for a in h}, "low_power": k in LOW_POWER_ARMS},
                      rule="m3 追市場軌＋家族 Holm：Holm 成立 ∧ 排名尺 v2 PASS ∧ windowed gap_change 點估計 ≤ 0")
    return out


def family_lock_path() -> Path:
    from wongchoi_paths import DATA_ROOT
    return Path(DATA_ROOT) / "WongChoiControl" / "forward_verdicts" / f"{FAMILY_ID}.json"


def judge_family(root: Path, production_root: Path | None = None, **kw) -> dict:
    """四個修正 arm 一次過判（見上面規則）。→ {"state": evaluated|waiting_family|blocked_offline, ...}。"""
    if production_root is None or Path(root).resolve() != Path(production_root).resolve():
        raise NonProductionJudge(f"{root} 唔係生產語料 {production_root}，唔准封判決")
    if family_lock_path().exists() or any(verdict_path(ARMS[a]).exists() for a in CORRECTION_FAMILY):
        raise AlreadyJudged(f"{FAMILY_ID} 已經判過")
    per, waiting, offline = {}, [], []
    for aid in CORRECTION_FAMILY:
        arm = ARMS[aid]
        races, sources = collect(arm, H1.meeting_list(root, CALIBRATION_SINCE), load_frozen(arm))
        offline += sources["offline"]
        if forward_counts(arm, races)["cutoff"] is None:
            waiting.append(aid)
        per[aid] = races
    if offline:
        return {"state": "blocked_offline", "blocked": offline[:20]}
    if waiting:
        return {"state": "waiting_family", "waiting_for": waiting}
    verdicts = family_verdicts({a: evaluate(ARMS[a], per[a], **kw) for a in CORRECTION_FAMILY})
    lock = family_lock_path()
    lock.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=lock.parent, prefix=f".{FAMILY_ID}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"family": FAMILY_ID, "arms": {a: {"frozen_sha256": ARMS[a].sha256, "evaluation": v} for a, v in verdicts.items()}},
                      fh, ensure_ascii=False, indent=1)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.link(tmp, lock)
        except FileExistsError as exc:
            raise AlreadyJudged(f"{lock} 已經有判決") from exc
    finally:
        os.unlink(tmp)
    return {"state": "evaluated", "evaluations": verdicts}


# ---------------------------------------------------------------- 自學家族判決（SL-PR3c-2）
# 規則（Astra 設計，登記前寫死）：
#   * 家族 = learning 封存家族（`au-L4-<季>`）；m = 封存成員數，α = 封存 alpha。未登記或被隔離嘅成員計 p=1。
#   * 要等：家族嗰季完結（之後唔會再有成員登記）而且每個登記 arm 都「夠數」或「到期」。
#   * 夠數 arm：evaluate（排名尺 v2＋windowed gap_change ≤ 0）；到期仍缺數 = 「未定」（UNDETERMINED），p=1。
#   * PASS = Holm 成立 ∧ arm 層 PASS；家族判決原子封存一次；全程 shadow，永遠唔改 live。

def registered_family_lock_path(family_id: str) -> Path:
    """自學家族判決／到期盲封／鎖檔：固定喺可信根（唔跟 DATA_ROOT 環境變數，換根都重判唔到；Sol r3）。"""
    if not family_id or "/" in family_id or family_id.startswith("."):
        raise ValueError(f"family id 唔安全：{family_id!r}")
    return production_learning_root() / "forward_verdicts" / f"learning-{family_id}.json"


def registered_expiry_path(arm: Arm) -> Path:
    return registered_family_lock_path(arm.family_id).with_name(f"learning-expired-{arm.id}.json")


def seal_expiry(arm: Arm, counts: dict) -> dict:
    """盲封到期（Sol r1）：第一次見到過咗 end_date 仍未夠數就封，之後遲到嘅數據都唔可以翻案。已封 = 原樣回。"""
    path = registered_expiry_path(arm)
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    doc = {"experiment": arm.id, "frozen_sha256": arm.sha256, "end_date": arm.end_date,
           "races_at_expiry": counts.get("races"), "days_at_expiry": counts.get("days"),
           "sealed_at": datetime.now(timezone.utc).isoformat()}
    try:
        seal_once(path, doc)
    except AlreadyJudged:
        return json.loads(path.read_text(encoding="utf-8"))
    return doc


# 自學判決只准封喺固定可信根（Sol r2）：唔跟環境變數或者 marker，免得用測試語料盲封正式紀錄。
TRUSTED_DATA_HOME = Path.home() / "WongChoiData"


def production_learning_root() -> Path:
    return TRUSTED_DATA_HOME / "WongChoiControl"


def production_au_root() -> Path:
    return TRUSTED_DATA_HOME / "Wong Choi Horse Race Analysis" / "AU_Racing"


def registered_family_lock(family_id: str):
    """家族級獨佔鎖：到期盲封、截冊、判決封存全部喺同一把鎖入面做（Sol r2）。"""
    import contextlib
    import fcntl

    @contextlib.contextmanager
    def _lock():
        path = registered_family_lock_path(family_id).with_suffix(".lock")
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink():
            raise ValueError("family lock symlink rejected")
        with open(path, "a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)
    return _lock()


def quarter_end(quarter: str) -> str:
    """'2026Q4' → 下一季第一日（悉尼），即呢季最後可以登記嘅日子之後。"""
    y, q = int(quarter[:4]), int(quarter[-1])
    return f"{y + 1}-01-01" if q == 4 else f"{y}-{3 * q + 1:02d}-01"


def seal_once(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=1)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.link(tmp, path)
        except FileExistsError as exc:
            raise AlreadyJudged(f"{path} 已經有判決") from exc
    finally:
        os.unlink(tmp)


def strict_catalog_meetings() -> list:
    """WARM catalog 場次（Sol r5–r6）：catalog 根固定喺可信根；records 用一次嚴格 scandir 列舉、逐個讀
    （任何 I/O／JSON 錯即拋），再將呢一批交畀 resolver（唔再 glob）；resolved 目錄用 os.stat 嚴格確認。"""
    import stat as _stat
    if str(SKILLS) not in sys.path:
        sys.path.insert(0, str(SKILLS))
    from shared_wong_choi.corpus_catalog import MEETING_ARTIFACT_CLASSES, resolve_catalog_artifacts
    catalog_root = production_learning_root() / "storage" / "catalog"
    records = catalog_root / "records"
    try:
        with os.scandir(records) as it:
            names = sorted(e.name for e in it if e.name.endswith(".json"))
    except FileNotFoundError:
        return []
    loaded = []
    for name in names:
        path = records / name
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError(f"catalog record 唔係 object：{name}")
        if payload.get("schema_version") == "wong-choi-artifact/v1":
            loaded.append((path, payload))
    report = resolve_catalog_artifacts(catalog_root=catalog_root, domain="au",
                                       artifact_classes=MEETING_ARTIFACT_CLASSES, strict=True, loaded_records=loaded)
    out = []
    for item in report["artifacts"]:
        path = Path(str(item["resolved"]))
        if not _stat.S_ISDIR(os.stat(path).st_mode):
            raise OSError(f"catalog 場次唔係目錄：{path}")
        out.append((str(item.get("logical_name") or path.name), path))
    return out


class StrictJudgeCore:
    """判決路徑專用（Sol r6–r8）：
    * 賽果檔用嚴格 scandir 揀（同原版規則）。
    * 每個賽前快照子目錄（唔計 . 開頭）都要過完整 manifest 驗證（格式、檔案清單 == 實際檔案、逐檔 SHA），
      任何一個唔過即拋 —— 唔准跳去舊快照。候選由已驗清單判斷有冇評分 CSV。
    * 揀中快照嘅 {檔名: SHA} 留喺記憶體；之後讀評分 CSV／Logic 一律讀 bytes、對返呢份 SHA 先解析
      （驗完先換檔都會拋）。任何 I/O 錯誤都拋，caller 當 offline 唔封。"""

    def __init__(self, core):
        self._core = core
        self._verified: dict[str, dict[str, str]] = {}
        self._checked: dict[str, tuple] = {}      # 同一次判決內每個快照目錄只驗一次（讀檔照逐 byte 核 SHA）
        self._selected: dict[str, tuple] = {}     # 每場（邏輯名）第一次揀中嘅 (場次路徑, 快照)，成次判決固定（Sol r9–r10）
        self._results: dict[str, tuple] = {}      # 每場（邏輯名）第一次揀中嘅 (場次路徑, 賽果檔, sha)
        self._meetings: list | None = None        # 成次判決只列舉一次場次
        self._manifest_hashes = {}
        self._candidates = {}

    def meetings(self, root: Path, since: str) -> list:
        if self._meetings is None:
            self._meetings = strict_meeting_list(root, since)
        return self._meetings

    @staticmethod
    def _sha_file(path: Path) -> str:
        import hashlib as _h
        return _h.sha256(Path(path).read_bytes()).hexdigest()

    def _same_meeting(self, pinned_dir: str, meeting_dir: Path) -> None:
        if pinned_dir != str(meeting_dir):
            raise ValueError(f"場次判決期間轉咗路徑：{pinned_dir} → {meeting_dir}")

    def __getattr__(self, name):
        return getattr(self._core, name)

    @staticmethod
    def _names(folder: Path) -> list[str]:
        with os.scandir(folder) as it:
            return sorted(e.name for e in it)

    def find_existing_results_file(self, platform: str, meeting_dir: Path):
        meeting_dir = Path(meeting_dir)
        found = self._find_results(meeting_dir)
        sha = self._sha_file(found) if found else None
        pinned = self._results.get(meeting_dir.name)
        if pinned is None:
            self._results[meeting_dir.name] = (str(meeting_dir), found, sha)
        else:
            self._same_meeting(pinned[0], meeting_dir)
            if (found, sha) != pinned[1:]:
                raise ValueError(f"賽果檔判決期間變咗：{meeting_dir.name}")
        return found

    def load_structured_results(self, platform: str, path: Path):
        """讀一次 bytes、核第一次見到嘅 SHA，再由同一份 bytes 解析（唔再開第二次檔；Sol r11）。"""
        import hashlib as _h
        path = Path(path)
        pinned = self._results.get(path.parent.name)
        if pinned is None or pinned[1] != path:
            raise ValueError(f"賽果檔未經 StrictJudgeCore 揀：{path}")
        raw = path.read_bytes()
        if _h.sha256(raw).hexdigest() != pinned[2]:
            raise ValueError(f"賽果檔判決期間變咗：{path}")

        class _MemFile:                        # 核心 loader 只用 .suffix 同 .read_text()
            suffix = path.suffix

            @staticmethod
            def read_text(encoding="utf-8", **_k):
                return raw.decode(encoding)
        return self._core.load_structured_results(platform, _MemFile())

    def _find_results(self, meeting_dir: Path):
        import fnmatch
        names = self._names(Path(meeting_dir))
        js = [n for n in names if fnmatch.fnmatchcase(n, "Race_Results_*.json")]
        if js:
            return Path(meeting_dir) / js[0]
        return Path(meeting_dir) / "Race_Results_Reflector.md" if "Race_Results_Reflector.md" in names else None

    def _verify(self, folder: Path) -> tuple[datetime, dict[str, str]]:
        """完整驗一個快照目錄 → (created_at, {檔名: sha})。任何唔啱即拋。"""
        import hashlib as _h
        raw = bounded_regular_read(folder / "manifest.json")
        digest = _h.sha256(raw).hexdigest()
        old = self._manifest_hashes.setdefault(str(folder), digest)
        if old != digest:
            raise ValueError(f"快照 manifest 判決期間被改：{folder}")
        manifest = json.loads(raw)
        if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), list) or not manifest["files"]:
            raise ValueError(f"快照 manifest 冇有效 files 清單：{folder}")
        created = datetime.fromisoformat(manifest["created_at"])
        if created.tzinfo is None:
            raise ValueError(f"快照 created_at 冇時區：{folder}")
        listed: dict[str, str] = {}
        for item in manifest["files"]:
            name, sha = (item.get("name"), item.get("sha256")) if isinstance(item, dict) else (None, None)
            if (not isinstance(name, str) or "/" in name or name == "manifest.json" or name in listed
                    or not isinstance(sha, str) or len(sha) != 64):
                raise ValueError(f"快照 manifest 項目唔啱：{folder}")
            listed[name] = sha
        present = {n for n in self._names(folder) if n != "manifest.json"}
        if "Race_Start_Times.sealed.json" not in listed:
            present.discard("Race_Start_Times.sealed.json")  # 未列明嘅 sealed 唔算封存
        if present != set(listed):
            raise ValueError(f"快照實際檔案同 manifest 唔一致：{folder}")
        for name, sha in listed.items():
            path = folder / name
            if path.is_symlink() or _h.sha256(path.read_bytes()).hexdigest() != sha:
                raise ValueError(f"snapshot file hash mismatch: {folder.name}/{name}")
        return created, listed

    def select_prerace_snapshot(self, meeting_dir: Path, platform: str = "au", *, calibration: bool = False, registered_at=None, **_kw):
        meeting_dir = Path(meeting_dir)
        selection_key = (meeting_dir.name, calibration, registered_at)
        pinned = self._selected.get(selection_key)
        if pinned is not None:
            # 已揀過：唔再重列（最新目錄消失唔准靜靜回退舊快照）；同一路徑、仲要喺度、清單一樣先用，否則拋 = 擋住
            self._same_meeting(pinned[0], meeting_dir)
            result = pinned[1]
            folder = result[0]
            if folder is not None:
                created, listed = self._verify(folder)
                if (created, listed) != (result[1], self._verified.get(str(folder))):
                    raise ValueError(f"已揀快照判決期間被改：{folder}")
            return result
        result = self._select_prerace_snapshot(meeting_dir, calibration=calibration, registered_at=registered_at)
        self._selected[selection_key] = (str(meeting_dir), result)
        return result

    def _select_prerace_snapshot(self, meeting_dir: Path, *, calibration: bool = False, registered_at=None):
        import fnmatch
        from wongchoi_paths import prediction_snapshot_dir, snapshot_offload_marker
        post = self._core.au_prerace_cutoff(meeting_dir) if calibration else None
        best = None
        candidates = []
        for name in self._core.SNAPSHOT_DIRS:
            try:
                os.stat(meeting_dir / name)
            except FileNotFoundError:
                try:
                    os.stat(snapshot_offload_marker(meeting_dir, name))
                except FileNotFoundError:
                    continue                      # 真係冇快照
            base = prediction_snapshot_dir(meeting_dir, name)     # 外置碟讀唔到 = SnapshotArchiveOffline
            for sub in self._names(base):
                if sub.startswith("."):
                    continue
                folder = base / sub
                key = str(folder)
                if key not in self._checked:
                    self._checked[key] = self._verify(folder)     # 每個都驗，唔過即拋
                created, listed = self._checked[key]
                self._verified[key] = listed
                candidates.append((folder, created))
                if not any(fnmatch.fnmatchcase(n, "Race_*_Auto_Scoring.csv") for n in listed):
                    continue                      # 可比較封存時間，但唔可選作評分快照
                if calibration:
                    if post is not None and created < post and (best is None or created > best[1]):
                        best = (folder, created, listed, post)
                    continue
                from learning_sealed_extract import validate_sealed_extract
                seal_sources = {n: self.read_verified(folder, n) for n in
                                ("Race_Start_Times.sealed.json", "Race_Start_Times.json") if n in listed}
                manifest_raw = bounded_regular_read(folder / "manifest.json")
                try:
                    seal_doc = json.loads(seal_sources["Race_Start_Times.sealed.json"])
                    race = min(int(n) for n in seal_doc["races"])
                    ok, _, evidence = validate_sealed_extract(
                        "au", None, {"meeting": meeting_dir.name, "race": race},
                        manifest_bytes=manifest_raw, sources=seal_sources, extractor_id="au-v1")
                except (KeyError, ValueError, TypeError):
                    ok = False
                if ok and registered_at:
                    from learning_racing_time import valid_witness
                    ok = evidence["observed_at"] is not None and valid_witness(
                        evidence["decision_at"], evidence["observed_at"], evidence["event_start"],
                        registered_at=registered_at, cutoff=evidence["cutoff"])
                if ok and (best is None or created > best[1]):
                    best = (folder, created, listed, datetime.fromisoformat(evidence["cutoff"]))
        if best is None:
            return (None, None, post)
        if not calibration:
            self._candidates[meeting_dir.name] = candidates
        self._verified[str(best[0])] = best[2]
        return (best[0], best[1], best[3])

    def snapshot_candidates(self, meeting_dir):
        result = []
        for folder, created in self._candidates.get(Path(meeting_dir).name, []):
            self._verify(folder)
            manifest = bounded_regular_read(folder / "manifest.json")
            if hashlib.sha256(manifest).hexdigest() != self._manifest_hashes[str(folder)]:
                raise ValueError("snapshot manifest changed")
            sources = {name: self.read_verified(folder, name) for name in ("Race_Start_Times.sealed.json", "Race_Start_Times.json") if name in self._verified[str(folder)]}
            result.append((created, manifest, sources))
        return result

    def read_verified(self, snapshot: Path, name: str) -> bytes | None:
        """讀已驗快照入面嘅一個檔：唔喺清單 = None；bytes SHA 對唔上（驗完先換檔）= 拋。"""
        import hashlib as _h
        listed = self._verified.get(str(Path(snapshot)))
        if listed is None:
            raise ValueError(f"快照未經 StrictJudgeCore 驗證：{snapshot}")
        if name not in listed:
            return None
        raw = (Path(snapshot) / name).read_bytes()
        if _h.sha256(raw).hexdigest() != listed[name]:
            raise ValueError(f"快照檔驗證後被改：{Path(snapshot).name}/{name}")
        return raw

    def load_prediction_rows(self, snapshot: Path, platform: str = "au"):
        """用已驗清單揀評分 CSV，逐份讀 bytes 核 SHA 後喺記憶體解析（唔再 glob、唔再開檔讀第二次）。"""
        import fnmatch
        import io

        class _Mem:
            def __init__(self, text):
                self._text = text

            def open(self, *a, **k):
                return io.StringIO(self._text, newline="")

        listed = self._verified.get(str(Path(snapshot)))
        if listed is None:
            raise ValueError(f"快照未經 StrictJudgeCore 驗證：{snapshot}")
        names = sorted(listed)
        chosen = ["Meeting_Auto_Scoring.csv"] if "Meeting_Auto_Scoring.csv" in names else \
            [n for n in names if fnmatch.fnmatchcase(n, "Race_*_Auto_Scoring.csv")]
        if not chosen:
            raise ValueError(f"已驗快照冇評分 CSV：{snapshot}")
        return self._core.prediction_rows_from_csvs(
            [_Mem(self.read_verified(snapshot, n).decode("utf-8-sig")) for n in chosen])


def strict_meeting_list(root: Path, since: str) -> list[Path]:
    """自學家族專用嘅嚴格場次列舉（Sol r3–r4）：同 corpus_paths.meeting_dirs 一樣嘅來源（主根＋Archive＋catalog，
    剔排除名單），但 Archive 探查同每個根嘅完整 scandir 有任何 OSError 都拋出 —— 唔准將「睇唔到」當「冇場」。
    到期判斷同收集數據都用呢一次列舉。"""
    import stat as _stat
    sys.path.insert(0, str(SKILLS / "shared_racing" / "scripts"))
    import corpus_paths as CP
    root = Path(root)
    bases = [root]
    for name in CP.ARCHIVE_DIRNAMES:
        try:
            st = os.stat(root / name)
        except FileNotFoundError:
            continue
        if _stat.S_ISDIR(st.st_mode):
            bases.append(root / name)
    out: dict[str, Path] = {}
    for base in bases:
        with os.scandir(base) as it:
            for entry in it:
                if entry.is_dir() and CP.MEETING_NAME.match(entry.name):
                    out.setdefault(entry.name, Path(entry.path))
    for logical, path in strict_catalog_meetings():
        if CP.MEETING_NAME.match(logical):
            out[logical] = Path(path)
    exclusions = CP._exclusions_for_root(root)
    return [out[k] for k in sorted(out, reverse=True) if k not in exclusions and k[:10] >= since]


def _family_window(members: list[Arm], root: Path, today: str,
                   strict_core: "StrictJudgeCore | None" = None, *, seal: bool = True,
                   pending_out: list | None = None) -> tuple[dict, list, list]:
    """→ (per {id: races｜None=到期未定}, waiting, offline)。到期盲封（之後唔准翻案），但要成個家族
    都冇 offline 先封（Sol r9）；場次列舉有任何錯 = 成個家族擋住，一樣都唔封。
    strict_core 由 caller 傳入就跨截冊共用（場次列舉一次、每場賽果＋快照揀一次、固定用到判完）。
    seal=False（截冊前嗰輪）：到期缺數只當「已了結」俾截冊判斷、交返 pending_out，唔封；caller 決定：
    今次會截冊 → 留畀截冊後嗰輪（全家族冇離線先封）；今次唔截（仍有人等）→ 呢輪乾淨就即刻封（唔准翻案）（Sol r10）。"""
    per, waiting, offline = {}, [], []
    if strict_core is None:
        strict_core = StrictJudgeCore(H1._core())
    pending: list[tuple[Arm, dict]] = []
    try:
        from learning_snapshot_observer import verified_observations
        verified_observations()
    except OSError as exc:
        return {}, [a.id for a in members], [f"witness_offline:{type(exc).__name__}"]
    try:
        meetings = strict_core.meetings(root, CALIBRATION_SINCE)
    except Exception as exc:  # noqa: BLE001 — OSError、catalog 壞都一樣：唔封、擋住
        return {}, [a.id for a in members], [f"corpus_scan_failed: {type(exc).__name__}"]
    for arm in members:
        if registered_expiry_path(arm).exists():
            per[arm.id] = None
            continue
        try:
            races, sources = collect(arm, meetings, load_frozen(arm), core=strict_core)
        except (OSError, ValueError) as exc:          # 讀唔到 ≠ 缺數：擋住，唔封（Sol r6）
            offline.append(f"io_error:{arm.id}:{type(exc).__name__}")
            continue
        offline += sources["offline"]
        counts = forward_counts(arm, races)
        if counts["cutoff"] is not None:
            per[arm.id] = races
        elif today > arm.end_date and not sources["offline"]:
            pending.append((arm, counts))           # 暫存：全家族確認冇 offline 先封
        else:
            waiting.append(arm.id)
    if not offline:
        try:
            verified_observations()
        except OSError as exc:
            offline.append(f"witness_offline:{type(exc).__name__}")
    if not offline:
        for arm, counts in pending:
            if seal:
                seal_expiry(arm, counts)
            elif pending_out is not None:
                pending_out.append((arm, counts))
            per[arm.id] = None
    else:
        waiting += [arm.id for arm, _ in pending]
    return per, waiting, offline


def judge_registered_family(family_id: str, root: Path, production_root: Path | None = None, *,
                            learning: Path | None = None, production_learning: Path | None = None,
                            today: str | None = None, **kw) -> dict:
    production_root = Path(production_root) if production_root is not None else production_au_root()
    if Path(root).resolve() != production_root.resolve():
        raise NonProductionJudge(f"{root} 唔係生產語料 {production_root}，唔准封判決")
    from learning_snapshot_observer import fixed_observations, unchanged_observations, WitnessOffline, WitnessChanged
    try:
        with registered_family_lock(family_id), fixed_observations():
            return _judge_registered_family_locked(family_id, root, learning=learning,
                                                   production_learning=production_learning, today=today, **kw)
    except WitnessOffline as exc:
        return {"state": "blocked_offline", "blocked": [f"witness_offline:{type(exc).__name__}"]}
    except WitnessChanged:
        return {"state": "waiting_family", "waiting_for": ["witness_changed"]}


def _judge_registered_family_locked(family_id: str, root: Path, *, learning, production_learning, today, **kw) -> dict:
    from learning_snapshot_observer import unchanged_observations
    learning = Path(learning) if learning is not None else learning_root()
    production_learning = Path(production_learning) if production_learning is not None else production_learning_root()
    if learning.resolve() != production_learning.resolve():      # 環境變數唔准換判決用嘅登記根（Sol r1）
        raise NonProductionJudge(f"{learning} 唔係生產登記根 {production_learning}，唔准封判決")
    lock = registered_family_lock_path(family_id)
    if lock.exists():
        raise AlreadyJudged(f"{lock} 已經判過")
    sys.path.insert(0, str(SKILLS / "shared_wong_choi"))
    import learning_registry as registry
    today = today or sydney_today()
    closure = registry.read_family_closure(learning, family_id)
    # 次序要緊（Sol r13）：先讀鏈上本家族全體，再讀有效 arm（後讀嘅一定 ⊇ 先讀）。截冊用先讀嘅全體 ID 喺鎖內核對：
    # 之後先登記嘅 arm 令鎖內名單唔同 → 唔截、重來；所以截冊名單入面每個 arm 都一定喺截冊前檢查過（或者係被隔離）。
    chain_members = registry.family_members(learning, family_id) if closure is None else None
    arms, rejected, error = registered(learning)
    if error:
        return {"state": "registry_error", "error": error}
    family = REGISTERED_FAMILIES.get(family_id)
    strict_core = StrictJudgeCore(H1._core())       # 成次判決共用：截冊前後用同一批快照
    if closure is None:
        if not family:
            return {"state": "registry_error", "error": f"家族 {family_id} 冇有效成員"}
        # 登記最早喺季尾＋7 日先開；截冊之前要所有現有成員都夠數或到期，先喺登記鎖入面截冊
        if today < quarter_end(family["quarter"]):
            return {"state": "waiting_family", "waiting_for": ["quarter_end:" + quarter_end(family["quarter"])]}
        for _attempt in range(3):
            current = sorted((a for a in arms.values() if a.family_id == family_id), key=lambda a: a.id)
            if not current:
                return {"state": "registry_error", "error": f"家族 {family_id} 冇有效成員"}
            seen = {a.id for a in current} | {r.get("arm_id") for r in rejected}
            if set(chain_members) <= seen:              # 鏈上全體都睇過先驗；否則唔截、重讀
                pending: list = []
                per, waiting, offline = _family_window(current, root, today, strict_core, seal=False, pending_out=pending)
                if offline:
                    return {"state": "blocked_offline", "blocked": offline[:20]}
                if waiting:
                    # 今次唔截冊：呢輪全家族冇離線，到期即盲封（唔准之後翻案）—— 但要喺登記鎖內核對本家族
                    # 冇新成員先封；有就重讀重驗（新成員可能讀唔到，Sol r14）
                    def _seal(pending=pending):
                        for arm, counts in pending:
                            seal_expiry(arm, counts)
                    with unchanged_observations():
                        unchanged = registry.run_if_family_unchanged(learning, family_id, chain_members, _seal)
                    if unchanged:
                        return {"state": "waiting_family", "waiting_for": waiting}
                    chain_members = registry.family_members(learning, family_id)
                    arms, rejected, error = registered(learning)
                    if error:
                        return {"state": "registry_error", "error": error}
                    continue
                # 鎖內只比對本家族全體（無關家族登記唔影響；Sol r11–r13）；變咗就用同一份已固定證據重驗
                with unchanged_observations():
                    closure = registry.close_family(learning, family_id, expect_members=chain_members)
                if closure is not None:
                    break
            chain_members = registry.family_members(learning, family_id)
            arms, rejected, error = registered(learning)
            if error:
                return {"state": "registry_error", "error": error}
        else:
            return {"state": "waiting_family", "waiting_for": ["registrations_changed"]}
        arms, rejected, error = registered(learning)
        if error:
            return {"state": "registry_error", "error": error}
        family = REGISTERED_FAMILIES.get(family_id) or family
    if not family:
        return {"state": "registry_error", "error": f"家族 {family_id} 冇有效成員"}
    closed_ids = set(closure["members"])
    members = sorted((a for a in arms.values() if a.family_id == family_id and a.id in closed_ids), key=lambda a: a.id)
    with unchanged_observations():
        per, waiting, offline = _family_window(members, root, today, strict_core)
    if offline:
        return {"state": "blocked_offline", "blocked": offline[:20]}
    if waiting:
        return {"state": "waiting_family", "waiting_for": waiting, "closed": True}
    m, alpha = len(family["members"]), float(family["alpha"])
    if m < len(closed_ids):
        raise ValueError(f"家族 {family_id} 成員數 {m} < 截冊 arm {len(closed_ids)}")
    evals, pv = {}, {}
    for arm in members:
        if per[arm.id] is None:
            evals[arm.id] = {"verdict": "UNDETERMINED", "reason": "到期仍未夠數（缺數）", "end_date": arm.end_date,
                             "evaluated_at": datetime.now(timezone.utc).isoformat()}
            pv[arm.id] = 1.0
        else:
            evals[arm.id] = evaluate(arm, per[arm.id], **kw)
            p = (evals[arm.id].get("ranking_ruler") or {}).get("p_dlogloss_ge0_boot")
            pv[arm.id] = float(p) if p is not None and np.isfinite(p) and 0 <= p <= 1 else 1.0
    for i in range(m - len(members)):
        pv[f"~unregistered-{i + 1}"] = 1.0        # 未登記／被隔離成員：p=1，m 唔減
    h = holm(pv, alpha)
    out = {}
    for arm in members:
        ev = evals[arm.id]
        arm_level = ev["verdict"]
        final = "UNDETERMINED" if arm_level == "UNDETERMINED" else \
            "PASS" if arm_level == "PASS" and h[arm.id]["reject"] else "FAIL"
        out[arm.id] = dict(ev, verdict=final, arm_level_verdict=arm_level,
                           family={"id": family_id, "m": m, "alpha": alpha, "method": "Holm step-down（單邊 bootstrap p）",
                                   "p": h[arm.id]["p"], "p_holm": h[arm.id]["p_holm"], "holm_reject": h[arm.id]["reject"],
                                   "unregistered_members": m - len(members)},
                           rule="自學家族：Holm 成立 ∧ 排名尺 v2 PASS ∧ windowed gap_change 點估計 ≤ 0；到期缺數 = 未定")
    with unchanged_observations():
        seal_once(lock, {"family": family_id, "family_sha256": family.get("sha256"), "closure": closure,
                         "arms": {a.id: {"frozen_sha256": a.sha256, "evaluation": out[a.id]} for a in members}})
    return {"state": "evaluated", "evaluations": out}


def judge_once(arm: Arm, races: list[dict], **kw) -> dict:
    if arm.id in CORRECTION_FAMILY or arm.registered:
        raise RuntimeError("家族 arm 唔准單獨判決：必須經 judge_family／judge_registered_family（家族 Holm 一次過）")
    if verdict_path(arm).exists():
        raise AlreadyJudged(f"{arm.id} 已經判過")
    ev = evaluate(arm, races, **kw)
    write_verdict_once(arm, ev)
    return ev


# ---------------------------------------------------------------- CLI

class NonProductionJudge(RuntimeError):
    """判決只准喺生產語料度封（Sol 2026-11-26：換 --data-root 唔可以封正式判決）。"""


def run_arm(arm: Arm, command: str, out_path: Path, root: Path, *, production_root: Path | None = None) -> dict:
    out_dir = Path(out_path).parent.resolve()          # 按實際寫入位置（最後一層 symlink 唔解；Sol r5）
    locked_dirs = {verdict_path(arm).resolve().parent,
                   (production_learning_root() / "forward_verdicts").resolve()}   # 換根都唔准寫正式鎖目錄（Sol r4）
    if arm.registered:
        locked_dirs.add(registered_family_lock_path(arm.family_id).resolve().parent)
    if out_dir in locked_dirs:
        raise ValueError(f"--output 唔准寫入判決鎖目錄 {sorted(map(str, locked_dirs))}")
    from learning_snapshot_observer import WitnessOffline
    def block(exc, reason):
        st = {"experiment": arm.id, "state": "blocked_offline", "ready": False,
              "blocked": [f"{reason}:{type(exc).__name__}"], "verdict_file": str(verdict_storage_path(arm))}
        H1._atomic_write(out_path, st)
        return st
    try:
        locked = load_verdict(arm)
        if locked and (locked.get("frozen_sha256") != arm.sha256 or not isinstance(locked.get("evaluation"), dict)
                       or "verdict" not in locked["evaluation"]):
            raise ValueError("invalid verdict or frozen SHA")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return block(exc, "verdict_offline")
    if locked:
        previous = json.loads(out_path.read_text(encoding="utf-8")) if out_path.exists() else {}
        undetermined = (locked.get("evaluation") or {}).get("verdict") == "UNDETERMINED"
        st = dict(previous, experiment=arm.id, evaluation=locked["evaluation"], outcomes_visible=True,
                  state="evaluated", ready=not undetermined, verdict_file=str(verdict_storage_path(arm)))
        if undetermined:
            st["expired"] = True          # 「未定」重讀都唔可以變「夠數」（Sol r4）
        if previous != st:
            H1._atomic_write(out_path, st)
        return st
    since = arm.start if command == "status" else CALIBRATION_SINCE
    try:
        weights = load_frozen(arm)
        meetings = strict_meeting_list(root, since) if arm.registered else H1.meeting_list(root, since)
        if command == "status" and not arm.registered and "venue_poor" in arm.logic_fields:
            # Read-only counts for the legacy venue arm. Pin a verified witness
            # view and check it again *before* publishing readiness. Do not
            # batch decisions or registered-family evidence checks.
            try:
                with observer.observation_batch():
                    races, sources = collect(arm, meetings, weights)
            except observer.WitnessChanged as exc:
                return block(exc, "witness_changed")
        else:
            races, sources = collect(arm, meetings, weights)
        st = status(arm, races, sources, weights)
    except (WitnessOffline, OSError, ValueError, KeyError, TypeError) as exc:
        if not arm.registered and not isinstance(exc, WitnessOffline):
            raise
        reason = "witness_offline" if isinstance(exc, WitnessOffline) else "collection_offline"
        st = {"experiment": arm.id, "state": "blocked_offline", "ready": False, "blocked": [f"{reason}:{type(exc).__name__}"], "verdict_file": str(verdict_storage_path(arm))}
        H1._atomic_write(out_path, st)
        return st
    st["verdict_file"] = str(verdict_storage_path(arm))
    if sources["offline"]:
        st.update(state="blocked_offline", ready=False, blocked=sources["offline"][:20])
        H1._atomic_write(out_path, st)
        return st
    if command == "evaluate" and arm.registered and (st["ready"] or st.get("expired")):
        try:
            fam = judge_registered_family(arm.family_id, root)     # 可信根寫死
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return block(exc, "verdict_offline")
        if fam["state"] == "evaluated":
            st["evaluation"] = fam["evaluations"][arm.id]
            st["outcomes_visible"] = True
            st["state"] = "evaluated"
        else:
            st["state"] = fam["state"] if fam["state"] != "waiting_family" or st["ready"] else "expired"
            if fam["state"] == "blocked_offline":
                st["ready"] = False
            st.update({k: v for k, v in fam.items() if k != "state"})
    elif command == "evaluate" and arm.registered:
        pass
    elif command == "evaluate" and st["ready"] and arm.id in CORRECTION_FAMILY:
        try:
            fam = judge_family(root, production_root)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return block(exc, "verdict_offline")
        if fam["state"] == "evaluated":
            st["evaluation"] = fam["evaluations"][arm.id]
            st["outcomes_visible"] = True
            st["state"] = "evaluated"
        else:
            st["state"] = fam["state"]
            if fam["state"] == "blocked_offline":
                st["ready"] = False
            st.update({k: v for k, v in fam.items() if k != "state"})
    elif command == "evaluate" and st["ready"]:
        if production_root is None or Path(root).resolve() != Path(production_root).resolve():
            raise NonProductionJudge(f"{root} 唔係生產語料 {production_root}，唔准封判決")
        if sources["offline"]:
            st["state"] = "blocked_offline"
            st["ready"] = False
            st["blocked"] = sources["offline"][:20]
        else:
            st["evaluation"] = judge_once(arm, races)
            st["outcomes_visible"] = True
            st["state"] = "evaluated"
    H1._atomic_write(out_path, st)
    return st


def status_file_name(arm: Arm) -> str:
    return f"au-hyp-forward-{arm.id}.json"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["status", "evaluate", "nightly", "list"])
    ap.add_argument("--arm")
    ap.add_argument("--data-root", default=None)
    ap.add_argument("--output")
    ap.add_argument("--work-dir")
    a = ap.parse_args(argv)
    from wongchoi_paths import AU_RACING
    root = Path(a.data_root) if a.data_root else Path(AU_RACING)
    reg, rejected, reg_error = registered()
    arms_all = {**ARMS, **reg}
    if a.arm and a.arm not in arms_all:
        ap.error(f"冇呢個 arm：{a.arm}（registry：{reg_error or '正常'}）")
    if a.command == "list":
        # stdout 第一行 = JSON（runner 讀）；登記清單同時寫入 work dir，tracker 讀同一份
        doc = {"arms": list(arms_all), "rejected": rejected, "registry_error": reg_error}
        if a.work_dir:
            write_registered_list(Path(a.work_dir), reg, rejected, reg_error)
        print(json.dumps(doc, ensure_ascii=False))
        return 0
    if a.command == "nightly":
        if not a.work_dir:
            ap.error("nightly 要 --work-dir")
        rc = 0
        arms = [arms_all[a.arm]] if a.arm else list(arms_all.values())
        for arm in arms:
            try:
                out = Path(a.work_dir) / status_file_name(arm)
                st = run_arm(arm, "status", out, root, production_root=Path(AU_RACING))
                if (st.get("ready") or st.get("expired")) and st.get("state") != "evaluated":
                    st = run_arm(arm, "evaluate", out, root, production_root=Path(AU_RACING))
                print(f"{arm.id}: {st.get('state')} {st.get('races_collected')} 場／{st.get('race_days')} 日")
            except Exception as exc:  # 一個 arm 壞唔好拖死其他
                rc = 1
                print(f"{arm.id}: error {type(exc).__name__}: {exc}", file=sys.stderr)
        return rc
    if not (a.arm and a.output):
        ap.error("status／evaluate 要 --arm 同 --output")
    st = run_arm(arms_all[a.arm], a.command, Path(a.output), root, production_root=Path(AU_RACING))
    print(json.dumps({k: v for k, v in st.items() if k != "evaluation"}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
