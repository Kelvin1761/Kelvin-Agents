"""混合收據測試共用 fixture（K187）：純 Logic、雲端預測、收據、評分 CSV。冇用真雲端、冇讀正式資料。"""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
_SCRIPTS = HERE.parent / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))
import blend_receipt as R  # noqa: E402

MODEL = {"model": "tabicl-test", "script_sha256": "b" * 64, "training_sha256": "c" * 64}
SCORES = (66.0, 62.5, 58.0, 50.0)
CSV_FIELDS = ("race_number", "horse_number", "horse_name", "jockey", "trainer", "rank",
              "final_rank_score", "ability_score", "grade", "model_pick_status")


def logic(race=1, scores=SCORES, scratched=(), going="Good 4") -> dict:
    horses = {}
    for i, score in enumerate(scores, 1):
        auto = {"ability_score": score, "final_rank_score": score, "rank_score": score, "rank": i,
                "grade": R.compute_grade(score)}
        horses[str(i)] = {"horse_number": str(i), "horse_name": f"H{i}", "jockey": f"J{i}", "trainer": f"T{i}",
                          "barrier": i, "weight": 56.5, "python_auto": auto,
                          **({"scratched": True} if i in scratched else {})}
    return {"race_analysis": {"race_number": race, "going": going}, "horses": horses}


def prediction(meeting: str, logics: dict, *, generated: dt.datetime, start, probs=None) -> dict:
    """`logics` = {場次: Logic}；`start` = datetime 或者 {場次: datetime}；`probs` = {馬號: p}。"""
    races = {}
    for race, lg in logics.items():
        begin = start[race] if isinstance(start, dict) else start
        races[str(race)] = {"start_utc": begin.isoformat(), "horses": {
            n: {"p": (probs or {}).get(n, 0.1 + int(n) / 20), "engine_score": float(h["python_auto"]["ability_score"]),
                "fingerprint": R.fingerprint(h)} for n, h in R.runners(lg).items()}}
    doc = {"schema": 1, "date": meeting[:10], "meeting": meeting, "generated_at": generated.isoformat(),
           "input_sha256": "a" * 64, "model": dict(MODEL), "races": races}
    return {**doc, "seal": R.seal(doc)}


def reseal(receipt: dict) -> dict:
    body = {k: v for k, v in receipt.items() if k != "seal"}
    return {**body, "seal": R.seal(body)}


def scoring_csv(lg: dict) -> str:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=CSV_FIELDS)
    writer.writeheader()
    race = lg["race_analysis"]["race_number"]
    for n, h in sorted(lg["horses"].items(), key=lambda kv: int(kv[0])):
        a = h["python_auto"]
        writer.writerow({"race_number": race, "horse_number": n, "horse_name": h["horse_name"], "jockey": h["jockey"],
                         "trainer": h["trainer"], "rank": a["rank"], "final_rank_score": a["final_rank_score"],
                         "ability_score": a["ability_score"], "grade": a["grade"], "model_pick_status": ""})
    return out.getvalue()


def write_race(folder: Path, lg: dict, *, analysis: str | None = None) -> None:
    race = lg["race_analysis"]["race_number"]
    (folder / f"Race_{race}_Logic.json").write_text(json.dumps(lg, ensure_ascii=False), encoding="utf-8")
    (folder / f"Race_{race}_Auto_Scoring.csv").write_text(scoring_csv(lg), encoding="utf-8")
    if analysis is not None:
        (folder / f"Race_{race}_Auto_Analysis.md").write_text(analysis, encoding="utf-8")


def rank_table(lg: dict) -> str:
    """最細嘅 Analysis.md 排名表（`top_picks_snapshot`／`au_betting.top_two` 讀嗰種）。"""
    rows = sorted(lg["horses"].items(), key=lambda kv: kv[1]["python_auto"]["rank"])
    lines = ["## 全場綜合戰力排名", "", "| 排名 | 馬號 | 馬名 | 綜合戰力分 | 評級 |", "|---|---|---|---|---|"]
    lines += [f"| {h['python_auto']['rank']} | {n} | {h['horse_name']} | {h['python_auto']['ability_score']:.1f} | "
              f"{h['python_auto']['grade']} |" for n, h in rows]
    return "\n".join(lines) + "\n"


def blended_meeting(folder: Path, *, now: dt.datetime, start: dt.datetime, probs=None, races=(1,)) -> dict:
    """寫純引擎場次＋有效收據；→ {場次: receipt}。`probs` 預設會令 4 號馬升上首選。"""
    folder.mkdir(parents=True, exist_ok=True)
    probs = probs or {"1": 0.05, "2": 0.10, "3": 0.15, "4": 0.70}
    out = {}
    logics = {r: logic(r) for r in races}
    pred = prediction(folder.name, logics, generated=now - dt.timedelta(minutes=5), start=start, probs=probs)
    for race, lg in logics.items():
        write_race(folder, lg, analysis=rank_table(lg))
        receipt = R.build(lg, pred, race, now, meeting=folder.name)
        R.write_atomic(folder, receipt)
        out[race] = receipt
    return out
