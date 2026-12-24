"""排程鎖同日誌嘅資料夾：鎖跟住個 DB 行，唔跟 checkout。

排程行 scheduler checkout、DB 喺主 checkout；各自鎖自己嗰邊等於冇鎖。
唔准 import config：佢一 import 就將 .env 寫入環境，會改排程嘅設定次序。呢度只讀唔寫。
"""
from __future__ import annotations

import os
from pathlib import Path


def read_dotenv(path: str | Path = ".env") -> dict[str, str]:
    env_path = Path(path)
    if not env_path.exists():
        return {}
    values: dict[str, str] = {}
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    return values


def runtime_log_dir(db: Path | None = None) -> Path:
    """`db`：呼叫者自己指明咗邊個資料庫（例如 vacuum 嘅 --db），就跟佢，唔跟 DATABASE_URL。"""
    env = {**read_dotenv(os.getenv("TENNIS_ENV_FILE", ".env")), **os.environ}
    if env.get("TENNIS_LOG_DIR"):
        return Path(env["TENNIS_LOG_DIR"])
    if db is not None:
        return db.resolve().parent / "data" / "logs"
    url = env.get("DATABASE_URL", "")
    if url.startswith("sqlite:///"):
        return Path(url[len("sqlite:///"):]).expanduser().resolve().parent / "data" / "logs"
    return Path(__file__).resolve().parents[2] / "data" / "logs"
