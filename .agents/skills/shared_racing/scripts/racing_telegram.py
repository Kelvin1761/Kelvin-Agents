#!/usr/bin/env python3
"""Reliable, best-effort Telegram notifications for racing automation.

Analysis jobs must never be marked successful merely because notification was
attempted.  This module returns a structured result so schedulers can expose a
Telegram failure in their run log without hiding an otherwise valid analysis.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import http.client
import json
import mimetypes
import re
import ssl
import os
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from contextlib import contextmanager
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
ENV_FILE = PROJECT_ROOT / ".agents" / ".env"
USER_NOTIFY_ENV = Path.home() / ".wongchoi_notify.env"
MAX_TELEGRAM_TEXT = 4096
MAX_TELEGRAM_DOCUMENT = 50 * 1024 * 1024
SEND_ATTEMPTS = 4
RETRY_BACKOFF_SECONDS = 2.0


# ── 共用傳輸（文字同文件同一套）────────────────────────────────────────────
# 每次 POST 嘅結果分三類：
#   ok        Telegram 答 ok:true
#   not_sent  肯定冇送出（4xx、429、DNS 失敗、連線被拒、網絡介面停用、TLS 憑證驗唔到、Telegram 答 ok:false）
#   uncertain 結果不明（逾時、連線中途斷、5xx、回覆壞咗）—— 可能已經送到
# 429、DNS 同連線前失敗有限重試；結果不明預設唔重試，以免重發。
# 未開始出網之前（讀設定檔等）出錯，send_message／send_document 回 config_error，唔拋例外，
# 等 notify_once 記 unsent 下次補，而唔係當結果不明卡喺 pending。
# 只有明確 retry_on_uncertain=True 先會喺「結果不明」時再 POST（可能重複）。


class _Outcome:
    __slots__ = ("kind", "body", "error", "connect_timeout")

    def __init__(self, kind: str, body=None, error: str = "", connect_timeout: bool = False):
        self.kind, self.body, self.error, self.connect_timeout = kind, body, error, connect_timeout


class _TrackedHTTPSConnection(http.client.HTTPSConnection):
    def connect(self):
        try:
            super().connect()
        except OSError as exc:
            # 只喺 TCP／TLS 建立失敗標記；寫入或等回覆先出錯唔可以當未送出。
            exc._telegram_connect_failure = True
            raise


class _TrackedHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_TrackedHTTPSConnection, req,
                            context=self._context, **({"check_hostname": self._check_hostname} if hasattr(self, "_check_hostname") else {}))


def _open_post(request, timeout):
    return urllib.request.build_opener(_TrackedHTTPSHandler()).open(request, timeout=timeout)


def _post_once(request: urllib.request.Request, timeout: float) -> _Outcome:
    try:
        with _open_post(request, timeout=timeout) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return _Outcome("uncertain" if exc.code >= 500 else "retryable" if exc.code == 429 else "not_sent", error=f"HTTP {exc.code}")
    except (OSError, urllib.error.URLError, ValueError, http.client.HTTPException) as exc:
        reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
        before_send = getattr(reason, "_telegram_connect_failure", False)
        return _Outcome(("not_sent" if isinstance(reason, ssl.SSLCertVerificationError) else "retryable") if before_send else "uncertain", error=f"{type(exc).__name__}: {exc}",
                        connect_timeout=before_send and isinstance(reason, TimeoutError))
    if not isinstance(body, dict) or type(body.get("ok")) is not bool:
        return _Outcome("uncertain", error="invalid Telegram API response")
    if body["ok"] is False:
        return _Outcome("not_sent", body, str(body.get("description") or "unknown Telegram API error"))
    return _Outcome("ok", body)


def _post(request: urllib.request.Request, timeout: float, *, retry_on_uncertain: bool = False) -> _Outcome:
    """文字同文件共用嘅唯一 POST 入口；只有 retry_on_uncertain=True 先重試結果不明。"""
    attempts = SEND_ATTEMPTS
    outcome = _Outcome("uncertain", error="not attempted")
    uncertain = None
    for attempt in range(1, attempts + 1):
        outcome = _post_once(request, timeout)
        if outcome.kind == "uncertain":
            uncertain = outcome
        elif outcome.kind == "not_sent" and uncertain is not None:
            return uncertain
        if outcome.kind != "retryable" and not (outcome.kind == "uncertain" and retry_on_uncertain):
            return outcome
        if attempt == attempts:
            if outcome.kind == "retryable":
                return uncertain or _Outcome("not_sent", error=outcome.error)
            return outcome
        time.sleep(RETRY_BACKOFF_SECONDS * attempt)
    return outcome


def load_env(path: Path | None = None) -> None:
    """Load repo and shared scheduler credentials without overwriting env vars."""
    paths = (Path(path),) if path is not None else (ENV_FILE, USER_NOTIFY_ENV)
    for candidate in paths:
        if not candidate.exists():
            continue
        for raw_line in candidate.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            if key.startswith("export "):
                key = key[7:].strip()
            value = value.strip().strip('"').strip("'")
            if key:
                os.environ.setdefault(key, value)


def _chunks(text: str, limit: int = MAX_TELEGRAM_TEXT) -> list[str]:
    text = text.strip()
    if not text:
        return []
    chunks: list[str] = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit + 1)
        if cut < limit // 2:
            cut = limit
        chunks.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    if text:
        chunks.append(text)
    return chunks


def telegram_credentials() -> tuple[str, str]:
    """Resolve the shared bot, including AU automation's existing env names."""
    load_env()
    token = (
        os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
        or os.environ.get("WC_NOTIFY_TELEGRAM_TOKEN", "").strip()
    )
    chat_id = (
        os.environ.get("TELEGRAM_CHAT_ID", "").strip()
        or os.environ.get("WC_NOTIFY_TELEGRAM_CHAT", "").strip()
    )
    return token, chat_id


def telegram_targets(audience: str = "primary") -> list[str]:
    """Resolve recipients without widening operational alerts to extra readers."""
    _, primary = telegram_credentials()
    targets = [primary] if primary else []
    if audience == "content":
        extra = os.environ.get("WC_NOTIFY_TELEGRAM_EXTRA", "")
        for chat_id in extra.replace(";", ",").split(","):
            chat_id = chat_id.strip()
            if chat_id and chat_id not in targets:
                targets.append(chat_id)
    return targets


NOTICE_SENDER = None        # 命令列 --sender：呼叫者自報身份，唔報就用程式名


def _record_notice(message, status):
    try:
        skills = str(PROJECT_ROOT / '.agents' / 'skills')
        if skills not in sys.path:
            sys.path.insert(0, skills)
        from shared_wong_choi.notice_intake import record
        record(message, sender=NOTICE_SENDER or Path(sys.argv[0]).stem, status=status)
    except Exception:
        pass


def confirmed_sent(result):
    """True only when the transport confirms every requested part was sent."""
    if not isinstance(result, dict) or result.get("ok") is not True or result.get("status") != "sent":
        return False
    parts, total, targets = (result.get(k) for k in ("sent_parts", "total_parts", "sent_targets"))
    return (type(parts) is int and type(total) is int and type(targets) is int
            and parts > 0 and parts == total and targets > 0 and parts >= targets
            and parts % targets == 0 and not result.get("failed_targets") and not result.get("errors")
            and not result.get("error"))


# ── notify_once：所有「同一件事只通知一次」嘅共用入口 ─────────────────────────
# 每個 key 一個狀態檔（<控制根>/notify_once/<key>.json），三態：
#   unsent   肯定未送出（停用、dry_run、未設定、被拒、肯定連唔到）→ 下次照補
#   pending  結果不明（逾時、部分送達、程序中途死）→ 唔自動重發，健康檢查會列出，要人核實
#   sent     傳輸確認全部送達
# 次序：攞 key 鎖 → 讀狀態 → 寫 pending（原子）→ 發 → 寫最終狀態（原子）→ 放鎖。
# 程序喺發送中途死咗，檔案停喺 pending，下次唔會盲目重發。
NOTICE_UNSENT, NOTICE_PENDING, NOTICE_SENT = "unsent", "pending", "sent"
# 傳輸回傳呢啲狀態 = 肯定冇送出
_DEFINITELY_UNSENT = frozenset({
    "disabled", "dry_run", "not_configured", "config_error", "empty_message", "rejected",
    "missing_document", "empty_document", "document_too_large",
})


def notice_state_dir(state_dir=None) -> Path:
    if state_dir is not None:
        return Path(state_dir)
    root = os.environ.get("WONGCHOI_CONTROL_STATE_ROOT") or (Path.home() / "WongChoiData" / "WongChoiControl")
    return Path(root) / "notify_once"


def _notice_path(key: str, state_dir=None) -> Path:
    if not isinstance(key, str) or not key.strip():
        raise ValueError("notify_once key 唔可以空")
    # 檔名：可讀部分（截短）＋ 完整 key 嘅雜湊，避免截短後撞名
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", key).strip("._")[:80] or "key"
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
    return notice_state_dir(state_dir) / f"{safe}.{digest}.json"


@contextmanager
def _notice_lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_suffix(".lock"), "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _read_notice(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        # 檔案壞咗：唔知之前有冇發過，當結果不明，唔好重發
        return {"state": NOTICE_PENDING, "status": "corrupt_state"}
    if not isinstance(data, dict) or data.get("state") not in (NOTICE_UNSENT, NOTICE_PENDING, NOTICE_SENT):
        return {"state": NOTICE_PENDING, "status": "corrupt_state"}
    return data


def _write_notice(path: Path, record: dict) -> None:
    """tmp（唯一名）＋ fsync ＋ rename，任何時候讀到嘅都係完整檔。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(record, handle, ensure_ascii=False, indent=1)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _now_text() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def notice_status(key: str, *, state_dir=None) -> str | None:
    """只讀：回傳 unsent／pending／sent；從未登記過回 None。"""
    record = _read_notice(_notice_path(key, state_dir))
    return None if record is None else record["state"]


def notify_once(key, text, *, audience, state_dir=None, dry_run=False, sender=None,
                legacy_sent=False, meta=None) -> str:
    """同一個 key 最多確認送出一次。回傳 "sent"／"pending"／"unsent"。

    legacy_sent=True：呼叫者舊標記顯示已發過，而呢個 key 未有狀態檔 → 直接記 sent，唔再發。
    亦可傳入無參數函數，僅在鎖內需要遷移時讀取舊標記。
    sender：測試或者特定排程注入嘅傳輸（簽名同 send_message）；預設用 send_message。
    meta：額外資料（例如批次入面有邊啲警報），原樣存入狀態檔，pending_notices() 會帶返出嚟。
    """
    path = _notice_path(key, state_dir)
    with _notice_lock(path):
        record = _read_notice(path)
        if record is not None and record["state"] in (NOTICE_SENT, NOTICE_PENDING):
            return record["state"]
        base = {"key": key, "audience": audience, "text_sha256": hashlib.sha256(str(text).encode("utf-8")).hexdigest()}
        if meta is not None:
            base["meta"] = meta
        attempts = int((record or {}).get("attempts") or 0)
        if record is None and (legacy_sent() if callable(legacy_sent) else legacy_sent):
            _write_notice(path, {**base, "state": NOTICE_SENT, "status": "legacy_marker", "updated_at": _now_text(),
                                 "attempts": 0})
            return NOTICE_SENT
        _write_notice(path, {**base, "state": NOTICE_PENDING, "status": "sending", "updated_at": _now_text(),
                             "attempts": attempts + 1})
        try:
            result = (sender or send_message)(text, audience=audience, dry_run=dry_run, retry_on_uncertain=False)
        except Exception as exc:  # 傳輸自己爆咗：唔知送咗未，保留 pending
            _write_notice(path, {**base, "state": NOTICE_PENDING, "status": "exception",
                                 "error": type(exc).__name__, "updated_at": _now_text(),
                                 "attempts": attempts + 1})
            return NOTICE_PENDING
        status = result.get("status") if isinstance(result, dict) else None
        if confirmed_sent(result):
            state = NOTICE_SENT
        elif status in _DEFINITELY_UNSENT:
            state = NOTICE_UNSENT
        else:
            state = NOTICE_PENDING
        final = {**base, "state": state, "status": str(status), "updated_at": _now_text(), "attempts": attempts + 1}
        if isinstance(result, dict) and result.get("error"):
            final["error"] = "傳輸出錯（詳情已省略）"
        _write_notice(path, final)
        return state


def notices(*, state_dir=None, prefix: str = "", state: str | None = NOTICE_PENDING) -> list[dict]:
    """列出指定狀態嘅通知；state=None 一次過列晒（每個檔只讀一次，同一份快照分 sent／pending，
    免得兩次掃描之間有人核實，兩邊都睇漏）。"""
    folder = notice_state_dir(state_dir)
    out = []
    try:
        with os.scandir(folder) as entries:
            paths = sorted(folder / entry.name for entry in entries if entry.name.endswith(".json"))
    except FileNotFoundError:
        return out
    for path in paths:
        record = _read_notice(path)
        if record is None or (state is not None and record["state"] != state):
            continue
        key = record.get("key") or "corrupt:" + path.name
        if key.startswith(prefix):
            out.append({**record, "key": key, "path": str(path)})
    return out


def pending_notices(*, state_dir=None, prefix: str = "") -> list[dict]:
    return notices(state_dir=state_dir, prefix=prefix)


def resolve_notice(key: str, state: str, *, state_dir=None, note: str = "") -> None:
    """人手核實 pending 之後用：sent＝確認收到；unsent＝確認冇收到（下次會補發）。"""
    if state not in (NOTICE_SENT, NOTICE_UNSENT):
        raise ValueError("只可以改成 sent 或 unsent")
    if key.startswith("corrupt:"):
        name = key[len("corrupt:"):]
        if Path(name).name != name or not name.endswith(".json"):
            raise ValueError("無效狀態檔名")
        path = notice_state_dir(state_dir) / name
    else:
        path = _notice_path(key, state_dir)
    with _notice_lock(path):
        record = _read_notice(path)
        if not record or record["state"] != NOTICE_PENDING:
            raise ValueError("只可以核實 pending 通知")
        record.update({"key": key, "state": state, "status": "resolved_by_hand", "note": note[:500],
                       "updated_at": _now_text()})
        _write_notice(path, record)


def _load_send_config(audience: str):
    """出網前讀設定：回 (token, targets)；停用回 disabled；讀唔到設定（權限、編碼）回 config_error。
    呢度出錯時一個 POST 都未建立，肯定冇送出。"""
    try:
        load_env()
        if os.environ.get("WC_TELEGRAM_DISABLE", "").strip().lower() in {"1", "true", "yes"}:
            return {"ok": True, "status": "disabled"}
        token, _ = telegram_credentials()
        return token, telegram_targets(audience)
    except (OSError, ValueError) as exc:
        return {"ok": False, "status": "config_error", "error": f"讀唔到通知設定：{type(exc).__name__}"}


def send_message(
    message: str,
    *,
    audience: str = "primary",
    dry_run: bool = False,
    timeout: float = 10.0,
    study_digest: str | None = None,
    retry_on_uncertain: bool = False,
) -> dict:
    parts = _chunks(message)
    markup = None
    if study_digest is not None:
        # No content channels, arbitrary button links or unbound actions.
        if (audience != "primary" or len(parts) != 1 or not isinstance(study_digest, str)
                or not re.fullmatch(r"[0-9a-f]{64}", study_digest)):
            raise ValueError("invalid study notification")
        markup = {"inline_keyboard": [[
            {"text": text, "callback_data": f"study:{action}:{study_digest[:40]}"}
            for text, action in (("接受研究", "yes"), ("拒絕", "no"))
        ]]}
    if not parts:
        return {"ok": False, "status": "empty_message", "sent_parts": 0}
    if dry_run:
        return {"ok": True, "status": "dry_run", "sent_parts": len(parts), "parts": parts}
    config = _load_send_config(audience)
    if isinstance(config, dict):
        return {**config, "sent_parts": 0}
    token, targets = config
    if not token or not targets or token == "YOUR_BOT_TOKEN":
        return {"ok": False, "status": "not_configured", "sent_parts": 0}

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    sent = 0
    failures: list[str] = []
    connect_timeouts = 0
    uncertain = False
    sent_targets = 0
    for chat_id in targets:
        target_ok = True
        for part in parts:
            fields = {"chat_id": chat_id, "text": part}
            if markup is not None:
                fields["reply_markup"] = markup
            payload = json.dumps(fields, ensure_ascii=False).encode("utf-8")
            request = urllib.request.Request(
                url,
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            outcome = _post(request, timeout, retry_on_uncertain=retry_on_uncertain)
            if outcome.kind != "ok":
                uncertain = uncertain or outcome.kind == "uncertain"
                failures.append(outcome.error)
                connect_timeouts += outcome.connect_timeout
                target_ok = False
                break
            sent += 1
        if target_ok:
            sent_targets += 1
    status = ("rejected" if not uncertain and not sent else
              "partial_failure" if sent_targets else "request_failed") if failures else "sent"
    if audience == "primary":
        _record_notice(message, status)
    if failures:
        return {
            "ok": False,
            "status": status,
            "sent_parts": sent,
            "total_parts": len(parts) * len(targets),
            "sent_targets": sent_targets,
            "failed_targets": len(failures),
            "error": failures[0],
            "connect_timeout": connect_timeouts == len(failures),
            "errors": failures,
        }
    return {
        "ok": True,
        "status": "sent",
        "sent_parts": sent,
        "total_parts": len(parts) * len(targets),
        "sent_targets": sent_targets,
    }


def delivered(result) -> bool:
    """「今日已發」marker／冷卻只可以喺真係發咗先寫。

    disabled／dry_run 都係 ok=True 但 0 條出咗街；當已發會永久壓走當日通知。"""
    return isinstance(result, dict) and result.get("ok") is True and result.get("status") == "sent"


def _multipart_document(
    chat_id: str,
    document: Path,
    caption: str,
) -> tuple[bytes, str]:
    """Build Telegram's multipart payload without adding a third-party dependency."""
    boundary = f"----WongChoi{uuid.uuid4().hex}"
    content_type = mimetypes.guess_type(document.name)[0] or "application/octet-stream"
    fields = {"chat_id": chat_id}
    if caption.strip():
        fields["caption"] = caption.strip()[:1024]
    body = bytearray()
    for name, value in fields.items():
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode()
        )
        body.extend(str(value).encode("utf-8"))
        body.extend(b"\r\n")
    body.extend(f"--{boundary}\r\n".encode())
    body.extend(
        (
            'Content-Disposition: form-data; name="document"; '
            f'filename="{document.name}"\r\n'
        ).encode("utf-8")
    )
    body.extend(f"Content-Type: {content_type}\r\n\r\n".encode())
    body.extend(document.read_bytes())
    body.extend(b"\r\n")
    body.extend(f"--{boundary}--\r\n".encode())
    return bytes(body), f"multipart/form-data; boundary={boundary}"


def send_document(
    document: Path,
    *,
    caption: str = "",
    audience: str = "primary",
    dry_run: bool = False,
    timeout: float = 30.0,
    retry_on_uncertain: bool = False,
) -> dict:
    """Send one locally generated report to Telegram recipients.

    Monthly governance reports default to the primary owner.  Passing
    ``audience='content'`` retains the established primary + extra-recipient
    behaviour used for race-day analysis.
    """
    document = Path(document)
    try:
        size = document.stat().st_size
    except OSError as exc:
        return {"ok": False, "status": "missing_document", "error": str(exc)}
    if not document.is_file() or size <= 0:
        return {"ok": False, "status": "empty_document", "size": size}
    if size > MAX_TELEGRAM_DOCUMENT:
        return {"ok": False, "status": "document_too_large", "size": size}
    if dry_run:
        return {
            "ok": True,
            "status": "dry_run",
            "document": str(document),
            "size": size,
            "caption": caption.strip()[:1024],
        }
    config = _load_send_config(audience)
    if isinstance(config, dict):
        return {**config, "sent_targets": 0}
    token, targets = config
    if not token or not targets or token == "YOUR_BOT_TOKEN":
        return {"ok": False, "status": "not_configured", "sent_targets": 0}

    url = f"https://api.telegram.org/bot{token}/sendDocument"
    sent_targets = 0
    failures: list[str] = []
    uncertain = False
    for chat_id in targets:
        try:
            payload, content_type = _multipart_document(chat_id, document, caption)
        except OSError as exc:  # 讀唔到檔＝未出網，肯定冇送出
            failures.append(f"{type(exc).__name__}: {exc}")
            continue
        request = urllib.request.Request(
            url,
            data=payload,
            headers={"Content-Type": content_type},
            method="POST",
        )
        outcome = _post(request, timeout, retry_on_uncertain=retry_on_uncertain)
        if outcome.kind != "ok":
            uncertain = uncertain or outcome.kind == "uncertain"
            failures.append(outcome.error)
            continue
        sent_targets += 1
    total = len(targets)
    if failures:
        # 同文字一致：冇一個送到而且全部肯定失敗＝rejected；其餘＝結果不明／部分送達
        status = ("rejected" if not uncertain and not sent_targets else
                  "partial_failure" if sent_targets else "request_failed")
        return {
            "ok": False,
            "status": status,
            "sent_parts": sent_targets,
            "total_parts": total,
            "sent_targets": sent_targets,
            "failed_targets": len(failures),
            "error": failures[0],
            "errors": failures,
        }
    return {"ok": True, "status": "sent", "sent_parts": sent_targets, "total_parts": total,
            "sent_targets": sent_targets}


PENDING_EXIT = 10   # --pending-notices：有待核對通知


def _print_pending(state_dir=None) -> int:
    rows = pending_notices(state_dir=state_dir)
    for row in rows:
        print(f"PENDING\t{row['key']}\t{row.get('updated_at', '')}\t{row.get('status', '')}\t{row.get('error', '')}")
    return PENDING_EXIT if rows else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Send a Wong Choi Telegram status message")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--message")
    group.add_argument("--message-file", type=Path)
    group.add_argument("--document", type=Path)
    group.add_argument("--pending-notices", action="store_true", help="列出結果不明嘅 notify_once 通知（有就 exit 10）")
    group.add_argument("--resolve-notice", metavar="KEY", help="人手核實之後改 notify_once 狀態")
    parser.add_argument("--as", dest="resolve_as", choices=(NOTICE_SENT, NOTICE_UNSENT),
                        help="配合 --resolve-notice：sent＝確認收到；unsent＝確認冇收到、下次補發")
    parser.add_argument("--note", default="")
    parser.add_argument("--caption", default="")
    parser.add_argument("--audience", choices=("primary", "content"), default="primary")
    parser.add_argument("--sender", help="通知紀錄用嘅發送者名")
    parser.add_argument("--dry-run", action="store_true")
    # 預設已經唔會喺結果不明時重發；--no-retry-uncertain 保留做相容，--retry-uncertain 先會開重試。
    # 兩個選項文字同文件一樣生效。
    retry = parser.add_mutually_exclusive_group()
    retry.add_argument("--retry-uncertain", action="store_true", help="結果不明都重試（可能重複發送）")
    retry.add_argument("--no-retry-uncertain", action="store_true", help="（預設）結果不明唔重試")
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)
    if args.pending_notices:
        return _print_pending()
    if args.resolve_notice:
        if not args.resolve_as:
            parser.error("--resolve-notice 要配 --as sent|unsent")
        resolve_notice(args.resolve_notice, args.resolve_as, note=args.note)
        print(f"{args.resolve_notice} → {args.resolve_as}")
        return 0
    global NOTICE_SENDER
    NOTICE_SENDER = args.sender
    retry_on_uncertain = bool(args.retry_uncertain)
    if args.document:
        result = send_document(
            args.document,
            caption=args.caption,
            audience=args.audience,
            dry_run=args.dry_run,
            retry_on_uncertain=retry_on_uncertain,
        )
    else:
        message = args.message
        if args.message_file:
            message = args.message_file.read_text(encoding="utf-8")
        result = send_message(
            message or "", audience=args.audience, dry_run=args.dry_run,
            retry_on_uncertain=retry_on_uncertain,
        )
    if args.as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        count = result.get("sent_parts", result.get("sent_targets", 0))
        print(f"Telegram: {result['status']} ({count} sent)")
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
