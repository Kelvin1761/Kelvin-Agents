"""EXP-20261231-01 L 臂接正式新底（預設開，設 0 退回）：
特徵同封存 build.py／export_list_2100.py 同一輸入逐格一樣；關住時輸出逐位一樣；每種退回原因都退返現行新底（唔係舊底）並寫低；
名單 Out／DTD／冇列、返場、轉隊、同名、下午賽、時點（只准用 captured_at 之前嘅名單）。合成數據，唔係任何實盤證據。"""
import hashlib
import importlib.util
import itertools
import json
import math
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest

NBA = Path(__file__).resolve().parents[2]
ROOT = Path(__file__).resolve().parents[5]
for _p in (NBA, NBA / "nba_daily_auto", NBA / "nba_data_extractor" / "scripts", ROOT / ".agents/skills/shared_wong_choi"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
import copy  # noqa: E402
import nba_new_base_features as F  # noqa: E402
from nba_engine import model, new_base, report  # noqa: E402
from nba_engine.legs import build_legs  # noqa: E402

PATCH = ROOT / "docs/experiments/patches/nba_absence_share_20261231"
REAL_LOAD_ABSENCE = new_base.load_absence_model


def _alpha(aid):
    """合成球員名（只用字母；nk 會剷走數字）。"""
    return "N" + "".join(chr(97 + int(d)) for d in str(aid)) + " Tester"


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


BUILD = _load(PATCH / "build.py", "_absence_sealed_build")            # 封存證據：只讀、只 import
BASE = _load(Path(__file__).with_name("test_new_base.py"), "_absence_base_fixtures")


# ── 1. 常數同欄名：同封存 build.py 一字不差 ─────────────────────────────────────────
def test_constants_and_columns_match_sealed_build():
    assert F.LIST_TABLE == BUILD.LIST_TABLE and F.P_OUT == BUILD.P_OUT and F.LIST_STATUSES == BUILD.STATUSES
    assert F.L_GROUP == BUILD.GROUP and F.L_COLS == BUILD.L_COLS and len(F.L_COLS) == 25
    assert (F.L_WINDOW, F.L_REG_MIN, F.L_REG_APPS) == (BUILD.WINDOW, BUILD.REG_MIN, BUILD.REG_APPS)
    assert F.L_BOX == BUILD.BOX and F.L_SHARE == BUILD.SHARE and F.L_DELTA == BUILD.DELTA_STATS
    assert F.L_KEY == BUILD.KEY
    assert not set(F.L_COLS) & set(BUILD.INT_COLS)                        # L 全部浮點 → model_value %.5g 再 %.3g


# ── 2. 逐格：真名單模式 build.run 對 正式 AbsenceHistory（同一批 hoopR 合成數據）────────────
def _real_list(rows):
    """每個 (美國日, 球隊) 都有名單；每人用雜湊抽 Out／DTD／冇列（冇列唔寫入 dict = none）。DNP 嘅人一樣有機會列。"""
    out = defaultdict(dict)
    for r in rows:
        out[r["game_date"], r["team_id"]]
        h = int(hashlib.sha256(f"{r['game_date']}|{r['athlete_id']}".encode()).hexdigest(), 16) % 10
        if h < 3:
            out[r["game_date"], r["team_id"]][r["athlete_id"]] = "Out" if h < 2 else "DTD"
    return dict(out)


@pytest.fixture(scope="module")
def synthetic():
    return {2026: BASE._season(2026, "2025-10-21", 44, 2, playoff_days=2),
            2027: BASE._season(2027, "2026-10-21", 32, 3, moved=(105, "2026-11-10", 2))}


def test_l_features_match_sealed_build_cell_by_cell(synthetic, monkeypatch):
    pd = pytest.importorskip("pandas")
    frames = {y: pd.DataFrame(v, columns=BASE.HOOPR_COLS) for y, v in synthetic.items()}
    empty = pd.DataFrame(columns=BASE.HOOPR_COLS)
    monkeypatch.setattr(pd, "read_parquet", lambda p, *a, **k: frames.get(int(Path(p).stem.split("_")[-1]), empty).copy())
    real = _real_list(synthetic[2027])
    frame = pd.concat([BUILD.load(Path("src"), y, 2027) for y in (2026, 2027)], ignore_index=True)
    want = {(r["game_id"], r["player_id"]): r for r in BUILD.run(BUILD.to_days(frame), 2027, None, real)}
    assert len(want) > 500

    # 正式：只餵今季（同 game_context 一樣），逐日先計後入歷史
    rows = F.normalize([F.from_hoopr(r) for r in synthetic[2027]], 2027, min_team_games=8)
    h, got, moved_checked = F.AbsenceHistory(), {}, False
    for day, g in itertools.groupby(sorted(rows, key=F._order), key=lambda r: r["date"]):
        g = list(g)
        for r in g:
            got[r["game_id"], r["athlete_id"]] = h.features(r["team_id"], 2027, r["athlete_id"], r["pos"],
                                                            real[day, r["team_id"]])
        if day >= "2026-11-14":                                          # 轉隊：105 已經幫 2 號打，唔再係 1 號主力
            assert 105 not in h.regulars(1, 2027, None)[0]
            moved_checked = True
        h.add_day(g)
    assert moved_checked and set(got) == set(want)
    bad = [(k, c, want[k][c], got[k][c]) for k in want for c in F.L_COLS if repr(float(want[k][c])) != repr(float(got[k][c]))]
    assert not bad, bad[:5]
    vals = list(got.values())
    assert any(f["z_minutes_ldelta"] < 0 for f in vals)                  # 返場（上一場缺陣、今場冇 Out）→ 變化項負
    assert any(f["z_minutes_lvacn"] > 1 for f in vals) and any(f["z_usage_lvacgrp_reb"] > 0 for f in vals)


# ── 3. 對名：export_list_2100.py 原檔 對 正式 list_statuses／past_names ──────────────────
def test_name_mapping_matches_sealed_export(tmp_path, monkeypatch):
    pd = pytest.importorskip("pandas")
    box = []
    gid = 0
    people = {1: [(11, "José Álvarez Jr."), (12, "Mike Smith"), (13, "Mike Smith"), (14, "Tom O'Neil"), (16, "Bench Guy")],
              2: [(21, "Sam Lee"), (22, "Al Horford II"), (23, "Rookie Late")]}
    for d in range(1, 15):
        day = f"2026-11-{d:02}"
        gid += 1
        for tid, abbr in ((1, "AAA"), (2, "BBB")):
            for aid, name in people[tid]:
                minutes = 0.0 if aid == 16 or (aid == 23 and d < 12) else 20.0
                box.append(dict(game_id=gid, game_date=day, athlete_id=aid, athlete_display_name=name, team_id=tid,
                                team_abbreviation=abbr, minutes=minutes))
    frame = pd.DataFrame(box)
    monkeypatch.setattr(pd, "read_parquet", lambda p, columns=None, **k: frame[columns].copy())
    snaps = {  # 晚場（00:30Z = 美東前一日）同下午場（17:00Z = 美東中午）
        ("2026-11-12", "2026-11-12T00:30:00Z"): {"AAA": {"Jose Alvarez": "Out", "Mike Smith": "Out", "Tom O'Neil": "Day-To-Day",
                                                         "Bench Guy": "Out"},
                                                 "BBB": {"Sam Lee": "Questionable", "Al Horford": "Doubtful", "Not Here": "Out",
                                                         "Rookie Late": "Suspension"}},
        ("2026-11-14", "2026-11-14T17:00:00Z"): {"AAA": {"Tom O'Neil": "Probable"},
                                                 "BBB": {"Jose Alvarez": "Out", "Sam Lee": "Not On Verified Roster"}},
    }
    for (folder, tip), injuries in snaps.items():
        path = tmp_path / folder / "_prediction_snapshots" / f"{folder.replace('-', '')}-2100" / "nba_game_data_AAA_BBB.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"meta": {"date": tip, "away": {"abbr": "AAA"}, "home": {"abbr": "BBB"}}, "injuries": injuries}))
    export = _load(PATCH / "export_list_2100.py", "_absence_sealed_export")
    out = tmp_path / "list.csv"
    export.main("box.parquet", out, str(tmp_path / "*" / "_prediction_snapshots" / "*" / "nba_game_data_*.json"))
    want = pd.read_csv(out, dtype=str)
    raw = [dict(game_id=r["game_id"], date=r["game_date"], athlete_id=r["athlete_id"], team_id=r["team_id"],
                MIN=r["minutes"], name=r["athlete_display_name"]) for r in box]
    by_day = {"2026-11-11": snaps["2026-11-12", "2026-11-12T00:30:00Z"], "2026-11-14": snaps["2026-11-14", "2026-11-14T17:00:00Z"]}
    seen = 0
    for (day, tid), g in want.groupby(["date_us", "team_id"]):
        mine = F.list_statuses(by_day[day], F.past_names(raw, int(tid), day))
        assert mine == {int(a): s for a, s in zip(g.athlete_id, g.status21)}, (day, tid)
        seen += 1
    assert seen == 4
    first = F.list_statuses(by_day["2026-11-11"], F.past_names(raw, 1, "2026-11-11"))
    assert (first[11], first[12], first[13], first[14]) == ("Out", "none", "none", "DTD")   # 重音／Jr、同隊同名當 none
    assert 16 not in first                                                # 從未上場 = 唔係之前上過陣嘅人
    late = F.list_statuses(by_day["2026-11-11"], F.past_names(raw, 2, "2026-11-11"))
    assert 23 not in late and late[22] == "Out" and late[21] == "DTD"     # 未上過陣嘅新人唔寫
    after = F.list_statuses(by_day["2026-11-14"], F.past_names(raw, 1, "2026-11-14"))
    assert after[11] == "Out"                                             # 兩隊名單合埋（研究原樣）：對手同名都會套用


# ── 4. listed 語意：Out／DTD／冇列、返場、轉隊 ────────────────────────────────────────
def _row(day, gid, aid, team, pos, minutes, **stats):
    base = dict(PTS=10.0, REB=5.0, AST=3.0, FG3M=1.0, FGA=8.0, FG3A=3.0, FTA=2.0, FGM=4.0, FTM=1.0, OREB=1.0, DREB=4.0,
                TOV=1.0, STL=1.0, BLK=0.0, PF=2.0)
    base.update(stats)
    return dict(game_id=gid, season=2027, season_type=2, date=day, athlete_id=aid, team_id=team, team_abbreviation="AAA",
                opponent_team_id=9, starter=True, home=True, pos=pos, MIN=float(minutes), **base)


def _team_history():
    """AAA（1 號）四場：A 後衛全勤 30 分鐘；B 中鋒頭三場 28 分鐘、上一場缺陣；C 前鋒全勤 24；D 10 分鐘（唔係主力）；
    E 自己；X 頭三場 25 分鐘之後轉去 2 號。"""
    rows = []
    for i in range(4):
        day = f"2026-11-0{i + 1}"
        rows += [_row(day, 100 + i, 1, 1, "G", 30), _row(day, 100 + i, 3, 1, "F", 24), _row(day, 100 + i, 4, 1, "G", 10),
                 _row(day, 100 + i, 5, 1, "F", 20)]
        if i < 3:
            rows += [_row(day, 100 + i, 2, 1, "C", 28, REB=12.0), _row(day, 100 + i, 7, 1, "G", 25)]
        else:
            rows.append(_row(day, 200 + i, 7, 2, "G", 25))
    return rows


def _history(rows):
    h = F.AbsenceHistory()
    for _, g in itertools.groupby(sorted(rows, key=F._order), key=lambda r: r["date"]):
        h.add_day(list(g))
    return h


def test_listed_out_dtd_unlisted_returning_and_transfer():
    h = _history(_team_history())
    reg, _ = h.regulars(1, 2027, 5)
    assert set(reg) == {1, 2, 3}                                          # D 唔夠 12 分鐘；X 轉咗隊；自己唔計
    f = h.features(1, 2027, 5, "F", {1: "Out", 3: "DTD"})                 # B 冇列
    pa, pb, pc = F.P_OUT[False, "Out"], F.P_OUT[True, "none"], F.P_OUT[False, "DTD"]
    assert f["z_minutes_lvacn"] == pa + pb + pc
    assert f["z_minutes_lvac"] == pytest.approx(pa * 30 + pb * 28 + pc * 24)
    assert f["z_minutes_lvacsml"] == pytest.approx(pa * 30)
    assert f["z_minutes_lvacbig"] == pytest.approx(pb * 28 + pc * 24) == pytest.approx(f["z_minutes_lvacgrp"])
    assert f["z_minutes_ldelta"] == pytest.approx(pa * 30 + (pb - 1) * 28 + pc * 24)   # B 返場（p < 1）→ 減返
    assert (pb - 1) < 0 and f["z_usage_lvacgrp_reb"] > f["z_usage_lvac_reb"] - f["z_usage_lvacgrp_reb"]
    none = h.features(1, 2027, 5, "F", {})                                # 有名單但全部冇列
    assert none["z_minutes_lvacn"] == pytest.approx(F.P_OUT[False, "none"] * 2 + F.P_OUT[True, "none"])
    out = h.features(1, 2027, 5, "F", {2: "Out"})
    assert out["z_minutes_ldelta"] < f["z_minutes_ldelta"] and out["z_minutes_lvacbig"] > none["z_minutes_lvacbig"]
    assert 7 not in h.regulars(2, 2027, None)[0]                          # 新隊只得一場，未夠主力
    assert h.features(3, 2027, 5, "F", {}) == {c: 0.0 for c in F.L_COLS}  # 冇賽事 = 零（同 build.py）


# ── 5. absence_context：每種名單問題都寫原因，唔當冇人傷 ─────────────────────────────────
NOW = datetime(2026, 11, 5, 10, 0, tzinfo=timezone.utc)


def _context(**change):
    rows = _team_history()
    raw = [dict(r, name=_alpha(r["athlete_id"])) for r in rows]
    absence = {"injuries": {"AAA": {_alpha(1): "Out", _alpha(3): "Day-To-Day"}, "BBB": {}},
               "captured": {"AAA": (NOW - timedelta(minutes=5)).isoformat(), "BBB": (NOW - timedelta(minutes=5)).isoformat()},
               "now": NOW, "tip": "2026-11-05T17:00:00Z"}                 # 下午場：美東 12:00
    absence.update(change.pop("absence", {}))
    if "raw" in change:
        raw = change.pop("raw")(raw)
    return F.absence_context(absence, raw, rows, 2027, "2026-11-05", [("AAA", 1), ("BBB", 2)],
                             {("AAA", "5"): "F"}, {"AAA": {"5": {}}, "BBB": {}})


def test_absence_context_available_and_json_safe():
    block = _context()
    assert block["status"] == "available" and block["exp"] == F.ABSENCE_EXP and block["contract"] == F.ABSENCE_CONTRACT
    # 全隊主力名單（regulars(…, None)，唔排除任何人）：5 號自己都打足四場 × 20 分鐘，所以喺度（覆核甲 4）；
    # 逐人計特徵時先排除自己（下一行 features 對 regulars(…, 5) = {1, 2, 3}）。
    assert block["lists"]["AAA"]["regulars"] == {"1": "Out", "2": "none", "3": "DTD", "5": "none"}
    assert block["bound"] == {"AAA": (NOW - timedelta(minutes=5)).isoformat(), "BBB": (NOW - timedelta(minutes=5)).isoformat()}
    f = block["features"]["AAA"]["5"]
    assert list(f) == F.L_COLS and all(type(v) is float for v in f.values())
    assert f == {c: float(v) for c, v in _history(_team_history()).features(1, 2027, 5, "F", {1: "Out", 3: "DTD"}).items()}
    json.dumps(block, allow_nan=False)


@pytest.mark.parametrize("change, reason", [
    ({"absence": {"injuries": None}}, "list_missing:all"),
    ({"absence": {"injuries": {"AAA": {}}}}, "list_missing:BBB"),
    ({"absence": {"captured": {"AAA": NOW.isoformat()}}}, "list_unreadable:BBB"),
    ({"absence": {"captured": {"AAA": "yesterday", "BBB": NOW.isoformat()}}}, "list_unreadable:AAA"),
    ({"absence": {"injuries": {"AAA": {_alpha(1): None}, "BBB": {}}}}, "list_unreadable:AAA"),
    ({"absence": {"captured": {"AAA": (NOW + timedelta(seconds=1)).isoformat(), "BBB": NOW.isoformat()}}}, "list_after_capture:AAA"),
    ({"absence": {"captured": {"AAA": (NOW - timedelta(minutes=31)).isoformat(), "BBB": NOW.isoformat()}}}, "list_stale:AAA"),
    ({"absence": {"tip": (NOW - timedelta(minutes=6)).isoformat()}}, "list_after_tip:AAA"),
    ({"raw": lambda raw: [dict(r, name="") if r["athlete_id"] == 2 else r for r in raw]}, "name_missing:AAA"),
])
def test_absence_context_reasons(change, reason):
    block = _context(**change)
    assert block["status"] == reason and "features" not in block


def test_afternoon_game_and_point_in_time_history():
    """下午場：21:00 悉尼名單（美東早上）准用；當日同之後嘅 box 一格都唔准影響（game_context 只餵 game_day 之前）。"""
    early = _context(absence={"captured": {"AAA": "2026-11-05T09:58:00Z", "BBB": "2026-11-05T09:58:00Z"}})
    assert early["status"] == "available"
    later = _team_history() + [_row("2026-11-05", 999, 2, 1, "C", 40, REB=30.0)]
    current = [r for r in later if r["date"] < "2026-11-05"]
    block = F.absence_context({"injuries": {"AAA": {}, "BBB": {}}, "captured": {"AAA": NOW.isoformat(), "BBB": NOW.isoformat()},
                               "now": NOW, "tip": None}, [dict(r, name=_alpha(r["athlete_id"])) for r in later], current, 2027,
                              "2026-11-05", [("AAA", 1), ("BBB", 2)], {("AAA", "5"): "F"}, {"AAA": {"5": {}}, "BBB": {}})
    assert block["features"]["AAA"]["5"]["z_minutes_ldelta"] < 0          # B 上一場缺陣（今日嗰場未入歷史）


def test_game_context_without_absence_is_unchanged_and_with_it_adds_one_block(synthetic, monkeypatch):
    prior = F.normalize([F.from_hoopr(r) for r in synthetic[2026]], 2026, min_team_games=40)
    teams = {F.canonical_team_abbr(v): k for k, v in BASE.TEAMS.items()}
    monkeypatch.setattr(F, "load_prior", lambda path=None: (prior, {}, teams, {"season": 2026}))
    raw = [dict(F.from_hoopr(r), name=_alpha(r["athlete_id"])) for r in synthetic[2027]]
    calls = []

    def records(*a, **k):
        calls.append(k.get("names", False))
        return [dict(r) for r in raw], {"games": 1, "games_without_meta": 0}
    monkeypatch.setattr(F, "espn_records", records)
    game = {"season": {"type": 2}, "away": {"abbreviation": "AAA", "id": "1"}, "home": {"abbreviation": "GSW", "id": "6"}}
    players = {"AAA": [{"player_id": 100}, {"player_id": 101}], "GSW": [{"player_id": 601}]}
    day = datetime(2026, 11, 12, tzinfo=timezone.utc).date()
    plain = F.game_context("2026-27", "11/11/2026", day, game, players)
    assert "absence" not in plain and calls == [False]
    absence = {"injuries": {"AAA": {_alpha(101): "Out"}, "GSW": {}}, "captured": {"AAA": NOW.isoformat(), "GSW": NOW.isoformat()},
               "now": NOW + timedelta(minutes=1), "tip": "2026-11-13T00:00:00Z"}
    full = F.game_context("2026-27", "11/11/2026", day, game, players, absence=absence)
    assert calls[-1] is True and {k: v for k, v in full.items() if k != "absence"} == plain
    block = full["absence"]
    assert block["status"] == "available" and set(block["features"]) == {"AAA", "GSW"}
    assert set(block["features"]["AAA"]) == set(plain["features"]["AAA"])
    # 時點：game_day 當日同之後嘅 box／名全部亂改，L 欄一格都唔准變
    mangled = [dict(r, MIN=40.0, PTS=50.0, name="Zed") if r["date"] >= "2026-11-12" else r for r in raw]
    monkeypatch.setattr(F, "espn_records", lambda *a, **k: ([dict(r) for r in mangled], {"games": 1, "games_without_meta": 0}))
    assert F.game_context("2026-27", "11/11/2026", day, game, players, absence=absence)["absence"]["features"] == block["features"]


# ── 6. legs：開關關住逐位一樣；開咗而唔齊就退現行新底（唔係舊底）並寫原因 ────────────────────
class _FakeAbsence:
    columns, model_id = ["z_a", "z_minutes_lvac"], "EXP-20261231-01:abcabcabcabc"

    def distributions(self, rows):
        pmf = np.zeros(41)
        pmf[[0, 10]] = [.3, .7]
        return [{s: pmf for s in new_base.STATS} for _ in rows]


TIP = "2099-01-01T00:00:00+00:00"


def _with_absence(package, *, computed="2098-12-31T23:00:00+00:00", captured="2098-12-31T22:55:00+00:00"):
    package["meta"]["date"] = TIP
    teams = list(package["new_base"]["features"])
    package["meta"].setdefault("availability", {}).update(status="verified", team_captured_at={t: captured for t in teams})
    package["new_base"]["absence"] = {
        "status": "available", "contract": 1, "exp": "EXP-20261231-01", "computed_at": computed,
        "bound": {t: captured for t in teams},
        "lists": {t: {"captured_at": captured} for t in package["new_base"]["features"]},
        "features": {t: {pid: {"z_minutes_lvac": 5.0} for pid in ps} for t, ps in package["new_base"]["features"].items()},
        "missing": {t: {} for t in package["new_base"]["features"]}}
    return package


def _setup(monkeypatch, *, absent_model=None):
    monkeypatch.setattr(new_base, "load_model", lambda: BASE._FakeModel())
    monkeypatch.setattr(new_base, "load_absence_model", absent_model or (lambda: _FakeAbsence()))
    monkeypatch.setenv(new_base.ENV, "1")
    odds, package = BASE._game_m3(monkeypatch)
    return odds, _with_absence(package)


NEW_KEYS = {"p_new_base_absence", "p_official_new_base", "absence_status", "absence_model_id", "_p_official_new_base"}


def test_switch_defaults_on_and_off_output_is_bit_identical(monkeypatch):
    monkeypatch.delenv(new_base.ABSENCE_ENV, raising=False)
    assert new_base.absence_enabled()                                      # 未設 = 開（試上線）
    monkeypatch.setenv(new_base.ABSENCE_ENV, "0")
    assert not new_base.absence_enabled()
    for v in ("0", "", "true", "yes", "2"):
        monkeypatch.setenv(new_base.ABSENCE_ENV, v)
        assert not new_base.absence_enabled()
    monkeypatch.setenv(new_base.ABSENCE_ENV, "1")
    monkeypatch.setenv(new_base.ENV, "0")
    assert not new_base.absence_enabled()                                  # 現行新底關咗，第二模型都唔開
    monkeypatch.setenv(new_base.ENV, "1")
    assert new_base.absence_enabled()

    monkeypatch.setenv(new_base.ABSENCE_ENV, "0")
    odds, package = _setup(monkeypatch, absent_model=lambda: pytest.fail("off must not load the second model"))
    with_block, _ = build_legs(odds, package)
    stripped = copy.deepcopy(package)
    del stripped["new_base"]["absence"]
    without, _ = build_legs(odds, stripped)
    assert with_block == without and with_block
    for leg in with_block:
        assert leg.official_source == "new_base" and leg.absence_status is None and leg.p_new_base_absence is None
        assert set(leg.official_fields()) == {"official_source", "official_reason", "p_new_base", "p_official"}
        assert not NEW_KEYS & set(leg.to_dict())
    side = report.sidecar("", odds, package, with_block, [], None, {})
    for row in side["legs"] + side["two_way_legs"]:
        assert not NEW_KEYS & set(row)
    assert side == report.sidecar("", odds, stripped, without, [], None, {})


def test_switch_on_uses_second_model_and_keeps_current_base_as_control(monkeypatch):
    odds, package = _setup(monkeypatch)
    monkeypatch.setenv(new_base.ABSENCE_ENV, "0")
    base_only, _ = build_legs(odds, package)
    monkeypatch.setenv(new_base.ABSENCE_ENV, "1")
    estimates = {}
    legs, _ = build_legs(odds, package, estimates=estimates)
    assert len(legs) == len(base_only) > 0
    for a, b in zip(base_only, legs):
        assert b.official_source == "new_base_absence" and b.absence_status == "used"
        assert b.absence_model_id == _FakeAbsence.model_id
        assert b.p_new_base == a.p_new_base and b.p_official_new_base == a.p_official   # 現行新底照計、照封存
        assert b.p_official == model.ms2_prob(b.stat, b.price, b.p_new_base_absence)
        assert (b.p_final, b.probability_model_id) == (a.p_final, a.probability_model_id)
        row = b.official_fields("under", digits=4)
        assert row["p_official_new_base"] == round(1 - a.p_official, 4) and row["p_new_base_absence"] == round(1 - b.p_new_base_absence, 4)
    assert any(a.p_official != b.p_official for a, b in zip(base_only, legs))
    assert {e["model_id"] for e in estimates.values()} == {_FakeAbsence.model_id}


def _write_manifest(monkeypatch, tmp_path, entry):
    path = tmp_path / "absence.json"
    path.write_text(json.dumps({"trees": entry}))
    monkeypatch.setattr(new_base, "ABSENCE_MANIFEST", path)
    monkeypatch.setenv(new_base.ABSENCE_DIR_ENV, str(tmp_path))


def _wrong_exp_model(monkeypatch, tmp_path):
    BASE._tiny_model(tmp_path)                                             # exp = EXP-T → 唔係第二模型
    _write_manifest(monkeypatch, tmp_path, {"file": "trees.npz", "sha256": new_base._sha256(tmp_path / "trees.npz")})


CASES = {
    "no_block": (lambda p, m, t: p["new_base"].pop("absence"), "absence:no_package_features"),
    "list_missing": (lambda p, m, t: p["new_base"]["absence"].update(status="list_missing:AAA"), "absence:list_missing:AAA"),
    "list_dropped": (lambda p, m, t: p["new_base"]["absence"]["lists"].pop("BBB"), "absence:list_missing:BBB"),
    "contract": (lambda p, m, t: p["new_base"]["absence"].update(contract=2), "absence:contract_mismatch"),
    "stale": (lambda p, m, t: p["new_base"]["absence"]["lists"]["AAA"].update(captured_at="2098-12-31T22:29:00+00:00"),
              "absence:list_stale:AAA"),
    "after_capture": (lambda p, m, t: p["new_base"]["absence"]["lists"]["AAA"].update(captured_at="2098-12-31T23:00:01+00:00"),
                      "absence:list_after_capture:AAA"),
    "after_tip": (lambda p, m, t: p["meta"].update(date="2098-12-31T22:59:00+00:00"), "absence:computed_after_tip"),
    "unreadable": (lambda p, m, t: p["new_base"]["absence"]["lists"]["AAA"].update(captured_at=None), "absence:list_unreadable:AAA"),
    "player_missing": (lambda p, m, t: p["new_base"]["absence"]["features"]["AAA"].pop("AAA0"), "absence:game_missing_features"),
    "nan_column": (lambda p, m, t: p["new_base"]["absence"]["features"]["AAA"]["AAA0"].update(z_minutes_lvac=float("nan")),
                   "absence:game_missing_features"),
    "player_reason": (lambda p, m, t: p["new_base"]["absence"]["missing"]["AAA"].update(AAA0="missing_feature:z_minutes_lvac"),
                      "absence:game_missing_features"),
    "error_block": (lambda p, m, t: p["new_base"].update(absence={"status": "error:KeyError"}), "absence:error:KeyError"),
    # 覆核甲 1：21:00 更新咗名單（team_captured_at 換咗）→ 19:00 嘅 L 塊唔准用
    "superseded": (lambda p, m, t: p["meta"]["availability"]["team_captured_at"].update(AAA="2098-12-31T23:30:00+00:00"),
                   "absence:list_superseded"),
    "unbound": (lambda p, m, t: p["new_base"]["absence"].pop("bound"), "absence:list_superseded"),
    "list_unverified": (lambda p, m, t: p["meta"]["availability"].update(status="unverified"), "absence:list_superseded"),
    "manifest_unset": (lambda p, m, t: (m.setattr(new_base, "load_absence_model", REAL_LOAD_ABSENCE),
                                        _write_manifest(m, t, {"file": "x.npz", "sha256": None})),
                       "absence:model_unavailable:manifest_unset"),
    "file_missing": (lambda p, m, t: (m.setattr(new_base, "load_absence_model", REAL_LOAD_ABSENCE),
                                      _write_manifest(m, t, {"file": "x.npz", "sha256": "0" * 64})),
                     "absence:model_unavailable:file_missing"),
    "sha_mismatch": (lambda p, m, t: (m.setattr(new_base, "load_absence_model", REAL_LOAD_ABSENCE),
                                      _write_manifest(m, t, {"file": "x.npz", "sha256": "0" * 64}),
                                      (t / "x.npz").write_bytes(b"not the model")),
                     "absence:model_unavailable:sha_mismatch"),
    "wrong_model": (lambda p, m, t: (m.setattr(new_base, "load_absence_model", REAL_LOAD_ABSENCE),
                                     _wrong_exp_model(m, t)), "absence:model_unavailable:columns"),
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_every_fallback_keeps_current_new_base_and_says_why(monkeypatch, tmp_path, case):
    odds, package = _setup(monkeypatch)
    monkeypatch.setenv(new_base.ABSENCE_ENV, "1")
    change, reason = CASES[case]
    change(package, monkeypatch, tmp_path)
    legs, _ = build_legs(odds, package)
    assert legs
    for leg in legs:
        assert leg.official_source == "new_base"                          # 退現行新底，唔係舊底
        assert leg.p_official == model.ms2_prob(leg.stat, leg.price, leg.p_new_base) == leg.p_official_new_base
        assert leg.p_new_base_absence is None and leg.absence_model_id is None
        assert leg.official_fields()["absence_status"] == leg.absence_status
    statuses = {leg.absence_status for leg in legs}
    if case in ("player_missing", "nan_column", "player_reason"):
        mine = {leg.absence_status for leg in legs if leg.player_id == "AAA0"}
        want = {"player_missing": "absence:missing_feature:absence_player", "nan_column": "absence:missing_feature:z_minutes_lvac",
                "player_reason": "absence:missing_feature:z_minutes_lvac"}[case]
        assert mine == {want} and reason in statuses
    else:
        assert statuses == {reason}


def test_old_base_fallback_never_loads_second_model(monkeypatch):
    odds, package = _setup(monkeypatch, absent_model=lambda: pytest.fail("base incomplete must not load second model"))
    monkeypatch.setenv(new_base.ABSENCE_ENV, "1")
    package["new_base"]["missing"] = {"AAA": {"AAA0": "history_lt5"}}
    legs, _ = build_legs(odds, package)
    assert legs and all(l.official_source == "legacy" and l.absence_status == "absence:base_unavailable"
                        and l.p_official == l.p_final == l.p_official_new_base for l in legs)


# ── 7. 收據／快取鍵、extractor、tracker、撤回判決、匯出守門 ─────────────────────────────────
def test_report_inputs_unchanged_when_off(tmp_path, monkeypatch):
    import nba_orchestrator as o
    engine = tmp_path / "engine"
    engine.mkdir()
    (engine / "model.py").write_text("# fixture")
    monkeypatch.setattr(o, "ENGINE_DIR", str(engine))
    odds, extractor = tmp_path / "odds.json", tmp_path / "x.json"
    odds.write_text("{}")
    extractor.write_text(json.dumps({"meta": {"availability": {"status": "verified", "team_captured_at": {"AAA": TIP}}}, "new_base": {"status": "available", "features": {}, "missing": {},
                                                              "absence": {"status": "available", "bound": {"AAA": TIP}}}}))
    monkeypatch.setattr(new_base, "available_model", lambda: (BASE._FakeModel(), None))
    monkeypatch.setattr(new_base, "available_absence_model", lambda: (_FakeAbsence(), None))
    monkeypatch.setenv(new_base.ABSENCE_ENV, "0")
    before = o.report_inputs(str(odds), str(extractor))
    (engine / "new_base_absence_model.json").write_text("{}")
    after = o.report_inputs(str(odds), str(extractor))
    assert before == after and not any("absence" in k for k in after) and not any("absence" in k for k in after["engine"])
    monkeypatch.setenv(new_base.ABSENCE_ENV, "1")
    on = o.report_inputs(str(odds), str(extractor))
    assert on["new_base_absence_enabled"] is True and on["new_base_absence_model"] == _FakeAbsence.model_id
    assert "new_base_absence_model.json" in on["engine"]
    assert {k: v for k, v in on.items() if "absence" not in k and k != "engine"} == {k: v for k, v in after.items() if k != "engine"}


def test_2100_list_refresh_invalidates_1900_l_block(monkeypatch):
    """覆核甲 1 重現：19:00 計 L，21:00 refresh_availability（球員由 Out 變冇列、相隔兩個鐘）→ 舊 L 唔准用，
    全部腿退現行新底並寫 list_superseded；102 欄唔郁、主流程照當齊。"""
    import nba_orchestrator as o
    from nba_availability import InjuryMap, availability_metadata, refresh_availability
    odds, package = _setup(monkeypatch)
    monkeypatch.setenv(new_base.ABSENCE_ENV, "1")
    used, _ = build_legs(odds, package)
    assert used and all(l.official_source == new_base.ABSENCE_SOURCE for l in used)
    assert o._new_base_cache_current(package)

    names = [f"N{c} Tester" for c in "abcde"]
    at19, at21 = datetime(2098, 12, 31, 8, 0, tzinfo=timezone.utc), datetime(2098, 12, 31, 10, 0, tzinfo=timezone.utc)
    mini = {"meta": {"date": TIP, "away": {"abbr": "AAA"}, "home": {"abbr": "BBB"},
                     "availability": availability_metadata({t: InjuryMap({names[0]: "Out"}, names, at19.isoformat())
                                                            for t in ("AAA", "BBB")})},
            "injuries": {"AAA": {names[0]: "Out"}, "BBB": {names[0]: "Out"}}, "players": {},
            "new_base": copy.deepcopy(package["new_base"])}
    mini["new_base"]["absence"]["bound"] = {t: at19.isoformat() for t in ("AAA", "BBB")}
    assert new_base.absence_bound(mini, mini["new_base"]["absence"])
    fresh = refresh_availability(mini, fetch=lambda team: InjuryMap({}, names, at21.isoformat()), now=at21)
    assert fresh["new_base"] == mini["new_base"]                          # 刷名單唔郁新底塊……
    assert not new_base.absence_bound(fresh, fresh["new_base"]["absence"])  # ……但舊 L 塊即刻失效

    package["meta"]["availability"]["team_captured_at"] = {t: at21.isoformat() for t in package["new_base"]["features"]}
    legs, _ = build_legs(odds, package)
    assert len(legs) == len(used)
    for before, after in zip(used, legs):
        assert after.official_source == "new_base" and after.absence_status == "absence:list_superseded"
        assert after.p_official == before.p_official_new_base == after.p_official_new_base
        assert after.p_new_base_absence is None
    assert o._new_base_cache_current(package)                             # 102 欄本身仍然齊，主流程唔受 L 影響


def _refresh(monkeypatch, tmp_path, fresh, *, on=True):
    """跑真 _refresh_new_base（只換 game_context 同寫檔）：原有已驗證 102 欄＋開關開。回 (原塊, 寫出嘅塊)。"""
    import nba_extractor as X
    tip = "2099-01-02T00:00:00Z"
    game = {"game_id": "9", "date": tip, "season": {"type": 2}, "away": {"abbreviation": "AAA"}, "home": {"abbreviation": "BBB"}}
    captured = {"AAA": "2099-01-01T10:00:00+00:00", "BBB": "2099-01-01T10:00:01+00:00"}
    meta = {"game_id": "9", "date": tip, "roster_season": X.nba_season_for_date(tip), "history_date_to": X.history_date_to(tip),
            "away": {"abbr": "AAA"}, "home": {"abbr": "BBB"},
            "availability": {"status": "verified", "team_captured_at": captured}}
    old = {"status": "available", "contract": F.CONTRACT, "exp": F.EXP, "season": meta["roster_season"],
           "history_date_to": meta["history_date_to"], "game_day": "2099-01-01", "source": {"games": 3},
           "features": {"AAA": {"1": {"z_a": 1.25}}, "BBB": {"2": {"z_a": 0.5}}}, "missing": {"AAA": {}, "BBB": {}}}
    path = tmp_path / "nba_game_data_AAA_BBB.json"
    path.write_text(json.dumps({"meta": meta, "players": {"AAA": [], "BBB": []}, "injuries": {"AAA": {}, "BBB": {}},
                                "new_base": old}))
    if on:
        monkeypatch.setenv(new_base.ABSENCE_ENV, "1")
    else:
        monkeypatch.setenv(new_base.ABSENCE_ENV, "0")
    monkeypatch.setenv(new_base.ENV, "1")
    monkeypatch.setattr(F, "game_context", lambda *a, **k: copy.deepcopy(fresh(old, k)))
    written = []
    monkeypatch.setattr(X, "_write_verified_package", lambda p, pkg, expected=None: written.append(pkg))
    X._refresh_new_base(str(path), game, absence=True)
    return old, written[0]["new_base"], captured


def test_l_refresh_failure_never_touches_verified_102_columns(monkeypatch, tmp_path):
    """覆核甲 3：開關開咗、原有 102 欄已驗證，只欠 L → 補算失敗（ESPN 歷史暫缺一場）都唔准覆蓋 102 欄，
    L 寫原因退現行新底；正式機率同未補算前一樣。"""
    old, got, captured = _refresh(monkeypatch, tmp_path, lambda old, k: {"status": "history_incomplete", "source": {"games": 2}})
    assert {k: v for k, v in got.items() if k != "absence"} == old
    assert got["absence"]["status"] == "base_refresh_failed:history_incomplete" and got["absence"]["bound"] == captured
    old, got, _ = _refresh(monkeypatch, tmp_path, lambda old, k: {"status": "error", "error": "Timeout"})
    assert {k: v for k, v in got.items() if k != "absence"} == old and got["absence"]["status"] == "base_refresh_failed:error"
    changed = lambda old, k: {**copy.deepcopy(old), "features": {"AAA": {"1": {"z_a": 9.0}}, "BBB": {"2": {"z_a": 0.5}}},
                              "absence": {"status": "available", "bound": {"AAA": TIP}}}
    old, got, _ = _refresh(monkeypatch, tmp_path, changed)
    assert {k: v for k, v in got.items() if k != "absence"} == old and got["absence"]["status"] == "base_changed"
    good = {"status": "available", "contract": 1, "exp": F.ABSENCE_EXP, "bound": {}, "features": {}, "missing": {}}
    same = lambda old, k: {**copy.deepcopy(old), "source": {"games": 3, "current_rows": 1}, "absence": dict(good)}
    old, got, _ = _refresh(monkeypatch, tmp_path, same)
    assert {k: v for k, v in got.items() if k != "absence"} == old and got["absence"] == good   # 102 一樣 → 只換 L 塊

    # 覆核丙 3 串連：真正補算合併（_refresh_new_base 用嘅 _keep_verified_base）嘅輸出直接交 build_legs，
    # 正式機率同原有 102 欄（冇 L）一模一樣
    import nba_extractor as X
    odds, package = _setup(monkeypatch)
    monkeypatch.setenv(new_base.ABSENCE_ENV, "1")
    package["meta"].setdefault("history_date_to", "2098-12-30")
    package["new_base"].update(contract=F.CONTRACT, exp=F.EXP, history_date_to=package["meta"]["history_date_to"])
    before = copy.deepcopy(package)
    del before["new_base"]["absence"]
    game = {"game_id": package["meta"].get("game_id"), "date": package["meta"]["date"]}
    for failed in ({"status": "history_incomplete", "source": {"games": 2}}, {"status": "error", "error": "Timeout"}):
        refreshed = copy.deepcopy(package)
        refreshed["new_base"] = X._keep_verified_base(refreshed, copy.deepcopy(package["new_base"]), failed, game)
        status = refreshed["new_base"]["absence"]["status"]
        assert status == f"base_refresh_failed:{failed['status']}"
        assert {k: v for k, v in refreshed["new_base"].items() if k != "absence"} == before["new_base"]
        a, _ = build_legs(odds, before)
        b, _ = build_legs(odds, refreshed)
        assert a and [(l.official_source, l.p_official, l.p_new_base) for l in a] == [
            (l.official_source, l.p_official, l.p_new_base) for l in b]
        assert all(l.official_source == "new_base" and l.absence_status == f"absence:{status}" for l in b)


def test_l_refresh_off_or_without_verified_base_keeps_old_behaviour(monkeypatch, tmp_path):
    failed = lambda old, k: {"status": "history_incomplete"}
    _, got, _ = _refresh(monkeypatch, tmp_path, failed, on=False)
    assert got == {"status": "history_incomplete"}                        # 開關關住：同改動前一樣用新計結果
    import nba_extractor as X
    monkeypatch.setenv(new_base.ABSENCE_ENV, "1")
    for broken in (None, {"status": "history_incomplete"}, {"status": "available", "features": {}, "missing": {}}):
        assert X._keep_verified_base({"meta": {}}, broken, {"status": "x"}, {}) == {"status": "x"}


def test_report_inputs_survive_missing_absence_manifest(tmp_path, monkeypatch):
    """覆核甲 7：第二模型 manifest 唔見咗 → 收據照出（L 退現行新底），唔准拋 FileNotFoundError 阻停成場。"""
    import nba_orchestrator as o
    engine = tmp_path / "engine"
    engine.mkdir()
    (engine / "model.py").write_text("# fixture")
    monkeypatch.setattr(o, "ENGINE_DIR", str(engine))
    odds, extractor = tmp_path / "odds.json", tmp_path / "x.json"
    odds.write_text("{}")
    extractor.write_text(json.dumps({"meta": {"availability": {"status": "verified", "team_captured_at": {"AAA": TIP}}}, "new_base": {"status": "available", "features": {}, "missing": {},
                                                              "absence": {"status": "available", "bound": {"AAA": TIP}}}}))
    monkeypatch.setattr(new_base, "available_model", lambda: (BASE._FakeModel(), None))
    monkeypatch.setattr(new_base, "ABSENCE_MANIFEST", tmp_path / "missing.json")
    monkeypatch.setattr(new_base, "load_absence_model", REAL_LOAD_ABSENCE)
    monkeypatch.setenv(new_base.ENV, "1")
    monkeypatch.setenv(new_base.ABSENCE_ENV, "1")
    got = o.report_inputs(str(odds), str(extractor))
    assert got["engine"]["new_base_absence_model.json"] == "unreadable:FileNotFoundError"
    assert got["new_base_absence_model"] == "model_unavailable:manifest_unreadable"


def test_extractor_passes_same_package_injuries_only_when_on(monkeypatch):
    import nba_extractor as X
    from nba_availability import InjuryMap
    seen = []
    monkeypatch.setattr(F, "game_context", lambda *a, **k: seen.append(k) or {"status": "available"})
    fresh = InjuryMap({"Big Man": "Out"}, ["big man"], "2026-12-29T10:00:00+00:00")
    package = {"meta": {"roster_season": "2026-27", "date": "2026-12-30T00:00:00Z",
                        "availability": {"status": "verified", "team_captured_at": {"BBB": "2026-12-29T10:01:00+00:00"}}},
               "players": {}, "injuries": {"AAA": fresh, "BBB": {}}}
    game = {"date": "2026-12-30T00:00:00Z", "season": {"type": 2}}
    monkeypatch.setenv(new_base.ABSENCE_ENV, "0")
    X._set_new_base(package, game)
    assert seen == [{}]
    X._set_new_base(package, game, absence=True)                           # 開關關住：獨立步驟都唔計
    monkeypatch.setenv(new_base.ABSENCE_ENV, "1")
    X._set_new_base(package, game)                                         # 102 欄補算永遠唔計 L，唔會俾佢拖慢或者拖冧
    assert seen == [{}, {}, {}]
    X._set_new_base(package, game, absence=True)
    got = seen[-1]["absence"]
    assert got["injuries"] is package["injuries"] and got["tip"] == "2026-12-30T00:00:00Z"
    assert got["captured"] == {"AAA": "2026-12-29T10:00:00+00:00", "BBB": "2026-12-29T10:01:00+00:00"}


def test_tracker_registers_rollback_only_when_switch_on(monkeypatch):
    import nba_forward_tracker as tracker
    test = next(t for t in tracker.FORWARD_TESTS if t.test == "ABSENCE_BASE_60")
    assert (ROOT / test.script).is_file() and test.experiment == "EXP-20261231-01"
    monkeypatch.setenv(new_base.ABSENCE_ENV, "0")
    assert test not in tracker._enabled_tests(tracker.FORWARD_TESTS)
    monkeypatch.setenv(new_base.ABSENCE_ENV, "1")
    assert test in tracker._enabled_tests(tracker.FORWARD_TESTS)
    assert "建議撤回" in tracker._verdict({"test": "ABSENCE_BASE_60", "verdict": "recommend_rollback"})
    assert tracker._verdict({"test": "ABSENCE_BASE_60", "verdict": "keep"}).startswith("維持")


def test_rollback_verdict_is_frozen_and_pairs_new_with_current_base():
    ev = _load(PATCH / "forward_eval.py", "_absence_forward_eval")
    from frozen_specs import NBA as SPECS
    days = [f"2027-{1 + i // 28:02}-{1 + i % 28:02}" for i in range(60)]
    spec = SPECS["ABSENCE_BASE_60"]
    assert spec.recompute({"days": 60, "used_days": days, "ci95": [1e-5, 2e-3]}) == "recommend_rollback"
    assert spec.recompute({"days": 60, "used_days": days, "ci95": [-1e-3, 2e-3]}) == "keep"     # 跨零 = 維持
    assert spec.recompute({"days": 60, "used_days": days, "ci95": [-3e-3, -1e-3]}) == "keep"    # 更好都只係維持
    over = {"price_at_model": 1.9, "team": "AAA", "player_id": "1", "tip_off": TIP, "absence_status": "used",
            "official_source": "new_base_absence", "p_official": .6, "p_official_new_base": .55}
    under = {**over, "p_official": .4, "p_official_new_base": .45}
    ev._validate_pair(over, under)
    assert ev._delta(over, {"outcome": "hit"}) == pytest.approx(-math.log(.6) + math.log(.55))
    assert ev._delta(over, {"outcome": "void"}) is None
    with pytest.raises(ValueError):
        ev._validate_pair({**over, "official_source": "new_base"}, {**under, "official_source": "new_base"})
    fallback = {**over, "official_source": "new_base", "absence_status": "absence:list_stale:AAA", "p_official_new_base": .6}
    ev._validate_pair(fallback, {**fallback, "p_official": .4, "p_official_new_base": .4})
    assert ev._delta(fallback, {"outcome": "miss"}) == 0
    assert not ev._switched_on({"official_source": "new_base"}) and ev._switched_on(over)


def test_export_accepts_only_own_colab_final_and_exact_columns(tmp_path):
    ex = _load(PATCH / "export_absence_base.py", "_absence_export")
    good = tmp_path / "nba-absence-final-20261231" / "attempt-1"
    good.mkdir(parents=True)
    (good / "final_L.pkl").write_bytes(b"x")
    (good / "summary.json").write_text(json.dumps({"part": "final", "arms": ["base", "L"]}))
    assert ex.check_source(good / "final_L.pkl") == (good / "final_L.pkl").resolve()
    other = tmp_path / "someone-else" / "attempt-1"
    other.mkdir(parents=True)
    (other / "final_L.pkl").write_bytes(b"x")
    (other / "summary.json").write_text(json.dumps({"part": "final", "arms": ["L"]}))
    for bad in (other / "final_L.pkl", good / "final_base.pkl"):
        with pytest.raises(SystemExit):
            ex.check_source(bad)
    (good / "summary.json").write_text(json.dumps({"part": "p1", "arms": ["L"]}))
    with pytest.raises(SystemExit):
        ex.check_source(good / "final_L.pkl")
    base = [f"z_base_{i}" for i in range(102)]
    m = {"exp": "EXP-20261231-01", "arm": "L", "columns": base + F.L_COLS, "edges": ex.EDGES, "ymax": ex.YMAX, "mids": [1.0] * 12,
         **{s: {"two": b"", "direct": b"", "q": [], "q3": [], "rounds": []} for s in ex.STATS}}
    assert ex.check_model(m, F.L_COLS) == base + F.L_COLS
    for broken in ({**m, "columns": F.L_COLS + base}, {**m, "exp": "EXP-20261224-47"}, {**m, "columns": base}):
        with pytest.raises(SystemExit):
            ex.check_model(broken, F.L_COLS)


def _colab_attempt(tmp_path):
    ex = _load(PATCH / "export_absence_base.py", "_absence_export_done")
    queue = tmp_path / "colab_queue"
    attempt = queue / "results" / ex.JOB / "attempt-2"
    attempt.mkdir(parents=True)
    (attempt / "final_L.pkl").write_bytes(b"pkl")
    (attempt / "summary.json").write_text(json.dumps({"part": "final", "arms": ["base", "L"]}))
    (queue / "done").mkdir()
    outputs = [{"path": str(attempt / n), "bytes": 1, "sha256": hashlib.sha256((attempt / n).read_bytes()).hexdigest()}
               for n in ("final_base.pkl", "final_L.pkl", "summary.json") if (attempt / n).exists()]
    record = {"id": ex.JOB, "outcome": "ok", "outputs": outputs}
    (queue / "done" / f"{ex.JOB}.json").write_text(json.dumps(record))
    return ex, attempt, queue / "done" / f"{ex.JOB}.json", record


def test_export_binds_colab_done_record_sha(tmp_path, monkeypatch):
    """覆核丙：pkl／summary 一定要喺 Colab 完成紀錄 outputs 入面、sha 對得上；冇就停。完成紀錄 sha 寫入來源。
    第二輪甲 5：完成紀錄只由正式 control root 攞；outcome 一定要係 ok（冇 outcome 唔收）；另一個目錄同結構都唔收。"""
    ex, attempt, done, record = _colab_attempt(tmp_path)
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    control = ex.control_root(ROOT)
    assert control == tmp_path.resolve()
    got = ex.check_done(attempt / "final_L.pkl", control)
    assert got["colab_done_record_sha256"] == hashlib.sha256(done.read_bytes()).hexdigest()
    assert got["source_final_pkl_sha256"] == hashlib.sha256(b"pkl").hexdigest()
    no_outcome = {k: v for k, v in record.items() if k != "outcome"}
    for broken in ({**record, "id": "someone-else"}, {**record, "outcome": "failed"}, no_outcome,
                   {**record, "outputs": record["outputs"][:1]},
                   {**record, "outputs": [dict(o, sha256="0" * 64) for o in record["outputs"]]}):
        done.write_text(json.dumps(broken))
        with pytest.raises(SystemExit):
            ex.check_done(attempt / "final_L.pkl", control)
    done.write_text(json.dumps(record))
    other = tmp_path / "not-control"                                          # 同結構、同 job、sha 啱，但唔係正式 control root
    _, other_attempt, _, _ = _colab_attempt(other)
    with pytest.raises(SystemExit):
        ex.check_done(other_attempt / "final_L.pkl", control)
    (attempt / "final_L.pkl").write_bytes(b"changed after Colab")            # 本機換過 pkl
    with pytest.raises(SystemExit):
        ex.check_done(attempt / "final_L.pkl", control)
    done.unlink()
    with pytest.raises(SystemExit):
        ex.check_done(attempt / "final_L.pkl", control)


def test_export_smoke_rows_never_publish_and_full_needs_every_row(tmp_path):
    """覆核甲 6：--rows 試跑永遠唔改名、唔寫 manifest；完整驗收要核對行數 = 全部行數先發佈。"""
    ex = _load(PATCH / "export_absence_base.py", "_absence_export_publish")
    manifest = tmp_path / "manifest.json"
    original = json.dumps({"exp": "EXP-20261231-01", "trees": {"file": "t.npz", "sha256": None}}) + "\n"
    manifest.write_text(original)
    tmp, final = tmp_path / "t.npz.rows1.tmp", tmp_path / "t.npz"
    tmp.write_bytes(b"trees")
    prov = {"trees_sha256": hashlib.sha256(b"trees").hexdigest(), "source_final_pkl_sha256": "a" * 64,
            "source_summary_sha256": "b" * 64, "colab_done_record_sha256": "c" * 64}
    for checked in (1, 100):                                              # 抽中嘅行全部啱、甚至抽晒都唔准發佈
        assert ex.publish(tmp, final, manifest, prov, smoke=True, checked=checked, total=100, worst=0.0) is False
    assert not final.exists() and tmp.exists() and manifest.read_text() == original
    for checked, total, worst in ((99, 100, 0.0), (0, 0, 0.0), (100, 100, 2e-9), (100, 100, float("nan"))):
        with pytest.raises(SystemExit):
            ex.publish(tmp, final, manifest, prov, smoke=False, checked=checked, total=total, worst=worst)
    assert not final.exists() and manifest.read_text() == original
    with pytest.raises(SystemExit):                                       # 驗算之後樹檔變咗
        ex.publish(tmp, final, manifest, {**prov, "trees_sha256": "d" * 64}, smoke=False, checked=100, total=100, worst=0.0)
    assert ex.publish(tmp, final, manifest, prov, smoke=False, checked=100, total=100, worst=1e-10) is True
    trees = json.loads(manifest.read_text())["trees"]
    assert final.exists() and not tmp.exists() and trees["sha256"] == prov["trees_sha256"] and trees["rows_checked"] == 100
    assert trees["colab_done_record_sha256"] == "c" * 64 and trees["source_summary_sha256"] == "b" * 64


def test_rollback_monitor_starts_on_switch_day():
    ev = _load(PATCH / "forward_eval.py", "_absence_forward_eval_start")
    assert ev.START == "2027-01-01"


# ── 8. 顯示：只有一份標籤定義，report／run／Telegram 卡／dashboard 全部 import ────────────────────
def test_display_labels_are_single_source_and_off_is_unchanged():
    from nba_engine import featured
    assert featured.ABSENCE_SOURCE == new_base.ABSENCE_SOURCE
    assert featured.ABSENCE_LABEL == "新模型＋傷停名單（試上線・監察中）"
    assert "21:00" not in featured.ABSENCE_TOOLTIP                         # 覆核甲 3：朝早更新名單都照用，唔准寫死時段
    for word in ("賽前傷停名單", "上場時間", "出手", "籃板", "歷史五季準過之前新底", "未證明贏莊家"):
        assert word in featured.ABSENCE_TOOLTIP
    assert featured.trial_badge([{"official_source": "new_base"}]) == {"label": featured.NEW_BASE_LABEL,
                                                                        "tooltip": featured.NEW_BASE_TOOLTIP}
    assert featured.trial_badge([{"official_source": "new_base"}, {"official_source": "new_base_absence"}])["label"] == featured.ABSENCE_LABEL
    assert featured.trial_badge([{"official_source": "legacy"}]) is None
    assert featured.probability_label(True) == featured.probability_label("new_base") != featured.probability_label(False)
    assert "傷停名單" in featured.probability_label("new_base_absence")
    assert featured.probability_label("legacy") == featured.probability_label("unknown") == featured.probability_label(False)
    assert featured.fallback_reason("absence:list_superseded") == "用緊現行新底（傷停名單更新咗、未重計）"
    assert featured.fallback_reason("absence:list_stale:AAA") == "用緊現行新底（傷停名單過時：AAA）"
    assert featured.fallback_reason("absence:model_unavailable:sha_mismatch").startswith("用緊現行新底（傷停新模型檔不可用")
    assert featured.fallback_reason("history_lt5") == "球員歷史少於五場"                   # 舊原因唔變
    pick = {"official_source": "new_base", "official_reason": None}
    assert featured.base_disclosure({"featured": [pick]}, []) == {"source": "new_base", "reason": "", "all_legacy": False}
    fb = featured.base_disclosure({"featured": [{**pick, "absence_status": "absence:list_superseded"}]}, [])
    assert fb["source"] == "new_base" and fb["absence_reason"] == "用緊現行新底（傷停名單更新咗、未重計）"
    used = featured.base_disclosure({"featured": [{"official_source": "new_base_absence", "absence_status": "used"}]}, [])
    assert used["source"] == "new_base_absence" and "absence_reason" not in used


def test_card_and_report_show_absence_label_or_current_base_reason():
    import nba_featured_card as card
    from nba_engine import featured
    row = {"game_tag": "AAA_BBB", "player": "P", "market": "pts", "stat": "得分", "ou_line": 9.5, "side": "over",
           "price": 1.9, "p_model": .6, "p_fair": .5, "edge": .1, "ev": .14, "rule": featured.V3_RULE}
    off = card.card("2027-01-01", [{**row, "official_source": "new_base"}])
    assert f"{featured.NEW_BASE_LABEL}｜{featured.NEW_BASE_TOOLTIP}" in off and "現行新底" not in off
    on = card.card("2027-01-01", [{**row, "official_source": "new_base_absence", "absence_status": "used"}])
    assert f"{featured.ABSENCE_LABEL}｜{featured.ABSENCE_TOOLTIP}" in on and featured.NEW_BASE_LABEL not in on
    back = card.card("2027-01-01", [{**row, "official_source": "new_base", "absence_status": "absence:list_stale:AAA"}])
    assert "AAA@BBB 用緊現行新底（傷停名單過時：AAA）" in back
    bases = {"CCC_DDD": {"source": "new_base", "reason": "", "all_legacy": False,
                         "absence_reason": "用緊現行新底（冇傷停名單：CCC）"}}
    assert "CCC@DDD 用緊現行新底（冇傷停名單：CCC）" in card.card("2027-01-01", [], bases=bases)


def test_report_title_names_absence_model(monkeypatch):
    """覆核甲 5 重現：用 L 嘅場唔准再寫「原有里程碑模型」。"""
    odds, package = _setup(monkeypatch)
    monkeypatch.setenv(new_base.ABSENCE_ENV, "1")
    legs, _ = build_legs(odds, package)
    odds = {"away_team": "AAA", "home_team": "BBB", **odds}
    from nba_engine import featured
    official = {"featured": [{"official_source": "new_base_absence", "absence_status": "used", "rule": featured.V3_RULE,
                              "player": "P", "market": "pts", "stat": "得分", "ou_line": 9.5, "side": "over", "price": 1.9,
                              "p_model": .6, "p_fair": .5, "edge": .1, "ev": .14}], "featured_backfill": []}
    text = report.render(odds, package, legs, [], None, {"featured_official": official})
    assert featured.probability_label("new_base_absence") in text and "原有里程碑模型" not in text
    assert f"{featured.ABSENCE_LABEL}｜{featured.ABSENCE_TOOLTIP}｜傷停名單 01-01 09:55 悉尼" in text   # 實際名單時間
    official["featured"][0].update(official_source="new_base", absence_status="absence:list_superseded")
    text = report.render(odds, package, legs, [], None, {"featured_official": official})
    assert f"{featured.NEW_BASE_LABEL}｜" in text and "用緊現行新底（傷停名單更新咗、未重計）" in text


def test_absence_list_time_shows_actual_list_not_fixed_slot():
    """覆核甲 3：朝早更新（例如 11-19 ATL_OKC 06:31 名單）照用 L，顯示實際名單時間；冇時間就唔顯示。"""
    from nba_engine import featured
    pkg = {"meta": {"availability": {"status": "verified", "team_captured_at": {
        "ATL": "2026-11-18T19:31:00+00:00", "OKC": "2026-11-18T19:30:10+00:00"}}}}
    assert featured.absence_list_time(pkg) == "傷停名單 11-19 06:31 悉尼"
    for broken in ({}, {"meta": {"availability": {"status": "unverified", "team_captured_at": {"ATL": "2026-11-18T19:31:00+00:00"}}}},
                   {"meta": {"availability": {"status": "verified", "team_captured_at": {"ATL": "bad"}}}},
                   {"meta": {"availability": {"status": "verified", "team_captured_at": {}}}}):
        assert featured.absence_list_time(broken) is None


def test_report_prints_absence_fallback_when_game_has_no_pick(monkeypatch):
    """覆核甲 4 重現：全部候選過唔到門檻（pick 空），全場腿都退返現行新底 → 報告照印原因。"""
    odds, package = _setup(monkeypatch)
    monkeypatch.setenv(new_base.ABSENCE_ENV, "1")
    package["new_base"]["absence"] = {"contract": 1, "exp": "EXP-20261231-01",
                                      "status": "base_refresh_failed:history_incomplete",
                                      "bound": dict(package["new_base"]["absence"]["bound"])}
    legs, _ = build_legs(odds, package)
    assert legs and all(l.absence_status == "absence:base_refresh_failed:history_incomplete" for l in legs)
    odds = {"away_team": "AAA", "home_team": "BBB", **odds}
    official = {"featured": [], "featured_backfill": []}
    text = report.render(odds, package, legs, [], None, {"featured_official": official})
    assert "用緊現行新底（傷停資料補算失敗：history_incomplete）" in text


def test_malformed_list_time_never_stops_the_102_columns(monkeypatch):
    import nba_extractor as X
    import nba_new_base_features as F
    monkeypatch.setenv(new_base.ABSENCE_ENV, "1")
    monkeypatch.setattr(F, "game_context", lambda *a, **kw: {"status": "available", "extra": sorted(kw)})
    package = {"meta": {"roster_season": "2098-99", "availability": {"status": "verified", "team_captured_at": ["bad"]}},
               "injuries": {"AAA": {}}, "players": {}}
    X._set_new_base(package, {"date": "2099-01-02T00:00:00Z", "season": {"type": 2}}, absence=True)
    assert package["new_base"] == {"status": "available", "extra": []}


def test_base_comparison_ignores_only_last_digit_noise():
    from nba_extractor import _same_values as same
    a = {"features": {"SAC": {"1": {"x": 0.20463305493444447, "n": 3}}}, "s": "ok"}
    import copy as c
    b = c.deepcopy(a); b["features"]["SAC"]["1"]["x"] = 0.2046330549344446
    assert same(a, b) and same(a, a)
    for path, value in ((("x",), 0.2046331), (("n",), 4), (("n",), None), (("extra",), 1)):
        d = c.deepcopy(a); d["features"]["SAC"]["1"][path[0]] = value
        assert not same(a, d)


def test_absence_context_only_reads_own_team_list(monkeypatch):
    """對手同名（去咗 Jr／III 之後一樣）球員 Out，唔准套落自己隊友。"""
    seen = []
    monkeypatch.setattr(F, "past_names", lambda raw, tid, day: {1: "Gary Payton"})
    monkeypatch.setattr(F, "list_statuses", lambda injuries, past: seen.append(injuries) or {a: "none" for a in past})
    monkeypatch.setattr(F.AbsenceHistory, "regulars", lambda self, *a: ({}, {}))
    at = datetime(2098, 12, 31, 8, 0, tzinfo=timezone.utc)
    lists = {"AAA": {}, "BBB": {"Gary Payton II": "Out"}}
    got = F.absence_context({"injuries": lists, "captured": {t: at.isoformat() for t in lists}, "now": at, "tip": None},
                            [], [], 2099, "2098-12-31", [("AAA", 1), ("BBB", 2)], {}, {})
    assert got["status"] == "available" and seen == [{"AAA": {}}, {"BBB": {"Gary Payton II": "Out"}}]


@pytest.mark.parametrize("reason", ["below_15_minutes", "history_lt5"])
@pytest.mark.parametrize("mode", ["base", "absence", "at_age_limit", "stale", "at_tip", "missing_l"])
def test_priced_player_outside_population(monkeypatch, reason, mode):
    from nba_engine import featured
    odds, package = _setup(monkeypatch)
    monkeypatch.setenv(new_base.ABSENCE_ENV, "0" if mode == "base" else "1")
    base = package["new_base"]
    extra = base["absence"]
    if mode == "at_age_limit":
        captured = "2098-12-31T23:29:59+00:00"
        _with_absence(package, computed="2098-12-31T23:59:59+00:00", captured=captured)
        extra = base["absence"]
    if mode == "stale":
        extra["lists"]["AAA"]["captured_at"] = "2098-12-31T22:29:59Z"
    if mode == "at_tip":
        extra["computed_at"] = TIP
    if mode == "missing_l":
        del extra["features"]["BBB"]["BBB0"]
    full, _ = build_legs(odds, package)
    odds["player_props_two_way"] = {"rebounds": {leg.player: {"5.5": {"over": 1.9, "under": 1.9}} for leg in full}}
    del base["features"]["AAA"]["AAA0"], extra["features"]["AAA"]["AAA0"]
    base["missing"] = {"AAA": {"AAA0": reason}}
    for _ in range(2):
        estimates = {}
        legs, _ = build_legs(odds, package, estimates=estimates)
        mine = [leg for leg in legs if leg.player_id == "AAA0"]
        assert mine and all(leg.official_source == "excluded" and leg.official_reason == reason
                            and leg.p_official is None and leg.p_official_new_base is None for leg in mine)
        assert "AAA0" not in estimates
        peers = [leg for leg in legs if leg.player_id != "AAA0"]
        assert peers and all(leg.official_source == ("new_base_absence" if mode in ("absence", "at_age_limit") else "new_base")
                             for leg in peers)
        assert [leg.p_final for leg in legs] == [leg.p_final for leg in full]
        assert [leg.official_fields() for leg in peers] == [leg.official_fields() for leg in full if leg.player_id != "AAA0"]
        current = featured.candidates(odds, legs, "p_official")
        assert {c["player"] for c in current} == {leg.player for leg in peers}
        assert featured.candidates(odds, legs) == featured.candidates(odds, full)
        single = {"player_props_two_way": {"rebounds": {mine[0].player: {"5.5": {"over": 1.9, "under": 1.9}}}}}
        assert featured.game_pick(single, legs, "p_official") is None
        assert featured.backfill_pick(single, legs, [], "p_official", v3=True) is None
        side = report.sidecar("", odds, package, legs, [], None, {})
        excluded = [r for r in side["two_way_legs"] if r["player"] == mine[0].player]
        assert len(excluded) == 2 and all(r["official_reason"] == reason and r["p_official"] is None
                                          and r["p_final"] is not None for r in excluded)
        disclosure = featured.base_disclosure({}, side["legs"])
        assert disclosure["source"] == peers[0].official_source and not disclosure["all_legacy"]
        assert len(disclosure["excluded_players"]) == 1 and mine[0].player in disclosure["excluded_players"][0]


@pytest.mark.parametrize("bad", ["wrong_team", "duplicate_missing", "missing_column", "unknown_reason",
                                 "model_missing", "missing_m3", "all_excluded"])
def test_population_exception_never_masks_whole_game_fallback(monkeypatch, bad):
    odds, package = _setup(monkeypatch)
    base = package["new_base"]
    base["missing"] = {"AAA": {"AAA0": "history_lt5"}}
    del base["features"]["AAA"]["AAA0"]
    if bad == "wrong_team":
        base["missing"]["BBB"] = base["missing"].pop("AAA")
    elif bad == "duplicate_missing":
        base["missing"]["BBB"] = dict(base["missing"]["AAA"])
    elif bad == "missing_column":
        base["features"]["BBB"]["BBB0"] = {}
    elif bad == "unknown_reason":
        del base["features"]["BBB"]["BBB0"]
        base["missing"]["BBB"] = {"BBB0": "history_lt5:unverified"}
    elif bad == "missing_m3":
        player = package["players"]["BBB"][0]
        player["gamelog"] = {**player["gamelog"], "season_log": None}
    elif bad == "model_missing":
        monkeypatch.setattr(new_base, "available_model", lambda: (None, "model_unavailable:file_missing"))
    else:
        for team, players in base["features"].items():
            base["missing"].setdefault(team, {}).update(dict.fromkeys(players, "below_15_minutes"))
            players.clear()
    legs, _ = build_legs(odds, package)
    assert legs and all(l.official_source == "legacy" and l.p_final == l.p_official for l in legs)

@pytest.mark.parametrize("bad", ["unknown_missing", "wrong_team", "disputed_exclusion"])
def test_mixed_game_contradictory_absence_data_falls_back(monkeypatch, bad):
    odds, package = _setup(monkeypatch)
    monkeypatch.setenv(new_base.ABSENCE_ENV, "1")
    base = package["new_base"]
    extra = base["absence"]
    del base["features"]["AAA"]["AAA0"], extra["features"]["AAA"]["AAA0"]
    base["missing"] = {"AAA": {"AAA0": "history_lt5"}}
    if bad == "unknown_missing":
        extra["missing"]["BBB"]["BBB0"] = None
    elif bad == "wrong_team":
        extra["features"]["AAA"]["BBB0"] = extra["features"]["BBB"]["BBB0"]
    else:
        extra["missing"]["AAA"]["AAA0"] = "below_15_minutes"
    legs, _ = build_legs(odds, package)
    assert {l.official_source for l in legs if l.player_id == "AAA0"} == {"excluded"}
    assert {l.official_source for l in legs if l.player_id != "AAA0"} == {"new_base"}


def test_excluded_team_still_needs_its_absence_list(monkeypatch):
    odds, package = _setup(monkeypatch)
    monkeypatch.setenv(new_base.ABSENCE_ENV, "1")
    base = package["new_base"]
    extra = base["absence"]
    base["missing"]["AAA"] = dict.fromkeys(base["features"].pop("AAA"), "below_15_minutes")
    extra["missing"]["AAA"] = dict(base["missing"]["AAA"])
    extra["features"]["AAA"].clear()
    legs, _ = build_legs(odds, package)
    assert {l.official_source for l in legs if l.team == "BBB"} == {"new_base_absence"}
    del extra["lists"]["AAA"]
    legs, _ = build_legs(odds, package)
    assert {l.official_source for l in legs if l.team == "AAA"} == {"excluded"}
    assert {(l.official_source, l.absence_status) for l in legs if l.team == "BBB"} == {
        ("new_base", "absence:list_missing:AAA")}


def test_reapplying_to_existing_legs_replaces_official_fields(monkeypatch):
    from nba_engine.legs import _apply_official
    odds, package = _setup(monkeypatch)
    monkeypatch.setenv(new_base.ABSENCE_ENV, "1")
    estimates = {}
    legs, _ = build_legs(odds, package, estimates=estimates)
    base = package["new_base"]
    base["missing"] = {"AAA": {"AAA0": "history_lt5"}}
    del base["features"]["AAA"]["AAA0"], base["absence"]["features"]["AAA"]["AAA0"]
    for mode in ("1", "0", "broken"):
        monkeypatch.setenv(new_base.ABSENCE_ENV, mode)
        if mode == "broken":
            del base["features"]["BBB"]["BBB0"]
        _apply_official(legs, package, estimates)
        fresh_estimates = {}
        fresh, _ = build_legs(odds, package, estimates=fresh_estimates)
        assert [l.official_fields() for l in legs] == [l.official_fields() for l in fresh]
        assert estimates == fresh_estimates


def test_original_dev_reconstruction_keeps_whole_game_population(monkeypatch, tmp_path):
    quality = _load(PATCH.parent / "nba_new_base_live_20261228/live_quality.py", "_quality_population")
    odds, package = _setup(monkeypatch)
    base = package["new_base"]
    base["missing"] = {"AAA": {"AAA0": "below_15_minutes"}}
    del base["features"]["AAA"]["AAA0"]
    tip = "2026-11-12T01:00:00Z"
    odds["event_start_time"] = package["meta"]["date"] = tip
    package["meta"]["history_date_to"] = "11/10/2026"
    manifest = {"target_date": "2026-11-12", "created_at": "2026-11-11T22:00:00Z", "game_tags": ["AAA_BBB"], "files": []}
    for name, value in [("Sportsbet_Odds_AAA_BBB.json", odds), ("nba_game_data_AAA_BBB.json", package)]:
        raw = json.dumps(value).encode()
        (tmp_path / name).write_bytes(raw)
        manifest["files"].append({"name": name, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()})
    monkeypatch.setattr(quality.features, "game_context", lambda *a, **kw: base)
    legs = quality.score_game(tmp_path, manifest, "AAA_BBB", {"AAA": 1, "BBB": 2})
    assert legs and all(l.p_new_base is None and l.official_source == "legacy" for l in legs.values())
