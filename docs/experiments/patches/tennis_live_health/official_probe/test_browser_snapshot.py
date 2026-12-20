import importlib.util
import json
from datetime import datetime,timezone
from pathlib import Path

import pytest

spec=importlib.util.spec_from_file_location('browser_snapshot',Path(__file__).with_name('browser_snapshot.py'))
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
URL='https://www.world.tennis/en/tournament/w15-hua-hin/tha/2026/w-itf-tha-2026-013/draws-and-results/'
NOW=datetime(2026,12,19,16,8,tzinfo=timezone.utc)


def player(n):return f'https://www.world.tennis/en/players/private-player-name/{n}/tha/wt/s/activity/'


def node(cls,text=''):
    return {'cls':cls,'text':text,'title':'secret title','label':'private label'}


def fixture():
    return {'text':'W15 Hua Hin\n14 Dec - 20 Dec 2026\nSINGLES\nMAIN DRAW\nprivate athlete\n6 0',
        'anchors':[{'href':player(800000001),'label':'private athlete'},{'href':player(800000002),'label':'private opponent'}],
        'printed':['https://www.world.tennis/en/tournament/draws-and-results/print/?tournamentId=1100205417&tourType=N&matchTypeCode=S&eventClassificationCode=M'],
        'boxes':[{'outer':'drawsheet-widget S','round':'drawsheet-round-container is-first-round','titles':[],
          'state':[], 'teams':[{'cls':'drawsheet-widget__team-info drawsheet-widget__team-info--team-1 is-winner',
            'players':[player(800000001)],'scores':[node('drawsheet-widget__score','6')],
            'tick':[node('drawsheet-widget__winner-tick')],'status':[]},
          {'cls':'drawsheet-widget__team-info drawsheet-widget__team-info--team-2',
            'players':[player(800000002)],'scores':[node('drawsheet-widget__score','0')], 'tick':[], 'status':[]}]}]}


class FakePage:
    def __init__(self, data, url=URL, after=None): self.url=url;self.data=data;self.after=after;self.calls=[]
    def evaluate(self,js):
        self.calls.append(js)
        if self.after is not None:self.url=self.after
        return self.data


def test_redacted_capture_never_navigates_or_outputs_players_scores():
    page=FakePage(fixture());out=m.capture_visible(page,URL,now=NOW)
    assert len(page.calls)==1 and out['visible_boxes']==1 and out['invalid_boxes']==0
    assert out['observed_utc']==NOW.isoformat() and out['candidates'][0]['visible_round'] is None
    assert out['candidates'][0]['official_winner_marker_present'] and not out['settlement_authorized']
    for private in ('private','800000001','800000002','"6"','"0"'):
        assert private not in json.dumps(out)


def test_only_explicit_unambiguous_visible_round_is_exposed():
    d=fixture();d['boxes'][0]['titles']=['Round 1','private athlete']
    assert m.capture_visible(FakePage(d),URL,now=NOW)['candidates'][0]['visible_round']=='Round 1'
    d['boxes'][0]['titles']=['Round 1','Final']
    assert m.capture_visible(FakePage(d),URL,now=NOW)['candidates'][0]['visible_round'] is None


def test_redirect_before_or_during_never_accepted():
    with pytest.raises(ValueError,match='redirected'):
        m.capture_visible(FakePage(fixture(),url='https://evil.example/'),URL,now=NOW)
    with pytest.raises(ValueError,match='changed'):
        m.capture_visible(FakePage(fixture(),after='https://evil.example/'),URL,now=NOW)
    for bad in (URL.replace('www.world.tennis','world.tennis.evil.example'),URL+'?x=1',URL.replace('https:','http:'),URL.replace('draws-and-results','order-of-play')):
        with pytest.raises(ValueError,match='unregistered'):
            m.capture_visible(FakePage(fixture(),url=bad),bad,now=NOW)


def test_malformed_unsafe_or_nonvisible_data_fail_closed():
    d=fixture();d['boxes']=[]
    with pytest.raises(ValueError,match='no visible'):m.capture_visible(FakePage(d),URL,now=NOW)
    d=fixture();d['anchors'][0]['href']=player(800000001).replace('www.world.tennis','evil.example')
    with pytest.raises(ValueError,match='untrusted player'):m.capture_visible(FakePage(d),URL,now=NOW)
    d=fixture();d['boxes'][0]['teams'][0]['cls']=d['boxes'][0]['teams'][0]['cls'].replace(' is-winner','')
    out=m.capture_visible(FakePage(d),URL,now=NOW)
    assert out['invalid_boxes']==1 and out['candidates']==[]
    with pytest.raises(ValueError,match='aware'):m.capture_visible(FakePage(fixture()),URL,now=datetime(2026,12,19))


def test_status_retirement_is_explicit_and_never_normalized_to_completion():
    d=fixture();status=node('drawsheet-widget__winner-status-desc','RETIRED')
    d['boxes'][0]['teams'][1]['status']=[status];d['boxes'][0]['state']=[status]
    out=m.capture_visible(FakePage(d),URL,now=NOW)
    assert out['candidates'][0]['explicit_special_statuses']==['RETIRED']
    assert not out['settlement_authorized']


def test_adapter_exception_is_redacted():
    class Broken:
        url=URL
        def evaluate(self,_):raise RuntimeError('private athlete sensitive error')
    with pytest.raises(ValueError) as exc:
        m.capture_visible(Broken(),URL,now=NOW)
    assert 'private' not in str(exc.value) and exc.value.__cause__ is None
