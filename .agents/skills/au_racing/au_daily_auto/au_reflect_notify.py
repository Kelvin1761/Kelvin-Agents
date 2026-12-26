#!/usr/bin/env python3
"""一個賽日嘅覆盤推送 —— 逐個馬場，列出頭兩揀邊隻真係入到前三。

⚠️ **揀馬名單一律由覆盤報告讀，唔可以自己再由排名表推一次。** 2026-08-09 實測：
我另寫咗個 script 由 `Race_N_Auto_Analysis.md` 嘅排名表攞頭幾揀，同覆盤報告嘅數
對唔上 —— 錯嘅係我：覆盤會**先剔走冇出賽嘅馬再重新排名**，我冇剔，於是攞住三匹
退出馬當自己嘅揀馬去評分，白白扣自己分。呢個檔淨係讀已經計好嘅結果。

賠率有兩個，係兩件事，唔可以混：
  * **SP** —— 賽果檔入面，開跑一刻嘅官方贏馬賠率。
  * **賽前位賠** —— Formguide 入面 `PlcOdds`，我哋分析嗰陣捕捉嘅市場位置賠率。
    冇賽後版本，因為位置賠率唔會有 SP。
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from odds_quality import SYDNEY

_SHARED = str(Path(__file__).resolve().parents[2] / "shared_racing" / "scripts")
if _SHARED not in sys.path:
    sys.path.insert(0, _SHARED)

RE_LABEL = re.compile(r"^## Race (\d+)\s*$\n- Performance label: \*\*(.+?)\*\*", re.M)
RE_TOP3 = re.compile(r"^- Model Top 3: (.+)$", re.M)
RE_ACTUAL = re.compile(r"^- Actual Top 3: (.+)$", re.M)
# ⚠️ 頭四選一定要由 shortlist 嗰行取 —— 「Model Top 3」只有三匹，
# 由佢取「頭四」會令捉齊三甲由 11/38 跌到 2/38（實測）。
RE_SHORTLIST = re.compile(r"^- Model Top 5 shortlist: (.+)$", re.M)
RE_HORSE = re.compile(r"#(\d+)\s+([^,#]+?)(?=,|$)")
RE_ACT_ONE = re.compile(r"(\d+)\.\s*#(\d+)\s+([^,]+?)(?=,|$)")
RE_SP = re.compile(r"^(\d+)(?:st|nd|rd|th):\s*#(\d+)\s+.*?SP\$([\d.]+)", re.M)
RE_FG_HORSE = re.compile(r"^\[(\d+)\]\s", re.M)
RE_FG_ODDS = re.compile(r"WinOdds:\s*([\d.]+|-)\s+PlcOdds:\s*([\d.]+|-)")
POS = {1: "冠軍", 2: "亞軍", 3: "季軍"}
PICK = {1: "①", 2: "②"}


RE_FIELD = re.compile(r"\| 出馬數 \| (\d+) \|")


def places_paid(field: int | None) -> int:
    """一場派幾多個位。⚠️ 唔係一律頭三。

    澳洲派彩規則：8 匹或以上派三個位、5 至 7 匹派兩個位、4 匹或以下淨係贏
    （冇位置池）。所以喺一場七匹嘅賽事跑第三**根本冇入位** —— 當佢中咗就係
    報大咗自己。2026-08-09 Muswellbrook 七場入面就有兩場係短爪（6 匹同 7 匹）。

    `出馬數` 已經係扣走退出馬之後嘅數（實測同 Racecard 逐場對得上），所以直接用。
    數唔到就當三個位 —— 寧願跟返舊行為，都好過憑空猜一個細數令命中率虛高。
    """
    if not field:
        return 3
    if field >= 8:
        return 3
    if field >= 5:
        return 2
    return 1


def field_size(folder: Path, race_no: int) -> int | None:
    f = next(iter(folder.glob(f"Race_{race_no}_Auto_Analysis.md")), None)
    if not f:
        return None
    m = RE_FIELD.search(f.read_text(errors="replace"))
    return int(m.group(1)) if m else None


ODDS_HISTORY = "odds_history.json"


def earliest_odds(folder: Path, race_no: int) -> tuple[str, dict] | None:
    """最早一次捕捉嘅賠率同佢嘅時間。

    ⚠️ 唔可以直接讀 Formguide。Formguide 每次重建都會被新頁面覆寫，所以嗰度
    嘅價其實係「最後一次重建時」。2026-08-12 實測：三個場次嘅 Formguide 分別喺
    19:09、19:13、20:53 寫（賽後），而覆盤當時標住「分析時賠率」。
    """
    from au_betting import odds_at
    when, prices = odds_at(folder, race_no, which="first")
    return (when, prices) if when else None


def market_snapshot_is_pre_race(folder: Path, race_no: int, snap) -> bool:
    if not snap:
        return False
    when = snap[0]
    try:
        from sportsbet_race_times import RACE_START_TIMES_FILE
        starts = json.loads((folder / RACE_START_TIMES_FILE).read_text(encoding="utf-8"))["races"]
        start = starts[str(race_no)]
        captured = datetime.fromisoformat(when.split("|", 1)[0].replace("Z", "+00:00"))
        if captured.utcoffset() is None:
            captured = captured.replace(tzinfo=SYDNEY)
        if isinstance(start, bool):
            return False
        if isinstance(start, (int, float)):
            start = datetime.fromtimestamp(start, timezone.utc)
        elif isinstance(start, str):
            start = datetime.fromisoformat(start.replace("Z", "+00:00"))
        else:
            return False
        if start.utcoffset() is None or captured >= start:
            return False
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        return False
    return True


def place_odds(folder: Path, race_no: int) -> dict[int, tuple[str, str]]:
    """{馬號: (賽前贏賠, 賽前位賠)}，**同一次捕捉**，所以夾得埋。

    ⚠️ 一定要成對回。之前只回位賠，然後同賽果檔嘅 SP 擺埋一齊顯示 —— 兩個唔同
    時間點。2026-08-10 Dubbo R5 Castlebar Road 由分析時 $20 入水到 SP $4.20，
    於是顯示成「贏 4.20 / 位 5.25」，位賠高過贏賠，睇落似 data 壞。兩個數字各自
    都對，錯喺我把佢哋夾埋當成一對。
    """
    hits = list(folder.glob(f"*Race {race_no} Formguide.md"))
    if not hits:
        return {}
    body = hits[0].read_text(errors="replace")
    starts = [(m.start(), int(m.group(1))) for m in RE_FG_HORSE.finditer(body)]
    out = {}
    for i, (pos, num) in enumerate(starts):
        end = starts[i + 1][0] if i + 1 < len(starts) else len(body)
        m = RE_FG_ODDS.search(body, pos, end)
        if m and m.group(1) != "-" and m.group(2) != "-":
            out[num] = (m.group(1), m.group(2))
    return out


def meeting_lines(folder: Path) -> tuple[str, dict] | None:
    rep = next(iter(folder.glob("*_Reflector_Report.md")), None)
    res = folder / "Race_Results_Reflector.md"
    if not rep or not res.exists():
        return None
    body = rep.read_text(errors="replace")
    labels = {int(n): lab for n, lab in RE_LABEL.findall(body)}
    if not labels:
        return None

    sp: dict[int, dict[int, str]] = {}
    rbody = res.read_text(errors="replace")
    for chunk in re.split(r"^## Race (\d+)\s*$", rbody, flags=re.M)[1:]:
        pass
    parts = re.split(r"^## Race (\d+)\s*$", rbody, flags=re.M)
    for i in range(1, len(parts), 2):
        sp[int(parts[i])] = {int(n): p for _, n, p in RE_SP.findall(parts[i + 1])}

    parts = re.split(r"^## Race (\d+)\s*$", body, flags=re.M)
    # 市場對照：賽前捕捉嘅贏賠 → 開跑 SP。⚠️ 用嘅係**負面**訊號 —— 實測 430 匹
    # 頭兩選，控制賽前賠率之後，「飛起 >10%」喺四個賠率段全部係最差嗰組
    # （≤$3 67% vs 持平 88%；$3–6 42% vs 67%；$6–12 29% vs 53%；>$12 28% vs 43%），
    # 而「入水」唔一定好過持平。所以唔可以講成「市場睇好＝好」。
    market = {"firm": [0, 0], "flat": [0, 0], "drift": [0, 0]}
    hits, counts = [], {"Gold": 0, "Good": 0, "Pass": 0, "1 Hit": 0, "Miss": 0}
    top2_hit = top2_tot = 0
    both_placed: list[int] = []
    gold_direct: list[int] = []
    captured: set[str] = set()
    # ⚠️ 唔用「頭三選入位隻數分佈」。短爪場只派兩位，「三隻」結構上唔可能出現，
    # 所以把派三位同派兩位嘅賽事混入同一個分佈，睇落似我哋差，其實嗰啲場根本
    # 冇第三個位。改用逐匹入位率（可比）同全走空場次（人真正在意嗰件事）。
    top3_hit = top3_tot = 0
    blank: list[int] = []
    for i in range(1, len(parts), 2):
        rno, blk = int(parts[i]), parts[i + 1]
        if rno not in labels:
            continue
        counts[labels[rno]] = counts.get(labels[rno], 0) + 1
        m3, ma = RE_TOP3.search(blk), RE_ACTUAL.search(blk)
        if not m3 or not ma:
            continue
        all3 = [(int(n), nm.strip()) for n, nm in RE_HORSE.findall(m3.group(1))][:3]
        picks = all3[:2]
        actual = {int(n): int(p) for p, n, _ in RE_ACT_ONE.findall(ma.group(1))}
        # 優先用永不覆寫嘅歷史（真正分析時），冇就退回 Formguide 並唔會扮
        # 佢係分析時嘅價。
        snap = earliest_odds(folder, rno)
        po = snap[1] if snap else place_odds(folder, rno)
        if snap:
            captured.add(snap[0].split("|")[0][:16].replace("T", " "))
        fs = field_size(folder, rno)
        pays = places_paid(fs)
        top2_tot += len(picks)
        # ⚠️ 「兩隻都入位」要**直接計**，唔可以讀 Good 標籤。五個評級係互斥嘅，
        # Gold 蓋過 Good，所以一場兩隻都入位而又捉齊三甲嘅賽事只會標 Gold ——
        # 讀標籤嘅話 2026-08-09 會報 4/38，真實係 8/38，少報一半。
        placed = lambda num: (actual.get(num) is not None
                              and actual[num] <= pays)  # noqa: E731
        if len(picks) == 2 and all(placed(p[0]) for p in picks):
            both_placed.append(rno)
        # ⚠️ 捉齊三甲同兩隻都入位**各自獨立計**，一場可以同時算入兩邊。
        # 覆盤報告嗰個 `exclusive_label` 係 backtest 共用嘅尺，Gold 蓋過 Good；
        # 呢度係展示用，Kelvin 明確要兩樣都標。所以兩個數字唔可以同 backtest
        # 嘅 Good 並排比較 —— 定義唔同。
        top3_actual = {n for n, p in actual.items() if p <= 3}
        ms = RE_SHORTLIST.search(blk)
        p4 = {int(n) for n, _ in RE_HORSE.findall(ms.group(1))[:4]} if ms \
            else {p[0] for p in all3}
        if len(top3_actual) == 3 and top3_actual <= p4:
            gold_direct.append(rno)
        n_hit = sum(1 for p in all3 if placed(p[0]))
        top3_hit += n_hit
        top3_tot += len(all3)
        if n_hit == 0:
            blank.append(rno)
        market_snap = snap if market_snapshot_is_pre_race(folder, rno, snap) else None
        for num, _nm in picks:
            pre, s = (market_snap[1].get(num) if market_snap else None), sp.get(rno, {}).get(num)
            if not pre or not s:
                continue
            try:
                pw, spv = float(pre[0]), float(s)
            except ValueError:
                continue
            move = (spv - pw) / max(pw, 0.01)
            bucket = "drift" if move > 0.10 else "firm" if move < -0.10 else "flat"
            market[bucket][0] += 1
            market[bucket][1] += 1 if placed(num) else 0

        for idx, (num, name) in enumerate(picks, start=1):
            pos = actual.get(num)
            # ⚠️ 入位 = 名次喺派彩範圍內，唔係一律頭三。
            if pos is None or pos > pays:
                continue
            top2_hit += 1
            win_sp = sp.get(rno, {}).get(num)
            pre = po.get(num)
            bits = []
            if pre:
                bits.append(f"W{pre[0]}/P{pre[1]}")
            # SP 只喺市場真係大幅移動（±25%）先出 —— 否則每行都長，而唔移動嗰陣
            # SP 同賽前贏賠差唔多，冇資訊量。
            if win_sp:
                try:
                    moved = not pre or abs(float(win_sp) - float(pre[0])) \
                        / max(float(pre[0]), 0.01) > 0.25
                except ValueError:
                    moved = True
                if moved:
                    bits.append(f"SP{win_sp}")
                elif not pre:
                    bits.append(f"SP{win_sp}")
            tag = f" ({fs}匹{pays}位)" if pays != 3 else ""
            short = {1: "冠", 2: "亞", 3: "季"}.get(pos, "")
            price = " ".join(bits)
            # ⚠️ 唔用固定寬度 padding —— 手機上會撐到超出螢幕闊度然後亂 wrap，
            # 賠率被推落下一行單獨出現（實測 iPhone 截圖）。改成短標籤 + 斜線價。
            hits.append(f"R{rno} {PICK[idx]}{name[:22]} {short}"
                        + (f" {price}" if price else "") + tag)
    venue = folder.name[11:].rsplit(" Race", 1)[0]
    pct = 100 * top2_hit / max(top2_tot, 1)
    n = len(labels)
    gold_races = sorted(gold_direct)
    good_races = sorted(both_placed)
    def _rs(rr):
        return " ".join("R" + str(x) for x in rr)

    head = [
        f"━━ {venue} · {n} 場 ━━",
        f"捉齊三甲 {len(gold_races)}/{n}（{100*len(gold_races)/n:.0f}%）"
        + (f" · {_rs(gold_races)}" if gold_races else ""),
        f"兩選皆入位 {len(good_races)}/{n}（{100*len(good_races)/n:.0f}%）"
        + (f" · {_rs(good_races)}" if good_races else ""),
        f"入位率 兩選 {top2_hit}/{top2_tot}（{100*top2_hit/max(top2_tot,1):.0f}%）",
        f"　　　 三選 {top3_hit}/{top3_tot}（{100*top3_hit/max(top3_tot,1):.0f}%）",
        f"全走空 {len(blank)}" + (f" · {_rs(blank)}" if blank else ""),
    ] + ([f"賠率捕捉於 {sorted(captured)[0]}"] if len(captured) == 1
         else [f"賠率捕捉於 {sorted(captured)[0]}–{sorted(captured)[-1]}"]
         if captured else [])
    # ⚠️ 一行圖例代替逐行重複「首選／次選／贏／位」。唔講清楚嘅話 `4.60/1.67`
    # 睇唔出邊個係贏賠邊個係位賠。
    body = (["", "入位馬匹"] + hits) if hits else ["", "（今場頭兩選冇入位）"]
    text = "\n".join(head + body)
    return text, {"races": n, "top2_hit": top2_hit, "top2_tot": top2_tot,
                  "gold_races": len(gold_races), "good_races": len(good_races),
                  "top3_hit": top3_hit, "top3_tot": top3_tot,
                  "blank": len(blank),
                  **{f"mk_{k}_{i}": v[i] for k, v in market.items()
                     for i in (0, 1)}}


def build(day: str) -> str | None:
    from wongchoi_paths import AU_RACING  # noqa: PLC0415

    folders = sorted((Path(AU_RACING) / "Archive").glob(f"{day} *"))
    blocks, tot = [], {}
    scored = []
    for f in folders:
        got = meeting_lines(f)
        if not got:
            continue
        text, c = got
        # 好嘅馬場排前面 —— 手機上一眼就見到今日邊度準、邊度唔準。
        rate = (c.get("gold_races", 0) + c.get("good_races", 0)) / max(c.get("races", 1), 1)
        scored.append((rate, c.get("top2_hit", 0) / max(c.get("top2_tot", 1), 1), text))
        for k, v in c.items():
            tot[k] = tot.get(k, 0) + v
    blocks = [t for _, _, t in sorted(scored, key=lambda x: (-x[0], -x[1]))]
    if not blocks:
        return None
    races = tot.get("races", 0)
    g, gd = tot.get("gold_races", 0), tot.get("good_races", 0)
    hit, tot2 = tot.get("top2_hit", 0), tot.get("top2_tot", 0)
    hit3, tot3 = tot.get("top3_hit", 0), tot.get("top3_tot", 0)
    head = "\n".join([
        f"🏇 覆盤 {day}",
        f"{len(blocks)} 個馬場 · {races} 場",
        "",
        f"捉齊三甲 {g}/{races}（{100*g/max(races,1):.0f}%）",
        "　頭四選包住實際前三名",
        f"兩選皆入位 {gd}/{races}（{100*gd/max(races,1):.0f}%）",
        "　首選次選都跑入派彩位",
        f"入位率 兩選 {hit}/{tot2}（{100*hit/max(tot2,1):.0f}%）",
        f"　　　 三選 {hit3}/{tot3}（{100*hit3/max(tot3,1):.0f}%）",
        f"全走空 {tot.get('blank', 0)}/{races}",
        "　頭三選一隻都冇入位",
        "",
        "市場對照（賽前贏賠 → 開跑 SP）",
    ] + [
        f"　{lab} {tot.get(f'mk_{k}_0', 0)} 匹 · 入位 "
        f"{tot.get(f'mk_{k}_1', 0)}/{tot.get(f'mk_{k}_0', 0)}"
        + (f"（{100*tot.get(f'mk_{k}_1',0)/tot[f'mk_{k}_0']:.0f}%）"
           if tot.get(f"mk_{k}_0") else "")
        for k, lab in (("firm", "入水"), ("flat", "持平"), ("drift", "飛起"))
        if tot.get(f"mk_{k}_0")
    ] + [
        "　飛起＝市場離棄，歷史上入位率最低",
        "",
        "讀法 ①首選 ②次選 · 名次",
        "　W/P＝我哋捕捉嗰刻嘅 贏/位賠（時間見各馬場）",
        "　SP＝開跑贏賠，市場大幅變動才出",
    ])
    return head + "\n\n" + "\n\n".join(blocks)


def main() -> int:
    day = sys.argv[1] if len(sys.argv) > 1 else None
    if not day:
        from wongchoi_paths import AU_RACING  # noqa: PLC0415
        reps = sorted((Path(AU_RACING) / "Archive").glob("*/*_Reflector_Report.md"),
                      key=lambda p: p.stat().st_mtime, reverse=True)
        if not reps:
            print("冇覆盤報告")
            return 1
        day = reps[0].parent.name[:10]
    text = build(day)
    if not text:
        print(f"{day} 冇覆盤報告")
        return 1
    print(text)
    if "--send" in sys.argv:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import au_notify
        # 覆盤係內容 —— Kelvin + Heison（同排程一樣）。
        print("\n送出：", au_notify.push(text, audience="content") or "冇配置出口")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
    raise SystemExit(main())
