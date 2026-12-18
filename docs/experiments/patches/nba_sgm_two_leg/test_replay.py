import json
from datetime import datetime, timezone
import replay


def test_box_uses_only_the_allowed_scoreboard_and_rejects_ambiguous(tmp_path, monkeypatch):
    monkeypatch.setattr(replay, 'CACHE', tmp_path)
    (tmp_path/'scoreboard').mkdir()
    (tmp_path/'games').mkdir()
    start = datetime(2026, 11, 20, 1, tzinfo=timezone.utc)
    (tmp_path/'scoreboard/2026-11-19.json').write_text(json.dumps([{'id':'1','final':True}]))
    game = {'date':'2026-11-19','teams':{'A':{},'B':{}},'players':[]}
    (tmp_path/'games/1.json').write_text(json.dumps(game))
    assert replay.box_for(start, 'A_B') == game
    (tmp_path/'scoreboard/2026-11-19.json').write_text(json.dumps([{'id':'1','final':True},{'id':'2','final':True}]))
    (tmp_path/'games/2.json').write_text(json.dumps(game))
    assert replay.box_for(start, 'A_B') is None
    assert replay.box_for(datetime(2026,12,10,tzinfo=timezone.utc),'A_B') is None


def test_leg_key_normalizes_identity():
    assert replay.key({'player':"D'Angelo Russell", 'market':'PTS', 'line':'10'}) == ('dangelorussell','pts',10.)
