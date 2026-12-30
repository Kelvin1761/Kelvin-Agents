"""Render the operator's current one-page summary using aggregate evidence only."""

import csv
import json
from pathlib import Path

from remote import START, END

LABEL = {
    "stability": ("近績、穩定性", "近六仗名次、輸距、波幅及部分獎金"),
    "preparation": ("試閘備戰", "距上次試閘日數、部分名次及輸距。欠逐駒試閘時間"),
    "jockey_trainer": ("騎練", "上次騎師、練馬師同本駒往績。欠完整當日配搭"),
    "class_weight": ("班次、負磅", "上仗班次、獎金、負磅、部分 HC"),
    "track": ("場地、地況", "最近參賽場地及濕地往績。欠完整生涯紀錄"),
    "form_line": ("賽績線", "上三仗已見對手，之後已知名次"),
    "race_shape": ("檔位、走位", "舊檔、沿途及四百米走位"),
    "distance": ("路程", "上仗途程、曾上名嘅最長途程"),
    "pace_perf": ("速度背景", "部分頭馬全程時間及場級末段；八月前無合時輸入"),
    "sectional": ("逐駒段速", "末三段各 200 米實測；由 ausec 負責"),
    "joint": ("八維總臂", "合併首八項，各組原分按登記比重合計"),
}


def render(folder, progress):
    def read(name):
        return json.loads((folder / name).read_text())

    def mobile(name):
        with (folder / name).open() as f:
            rows = list(csv.DictReader(f))
        return tuple(sum(int(r[k]) for r in rows) for k in ("starts", "three_cells"))

    full = (folder / "power.json").is_file()
    p = read("power.json" if full else "power-progress.json")
    power = p.get("by_dimension", {})
    data = read("cohorts.json")
    census = read("audit.json")
    old = census["before_dev"]
    panel = read("panel_audit.json")["groups"]
    info = read("predev_cards_audit.json")
    lines = [
        "# 澳洲馬嘅歷史賽果，邊啲維度驗得到？",
        "",
        f"**八組有八月前訓練資料。** 純引擎主判有 90 個計分日，2pp 共同功效有 {sum(r['verdict'] == 'PASS' for r in p['runs'])}/5 個種子過關。混合底有 30 個計分日，用作安全關。獨立單維各比現行分同「只用八月後訓練」，總臂比現行分。全族 Holm 有 19 個比較位置。",
        "",
    ]
    if (folder / "decision.json").exists():
        decision = read("decision.json")
        results = decision.get("results", {})
        passed = [k for k, v in results.items() if v["research_screen_met"]]
        lines.append(
            f"**真比較完成**　{len(results)} 個合資格比較，{len(passed)} 個達到「值得再驗」。"
            + ("包括 " + "、".join(passed) + "。" if passed else "")
        )
    else:
        lines.append(
            f"**真比較進度**　{len(power)}/10 組完成資料及功效檢查，{len(progress.get('completed_forecasts', []))} 組完成 110 日預測，{len(progress.get('completed_contrasts', []))} 個比較完成所有把尺。全族判決待齊。"
        )
    lines += [
        "",
        "兩個「舊場」欄都只計 8 月 5 日前舉行嘅賽事。各欄係截至嗰日開始，已有舊特徵兼已知名次嘅場數。dev 欄至少一匹有輸入，各行唔可以相加。種子至少 3/5 先開臂。",
        "",
        "| 維度 | 可用舊資料 | 最早可用 | 8/5 舊場 | 11/23 舊場 | dev 有輸入 | 功效 |",
        "|---|---|---|---:|---:|---:|---|",
    ]
    for key, (name, desc) in LABEL.items():
        counts = data["predev_training"][key]
        if key == "joint":
            dev = data["joint_dev_races"]
            first = min(v["earliest"] for v in panel["historical"].values() if v["earliest"])
        else:
            dev = panel["dev"][key]["races"]
            first = panel["historical"][key]["earliest"] or panel["dev"][key]["earliest"]
        arm = power.get(key)
        state = "另單" if key == "sectional" else "冇舊樣本" if key == "pace_perf" else "待計"
        if arm and arm["runs"]:
            wins = sum(x["verdict"] == "PASS" for x in arm["runs"])
            state = f"{wins}/5 " + ("開" if wins >= 3 else "停")
        lines.append(
            f"| {name} | {desc} | {first or '—'} | {counts[START]['races']:,} | {counts[END]['races']:,} | {dev:,} | {state} |"
        )
    direct = read("direct-results.json")
    survival = census["raw_form_survival"]
    placed = survival["placed"]
    other = survival["unplaced"]
    a, b = mobile("mobile_monthly.csv")
    later, good = mobile("mobile_monthly_retrospective.csv")
    splits = data["observed_individual_splits"]
    lower = data["dated_form_only_prior_and_label"][START]
    lines += [
        "",
        f"**幾多舊場真係齊馬？** 直接賽果喺 8/1 前有 {direct['2026-08-01']['raw_races']:,} 場，8/5 前有 {direct[START]['raw_races']:,} 場。加馬簿後可回望 {old['races']:,} 場、{old['runners']:,} 馬次，只得 {old['explicit_complete']:,} 場名次齊 1 至 N，{old['single_seen_runner']:,} 場只見一匹。前三馬後來重見於馬簿有 {placed['also_in_formguide'] / placed['raw_runners']:.1%}，其他馬 {other['also_in_formguide'] / other['raw_runners']:.1%}。只信有日期馬簿嘅特徵及標籤，開窗有 {lower['races']:,} 場、{lower['runners']:,} 馬次。完整場同可場內比較場數分開列。",
        "",
        f"**段速有幾多？** 全期約 84,000 係任務提供嘅估計。2,058 份手機頁只盤點 dev 截止日或之前嘅舊仗，有 {later:,} 個獨立馬仗，{good:,} 個同一筆齊 400m、200m、Fnsh。限當時已抓到嘅頁，三格齊係 {b:,}/{a:,}；再同正式馬仗配對剩 {splits['runners']:,} 馬次。後抓頁只可做盤點。",
        "",
        f"**可以重現當年分數嗎？** 八月前 94 個賽日／場地有 0 份合資格賽前封存。用前一日或更早嘅排位表，可以重算 {info['files']['card_rebuilt_races']:,} 場、{info['features']['card/pace_map_score']['rebuilt']:,} 匹嘅檔位分；另有 9 匹可重算場地、路程。八月後可由凍結葉分重建八個矩陣，但舊仗重砌近績同當日公布分仍有差異。",
        "",
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    import sys

    base = Path(sys.argv[1])
    print(render(base, json.loads((base / "progress.json").read_text())))
