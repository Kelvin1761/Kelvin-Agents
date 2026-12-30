"""Render the operator's current one-page summary using aggregate evidence only."""

import csv
import json
import shutil
import tempfile
from pathlib import Path

from remote import CONTRASTS, START, END

LABEL = {
    "stability": ("近績、穩定性", "近六仗名次、輸距、波幅及部分獎金"),
    "preparation": ("試閘備戰", "距上次試閘日數、部分名次及輸距。欠逐駒試閘時間"),
    "jockey_trainer": ("騎練", "上次騎師、練馬師同本駒往績。欠完整當日配搭"),
    "class_weight": ("班次、負磅", "上仗班次、獎金、負磅、部分 HC"),
    "track": ("場地、地況", "最近參賽場地及濕地往績。欠完整生涯紀錄"),
    "form_line": ("賽績線", "上三仗已見對手，之後已知名次"),
    "race_shape": ("檔位、走位", "舊檔、沿途及四百米走位"),
    "distance": ("路程", "上仗途程、曾上名嘅最長途程"),
    "pace_perf": ("速度背景", "部分頭馬全程時間及場級末段；開窗前無合時輸入"),
    "sectional": ("逐駒段速", "末三段各 200 米實測；由 ausec 負責"),
    "joint": ("八維總臂", "合併首八項，路程、賽績線各用登記研究比重 0.1"),
}


def check_results(decision, opened):
    family = {f"{d}/{c}" for d, contrasts in CONTRASTS.items() for c in contrasts}
    expected = {f"{d}/{c}" for d in opened for c in CONTRASTS[d]}
    if (
        decision["family_size"] != len(family)
        or set(decision["holm"]) != family
        or set(decision.get("results", {})) != expected
    ):
        raise ValueError("decision does not match the registered contrasts and power receipt")


def comparisons(decision):
    def interval(point, ci):
        return "資料不足" if point is None or not ci else f"{point:+.5f} [{ci[0]:+.5f}, {ci[1]:+.5f}]"

    lines = [
        "# 澳馬歷史訓練逐臂結果",
        "",
        "差值都係長歷史減對照。主尺係每馬次入前三 log-loss，市場差距係每場頭馬 log-loss 相對 SP 嘅變化，兩者越低越好。方括號係按賽日重抽嘅 95% 區間。混合底列安全關點估計。Holm 包括全族未開嘅位置。",
        "",
        "| 維度 | 對照 | 純引擎 Δ [95% CI] | 混合底 Δ | 對 SP 差距變化 [95% CI] | Holm p | 結果 |",
        "|---|---|---:|---:|---:|---:|---|",
    ]
    for key, record in decision.get("results", {}).items():
        d, c = key.split("/")
        point, *ci = record["engine"]["rank"]["dlogloss"]
        blend = record["blend"]["rank"]["dlogloss"][0]
        gap = record["engine"]["market"]["paired"]["gap_change"]
        status = "值得再驗" if record["research_screen_met"] else "未過"
        control = "現行" if c == "current" else "只用 8/5 起"
        lines.append(
            f"| {LABEL[d][0]} | {control} | {interval(point, ci)} | {blend:+.8f} | "
            f"{interval(gap['dll_per_race'], gap['ci'])} | {decision['holm'][key]:.4f} | {status} |"
        )
    return "\n".join(lines) + "\n\n完整護欄、BSP、變分馬數、齊場及殘場配對見[判決數據](evidence/decision.json)。\n"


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
    baselines = read("baselines.json")
    replay_races = read("bsp_coverage.json")["races"]
    mobile_pages = read("mobile_retrospective.json")["mobile_pages"]
    old_seals = read("predev_sealed_audit.json")
    parity = read("reconciliation.json")["features"]

    def agreement(leaf, comparison):
        stats = parity[leaf][comparison]
        return f"{stats['within_tolerance']:,}／{stats['compared']:,}"

    lines = [
        "# 澳洲馬嘅歷史賽果，邊啲維度驗得到？",
        "",
        f"**八組喺 8 月 5 日開窗前有可用訓練資料。** 純引擎主判有 {baselines['engine']['scored_days']} 個計分日，2pp 共同功效有 {sum(r['verdict'] == 'PASS' for r in p['runs'])}/5 個種子過關。混合底有 {baselines['blend']['scored_days']} 個計分日，用作安全關。獨立單維各比現行分同「只用 8/5 起訓練」，總臂比現行分。全族 Holm 有 19 個比較位置。",
        "",
    ]
    if (folder / "decision.json").exists():
        decision = read("decision.json")
        from pack import opened_dimensions

        if not full:
            raise ValueError("decision requires final power receipt")
        check_results(decision, opened_dimensions(p))
        results = decision.get("results", {})
        passed = [k for k, v in results.items() if v["research_screen_met"]]
        lines.append(
            f"**真比較完成**　{len(results)} 個合資格比較，{len(passed)} 個達到「值得再驗」。"
            + ("包括 " + "、".join(passed) + "。" if passed else "")
            + " [逐臂差值、區間同市場差距](comparisons.md)"
        )
        if "joint/current" in results:
            point, low, high = results["joint/current"]["engine"]["rank"]["dlogloss"]
            lines.append(
                f"八維一齊換，對現行純引擎每馬次 log-loss 差 {point:+.5f} "
                f"（95% 區間 {low:+.5f} 至 {high:+.5f}，越低越好）。"
            )
    else:
        lines.append(
            f"**真比較進度**　{len(power)}/10 組完成資料及功效檢查，{len(progress.get('completed_forecasts', []))} 組完成 110 日預測，{len(progress.get('completed_contrasts', []))} 個比較完成所有把尺。全族判決待齊。"
        )
    lines += [
        "",
        f"兩個「舊場」欄都只計 8 月 5 日前舉行嘅賽事。各欄係截至嗰日開始，已有舊特徵兼已知名次嘅場數。dev 欄以 {replay_races:,} 場重播為分母，每場至少一匹有輸入就計，各行唔可以相加。純引擎有齊判決所需名次嘅係 {baselines['engine']['races']:,} 場，包含熱身。功效一欄係理想 2pp 訊號按實際覆蓋率試五次，至少三次過關先開臂。",
        "",
        "| 維度 | 可用舊資料 | 首個有賽前輸入嘅賽日 | 8/5 舊場 | 11/23 舊場 | dev 有輸入 | 功效 |",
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
        f"**幾多舊場真係齊馬？** 直接賽果喺 8/1 前有 {direct['2026-08-01']['raw_races']:,} 場，8/5 前有 {direct[START]['raw_races']:,} 場。加馬簿後可回望 {old['races']:,} 場、{old['runners']:,} 馬次，只得 {old['explicit_complete']:,} 場名次齊 1 至 N，{old['single_seen_runner']:,} 場只見一匹。前三馬後來重見於馬簿有 {placed['also_in_formguide'] / placed['raw_runners']:.1%}，其他馬 {other['also_in_formguide'] / other['raw_runners']:.1%}。只信有日期馬簿嘅特徵及標籤，開窗有 {lower['races']:,} 場、{lower['runners']:,} 馬次。完整場同可場內比較場數分開列。直接賽果假設收市後已知，冇逐行首次抓取時間。[逐維樣本](evidence/cohorts.json) · [逐月填充率](evidence/monthly.csv)",
        "",
        f"**段速有幾多？** 全期約 84,000 係任務提供嘅估計。{mobile_pages:,} 份手機頁只盤點 dev 截止日或之前嘅舊仗，有 {later:,} 個獨立馬仗，{good:,} 個同一筆齊 400m、200m、Fnsh。限當時已抓到嘅頁，三格齊係 {b:,}/{a:,}；再同正式馬仗配對剩 {splits['runners']:,} 馬次。上輪嘅 18,730 同樣只計 dev 截點已抓同可配對嘅馬次。後抓頁只可做盤點。場地及途程標準化由 ausec 另驗。[逐月當時可見](evidence/mobile_monthly.csv) · [事後覆蓋](evidence/mobile_monthly_retrospective.csv)",
        "",
        f"**可以重現當年分數嗎？** 開窗前查咗 {old_seals['meetings']} 個賽日／場地，有合資格賽前封存嘅有 {old_seals.get('verified_meetings', 0)} 個。用前一日或更早嘅排位表，可以重算 {info['files']['card_rebuilt_races']:,} 場、{info['features']['card/pace_map_score']['rebuilt']:,} 匹嘅檔位分；場地同路程分可以重算嘅各有 {info['features'].get('logic/track_score', {}).get('rebuilt', 0)} 同 {info['features']['logic/distance_score']['rebuilt']} 匹。dev 期由凍結葉分重建八個矩陣均吻合。舊仗重砌檔位同現行重播吻合 {agreement('pace_map_score', 'history_vs_replay')}，同當日封存吻合 {agreement('pace_map_score', 'history_vs_sealed')}。舊仗近績質素對封存吻合 {agreement('form_quality_score', 'history_vs_sealed')}。現行重播總能力分對當日封存吻合 {agreement('ability_score', 'replay_vs_sealed')}。[逐匹核對摘要](evidence/reconciliation.json)",
        "",
    ]
    return "\n".join(lines)


# Only summary statistics are delivered. Runner data, prices and checkpoints stay local.
EVIDENCE_FILES = (
    "audit.json",
    "baselines.json",
    "bsp_coverage.json",
    "cohorts.json",
    "cpu-synthetic.json",
    "decision.json",
    "direct-results.json",
    "local_resources.json",
    "mobile_monthly.csv",
    "mobile_monthly_retrospective.csv",
    "mobile_retrospective.json",
    "monthly.csv",
    "monthly_features.csv",
    "panel_audit.json",
    "power.json",
    "predev_cards_audit.json",
    "predev_sealed_audit.json",
    "reconciliation.json",
    "registry.json",
    "sealed_audit.json",
    "upload-scope.json",
)


def write_report(folder):
    from local import run_location
    from pack import opened_dimensions
    from ledger_io import atomic_write_text

    receipt = json.loads((folder / "power.json").read_text())
    decision = json.loads((folder / "decision.json").read_text())
    opened = opened_dimensions(receipt)
    check_results(decision, opened)
    if opened:
        run, _ = run_location(folder, receipt)
        if json.loads((run / "complete-power.json").read_text()) != receipt:
            raise ValueError("checkpoint power receipt differs")
        for key, result in decision["results"].items():
            phase = run / "judgements" / (key.replace("/", "-") + ".json")
            measured, _ = json.loads(phase.read_text())
            if measured != {k: v for k, v in result.items() if k != "research_screen_met"}:
                raise ValueError("decision differs from current checkpoint " + key)
    page = render(folder, {})
    detail = comparisons(decision)
    dest = folder / "report"
    evidence = dest / "evidence"
    evidence.mkdir(parents=True, exist_ok=True)
    # Preserve the exact CSV line endings used by the study's SHA-256 receipts.
    with tempfile.TemporaryDirectory(dir=dest) as tmp:
        stage = Path(tmp)
        for name in EVIDENCE_FILES:
            shutil.copyfile(folder / name, stage / name)
        for name in EVIDENCE_FILES:
            (stage / name).replace(evidence / name)
    atomic_write_text(dest / "comparisons.md", detail)
    atomic_write_text(dest / "Kelvin.md", page)


if __name__ == "__main__":
    import sys

    base = Path(sys.argv[1])
    print(render(base, json.loads((base / "progress.json").read_text())))
