# I499：四季分開回放 → 核對分季、合併、交預先登記判官（docs/experiments/patches/hkjc_hv_v3_pit/judge.py）
import json, os, subprocess, sys, tempfile
from pathlib import Path
*parts, frozen, pit = sys.argv[1:]
if len(parts) != 4: sys.exit("要齊四季結果")
seen, lines = set(), []
for start, path in zip((2020, 2021, 2022, 2023), parts):
    f = Path(path); f = f / "hv-paired.jsonl" if f.is_dir() else f
    for line in f.read_text().splitlines():
        r = json.loads(line); key = (r["meeting"], r["race"])
        if not f"{start}-08-01" <= r["date"] <= f"{start + 1}-07-31" or key in seen: sys.exit(f"分季或者重複錯：{key}")
        seen.add(key); lines.append((r["date"], r["meeting"], r["race"], line))
if len(seen) != 3323: sys.exit(f"場數唔齊：{len(seen)}／3323")
repo = Path(os.environ.get("WC_I499_REPO") or Path.home() / "wt/n-i499")   # 凍結引擎版本嘅工作區
with tempfile.TemporaryDirectory() as t:
    out = Path(t) / "hv-paired.jsonl"; out.write_text("\n".join(x[-1] for x in sorted(lines)) + "\n")
    r = subprocess.run([str(Path.home() / ".venvs/wongchoi-312/bin/python"), str(repo / "docs/experiments/patches/hkjc_hv_v3_pit/judge.py"), str(out), frozen, pit],
                       cwd=repo, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1", WC_REPO_ROOT=str(repo)), capture_output=True, text=True, encoding="utf-8", errors="replace")
sys.stdout.write(r.stdout); sys.stderr.write(r.stderr[-3000:]); sys.exit(r.returncode)
