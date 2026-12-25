#!/usr/bin/env python3
"""香港成場評分凍結樣本（I203）：真排位表＋細版資料根 → 正式評分入口 → 逐匹對返每個細項分。

`golden_scoring` 由細項分開始對，細項分點計出嚟冇人守；呢度由排位表原文開始，連檔位、跑法、市場往績、
表現數字、覆蓋層一齊守。混合模型（`model_blend`）有自己測試，呢度唔開。

  raw_golden.py            驗證（./檢查.sh 經 test_raw_golden.py 跑）
  raw_golden.py --record   用現有樣本重寫預期分數（改咗評分、睇過差異、確認係想要嘅先用）
  raw_golden.py --capture  由正式資料根重新抽樣（少用；換場次先要）

樣本只係用嚟固定計法，唔係評估：資料根篩到只剩樣本馬，分數同當日正式分唔同係預期之內。
內容有 2024-08 之後嘅賽果，所以 `.gitattributes` 設咗 export-ignore，唔會打包上 Colab。
"""
from __future__ import annotations

import contextlib
import csv
import datetime as dt
import io
import json
import lzma
import os
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
AUTO = HERE.parents[1]
REPO = HERE.parents[5]
INPUT = HERE / "raw_golden_input.json.xz"
EXPECTED = HERE / "raw_golden_expected.json"
SAMPLES = ("2026-09-06_ShaTin/Race_1", "2026-09-27_ShaTin/Race_4", "2026-11-22_ShaTin/Race_11",
           "2026-12-13_ShaTin/Race_4", "2026-12-16_HappyValley/Race_4")    # 由 9 月後有馬匹編號嘅 55 場揀：五場行到 5,624／5,708 行
RAIL_TABLE = "rail_draw_results.csv"
RAIL_COLUMNS = {"Date", "RaceNo", "Venue", "Track", "Distance", "Rail", "FieldSize", "Draw", "Place"}
SWITCHES = ("WC_HKJC_LIVE_CARD", "WC_HKJC_FIX_FOREIGN_STARTS", "WC_HKJC_LEGACY_SCRATCH_COUNT", "WC_HKJC_FIX_SAMEDIST",
            "WC_HKJC_RACE_SHAPE_ROBUSTNESS", "WC_HKJC_SHADOW", "WC_HKJC_FREEZE_STATS_TO", "WC_HKJC_STATS_ROOT",
            "WC_DISABLE_HKJC_PROFILE_ENRICH", "WC_HKJC_MODEL_BLEND")
CODE = re.compile(r"(?:HK_\d{4}_)?([A-Z]\d{3})")
KEEP = re.compile(r"(_scores|_delta|_flags|_streak|_two_back)$|^(ability_score|ability_score_raw|grade|rank|rank_score|"
                  r"overlays|performance_figure|run_style|days_since_last|margin_trend|score_provenance|draw_style_detail|"
                  r"distance_move|surface_move|same_distance_venue|horse_age|trainer_signal_detail|race_shape_robustness|"
                  r"distance_suitability_adjustment)$")


def _score(root: Path, races: dict) -> dict:
    """每場用賽日當「今日」行正式成場評分（唔寫檔、唔上網）。"""
    sys.path[:0] = [str(AUTO / "scripts"), str(REPO)]
    import hkjc_auto_orchestrator as auto
    from hkjc_racing_engine import live_priors, model_blend
    auto._get_profile_scraper = lambda *a, **k: None
    model_blend.ENABLED = False
    out = {}
    for name, text in races.items():
        day = dt.date.fromisoformat(name[:10])
        live_priors.hk_today = lambda day=day: day
        path = root / f"{name}_Logic.json"
        with contextlib.redirect_stdout(io.StringIO()):
            scored = auto.HKJCAutoOrchestrator(path).score_logic_data(path, json.loads(text), event_sink=lambda *a, **k: None)
        for number, horse in scored["horses"].items():
            out[f"{name}#{number}"] = {k: v for k, v in horse["python_auto"].items() if KEEP.search(k)}
    return json.loads(json.dumps(out, ensure_ascii=False))


MISSING = type("Missing", (), {"__repr__": lambda self: "（冇）"})()


def diff(want, got, where="") -> list:
    if isinstance(want, dict) and isinstance(got, dict):
        return [x for k in sorted(set(want) | set(got)) for x in diff(want.get(k, MISSING), got.get(k, MISSING), f"{where}.{k}")]
    if isinstance(want, list) and isinstance(got, list) and len(want) == len(got):
        return [x for i, (a, b) in enumerate(zip(want, got)) for x in diff(a, b, f"{where}[{i}]")]
    if isinstance(want, bool) != isinstance(got, bool):      # True == 1，要分型別
        return [f"{where[1:]}：{want} → {got}"]
    numeric = all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (want, got))
    return [] if (abs(want - got) <= 1e-6 if numeric else want == got) else [f"{where[1:]}：{want} → {got}"]


def _unpack(root: Path) -> dict:
    data = json.loads(lzma.decompress(INPUT.read_bytes()))
    for rel, text in {**data["files"], **{f"{k}_Logic.json": v for k, v in data["races"].items()}}.items():
        target = root / rel
        if root not in target.resolve().parents:
            raise ValueError(f"樣本路徑出咗界：{rel}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return data["races"]


def _isolated(root: Path) -> list:
    """一定要喺 import 引擎之前行。讀到正式資料根會擋住兼記低（引擎會吞錯誤，所以唔可以淨係靠 raise）。"""
    leaked, banned = [], ["WongChoiData", "Wong Choi Horse Race Analysis"]
    for marker in filter(Path.is_file, REPO.glob(".wongchoi_*root")):      # 資料根改咗名或者用連結都要攔到
        if target := marker.read_text(encoding="utf-8").strip():      # 空標記會變成工作目錄，乜都讀唔到
            banned.append(os.path.realpath(os.path.expanduser(target)))
    for name in SWITCHES:
        os.environ.pop(name, None)
    os.environ["WONGCHOI_DATA_ROOT"] = os.environ["WONGCHOI_HK_DATA_ROOT"] = str(root)

    def guard(event, args):
        if event == "open" and isinstance(args[0], (str, bytes, os.PathLike)):
            raw = os.fsdecode(args[0])
            path = f"{os.path.abspath(raw)} → {os.path.realpath(raw)}"
            if any(word in path for word in banned if word):
                leaked.append(path)
                raise RuntimeError(f"凍結樣本讀咗正式資料：{path}")
    sys.addaudithook(guard)
    return leaked


def _trim(value, codes):
    """馬匹編號做 key 嘅字典只留樣本馬，其他照留。"""
    if isinstance(value, dict):
        return {k: _trim(v, codes) for k, v in value.items() if not (m := CODE.fullmatch(str(k))) or m.group(1) in codes}
    return value


def _sample_results(rel: str, text: str, last: str, codes: set) -> str | None:
    """賽果檔只留 last 之前有樣本馬嘅場次；一場都冇就 None。內容壞咗要停，唔可以當冇樣本馬篩走。"""
    kept, undated, races = {}, 0, json.loads(text)
    if not isinstance(races, dict):
        raise SystemExit(f"{rel} 內容壞咗，唔覆寫樣本")
    for key, race in races.items():
        rows = race.get("results") if isinstance(race, dict) else None
        if not isinstance(rows, list) or not all(isinstance(x, dict) for x in rows):
            raise SystemExit(f"{rel} 第 {key} 場內容壞咗，唔覆寫樣本")
        day = race.get("racedate")
        if day is None or day == "":      # 已知有一個賽日用另一個格式，冇呢欄
            undated += 1
            continue
        try:      # 下面用文字比較先後，唔係真日子、唔係年-月-日就會比錯
            valid = dt.date.fromisoformat(day).isoformat() == day
        except (TypeError, ValueError):
            valid = False
        if not valid:
            raise SystemExit(f"{rel} 第 {key} 場日期 {day!r} 唔係年-月-日，唔覆寫樣本")
        if day < last and codes & {m for x in rows for m in CODE.findall(str(x.get("horse_name")))}:
            kept[key] = {f: v for f, v in race.items() if f not in ("dividends", "incident_report", "result_page_sha256")}
    if undated:
        print(f"⚠️ {rel} 有 {undated} 場冇 racedate，冇入樣本")
    return json.dumps(kept, ensure_ascii=False, separators=(",", ":")) if kept else None


def _capture() -> None:
    sys.path[:0] = [str(AUTO / "scripts"), str(REPO)]
    for name in SWITCHES:
        os.environ.pop(name, None)
    import wongchoi_paths
    from hkjc_racing_engine.market_history import horse_code
    live = Path(wongchoi_paths.HK_RACING)
    races, opened, codes = {}, set(), set()
    for name in SAMPLES:
        logic = json.loads((live / f"{name}_Logic.json").read_text(encoding="utf-8"))
        if not logic["horses"]:
            raise SystemExit(f"{name} 冇馬，唔覆寫樣本")
        for horse in logic["horses"].values():
            horse.pop("python_auto", None)
            codes.add(horse_code(horse) or f"{name} 冇編號 {horse.get('horse_name')}")
        for key in [k for k in logic if k.startswith("python_auto")]:
            del logic[key]
        races[name] = json.dumps(logic, ensure_ascii=False)
    sys.addaudithook(lambda e, a: opened.add(str(a[0])) if e == "open" and str(live) in str(a[0]) else None)
    with tempfile.TemporaryDirectory() as tmp:
        _score(Path(tmp), races)
    last, files = max(SAMPLES)[:10], {}
    for path in sorted(map(Path, opened)):
        if not path.is_file() or path.suffix not in (".json", ".csv", ".md"):
            continue
        rel, text = str(path.relative_to(live)), path.read_text(encoding="utf-8")
        if "hkjc results " in rel or "_research_old_season_results" in rel:
            text = _sample_results(rel, text, last, codes)
            if text is None:
                continue
        elif path.suffix == ".json":
            text = json.dumps(_trim(json.loads(text), codes), ensure_ascii=False, separators=(",", ":"))
        elif path.suffix == ".csv" and len(text) > 200_000:
            rows = list(csv.reader(io.StringIO(text)))
            if "HorseID" in rows[0]:
                rows[1:] = [r for r in rows[1:] if codes & {m for c in r for m in CODE.findall(c)}]
            elif path.name == RAIL_TABLE:    # 冇馬匹欄：要成個表先夠樣本數，只留引擎用到嘅欄
                keep = [i for i, c in enumerate(rows[0]) if c.strip("\ufeff") in RAIL_COLUMNS]
                rows = [[r[i] for i in keep] for r in rows if r is rows[0] or r[0] < last]
            else:
                raise SystemExit(f"{rel} 大過 200KB，唔識點篩：{rows[0]}")
            if len(rows) < 2:
                raise SystemExit(f"{rel} 篩到冇晒行")
            buffer = io.StringIO()
            csv.writer(buffer, lineterminator="\n").writerows(rows)
            text = buffer.getvalue()
        files[rel] = text
    print("認唔到編號：", sorted(c for c in codes if " " in c) or "冇")
    INPUT.write_bytes(lzma.compress(json.dumps({"files": files, "races": races}, ensure_ascii=False, sort_keys=True).encode(), preset=9))
    print(f"{len(races)} 場、{len(codes)} 匹、{len(files)} 個來源檔 → {INPUT.stat().st_size // 1024} KB")
    for rel in sorted(files, key=lambda k: -len(files[k]))[:8]:
        print(f"  {len(files[rel]) // 1024:6d} KB {rel}")


def main(argv) -> int:
    for stream in (sys.stdout, sys.stderr):      # 終端機語言設定唔係 UTF-8 都印得到
        stream.reconfigure(encoding="utf-8")
    if argv == ["--capture"]:
        _capture()
        return 0
    if argv not in ([], ["--record"]):
        raise SystemExit(__doc__)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        leaked = _isolated(root)
        races = _unpack(root)
        got = _score(root, races)
    if leaked:
        raise SystemExit(f"凍結樣本讀咗正式資料，結果唔可信：{sorted(set(leaked))[:5]}")
    fields = {name: list(json.loads(text)["horses"]) for name, text in races.items()}
    horses = {f"{name}#{n}" for name, numbers in fields.items() for n in numbers}
    if not all(fields.values()) or set(races) != set(SAMPLES) or set(got) != horses or min(map(len, got.values())) < 20:
        raise SystemExit(f"樣本唔齊：{len(races)} 場、{len(got)}／{len(horses)} 匹")
    want = json.loads(EXPECTED.read_text(encoding="utf-8")) if EXPECTED.exists() else {}
    changes = diff(want, got)
    if argv:
        temp = EXPECTED.with_suffix(".tmp")
        temp.write_text(json.dumps(got, ensure_ascii=False, indent=0, sort_keys=True) + "\n", encoding="utf-8")
        temp.replace(EXPECTED)
        print(f"已寫 {len(got)} 匹；同上一份差 {len(changes)} 項")
        return 0
    print("\n".join(changes[:40]))
    print(f"{len(got)} 匹，{len(changes)} 項唔同" + ("" if not changes else "。改咗評分先會咁；確認係想要嘅先跑 --record"))
    return bool(changes)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
