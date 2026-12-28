"""D23 舊帳更正：累計 = 原帳累計 + 固定更正清單；每日原帳唔變。全部用 tmp_path，唔寫正式資料。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / ".agents" / "skills" / "shared_racing" / "scripts"))
sys.path.insert(0, str(ROOT / "Horse_Racing_Dashboard" / "backend"))

import wongchoi_roi as roi  # noqa: E402
from services.roi_board_export import export_roi_board  # noqa: E402


def _item(date="2026-11-03", horse="Test Horse", hits=0, pnl=-1.0, group="A"):
    return {"domain": "au", "group": group, "date": date, "venue": "Ballarat", "race": 3,
            "horse": horse, "reason": "漏馬當退注，其實跑第 5", "d_bets": 1, "d_hits": hits,
            "d_stake": 1.0, "d_pnl": pnl, "evidence": "test fixture"}


def _corrections(tmp_path, items):
    path = tmp_path / "roi_corrections.json"
    path.write_text(json.dumps({"schema": roi.CORRECTIONS_SCHEMA, "corrections": items},
                               ensure_ascii=False), encoding="utf-8")
    return path


def _seed(path):
    roi.record_days("au", {
        "2026-11-03": {"bets": 10, "hits": 4, "stake": 10, "pnl": -2.5},
        "2026-11-04": {"bets": 8, "hits": 5, "stake": 8, "pnl": 1.2},
    }, day="2026-11-04", since="2026-08-12", path=path)
    roi.record("tennis", day="2026-11-04",
               latest={"bets": 4, "hits": 3, "stake": 4, "pnl": 1.4},
               cumulative={"bets": 57, "hits": 29, "stake": 57, "pnl": -4.765}, path=path)


def test_cumulative_adds_correction_once_and_latest_day_is_untouched(tmp_path, monkeypatch):
    monkeypatch.setattr(roi, "_CORRECTION_TOTALS", {"A": (2, 1, -0.2)})
    board = tmp_path / "roi_board.json"
    _seed(board)
    fixes = _corrections(tmp_path, [_item(), _item(horse="Winner", hits=1, pnl=0.8)])
    roi.record("nba_featured", day="2026-11-04", latest={"bets": 2, "hits": 1, "stake": 2, "pnl": 0.0},
               cumulative={"bets": 10, "hits": 6, "stake": 10, "pnl": 1.0}, path=board)
    before = board.read_text(encoding="utf-8")
    text = roi.render(today="2026-11-05", path=board, corrections_path=fixes)
    # 原帳 18 注 −1.30u；更正 +2 注、+1 中、−0.20u → 20 注、中 10、−1.50u
    assert "  累計（2026-08-12 起）：20 注｜中 10｜ROI −1.50u｜−7.5%" in text
    assert "  昨日（11-04）：8 注｜中 5｜ROI +1.20u｜+15.0%" in text
    assert "  已更正 2 注，合計 −0.20u（原帳累計 −1.30u）" in text
    # 逐注明細唔入每朝訊息，只喺 dashboard 嘅 correction_lines
    assert "Ballarat R3 Winner" not in text
    detail = roi.correction_lines(roi.corrected_cumulative("au", roi.load(board)["domains"]["au"], corrections_path=fixes))
    assert any("11-03 Ballarat R3 Winner：漏馬當退注，其實跑第 5（+0.80u）" in x for x in detail)
    assert text.count("已更正") == 1
    # 合共 = 精選 10 + 網球 57；澳洲（連更正）唔計入
    assert "合共累計：67 注" in text
    # 每日原帳冇改
    assert board.read_text(encoding="utf-8") == before
    raw = roi.load(board)["domains"]["au"]
    assert raw["cumulative"]["bets"] == 18 and raw["days"]["2026-11-03"]["bets"] == 10


def test_recomputing_an_old_day_does_not_double_count(tmp_path, monkeypatch):
    monkeypatch.setattr(roi, "_CORRECTION_TOTALS", {"A": (1, 0, -1.0)})
    board = tmp_path / "roi_board.json"
    _seed(board)
    fixes = _corrections(tmp_path, [_item()])
    for _ in range(2):   # 重算 11-03（遲到賽果），寫兩次
        roi.record_days("au", {"2026-11-03": {"bets": 11, "hits": 4, "stake": 11, "pnl": -3.5}},
                        day="2026-11-04", since="2026-08-12", path=board, merge=True)
    fix = roi.corrected_cumulative("au", roi.load(board)["domains"]["au"], corrections_path=fixes)
    assert fix["raw"]["bets"] == 19
    assert fix["cumulative"] == {"bets": 20, "hits": 9, "stake": 20.0, "pnl": -3.3}


def test_broken_list_shows_raw_with_warning(tmp_path):
    board = tmp_path / "roi_board.json"
    _seed(board)
    for content in ("{not json", json.dumps({"schema": "x", "corrections": []}),
                    json.dumps({"schema": roi.CORRECTIONS_SCHEMA, "corrections": [{**_item(), "d_pnl": "x"}]}),
                    json.dumps({"schema": roi.CORRECTIONS_SCHEMA, "corrections": [_item(), _item()]})):
        bad = tmp_path / "bad.json"
        bad.write_text(content, encoding="utf-8")
        text = roi.render(today="2026-11-05", path=board, corrections_path=bad)
        assert "  累計（2026-08-12 起）：18 注｜中 9｜ROI −1.30u｜−7.2%" in text
        assert text.count("⚠️ 更正清單讀唔到，顯示原帳") == 1
        dash = export_roi_board(board, corrections_path=bad)["domains"]["au"]
        assert dash["cumulative"]["bets"] == 18
        assert dash["corrections"]["count"] == 0 and dash["corrections"]["warnings"]


def test_correction_date_not_on_board_is_skipped_with_warning(tmp_path, monkeypatch):
    monkeypatch.setattr(roi, "_CORRECTION_TOTALS", {"A": (2, 0, -2.0)})
    board = tmp_path / "roi_board.json"
    _seed(board)
    fixes = _corrections(tmp_path, [_item(date="2026-11-02"), _item(date="2026-11-05")])
    fix = roi.corrected_cumulative("au", roi.load(board)["domains"]["au"], corrections_path=fixes)
    assert fix["cumulative"] == fix["raw"] and not fix["applied"]
    assert len(fix["warnings"]) == 2 and all("唔喺板上" in w for w in fix["warnings"])


def test_other_wong_choi_unaffected_and_dashboard_matches_board(tmp_path, monkeypatch):
    monkeypatch.setattr(roi, "_CORRECTION_TOTALS", {"A": (1, 0, -1.0)})
    board = tmp_path / "roi_board.json"
    _seed(board)
    fixes = _corrections(tmp_path, [_item()])
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    plain = roi.render(today="2026-11-05", path=board, corrections_path=_corrections(empty_dir, []))
    fixed = roi.render(today="2026-11-05", path=board, corrections_path=fixes)
    tennis = lambda t: t[t.index("🎾 網球"):t.index("🇦🇺 AU")]  # noqa: E731
    assert tennis(plain) == tennis(fixed)
    dash = export_roi_board(board, corrections_path=fixes)["domains"]
    assert dash["au"]["cumulative"] == roi.corrected_cumulative(
        "au", roi.load(board)["domains"]["au"], corrections_path=fixes)["cumulative"]
    assert dash["au"]["corrections"]["count"] == 1
    assert dash["au"]["days"]["2026-11-03"]["bets"] == 10      # days 照抄原帳
    assert dash["tennis"]["cumulative"]["bets"] == 57 and dash["tennis"]["corrections"]["count"] == 0


def test_repo_correction_list_is_valid():
    # Kelvin D23 批嘅 14 注：逐注鎖死，改任何一注（連對調盈虧）都要重新核實
    got = [(c['date'], c['venue'], c['race'], c['horse'], c['d_pnl']) for c in roi.load_corrections()]
    assert got == [
        ('2026-10-16', 'Cranbourne', 8, 'Iced Poppy', 1.24),
        ('2026-10-25', 'Northam', 10, 'Diamond Dancer', 1.4),
        ('2026-10-30', 'Pakenham', 8, "Panda's Spectrum", -1),
        ('2026-10-30', 'Pakenham', 8, 'Shidan', -1),
        ('2026-11-13', 'Pakenham', 7, 'Some People Callme', 1.75),
        ('2026-11-27', 'Sunshine Coast', 6, 'Russian Escape', -1),
        ('2026-12-09', 'Launceston', 7, 'Magnaprime', -1),
        ('2026-12-10', 'Pinjarra', 7, 'Setagaya', -1),
        ('2026-12-11', 'Canterbury', 8, 'Celtic Sin', -1),
        ('2026-12-12', 'Toowoomba', 6, 'Shedrivesabentley', 1.2),
        ('2026-12-12', 'Toowoomba', 7, 'Brilliant Disguise', -1),
        ('2026-09-21', 'Narromine', 2, 'Wootton Please', -1),
        ('2026-10-17', 'Caulfield', 9, 'Half Yours', -1),
        ('2026-12-08', 'Cairns', 2, 'Vouchers', -1),
        ('2026-11-20', 'Gold Coast', 7, 'Blazing Harry', 0.9375),
        ('2026-11-22', 'Bunbury', 8, 'Hoya Destroyer', 0.8855),
        ('2026-10-02', 'Sunshine Coast', 8, "Don'tcha Think", 0.1733),
        ('2026-12-17', 'Pinjarra', 7, 'Agent Remington', 0.7991),
        ('2026-10-08', 'Orange', 7, 'Rule Of Faith', 0.4684),
        ('2026-12-16', 'Port Lincoln', 5, 'Equine Headline', 0.3333),
        ('2026-08-24', 'Pakenham Synthetic', 9, 'Sunsets', 0.216),
        ('2026-10-11', 'Coonamble', 4, 'Tralee', 0.1157),
        ('2026-10-15', 'Ipswich', 4, 'Cantankerous', 0.2335),
        ('2026-10-15', 'Warrnambool', 3, 'Paramount War', 0.0174),
        ('2026-10-16', 'Bathurst', 8, 'Abstruse', 0.3728),
        ('2026-10-24', 'Eagle Farm', 2, 'Artful Girl', 0.2576),
        ('2026-10-31', 'Dubbo', 9, 'Quasimoto', 0.0278),
        ('2026-11-05', 'Gosford', 6, 'Mission Strike', 0.3509),
        ('2026-11-05', 'Ipswich', 4, 'Steady On', 0.4381),
        ('2026-11-25', 'Launceston', 7, 'Gee Gees Me Boy', 0.9375),
        ('2026-11-27', 'Cairns', 4, 'Diamond Lucy', 0.2431),
        ('2026-12-04', 'Cranbourne', 6, 'La Belle Grande', 0.3107),
        ('2026-12-04', 'Mudgee', 8, 'Mega Pixel', 0.1736),
        ('2026-12-04', 'Port Lincoln', 1, 'Here She Is', 0.2595),
        ('2026-12-06', 'Rockhampton', 5, 'Gotta Hero', 0.519),
        ('2026-12-07', 'Tuncurry', 2, 'Fratianno', 0.0547),
        ('2026-12-12', 'Stawell', 3, 'All Moonlite', 0.0314),
        ('2026-12-26', 'Albany', 4, 'Flick The Switch', 0.2174),
        ('2026-12-26', 'Warwick', 3, 'Flying Vision', 0.7051),
    ]


def test_repo_expected_totals_match_rows():
    data = json.loads(roi.CORRECTIONS_PATH.read_text(encoding="utf-8"))
    for group, expected in data["expected_totals"].items():
        rows = [row for row in data["corrections"] if row["group"] == group]
        assert sum(row["d_bets"] for row in rows) == expected["bets"]
        assert sum(row["d_hits"] for row in rows) == expected["hits"]
        assert round(sum(row["d_pnl"] for row in rows), 4) == expected["pnl"]


def test_invalid_corrections_fall_back_without_exposing_path(tmp_path):
    board = tmp_path / 'roi_board.json'
    _seed(board)
    for changes in ({'domain': 'tennis'}, {'domain': []}, {'group': 'C'},
                    {'d_stake': 2}, {'d_hits': 2}, {'d_bets': 1.0},
                    {'group': 'B', 'd_hits': 1, 'd_pnl': 0.5}):
        fixes = _corrections(tmp_path, [{**_item(), **changes}])
        text = roi.render(path=board, corrections_path=fixes)
        assert '更正清單讀唔到，顯示原帳' in text
        assert str(tmp_path) not in text
        assert roi.corrected_cumulative('au', roi.load(board)['domains']['au'], corrections_path=fixes)['cumulative']['bets'] == 18



def test_portfolio_source_and_chart_label_use_the_right_scope():
    import subprocess
    template = (ROOT / 'Horse_Racing_Dashboard/static_template.html').read_text()
    source = template[template.index('function pfSource(key)'):template.index('// 只有「累計」加更正合計')]
    script = '''
const DASHBOARD_DATA = {roi_board: {domains: {au: {corrections: {
  count: 1, lines: ['  已更正 1 注'], warnings: []}}}}};
let pfGranularity = 'day';
''' + source + '''
if (pfSource('au').text.includes('已更正')) process.exit(1);
pfGranularity = 'all';
if (!pfSource('au').text.includes('已更正')) process.exit(2);
'''
    subprocess.run(['node', '-e', script], check=True)
    assert '累計盈虧走勢（每日原帳，未計舊帳更正）' in template


def _complete_items():
    return [_item(horse=f'Horse {i}', hits=int(i < 4), pnl=1.3975 if i < 4 else -1)
            for i in range(11)] + [_item(horse=f'B Horse {i}', group='B') for i in range(3)]


def test_invalid_hit_payout_rejected(tmp_path):
    import pytest
    items = _complete_items()
    items[0]['d_pnl'] = -1
    items[1]['d_pnl'] += 2.3975
    with pytest.raises(ValueError):
        roi.load_corrections(_corrections(tmp_path, items))


def test_unverified_horses_rejected(tmp_path):
    import pytest
    for horse in ('Thurmond', 'Reddivo'):
        items = _complete_items()
        items[0]['horse'] = horse
        items[0]['evidence'] = '待核實'
        with pytest.raises(ValueError):
            roi.load_corrections(_corrections(tmp_path, items))


def test_incomplete_nonempty_list_shows_raw(tmp_path):
    path = _corrections(tmp_path, [_item()])
    result = roi.corrected_cumulative('au', {'cumulative': {'bets': 10}, 'days': {'2026-11-03': {}},
                                             'since': '2026-08-12', 'day': '2026-11-03'}, corrections_path=path)
    assert result['cumulative'] == result['raw'] and result['warnings']


def test_complete_list_and_payout_boundary(tmp_path):
    import pytest
    items = _complete_items()
    assert len(roi.load_corrections(_corrections(tmp_path, items))) == 14
    items[0]["d_pnl"] = 0.25
    items[1]["d_pnl"] += 1.1475
    assert len(roi.load_corrections(_corrections(tmp_path, items))) == 14
    items[0]["d_pnl"] = 0.2499
    items[1]["d_pnl"] += 0.0001
    with pytest.raises(ValueError):
        roi.load_corrections(_corrections(tmp_path, items))


def test_group_c_corrects_payout_only_and_is_applied_once(tmp_path, monkeypatch):
    monkeypatch.setattr(roi, "_C_CORRECTION_TOTAL", (1, 0.9375))
    items = _complete_items() + [{**_item(date='2026-11-03', horse='Blazing Harry', group='C'),
                                 'd_bets': 0, 'd_hits': 0, 'd_stake': 0, 'd_pnl': 0.9375}]
    fixes = _corrections(tmp_path, items)
    board = tmp_path / 'roi_board.json'
    _seed(board)
    before = board.read_bytes()
    first = roi.corrected_cumulative('au', roi.load(board)['domains']['au'], corrections_path=fixes)
    second = roi.corrected_cumulative('au', roi.load(board)['domains']['au'], corrections_path=fixes)
    assert first == second
    assert first['cumulative'] == {'bets': 32, 'hits': 13, 'stake': 32.0, 'pnl': -4.7725}
    assert board.read_bytes() == before


def test_group_c_rejects_invalid_amounts_and_respects_date_window(tmp_path, monkeypatch):
    monkeypatch.setattr(roi, "_C_CORRECTION_TOTAL", (1, 0.9375))
    import pytest
    base = _complete_items()
    item = {**_item(date='2026-11-03', horse='Blazing Harry', group='C'),
            'd_bets': 0, 'd_hits': 0, 'd_stake': 0, 'd_pnl': 0.9375}
    for change in ({'d_bets': 1}, {'d_hits': 1}, {'d_stake': 1}, {'d_pnl': 0},
                   {'d_pnl': 0.9374}, {'evidence': ''}):
        with pytest.raises(ValueError):
            roi.load_corrections(_corrections(tmp_path, base + [{**item, **change}]))
    for day, since, last, applies in [('2026-11-03', '2026-11-03', '2026-11-03', True),
                                       ('2026-11-03', '2026-11-04', '2026-11-04', False),
                                       ('2026-11-04', '2026-11-03', '2026-11-03', False)]:
        fixes = _corrections(tmp_path, base + [{**item, 'date': day}])
        entry = {'cumulative': {'bets': 10}, 'days': {day: {}}, 'since': since, 'day': last}
        result = roi.corrected_cumulative('au', entry, corrections_path=fixes)
        assert any(x['group'] == 'C' for x in result['applied']) is applies
    entry = {'cumulative': {'bets': 10}, 'days': {}, 'since': '2026-11-03', 'day': '2026-11-03'}
    assert not roi.corrected_cumulative('au', entry, corrections_path=_corrections(tmp_path, base + [item]))['applied']


def test_verified_group_c_deductions_use_settlement_function():
    sys.path.insert(0, str(ROOT / ".agents" / "skills" / "au_racing" / "au_daily_auto"))
    from au_betting import scratch_deduction

    bunbury = {2: [3.0, 1.5], 5: [5.0, 1.88], 7: [21.0, 5.25],
               10: [8.5, 2.63], 11: [15.0, 3.6], 13: [26.0, 6.0]}
    sunshine = {9: [9.5, 3.75]}
    pinjarra = {1: [1.8, 1.17], 4: [6.0, 1.8]}
    orange = {5: [3.6, 1.5], 6: [31.0, 6.25]}
    lincoln = {1: [5.0, 1.88]}
    gold_coast = {2: [23, 4.75], 3: [19, 4.2], 5: [4.8, 1.7],
                  8: [2.15, 1.2], 9: [21, 4.5], 13: [10, 2.6]}
    assert scratch_deduction(gold_coast, {}, 3) == 0.75
    for prices, places, odds, delta in ((orange, 3, 2.7, 0.4684),
                                        (lincoln, 3, 2.88, 0.3333),
                                        (gold_coast, 3, 2.25, 0.9375),
                                        (bunbury, 3, 2.2, 0.8855),
                                        (sunshine, 2, 2.3, 0.1733),
                                        (pinjarra, 3, 2.7, 0.7991)):
        old = scratch_deduction(prices, {}, places)
        new = scratch_deduction(prices, dict.fromkeys(prices, 1), places)
        assert new == 0
        assert round((odds - 1) * (old - new), 4) == delta


def test_d23_additional_verified_corrections():
    expected = {
        ('2026-08-24', 'Sunsets'): .2160, ('2026-10-11', 'Tralee'): .1157,
        ('2026-10-15', 'Cantankerous'): .2335, ('2026-10-15', 'Paramount War'): .0174,
        ('2026-10-16', 'Abstruse'): .3728, ('2026-10-24', 'Artful Girl'): .2576,
        ('2026-10-31', 'Quasimoto'): .0278, ('2026-11-05', 'Mission Strike'): .3509,
        ('2026-11-05', 'Steady On'): .4381, ('2026-11-25', 'Gee Gees Me Boy'): .9375,
        ('2026-11-27', 'Diamond Lucy'): .2431, ('2026-12-04', 'La Belle Grande'): .3107,
        ('2026-12-04', 'Mega Pixel'): .1736, ('2026-12-04', 'Here She Is'): .2595,
        ('2026-12-06', 'Gotta Hero'): .5190, ('2026-12-07', 'Fratianno'): .0547,
        ('2026-12-12', 'All Moonlite'): .0314, ('2026-12-26', 'Flick The Switch'): .2174,
        ('2026-12-26', 'Flying Vision'): .7051,
    }
    rows = roi.load_corrections()
    assert {(r['date'], r['horse']): r['d_pnl'] for r in rows if (r['date'], r['horse']) in expected} == expected


def test_d23_true_withdrawal_retained():
    import pytest
    sys.path.insert(0, str(ROOT / '.agents' / 'skills' / 'au_racing' / 'au_daily_auto'))
    from au_betting import scratch_deduction
    # Ipswich #4 ran; #7 was withdrawn. Keep #7's original deduction.
    prices = {4: [4.4, 1.57], 7: [4.0, 1.5]}
    old = scratch_deduction(prices, {}, 3)
    new = scratch_deduction(prices, {4: 1}, 3)
    assert new == pytest.approx(1 / 1.5 / 3)
    assert round(1.1 * (old - new), 4) == .2335
    # Tuncurry #2 was already absent from the priced field; removing only #7
    # leaves the existing treatment of #2 unchanged.
    assert scratch_deduction({7: [126, 16.75]}, {7: 1}, 3) == 0
