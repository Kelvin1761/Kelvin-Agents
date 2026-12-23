"""失敗嘅排程 run 留低自己嗰份輸出，同 manifest 放埋一齊，等自動維修睇到真因。

2026-12-23：launchd 共用嘅 stderr 檔冇時間戳，分唔到邊啲屬於邊次 run，診斷包長期寫「無可核實屬於本次 run 嘅 log」，
16 件事故冇一件修得到。寫 log 出錯永遠唔可以影響個 run 本身。
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

MAX_CHARS = 200_000
KEEP_DAYS = 14
# 每條 regex 都要線性：成功嘅 run 都會行呢度，一段長 Base64 唔可以拖死 adapter。
_KEY = r'(?:token|secret|password|passwd|api[_-]?key|credential|chat[_ -]?id|(?<![a-z])pin)'
_HEADER = re.compile(r"""(?i)((?:authorization|cookie)\\?["']?\s*[=:])[^\r\n]*""")
_VALUE = r"""(?:\\"[^\r\n]*?(?:\\"|$)|"(?:\\.|[^"\\\r\n])*(?:"|$)|'(?:\\.|[^'\\\r\n])*(?:'|$)|[^\s"'&;\]}]+)"""
_SECRET = re.compile(r"""(?i)(%s\\?["']?\s{0,8}[=:]\s{0,8})%s""" % (_KEY, _VALUE), re.M)
_FLAG_KEY = r'(?:%s|key)' % _KEY
_FLAG = re.compile(r"""(?i)((?<![\w-])--?[\w-]{0,40}?%s["']?(?:\s{0,8}[,=]\s{0,8}|\s{1,8}))%s""" % (_FLAG_KEY, _VALUE), re.M)
_FLAG_VALUE = re.compile(r'(?i)^(--?[\w-]{0,40}%s=).+' % _FLAG_KEY, re.S)
_FLAG_ONLY = re.compile(r'(?i)^--?[\w-]{0,40}%s$' % _FLAG_KEY)
_AUTH = re.compile(r'(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{6,}')
_URL = re.compile(r'(?i)(://)[^/\s:@]{1,200}:[^/\s@]{1,200}@')
_BOT = re.compile(r'(?<!\d)\d{6,}:[A-Za-z0-9_-]{25,}')
_KEY_ONLY = re.compile(r'(?i)^[\w-]{0,60}(?:%s|authorization|cookie)$' % _KEY)
HIDDEN = '[redacted]'


def redact(text: str) -> str:
    text = _BOT.sub(HIDDEN, text)
    text = _HEADER.sub(r'\1 ' + HIDDEN, text)
    text = _FLAG.sub(r'\1' + HIDDEN, text)
    text = _SECRET.sub(r'\1' + HIDDEN, text)
    text = _AUTH.sub(r'\1 ' + HIDDEN, text)
    text = _URL.sub(r'\1' + HIDDEN + '@', text)
    for key, value in os.environ.items():
        if len(value) >= 6 and re.search(r'TOKEN|SECRET|PASSWORD|API_?KEY|CHAT|TELEGRAM_EXTRA', key, re.I):
            for part in re.split(r'[,;]', value):
                if len(part.strip()) >= 6:
                    text = text.replace(part.strip(), HIDDEN)
    return text


def redact_all(value):
    """成個 dict／list 逐個字串遮；鍵名本身係密鑰就成個值（包括 list／dict）遮走。"""
    if isinstance(value, dict):
        return {key: HIDDEN if item and not isinstance(item, bool) and _KEY_ONLY.match(str(key)) else redact_all(item)
                for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        # argv：`--password` 之後嗰格、或者 `--password=…` 等號後成格係密鑰
        return [HIDDEN if n and isinstance(value[n - 1], str) and _FLAG_ONLY.match(value[n - 1]) else redact_all(item)
                for n, item in enumerate(value)]
    if not isinstance(value, str):
        return value
    flag = _FLAG_VALUE.match(value)
    return flag[1] + HIDDEN if flag else redact(value)


def redact_log(text: str) -> str:
    """原始輸出：成行係 JSON 就跟結構遮，其他用樣式遮。"""
    lines = []
    for line in text.split('\n'):
        if line.lstrip()[:1] in ('{', '['):
            try:
                line = json.dumps(redact_all(json.loads(line)), ensure_ascii=False)
            except (ValueError, RecursionError):
                pass
        lines.append(line)
    return redact('\n'.join(lines))


def clip(value, size: int) -> str:
    """先遮後剪：剪咗先遮會切走鍵名，淨低個值。"""
    try:
        text = _text(value)
        if len(text) > 4 * size:      # 第一行係殘句，認唔到結構，唔要
            text = '（前面已截）\n' + text[-4 * size:].partition('\n')[2]
        return redact_log(text)[-size:]
    except Exception:  # noqa: BLE001 — 遮唔到就唔寫，亦唔可以令 run 失敗
        return '(遮密失敗，內容冇保存)'


def _text(value) -> str:
    return value.decode('utf-8', 'replace') if isinstance(value, bytes) else (value or '')


def log_path(manifest: Path) -> Path:
    return Path(manifest).with_suffix('.log')


def save(manifest: Path, stdout, stderr) -> str | None:
    """寫低兩條輸出嘅尾段；失敗就算，回 None。"""
    try:
        path = log_path(manifest)
        body = ''.join(f'===== {name} =====\n{clip(value, MAX_CHARS)}\n'
                       for name, value in (('stdout', stdout), ('stderr', stderr)))
        with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w', encoding='utf-8') as handle:
            handle.write(body)
        _prune(path)
        return str(path)
    except Exception:  # noqa: BLE001 — 記 log 失敗唔可以令 run 失敗
        return None


def _prune(path: Path) -> None:
    """清走同一個旺財 14 日前嘅 run log（路徑：runs/<旺財>/<日>/<mode>/<時段>/attempt-N.log）。"""
    domain = path.parents[3]
    if domain.parent.name != 'runs':
        return
    cutoff = time.time() - KEEP_DAYS * 86400
    for old in domain.glob('*/*/*/attempt-*.log'):
        if old.stat().st_mtime < cutoff:
            old.unlink(missing_ok=True)


def tail(manifest: str | Path, lines: int = 200) -> str | None:
    """本次 run 嘅 log 尾；冇就 None。"""
    try:
        text = log_path(Path(manifest)).read_text(encoding='utf-8', errors='replace')
    except (OSError, ValueError):
        return None
    out, err = text.partition('===== stderr =====')[::2]
    half = lines // 2
    return '\n'.join(out.splitlines()[-half:] + ['===== stderr ====='] + err.splitlines()[-half:])
