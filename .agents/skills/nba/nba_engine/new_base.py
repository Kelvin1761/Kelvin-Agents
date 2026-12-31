"""EXP-20261224-47 新底（Kelvin 12-28 批「試上線」）：用 numpy 計匯出咗嘅 xgboost 樹，出四項數據嘅完整分佈。

計法逐行跟 docs/experiments/patches/nba_model_profit_20261224/predict.py（dev 比較嗰份 p_new 就係佢出）：
  捨入   z_rate_s_*／z_rate_k_*／z_minutes_s 用 %.5g；其餘浮點先 %.5g（build27 寫 CSV）再 %.3g；整數欄唔郁；之後 float32
  分鐘   multi:softprob 12 格 → 每格中位 mids
  兩段式 每格 actual=mid、base_margin = log(S mu / S 分鐘) + log(mid) → mu → 校準 q → NB；按分鐘格機會加權
  直接式 base_margin = log(S mu) → 校準 q3 → NB；最後兩式平均
xgboost 內部嘅 float32 逐棵加、expf、softmax 都照做（匯出腳本同原模型逐行對 ≤1e-9）。
樹檔放資料根（唔入 git），repo 只有 new_base_model.json 記 sha256；sha 唔啱就當讀唔到，唔准用。
開關 WC_NBA_NEW_BASE（2026-12-28 起預設 1：Kelvin K252 試上線；設 0 = 即刻退回舊底）只喺 legs 決定正式用唔用；呢度永遠只計、唔拋錯。

第二個模型（EXP-20261231-01 L 臂：102 欄＋賽前傷停名單 25 欄；正式用計分嗰刻 package 嗰份名單，唔限 21:00）：開關 WC_NBA_ABSENCE_BASE，未設 = 1 = 開（試上線）；
設 0 即刻退回現行新底。樹檔喺 <control>/models/nba-new-base-absence-20261231/（WC_NBA_ABSENCE_BASE_DIR 可改），sha 記喺
new_base_absence_model.json（同現行 manifest 分開）。任何一樣唔齊（名單、25 欄、sha）都只係退返現行新底。
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import sys
from functools import lru_cache
from pathlib import Path

ENV = "WC_NBA_NEW_BASE"
DIR_ENV = "WC_NBA_NEW_BASE_DIR"
MANIFEST = Path(__file__).with_name("new_base_model.json")
STATS = ("PTS", "REB", "AST", "FG3M")
EXACT_PREFIX = ("z_rate_s_", "z_rate_k_")
CHUNK = 1024
ABSENCE_ENV = "WC_NBA_ABSENCE_BASE"
ABSENCE_DIR_ENV = "WC_NBA_ABSENCE_BASE_DIR"
ABSENCE_MANIFEST = Path(__file__).with_name("new_base_absence_model.json")
ABSENCE_EXP = "EXP-20261231-01"
ABSENCE_CONTRACT = 1
ABSENCE_SOURCE = "new_base_absence"
POPULATION_REASONS = frozenset({"below_15_minutes", "history_lt5"})


class ModelUnavailable(RuntimeError):
    pass


def enabled() -> bool:
    """冇設 = 開（試上線）；設咗就只有 1 先開，其他任何值 = 關。"""
    return os.environ.get(ENV, "1").strip() == "1"


def absence_enabled() -> bool:
    """EXP-20261231-01：冇設 = 開（試上線，K249）；設 0 = 即刻退回現行新底；現行新底都要開。"""
    return os.environ.get(ABSENCE_ENV, "1").strip() == "1" and enabled()


def manifest() -> dict:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def data_dir() -> Path:
    override = os.environ.get(DIR_ENV)
    if override and override.strip():
        return Path(override.strip()).expanduser()
    root = Path(__file__).resolve().parents[4]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from wongchoi_paths import control_state_root
    return control_state_root() / "models" / "nba-new-base-20261224"


def absence_manifest() -> dict:
    return json.loads(ABSENCE_MANIFEST.read_text(encoding="utf-8"))


def absence_data_dir() -> Path:
    override = os.environ.get(ABSENCE_DIR_ENV)
    if override and override.strip():
        return Path(override.strip()).expanduser()
    root = Path(__file__).resolve().parents[4]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from wongchoi_paths import control_state_root
    return control_state_root() / "models" / "nba-new-base-absence-20261231"


def model_value(column: str, value) -> float:
    """一格特徵 → 模型見到嘅數（float64；之後先轉 float32）。同 build27 寫 CSV＋predict.py 讀返再捨入一樣。"""
    import numpy as np
    if isinstance(value, bool) or not isinstance(value, (int, float, np.integer, np.floating)):
        raise ValueError(column)
    if isinstance(value, (int, np.integer)):
        return float(value)                                  # 整數欄：CSV 讀返係 int，predict.py 唔捨入
    v = float(value)
    if not math.isfinite(v):
        raise ValueError(column)
    v = float("%.5g" % v)
    return float(("%.5g" if column.startswith(EXACT_PREFIX) or column == "z_minutes_s" else "%.3g") % v)


# ── 樹 ─────────────────────────────────────────────────────────────────────
class Forest:
    """一個 xgboost booster 嘅全部樹（已補齊成同一長度）。z：npz（或者 dict），鍵 = f"{name}__{欄}"。"""

    def __init__(self, z, name: str):
        import numpy as np
        g = lambda k: np.asarray(z[f"{name}__{k}"])  # noqa: E731
        self.feature, self.left, self.right = g("feature").astype(np.intp), g("left").astype(np.intp), g("right").astype(np.intp)
        self.threshold, self.value = g("threshold").astype(np.float32), g("value").astype(np.float32)
        self.default_left, self.group = g("default_left").astype(bool), g("group").astype(np.intp)
        self.bias, self.depth = g("bias").astype(np.float32), int(g("depth"))
        self.groups = len(self.bias)

    def margin(self, X, base=None):
        """X float32 (R, F)。base = None 用 bias（softprob）；否則 base_margin (R,)（poisson，同 DMatrix 一樣轉 float32）。
        先放起點，再逐棵樹按次序 float32 加（xgboost CPU predictor 嘅次序；唔用 pairwise sum）。"""
        import numpy as np
        R, T = len(X), len(self.group)
        out = np.empty((R, self.groups), np.float32)
        out[:] = self.bias[None, :] if base is None else np.asarray(base, np.float32)[:, None]
        tix = np.arange(T)[None, :]
        step = max(1, min(CHUNK, 2_000_000 // max(T, 1)))                 # 每批 行 × 樹 ≤ 2M 格，慳記憶體
        for lo in range(0, R, step):
            x = X[lo:lo + step]
            rix = np.arange(len(x))[:, None]
            node = np.zeros((len(x), T), np.intp)
            for _ in range(self.depth):
                leaf = self.left[tix, node] < 0
                v = x[rix, self.feature[tix, node]]
                go = np.where(np.isnan(v), self.default_left[tix, node], v < self.threshold[tix, node])
                node = np.where(leaf, node, np.where(go, self.left[tix, node], self.right[tix, node]))
            if not (self.left[tix, node] < 0).all():
                raise ModelUnavailable("tree_depth")
            leaves, acc = self.value[tix, node], out[lo:lo + step]
            for t in range(T):
                acc[:, self.group[t]] += leaves[:, t]
        return out


def softmax(m):
    """xgboost common::Softmax：float32 減最大、expf；double 累加；再 float32 除。"""
    import numpy as np
    e = np.exp(m - m.max(axis=1, keepdims=True))
    wsum = np.zeros(len(m))
    for j in range(m.shape[1]):
        wsum += e[:, j].astype(np.float64)
    return e / wsum.astype(np.float32)[:, None]


def calibrate(q, mu):
    """predict.py apply()，逐字照抄（mu 係 float32，所以全程 float32）。"""
    import numpy as np
    v = np.exp(q[0] + q[1] * np.log(np.clip(mu, .02, None)))
    return v, np.exp(np.clip(q[2] + q[3] * np.log(v), -3, 7))


def nb(mu, k, top):
    """scipy nbinom.pmf(x, k, k/(k+mu))（p 同原本一樣喺 float32 計），尾格吸餘數，clip 1e-12。log 空間逐格遞推。"""
    import numpy as np
    p = (k / (k + mu)).astype(np.float64)
    n = np.asarray(k, np.float64)
    x = np.arange(1, top + 1, dtype=np.float64)
    with np.errstate(divide="ignore"):
        step = np.log(n[:, None] + x[None, :] - 1) - np.log(x)[None, :] + np.log1p(-p)[:, None]
        logpmf = np.concatenate([np.zeros((len(n), 1)), np.cumsum(step, axis=1)], axis=1) + (n * np.log(p))[:, None]
    out = np.exp(logpmf)
    out[:, -1] += 1 - out.sum(1)
    return np.clip(out, 1e-12, 1)


class Model:
    def __init__(self, path: Path, sha: str):
        import numpy as np
        with np.load(path, allow_pickle=False) as z:
            meta = json.loads(str(z["meta"]))
            self.minutes = Forest(z, "minutes")
            self.two = {s: Forest(z, f"{s}_two") for s in STATS}
            self.direct = {s: Forest(z, f"{s}_direct") for s in STATS}
        self.columns, self.mids, self.ymax = list(meta["columns"]), [float(c) for c in meta["mids"]], dict(meta["ymax"])
        self.q = {s: [float(v) for v in meta["cal"][s]["q"]] for s in STATS}
        self.q3 = {s: [float(v) for v in meta["cal"][s]["q3"]] for s in STATS}
        self.model_id = f"{meta.get('exp', 'EXP-20261224-47')}:{sha[:12]}"

    def distributions(self, rows: list[dict]) -> list[dict]:
        """每行特徵 → {stat: pmf（float64，長度 ymax+1）}。缺欄／壞數拋 ValueError（由 game_probabilities 接）。"""
        import numpy as np
        X64 = np.array([[model_value(c, r[c]) for c in self.columns] for r in rows], dtype=np.float64).reshape(len(rows), len(self.columns))
        X = X64.astype(np.float32)
        col = {c: i for i, c in enumerate(self.columns)}
        R = len(rows)
        pm = softmax(self.minutes.margin(X))
        zs = X64[:, col["z_minutes_s"]]
        XA = np.concatenate([np.column_stack([X, np.full(R, np.float32(c), np.float32)]) for c in self.mids])
        out = [{} for _ in rows]
        for s in STATS:
            smu = np.clip(X64[:, col[f"z_rate_s_{s.lower()}"]], .05, None)
            start = np.log(smu / zs)
            base = np.concatenate([start + np.log(c) for c in self.mids])
            mu = np.exp(self.two[s].margin(XA, base)[:, 0])
            two = 0
            for j in range(len(self.mids)):
                two = two + pm[:, j:j + 1] * nb(*calibrate(self.q[s], mu[j * R:(j + 1) * R]), self.ymax[s])
            direct = nb(*calibrate(self.q3[s], np.exp(self.direct[s].margin(X, np.log(smu))[:, 0])), self.ymax[s])
            dist = (two + direct) / 2
            for i in range(R):
                out[i][s] = dist[i]
        return out


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@lru_cache(maxsize=4)
def _verified(path: str, identity: tuple, sha: str) -> Model:
    if _sha256(Path(path)) != sha:
        raise ModelUnavailable("sha_mismatch")
    return Model(Path(path), sha)


def load_model() -> Model:
    entry = manifest().get("trees") or {}
    if not entry.get("sha256") or not entry.get("file"):
        raise ModelUnavailable("manifest_unset")
    path = data_dir() / entry["file"]
    try:
        st = path.stat()
    except OSError:
        raise ModelUnavailable("file_missing") from None
    return _verified(str(path), (st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns), entry["sha256"])


def available_model():
    """The same verified model identity or fallback reason for inference and cache reuse."""
    try:
        return load_model(), None
    except ModelUnavailable as exc:
        return None, f"model_unavailable:{exc}"
    except Exception as exc:
        return None, f"model_unavailable:{type(exc).__name__}"


def absence_columns() -> list[str]:
    from nba_new_base_features import L_COLS
    return list(L_COLS)


def load_absence_model() -> Model:
    """第二個模型：獨立 manifest、獨立資料夾；sha、EXP、25 欄任何一樣唔啱 = 讀唔到。"""
    try:
        entry = absence_manifest().get("trees") or {}
    except (OSError, ValueError, AttributeError):
        raise ModelUnavailable("manifest_unreadable") from None
    if not entry.get("sha256") or not entry.get("file"):
        raise ModelUnavailable("manifest_unset")
    path = absence_data_dir() / entry["file"]
    try:
        st = path.stat()
    except OSError:
        raise ModelUnavailable("file_missing") from None
    model = _verified(str(path), (st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns), entry["sha256"])
    if not model.model_id.startswith(ABSENCE_EXP + ":") or not set(absence_columns()) <= set(model.columns):
        raise ModelUnavailable("columns")
    return model


def available_absence_model():
    try:
        return load_absence_model(), None
    except ModelUnavailable as exc:
        return None, f"model_unavailable:{exc}"
    except Exception as exc:
        return None, f"model_unavailable:{type(exc).__name__}"


def tail(pmf, line) -> float | None:
    """P(X ≥ line)；line 要係 1..ymax 嘅整數（milestone）。"""
    try:
        line = float(line)
    except (TypeError, ValueError):
        return None
    if not line.is_integer() or line < 1 or line > len(pmf) - 1:
        return None
    return min(max(float(pmf[int(line):].sum()), 0.0), 1.0)


def valid_team_maps(mapping):
    return isinstance(mapping, dict) and all(isinstance(players, dict) for players in mapping.values())


def game_probabilities(package, *, required=None) -> tuple[dict, dict, str | None, str | None]:
    """一場計一次：({player_id: {stat: pmf}}, {player_id: 原因}, 其他人嘅原因, model_id)。永唔拋錯。"""
    return _probabilities(package, required, available_model, None)


def absence_bound(package, extra) -> bool:
    """覆核甲 1：L 塊一定要係用而家 package 嗰份傷停名單計。每隊記低嘅名單時間（extra["bound"]）要同
    meta.availability.team_captured_at 逐隊一樣；任何時段更新名單（refresh_availability 一定換時間）之後舊 L 塊即失效，
    就算名單內容冇變都要重計。名單未驗證／讀唔到 = 唔綁定。"""
    try:
        from nba_availability import aware_time
        meta = ((package.get("meta") or {}).get("availability") or {})
        current = meta.get("team_captured_at") if meta.get("status") == "verified" else None
        bound = extra.get("bound") if isinstance(extra, dict) else None
        if not isinstance(current, dict) or not current or not isinstance(bound, dict) or set(bound) != set(current):
            return False
        return all(aware_time(bound[t]) is not None and aware_time(bound[t]) == aware_time(current[t]) for t in current)
    except (AttributeError, TypeError):
        return False


def _absence_block_reason(package, block, extra):
    """L 臂封存塊自己嘅檢查（未讀模型）：狀態、合約、名單係咪而家嗰份、兩隊名單、時點。回 None = 可以計。"""
    if not isinstance(extra, dict):
        return "no_package_features"
    if extra.get("status") != "available":
        return str(extra.get("status"))
    if extra.get("contract") != ABSENCE_CONTRACT or extra.get("exp") != ABSENCE_EXP:
        return "contract_mismatch"
    if not absence_bound(package, extra):
        return "list_superseded"
    lists, feats = extra.get("lists"), extra.get("features")
    if (not isinstance(lists, dict) or not valid_team_maps(feats) or not valid_team_maps(extra.get("missing", {}))
            or not isinstance(block.get("features"), dict)):
        return "invalid_features"
    from nba_availability import MAX_AGE_SECONDS, aware_time
    computed = aware_time(extra.get("computed_at"))
    tip = aware_time((package.get("meta") or {}).get("date"))
    if computed is None:
        return "list_unreadable:computed_at"
    if tip is not None and computed >= tip:
        return "computed_after_tip"
    for team in block["features"] | block.get("missing", {}):
        entry = lists.get(team)
        if not isinstance(entry, dict) or team not in feats:
            return f"list_missing:{team}"
        at = aware_time(entry.get("captured_at"))
        if at is None:
            return f"list_unreadable:{team}"
        if at > computed:                                   # 只准用計特徵嗰刻之前嘅名單
            return f"list_after_capture:{team}"
        if (computed - at).total_seconds() > MAX_AGE_SECONDS:
            return f"list_stale:{team}"
        if tip is not None and at >= tip:
            return f"list_after_tip:{team}"
    return None


def absence_probabilities(package, *, required=None) -> tuple[dict, dict, str | None, str | None]:
    """EXP-20261231-01 第二模型：同 game_probabilities 一樣嘅輸出；所有原因前綴 "absence:"。永唔拋錯。"""
    try:
        block = package.get("new_base") if isinstance(package, dict) else None
        if not isinstance(block, dict) or block.get("status") != "available":
            return {}, {}, "absence:base_unavailable", None
        extra = block.get("absence")
        why = _absence_block_reason(package, block, extra)
        if why:
            return {}, {}, f"absence:{why}", None
        dists, reasons, reason, model_id = _probabilities(package, required, available_absence_model, extra)
        return dists, {pid: f"absence:{r}" for pid, r in reasons.items()}, None if reason is None else f"absence:{reason}", model_id
    except Exception as exc:
        return {}, {}, f"absence:error:{type(exc).__name__}", None


def _probabilities(package, required, loader, extra):
    block = package.get("new_base") if isinstance(package, dict) else None
    if not isinstance(block, dict):
        return {}, {}, "no_package_features", None               # 舊 package（試上線前封存）
    if block.get("status") != "available":
        return {}, {}, f"package:{block.get('status')}", None
    if not all(valid_team_maps(block.get(key, {})) for key in ("missing", "features")):
        return {}, {}, "invalid_features", None
    reasons = {}
    for team, group in block.get("missing", {}).items():
        for pid, why in group.items():
            pid = str(pid)
            if required is not None and pid not in required:
                continue
            if pid in reasons or (required is not None and required[pid] != team):
                return {}, {}, "conflicting_player_features", None
            reasons[pid] = str(why)
    if reasons and (not POPULATION_REASONS.issuperset(reasons.values()) or not any(block.get("features", {}).values())
                    or (required is not None and required.keys() <= reasons.keys())):
        return {}, reasons, "game_missing_features", None
    if extra is not None:
        extra_errors = {pid: str(why) for team, group in extra.get("missing", {}).items() for pid, why in group.items()
                        if (required is None or pid in required) and
                        block.get("missing", {}).get(team, {}).get(pid, object()) != why}
        if extra_errors:
            return {}, extra_errors, "game_missing_features", None
        for team, group in extra["features"].items():
            if any((required is None or pid in required) and pid not in block.get("features", {}).get(team, {})
                   for pid in group):
                return {}, {}, "conflicting_player_features", None
    model, failure = loader()
    if failure:
        return {}, reasons, failure, None
    rows, ids = [], []
    seen = set(reasons)
    for team, players in (block.get("features") or {}).items():
        for pid, f in players.items():
            pid = str(pid)
            if required is not None and pid not in required:
                continue
            if pid in seen or (required is not None and required[pid] != team):
                return {}, {}, "conflicting_player_features", None
            seen.add(pid)
            if extra is not None:                         # 第二模型：同一個人嘅 102 欄＋L 25 欄
                more = (extra["features"].get(team) or {}).get(pid)
                if not isinstance(more, dict) or not isinstance(f, dict):
                    reasons[pid] = "missing_feature:absence_player"
                    continue
                f = {**f, **more}
            try:
                for c in model.columns:
                    model_value(c, f[c])
            except (KeyError, TypeError, ValueError) as exc:
                reasons[str(pid)] = f"missing_feature:{exc}"
                continue
            rows.append(f)
            ids.append(str(pid))
    if required is not None:
        reasons.update({pid: "not_in_package" for pid in required.keys() - seen})
    if not POPULATION_REASONS.issuperset(reasons.values()):
        return {}, reasons, "game_missing_features", model.model_id
    try:
        import numpy as np
        dists = model.distributions(rows) if rows else []
        if len(dists) != len(ids) or any(
            set(pmf) != set(STATS) or any(not np.isfinite(p).all() for p in pmf.values())
            for pmf in dists
        ):
            return {}, {}, "invalid_distributions", model.model_id
    except Exception as exc:
        return {}, {pid: f"score_error:{type(exc).__name__}" for pid in ids}, "score_error", model.model_id
    return dict(zip(ids, dists)), reasons, "not_in_package", model.model_id
