#!/usr/bin/env python3
"""校準模型機率（SHADOW，EXP-20261125-07）：由綜合分出「入頭三」同「獨贏」機率，只寫 JSON，未上 dashboard。

點解要有：dashboard 而家只有排名同分數，冇「呢匹馬幾大機會入位」。分數本身唔係機率 —— 要用已結算賽果校準。
呢度用同判決尺**同一條公式**，唔另起一套（AGENTS.md「一樣嘢只准有一個標準」）：

  入頭三   p = σ(a + α·(raw − 場均) + γ·logit(3/N))      —— AU log-loss 尺 v2 / HKJC 回放尺 v5 嘅校準
  獨贏     p_i = softmax(β·(raw − 場均))                  —— 同 `market_ruler.py` 淨模型部分同一個形狀（條件 logit）

  AU：raw = 已發佈 `ability_score`（同 `au_eval.default_scorer` = live ability）；(X, y) 同 fit 直接用
      `au_logloss_ruler._xy(version="v2")` 同 `_fit` —— bit-identical，logit(3/N) 用 AU 尺嘅 `max(N−3, 1e-9)`。
  HKJC：raw = 已發佈 Logic 嘅 `ability_score_raw`（回放尺用嘅 raw，唔係顯示用嘅 `ability_score`）；
      logit(3/N) 用 HKJC 回放尺 v5 嘅 `field_logit`（N ≤ 3 當 N = 4）。兩邊喺 N ≥ 4 一模一樣，只係 N ≤ 3 嘅場唔同；
      fit 都用 `au_logloss_ruler._fit`（冇罰則 Newton，同 v5 sklearn C=1e6 嘅 MLE 一樣）。

防洩漏：
  * 只用**目標日之前**嘅賽日 fit（嚴格 <）；頭 20 個賽日只做訓練（warm-up），未夠就 `insufficient`。
  * 輸入係**賽前已發佈**嗰份預測（`unified_reflector_core.select_prerace_snapshot`，同覆盤／失手體檢同一個揀法；
    快照經 `wongchoi_paths.prediction_snapshot_dir`），唔係賽後重評嘅 meeting 目錄。
  * `live_record_exclusions` 入面嘅場次唔計。
  * 賠率**唔入**呢個模型；收市價只喺 `calibration_board.py` 做比較基準。
  * model_id：AU = golden fingerprint（`scoring_golden.json` sha256），HKJC = `SCORING_CONTRACT_VERSION`。
    只用「現行模型」嘅數據 fit：HKJC 逐匹睇 Logic 記低嘅 `scoring_contract_id`；AU Logic 冇記模型版本，
    所以用 golden 最後一次改動嘅 commit 時間做分界（快照 created_at 要遲過佢）。未夠 20 個賽日 = `insufficient`，
    另外附 `reference_all_models`（混埋舊模型數據 fit，只供參考，唔准當現行模型機率）。

    python3 model_probability.py --platform au|hkjc [--target-date YYYY-MM-DD] [--output PATH] [--dry-run]

輸出 `<資料根>/<AU|HKJC>_Prob_Calibration.json`：{model_id, fit_until, n_races, a, alpha, gamma, beta_win, status, ...}。
"""
from __future__ import annotations

import argparse
import ast
import copy
import hashlib
import json
import math
import os
import re
import subprocess
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
SHARED = HERE.parent
AU_SCRIPTS = REPO / ".agents/skills/au_racing/au_wong_choi_auto/scripts"
HKJC_SCRIPTS = REPO / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts"
HKJC_RESULTS = REPO / ".agents/skills/hkjc_racing/hkjc_reflector/scripts"
for _p in (str(REPO / ".agents/skills/hkjc_racing/hkjc_daily_auto"), str(AU_SCRIPTS), str(HKJC_RESULTS), str(SHARED), str(HERE), str(REPO)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import au_logloss_ruler as L  # noqa: E402
from engine_score import engine_races, engine_ranks, is_blended, require_complete_delta  # noqa: E402,F401
from sealed_snapshot import SealedSnapshot, SnapshotCorrupt  # noqa: E402
from wongchoi_paths import SnapshotArchiveOffline  # noqa: E402

WARMUP_DAYS = L.WARMUP_DAYS          # 20：同判決尺
AU_BLEND_FROZEN = AU_SCRIPTS.parents[1] / "au_daily_auto/resources/au_tabicl_frozen.json"      # = blend_receipt.FROZEN_PATH
AU_GOLDEN = REPO / ".agents/skills/au_racing/au_wong_choi_auto/tests/golden/scoring_golden.json"
HKJC_SCORING = HKJC_SCRIPTS / "hkjc_racing_engine" / "scoring.py"
HKJC_MEETING = re.compile(r"^\d{4}-\d{2}-\d{2}_(ShaTin|HappyValley)$")
OUTPUT_NAMES = {"au": "AU_Prob_Calibration.json", "hkjc": "HKJC_Prob_Calibration.json"}
EXPERIMENT = "EXP-20261125-07"


# ---------------------------------------------------------------- 公式

def field_logit(n: int, platform: str) -> float:
    """logit(3/N)。AU = au_logloss_ruler v2（max(N−3, 1e-9)）；HKJC = 回放尺 v5（N ≤ 3 當 4）。"""
    if platform == "au":
        return float(np.log(3 / max(n - 3, 1e-9)))
    n = max(int(n), 4)
    return float(np.log(3.0 / (n - 3.0)))


def top3_xy(race: dict, platform: str):
    """→ (X[n×2], y)。AU 直接用判決尺嘅 `_xy`，保證同一條公式。"""
    if platform == "au":
        return L._xy(race, version="v2")
    r = np.array([x["ability"] for x in race["rows"]], float)
    y = np.array([int(x["pos"] <= 3) for x in race["rows"]])
    return np.column_stack([r - r.mean(), np.full(len(r), field_logit(len(r), platform))]), y


def eligible(races: list[dict], platform: str) -> list[dict]:
    """AU = `au_logloss_ruler.eligible`（乾淨語料起點 2026-08-05）再加頭三齊；HKJC 同一套頭三條件但冇起點。

    I376：AU 判決尺只要求「有頭馬兼 ≥3 匹入三甲」，`[1,3,3]` 呢類欠第二名嘅場都收；校準樣本改用同 HKJC
    一樣嘅 `complete_top_three`（平頭照佢現有規則）。判決尺本身唔郁。"""
    from eval_metrics import complete_top_three

    def top_three_ok(r):
        return complete_top_three([{'horse_no': x.get('n', i), 'placing': x['pos']} for i, x in enumerate(r['rows'], 1)])
    if platform == "au":
        return [r for r in L.eligible(races) if top_three_ok(r)]
    out = [r for r in races if top_three_ok(r)]
    return sorted(out, key=lambda r: (r["date"], r["meeting"], r["race"]))


def ineligible(races: list[dict], platform: str) -> list[dict]:
    """`eligible` 剔走嘅場次（唯一合資格清單嘅補集）→ [{meeting, date, race, reason}]，俾覆盤核數另列。"""
    kept = {id(r) for r in eligible(races, platform)}
    out = []
    for r in races:
        if id(r) in kept:
            continue
        reason = ("before_clean_since" if platform == "au" and str(r.get("date") or "") < L.CLEAN_SINCE
                  else "incomplete_top_three")
        out.append({"meeting": r["meeting"], "date": r["date"], "race": r["race"], "reason": reason})
    return out


def fit_top3(races: list[dict], platform: str):
    """→ (a, α, γ)。冇罰則 logistic Newton（`au_logloss_ruler._fit`）。"""
    X, Y = zip(*(top3_xy(r, platform) for r in races))
    return L._fit(np.concatenate(X), np.concatenate(Y))


def _win_parts(race: dict):
    r = np.array([x["ability"] for x in race["rows"]], float)
    winners = [i for i, x in enumerate(race["rows"]) if x["pos"] == 1]
    return r - r.mean(), (winners[0] if len(winners) == 1 else None)


def fit_win(races: list[dict]) -> float:
    """條件 logit 頭馬：max Σ [β·x_w − log Σ exp(β·x_i)]，x = raw − 場均。一維 Newton。死熱頭馬嘅場唔計。"""
    parts = [p for p in map(_win_parts, races) if p[1] is not None and len(p[0]) >= 2]
    beta = 0.0
    for _ in range(100):
        g = h = 0.0
        for x, w in parts:
            z = beta * x
            e = np.exp(z - z.max())
            p = e / e.sum()
            m = float(p @ x)
            g += float(x[w]) - m
            h -= float(p @ (x * x)) - m * m
        if h >= 0:
            break
        step = -g / h
        beta += step
        if abs(step) < 1e-10:
            break
    return float(beta)


def top3_probs(abilities, params: dict, platform: str) -> np.ndarray:
    r = np.asarray(abilities, float)
    z = params["a"] + params["alpha"] * (r - r.mean()) + params["gamma"] * field_logit(len(r), platform)
    return 1 / (1 + np.exp(-np.clip(z, -30, 30)))


def top2_params_before(races: list[dict], target_date: str, platform: str, warmup: int = WARMUP_DAYS) -> dict:
    """Fit the same logistic architecture as top3, with top-two labels and logit(2/N)."""
    train = [r for r in eligible(races, platform) if r['date'] < target_date
             and len(r['rows']) > 2 and sum(x['pos'] <= 2 for x in r['rows']) == 2]
    days = sorted({r['date'] for r in train})
    base = {'fit_until': days[-1] if days else None, 'n_races': len(train), 'n_days': len(days)}
    if len(days) < warmup:
        return {**base, 'status': 'insufficient'}
    xs, ys = [], []
    for race in train:
        abilities = np.array([x['ability'] for x in race['rows']], float)
        xs.append(np.column_stack([abilities - abilities.mean(),
                                   np.full(len(abilities), np.log(2 / (len(abilities) - 2)))]))
        ys.append(np.array([int(x['pos'] <= 2) for x in race['rows']]))
    a, alpha, gamma = L._fit(np.concatenate(xs), np.concatenate(ys))
    return {**base, 'status': 'ok', 'a': float(a), 'alpha': float(alpha), 'gamma': float(gamma)}


def top2_probs(abilities, params: dict) -> np.ndarray:
    r = np.asarray(abilities, float)
    if len(r) <= 2:
        raise ValueError('top2 requires more than two runners')
    z = params['a'] + params['alpha'] * (r - r.mean()) + params['gamma'] * np.log(2 / (len(r) - 2))
    return 1 / (1 + np.exp(-np.clip(z, -30, 30)))


def win_probs(abilities, beta: float) -> np.ndarray:
    r = np.asarray(abilities, float)
    z = beta * (r - r.mean())
    e = np.exp(z - z.max())
    return e / e.sum()


def fit_params(races: list[dict], platform: str) -> dict:
    a, alpha, gamma = fit_top3(races, platform)
    return {"a": a, "alpha": alpha, "gamma": gamma, "beta_win": fit_win(races)}


def params_before(races: list[dict], target_date: str, platform: str, warmup: int = WARMUP_DAYS) -> dict:
    """只用 target_date **之前**嘅賽日 fit。少過 warm-up 日數 = insufficient（冇參數）。"""
    train = [r for r in eligible(races, platform) if r["date"] < target_date]
    days = sorted({r["date"] for r in train})
    base = {"fit_until": days[-1] if days else None, "n_races": len(train), "n_days": len(days)}
    if len(days) < warmup:
        return {**base, "status": "insufficient", "a": None, "alpha": None, "gamma": None, "beta_win": None}
    return {**base, "status": "ok", **fit_params(train, platform)}


def walk_forward(races: list[dict], platform: str, warmup: int = WARMUP_DAYS, *, output_days: int | None = None) -> dict:
    """→ {賽日: params}：每個賽日用嗰日之前全部賽日重 fit（每日重 fit）；頭 warm-up 日冇。"""
    races = eligible(races, platform)
    days = sorted({r["date"] for r in races})
    by = defaultdict(list)
    for r in races:
        by[r["date"]].append(r)
    # output_days restricts the returned dates, never the training data.
    # Each fit is independent, so skipping unused earlier fits cannot affect
    # the next one. The default remains the full walk-forward series.
    if output_days is not None and (type(output_days) is not int or output_days <= 0):
        raise ValueError("output_days must be a positive integer")
    first = max(warmup, len(days) - output_days) if output_days is not None else warmup
    out, train = {}, []
    for i, d in enumerate(days):
        if i >= first:
            out[d] = fit_params(train, platform)
        train.extend(by[d])
    return out


# ---------------------------------------------------------------- model_id

def model_id(platform: str) -> str:
    if platform == "au":
        return "au_golden:" + hashlib.sha256(AU_GOLDEN.read_bytes()).hexdigest()[:16]
    tree = ast.parse(HKJC_SCORING.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "SCORING_CONTRACT_VERSION" for t in node.targets):
            return ast.literal_eval(node.value)
    raise RuntimeError("搵唔到 SCORING_CONTRACT_VERSION")


def blend_model_id() -> str:
    """AU 混合排名嘅 id：引擎或者凍結權重任何一樣改咗都唔同，所以同純引擎唔會撈亂。"""
    return model_id("au") + "+blend:" + hashlib.sha256(AU_BLEND_FROZEN.read_bytes()).hexdigest()[:16]


def blend_win_probs(abilities) -> np.ndarray:
    """混合校準未夠數之前用：凍結權重本身嘅定義 softmax(engine_weight × 混合分 / 10)，冇再擬合。"""
    weight = json.loads(AU_BLEND_FROZEN.read_text(encoding="utf-8"))["engine_weight"]
    return win_probs(abilities, float(weight) / 10)


def au_model_epoch(*extra: Path) -> str | None:
    """AU golden（同 `extra`）最後一次改動嘅 commit 時間（ISO）。冇 git = None。"""
    try:
        out = subprocess.run(["git", "-C", str(REPO), "log", "-1", "--format=%cI", "--", str(AU_GOLDEN), *map(str, extra)],
                             capture_output=True, text=True, timeout=30).stdout.strip()
        return out or None
    except (OSError, subprocess.SubprocessError):
        return None


def current_model_races(races: list[dict], platform: str, mid: str, epoch: str | None) -> list[dict]:
    if platform == "hkjc":
        return [r for r in races if r.get("model_ids") == {mid}]
    if not epoch:
        return []
    cut = datetime.fromisoformat(epoch)
    return [r for r in races if r.get("published_at") and datetime.fromisoformat(r["published_at"]) > cut]


# ---------------------------------------------------------------- 讀已發佈預測 + 賽果

def _core():
    sys.path.insert(0, str(SHARED / "race_reflector" / "scripts"))
    import unified_reflector_core as core  # noqa: E402
    return core


def _float(v):
    try:
        f = float(str(v).replace("$", "").strip())
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def meeting_list(platform: str, root: Path) -> list[Path]:
    if platform == "au":
        from corpus_paths import meeting_dirs
        return [m for m in meeting_dirs(root) if m.name[:10] >= L.CLEAN_SINCE]
    return sorted(p for p in Path(root).iterdir() if p.is_dir() and HKJC_MEETING.match(p.name))


def _hkjc_logic_rows(analysis_dir: Path, race_num: int, *, verified_bytes: bytes | None = None) -> dict[int, dict]:
    if verified_bytes is None:
        path = analysis_dir / f"Race_{race_num}_Logic.json"
        if not path.is_file():
            return {}
        text = path.read_text(encoding="utf-8")  # 舊 caller 行為不變（Astra 12-17）
    else:
        text = verified_bytes.decode("utf-8")  # 同樣只收 UTF-8（BOM 會令 json 失敗，同 read_text 一致）
    horses = (json.loads(text).get("horses") or {})
    out = {}
    for key, horse in horses.items():
        auto = (horse or {}).get("python_auto") or {}
        try:
            n = int(key)
        except ValueError:
            continue
        if auto.get("ability_score_raw") is None:
            continue
        out[n] = {"ability": float(auto["ability_score_raw"]), "model_id": auto.get("scoring_contract_id"),
                  "name": horse.get("horse_name")}
    return out


def _corrupt(meeting_dir: Path, exc: Exception) -> tuple[list[dict], str]:
    print(f"❌ {meeting_dir.name} 封存快照壞咗，成個場次唔入校準：{exc}", file=sys.stderr)
    return [], "corrupt"


def collect_meeting(platform: str, meeting_dir: Path, core=None) -> tuple[list[dict], str]:
    """→ (場次 list, 來源標籤)。來源：snapshot / offline / corrupt / no_results / excluded / unverified_cutoff / no_prerace_snapshot。"""
    from live_record_exclusions import is_excluded

    core = core or _core()
    if is_excluded(platform, meeting_dir.name):
        return [], "excluded"
    if platform == "hkjc":
        from hkjc_results_db import find_meeting_results_file
        results_file = find_meeting_results_file(meeting_dir)
    else:
        results_file = core.find_existing_results_file(platform, meeting_dir)
    if not results_file:
        return [], "no_results"
    try:
        snapshot, created, _post = core.select_prerace_snapshot(meeting_dir, platform)
    except SnapshotArchiveOffline:
        return [], "offline"
    except SnapshotCorrupt as exc:
        return _corrupt(meeting_dir, exc)
    if _post is None:
        return [], "unverified_cutoff"
    if snapshot is None:
        return [], "no_prerace_snapshot"
    analysis_dir = snapshot
    raw_results = json.loads(Path(results_file).read_text(encoding="utf-8")) if platform == "hkjc" else None
    results = core.load_structured_results(platform, Path(results_file), **({"data": raw_results} if platform == "hkjc" else {}))
    try:
        sealed = SealedSnapshot(snapshot)
        sealed.verify()
        preds = core.load_prediction_rows(analysis_dir, platform, sealed=sealed) if platform == "au" else None
        logic = {name: sealed.read(name) for name in sealed.names("Race_*_Logic.json")} if platform == "hkjc" else {}
    except SnapshotCorrupt as exc:
        return _corrupt(meeting_dir, exc)
    date_s = meeting_dir.name[:10]
    races = []
    for race_num in sorted(results):
        try:
            require_complete_delta((preds or {}).get(race_num, []))   # 引擎檔永遠純引擎；有混合欄位 = 讀錯，成場唔要
        except ValueError:
            continue
        scratched = set(results[race_num].get("scratched_horse_numbers") or [])
        actual = {r["horse_no"]: r for r in results[race_num].get("results") or []
                  if r.get("horse_no") and r["horse_no"] not in scratched and 0 < int(r.get("placing") or 0) < 90}
        if platform == "au":
            scored = {p["horse_no"]: {"ability": p["ability_score"], "name": p["horse_name"], "model_id": None}
                      for p in (preds or {}).get(race_num, []) if p.get("ability_score") is not None}
        else:
            raw = logic.get(f"Race_{race_num}_Logic.json")
            scored = _hkjc_logic_rows(analysis_dir, race_num, verified_bytes=raw) if raw is not None else {}
        # `ability` = 純引擎分（混合分只喺快照收據，見 `_blend_races`）
        if platform == "hkjc":
            from hkjc_result_position import normalize_horse_name, reserve_substitution_field
            raw_rows = (raw_results.get(str(race_num)) or {}).get("results", [])
            if reserve_substitution_field(raw_rows, {str(n): s["name"] for n, s in scored.items()}):
                continue
            try:
                if any(not scored[n]["name"] or not actual[n].get("horse_name") or
                       normalize_horse_name(scored[n]["name"]) != normalize_horse_name(actual[n]["horse_name"])
                       for n in actual if n in scored):
                    continue
            except (TypeError, ValueError):
                continue
        rows = [{"n": n, "name": s["name"], "ability": float(s["ability"]), "pos": int(actual[n]["placing"]),
                 "sp": _float(actual[n].get("odds")), "model_id": s["model_id"]}
                for n, s in sorted(scored.items()) if n in actual]
        # 有結果但冇預測嘅馬 = 預測唔齊，成場唔要（唔好靜靜令 N 細咗）
        if len(rows) < 2 or len(rows) != len(actual):
            continue
        from eval_metrics import complete_top_three
        # AU 唔喺收集度剔（會郁顯示用勝率）；校準樣本由 `eligible` 剔（I376）
        if platform == "hkjc" and not complete_top_three(list(actual.values())):
            continue
        races.append({"date": date_s, "meeting": meeting_dir.name, "race": int(race_num), "rows": rows,
                      "published_at": created.isoformat() if created else None,
                      "snapshot_path": str(Path(snapshot).resolve()),
                      "snapshot_manifest_sha256": sealed.manifest_sha256,
                      "snapshot_verified": sealed.verified,  # False = 舊快照冇 SHA，照用但未核實
                      "model_ids": {x["model_id"] for x in rows}})
    return races, ("snapshot" if snapshot else "meeting_dir")


def _source_state(meeting_dir: Path, names) -> tuple | None:
    """AU 場次來源狀態；離線或者讀唔到 → None（即係要重新完整讀）。

    合約（K303）：同一個 run 內，封存咗嘅快照當不可變（有 SHA 嘅第一次讀已核對；舊快照冇 SHA），唔再逐檔睇（外置碟逐檔要成分鐘）。
    仲會變嘅嘢全部要睇：場次夾頂層（賽果、搬遷標記），同兩個快照資料夾仲喺唔喺度、有冇多咗或者少咗快照。
    """
    from wongchoi_paths import prediction_snapshot_dir

    try:
        with os.scandir(meeting_dir) as it:
            state = sorted((e.name, st.st_size, st.st_mtime_ns, st.st_ino) for e in it for st in (e.stat(),))
        for name in names:
            directory = prediction_snapshot_dir(meeting_dir, name)
            state.append((str(directory), tuple(sorted(os.listdir(directory))) if directory.is_dir() else None))
    except (OSError, ValueError, SnapshotArchiveOffline):
        return None
    return tuple(state)


def _au_history_version(core) -> str:
    from au_betting_strategy_backtest import source_fingerprint
    from live_record_exclusions import EXCLUSIONS_PATH
    import wongchoi_paths

    # Scope this memo to one Sydney night and the actual collector/reader code
    # (including uncommitted changes in a worktree).
    files = [Path(__file__), Path(core.__file__), Path(wongchoi_paths.__file__),
             HERE / "sealed_snapshot.py", HERE / "engine_score.py",
             SHARED / "live_record_exclusions.py", EXCLUSIONS_PATH]
    return f"{default_target('au')}:{sys.version}:{source_fingerprint(files)['combined_sha256']}"


def _au_history_key(meeting, core, version):
    """Bind the chosen result and all flat candidate snapshot files, including losing manifests/scopes."""
    from live_record_exclusions import is_excluded
    from wongchoi_paths import is_snapshot_staging_dir, prediction_snapshot_dir, snapshot_offload_marker

    if is_excluded("au", meeting.name):
        return None

    def stamp(path, st):
        return (str(path), st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino)

    result = core.find_existing_results_file("au", meeting)
    if not result:
        return None
    state = [stamp(result, result.stat())]
    for name in core.SNAPSHOT_DIRS:
        tree = prediction_snapshot_dir(meeting, name)
        marker = snapshot_offload_marker(meeting, name)
        if marker.is_file():
            state.append(stamp(marker, marker.stat()))
        try:
            snapshots = os.scandir(tree)
        except FileNotFoundError:
            continue
        with snapshots:
            for snap in snapshots:
                if is_snapshot_staging_dir(snap.name) or not snap.is_dir():
                    continue
                directory = Path(snap.path)
                state.append((str(directory), str(directory.resolve())))
                with os.scandir(directory) as entries:
                    state.extend(stamp(e.path, e.stat()) for e in entries)
    return hashlib.sha256(json.dumps([version, sorted(state)]).encode()).hexdigest()


def _read_au_history(path):
    try:
        checksum, payload = path.read_bytes().split(b"\n", 1)
        if hashlib.sha256(payload).hexdigest().encode() != checksum:
            raise ValueError("checksum mismatch")
        key, races = json.loads(payload)
        for race in races:
            race["model_ids"] = set(race["model_ids"])
        return key, races
    except FileNotFoundError:
        pass
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(f"⚠️ AU 歷史快取 {path} 讀唔到，重新收集：{exc}", file=sys.stderr)
    return None


def _shared_au_meeting(meeting, core, path, version, cache):
    from ledger_io import atomic_write_text, locked

    try:
        with locked(path):
            memory = cache.get(str(meeting)) if cache is not None else None
            if memory and memory[0] and _au_history_key(meeting, core, version) == memory[0]:
                return copy.deepcopy(memory[1]), "snapshot"
            saved = _read_au_history(path)
            for _ in range(2):
                before = _au_history_key(meeting, core, version)
                if before and saved and before == saved[0]:
                    got = saved[1]
                    break
                got, src = collect_meeting("au", meeting, core)
                if not before or src != "snapshot" or not got:
                    return got, src
                if before != _au_history_key(meeting, core, version):
                    continue
                payload = json.dumps([before, got], default=list, separators=(",", ":"))
                checksum = hashlib.sha256(payload.encode()).hexdigest()
                try:
                    atomic_write_text(path, checksum + "\n" + payload)
                except OSError as exc:
                    print(f"⚠️ {path} 歷史快取寫唔到：{exc}", file=sys.stderr)
                break
            else:
                raise RuntimeError(f"{meeting} 歷史輸入持續改動，無法核實")
            if cache is not None:
                cache[str(meeting)] = (before, copy.deepcopy(got))
            return got, "snapshot"
    except (OSError, SnapshotArchiveOffline) as exc:
        print(f"⚠️ {meeting} 無法核實歷史快取 {path}，重新收集：{exc}", file=sys.stderr)
        return collect_meeting("au", meeting, core)


def collect(platform: str, root: Path, until: str | None = None, *, fail_offline: bool = False,
            cache: dict | None = None, shared_au: bool = False) -> tuple[list[dict], dict]:
    """AU 夜間程式共用逐場次磁碟快取；其他 caller 可以沿用單一 run 嘅記憶體 cache（K303）。"""
    run_cache = cache if platform == "au" and not shared_au else None
    core = _core()
    version = None
    if platform == "au" and shared_au:
        from wongchoi_paths import control_state_root
        cache_dir = control_state_root() / "au_history" / hashlib.sha256(os.fsencode(Path(root).resolve())).hexdigest()
        try:
            version = _au_history_version(core)
        except OSError as exc:
            print(f"⚠️ AU 歷史快取版本讀唔到，重新收集：{exc}", file=sys.stderr)
    races, sources = [], defaultdict(int)
    for m in meeting_list(platform, root):
        if until and m.name[:10] >= until:
            continue
        before = _source_state(m, core.SNAPSHOT_DIRS) if run_cache is not None else None
        saved = run_cache.pop(str(m), None) if run_cache is not None else None
        if version is not None:
            got, src = _shared_au_meeting(m, core, cache_dir / (m.name + ".cache"), version, cache)
        elif saved and before is not None and saved[0] == before:
            got, src = copy.deepcopy(saved[1]), "snapshot"
            run_cache[str(m)] = saved
        else:
            got, src = collect_meeting(platform, m, core)
            # 讀之前同讀之後一樣先記住：途中有人改過就下次再讀
            if src == "snapshot" and got and before is not None and _source_state(m, core.SNAPSHOT_DIRS) == before:
                run_cache[str(m)] = (before, copy.deepcopy(got))
        if platform == "hkjc" and src == "no_results" and m.name[:10] < default_target(platform):
            print(f"❌ missing HKJC results: {m.name}", file=sys.stderr)
            sources["missing_results"] += 1
        if fail_offline and src == "offline":
            raise SnapshotArchiveOffline(f"snapshot offline: {m.name}")
        if fail_offline and src == "corrupt":
            raise SnapshotCorrupt(f"snapshot corrupt: {m.name}")
        sources[src] += 1
        races.extend(got)
    return races, dict(sources)


def default_root(platform: str) -> Path:
    from wongchoi_paths import AU_RACING, HK_RACING
    return Path(AU_RACING if platform == "au" else HK_RACING)


def default_target(platform: str) -> str:
    if platform == "hkjc":
        sys.path.insert(0, str(HKJC_SCRIPTS))
        from hkjc_racing_engine.live_priors import hk_today
        return hk_today().isoformat()
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo("Australia/Sydney")).date().isoformat()


def _optional_top2(cur, target, platform):
    """The additional display calibration may fail independently of WIN and top three."""
    try:
        fit = top2_params_before(cur, target, platform)
        if fit["status"] == "ok" and not all(math.isfinite(fit[k]) for k in ("a", "alpha", "gamma")):
            raise ValueError("non-finite parameters")
        return fit
    except (np.linalg.LinAlgError, ValueError, KeyError, TypeError, ArithmeticError):
        return {"status": "fit_failed", "reason": "top2_calibration_unavailable"}


def _blend_races(races: list[dict]) -> list[dict]:
    """有效混合收據（同一份賽前快照）嘅場次，`ability` 換做正式混合分；其他場次唔要。
    冇收據嘅快照唔讀任何 Logic。"""
    import blend_receipt
    out, has = [], {}
    for race in races:
        snap = race.get("snapshot_path")
        if not snap:
            continue
        if snap not in has:
            has[snap] = blend_receipt.has_receipts(snap)
        got = blend_receipt.official(snap, race["race"]) if has[snap] else None
        if got is None or any(str(x["n"]) not in got.score for x in race["rows"]):
            continue
        out.append({**race, "rows": [{**x, "ability": got.score[str(x["n"])]} for x in race["rows"]]})
    return out


def build(platform: str, races: list[dict], target: str, *, mid: str, epoch: str | None, previous: dict | None = None,
          sources: dict | None = None) -> dict:
    if platform == "hkjc" and (sources or {}).get("missing_results"):
        raise ValueError(f"missing HKJC results: {sources['missing_results']} meeting(s); previous calibration preserved")
    races = engine_races(races)      # 主參數永遠淨係純引擎；混合另外一套，喺下面 `blend`（讀快照收據）
    cur = current_model_races(races, platform, mid, epoch)
    p = params_before(cur, target, platform)
    ref = params_before(races, target, platform)
    out = {
        "experiment": EXPERIMENT, "shadow": True, "platform": platform, "model_id": mid,
        "model_epoch": epoch if platform == "au" else None, "target_date": target,
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "formula": {"top3": "sigmoid(a + alpha*(raw - race_mean) + gamma*logit(3/N))",
                    "win": "softmax(beta_win*(raw - race_mean))",
                    "raw": "ability_score" if platform == "au" else "ability_score_raw",
                    "field_logit": "log(3/max(N-3,1e-9)) (AU ruler v2)" if platform == "au"
                    else "log(3/(max(N,4)-3)) (HKJC replay ruler v5)"},
        **p,
        # Same pre-meeting top-two calibration used by both second-stage
        # place models. Cache it once here, even when there are no odds.
        "top2": _optional_top2(cur, target, platform),
        "reference_all_models": {k: ref[k] for k in ("status", "fit_until", "n_races", "n_days", "a", "alpha",
                                                     "gamma", "beta_win")},
        "sources": sources or {},
    }
    blended = _blend_races(races) if platform == "au" else []
    if blended:
        blend_epoch = au_model_epoch(AU_BLEND_FROZEN)
        cur_blend = current_model_races(blended, platform, "", blend_epoch)
        out["blend"] = {"model_id": blend_model_id(), "model_epoch": blend_epoch, **params_before(cur_blend, target, platform),
                        "top2": _optional_top2(cur_blend, target, platform)}
    if p["status"] == "insufficient":
        out["reason"] = "current_model_days_below_warmup" if cur or races else "no_data"
    if previous and previous.get("model_id") not in (None, mid):
        out["model_changed_from"] = previous.get("model_id")
    return out


def load_previous(path: Path) -> dict | None:
    """上一份校準參數；冇檔、讀唔到或者唔係 JSON object 都當冇（唔可以聲稱已保留）。"""
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def usable_previous(value: dict | None) -> bool:
    return isinstance(value, dict) and value.get("status") == "ok" and all(
        isinstance(value.get(k), (int, float)) and not isinstance(value[k], bool) and math.isfinite(value[k])
        for k in ("a", "alpha", "gamma")
    )


def kept_note(previous: dict | None) -> str:
    return "保留上一份校準參數" if usable_previous(previous) else "冇可用嘅上一份校準參數（首次或已遺失），今次冇參數可用"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--platform", choices=("au", "hkjc"), required=True)
    ap.add_argument("--data-root", default=None)
    ap.add_argument("--target-date", default=None)
    ap.add_argument("--output", default=None)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    root = Path(args.data_root) if args.data_root else default_root(args.platform)
    target = args.target_date or default_target(args.platform)
    out = Path(args.output) if args.output else root / OUTPUT_NAMES[args.platform]
    previous = load_previous(out)
    try:
        races, sources = collect(args.platform, root, until=target, fail_offline=not args.dry_run)
        if not args.dry_run and sources.get("missing_results"):
            raise FileNotFoundError(f"missing HKJC results: {sources['missing_results']} meeting(s)")
    except FileNotFoundError as exc:
        print(f"❌ 賽果缺失，{kept_note(previous)}，今次唔寫：{exc}", file=sys.stderr)
        return 1
    except SnapshotArchiveOffline as exc:
        print(f"❌ 封存快照離線，{kept_note(previous)}，今次唔寫：{exc}", file=sys.stderr)
        return 1
    except SnapshotCorrupt as exc:
        print(f"❌ 封存快照壞咗，{kept_note(previous)}，今次唔寫：{exc}", file=sys.stderr)
        return 1
    if not args.dry_run and sources.get("corrupt"):
        print(f"❌ 封存快照壞咗，{kept_note(previous)}，今次唔寫", file=sys.stderr)
        return 1
    payload = build(args.platform, races, target, mid=model_id(args.platform),
                    epoch=au_model_epoch() if args.platform == "au" else None, previous=previous, sources=sources)
    text = json.dumps(payload, ensure_ascii=False, indent=1)
    if not args.dry_run:
        tmp = out.with_suffix(".tmp")
        tmp.write_text(text + "\n", encoding="utf-8")
        tmp.replace(out)
    print(json.dumps({k: payload[k] for k in ("platform", "status", "model_id", "fit_until", "n_races", "n_days",
                                              "a", "alpha", "gamma", "beta_win")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
