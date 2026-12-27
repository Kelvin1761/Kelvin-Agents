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
    ]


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
