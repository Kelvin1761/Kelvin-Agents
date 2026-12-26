#!/usr/bin/env python3
"""EXP-20261226-01 入口。全部輸入路徑同欄名由參數畀；唔會改正式機率、唔會上傳任何嘢。

  run.py blend   --legs dev.csv --eval-from 2026-11-11 --out dev.json
  run.py sgm     --legs dev.csv --quotes quotes.csv --candidate market_s4_new --eval-from 2026-11-11 --out sgm.json
  run.py power   --legs dev.csv --eval-from 2026-11-11 --signal 0 0.1 0.2 --seeds 200
  run.py confirm --dev-result dev.json --legs dev.csv --legs-dec dec.csv --open-december-once --approval "Kelvin 原話" --out dec.json
"""
import argparse
import json
import math
import sys
from datetime import date
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mix_blend as blend  # noqa: E402
import mix_data as data  # noqa: E402


def run_sgm(d, book, candidate, args, start):
    import mix_sgm
    pred, _, _ = blend.walk(d, [candidate])      # start 之前嘅向前機率都要，用嚟估腳同腳相關
    return mix_sgm.compare(d, pred[candidate], book, start=start, legs=args.legs_per_ticket, within_minutes=args.quote_within_minutes)


def power(args, columns):
    """只借真檔嘅日數、線同機率分歧；賽果全部由模擬抽。冇畀 --legs 就用合成資料。"""
    import mix_synth
    base = data.load_legs([(args.legs, "dev")], columns=columns, tolerance=args.tolerance)[0] if args.legs else None
    out = {}
    for g in args.signal:
        hits = {"過關": 0, "只贏正式機率": 0}
        for seed in range(args.seeds):
            d = (mix_synth.draw(base, g, np.random.default_rng(seed)) if base else
                 mix_synth.legs(seed, days=args.days, games=args.games, signal=g))
            r, _ = blend.judge(d, args.eval_from)
            hits["過關"] += r["chosen"] is not None
            hits["只贏正式機率"] += any(c["vs_p_ms4"]["ci_family"][1] < 0 for c in r["candidates"].values())
        out[f"signal={g:g}"] = {k: v / args.seeds for k, v in hits.items()}
    return {"seeds": args.seeds, "source": "真檔結構＋假賽果" if base else "全合成", "pass_rate": out}


def confirm(args, columns):
    raise data.DecemberLocked("確認流程暫停：待獨立覆核凍結設定、授權同開封完整性")


def clean(x):
    """JSON 唔准有 NaN／無限大。"""
    if isinstance(x, dict):
        return {k: clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [clean(v) for v in x]
    return None if isinstance(x, float) and not math.isfinite(x) else x


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    for name in ("blend", "sgm", "power", "confirm"):
        p = sub.add_parser(name)
        p.add_argument("--legs", required=name != "power")
        p.add_argument("--col", action="append", default=[], metavar="標準欄=檔入面欄名")
        p.add_argument("--tolerance", type=float, default=1e-3, help="p_ms4 同正式公式容許差（四捨五入）")
        p.add_argument("--out")
        if name != "confirm":
            p.add_argument("--eval-from", type=lambda v: date.fromisoformat(v).isoformat(), help="由呢日起計分；之前只擬合")
        if name in ("sgm", "confirm"):
            p.add_argument("--legs-per-ticket", type=int, choices=(3, 4), default=3)
            p.add_argument("--quote-within-minutes", type=float, default=90)
        if name == "sgm":
            p.add_argument("--quotes", required=True)
            p.add_argument("--candidate", required=True, choices=list(blend.REFERENCE))
        if name == "power":
            p.add_argument("--signal", type=float, nargs="+", default=[0, .1, .2])
            p.add_argument("--seeds", type=int, default=200)
            p.add_argument("--days", type=int, default=30)
            p.add_argument("--games", type=int, default=6)
        if name == "confirm":
            p.add_argument("--dev-result", required=True)
            p.add_argument("--legs-dec", required=True)
            p.add_argument("--quotes-dec")
            p.add_argument("--open-december-once", action="store_true")
            p.add_argument("--approval")
    args = ap.parse_args(argv)
    if any("=" not in c for c in args.col):
        ap.error("--col 要寫做 標準欄=檔入面欄名")
    columns = dict(c.split("=", 1) for c in args.col)
    if set(columns) - set(data.LEGS + data.SGM_EXTRA):
        ap.error("--col 有唔認得嘅標準欄")
    try:
        if args.command == "power":
            out = power(args, columns)
        elif args.command == "confirm":
            out = confirm(args, columns)
        else:
            if args.eval_from != "2026-11-11":
                raise data.InputError("正式開發計分日固定為 2026-11-11")
            if args.command == "sgm" and (args.legs_per_ticket != 3 or args.quote_within_minutes != 90):
                raise data.InputError("SGM 固定三腳同 90 分鐘")
            d, counts = data.load_legs([(args.legs, "dev")], sgm=args.command == "sgm", columns=columns, tolerance=args.tolerance)
            if min(d["date"]) < "2026-10-21":
                raise data.InputError("開發期下界固定為 2026-10-21")
            if args.command == "blend":
                out, _ = blend.judge(d, args.eval_from)
            else:
                import mix_sgm
                out = run_sgm(d, mix_sgm.load_quotes([(args.quotes, "dev")]), args.candidate, args, args.eval_from)
            out.update(counts={**counts, **out.get("counts", {})}, legs_sha=data.sha(args.legs), eval_from_arg=args.eval_from)
    except data.InputError as exc:
        print(f"停：{exc}", file=sys.stderr)
        return 2
    out.update(command=args.command, code_sha=data.code_sha(), columns=columns)
    text = json.dumps(clean(out), ensure_ascii=False, indent=1, allow_nan=False)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
