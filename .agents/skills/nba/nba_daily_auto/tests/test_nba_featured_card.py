"""EXP-20261110-01: the 大細盤精選 paper card and postgame lines."""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parents[1]))
import nba_featured_card as fc  # noqa: E402

# K221：notify_once 只認傳輸確認全部送達先當 sent
SENT = {'ok': True, 'status': 'sent', 'sent_parts': 1, 'total_parts': 1, 'sent_targets': 1}


def _pick(player, edge, side="under"):
    return {"rule": "nba-featured-ou-v1", "player": player, "team": "BOS", "market": "pts", "stat": "PTS",
            "ou_line": 24.5, "side": side, "price": 1.9, "other_price": 1.9, "p_model": 0.5 + edge,
            "p_fair": 0.5, "edge": edge, "milestone_line": 25.0}


def test_snapshot_picks_reads_every_game_and_caps_the_day(tmp_path):
    for i in range(12):
        (tmp_path / f"Game_G{i:02d}_H_Full_Analysis.md.market_legs.json").write_text(
            json.dumps({"featured": [_pick(f"P{i}", 0.05 + i / 100)]}))
    (tmp_path / "Game_X_Y_Full_Analysis.md.market_legs.json").write_text(json.dumps({"featured": []}))
    picks = fc.snapshot_picks(tmp_path)
    assert len(picks) == 10 and picks[0]["player"] == "P11" and picks[0]["game_tag"] == "G11_H"


def test_card_says_paper_only_and_lists_each_pick():
    text = fc.card("2026-11-11", [{**_pick("Jayson Tatum", 0.1), "game_tag": "BOS_LAL"}])
    assert "紙上盤" in text and "唔好落真錢" in text
    assert "BOS@LAL｜Jayson Tatum - Points｜Under 24.5 @1.9" in text and "+10.0pp" in text
    assert "Sportsbet 搵法" in text and "得分" not in text
    assert "All → 展開 Player" in text and "唔係即時可投注確認" in text
    assert "每場首次發佈" in text and "唔好換線或用 N+ 代替 Under" in text
    assert "冇大細盤" in fc.card("2026-11-11", [])


def test_postgame_reports_hits_but_never_roi():
    records = [
        {"day": "2026-11-11", "tracking_kind": "featured", "state": "won", "odds": 1.9,
         "legs": [{"player": "A", "stat": "PTS", "side": "under", "ou_line": 24.5, "actual": 20}]},
        {"day": "2026-11-11", "tracking_kind": "featured", "state": "void", "odds": 1.9,
         "legs": [{"player": "B", "stat": "AST", "side": "over", "ou_line": 5.5, "actual": "void"}]},
        {"day": "2026-11-10", "tracking_kind": "featured", "state": "lost", "odds": 1.9, "legs": [{}]},
    ]
    text = fc.postgame_lines("2026-11-11", records)
    assert text.startswith("⭐ 大細盤精選（紙上盤）：2 注｜中 1｜未中 0")
    assert "✅ A - Points｜Under 24.5 @1.9（實際 20）" in text and "➖ B - Assists｜Over 5.5" in text
    assert "ROI" not in text and "%" not in text
    assert fc.postgame_lines("2026-11-12", records) is None


def test_postgame_says_when_sportsbet_pulled_the_market():
    records = [{"day": "2026-11-17", "tracking_kind": "featured", "state": "void", "odds": 1.96,
                "void_reason": "market_withdrawn",
                "legs": [{"player": "Herbert Jones", "stat": "AST", "side": "under", "ou_line": 1.5, "actual": "void"}]}]
    text = fc.postgame_lines("2026-11-17", records)
    assert text.startswith("⭐ 大細盤精選（紙上盤）：1 注｜中 0｜未中 0｜作廢 1")
    assert "Sportsbet 收咗盤，作廢不計" in text


def test_postgame_d32_pulled_market_is_still_settled():
    leg = {"player": "Herbert Jones", "stat": "AST", "side": "under", "ou_line": 1.5}
    records = [{"day": "2026-11-17", "tracking_kind": "featured", "state": "lost", "odds": 1.96,
                "withdrawn_at": "2026-11-17T06:30:00+11:00", "legs": [{**leg, "actual": 3}]},
               {"day": "2026-11-17", "tracking_kind": "featured_backfill", "state": "void", "odds": 1.96,
                "withdrawn_at": "2026-11-17T06:30:00+11:00", "void_reason": "dnp",
                "legs": [{**leg, "player": "Other", "actual": "void"}]}]
    text = fc.postgame_lines("2026-11-17", records)
    assert text.startswith("⭐ 大細盤精選（紙上盤）：2 注｜中 0｜未中 1｜作廢 1")
    assert "❌ Herbert Jones - Assists｜Under 1.5 @1.96（實際 3；開賽前已收盤，照計）" in text
    assert "（作廢；開賽前已收盤，照計）" in text and "作廢不計" not in text


def test_featured_notification_follows_content_not_snapshot(tmp_path, monkeypatch):
    import nba_daily_schedule as schedule

    monkeypatch.setattr(schedule, 'NOTIFICATION_STATE', tmp_path / 'receipts.json')
    sent = []
    monkeypatch.setattr(schedule, 'send_message', lambda text, **kw: sent.append(text) or dict(SENT))
    picks = [{**_pick('A', .1), 'game_tag': 'BOS_LAL'}]
    monkeypatch.setattr(fc, 'published_picks', lambda *a, **kw: picks[:])
    class Log:
        def step(self, *args, **kwargs): pass
    def run(name, day='2026-12-27'):
        schedule._send_featured_card(day, tmp_path / name, Log())
    run('one')
    picks[0]['price'] = 2.1
    picks[0]['p_model'] = .7
    run('two')
    assert len(sent) == 1
    picks[0]['ou_line'] = 25.5
    run('three')
    assert len(sent) == 2 and '更新' in sent[-1].splitlines()[0]
    picks[0]['ou_line'] = 24.5
    run('four')
    assert len(sent) == 3 and '更新' in sent[-1].splitlines()[0]
    run('five', '2026-12-28')
    assert len(sent) == 4 and '更新' not in sent[-1].splitlines()[0]
    picks[0]['side'] = 'over'
    run('six')
    assert len(sent) == 5 and '更新' in sent[-1].splitlines()[0]
    picks.append({**_pick('B', .1), 'game_tag': 'CHI_NYK'})
    run('seven')
    assert len(sent) == 6
    picks.reverse()
    run('eight')
    assert len(sent) == 6
    picks.pop()
    run('nine')
    assert len(sent) == 7


def test_featured_notification_failure_retry_and_empty_update(tmp_path, monkeypatch):
    import nba_daily_schedule as schedule
    monkeypatch.setattr(schedule, 'NOTIFICATION_STATE', tmp_path / 'receipts.json')
    calls = []
    def send(text, **kwargs):
        calls.append(text)
        # 第一次肯定冇出街（rejected＝unsent）→ 下次照補；之後確認送達
        return dict(SENT) if len(calls) != 1 else {'ok': False, 'status': 'rejected', 'sent_parts': 0}
    monkeypatch.setattr(schedule, 'send_message', send)
    picks = [{**_pick('A', .1), 'game_tag': 'BOS_LAL'}]
    monkeypatch.setattr(fc, 'published_picks', lambda *a, **kw: picks[:])
    class Log:
        def step(self, *args, **kwargs): pass
    def run(): schedule._send_featured_card('2026-12-27', tmp_path, Log())
    run()
    assert not schedule.NOTIFICATION_STATE.exists()
    run()
    run()
    assert len(calls) == 2
    picks.clear()
    run()
    assert len(calls) == 3 and '更新' in calls[-1].splitlines()[0]
    run()
    assert len(calls) == 3


def test_featured_legacy_receipt_uses_original_snapshot(tmp_path, monkeypatch):
    import nba_daily_schedule as schedule
    monkeypatch.setattr(schedule, 'NOTIFICATION_STATE', tmp_path / 'receipts.json')
    schedule.NOTIFICATION_STATE.write_text(json.dumps({'featured-card:2026-12-27:old': {'sent_at': '2026-12-27T21:00:00'}}))
    old = tmp_path / 'old'
    old.mkdir()
    (old / 'Game_BOS_LAL_Full_Analysis.md.market_legs.json').write_text(json.dumps({'featured': [_pick('A', .1)]}))
    sent = []
    monkeypatch.setattr(schedule, 'send_message', lambda text, **kw: sent.append(text) or dict(SENT))
    picks = [{**_pick('A', .1), 'game_tag': 'BOS_LAL'}]
    monkeypatch.setattr(fc, 'published_picks', lambda *a, **kw: picks)
    class Log:
        def step(self, *args, **kwargs): pass
    schedule._send_featured_card('2026-12-27', tmp_path / 'new', Log())
    assert not sent


def _write_game(folder, tag, player):
    folder.mkdir(exist_ok=True)
    (folder / f'Game_{tag}_Full_Analysis.md.market_legs.json').write_text(json.dumps({'featured': [_pick(player, .1)]}))


class _StepLog:
    def __init__(self): self.steps = []
    def step(self, name, status, **kw): self.steps.append((name, status, kw))


def test_snapshot_picks_reports_unreadable_sidecars(tmp_path):
    _write_game(tmp_path, 'BOS_LAL', 'A')
    (tmp_path / 'Game_CHI_NYK_Full_Analysis.md.market_legs.json').write_text('{broken')
    errors = []
    picks = fc.snapshot_picks(tmp_path, errors=errors)
    assert [p['player'] for p in picks] == ['A']            # 結果同舊版一樣：壞檔照跳過
    assert errors == ['Game_CHI_NYK_Full_Analysis.md.market_legs.json']
    assert fc.snapshot_picks(tmp_path) == picks              # 唔傳 errors 行為不變


def test_featured_transient_read_failure_never_sends_update(tmp_path, monkeypatch):
    """發咗一版之後，下一次快照有一場短暫讀唔到 → 唔發「更新」；讀返齊、內容一樣 → 都唔發。"""
    import nba_daily_schedule as schedule
    monkeypatch.setattr(schedule, 'NOTIFICATION_STATE', tmp_path / 'receipts.json')
    monkeypatch.setattr(schedule, 'FEATURED_READ_RETRY_SECONDS', 0)
    sent = []
    monkeypatch.setattr(schedule, 'send_message', lambda text, **kw: sent.append(text) or dict(SENT))
    snap = tmp_path / 'snap'
    monkeypatch.setattr(fc, 'published_picks', lambda *a, errors, **kw: fc.snapshot_picks(snap, errors=errors))
    _write_game(snap, 'BOS_LAL', 'A')
    _write_game(snap, 'CHI_NYK', 'B')
    log = _StepLog()
    schedule._send_featured_card('2026-12-27', snap, log)
    assert len(sent) == 1 and '更新' not in sent[0]

    broken = snap / 'Game_CHI_NYK_Full_Analysis.md.market_legs.json'
    good = broken.read_text()
    broken.write_text('{half-written')                       # 一直讀唔到（重試都唔得）
    schedule._send_featured_card('2026-12-27', snap, log)
    assert len(sent) == 1
    assert log.steps[-1][:2] == ('telegram_featured_card', 'update_skipped_read_error')
    assert log.steps[-1][2]['unreadable'] == [broken.name]

    broken.write_text(good)
    schedule._send_featured_card('2026-12-27', snap, log)
    assert len(sent) == 1                                    # 內容其實冇變


def test_featured_read_retry_recovers_without_update(tmp_path, monkeypatch):
    """第一次讀失敗、重試讀到 → 照常比較，內容冇變就唔發。"""
    import nba_daily_schedule as schedule
    monkeypatch.setattr(schedule, 'NOTIFICATION_STATE', tmp_path / 'receipts.json')
    monkeypatch.setattr(schedule, 'FEATURED_READ_RETRY_SECONDS', 0)
    sent = []
    monkeypatch.setattr(schedule, 'send_message', lambda text, **kw: sent.append(text) or dict(SENT))
    snap = tmp_path / 'snap'
    monkeypatch.setattr(fc, 'published_picks', lambda *a, errors, **kw: fc.snapshot_picks(snap, errors=errors))
    _write_game(snap, 'BOS_LAL', 'A')
    _write_game(snap, 'CHI_NYK', 'B')
    schedule._send_featured_card('2026-12-27', snap, _StepLog())
    original, calls = fc.snapshot_picks, []
    def flaky(path, *, errors=None):
        calls.append(path)
        if len(calls) == 1:
            errors.append('Game_CHI_NYK_Full_Analysis.md.market_legs.json')
            return [p for p in original(path) if p['game_tag'] != 'CHI_NYK']
        return original(path, errors=errors)
    monkeypatch.setattr(schedule.featured_card, 'snapshot_picks', flaky)
    schedule._send_featured_card('2026-12-27', snap, _StepLog())
    assert len(calls) == 2 and len(sent) == 1


def test_featured_first_card_still_sent_when_a_game_unreadable(tmp_path, monkeypatch):
    """未發過任何一版：讀唔齊都照出第一張卡（唔可以令出單失敗），只係唔會當「更新」。"""
    import nba_daily_schedule as schedule
    monkeypatch.setattr(schedule, 'NOTIFICATION_STATE', tmp_path / 'receipts.json')
    monkeypatch.setattr(schedule, 'FEATURED_READ_RETRY_SECONDS', 0)
    sent = []
    monkeypatch.setattr(schedule, 'send_message', lambda text, **kw: sent.append(text) or dict(SENT))
    snap = tmp_path / 'snap'
    monkeypatch.setattr(fc, 'published_picks', lambda *a, errors, **kw: fc.snapshot_picks(snap, errors=errors))
    _write_game(snap, 'BOS_LAL', 'A')
    (snap / 'Game_CHI_NYK_Full_Analysis.md.market_legs.json').write_text('{broken')
    schedule._send_featured_card('2026-12-27', snap, _StepLog())
    assert len(sent) == 1 and '更新' not in sent[0]


def test_all_legacy_and_mixed_card_labels_follow_actual_picks():
    legacy = {**_pick('A', .1), 'game_tag': 'BOS_LAL', 'official_source': 'legacy',
              'official_reason': 'model_unavailable:file_missing'}
    only_old = fc.card('2026-12-29', [legacy], trial=True)
    assert '試上線・forward 監察中' not in only_old
    assert '退回舊底' in only_old and '模型檔' in only_old
    unknown = dict(legacy, official_reason=None, ev=None)
    assert '退回舊底：封存未有原因' in fc.card('2026-12-29', [unknown])
    new = {**legacy, 'game_tag': 'CHI_NYK', 'official_source': 'new_base', 'official_reason': None}
    mixed = fc.card('2026-12-29', [new, legacy])
    assert mixed.count('試上線・forward 監察中') == mixed.count('退回舊底') == 1


def test_daily_cap_keeps_already_issued_bets_when_an_eleventh_game_opens():
    from nba_engine import featured
    base = [{**_pick(str(i), .1 + i / 100), 'game_tag': str(i)} for i in range(11)]
    at = {str(i): 1 if i < 10 else 2 for i in range(11)}
    assert {p['game_tag'] for p in featured.published_baseline(base, at, set(at))} == set(at) - {'10'}
    # If the weakest first-game candidate was rejected by v3, the new game can fill that slot.
    assert {p['game_tag'] for p in featured.published_baseline(base, at, set(at) - {'0'})} == set(at) - {'0'}
    assert featured.published_baseline(base, dict.fromkeys(at,1), set(at)) == featured.daily_top(base)
