"""I278 獨立審查必改項：舊 Benter 封印嘅 `f` 要重現得返；所有 caller 揀同一份快照；`walk_forward` 冇追溯改。"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[5]
for folder in ("shared_racing/scripts", "shared_racing/race_reflector/scripts", "hkjc_racing/hkjc_wong_choi_auto/scripts",
               "hkjc_racing/hkjc_daily_auto"):
    sys.path.insert(0, str(ROOT / ".agents/skills" / folder))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import hkjc_benter_place as place  # noqa: E402
from verified_fixture import official_meeting  # noqa: E402
import hkjc_benter_stage2 as win  # noqa: E402
import hkjc_l200c_forward as l200c  # noqa: E402
import model_probability as model  # noqa: E402

DAYS = [(date(2026, 12, 10) + timedelta(days=i)).isoformat() for i in range(26)]      # 去到 2027-01-04
MIXED = "2026-12-23"
FIELD = range(1, 9)


def snapshot(meeting, clock, bump, base):
    """封存一份快照；混合日逐匹有混合痕跡，但基礎版本一樣（同 12-23 真檔一樣，冇寫低混合版本）。"""
    day, mixed = meeting.name[:10], meeting.name.startswith(MIXED)
    created = datetime.fromisoformat(f"{day}T{clock}:00+08:00")
    snap = meeting / "Prediction_Snapshots" / created.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    snap.mkdir(parents=True)
    offset = DAYS.index(day)
    horses = {str(n): {"horse_name": f"馬{n}", "python_auto": {
        "ability_score_raw": 60 + ((n * 3 + offset * bump) % 8) * 1.5, "scoring_contract_id": base,
        **({"model_blend_delta": .1, "model_blend_p": .2} if mixed else {})}} for n in FIELD}
    ranked = sorted(horses, key=lambda n: (-horses[n]["python_auto"]["ability_score_raw"], int(n)))
    for n, horse in horses.items():
        horse["python_auto"].update(ability_score=horse["python_auto"]["ability_score_raw"], rank=ranked.index(n) + 1)
    logic = {"horses": horses, **({"python_auto_model_blend": {"applied": True}} if mixed else {})}
    files = []
    for name, text in (("Race_1_Logic.json", json.dumps(logic)), ("Race_1_Auto_Scoring.csv", "race_number\n1\n")):
        (snap / name).write_text(text)
        files.append({"name": name, "sha256": hashlib.sha256(text.encode()).hexdigest()})
    csv_text = "race_number,horse_number,horse_name,ability_score,rank\n" + "".join(
        f"1,{n},馬{n},{horses[str(n)]['python_auto']['ability_score']},{horses[str(n)]['python_auto']['rank']}\n" for n in FIELD)
    (snap / "HKJC_Auto_Scoring.csv").write_text(csv_text)
    files.append({"name": "HKJC_Auto_Scoring.csv", "sha256": hashlib.sha256(csv_text.encode()).hexdigest()})
    manifest = json.dumps({"immutable_prediction_snapshot": True, "created_at": created.isoformat(), "files": files}).encode()
    (snap / "manifest.json").write_bytes(manifest)
    return snap, hashlib.sha256(manifest).hexdigest()


@pytest.fixture
def root(tmp_path):
    """每日兩份快照：12:00 上過板，12:30 封存咗但冇上板。切換日前舊規則揀 12:30，之後揀 12:00。"""
    base = model.model_id("hkjc")
    for i, day in enumerate(DAYS):
        meeting = tmp_path / f"{day}_ShaTin"
        meeting.mkdir()
        order = sorted(FIELD, key=lambda n: (n * 5 + i * 3) % 8)
        rows = [{"horse_no": n, "horse_name": f"馬{n}", "placing": p, "pos": str(p), "odds": "5"} for p, n in enumerate(order, 1)]
        # 官方格式：賽果自帶日期／場地／場號，配逐匹馬名嘅排位表（統一入口先放行）；排位表照舊寫首場時間
        official_meeting(meeting, {1: rows}, name=f"{day}_全日賽果.json")
        card = meeting / f"{day[5:]} Race 1 排位表.md"
        card.write_text("時間: 13:00\n" + card.read_text(encoding="utf-8"), encoding="utf-8")
        snaps = [snapshot(meeting, "12:00", 1, base), snapshot(meeting, "12:30", 3, base)]
        if day >= "2027-01-01":
            receipt = meeting / "HKJC_Publication_Receipts" / "a.json"
            receipt.parent.mkdir()
            receipt.write_text(json.dumps({"version": 1, "date": day, "venue": "ShaTin", "snapshot": snaps[0][0].name,
                                           "manifest_sha256": snaps[0][1], "published_at": f"{day}T12:05:00+08:00", "run_id": "r", "attempt": "a",
                                           "dashboard_sha256": "0" * 64}))
            attempt = receipt.parent / "attempts" / "a.json"
            attempt.parent.mkdir()
            attempt.write_text(json.dumps({"version": 1, "date": day, "venue": "ShaTin", "snapshot": snaps[0][0].name,
                                           "manifest_sha256": snaps[0][1], "started_at": f"{day}T12:01:00+08:00"}))
        for snap, digest in snaps:
            shadow = meeting / "L200C_Shadow" / snap.name / "L200C_Shadow.json"
            shadow.parent.mkdir(parents=True)
            shadow.write_text(json.dumps({"snapshot": snap.name, "manifest_sha256": digest, "captured_at": f"{day}T12:40:00+08:00",
                                          "races": {"1": {str(n): {"l200c_delta": n * .1} for n in FIELD}}}))
    return tmp_path


ABILITY = {str(n): 60.0 + n for n in FIELD}
# 用未改之前嘅 b2bdccfdc 對同一批假檔計出嚟（目標日 2026-12-31，之前有一日混合）。唔准跟住新 code 更新。
FROZEN = {
    "win": [0.1641496642624318, 0.1510762441881706, 0.13904403436070498, 0.12797010936557762,
            0.11777814824154724, 0.10839790848017505, 0.09976474191781748, 0.09181914918357523],
    "place": [0.39485567292756624, 0.3890851598078309, 0.3833455560936304, 0.377638282667335,
              0.37196472560870997, 0.3663262350261758, 0.3607241239666194, 0.3551596674050412]}


def readings(root):
    races, _ = model.collect("hkjc", root, until="2026-12-31", fail_offline=True)
    base = model.model_id("hkjc")
    return {name: module.model_probabilities(model, races, "2026-12-31", base, ABILITY) for name, module in (("win", win), ("place", place))}


def test_sealed_f_is_reproduced_exactly_as_before_the_split(root):
    got = readings(root)
    for name, expected in FROZEN.items():
        assert [got[name][str(n)] for n in FIELD] == pytest.approx(expected, abs=1e-9, rel=0)
    # 換咗新口徑（剔走混合日）就一定唔同：即係呢個測試真係捉到有人改咗舊讀法
    races, _ = model.collect("hkjc", root, until="2026-12-31")
    engine_only = model.effective_model_races(races, model.model_id("hkjc"))
    assert len(engine_only) == len(races) - 1
    other = win.model_probabilities(model, engine_only, "2026-12-31", model.model_id("hkjc"), ABILITY)
    assert max(abs(other[n] - got["win"][n]) for n in ABILITY) > 1e-6


def test_every_reader_uses_the_same_snapshot_and_l200c_loses_no_day(root):
    races, _ = model.collect("hkjc", root, fail_offline=True)
    for race in races:
        chosen, _ = l200c._prerace_snapshot(root / race["meeting"])
        assert str(chosen.resolve()) == race["snapshot_path"]
        assert ("T0400" in chosen.name) == (race["date"] >= "2027-01-01")      # 香港 12:00／12:30
    assert [row[0] for row in l200c.paired(root, DAYS[20])] == DAYS[20:]


def test_walk_forward_still_pools_engine_and_blended_days(root):
    """兩個進行中 forward 靠呢個口徑每次由頭重算，所以維持現狀；要分開就要另開切換點。"""
    races, _ = model.collect("hkjc", root, until="2026-12-31")
    fitted = model.walk_forward(races, "hkjc")
    assert fitted["2026-12-30"] == model.fit_params([r for r in model.eligible(races, "hkjc") if r["date"] < "2026-12-30"], "hkjc")


def test_benter_history_keeps_original_selection_after_receipt_cutover(root):
    day = '2027-01-03'
    legacy, _ = model.collect('hkjc', root, until=day, legacy_snapshot=True)
    published, _ = model.collect('hkjc', root, until=day)
    assert next(r for r in legacy if r['date'] == '2027-01-01')['snapshot_path'] != next(
        r for r in published if r['date'] == '2027-01-01')['snapshot_path']
    base = model.model_id('hkjc')
    for module in (win, place):
        before = module.model_probabilities(model, legacy, day, base, ABILITY)
        after = module.model_probabilities(model, published, day, base, ABILITY)
        assert any(abs(before[n] - after[n]) > 1e-7 for n in ABILITY)
