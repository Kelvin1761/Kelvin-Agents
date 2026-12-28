"""K253 量度腳本共用：只讀開 DB、載入 tennis_wc。

所有腳本只讀：sqlite 用 ``mode=ro`` URI ＋ ``PRAGMA query_only=ON``，任何寫入都會即刻報錯（唔會靜靜寫）。
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
SRC = REPO / "tennis-wong-choi" / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

INTERNAL_CODE = re.compile(r"^\s*\d+\s*-\s*\d{4}\s*$")


def open_ro(path: str) -> sqlite3.Connection:
    p = Path(path).expanduser().resolve()
    if not p.exists():
        raise SystemExit(f"DB 唔存在：{p}")
    conn = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    return conn


def has_table(conn, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def columns(conn, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def dump(obj, out: str | None) -> None:
    text = json.dumps(obj, ensure_ascii=False, indent=1, default=str)
    if out:
        Path(out).write_text(text)
        print(f"已寫 {out}")
    else:
        print(text)
