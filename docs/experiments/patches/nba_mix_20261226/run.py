#!/usr/bin/env python3
"""EXP-20261226-01 入口。全部輸入路徑同欄名由參數畀；唔會改正式機率、唔會上傳任何嘢。

  run.py blend   --legs dev.csv --eval-from 2026-11-11 --out dev.json
  run.py sgm     --legs dev.csv --quotes quotes.csv --candidate market_s4_new --eval-from 2026-11-11 --out sgm.json
  run.py power   --legs dev.csv --eval-from 2026-11-11 --signal 0 0.1 0.2 --seeds 200
  run.py confirm --dev-result dev.json --legs dev.csv --legs-dec dec.csv --open-december-once --approval "Kelvin 原話" --out dec.json
"""
import argparse
import csv
import hashlib
import json
import math
import os
import tempfile
import sys
from datetime import date
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mix_blend as blend  # noqa: E402
import mix_data as data  # noqa: E402


# 12 月確認只行呢份設定，命令列改唔到；寫喺程式入面，所以連埋 code_sha 一齊鎖。兩個 None = 未登記，未填之前一定開唔到 12 月。
REGISTERED = {"eval_from": "2026-11-11", "tolerance": 1e-3, "legs_per_ticket": 3, "quote_within_minutes": 90,
              "dev_legs_sha256": None, "columns": None}


def verdict(out, kind, min_days=blend.MIN_DAYS):
    """只有入口使用：由統計數字組合登記判詞。"""
    if kind == "sgm":
        import mix_sgm
        main = out["every_game"]
        enough = main["pairs"] >= mix_sgm.MIN_PAIRS and main["days"] >= mix_sgm.MIN_DAYS
        out["verdict"] = ("樣本唔夠，唔判" if not enough else "有改善訊號（只可以支持開紙上測試）"
                          if main["new_minus_current"]["plain"]["ci95"][0] > 0 else "未見改善")
    else:
        winners = [n for n, row in out["candidates"].items()
                   if n in blend.REFERENCE and row["vs_p_ms4"]["ci_family"][1] < 0
                   and row["vs_same_without_new"]["ci_family"][1] < 0]
        if out["days"] < min_days:
            winners = []
        out["chosen"] = min(winners, key=lambda n: out["candidates"][n]["vs_p_ms4"]["delta"]) if winners else None
        out["verdict"] = ("過關" if winners else f"樣本唔夠（得 {out['days']} 日，要 {min_days} 日），唔判"
                          if out["days"] < min_days else "唔過")
    return out


def run_sgm(d, book, candidate, legs, minutes, start):
    import mix_sgm
    pred, _, _ = blend.walk(d, [candidate])      # start 之前嘅向前機率都要，用嚟估腳同腳相關
    return mix_sgm.compare(d, pred[candidate], book, start=start, legs=legs, within_minutes=minutes)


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
            r, _ = blend.judge(d, args.eval_from if base else None)
            hits["過關"] += verdict(r, "blend")["chosen"] is not None
            hits["只贏正式機率"] += any(c["vs_p_ms4"]["ci_family"][1] < 0 for c in r["candidates"].values())
        out[f"signal={g:g}"] = {k: v / args.seeds for k, v in hits.items()}
    return {"seeds": args.seeds, "source": "真檔結構＋假賽果" if base else "全合成", "pass_rate": out}


def confirm(args, columns):
    if not args.open_december_once:
        raise data.DecemberLocked("未加 --open-december-once：唔會讀 12 月檔")
    if REGISTERED["dev_legs_sha256"] is None or REGISTERED["columns"] is None:
        raise data.DecemberLocked("未登記開發檔：唔准開 12 月")
    # 單次讀入並核對同一份內容，重算及確認都只讀呢份私人副本。
    contents = Path(args.legs).read_bytes()
    if hashlib.sha256(contents).hexdigest() != REGISTERED["dev_legs_sha256"]:
        raise data.DecemberLocked("開發檔唔係登記嗰份：唔准開 12 月")
    with tempfile.TemporaryDirectory(prefix="nba-dev-") as directory:
        snapshot = Path(directory) / "dev.csv"
        snapshot.write_bytes(contents)
        fixed_args = argparse.Namespace(**{**vars(args), "legs": str(snapshot)})
        return _confirm_snapshot(fixed_args, columns, directory)


def _confirm_snapshot(args, columns, directory):
    dev = json.loads(Path(args.dev_result).read_text(encoding="utf-8"))
    if data.sha(args.legs) != REGISTERED["dev_legs_sha256"] or columns != REGISTERED["columns"]:
        raise data.DecemberLocked("開發檔或者欄位設定唔係登記嗰份：唔准開 12 月")
    if dev.get("command") != "blend" or dev.get("legs_sha") != data.sha(args.legs) or dev.get("code_sha") != data.code_sha():
        raise data.DecemberLocked("dev 檔或者程式喺過關之後改過：唔准開 12 月")
    tolerance, sgm = REGISTERED["tolerance"], bool(args.quotes_dec)
    required = data.LEGS
    d, _ = data.load_legs([(args.legs, "dev")], columns=columns, tolerance=tolerance)
    # 唔信結果檔寫住邊個過關：由登記設定重算一次，兩條 CI 都要過
    again, _ = blend.judge(d, REGISTERED["eval_from"])
    chosen = verdict(again, "blend")["chosen"] if again["eval_from"] == REGISTERED["eval_from"] else None
    if not chosen:
        raise data.DecemberLocked("用登記設定重算，dev 未過關：唔准開 12 月")
    if (dev.get("chosen"), dev.get("eval_from_arg"), dev.get("tolerance")) != (chosen, REGISTERED["eval_from"], tolerance):
        raise data.DecemberLocked("dev 結果同登記設定重算唔同：唔准開 12 月")
    data.header(args.legs_dec, required, columns)      # 只睇欄名，唔睇內容
    source = args.legs_dec
    snapshot = Path(directory) / "confirm.csv"
    sources, snapshots, quote_errors = [source], {source: snapshot}, {}
    if sgm:
        if Path(args.quotes_dec).resolve() == Path(source).resolve():
            raise data.InputError("候選腳同報價唔可以係同一個檔")
        sources.append(args.quotes_dec)
        snapshots[args.quotes_dec] = Path(directory) / "quotes.csv"
        quote_errors[args.quotes_dec] = None
    record = data.open_december(args.approval, sources, snapshots=snapshots, optional_errors=quote_errors)
    args.legs_dec = str(snapshot)
    d, counts = data.load_legs([(args.legs, "dev"), (args.legs_dec, "confirm")], columns=columns, tolerance=tolerance)
    out, _ = blend.judge(d, data.DEC, only=chosen)
    verdict(out, "blend") if out.get("eval_from") == data.DEC else data.exploratory(out)
    out.update(counts=counts, record=str(record))
    out.update(command="confirm", code_sha=data.code_sha(), columns=columns)
    # 主判先落獨立原子檔；旁報失敗或程序中斷都可取回。
    primary = Path(record).with_suffix(".primary.json")
    fd, temp = tempfile.mkstemp(dir=primary.parent, prefix=".primary-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(clean(out), handle, ensure_ascii=False, allow_nan=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, primary)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
    if sgm:
        try:
            import mix_sgm
            if quote_errors[args.quotes_dec]:
                raise OSError(quote_errors[args.quotes_dec])
            side, _ = data.load_legs([(args.legs, "dev"), (args.legs_dec, "confirm")], sgm=True, columns=columns, tolerance=tolerance)
            quote_snapshot = snapshots[args.quotes_dec]
            book = mix_sgm.load_quotes([(quote_snapshot, "confirm")])
            out["sgm_quotes_sha"] = data.sha(quote_snapshot)
            result = run_sgm(side, book, chosen, REGISTERED["legs_per_ticket"], REGISTERED["quote_within_minutes"], data.DEC)
            out["sgm"] = verdict(result, "sgm") if result.get("eval_from") == data.DEC else data.exploratory(result)
        except (data.InputError, OSError, ValueError, csv.Error) as exc:
            out["sgm_error"] = str(exc)
            error_path = primary.with_suffix(".sgm-error.json")
            with error_path.open("x", encoding="utf-8") as handle:
                json.dump({"sgm_error": str(exc)}, handle, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
    return out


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
        p.add_argument("--out")
        if name != "confirm":
            p.add_argument("--tolerance", type=float, default=REGISTERED["tolerance"], help="p_ms4 同正式公式容許差（四捨五入）")
            p.add_argument("--eval-from", type=lambda v: date.fromisoformat(v).isoformat(), default=REGISTERED["eval_from"], help="由呢日起計分；之前只擬合")
        if name == "sgm":
            p.add_argument("--legs-per-ticket", type=int, choices=(3, 4), default=REGISTERED["legs_per_ticket"])
            p.add_argument("--quote-within-minutes", type=float, default=REGISTERED["quote_within_minutes"])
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
    snapshot_dir = tempfile.TemporaryDirectory(prefix="nba-input-")
    snapshot_hashes = {}
    try:
        if args.command != "confirm":
            for name in ("legs", "quotes"):
                source = getattr(args, name, None)
                if source:
                    snapshot = Path(snapshot_dir.name) / (name + ".csv")
                    contents = Path(source).read_bytes()
                    snapshot.write_bytes(contents)
                    snapshot_hashes[name] = hashlib.sha256(contents).hexdigest()
                    setattr(args, name, str(snapshot))
        if args.command == "sgm" and args.legs_per_ticket != REGISTERED["legs_per_ticket"]:
            raise data.InputError("登記協議只接受三腳單")
        if args.command == "power":
            out = power(args, columns)
        elif args.command == "confirm":
            out = confirm(args, columns)
        else:
            d, counts = data.load_legs([(args.legs, "dev")], sgm=args.command == "sgm", columns=columns, tolerance=args.tolerance)
            if args.command == "blend":
                out, _ = blend.judge(d, args.eval_from)
            else:
                import mix_sgm
                out = run_sgm(d, mix_sgm.load_quotes([(args.quotes, "dev")]), args.candidate,
                              args.legs_per_ticket, args.quote_within_minutes, args.eval_from)
                out.update(legs_per_ticket=args.legs_per_ticket, quote_within_minutes=args.quote_within_minutes,
                           candidate=args.candidate, quotes_sha=snapshot_hashes["quotes"])
            out.update(counts={**counts, **out.get("counts", {})}, legs_sha=snapshot_hashes["legs"], eval_from_arg=args.eval_from,
                       tolerance=args.tolerance)
            registered = (args.eval_from == REGISTERED["eval_from"] and args.tolerance == REGISTERED["tolerance"]
                          and REGISTERED["dev_legs_sha256"] is not None
                          and REGISTERED["columns"] is not None
                          and out["legs_sha"] == REGISTERED["dev_legs_sha256"]
                          and columns == REGISTERED["columns"]
                          and (args.command != "sgm" or args.quote_within_minutes == REGISTERED["quote_within_minutes"]))
            if registered and args.command == "sgm":
                dev, _ = data.load_legs([(args.legs, "dev")], columns=columns, tolerance=args.tolerance)
                dev_result, _ = blend.judge(dev, REGISTERED["eval_from"])
                registered = (dev_result["eval_from"] == REGISTERED["eval_from"] and
                              verdict(dev_result, "blend")["chosen"] == args.candidate)
            registered = registered and out.get("eval_from") == REGISTERED["eval_from"]
            if registered:
                verdict(out, args.command)
            else:
                data.exploratory(out)
    except (data.InputError, OSError) as exc:
        print(f"停：{exc}", file=sys.stderr)
        return 2
    finally:
        snapshot_dir.cleanup()
    out.update(command=args.command, code_sha=data.code_sha(), columns=columns)
    text = json.dumps(clean(out), ensure_ascii=False, indent=1, allow_nan=False)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
