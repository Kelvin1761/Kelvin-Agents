"""Forward 測試總板（系統升級第 5 項，2026-11-25）：四個 domain 一個格式、一個地方睇晒。

點解：AU／HKJC／NBA／Tennis 各自有一套 forward 追蹤（`au_forward_tracker`、`hkjc_forward_tracker`、
`nba_forward_tracker`、`tennis_wc.publish.telegram` 嘅 milestone），判法同推送都啱，但係：
  * 要知「而家有幾多個測試、邊個就夠數、邊個停咗」要開四個地方；
  * 一個 tracker 自己停咗（例如 step 冇再跑）冇人會知 —— 佢唔會推「我停咗」。
所以每個 tracker 跑完就 `publish(domain, rows)` 一份統一快照；`健康.sh` 同每週摘要用 `board()`／`render()`。
**唔改任何判決或者推送** —— 各 domain 照舊自己判、自己推 Telegram，呢度只係記錄同總覽。

快照：`<WongChoiControl>/forward_tests/<domain>.json`
  {"domain", "updated_at", "tests": [{"key", "label", "experiment", "count", "minimum", "unit",
                                       "status": collecting|ready|decided|stalled|error, "note"}]}
"""
from __future__ import annotations

import json
import math
import fcntl
from contextlib import contextmanager
import os
from datetime import datetime, timezone
from pathlib import Path

DOMAINS = ("au", "hkjc", "nba", "tennis")
STATUSES = ("stop", "ready", "stalled", "error", "collecting", "decided")
# stop：去到預先登記判決點而判決係 REJECT／STOP（第二輪第 6 項）。未到判決點唔會出 stop —— 提早停 = optional stopping。
STOP_VERDICTS = {"REJECT", "STOP"}
STALE_HOURS = {"au": 36, "hkjc": 24 * 8, "nba": 36, "tennis": 36}   # HKJC 賽後先跑，休季可以隔成個星期
ICON = {"stop": "⛔", "ready": "⏰", "stalled": "⚠️", "error": "❌", "collecting": "⏳", "decided": "✅"}


def board_dir(root: Path | None = None) -> Path:
    if root is not None:
        return Path(root)
    if os.environ.get("WC_FORWARD_BOARD_ROOT"):
        return Path(os.environ["WC_FORWARD_BOARD_ROOT"])
    if "PYTEST_CURRENT_TEST" in os.environ:
        # tracker 嘅舊測試會行 check()／remind()：唔可以將假進度寫入真總板（就算環境有真 control root）
        import tempfile
        return Path(tempfile.gettempdir()) / f"wc-forward-board-pytest-{os.getpid()}"
    base = os.environ.get("WONGCHOI_CONTROL_STATE_ROOT") or (Path.home() / "WongChoiData" / "WongChoiControl")
    return Path(base) / "forward_tests"


def row(key: str, label: str, experiment: str, *, count=None, minimum=None, unit: str = "",
        status: str = "collecting", note: str = "", roi=None, ci=None, verdict=None,
        review_stage: str | None = None, interim: bool = False) -> dict:
    """roi／ci（紙上 ROI＋95% CI）同 verdict（預先登記判決）係選填。已結案嘅 REJECT 保留 decided；STOP 標 stop。

    interim=True：中期判決已凍結但未終判（照收集）；健康報告照顯示 note（中期判決＋最新進度）。
    """
    if verdict in STOP_VERDICTS and not (verdict == "REJECT" and status == "decided"):
        status = "stop"
    if status not in STATUSES:
        raise ValueError(f"unknown forward status {status!r}")
    out = {"key": key, "label": label, "experiment": experiment,
           "count": None if count is None else int(count), "minimum": None if minimum is None else int(minimum),
           "unit": unit, "status": status, "note": note}
    if status == "ready" and review_stage is not None:
        if review_stage not in ("awaiting_choice", "verification", "monitoring", "retry"):
            raise ValueError("unknown forward review stage")
        out["review_stage"] = review_stage
    if interim:
        out["interim"] = True
    if roi is not None:
        out["roi"] = float(roi)
    if ci is not None:
        out["ci"] = [float(ci[0]), float(ci[1])]
    if verdict is not None:
        out["verdict"] = str(verdict)
    return out


@contextmanager
def _board_lock(folder: Path, domain: str):
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / f".{domain}.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _write_payload(path: Path, payload: dict) -> None:
    for r in payload["tests"]:
        if r.get("status") not in STATUSES:
            raise ValueError(f"{payload['domain']}/{r.get('key')}: bad status {r.get('status')!r}")
    try:   # NaN／Infinity 唔係 JSON；board() 會當成個板壞 → 寫之前拒收，舊板原封不動
        text = json.dumps(payload, ensure_ascii=False, indent=1, allow_nan=False)
    except ValueError as exc:
        raise ValueError(f"{payload['domain']}: 總板有 NaN／Infinity，拒絕寫入：{exc}") from exc
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _read_for_update(path: Path, default: dict) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except (json.JSONDecodeError, UnicodeDecodeError):
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        path.rename(path.with_name(f"{path.name}.corrupt-{stamp}"))
        return default


def publish(domain: str, rows: list[dict], *, root: Path | None = None, now: datetime | None = None,
            preserve_prefix: str | None = None, observed_at: str | None = None) -> Path:
    """Atomically publish a snapshot under the same lock as partial updates."""
    if domain not in DOMAINS:
        raise ValueError(f"unknown domain {domain!r}")
    folder = board_dir(root)
    path = folder / f"{domain}.json"
    with _board_lock(folder, domain):
        payload = {"domain": domain, "updated_at": (now or datetime.now(timezone.utc)).isoformat(), "tests": rows}
        if preserve_prefix is not None:
            previous = _read_for_update(path, {})
            def instant(value):
                try:
                    parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
                    return parsed if parsed.utcoffset() is not None else None
                except (ValueError, TypeError):
                    return None
            old_at, seen_at = instant(previous.get('rows_updated_at')), instant(observed_at)
            if old_at is not None and (seen_at is None or old_at > seen_at):
                payload['tests'] = [r for r in rows if not r['key'].startswith(preserve_prefix)] + [
                    r for r in previous.get('tests', []) if r['key'].startswith(preserve_prefix)]
                payload['rows_updated_at'] = previous['rows_updated_at']
            elif observed_at is not None:
                payload['rows_updated_at'] = observed_at
        _write_payload(path, payload)
    return path


def replace_rows(domain: str, prefix: str, rows: list[dict], *, root: Path | None = None,
                 rows_updated_at: str | None = None) -> Path:
    """Replace matching rows in the latest snapshot without changing its timestamp."""
    if domain not in DOMAINS:
        raise ValueError(f"unknown domain {domain!r}")
    folder = board_dir(root)
    path = folder / f"{domain}.json"
    with _board_lock(folder, domain):
        payload = _read_for_update(path, {"domain": domain, "updated_at": datetime.now(timezone.utc).isoformat(), "tests": []})
        payload["tests"] = [r for r in payload["tests"] if not r["key"].startswith(prefix)] + rows
        if rows_updated_at is not None:
            payload['rows_updated_at'] = rows_updated_at
        _write_payload(path, payload)
    return path


def board(*, root: Path | None = None, now: datetime | None = None) -> dict:
    """→ per-domain board, preserving the historical fields for unavailable data."""
    now = now or datetime.now(timezone.utc)
    out = {}

    def unique_keys(items):
        values = dict(items)
        if len(values) != len(items):
            raise ValueError("duplicate JSON key")
        return values

    for d in DOMAINS:
        path = board_dir(root) / f"{d}.json"
        try:
            payload = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_keys)
        except FileNotFoundError:
            issue = "missing"
        except OSError:
            issue = "unreadable"
        except (ValueError, UnicodeError, RecursionError):
            issue = "invalid"
        else:
            try:
                if not isinstance(payload, dict) or payload.get("domain") != d:
                    raise ValueError("invalid domain")
                updated = datetime.fromisoformat(payload["updated_at"].replace("Z", "+00:00"))
                if updated.utcoffset() is None:
                    raise ValueError("timestamp has no timezone")
                tests = payload["tests"]
                if not isinstance(tests, list):
                    raise ValueError("tests must be a list")
                for row in tests:
                    if not isinstance(row, dict) or row.get("status") not in STATUSES:
                        raise ValueError("invalid row status")
                    if any(not isinstance(row.get(k), str) for k in ("key", "label", "experiment", "unit", "note")):
                        raise ValueError("invalid row text")
                    if any(row.get(k) is not None and type(row.get(k)) is not int for k in ("count", "minimum")):
                        raise ValueError("invalid row count")
                    if "count" not in row or "minimum" not in row:
                        raise ValueError("missing row count")
                    if row.get("roi") is not None:
                        if type(row["roi"]) not in (int, float) or not math.isfinite(row["roi"]):
                            raise ValueError("invalid roi")
                    ci = row.get("ci")
                    if ci is not None:
                        if (not isinstance(ci, (list, tuple)) or len(ci) != 2
                                or any(type(v) not in (int, float) or not math.isfinite(v) for v in ci)):
                            raise ValueError("invalid ci")
                age = (now - updated).total_seconds() / 3600
            except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
                issue = "invalid"
            else:
                if not tests:
                    out[d] = {"missing": True, "stale": True, "tests": [], "updated_at": payload["updated_at"],
                              "age_hours": round(age, 1), "issue": "empty"}
                else:
                    out[d] = {"missing": False, "updated_at": payload["updated_at"], "age_hours": round(age, 1),
                              "stale": age > STALE_HOURS[d], "tests": tests}
                continue
        # `missing` and `stale` retain the existing compatibility contract;
        # issue distinguishes a missing file from read and format errors.
        out[d] = {"missing": True, "stale": True, "tests": [], "updated_at": None, "age_hours": None,
                  "issue": issue}
    return out


def render(b: dict, *, show_decided: bool = False) -> list[str]:
    """人睇嘅行（健康.sh／週報）。夠數同停咗排先。"""
    lines = []
    order = {s: i for i, s in enumerate(STATUSES)}
    for d in DOMAINS:
        item = b[d]
        if item["missing"]:
            issue = item.get("issue", "missing")
            if issue == "unreadable":
                lines.append(f"❌ {d.upper()}：總板快照讀唔到")
            elif issue == "invalid":
                lines.append(f"❌ {d.upper()}：總板快照格式錯誤")
            elif issue == "empty":
                lines.append(f"❔ {d.upper()}：總板沒有測試列，無法確認追蹤狀態")
            else:
                lines.append(f"❔ {d.upper()}：未有總板快照（tracker 未跑過新版）")
            continue
        head = f"{d.upper()}（{item['age_hours']} 鐘前更新）"
        if item["stale"]:
            head = f"⚠️ {head} —— tracker 好耐冇更新，可能停咗"
        lines.append(head)
        for t in sorted(item["tests"], key=lambda t: order.get(t["status"], 9)):
            if t["status"] == "decided" and not show_decided:
                continue
            n = "—" if t["count"] is None else t["count"]
            m = "?" if t["minimum"] is None else t["minimum"]
            note = f" —— {t['note']}" if t["note"] and (t["status"] != "collecting" or t.get("interim") is True) else ""
            perf = ""
            if t.get("roi") is not None:
                ci = t.get("ci")
                perf = f"｜ROI {t['roi']:+.1%}" + (f" [{ci[0]:+.1%}, {ci[1]:+.1%}]" if ci else "")
                if t["status"] == "collecting":
                    perf += "（未到判決點，唔准提早停）"
            if t["status"] == "stop":
                if t.get("verdict"):
                    note = f" —— 預先登記判決 {t['verdict']}：建議停（由 Kelvin 決定）" + note
                else:
                    note = " —— 已停" + (f"：{t['note']}" if t.get("note") else "")
            lines.append(f"   {ICON[t['status']]} {t['label']}（{t['experiment']}）：{n}/{m} {t['unit']}{perf}{note}")
    return lines


def summary(b: dict) -> dict:
    tests = [t for d in DOMAINS for t in b[d]["tests"]]
    return {s: sum(t["status"] == s for t in tests) for s in STATUSES} | {
        "stale_domains": [d for d in DOMAINS if b[d]["stale"]]}
