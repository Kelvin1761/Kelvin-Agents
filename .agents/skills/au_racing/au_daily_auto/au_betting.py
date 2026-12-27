#!/usr/bin/env python3
"""Kelvin 嘅落注策略 —— 選注、更新、結算。

規則（2026-08-12 Kelvin 定）：
  * 只考慮頭兩選。
  * 賠率細過 `MIN_ODDS` 嘅唔落（唔要短賠）。
  * 兩隻都合格嗰陣：其中一隻超過 `SPREAD_ODDS` 就兩隻都落；兩隻都喺
    `MIN_ODDS`–`SPREAD_ODDS` 之間就只落首選。
  * 一隻合格就落一隻，冇合格就唔落。

⚠️ **位注**（Kelvin 2026-08-12 確認）。門檻同分水都套落**位賠**，唔係贏賠。
Sportsbet 係固定賠率，所以落注嗰刻嘅位賠就係派彩價 —— 結算精確，唔使官方位置派彩。
入位嘅定義跟真實派彩：8 匹或以上派三位、5–7 匹派兩位、4 匹或以下淨係贏。

⚠️ 平注（每注 1 個單位）。呢個係刻意：注碼一變就唔係測「揀馬準唔準」，而係測
「注碼分配」，兩件事混埋一齊就分唔清邊個帶來收益。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

MIN_ODDS = 2.0      # 位賠低過呢個唔落
SPREAD_ODDS = 3.0   # 兩隻都落嘅前提：至少一隻位賠高過呢個
STAKE = 1.0
MODE = "place"      # ⚠️ 位注。改成 "win" 就係贏注 —— 但實測位注好 9pp。
# 差少少就夠門檻嘅，列做「留意」。呢批係最有機會喺開跑前浮上 2.0 變成一注嘅，
# 所以晚更同早更兩張都要出 —— 唔出嘅話你要自己逐場翻賠率。
# 邊界同 MIN_ODDS 一樣取包含（1.85 本身算入），免得 1.85 呢個常見價位跌出兩邊。
WATCH_LOW = 1.85

RE_LABEL = re.compile(r"^## Race (\d+)\s*$\n- Performance label", re.M)
RE_TOP3 = re.compile(r"^- Model Top 3: (.+)$", re.M)
RE_HORSE = re.compile(r"#(\d+)\s+([^,#]+?)(?=,|$)")
RE_SP = re.compile(r"^(\d+)(?:st|nd|rd|th):\s*#(\d+)\s+.*?SP\$([\d.]+)", re.M)
# 完成名次唔可以靠 RE_SP：賽果檔有啲完成馬冇 SP（例：`9th: #8 Can't Touch This (7.03L)`），
# 以前因此當咗「遲退出」退注（08-12→11-23 有 2 注，兩注都跑輸，令 ROI 報好咗少少）。
RE_FINISH = re.compile(r"^(\d+)(?:st|nd|rd|th):\s*#(\d+)\b", re.M)
RE_RANK = re.compile(r"^\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*([^|]+?)\s*\|", re.M)


def watch(picks: list[tuple[int, str, float]]) -> list[tuple[int, str, float]]:
    """差少少就夠門檻 —— `WATCH_LOW` ≤ 賠率 < `MIN_ODDS`。

    ⚠️ 只睇頭兩選，同落注一樣。一隻第三選就算喺呢個區間都唔關事，因為佢無論
    賠率點都唔會變成一注。
    """
    return [p for p in picks[:2] if WATCH_LOW <= p[2] < MIN_ODDS]


def decide(picks: list[tuple[int, str, float]]) -> list[tuple[int, str, float]]:
    """[(馬號, 馬名, 賠率)]（已按排名排好）→ 應該落注嗰啲。"""
    ok = [p for p in picks[:2] if p[2] >= MIN_ODDS]
    if len(ok) < 2:
        return ok
    if max(p[2] for p in ok) > SPREAD_ODDS:
        return ok
    return ok[:1]          # 兩隻都係中短賠 —— 只落首選


def top_two(folder: Path, race_no: int) -> list[tuple[int, str]]:
    """由分析檔嘅排名表讀頭兩選。"""
    f = folder / f"Race_{race_no}_Auto_Analysis.md"
    if not f.exists():
        return []
    body = f.read_text(errors="replace")
    return parse_top_two(body)


def parse_top_two(body: str) -> list[tuple[int, str]]:
    """由分析內容讀頭兩選；封存快照可直接用核實過嘅內容。"""
    i = body.find("全場綜合戰力排名")
    if i < 0:
        return []
    rows = RE_RANK.findall(body[i:i + 4000])[:2]
    return [(int(n), nm.strip()) for _r, n, nm in rows]


def official_top_two(folder: Path, race_no: int) -> list[tuple[int, str]]:
    """正式排名頭兩選（落注用）：有效混合收據 → 收據名次；冇 → 照 `top_two`（分析檔，純引擎）。
    紙上／前向測試要純引擎，繼續叫 `top_two`。"""
    shared = str(Path(__file__).resolve().parents[2] / "shared_racing" / "scripts")
    if shared not in sys.path:
        sys.path.insert(0, shared)
    import blend_receipt  # noqa: PLC0415
    if not blend_receipt.has_receipts(folder):
        return top_two(folder, race_no)
    picks = blend_receipt.official_picks(folder, race_no, 2)
    return top_two(folder, race_no) if picks is None else [(n, name) for _r, n, name in picks]


def odds_at(folder: Path, race_no: int, which: str = "first") -> tuple[str, dict]:
    """`first` = 最早捕捉（晚更分析時）；`last` = 最新捕捉（早更）。"""
    try:
        hist = json.loads((folder / "odds_history.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "", {}
    snaps = hist.get(str(race_no)) or {}
    if not snaps:
        return "", {}
    # ⚠️ 跳過馬號唔喺出賽名單嘅快照（入錯場嘅硬證據，odds_quality.outside_field）。
    # 2026-11-21：raceId 亂序令早更快照入錯場，張單印咗另一場嘅價、ROI 用錯價結算。
    from odds_quality import field_numbers, outside_field  # noqa: PLC0415
    field = field_numbers(folder, race_no)
    keys = [k for k in sorted(snaps) if not outside_field(snaps[k], field)]
    if not keys:
        return "", {}
    when = keys[0 if which == "first" else -1]
    return when, {int(k): v for k, v in snaps[when].items()}


def race_bets(folder: Path, race_no: int, which: str = "first"):
    """回 (捕捉時間, 頭兩選同其位賠, 應該落嗰啲)。

    ⚠️ 用**位賠**做篩選 —— 門檻 2.0 同分水 3.0 都係位賠。用贏賠篩會揀出完全
    唔同嘅一批馬（位賠 ≥2 大約等於贏賠 ≥5–6）。
    """
    when, prices = odds_at(folder, race_no, which)
    idx = 0 if MODE == "win" else 1
    picks = []
    for num, name in official_top_two(folder, race_no):
        p = prices.get(num)
        try:
            odds = float(p[idx]) if p else None
        except (TypeError, ValueError):
            odds = None
        if odds:
            picks.append((num, name, odds))
    return when, picks, decide(picks)


# 一個 snapshot key 係 `2026-09-04T10:12:25|morning-rebuild`。個 tag 就係當日
# 早更到底跑咗未嘅權威證據 —— 2026-08-27 至 08-29 三日，control plane 將 10:00
# 嗰程當 `duplicate_skipped` 靜靜跳過（`heal()` 霸咗個 slot，已修），於是「落注單
# （當朝定價）」出嘅其實係前一晚嘅價，而張單上面睇唔出。實測嗰三日 5.5% 注落咗
# 喺冇出賽嘅馬（有早更嘅日子只係 1.5%）。
MORNING_TAGS = ("morning-refresh", "morning-rebuild")


def snapshot_tag(when: str) -> str:
    return when.partition("|")[2] or "unknown"


def is_morning(when: str) -> bool:
    return snapshot_tag(when) in MORNING_TAGS


def meeting_bets(folder: Path, which: str = "first"):
    out, when_seen, tags = [], set(), set()
    races = sorted(int(m.group(1)) for m in
                   (re.search(r"Race_(\d+)_", f.name)
                    for f in folder.glob("Race_*_Auto_Analysis.md")) if m)
    for rno in races:
        when, picks, bets = race_bets(folder, rno, which)
        if when:
            when_seen.add(when.split("|")[0][:16].replace("T", " "))
            tags.add(snapshot_tag(when))
        out.append({"race": rno, "picks": picks, "bets": bets,
                    "watch": watch(picks)})
    return out, sorted(when_seen), sorted(tags)


def _venue(name: str) -> str:
    return re.sub(r"\s+Race\s+[\d\-]+$", "", name[11:]).strip()


def _is_incomplete_meeting(folder: Path) -> bool:
    """失敗／未完成嘅場次（有 `.analysis_pending` 或少於 `Race 1-N` 評分檔）唔准出單。"""
    if (folder / ".analysis_pending").exists():
        return True
    match = re.search(r" Race 1-(\d+)$", folder.name)
    if match:
        expected = int(match.group(1))
        scored = {
            int(m.group(1))
            for f in folder.glob("Race_*_Auto_Analysis.md")
            if (m := re.search(r"Race_(\d+)_", f.name))
        }
        if len(scored) < expected:
            return True
    return False


def _folders(day: str):
    from wongchoi_paths import AU_RACING  # noqa: PLC0415

    root = Path(AU_RACING)
    seen = {}
    for base in (root, root / "Archive"):
        for d in base.glob(f"{day} *"):
            if d.is_dir() and not (d / ".analysis_pending").exists():
                seen.setdefault(d.name, d)
    return [seen[k] for k in sorted(seen)]


def bet_list(day: str, which: str = "first", *, exclude_meetings: set[str] | None = None) -> str | None:
    """落注單。`which='last'` = 早更更新版。"""
    excluded = {str(x).strip() for x in (exclude_meetings or ()) if x}
    excluded_venues = {
        re.sub(r"[^a-z0-9]", "", _venue(name).lower())
        for name in excluded
        if name.startswith(day)
    }
    blocks, n_bets, n_watch, when_all, tag_all = [], 0, 0, set(), set()
    for folder in _folders(day):
        if _is_incomplete_meeting(folder):
            continue
        venue_key = re.sub(r"[^a-z0-9]", "", _venue(folder.name).lower())
        if folder.name in excluded or venue_key in excluded_venues:
            continue
        rows, whens, tags = meeting_bets(folder, which)
        when_all.update(whens)
        tag_all.update(tags)
        lines = []
        for r in rows:
            if not (r["bets"] or r["watch"]):
                continue
            for num, name, odds in r["bets"]:
                rank = "①" if (r["picks"] and r["picks"][0][0] == num) else "②"
                lines.append(f"R{r['race']} {rank}#{num} {name} @{odds:g}")
                n_bets += 1
            for num, name, odds in r["watch"]:
                rank = "①" if (r["picks"] and r["picks"][0][0] == num) else "②"
                n_watch += 1
                lines.append(f"R{r['race']} 👀{rank}#{num} {name} @{odds:g}"
                             f"（差 {MIN_ODDS - odds:.2f}）")
        # ⚠️ 有「留意」嘅賽事唔可以又出現喺「唔落」—— 同一場喺兩行出現會令人以為
        # 系統自己都唔清楚。
        skipped = [r["race"] for r in rows
                   if r["picks"] and not r["bets"] and not r["watch"]]
        head = f"━━ {_venue(folder.name)} ━━"
        body = lines or ["（今場冇符合條件）"]
        if skipped:
            body = body + [f"唔落：R{' R'.join(map(str, skipped))}（賠率太短）"]
        blocks.append("\n".join([head] + body))
    if not n_bets and not n_watch and not blocks:
        return None
    # ⚠️ 晚更嗰張係**觀察名單**，唔係落注單。Kelvin 2026-08-12 決定當朝落 ——
    # 前一晚落注等於喺唔知最終出賽名單之下鎖死價格，而退出馬會改變成場賽事嘅
    # 形勢。所以晚更嗰張要明確講「唔好落」，唔可以睇落似一張可以照抄嘅單。
    # Kelvin 2026-11-24：轉做紙上盤（EXP-20261124-23）—— 08-12→11-23 2,379 注 ROI −22.3%，每個賠率段、
    # 每個月、metro／非 metro 實際入位率都低過價錢隱含 7–10pp。照揀照結算照上 ROI 板，但唔再叫人落真錢。
    tag = "紙上位注（當朝定價）" if which == "last" else "觀察名單"
    # 張單自己要講得出啲價幾時捕捉 —— 「當朝定價」呢個標題喺早更冇跑到嗰陣係
    # 錯嘅，而張單上面本身睇唔出分別。
    stale = sorted(x for x in tag_all if x not in MORNING_TAGS)
    if which == "last" and stale:
        tag = "紙上位注（⚠️ 用緊前一晚嘅價）"
    head = "\n".join([
        f"📝 {tag} {day}",
        f"{n_bets} 注 · 平注 · 只落{'贏' if MODE == 'win' else '位'}"
        + (f" · 👀 {n_watch} 隻差少少" if n_watch else ""),
        f"規則：頭兩選、{'贏' if MODE == 'win' else '位'}賠 ≥{MIN_ODDS:g}；"
        f"兩隻都合格但都低過 {SPREAD_ODDS:g} 就只落首選",
        ("⚠️ 呢張只係觀察 —— 唔好落，等當朝定價"
         if which == "first" else
         "⚠️ 紙上盤：實測 ROI 一直為負（揀中率低過價錢隱含），唔建議落真錢；成績睇 ROI 板"),
        f"👀 ＝ 位賠 {WATCH_LOW:g}–{MIN_ODDS:g}，浮上 {MIN_ODDS:g} 就變一注",
    ] + ([f"賠率取自 {sorted(when_all)[0]}"] if when_all else [])
      + ([f"⚠️ 早更未跑到（快照：{'、'.join(stale)}）—— 呢啲係前一晚嘅價，"
          "退出名單未更新；實測嗰啲日子 5.5% 注落咗喺冇出賽嘅馬"]
         if which == "last" and stale else []))
    return head + "\n\n" + "\n\n".join(blocks)


# 退出馬扣減（EXP-20261104-10 揸到）：落注之後先退出嘅馬，Sportsbet 定額注中咗要按佢扣減派彩。
# 真實扣減表冇喺 repo，用近似 = 退出馬隱含機率（位注：1/位賠 ÷ 派位數），上限 75%，
# 報告標明係估算。唔扣嘅話，有遲退出嘅場次 ROI 會報好過實際（研究入面令早價 value 注假 +18%）。
DEDUCTION_CAP = 0.75


def scratch_deduction(prices: dict, finished: dict, places: int) -> float:
    """落注嗰刻價表入面、但賽果冇嘅馬 = 遲退出 → 位注派彩扣減比例（0–DEDUCTION_CAP）。"""
    idx = 0 if MODE == "win" else 1
    total = 0.0
    for num, p in prices.items():
        if num in finished:
            continue
        try:
            odds = float(p[idx])
        except (TypeError, ValueError, IndexError):
            continue
        if odds > 1.0:
            total += 1.0 / odds
    return min(DEDUCTION_CAP, total / max(1, places))


def settle_data(day: str) -> dict | None:
    # ⚠️ 用 `last`（當朝）嘅價結算 —— 因為落注時機係當朝。用晚更價結算會報一個
    # 你實際上冇落到嘅價。

    """結算數字（全日同逐個馬場）。⚠️ 用賽果檔嘅 SP，所以係精確嘅。冇注 = None。"""
    rows, tot_stake, tot_ret = [], 0.0, 0.0
    refunds, unsettled, stale_tags, deducted = [], [], set(), []
    for folder in _folders(day):
        res = folder / "Race_Results_Reflector.md"
        if not res.exists():
            continue
        body = res.read_text(errors="replace")
        parts = re.split(r"^## Race (\d+)\s*$", body, flags=re.M)
        sp, finish = {}, {}
        for i in range(1, len(parts), 2):
            rno = int(parts[i])
            sp[rno] = {int(n): float(p) for _pos, n, p in RE_SP.findall(parts[i + 1])}
            finish[rno] = {int(n): int(pos) for pos, n in RE_FINISH.findall(parts[i + 1])}
        m_stake = m_ret = 0.0
        hits, bets = [], []
        import au_reflect_notify as _R
        race_rows, _whens, tags = meeting_bets(folder, "last")
        stale_tags |= {x for x in tags if x not in MORNING_TAGS}
        for r in race_rows:
            pays = _R.places_paid(_R.field_size(folder, r["race"]))
            placings = finish.get(r["race"]) or {}
            ded = scratch_deduction(odds_at(folder, r["race"], "last")[1], placings, pays) \
                if placings and MODE != "win" else 0.0
            for num, name, odds in r["bets"]:
                # ⚠️ 賽果檔冇呢隻馬 ≠ 佢跑輸咗。兩個成因要分開，因為一個要退錢，
                # 另一個係我哋唔知結果：
                #   * 場次有賽果、但個號碼唔喺入面 = **遲退出**（早更之後先退）。
                #     Sportsbet 固定賠率遇退出係**退注**，唔可以當輸一個單位。
                #   * 場次根本冇賽果 = 抽取未到／斷咗，呢注仲未結得。
                # 2026-08-13→09-04 實測：452 注入面 11 注係退出馬，全部當咗輸，
                # 令個 ROI 報衰咗 2.0pp（−19.5% 其實係 −17.5%）。
                if not placings:
                    unsettled.append((r["race"], name))
                    continue
                fin = placings.get(num)
                if fin is None:
                    refunds.append((r["race"], name))
                    continue
                m_stake += STAKE
                bets.append((r["race"], name, odds))
                hit = (fin == 1) if MODE == "win" else 1 <= fin <= pays   # 名次 0 唔當上名
                if hit:
                    # ⚠️ 派彩用**落注嗰刻捕捉嘅位賠**（固定賠率），唔係 SP。
                    got = sp.get(r["race"], {}).get(num, odds) if MODE == "win" \
                        else 1.0 + (odds - 1.0) * (1.0 - ded)
                    if ded:
                        deducted.append((r["race"], name, ded))
                    m_ret += STAKE * got
                    hits.append((r["race"], name, got, fin))
        if not m_stake:
            continue
        tot_stake += m_stake
        tot_ret += m_ret
        rows.append({"venue": _venue(folder.name), "stake": m_stake,
                     "ret": m_ret, "hits": hits, "bets": bets})
    if not tot_stake:
        return None
    return {"rows": rows, "stake": tot_stake, "ret": tot_ret, "refunds": refunds,
            "unsettled": unsettled, "deducted": deducted, "stale_tags": stale_tags,
            "hits": sum(len(r["hits"]) for r in rows)}


# 統一 ROI 板（wongchoi_roi）：AU 落注策略由 2026-08-12 開始（Kelvin 定規則嗰日）。
ROI_SINCE = "2026-08-12"
ROI_REFRESH_DAYS = 7  # 最近幾日每次都重算 —— 遲到嘅賽果會改到嗰日嘅數


def roi_row(day: str) -> dict:
    """一日嘅統一 ROI 格：注數、中、本金、盈虧（單位）。冇注 = 全 0。"""
    data = settle_data(day)
    if not data:
        return {"bets": 0, "hits": 0, "stake": 0.0, "pnl": 0.0}
    return {"bets": int(round(data["stake"] / STAKE)), "hits": data["hits"],
            "stake": data["stake"], "pnl": data["ret"] - data["stake"]}


def record_roi(day: str, path=None) -> dict:
    """將 `day` 寫入統一 ROI ledger，順手補返 ledger 未有嘅舊日子。

    第一次跑會由 ROI_SINCE 補到 `day`（每日讀一次賽果檔，大約一分鐘內）；
    之後只重算最近 ROI_REFRESH_DAYS 日同未見過嘅日子。
    """
    shared = Path(__file__).resolve().parents[2] / "shared_racing" / "scripts"
    if str(shared) not in sys.path:
        sys.path.insert(0, str(shared))
    import wongchoi_roi  # noqa: PLC0415
    from datetime import date as _date, timedelta as _td  # noqa: PLC0415

    end = _date.fromisoformat(day)
    known = wongchoi_roi.known_days("au", path)
    fresh = {(end - _td(days=i)).isoformat() for i in range(ROI_REFRESH_DAYS)}
    todo, cur = {}, _date.fromisoformat(ROI_SINCE)
    while cur <= end:
        key = cur.isoformat()
        if key not in known or key in fresh:
            todo[key] = roi_row(key)
        cur += _td(days=1)
    return wongchoi_roi.record_days("au", todo, day=day, since=ROI_SINCE,
                                    path=path, merge=True)


def settle(day: str) -> str | None:
    """結算訊息（逐個馬場明細）。Telegram 而家發統一 ROI 板，呢個留畀 CLI／覆核用。"""
    data = settle_data(day)
    if not data:
        return None
    rows, tot_stake, tot_ret = data["rows"], data["stake"], data["ret"]
    refunds, unsettled = data["refunds"], data["unsettled"]
    deducted, stale_tags = data["deducted"], data["stale_tags"]

    def roi(r, s):
        return 100 * (r - s) / s

    out = [f"📊 落注結算 {day}",
           f"{int(tot_stake)} 注 · 中 {sum(len(r['hits']) for r in rows)} · "
           f"回收 {tot_ret:.2f} 單位",
           f"全日 ROI {roi(tot_ret, tot_stake):+.1f}%"]
    if refunds:
        out.append(f"↩️ {len(refunds)} 注退回（賽前退出，唔計入 ROI）："
                   + "、".join(f"R{a} {b}" for a, b in refunds[:4])
                   + ("…" if len(refunds) > 4 else ""))
    if unsettled:
        out.append(f"⏳ {len(unsettled)} 注仲未有賽果，未計入")
    if deducted:
        out.append(f"✂️ {len(deducted)} 注中咗但有遲退出馬，派彩已扣減（估算）："
                   + "、".join(f"R{a} {b} −{100 * c:.0f}%" for a, b, c in deducted[:4])
                   + ("…" if len(deducted) > 4 else ""))
    if stale_tags:
        out.append(f"⚠️ 部分場次用緊非早更快照（{'、'.join(sorted(stale_tags))}）"
                   " —— 即係話呢批注嘅價其實係前一晚嘅")
    out.append("")
    for r in sorted(rows, key=lambda x: -roi(x["ret"], x["stake"])):
        out.append(f"━━ {r['venue']} ━━")
        out.append(f"{int(r['stake'])} 注 · 中 {len(r['hits'])} · "
                   f"ROI {roi(r['ret'], r['stake']):+.1f}%")
        for rno, name, got, fin in r["hits"]:
            place = {1: "冠", 2: "亞", 3: "季"}.get(fin, str(fin))
            out.append(f"  ✅ R{rno} {name} {place} @{got:g}")
        won = {(h[0], h[1]) for h in r["hits"]}
        miss = [b for b in r["bets"] if (b[0], b[1]) not in won]
        if miss:
            out.append("  ❌ " + "、".join(f"R{a} {b}" for a, b, _c in miss[:6])
                       + ("…" if len(miss) > 6 else ""))
        out.append("")
    return "\n".join(out).rstrip()


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "list"
    day = sys.argv[2] if len(sys.argv) > 2 else None
    sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
    if not day:
        print("要 <mode> <YYYY-MM-DD>")
        return 2
    text = ({"list": lambda d: bet_list(d, "first"),
             "update": lambda d: bet_list(d, "last"),
             "settle": settle}[mode])(day)
    print(text or "（冇嘢好報）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
