"""重播表 → 上傳表（EXP-20261224-37）：剔走休息日數，每 24,000 行一份，過上傳守門，再寫指紋入設定檔。
用法：tennis_table.py <tennis.0.csv> <輸出資料夾>"""
import csv
import hashlib
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / ".agents/scripts"))
import colab_queue  # noqa: E402

source, out = Path(sys.argv[1]), Path(sys.argv[2])
config = ROOT / ".agents/skills/shared_wong_choi/resources/dimension_daily_tennis.json"
rows = list(csv.DictReader(source.open()))
columns = [c for c in rows[0] if c != "z_rest_edge"]                   # 來源得賽事開始日，休息日數計唔準
out.mkdir(parents=True, exist_ok=True)
files = {}
for i in range(0, len(rows), 24000):
    path = out / f"tennis.{i // 24000}.csv"
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, columns, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows[i:i + 24000])
    colab_queue.validate_domain_csv(path, "tennis", date(2026, 11, 30), set())
    files[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
cfg = json.loads(config.read_text())
cfg.update(table=str(out), files=files)
config.write_text(json.dumps(cfg, ensure_ascii=False, indent=1) + "\n")
print(len(rows), files)
