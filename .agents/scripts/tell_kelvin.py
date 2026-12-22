#!/usr/bin/env python3
"""發 Telegram 畀 Kelvin（primary）兼留底，等換咗帳戶／模型都知之前講過咩。

    printf '%s' "內容" | python3 .agents/scripts/tell_kelvin.py --by claude
    python3 .agents/scripts/tell_kelvin.py --recent 10      # 接手先讀

紀錄：<WongChoiControl>/telegram_log.jsonl，只記經呢個工具發嘅訊息；排程自己發嘅睇各自 run log。
唔准寫密碼、PIN、token。
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / ".agents/skills/shared_racing/scripts")]
from racing_telegram import send_message  # noqa: E402
from wongchoi_paths import control_state_root  # noqa: E402


def log_path() -> Path:
    return control_state_root() / "telegram_log.jsonl"


def recent(count: int) -> list[dict]:
    path = log_path()
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines() if path.is_file() else []:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows[-count:]


def tell(text: str, by: str, send=send_message) -> dict:
    result = send(text, audience="primary")
    if result.get("status") != "sent":   # disabled／dry_run 都係冇發到，唔准當成功
        result = {**result, "ok": False}
    row = {"at": datetime.now(ZoneInfo("Australia/Sydney")).isoformat(timespec="seconds"), "by": by,
           "status": result.get("status"), "ok": bool(result.get("ok")), "text": text}
    try:
        path = log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError as exc:   # 訊息已發出，留底失敗唔好當冇發，免得重覆發
        print(f"⚠️ 已嘗試發送，但留底失敗：{exc}", file=sys.stderr)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--by", default="unknown", help="邊個 agent／模型發")
    parser.add_argument("--recent", type=int, metavar="N", help="只睇最近 N 條，唔發送")
    args = parser.parse_args(argv)
    if args.recent is not None:
        if args.recent < 1:
            parser.error("--recent 要 ≥ 1")
        for row in recent(args.recent):
            print(f"── {row.get('at')}｜{row.get('by')}｜{row.get('status')}\n{row.get('text', '')}\n")
        return 0
    text = sys.stdin.read().strip()
    if not text:
        parser.error("冇內容")
    result = tell(text, args.by)
    print(f"Telegram: {result.get('status')}")
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
