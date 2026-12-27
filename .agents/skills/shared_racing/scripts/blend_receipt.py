"""澳洲混合排名收據（D11 試上線；K187 收據式設計）。

規則：
1. 引擎檔（Race_N_Logic.json、_Auto_Analysis.md、_Auto_Scoring.csv、Meeting_Auto_Scoring.csv）永遠純引擎。
2. 每場最多一份 `Race_N_Blend_Receipt.json`，tmp → fsync → os.replace 寫入；只有「完整有效」同「唔存在」兩種狀態。
3. 版本依據只得一個：`engine_digest`（純 Logic 排名輸入嘅內容雜湊）。唔用 mtime、唔用 applied、唔用記憶體清單。
4. 正式排名只由 `official()` 計；收據缺失、過期或者壞咗 → None（照純引擎）並附原因。

    u     = a·ability/10 + b·logit(p_win)
    delta = 10·u/engine_weight − ability，再減全場均值（場內零和）

凍結權重喺 `au_daily_auto/resources/au_tabicl_frozen.json`（EXP-20261222-43；證據 EXP-20261224-61）。
除咗 `write_atomic`／`withdraw`，全部係純函數，唔寫檔。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILLS = HERE.parents[1]
AU_SCRIPTS = SKILLS / "au_racing" / "au_wong_choi_auto" / "scripts"
FROZEN_PATH = SKILLS / "au_racing" / "au_daily_auto" / "resources" / "au_tabicl_frozen.json"

SCHEMA = 1
PREDICTION_FILE = "Model_Blend.json"          # 雲端預測（au_model_blend_live.py 寫）；收據自己唔靠佢
RECEIPT_GLOB = "Race_*_Blend_Receipt.json"
LIVE_ENV = "WC_AU_MODEL_BLEND_LIVE"           # 排程總開關，預設關；關咗只係唔再寫新收據
CLIP = 1e-4
RAW_TOLERANCE = 3e-4      # 預測時引擎分 vs 而家 Logic（同舊 model_blend 一樣）
DELTA_TOLERANCE = 1e-4    # 重算 delta、overlay 核對 row 分數
SUM_TOLERANCE = 1e-3      # 四位小數 delta 加總嘅捨入誤差
CHIP = "試上線・forward 監察中"
TOOLTIP = "名次、分數、評級用咗新模型混合排名（試上線・forward 監察中）；報告內文係原有模型分析。"
SCORE_KEYS = ("ability_score", "final_rank_score", "rank_score", "composite_score")
NUMBER_KEYS = ("horse_no", "horse_number", "number", "n")
_HEX64 = re.compile(r"[0-9a-f]{64}")


def receipt_name(race) -> str:
    return f"Race_{int(race)}_Blend_Receipt.json"


def enabled() -> bool:
    return os.environ.get(LIVE_ENV) == "1"


# ---------------------------------------------------------------- 共用細件

def _canonical(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
                      default=str).encode("utf-8")


def seal(document: dict) -> str:
    """成份文件（除咗 seal 本身）嘅 sha256。"""
    return hashlib.sha256(_canonical({k: v for k, v in document.items() if k != "seal"})).hexdigest()


def frozen_sha256() -> str:
    return hashlib.sha256(FROZEN_PATH.read_bytes()).hexdigest()


def allowed_frozen() -> frozenset[str]:
    """允許清單：而家嗰份凍結權重。改咗權重檔，舊收據即刻唔再生效。"""
    return frozenset({frozen_sha256()})


def frozen() -> dict:
    """只讀凍結權重，唔重新擬合。"""
    data = json.loads(FROZEN_PATH.read_text(encoding="utf-8"))
    (a, b), weight = data["blend_weights"], data["engine_weight"]
    if data.get("frozen") is not True or not all(math.isfinite(x) for x in (a, b, weight)) or weight <= 0:
        raise ValueError("新模型凍結權重無效")
    return {"a": float(a), "b": float(b), "engine_weight": float(weight), "frozen_sha256": frozen_sha256()}


def validate_source(document: dict) -> None:
    """雲端預測檔要寫明輸入指紋，同埋封印啱。"""
    digest_ = document.get("input_sha256")
    if not isinstance(digest_, str) or not _HEX64.fullmatch(digest_):
        raise ValueError("新模型預測缺少有效輸入指紋")
    if document.get("seal") != seal(document):
        raise ValueError("新模型預測檔內容唔完整")


def fingerprint(horse: dict) -> list[str]:
    """攞預測時同寫收據時一定要一樣；任何一項唔同 = 預測過期。"""
    values = [str("" if (v := horse.get(k)) is None else v).strip() for k in ("horse_name", "jockey", "trainer", "barrier", "weight")]
    if not all(values[:1] + values[2:]):      # 前一晚騎師未定好常見，引擎照出中性分；落實之後指紋同 digest 都會變，舊收據即時失效
        raise ValueError("排位資料未齊")
    return values


def deltas(ability: dict, prob: dict, params: dict) -> dict:
    """{馬號: 引擎分}、{馬號: p_win} → {馬號: 場內零和加減分}（未捨入）。"""
    out = {}
    for k, score in ability.items():
        p = float(prob[k])
        if not (math.isfinite(p) and 0.0 <= p <= 1.0 and math.isfinite(score)):
            raise ValueError("新模型機率或者引擎分無效")
        p = min(max(p, CLIP), 1.0 - CLIP)
        u = params["a"] * score / 10.0 + params["b"] * math.log(p / (1.0 - p))
        out[k] = 10.0 * u / params["engine_weight"] - score
    if not out:
        raise ValueError("冇馬")
    mean = sum(out.values()) / len(out)
    return {k: v - mean for k, v in out.items()}


def _utc(text) -> dt.datetime:
    value = dt.datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("時間冇時區")
    return value


def _key(n) -> tuple:
    try:
        return (0, int(n), "")
    except (TypeError, ValueError):
        return (1, 0, str(n))


def _ab(auto: dict):
    value = (auto or {}).get("ability_score")
    if value is None or isinstance(value, bool):
        return None
    value = float(value)
    if not math.isfinite(value):
        raise ValueError("引擎分唔係有效數字")
    return round(value, 4)


def runners(logic: dict) -> dict:
    """{馬號: horse}：未退出、有引擎分嘅馬（同舊 model_blend.plan 一樣）。"""
    return {str(k): h for k, h in (logic.get("horses") or {}).items()
            if isinstance(h, dict) and not h.get("scratched") and _ab(h.get("python_auto")) is not None}


def digest(logic: dict) -> str:
    """純 Logic 入面排名輸入嘅內容雜湊。刻意唔包 going_refresh 等審計欄位。"""
    rows = []
    for n, h in sorted((logic.get("horses") or {}).items(), key=lambda kv: _key(kv[0])):
        if not isinstance(h, dict):
            continue
        rows.append([str(n), h.get("horse_name"), h.get("jockey"), h.get("trainer"), h.get("barrier"),
                     h.get("weight"), bool(h.get("scratched")), _ab(h.get("python_auto"))])
    return hashlib.sha256(_canonical(rows)).hexdigest()


def compute_grade(score: float) -> str:
    if str(AU_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(AU_SCRIPTS))
    from au_racing_engine.scoring import compute_grade as grade
    return grade(score)


def _pure_check(logic: dict) -> None:
    for h in (logic.get("horses") or {}).values():
        auto = (h or {}).get("python_auto") if isinstance(h, dict) else None
        if isinstance(auto, dict) and any(str(k).startswith("model_blend") for k in auto):
            raise ValueError("引擎檔有混合欄位（唔應該出現）")
    if "python_auto_model_blend" in logic:
        raise ValueError("引擎檔有混合欄位（唔應該出現）")


# ---------------------------------------------------------------- 建收據（純函數）

def build(logic: dict, prediction_doc: dict, race, now: dt.datetime, *, meeting: str | None = None) -> dict:
    """純 Logic ＋ 雲端預測 → 收據。核對規則同舊 `model_blend._load`：名單、指紋、引擎分容差 3e-4、
    預測時間早過寫收據時間、寫收據時間早過開跑。任何一項唔過 → ValueError。"""
    race = str(int(race))
    _pure_check(logic)
    if str((logic.get("race_analysis") or {}).get("race_number") or race) != race:
        raise ValueError("Logic 場次唔對")
    if prediction_doc.get("schema") != 1:
        raise ValueError("新模型預測 schema 唔啱")
    meeting = meeting or str(prediction_doc.get("meeting") or "")
    if not meeting or prediction_doc.get("meeting") != meeting or prediction_doc.get("date") != meeting[:10]:
        raise ValueError("新模型預測唔係今個場次")
    validate_source(prediction_doc)
    model = prediction_doc.get("model") or {}
    # 凍結檔入面 model／training_sha256 係 object，script_sha256 係字串：只要求有值
    if not isinstance(model, dict) or any(model.get(k) in (None, "", {}, []) for k in ("model", "script_sha256", "training_sha256")):
        raise ValueError("新模型預測冇寫明模型版本")
    entry = (prediction_doc.get("races") or {}).get(race)
    if not entry:
        raise ValueError("新模型冇今場預測")
    if now.tzinfo is None:
        raise ValueError("now 冇時區")
    if not _utc(prediction_doc["generated_at"]) <= now < _utc(entry["start_utc"]):
        raise ValueError("新模型預測或者今次寫收據唔係賽前")
    field_ = runners(logic)
    if len(field_) < 2:
        raise ValueError("出賽馬少過兩匹")
    sealed = entry["horses"]
    if set(sealed) != set(field_):     # 退出／後備會改變場內相對特徵
        raise ValueError("出賽馬有變，新模型預測過期")
    engine = {}
    for k, horse in field_.items():
        if sealed[k]["fingerprint"] != fingerprint(horse):
            raise ValueError(f"{k} 號馬排位有改動，新模型預測過期")
        engine[k] = _ab(horse["python_auto"])
        if not abs(float(sealed[k]["engine_score"]) - engine[k]) <= RAW_TOLERANCE:
            raise ValueError(f"{k} 號馬引擎分已變，新模型預測過期")
    weights = frozen()
    prob = {k: float(sealed[k]["p"]) for k in field_}
    add = deltas(engine, prob, weights)
    horses = {k: {"engine": engine[k], "p": prob[k], "delta": round(add[k], 4),
                  "score": round(engine[k] + round(add[k], 4), 4)} for k in sorted(field_, key=_key)}
    doc = {
        "schema": SCHEMA, "meeting": meeting, "race": race,
        "created_at": now.astimezone(dt.timezone.utc).isoformat(),
        "start_utc": _utc(entry["start_utc"]).astimezone(dt.timezone.utc).isoformat(),
        "engine_digest": digest(logic),
        "prediction": {"input_sha256": prediction_doc["input_sha256"], "seal": prediction_doc["seal"],
                       "generated_at": prediction_doc["generated_at"], "model": model["model"],
                       "script_sha256": model["script_sha256"], "training_sha256": model["training_sha256"]},
        "weights": weights,
        "horses": horses,
    }
    return {**doc, "seal": seal(doc)}


# ---------------------------------------------------------------- 正式排名（純函數）

@dataclass(frozen=True)
class Official:
    race: str
    meeting: str
    engine: dict          # {馬號: 純引擎分}
    score: dict           # {馬號: 混合分}
    delta: dict
    p: dict
    ranks: dict           # {馬號: 混合名次}，(−分數, 馬號)
    receipt_sha256: str
    receipt: dict = field(repr=False)

    def grade(self, n) -> str:
        return compute_grade(self.score[str(n)])


def _ranks(scores: dict) -> dict:
    return {n: i for i, n in enumerate(sorted(scores, key=lambda n: (-float(scores[n]), _key(n))), 1)}


def verify(receipt: dict, logic: dict, race, *, raw: bytes = b"", meeting: str | None = None) -> tuple[Official | None, str]:
    """逐項核對（設計 §2 第 1–7 項）。→ (Official, "") 或者 (None, 原因)。"""
    race = str(int(race))
    try:
        if not isinstance(receipt, dict) or receipt.get("schema") != SCHEMA:
            return None, "schema"
        if receipt.get("seal") != seal(receipt):                                     # 1
            return None, "seal"
        if str(receipt.get("race")) != race or (meeting and receipt.get("meeting") != meeting):   # 2
            return None, "race"
        if str((logic.get("race_analysis") or {}).get("race_number") or race) != race:
            return None, "race"
        _pure_check(logic)
        if receipt.get("engine_digest") != digest(logic):                           # 3
            return None, "stale_engine"
        field_ = runners(logic)
        horses = receipt.get("horses") or {}
        if set(horses) != set(field_) or len(field_) < 2:                            # 4
            return None, "runners"
        weights = receipt.get("weights") or {}
        if weights.get("frozen_sha256") not in allowed_frozen():                     # 6
            return None, "frozen"
        current = frozen()
        if any(float(weights.get(k)) != current[k] for k in ("a", "b", "engine_weight")):
            return None, "frozen"
        engine = {k: float(h["engine"]) for k, h in horses.items()}
        if any(engine[k] != _ab(field_[k]["python_auto"]) for k in engine):
            return None, "stale_engine"
        p = {k: float(h["p"]) for k, h in horses.items()}
        if not all(math.isfinite(v) and 0.0 <= v <= 1.0 for v in p.values()):
            return None, "p_range"
        again = deltas(engine, p, weights)                                           # 5
        delta = {k: float(h["delta"]) for k, h in horses.items()}
        score = {k: float(h["score"]) for k, h in horses.items()}
        if any(not abs(again[k] - delta[k]) <= DELTA_TOLERANCE for k in horses):
            return None, "delta"
        if not abs(sum(delta.values())) <= SUM_TOLERANCE:
            return None, "delta"
        if any(not abs(score[k] - (engine[k] + delta[k])) <= DELTA_TOLERANCE for k in horses):
            return None, "delta"
        created, start = _utc(receipt["created_at"]), _utc(receipt["start_utc"])     # 7
        if not created < start or _utc(receipt["prediction"]["generated_at"]) > created:
            return None, "late"
        pred = receipt["prediction"]
        if not all(isinstance(pred.get(k), str) and _HEX64.fullmatch(pred[k]) for k in ("input_sha256", "seal")):
            return None, "prediction"
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return None, "invalid"
    return Official(race=race, meeting=str(receipt.get("meeting") or ""), engine=engine, score=score,
                    delta=delta, p=p, ranks=_ranks(score), receipt_sha256=hashlib.sha256(raw).hexdigest() if raw else "",
                    receipt=receipt), ""


def check(folder, race, *, meeting: str | None = None) -> tuple[Official | None, str]:
    """讀 `folder`（live 場次資料夾或者封存快照）入面嘅純 Logic 同收據。
    → (Official, "") / (None, "missing") / (None, 原因)。"""
    folder, race = Path(folder), int(race)
    path = folder / receipt_name(race)
    if path.is_symlink() or not path.exists():
        return None, "missing"
    try:
        raw = path.read_bytes()
        receipt = json.loads(raw.decode("utf-8"))
        logic = json.loads((folder / f"Race_{race}_Logic.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None, "unreadable"
    return verify(receipt, logic, race, raw=raw, meeting=meeting)


def official(folder, race, *, meeting: str | None = None) -> Official | None:
    return check(folder, race, meeting=meeting)[0]


def officials(folder) -> dict[int, Official]:
    """{場次: Official}：資料夾入面全部有效收據。冇收據 = {}（唔讀任何 Logic）。"""
    out = {}
    for path in sorted(Path(folder).glob(RECEIPT_GLOB)):
        m = re.fullmatch(r"Race_(\d+)_Blend_Receipt\.json", path.name)
        if m and (got := official(folder, int(m.group(1)))):
            out[int(m.group(1))] = got
    return out


def has_receipts(folder) -> bool:
    return any(Path(folder).glob(RECEIPT_GLOB))


# ---------------------------------------------------------------- 套用（記憶體，唔寫檔）

def _number(row: dict):
    for k in NUMBER_KEYS:
        if row.get(k) not in (None, ""):
            return str(int(float(row[k]))) if re.fullmatch(r"\d+(\.0+)?", str(row[k]).strip()) else str(row[k]).strip()
    return None


def overlay(rows, official: Official | None, keys=SCORE_KEYS) -> list[dict]:
    """逐匹核對 row 分數同 `official.engine` 相差 ≤1e-4，然後換成混合分、重算 grade 同名次。
    `official` 係 None → 原 list 照回（同一個物件）。核對唔過 → ValueError（叫嘅人回落純引擎）。
    另外加 `engine_ability_score`、`engine_rank`、`model_blend_delta`、`model_blend_p`，只喺記憶體。"""
    if official is None:
        return rows
    rows = list(rows)
    numbers = [_number(r) for r in rows]
    if any(n is None for n in numbers) or len(set(numbers)) != len(numbers):
        raise ValueError("row 馬號唔齊")
    if not set(official.score) <= set(numbers):
        raise ValueError("row 少咗收據入面嘅馬")
    primary = next((k for k in keys if all(_finite(r.get(k)) for r in rows)), None)
    if primary is None:
        raise ValueError("row 冇分數")
    pure, new = {}, {}
    for n, row in zip(numbers, rows):
        pure[n] = float(row[primary])
        if n in official.engine:
            for k in keys:
                if k in row and row[k] not in (None, "") and not abs(float(row[k]) - official.engine[n]) <= DELTA_TOLERANCE:
                    raise ValueError(f"{n} 號馬分數同收據唔一樣（{k}）")
            new[n] = official.score[n]
        else:
            new[n] = pure[n]          # 退出馬：照純引擎分（同舊引擎內混合一樣）
    engine_rank, rank = _ranks(pure), _ranks(new)
    out = []
    for n, row in zip(numbers, rows):
        got = dict(row)
        if n in official.score:
            for k in keys:
                if k in got and got[k] not in (None, ""):
                    got[k] = official.score[n]
            if "grade" in got:
                got["grade"] = compute_grade(official.score[n])
            got.update(model_blend_delta=official.delta[n], model_blend_p=official.p[n])
        for k in ("rank", "derived_rank"):
            if k in got:
                got[k] = rank[n]
        got.update(engine_ability_score=pure[n], engine_rank=engine_rank[n])
        out.append(got)
    return sorted(out, key=lambda r: rank[_number(r)])


def _finite(value) -> bool:
    try:
        return value not in (None, "") and math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def overlay_races(folder, rows_by_race: dict, platform: str = "au") -> dict:
    """`load_prediction_rows` 結果逐場套用；冇收據就原封不動回傳同一個 dict。"""
    if platform != "au" or not has_receipts(folder):
        return rows_by_race
    out = dict(rows_by_race)
    for race, rows in rows_by_race.items():
        got = official(folder, race)
        if got is None:
            continue
        try:
            out[race] = overlay(rows, got)
        except ValueError:
            continue          # 套唔到 = 照純引擎（方向安全）
    return out


def board(folder, race, official_: Official | None = None) -> dict | None:
    """全場（包退出馬，同 `ensure_verdict` 一樣）正式名次：{馬號: {"rank", "score", "grade", "name"}}。
    冇有效收據 = None。退出馬照純引擎分排。"""
    got = official_ or official(folder, race)
    if got is None:
        return None
    try:
        logic = json.loads((Path(folder) / f"Race_{int(race)}_Logic.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    scores, names, grades = {}, {}, {}
    for n, h in (logic.get("horses") or {}).items():
        auto = (h or {}).get("python_auto") if isinstance(h, dict) else None
        if not isinstance(auto, dict):
            continue
        n = str(n)
        scores[n] = got.score[n] if n in got.score else float(auto.get("ability_score") or 0)
        grades[n] = compute_grade(got.score[n]) if n in got.score else auto.get("grade", "")
        names[n] = h.get("horse_name", "")
    ranks = _ranks(scores)
    return {n: {"rank": ranks[n], "score": scores[n], "grade": grades[n], "name": names[n]} for n in scores}


def official_order(folder, race) -> list[str] | None:
    """有效收據嘅混合名次（全場馬號 list，同引擎名次一樣包退出馬）；冇 = None。"""
    got = board(folder, race)
    return None if got is None else sorted(got, key=lambda n: got[n]["rank"])


def official_picks(folder, race, depth: int | None = None) -> list[tuple[int, int, str]] | None:
    """[(名次, 馬號, 馬名), …]（同 `top_picks_snapshot` 格式）；冇有效收據 = None。"""
    got = board(folder, race)
    if got is None:
        return None
    rows = sorted(((v["rank"], int(n), v["name"]) for n, v in got.items()))
    return rows[:depth] if depth else rows


def scoring_recommendations(folder, *, limit: int = 5, race: int | None = None, legacy: bool = False) -> list[dict]:
    """AU 版 `domain_evidence.scoring_recommendations`：有效收據嘅場次改用正式名次同 grade。
    冇收據 = 原函數原樣（同一個呼叫、同一個結果）。HKJC 唔經呢度。"""
    if str(SKILLS) not in sys.path:
        sys.path.insert(0, str(SKILLS))
    from shared_wong_choi.domain_evidence import scoring_recommendations as canonical, legacy_scoring_recommendations
    def base(folder, *, limit, race):
        if not legacy:
            return canonical(folder, limit=limit, race=race)
        rows = legacy_scoring_recommendations(folder, limit=limit)
        return rows if race is None else [row for row in rows if str(row.get("race")) == str(race)]
    folder = Path(folder)
    if not has_receipts(folder):
        return base(folder, limit=limit, race=race)
    boards = {}
    for path in folder.glob(RECEIPT_GLOB):
        m = re.fullmatch(r"Race_(\d+)_Blend_Receipt\.json", path.name)
        if m and (got := board(folder, int(m.group(1)))) is not None:
            boards[str(int(m.group(1)))] = got
    if not boards:
        return base(folder, limit=limit, race=race)
    out = []
    for item in base(folder, limit=10 ** 6, race=race):
        number = str(item.get("race") or "").strip()
        number = str(int(float(number))) if re.fullmatch(r"\d+(\.0+)?", number) else number
        n = str(item.get("selection_id") or "").strip()
        got = boards.get(number, {}).get(n)
        if got is not None:
            item = {**item, "rank": got["rank"], "grade": got["grade"]}
        if item["rank"] <= limit:
            out.append(item)
    return out


# ---------------------------------------------------------------- 寫入／撤回（唯一會郁檔嘅兩個函數）

def write_atomic(folder, receipt: dict) -> Path:
    """tmp → fsync → os.replace → fsync 目錄。中途斷咗 = 冇收據（tmp 唔會被 glob 中）。"""
    folder = Path(folder)
    path = folder / receipt_name(receipt["race"])
    tmp = folder / f".{path.name}.{os.getpid()}.tmp"
    data = json.dumps(receipt, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"
    try:
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass
    try:
        fd = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass
    return path


def withdraw(folder, race) -> bool:
    """刪走收據；冇就 False。"""
    try:
        (Path(folder) / receipt_name(race)).unlink()
        return True
    except FileNotFoundError:
        return False
