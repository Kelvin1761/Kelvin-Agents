import importlib.util
import json
from pathlib import Path

import pytest

spec=importlib.util.spec_from_file_location('official_page_parser',Path(__file__).with_name('parser.py'))
p=importlib.util.module_from_spec(spec);spec.loader.exec_module(p)


def player(n):
    return {'href':f'https://www.world.tennis/en/players/redacted/{n}/tha/wt/s/activity/','label':'secret person'}


def snapshot():
    return {'url':'https://www.world.tennis/en/tournament/w15-hua-hin/tha/2026/w-itf-tha-2026-013/draws-and-results/',
            'observed':'2026-12-19T16:08:00Z','text':'W15 Hua Hin\n14 Dec - 20 Dec 2026\nSINGLES\nMAIN DRAW\nFinal\nRETIRED\nsecret person\n6 0',
            'anchors':[player(800000001),player(800000002)]}


def part(cls='',link=None,text=''):
    return {'aria':None,'cls':cls,'link':link,'text':text,'title':None}


def draw():
    d=snapshot(); d['printed']=['https://www.world.tennis/en/tournament/draws-and-results/print/?tournamentId=1100205417&tourType=N&matchTypeCode=S&eventClassificationCode=M']
    d['boxes']=[{'body':'secret person 6 0','outer':['drawsheet-widget S','drawsheet-round-container is-first-round'],
        'parts':[part('drawsheet-widget__team-info-wrapper team-1 S'),
                 part('drawsheet-widget__team-info drawsheet-widget__team-info--team-1 is-winner'),
                 part(link=player(800000001)['href']),
                 part('drawsheet-widget__team-info-wrapper team-2 S'),
                 part('drawsheet-widget__team-info drawsheet-widget__team-info--team-2'),
                 part(link=player(800000002)['href']),part('drawsheet-widget__winner-status-desc',text='RETIRED')]}]
    return d


def test_page_metadata_never_ties_names_or_scores_to_player():
    out=p.parse_snapshot(snapshot());public=p.public_summary(out)
    assert public['public_player_id_count']==2
    assert public['page_round_markers']=={'Final':1}
    assert public['page_explicit_status_markers']=={'RETIRED':1}
    assert not public['winner_verified'] and not public['settlement_authorized']
    assert 'secret person' not in json.dumps(public) and '6 0' not in json.dumps(public)


def test_event_week_and_clock_fail_closed():
    d=snapshot();d['url']=d['url'].replace('world.tennis','evil.example')
    with pytest.raises(ValueError,match='URL'):p.parse_snapshot(d)
    d=snapshot();d['text']=d['text'].replace('14 Dec - 20 Dec 2026','07 Dec - 13 Dec 2026')
    with pytest.raises(ValueError,match='week'):p.parse_snapshot(d)
    d=snapshot();d['observed']='2026-12-19 16:08:00'
    with pytest.raises(ValueError,match='observation'):p.parse_snapshot(d)


def test_draw_pair_marker_never_guesses_winner_from_flattened_parts():
    out=p.parse_draw_blocks(draw())
    assert out['counts']['two_ids_one_explicit_winner_marker']==1
    assert out['counts']['explicit_special_status_blocks']==1
    assert out['candidates'][0]['winner_player_id'] is None
    assert out['candidates'][0]['round'] is None
    assert not out['winner_binding_verified'] and not out['settlement_authorized']
    assert 'secret person' not in json.dumps(out) and '6 0' not in json.dumps(out)


def test_wrong_draw_or_multiple_winner_markers_fail_closed():
    d=draw();d['printed'][0]=d['printed'][0].replace('matchTypeCode=S','matchTypeCode=D')
    with pytest.raises(ValueError,match='print context'):p.parse_draw_blocks(d)
    d=draw();d['boxes'][0]['parts'][4]['cls'] += ' is-winner'
    out=p.parse_draw_blocks(d)
    assert out['counts']['invalid_or_ambiguous_block']==1 and out['candidates']==[]


def test_player_ids_must_be_distinct_official_links():
    d=draw();d['boxes'][0]['parts'][5]['link']=player(800000001)['href']
    assert p.parse_draw_blocks(d)['counts']['invalid_or_ambiguous_block']==1
    d=draw();d['boxes'][0]['parts'][5]['link']=player(800000002)['href'].replace('world.tennis','evil.example')
    assert p.parse_draw_blocks(d)['counts']['invalid_or_ambiguous_block']==1


def node(cls, text=''):
    return {'cls':cls,'label':None,'text':text,'title':None}


def team_snapshot():
    d=draw();d['boxes']=[{'outer':'drawsheet-widget S','round':'drawsheet-round-container is-first-round',
        'state':[], 'titles':[], 'teams':[
        {'cls':'drawsheet-widget__team-info drawsheet-widget__team-info--team-1 is-winner',
         'players':[player(800000001)['href']], 'scores':[node('drawsheet-widget__score','6')],
         'tick':[node('drawsheet-widget__winner-tick')], 'status':[]},
        {'cls':'drawsheet-widget__team-info drawsheet-widget__team-info--team-2',
         'players':[player(800000002)['href']], 'scores':[node('drawsheet-widget__score','2')],
         'tick':[], 'status':[]}]}]
    return d


def test_team_local_marker_produces_candidate_not_inferred_from_score_or_order():
    d=team_snapshot(); d['boxes'][0]['teams'].reverse()
    out=p.parse_team_snapshot(d)
    assert out['counts']['team_bound_explicit_winner_marker']==1
    assert out['candidates'][0]['official_marked_winner_player_id']=='800000001'
    assert out['candidates'][0]['match_id'] is None and out['candidates'][0]['match_date'] is None
    assert not out['settlement_authorized']
    assert 'secret person' not in json.dumps(out) and '"6"' not in json.dumps(out)


def test_special_retirement_preserved_without_changing_to_normal_completion():
    d=team_snapshot();mark=node('drawsheet-widget__winner-status-desc','RETIRED')
    d['boxes'][0]['teams'][1]['status']=[mark];d['boxes'][0]['state']=[mark]
    out=p.parse_team_snapshot(d)
    assert out['counts']['explicit_special_status_blocks']==1
    assert out['candidates'][0]['explicit_special_statuses']==['RETIRED']
    assert not out['settlement_authorized']


def test_team_incomplete_or_ambiguous_fails_closed():
    for mutation in ('no_winner','two_winners','wrong_tick','duplicate_id','doubles','unknown_status','state_mismatch','missing_score'):
        d=team_snapshot(); b=d['boxes'][0];w,l=b['teams']
        if mutation=='no_winner':w['cls']=w['cls'].replace(' is-winner','')
        if mutation=='two_winners':l['cls']+=' is-winner'
        if mutation=='wrong_tick':w['tick']=[]
        if mutation=='duplicate_id':l['players']=w['players'][:]
        if mutation=='doubles':l['players'].append(player(800000001)['href'])
        if mutation=='unknown_status':l['status']=[node('drawsheet-widget__winner-status-desc','unknown')]
        if mutation=='state_mismatch':l['status']=[node('drawsheet-widget__winner-status-desc','RETIRED')]
        if mutation=='missing_score':w['scores']=[]
        result=p.parse_team_snapshot(d)
        assert result['counts']['invalid_or_ambiguous_block']==1,mutation
        assert result['candidates']==[]


def test_winner_player_must_belong_to_page_and_official_host():
    d=team_snapshot();d['boxes'][0]['teams'][0]['players']=[player(800000003)['href']]
    assert p.parse_team_snapshot(d)['counts']['invalid_or_ambiguous_block']==1
    d=team_snapshot();d['boxes'][0]['teams'][0]['players']=[player(800000001)['href'].replace('world.tennis','invalid.example')]
    assert p.parse_team_snapshot(d)['counts']['invalid_or_ambiguous_block']==1
