"""Forward 凍結判決共用讀寫核心（AU／HKJC／NBA／Tennis 一齊用）。

每個測試登記一份純資料 `Spec`（規則版本 ID、必要欄位同類型、最少日數／樣本、由欄位重算判決嘅函數）。
讀取只會回四態：未判（冇檔）／有效／殘缺／版本唔同。
只有「有效」先可以顯示 PASS、發判決通知或者建議退回；有效 = 欄位齊、類型啱、樣本夠、
判決由檔內數字重算吻合。核心永遠唔改檔、唔重判、唔拋錯 —— 一個測試壞咗只係嗰行顯示殘缺。
舊凍結檔（冇 `frozen_spec` 印）缺欄就係「舊格式，未能重驗」：唔當 PASS、唔改檔、唔重新判。
"""
from __future__ import annotations

import json
import math
import os
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable

UNJUDGED, VALID, BROKEN, OTHER_VERSION = "未判", "有效", "殘缺", "版本唔同"
LEGACY = "舊格式，未能重驗"
STAMP = "frozen_spec"


@dataclass(frozen=True)
class Spec:
    version: str                              # 判決規則版本 ID；新凍結檔會蓋呢個印
    fields: tuple[tuple[str, str], ...]       # (欄位, 類型)；欄位可以寫 a.b；類型見 _TYPES
    recompute: Callable[[dict], object]       # 由檔內數字重算判決；樣本唔啱可以 raise ValueError
    verdict: str = "verdict"                  # 重算結果要等於呢欄；"" = 只報、冇判決
    minimum: tuple[tuple[str, int], ...] = () # (欄位, 最少值)：日數／樣本
    model_field: str = ""                     # 分版本測試：檔內模型 ID 欄
    insufficient: "Spec | None" = None        # 評估器正式凍結 verdict == "insufficient"（樣本不足）時改用嘅 spec
    previous: "Spec | None" = None            # 舊凍結檔用當時嘅規則驗，唔重判


@dataclass(frozen=True)
class Reading:
    state: str
    result: dict | None = None
    reason: str = ""
    raced: bool = False   # write()：另一個 run 先寫咗，回傳嘅係人哋嗰份

    @property
    def valid(self) -> bool:
        return self.state == VALID

    def note(self) -> str:
        """總板／通知用一句；有效或者未判就冇嘢講。"""
        if self.state in (VALID, UNJUDGED):
            return ""
        if self.reason == LEGACY:
            return f"凍結判決：{LEGACY}，唔顯示判決"
        return f"凍結判決{self.state}：{self.reason}，唔顯示判決"


def _num(v) -> bool:
    return type(v) in (int, float) and math.isfinite(v)


_TYPES = {
    "int": lambda v: type(v) is int,
    "num": _num,
    "bool": lambda v: type(v) is bool,
    "str": lambda v: isinstance(v, str) and bool(v),
    "dict": lambda v: isinstance(v, dict),
    "list": lambda v: isinstance(v, list),
    "ci": lambda v: isinstance(v, list) and len(v) == 2 and all(map(_num, v)) and v[0] <= v[1],
}
_MISSING = object()


def get(result, path: str):
    for part in path.split("."):
        if not isinstance(result, dict) or part not in result:
            return _MISSING
        result = result[part]
    return result


def need(ok, why: str) -> None:
    """spec 重算入面用：條件唔成立就當殘缺。"""
    if not ok:
        raise ValueError(why)


def check(result, spec: Spec, model: str | None = None) -> Reading:
    """驗一份已經讀入嘅判決（檔案或者 state 入面嘅 dict 都得）。"""
    if not isinstance(result, dict):
        return Reading(BROKEN, None, "唔係判決物件")
    if spec.insufficient is not None and result.get(spec.verdict) == "insufficient":
        spec = spec.insufficient   # 正式嘅「樣本不足」：驗佢真係樣本不足，唔當壞檔，亦唔當 PASS／FAIL
    stamp = result.get(STAMP)
    if spec.previous and stamp in (None, spec.previous.version):
        spec = spec.previous
    if stamp is not None and stamp != spec.version:
        return Reading(OTHER_VERSION, result, f"規則 {stamp}，現役 {spec.version}")
    if spec.model_field and model is not None and result.get(spec.model_field) != model:
        return Reading(OTHER_VERSION, result, f"模型 {result.get(spec.model_field)}，現役 {model}")
    missing = [f for f, _ in spec.fields if get(result, f) is _MISSING]
    if missing:
        return Reading(BROKEN, result, LEGACY if stamp is None else "缺欄 " + "、".join(missing))
    bad = [f for f, kind in spec.fields if not _TYPES[kind](get(result, f))]
    if bad:
        return Reading(BROKEN, result, "欄位類型唔啱 " + "、".join(bad))
    short = [f"{f} {get(result, f)}／{n}" for f, n in spec.minimum
             if not (_num(get(result, f)) and get(result, f) >= n)]
    if short:
        return Reading(BROKEN, result, "樣本唔夠 " + "、".join(short))
    try:
        again = spec.recompute(result)
    except Exception as exc:  # noqa: BLE001 — 重算失敗只會令呢個測試殘缺
        return Reading(BROKEN, result, f"重算唔到：{exc}" if isinstance(exc, ValueError) else f"重算唔到：{type(exc).__name__}")
    if spec.verdict and (type(again) is not type(result.get(spec.verdict)) or again != result.get(spec.verdict)):
        return Reading(BROKEN, result, f"判決 {result.get(spec.verdict)!r} 同檔內數字重算 {again!r} 唔吻合")
    return Reading(VALID, result)


def read(path, spec: Spec, model: str | None = None) -> Reading:
    """讀凍結檔；冇檔 = 未判。讀唔到 = 殘缺（唔會拋錯）。"""
    path = Path(path)
    try:
        if not path.exists() and not path.is_symlink():
            return Reading(UNJUDGED)
        if path.is_symlink() or not path.is_file():
            return Reading(BROKEN, None, "唔係普通檔案")
        result = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return Reading(BROKEN, None, f"讀唔到 {type(exc).__name__}")
    return check(result, spec, model)


def write(path, spec: Spec, result: dict, model: str | None = None) -> Reading:
    """第一次凍結：先驗後寫，唔覆寫（已經有檔就讀返嗰份；輸咗同步競賽唔會蓋人）。"""
    path = Path(path)
    stamped = {**result, STAMP: spec.version}
    reading = check(stamped, spec, model)
    if not reading.valid:
        return reading
    tmp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".frozen-", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(stamped, fh, ensure_ascii=False, indent=1, allow_nan=False)
            fh.flush()
            os.fsync(fh.fileno())
        os.link(tmp, path)            # 已經有檔就 FileExistsError：一定唔覆寫
    except FileExistsError:
        return replace(read(path, spec, model), raced=True)
    except (OSError, TypeError, ValueError) as exc:
        return Reading(BROKEN, None, f"寫唔到 {type(exc).__name__}")
    finally:
        if tmp and os.path.exists(tmp):
            os.unlink(tmp)
    return read(path, spec, model)
