"""落注嗰刻嘅注單封存（K221／AU-1，縮細版）。

最少要保證嘅三樣，多過呢三樣嘅機制一律唔做：
1. 落注嗰刻嘅注單只封存一次：同一個路徑第二次封存 = 拋 `AlreadySealed`，原檔唔郁。
2. 封存之後唔准改：檔案設成唯讀；內容連雜湊一齊寫，讀嗰陣對唔上 = 拋 `SealBroken`。
3. 讀唔到要出聲：冇檔、權限、壞 JSON、截斷、雜湊唔啱，一律拋錯，唔回空、唔估。

刻意唔做（前十輪漏洞全部喺呢度）：逐次觀察歷史、截點重播、別名身份推斷、
改時版本、新舊並排對數。注單入面放乜由落注嗰邊決定，呢度唔解讀內容。

⚠️ 今張未接任何正式讀者：已發佈推介、舊盈虧、結算同 ROI 全部冇郁。
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import tempfile
from pathlib import Path


class AlreadySealed(FileExistsError):
    """呢張注單已經封存過。"""


class SealBroken(ValueError):
    """封存檔讀到但內容壞咗或者俾人改過。"""


def _encode(value):
    # 保留馬號整數鍵；同時轉義同前綴開頭嘅文字鍵，避免兩種鍵撞埋。
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if type(key) is int:
                key = "\0i" + str(key)
            elif isinstance(key, str):
                if key.startswith("\0"):
                    key = "\0s" + key
            else:
                raise ValueError("注單物件鍵只接受文字或整數")
            result[key] = _encode(item)
        return result
    if isinstance(value, list):
        return [_encode(item) for item in value]
    if value is None or type(value) in (str, int, float, bool):
        return value
    raise ValueError("注單含有無法原樣保存嘅資料")


def _decode(value):
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if key.startswith("\0i"):
                try:
                    number = int(key[2:])
                    if str(number) != key[2:]:
                        raise ValueError
                    key = number
                except ValueError as exc:
                    raise SealBroken("注單馬號編碼錯誤") from exc
            elif key.startswith("\0s\0"):
                key = key[2:]
            elif key.startswith("\0"):
                raise SealBroken("注單文字鍵編碼錯誤")
            result[key] = _decode(item)
        return result
    if isinstance(value, list):
        return [_decode(item) for item in value]
    return value


def _canonical(slip: dict) -> bytes:
    # 固定次序、唔准 NaN／無限值：同一張注單永遠得出同一串 bytes
    return json.dumps(slip, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def seal(path: Path, slip: dict) -> str:
    """封存一張注單，回傳雜湊。已經有檔 = `AlreadySealed`；寫入中途失敗唔會留低半個檔。"""
    if not isinstance(slip, dict) or not slip:
        raise ValueError("注單要係非空物件")
    encoded = _encode(slip)
    digest = hashlib.sha256(_canonical(encoded)).hexdigest()
    body = json.dumps({"sha256": digest, "slip": encoded}, ensure_ascii=False, sort_keys=True,
                      indent=1, allow_nan=False).encode("utf-8")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(body)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o444)
        try:
            os.link(tmp, path)          # 原子：一係完整出現，一係撞到已有檔；兩個程序同時封都只得一個成功
        except FileExistsError as exc:
            raise AlreadySealed(f"{path} 已經封存，唔准再封") from exc
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
    return digest


def load(path: Path) -> dict:
    """讀返封存注單。任何讀唔到或者對唔上都拋錯（`OSError`／`SealBroken`），唔靜靜回空。"""
    raw = Path(path).read_bytes()       # 冇檔、權限、係目錄：照原樣拋 OSError
    try:
        doc = json.loads(raw)
    except (ValueError, UnicodeDecodeError) as exc:
        raise SealBroken(f"{path} 唔係完整 JSON：{exc}") from exc
    if not isinstance(doc, dict) or set(doc) != {"sha256", "slip"} or not isinstance(doc["slip"], dict):
        raise SealBroken(f"{path} 格式唔係封存注單")
    try:
        digest = hashlib.sha256(_canonical(doc["slip"])).hexdigest()
    except ValueError as exc:
        raise SealBroken(f"{path} 注單有非法數值") from exc
    if digest != doc["sha256"]:
        raise SealBroken(f"{path} 內容同封存雜湊唔吻合（封存後俾人改過）")
    return _decode(doc["slip"])
