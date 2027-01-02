"""EXP-待定 網球 A 過分自信：建 ovconf.py 嘅逐場輸入表（只 2022–2023 dev）。Python 3.9。

    python3 export.py --walk <walk_dev_2023.csv> --mask <dev 遮罩表 CSV> --db <tennis-ident-20261229/copy.db> \
        --books <tennis-unified-20261028> --out <輸出 CSV>

全部輸入經參數傳入，共用同一個資料窗 2022-01-01–2023-12-31：任何 CSV 行或書價行嘅日期空、唔係 ISO 日期、
或者喺窗外 → 即停（唔跳過）。唔 call EXP-20270101-03 嘅 sources.collect／sealed（佢哋會開混合年份封存檔）。
- --walk：總指揮抽好嘅獨立 dev 檔（EXP-20261227-02 封存逐場 A 重播：match_id,date,y,z_walk_forward）。
  輸出表每一行都嚟自呢個檔、一場唔剔；主判準「全部 A 場」= 呢個檔全部行。
- --mask：修復前封存表（tennis-refreeze-20261229/before/table.csv）嘅獨立 dev 抽取，要有
  match_id,date,y,has_v2,subject_id,other_id。只用嚟做市場配對：A∧P 篩選同雙方球員 ID 核對
  （同 EXP-20270101-03 sealed()／identities() 一樣）。要包齊 walk 每一場，日期、賽果要一致，否則即停。
- --db：修復後歷史庫副本，只讀；只按 walk 嘅 match_id 查雙方、名、賽事、輪次，攞嚟配書價。
  DB 行日期空白、唔係 ISO 或者喺窗外 → 即停。窗內但同 walk 唔同日、或者雙方 ID 對唔上封存表嘅場，
  只係唔配市場（同 EXP-20270101-03 一樣），數目會印出。
- --books：EXP-20270101-03 書價根目錄；只開 walk 日期涉及年份嘅 ATP／WTA 檔。
- 配對邏輯重用 EXP-20270101-03 sources.py 嘅純函數（book_row、resolve_draws、identities、link、
  check_settlement、primary），只寫去水後主市場（PS，缺先 Avg）機率，唔寫原始價。
- --out 一定要係新檔（唔覆寫）。建議放 scratchpad 或外置碟 scratch，唔好入 repo、唔好放資料根。
  先寫同資料夾 <out>.tmp，寫完先 os.replace 做 <out>；中途出錯會刪 .tmp，唔會留低半份 <out>。
  <out>.tmp 已存在（例如上次被殺）→ 即停，要人手睇過先刪。
- 印出 walk、mask、DB、每個書價檔同輸出嘅 sha256（分塊讀）。
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import math
import os
import sys
from datetime import date, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
LO, HI = date(2022, 1, 1), date(2023, 12, 31)
COLUMNS = ("match_id", "date", "y", "a", "p_mkt", "book_day")
WALK_COLUMNS = ("match_id", "date", "y", "z_walk_forward")
MASK_COLUMNS = ("match_id", "date", "y", "has_v2", "subject_id", "other_id")


def window_day(text, where):
    """空、唔係 ISO 日期、或者窗外 → 即停。"""
    text = (text or "").strip()
    try:
        d = date.fromisoformat(text)
    except ValueError:
        raise SystemExit(f"{where}：日期空或者唔係 ISO {text!r}，即停")
    if not LO <= d <= HI:
        raise SystemExit(f"{where}：日期 {d} 喺資料窗 {LO}–{HI} 以外，即停")
    return d


def _reader(f, columns, name):
    reader = csv.DictReader(f)
    missing = set(columns) - set(reader.fieldnames or ())
    if missing:
        raise SystemExit(f"{name} 缺欄位 {sorted(missing)}")
    return reader


def read_walk(path):
    rows = {}
    with open(path, newline="") as f:
        for i, r in enumerate(_reader(f, WALK_COLUMNS, "walk"), 2):
            day = window_day(r["date"], f"walk 第 {i} 行")
            mid = int(r["match_id"])
            if mid in rows:
                raise SystemExit(f"walk 重複 match_id {mid}")
            y, z = float(r["y"]), float(r["z_walk_forward"])
            if y not in (0.0, 1.0) or not math.isfinite(z):
                raise SystemExit(f"walk {mid} y／logit 唔啱")
            rows[mid] = dict(date=day.isoformat(), y=int(y), a=z)
    if not rows:
        raise SystemExit("walk 冇行")
    return rows


def read_mask(path, walk):
    mask = {}
    with open(path, newline="") as f:
        for i, r in enumerate(_reader(f, MASK_COLUMNS, "mask"), 2):
            day = window_day(r["date"], f"mask 第 {i} 行")
            mid = int(r["match_id"])
            if mid in mask:
                raise SystemExit(f"mask 重複 match_id {mid}")
            if mid not in walk:
                mask[mid] = None
                continue
            w = walk[mid]
            if day.isoformat() != w["date"] or float(r["y"]) != w["y"]:
                raise SystemExit(f"mask {mid} 日期／賽果同 walk 唔一致，即停")
            if r["has_v2"] not in ("0", "1"):
                raise SystemExit(f"mask {mid} has_v2 唔啱")
            mask[mid] = dict(v2=r["has_v2"] == "1", sides=(int(r["subject_id"]), int(r["other_id"])))
    mask = {k: v for k, v in mask.items() if v is not None}
    lost = sorted(set(walk) - set(mask))
    if lost:
        raise SystemExit(f"mask 缺 {len(lost)} 場 walk 場次，例如 {lost[:5]}，即停")
    return mask


def book_day(raw, where):
    """成行空白 → None（略過）；否則 Date 一定要係窗內日期，唔係即停。"""
    if all(v is None or (isinstance(v, str) and not v.strip()) for v in raw.values()):
        return None
    d = raw.get("Date")
    if isinstance(d, datetime):
        d = d.date()
    if not isinstance(d, date):
        raise SystemExit(f"{where}：書價日期空或者唔係日期 {d!r}，即停")
    if not LO <= d <= HI:
        raise SystemExit(f"{where}：書價日期 {d} 喺資料窗以外，即停")
    return d


def market(walk, mask, db, books):
    sys.path.insert(0, str(ROOT / "tennis-wong-choi/src"))
    sys.path.insert(0, str(HERE.parent / "tennis_market_20270101"))
    import sources
    from openpyxl import load_workbook
    from tennis_wc.model.market import devig

    conn = sources.open_ro(str(db))
    try:
        models = {}
        for mid in sorted(walk):
            r = conn.execute("SELECT match_date,tour,surface FROM player_match_history WHERE id=?",
                             (mid,)).fetchone()
            if r is None:
                continue
            window_day(str(r["match_date"] or ""), f"DB {mid}")   # 空白／窗外即停；同 walk 唔同日交畀 identities()
            models[mid] = dict(day=date.fromisoformat(walk[mid]["date"]), tour=r["tour"], surface=r["surface"],
                               sides=mask[mid]["sides"])
        # 核 DB 日期同雙方 ID（gate.match_sides 方向）== 封存表；唔啱就唔配市場
        idents = sources.identities(conn, models, False)
    finally:
        conn.close()

    rows, shas = [], {}
    years = range(min(int(w["date"][:4]) for w in walk.values()), max(int(w["date"][:4]) for w in walk.values()) + 1)
    for year in years:
        for tour in ("ATP", "WTA"):
            path = sources.book_path(Path(books), tour, year)
            shas[str(path)] = sources.sha(path)
            wb = load_workbook(path, read_only=True, data_only=True)
            try:
                values = wb.active.values
                headers = next(values)
                season = []
                for i, v in enumerate(values, 2):
                    raw = dict(zip(headers, v))
                    if book_day(raw, f"{path.name} 第 {i} 行") is None:
                        continue
                    season.append(sources.book_row(raw, tour, score=True))
                sources.resolve_draws(season)
                rows.extend(season)
            finally:
                wb.close()

    pairs = sources.link(idents, [b.identity for b in rows])
    out = {}
    for mid, j in sorted(pairs.items()):
        b = rows[j]
        if not b.completed or not mask[mid]["v2"]:
            continue
        ident = idents[mid]
        try:
            sources.check_settlement(b, ident, walk[mid]["y"])
        except ValueError:
            raise SystemExit(f"市場配對 {mid} 書價賽果同 walk 唔一致，即停")
        _, pair = sources.primary(sources.aligned_prices(b, ident))
        if pair is None:
            continue
        p = devig(*pair)
        if not 0 < p < 1:
            raise SystemExit(f"市場機率 {mid} 唔喺 (0,1)")
        out[mid] = (p, window_day(b.identity.day.isoformat(), f"書價 {mid}").isoformat())
    info = dict(identity_unmatched=len(walk) - len(idents), books=shas)
    return out, info


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    for k in ("--walk", "--mask", "--db", "--books", "--out"):
        ap.add_argument(k, required=True)
    args = ap.parse_args(argv)
    out = Path(args.out)
    if out.exists():
        raise SystemExit(f"{out} 已經存在，唔覆寫")
    walk = read_walk(args.walk)
    mask = read_mask(args.mask, walk)
    mkt, info = market(walk, mask, args.db, args.books)
    tmp = out.with_name(out.name + ".tmp")
    f = tmp.open("x", newline="")          # 已存在即停（可能係上次殘檔），唔刪人哋嘅檔
    try:
        with f:
            w = csv.writer(f)
            w.writerow(COLUMNS)
            for mid in sorted(walk):
                r = walk[mid]
                p, book = mkt.get(mid, (None, ""))
                w.writerow([mid, r["date"], r["y"], repr(r["a"]), "" if p is None else repr(p), book])
            f.flush()
            os.fsync(f.fileno())
        if out.exists():
            raise SystemExit(f"{out} 已經存在，唔覆寫")
        os.replace(tmp, out)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    print(f"walk {len(walk)} 場，全部寫出（sha256 {sha(args.walk)}）；mask sha256 {sha(args.mask)}")
    print(f"DB {args.db} sha256 {sha(args.db)}")
    print(f"DB 日期／雙方 ID 對唔上封存表而唔配市場 {info['identity_unmatched']} 場；有主市場價 {len(mkt)} 場")
    for k, v in info["books"].items():
        print(f"書價 {k} sha256 {v}")
    print(f"輸出 {out}  sha256 {sha(out)}")


if __name__ == "__main__":
    main()
