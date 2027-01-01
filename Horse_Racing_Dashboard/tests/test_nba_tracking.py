"""Track formal and research publications without repricing or inventing results."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'backend'))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'.agents'/'skills'/'nba'))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'.agents'/'skills'/'nba'/'nba_daily_auto'))
from services.nba_tracking import build_tracking

DAY='2026-10-25'
TAG='BOS_NYK'


def publication(root, name='first', price=2.5, probability=.6, role='production', created='2026-10-24T09:00:00+00:00',day=DAY):
    folder=root/f'{day} NBA Analysis'/'_prediction_snapshots'/name
    folder.mkdir(parents=True)
    text=f'# {name} report (people read this; tracking reads the sidecar)\n'
    legs=[{'player':p,'market':m,'line':line,'price':1.5,'p_final':.8,'desc':f'{p} {m.upper()} {line}+'}
          for p,m,line in (('First Player','pts',20.0),('Second Player','reb',6.0))]
    files={f'Game_{TAG}_Full_Analysis.md':text,
           f'Sportsbet_Odds_{TAG}.json':json.dumps({'event_start_time':'2026-10-24T23:00:00+00:00'}),
           f'nba_game_data_{TAG}.json':'{}',
           f'Game_{TAG}_Full_Analysis.md.market_legs.json':json.dumps({'report_sha256':hashlib.sha256(text.encode()).hexdigest(),'combos':[{'combo_id':'1','adjusted_joint_prob':probability,'sportsbet_sgm_price':price,'sgm_quote':{'status':'ok','decimal_odds':price},'legs':legs}]})}
    for filename,content in files.items():(folder/filename).write_text(content)
    (folder/'manifest.json').write_text(json.dumps({'sport':'nba','target_date':day,'append_only':True,'snapshot_role':role,'created_at':created,'game_tags':[TAG],'files':[{'name':k,'bytes':len(v.encode()),'sha256':hashlib.sha256(v.encode()).hexdigest()} for k,v in files.items()]}))
    return folder


def results(root, outcomes=('hit','hit')):
    directory=root/'ledger';directory.mkdir(exist_ok=True)
    rows=[{'row_type':'settlement','target_date':DAY,'game_tag':TAG,'player':player,'market':market,'line':line,'outcome':outcome,'actual':line-1 if outcome=='miss' else actual,'results_sha256':'a'*64,'settled_at':'2026-10-25T03:00:00+00:00'} for player,market,line,outcome,actual in zip(['First Player','Second Player'],['pts','reb'],[20,6],outcomes,[25,8])]
    (directory/f'{DAY}.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))


def build(root):return build_tracking([root],root,lambda *a,**kw:(True,[]))
def guarded(root):return build_tracking([root],root,lambda *a,**kw:(True,[]),guard_unavailable=True)  # dashboard 出口


def test_first_verified_bet_is_frozen_and_refresh_not_double_counted(tmp_path):
    publication(tmp_path,'z-first');publication(tmp_path,'a-later',price=3,created='2026-10-24T10:00:00+00:00')
    results(tmp_path)
    row=build(tmp_path)['records'][0]
    assert row['odds']==2.5 and row['profit']==1.5 and row['stake']==1
    assert row['snapshot_id']=='z-first' and len(build(tmp_path)['records'])==1


def test_partial_results_are_not_a_settled_win(tmp_path):
    publication(tmp_path);results(tmp_path,outcomes=('hit',))
    row=build(tmp_path)['records'][0]
    assert row['state']=='pending' and row['profit'] is None
    assert [l['state'] for l in row['legs']]==['won','pending']


def test_void_leg_voids_the_slip_never_assumed_refund(tmp_path):
    publication(tmp_path);results(tmp_path,('hit','void'))
    row=build(tmp_path)['records'][0]
    assert row['state']=='void' and row['profit'] is None


def test_void_leg_voids_the_slip_even_beside_a_lost_leg(tmp_path):
    publication(tmp_path);results(tmp_path,('void','miss'))
    row=build(tmp_path)['records'][0]
    assert row['state']=='void' and row['profit'] is None


def test_warmup_late_and_corrupt_publications_are_not_bets(tmp_path):
    publication(tmp_path,'warm',role='warmup')
    publication(tmp_path,'late',created='2026-10-25T00:00:00+00:00')
    folder=publication(tmp_path,'corrupt');(folder/f'nba_game_data_{TAG}.json').write_text('tampered')
    assert build(tmp_path)['records']==[]


def test_negative_ev_and_no_prediction_never_promoted(tmp_path):
    publication(tmp_path,probability=.2)
    assert build(tmp_path)['records']==[]
    publication(tmp_path,'eligible')
    (tmp_path/'ledger').mkdir()
    (tmp_path/'ledger'/f'{DAY}.jsonl').write_text(json.dumps({'row_type':'no_prediction','target_date':DAY,'game_tag':TAG})+'\n')
    assert build(tmp_path)['records']==[]


def test_firewall_failure_does_not_create_paper_bet(tmp_path):
    publication(tmp_path)
    assert build_tracking([tmp_path],tmp_path,lambda *a,**kw:(False,['blocked']))['records']==[]


def test_unavailable_source_cannot_claim_zero_bets(tmp_path):
    assert build(tmp_path)['status']=='unavailable'


def test_projection_merge_keeps_cold_history_but_obeys_locally_covered_dates():
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from generate_static import _merge_sports_feed
    old={'status':'valid','records':[{'id':'cold','day':'2026-10-25'}, {'id':'covered','day':'2026-10-26'}]}
    cached={'sports':{'nba':{'validation_status':'blocked','tracking':old}}}
    fresh={'sports':{'nba':{'validation_status':'blocked','tracking':{'status':'valid','covered_dates':['2026-10-26'],'records':[]}}}}
    result=_merge_sports_feed(cached,fresh)['sports']['nba']['tracking']
    assert result['records']==[{'id':'cold','day':'2026-10-25'}, {'id':'covered','day':'2026-10-26'}]
    assert result['retained_dates']==['2026-10-25', '2026-10-26']



def test_unverifiable_settlement_does_not_manufacture_profit(tmp_path):
    publication(tmp_path);results(tmp_path)
    path=tmp_path/'ledger'/f'{DAY}.jsonl'
    rows=[json.loads(line) for line in path.read_text().splitlines()]
    rows[0]['results_sha256']='missing-proof'
    rows[1]['settled_at']='2099-01-01T00:00:00Z'
    path.write_text(''.join(json.dumps(row)+'\n' for row in rows))
    row=build(tmp_path)['records'][0]
    assert row['state']=='pending' and row['profit'] is None



def test_verified_known_miss_is_loss_even_if_another_player_is_unresolved(tmp_path):
    publication(tmp_path);results(tmp_path,outcomes=('miss',))
    row=build(tmp_path)['records'][0]
    assert row['state']=='lost' and row['profit']==-1
    assert [l['state'] for l in row['legs']]==['lost','pending']


def research_publication(root, name='research', price=2.4, version='banker-ev-shadow-v1',created='2026-10-24T09:00:00+00:00'):
    folder=publication(root,name,probability=.2,created=created)
    side=folder/f'Game_{TAG}_Full_Analysis.md.market_legs.json'
    data=json.loads(side.read_text())
    data['review_candidates']=[{'candidate_id':'steady','version':version,'analysis_only':True,'decision':'OBSERVE','odds':price,'expected_value':-.2,
        'sgm_quote':{'captured_at':'2026-10-24T08:59:00+00:00'},
        'legs':[{'player':'First Player','category':'PTS','market':'pts','line':20,'side':'over'}, {'player':'Second Player','category':'REB','market':'reb','line':6,'side':'over'}]}]
    side.write_text(json.dumps(data))
    manifest=folder/'manifest.json';meta=json.loads(manifest.read_text())
    for row in meta['files']:
        if row['name']==side.name:row.update(bytes=side.stat().st_size,sha256=hashlib.sha256(side.read_bytes()).hexdigest())
    manifest.write_text(json.dumps(meta));return folder


def test_negative_ev_research_tracks_real_quote_and_first_choice_without_promotion(tmp_path,monkeypatch):
    import services.nba_latest_analysis as latest
    monkeypatch.setattr(latest,'_review_price',lambda candidate,odds:(2.4,'expired'))
    research_publication(tmp_path);publication(tmp_path,'later-formal',created='2026-10-24T10:00:00+00:00')
    results(tmp_path)
    rows=build(tmp_path)['records'];assert len(rows)==1
    row=rows[0];assert row['tracking_kind']=='research' and row['snapshot_id']=='research'
    assert row['odds']==2.4 and row['state']=='won' and row['profit']==1.4


def test_unverified_research_quote_keeps_accuracy_but_never_invents_roi(tmp_path):
    research_publication(tmp_path);results(tmp_path)
    row=build(tmp_path)['records'][0]
    assert row['tracking_kind']=='research' and row['state']=='unpriced'
    assert row['odds'] is None and row['profit'] is None
    assert all(leg['state']=='won' for leg in row['legs'])


def test_current_research_arm_takes_precedence_over_same_snapshot_legacy_formal(tmp_path,monkeypatch):
    import services.nba_latest_analysis as latest
    monkeypatch.setattr(latest,'_review_price',lambda candidate,odds:(2.4,'expired'))
    folder=research_publication(tmp_path)
    side=folder/f'Game_{TAG}_Full_Analysis.md.market_legs.json';data=json.loads(side.read_text())
    data['combos'][0]['adjusted_joint_prob']=.6;side.write_text(json.dumps(data))
    manifest=folder/'manifest.json';meta=json.loads(manifest.read_text())
    for row in meta['files']:
        if row['name']==side.name:row.update(bytes=side.stat().st_size,sha256=hashlib.sha256(side.read_bytes()).hexdigest())
    manifest.write_text(json.dumps(meta))
    records=build(tmp_path)['records'];assert len(records)==1 and records[0]['tracking_kind']=='research'


def test_tracking_inception_excludes_otherwise_valid_older_publications(tmp_path):
    publication(tmp_path,day='2026-10-24')
    data=build(tmp_path)
    assert data['inception_date']=='2026-10-25' and data['records']==[]
    publication(tmp_path,'launch-day')
    assert len(build(tmp_path)['records'])==1


def test_new_research_version_is_tracked_without_resetting_old_history(tmp_path,monkeypatch):
    import services.nba_latest_analysis as latest
    monkeypatch.setattr(latest,'_review_price',lambda candidate,odds:(2.4,'expired'))
    research_publication(tmp_path,version='banker-ev-shadow-v42')
    row=build(tmp_path)['records'][0]
    assert row['model_version']=='banker-ev-shadow-v42'
    assert row['day']=='2026-10-25'


def test_cached_pre_inception_rows_are_excluded_even_when_source_unavailable():
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from generate_static import _merge_sports_feed
    cached={'sports':{'nba':{'tracking':{'status':'valid','records':[{'id':'old','day':'2026-10-24'},{'id':'keep','day':'2026-10-25','model_version':'v1'}]}}}}
    result=_merge_sports_feed(cached,{'sports':{}})['sports']['nba']['tracking']
    assert [r['id'] for r in result['records']]==['keep']
    assert result['inception_date']=='2026-10-25'


def test_upgraded_model_does_not_replace_first_game_selection_or_original_price(tmp_path,monkeypatch):
    import services.nba_latest_analysis as latest
    monkeypatch.setattr(latest,'_review_price',lambda candidate,odds:(candidate['odds'],'expired'))
    research_publication(tmp_path,'z-first',price=2.4)
    research_publication(tmp_path,'a-upgraded',price=3.2,version='banker-ev-shadow-v2',created='2026-10-24T10:00:00+00:00')
    results(tmp_path)
    records=build(tmp_path)['records'];assert len(records)==1
    assert records[0]['odds']==2.4 and records[0]['snapshot_id']=='z-first'
    assert records[0]['model_version']=='banker-ev-shadow-v1'


def _patch_sidecar(folder, **fields):
    side=folder/f'Game_{TAG}_Full_Analysis.md.market_legs.json'
    data=json.loads(side.read_text());data.update(fields);side.write_text(json.dumps(data))
    manifest=folder/'manifest.json';meta=json.loads(manifest.read_text())
    for row in meta['files']:
        if row['name']==side.name:row.update(bytes=side.stat().st_size,sha256=hashlib.sha256(side.read_bytes()).hexdigest())
    manifest.write_text(json.dumps(meta))


def test_steady_policy_formal_combo_is_tracked_despite_disclosed_negative_ev(tmp_path):
    # EXP-20261027-21: combo 1 IS the B2 selection, so negative EV no longer demotes it.
    folder=research_publication(tmp_path)
    _patch_sidecar(folder,strategy_profile='banker-steady-b2-v1')
    results(tmp_path)
    row=build(tmp_path)['records'][0]
    assert row['tracking_kind']=='formal' and row['odds']==2.5 and row['profit']==1.5
    assert row['strategy_profile']=='banker-steady-b2-v1' and row['model_probability']==.2


def test_steady_policy_without_formal_combo_falls_back_to_research(tmp_path,monkeypatch):
    # A stop-loss pause publishes no combo 1; the research record keeps the line measurable.
    import services.nba_latest_analysis as latest
    monkeypatch.setattr(latest,'_review_price',lambda candidate,odds:(2.4,'expired'))
    folder=research_publication(tmp_path)
    _patch_sidecar(folder,strategy_profile='banker-steady-b2-v1')
    side=folder/f'Game_{TAG}_Full_Analysis.md.market_legs.json'
    data=json.loads(side.read_text());data['combos']=[];side.write_text(json.dumps(data))
    manifest=folder/'manifest.json';meta=json.loads(manifest.read_text())
    for row in meta['files']:
        path=folder/row['name'];row.update(bytes=path.stat().st_size,sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    manifest.write_text(json.dumps(meta))
    results(tmp_path)
    row=build(tmp_path)['records'][0]
    assert row['tracking_kind']=='research' and row['strategy_profile']=='banker-steady-b2-v1'


# ── EXP-20261110-01 大細盤精選 (paper bets, kept out of `records`) ─────────────────

FDAY='2026-11-08'
PICK={'rule':'nba-featured-ou-v1','player':'First Player','team':'BOS','market':'pts','stat':'PTS','ou_line':24.5,
      'side':'under','price':1.9,'other_price':1.9,'p_model':.6,'p_fair':.5,'edge':.1,'milestone_line':25.0}


@pytest.fixture(autouse=True)
def _featured_window(monkeypatch):
    # The live window opens 2026-11-11; fixtures must be in the past to count as published.
    import services.nba_tracking as tracking
    monkeypatch.setattr(tracking,'FEATURED_START_DATE','2026-11-01')


def _featured(root, pick=PICK, name='feat', created='2026-11-07T10:00:00+00:00'):
    folder=publication(root,name,created=created,day=FDAY)
    odds=folder/f'Sportsbet_Odds_{TAG}.json';odds.write_text(json.dumps({'event_start_time':'2026-11-08T00:00:00+00:00'}))
    manifest=folder/'manifest.json';meta=json.loads(manifest.read_text())
    for row in meta['files']:
        if row['name']==odds.name:row.update(bytes=odds.stat().st_size,sha256=hashlib.sha256(odds.read_bytes()).hexdigest())
    manifest.write_text(json.dumps(meta))
    _patch_sidecar(folder,featured=[pick] if pick else [])
    return folder


def _box(root, actual, outcome='hit'):
    directory=root/'ledger';directory.mkdir(exist_ok=True)
    row={'row_type':'settlement','target_date':FDAY,'game_tag':TAG,'player':'First Player','market':'pts','line':25,
         'outcome':outcome,'actual':actual,'results_sha256':'a'*64,'settled_at':'2026-11-08T03:00:00+00:00'}
    (directory/f'{FDAY}.jsonl').write_text(json.dumps(row)+'\n')


def test_featured_pick_settles_from_the_box_score_and_stays_out_of_records(tmp_path):
    _featured(tmp_path);_box(tmp_path,actual=22)
    out=build(tmp_path)
    assert [r['tracking_kind'] for r in out['records']] != ['featured']
    (rec,)=out['featured_records']
    assert (rec['state'],rec['profit'],rec['odds'],rec['legs'][0]['actual']) == ('won',0.9,1.9,22)
    _box(tmp_path,actual=25)
    assert build(tmp_path)['featured_records'][0]['state']=='lost'


def test_featured_minutes_require_same_verified_ou_settlement(tmp_path):
    _featured(tmp_path)
    _box(tmp_path, actual=22)
    path = tmp_path / 'ledger' / (FDAY + '.jsonl')
    milestone = dict(json.loads(path.read_text()), minutes="10")
    exact = dict(milestone, side=PICK['side'], line=PICK['ou_line'], minutes="31:30")
    for candidate, expected in [(dict(exact, side='over'), None), (dict(exact, line=90.5), None),
                                (dict(exact, actual=23), None), (dict(exact, results_sha256='bad'), None),
                                (dict(exact, settled_at='2026-11-08T00:00:00Z'), None), (dict(exact, outcome='miss'), None),
                                (dict(exact, minutes=0), 0), (exact, "31:30"), (exact, "31:30")]:
        path.write_text(json.dumps(milestone) + '\n' + json.dumps(candidate) + '\n')
        rec, = build(tmp_path)['featured_records']
        assert (rec['state'], rec['legs'][0]['actual'], rec['legs'][0]['minutes']) == ('won', 22, expected)
    with path.open('a') as stream:
        stream.write(json.dumps(dict(exact, minutes="33:00")) + '\n')
    rec, = build(tmp_path)['featured_records']
    assert rec['state'] == 'won' and rec['legs'][0]['minutes'] is None


def test_featured_first_publication_wins_and_void_is_not_a_bet(tmp_path):
    _featured(tmp_path,name='z-first')
    _featured(tmp_path,pick={**PICK,'side':'over','price':2.4},name='a-later',created='2026-11-07T11:00:00+00:00')
    _box(tmp_path,actual=0,outcome='void')
    (rec,)=build(tmp_path)['featured_records']
    assert (rec['odds'],rec['legs'][0]['side'],rec['state'],rec['profit'])==(1.9,'under','void',None)


def test_featured_before_inception_or_invalid_is_ignored(tmp_path):
    publication(tmp_path,'old',day=DAY)
    _patch_sidecar(tmp_path/f'{DAY} NBA Analysis'/'_prediction_snapshots'/'old',featured=[PICK])
    _featured(tmp_path,pick={**PICK,'ou_line':25.0},name='bad')   # integer line is a milestone, not O/U
    assert build(tmp_path)['featured_records']==[]


def test_featured_merge_keeps_cold_days_and_replaces_covered_ones():
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from generate_static import _merge_sports_feed
    old={'status':'valid','records':[],'featured_records':[{'id':'nba:2026-11-11:A_B:featured','day':'2026-11-11','state':'won'},
                                                          {'id':'nba:2026-11-12:A_B:featured','day':'2026-11-12','state':'pending'}]}
    fresh={'status':'valid','covered_dates':['2026-11-12'],'records':[],
           'featured_records':[{'id':'nba:2026-11-12:A_B:featured','day':'2026-11-12','state':'lost'}]}
    result=_merge_sports_feed({'sports':{'nba':{'tracking':old}}},{'sports':{'nba':{'tracking':fresh}}})['sports']['nba']['tracking']
    assert [(r['day'],r['state']) for r in result['featured_records']]==[('2026-11-11','won'),('2026-11-12','lost')]


# ── Kelvin 2026-11-11: a morning refresh that changes a slip replaces it ──────────

def _swap_leg(folder, player='Third Player', market='ast', line=4.0, price=2.8):
    side=folder/f'Game_{TAG}_Full_Analysis.md.market_legs.json'
    data=json.loads(side.read_text());combo=data['combos'][0]
    combo['legs'][1]={'player':player,'market':market,'line':line,'price':1.6,'p_final':.8,'desc':f'{player} {market.upper()} {line}+'}
    combo['sportsbet_sgm_price']=price;combo['sgm_quote']['decimal_odds']=price
    side.write_text(json.dumps(data))
    manifest=folder/'manifest.json';meta=json.loads(manifest.read_text())
    for row in meta['files']:
        if row['name']==side.name:row.update(bytes=side.stat().st_size,sha256=hashlib.sha256(side.read_bytes()).hexdigest())
    manifest.write_text(json.dumps(meta))


def test_morning_refresh_that_changes_a_slip_replaces_it_and_keeps_the_2100_slip(tmp_path):
    publication(tmp_path,'z-2100')
    _swap_leg(publication(tmp_path,'a-0830',role='final_refresh',created='2026-10-24T21:30:00+00:00'))
    rows=build(tmp_path)['records'];assert len(rows)==1
    row=rows[0]
    assert row['snapshot_id']=='a-0830' and row['odds']==2.8
    assert [l['player'] for l in row['legs']]==['First Player','Third Player']
    update=row['morning_update']
    assert update['from']['odds']==2.5 and [l['player'] for l in update['from']['legs']]==['First Player','Second Player']
    assert update['from']['legs'][1]['market']=='reb' and not update.get('cancelled')


def test_morning_refresh_with_the_same_legs_keeps_the_2100_slip_and_price(tmp_path):
    publication(tmp_path,'z-2100');publication(tmp_path,'a-0830',price=3.1,role='final_refresh',created='2026-10-24T21:30:00+00:00')
    row=build(tmp_path)['records'][0]
    assert row['snapshot_id']=='z-2100' and row['odds']==2.5 and 'morning_update' not in row


def test_morning_refresh_without_a_slip_cancels_it_as_void(tmp_path):
    publication(tmp_path,'z-2100')
    publication(tmp_path,'a-0830',probability=.2,role='final_refresh',created='2026-10-24T21:30:00+00:00')
    results(tmp_path)
    row=build(tmp_path)['records'][0]
    assert row['state']=='void' and row['profit'] is None
    assert row['morning_update']['cancelled'] is True and row['morning_update']['from']['odds']==2.5


# ── Kelvin 2026-12-01：由 2026-12-02 賽日起，21:00 注單朝早唔換、唔作廢 ──────────

def _no_morning_change(monkeypatch):
    import services.nba_tracking as nt
    assert nt.NO_MORNING_CHANGE_FROM=='2026-12-02'
    monkeypatch.setattr(nt,'NO_MORNING_CHANGE_FROM',DAY)   # 測試日當生效日


def test_from_new_day_a_changed_morning_slip_does_not_replace_the_2100_slip(tmp_path,monkeypatch):
    _no_morning_change(monkeypatch)
    publication(tmp_path,'z-2100')
    _swap_leg(publication(tmp_path,'a-0830',role='final_refresh',created='2026-10-24T21:30:00+00:00'))
    (row,)=build(tmp_path)['records']
    assert row['snapshot_id']=='z-2100' and row['odds']==2.5 and 'morning_update' not in row
    assert [l['player'] for l in row['legs']]==['First Player','Second Player']


def test_from_new_day_a_morning_no_bet_does_not_void_the_2100_slip(tmp_path,monkeypatch):
    _no_morning_change(monkeypatch)
    publication(tmp_path,'z-2100')
    publication(tmp_path,'a-0830',probability=.2,role='final_refresh',created='2026-10-24T21:30:00+00:00')
    (row,)=build(tmp_path)['records']
    assert row['state']!='void' and 'morning_update' not in row


def test_sgm_record_carries_sportsbet_event_id_for_the_link(tmp_path):
    publication(tmp_path,'z-2100')
    row=build(tmp_path)['records'][0]
    assert 'sportsbet_event_id' in row


def test_each_leg_carries_what_it_was_priced_from(tmp_path):
    folder=publication(tmp_path,'why')
    explain={'opponent':'DEN','l10':[8,7,5],'avg':6.7,'median':7,'minutes_l10':32.1,
             'expect':{'mu':7.3,'minutes':31.9,'per_minute':0.228,'opponent_factor':1.0,'games':12}}
    _patch_sidecar(folder,selection_diagnostics={'rule':'banker'},legs=[
        {'player':'Second Player','team':'AAA','market':'reb','line':6.0,'side':'over','price':1.5,'p_market':.6667,
         'p_s':.68,'p_c':.7,'p_final':.69,'p_l10_base_rate':.8,'hit_l5':.8,'cov':.31,'explain':explain}])
    first,second=build(tmp_path)['records'][0]['legs']
    assert first['why'] is None                      # a leg the sidecar never priced explains nothing
    assert second['why']['expect']['mu']==7.3 and second['why']['l10']==[8,7,5]
    assert second['why']['p_s']==.68 and second['why']['rule']=='banker' and second['why']['opponent']=='DEN'


def test_featured_market_withdrawn_before_tip_is_void_whatever_the_box_score(tmp_path):
    """Kelvin 2026-11-17: Sportsbet pulled the O/U after 21:00, so the bet could not be placed."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'.agents'/'skills'/'nba'/'nba_daily_auto'))
    import nba_featured_availability as availability
    _featured(tmp_path);_box(tmp_path,actual=22)
    day=tmp_path/f'{FDAY} NBA Analysis'
    pick={**PICK,'game_tag':TAG}
    (day/f'Sportsbet_Odds_{TAG}.json').write_text(json.dumps({'two_way_capture':{'group_api':'ok'},'player_props_two_way':{'points':{'Other Player':{'10.5':{'over':'1.9','under':'1.9'}}}}}))
    assert [p['player'] for p in availability.check(day,[pick],{TAG},now=datetime(2026,11,7,20,tzinfo=timezone.utc))]==['First Player']
    (rec,)=build(tmp_path)['featured_records']
    assert (rec['state'],rec['profit'],rec['void_reason'],rec['legs'][0]['actual'])==('void',None,'market_withdrawn','void')


# ── D32（Kelvin 2027-01-01）：正式精選開賽前收盤照計；舊口徑只留畀凍結評估器／shadow ──────────

WITHDRAWN_AT='2026-11-07T12:00:00Z'


def official(root, **kw):return build_tracking([root],root,lambda *a,**k:(True,[]),settle_withdrawn=True,**kw)


def _pulled(root, player='First Player', tag=None):
    path=root/f'{FDAY} NBA Analysis'/'Featured_Availability.json'
    data=json.loads(path.read_text()) if path.exists() else {}
    data[tag or TAG]={'pick':[player,'pts',24.5,'under'],'withdrawn_at':WITHDRAWN_AT}
    path.write_text(json.dumps(data))
    return path


@pytest.mark.parametrize('actual, state, profit', [(22, 'won', 0.9), (25, 'lost', -1)])
def test_d32_withdrawn_and_played_settles_at_the_2100_line_and_price(tmp_path, actual, state, profit):
    from nba_daily_auto import nba_combo_roi
    _featured(tmp_path);_box(tmp_path,actual=actual);_pulled(tmp_path)
    for kw in ({}, {'guard_unavailable': True}, {'official_featured': True}):
        (rec,)=official(tmp_path, **kw)['featured_records']
        assert (rec['state'],rec['profit'],rec['odds'],rec['legs'][0]['actual'])==(state,profit,1.9,actual)
        assert rec['withdrawn_at']==WITHDRAWN_AT and rec['withdrawn_note']=='開賽前已收盤，照計'
        assert 'void_reason' not in rec and 'availability_unverified' not in rec
    days=nba_combo_roi.tracking_days({'records':official(tmp_path)['featured_records']})
    assert days[FDAY]=={'bets':1,'hits':int(state=='won'),'stake':1.0,'pnl':profit}
    assert nba_combo_roi.tracking_days({'records':build(tmp_path)['featured_records']})=={}   # 舊口徑照 void


def test_d32_withdrawn_and_did_not_play_is_void(tmp_path):
    _featured(tmp_path);_pulled(tmp_path)
    (tmp_path/'ledger').mkdir()
    row={'row_type':'settlement','target_date':FDAY,'game_tag':TAG,'player':'First Player','market':'pts','line':25,
         'outcome':'void','actual':None,'void_reason':'dnp','results_sha256':'a'*64,'settled_at':'2026-11-08T03:00:00+00:00'}
    (tmp_path/'ledger'/f'{FDAY}.jsonl').write_text(json.dumps(row)+'\n')
    (rec,)=official(tmp_path)['featured_records']
    assert (rec['state'],rec['profit'],rec['legs'][0]['actual'],rec['void_reason'])==('void',None,'void','dnp')
    assert rec['withdrawn_at']==WITHDRAWN_AT


def test_d32_withdrawn_without_a_result_is_pending_not_void(tmp_path):
    _featured(tmp_path);_pulled(tmp_path)
    (rec,)=official(tmp_path, guard_unavailable=True)['featured_records']
    assert (rec['state'],rec['profit'],rec['legs'][0]['actual'])==('pending',None,None)
    assert 'void_reason' not in rec and rec['withdrawn_at']==WITHDRAWN_AT


def test_d32_backfill_uses_the_same_settlement(tmp_path, monkeypatch):
    _main_and_backfill(tmp_path, monkeypatch)       # 補位（LAL_GSW）開賽前收咗盤，實際 22 < 24.5
    rows=_kinds(official(tmp_path))
    assert (rows['featured_backfill']['state'],rows['featured_backfill']['profit'])==('won',0.9)
    assert rows['featured_backfill']['withdrawn_at']==WITHDRAWN_AT and 'void_reason' not in rows['featured_backfill']
    assert _kinds(build(tmp_path))['featured_backfill']['void_reason']=='market_withdrawn'   # 凍結口徑不變


def test_d32_old_withdrawn_void_is_corrected_on_merge(tmp_path, monkeypatch):
    from generate_static import _merge_sports_feed
    _featured(tmp_path);_box(tmp_path,actual=22);path=_pulled(tmp_path)
    old=build(tmp_path)                                  # 之前發佈嘅 feed：舊口徑作廢
    assert old['featured_records'][0]['void_reason']=='market_withdrawn'
    merge=lambda a,b:_merge_sports_feed({'sports':{'nba':{'tracking':a}}},{'sports':{'nba':{'tracking':b}}})['sports']['nba']['tracking']
    fresh=official(tmp_path, guard_unavailable=True, official_featured=True)
    (rec,)=merge(old,fresh)['featured_records']
    assert (rec['state'],rec['profit'],rec['withdrawn_at'])==('won',0.9,WITHDRAWN_AT) and 'void_reason' not in rec
    original=Path.read_text
    def read(file,*a,**kw):
        if file==path:raise OSError('unavailable')
        return original(file,*a,**kw)
    monkeypatch.setattr(Path,'read_text',read)
    unreadable=official(tmp_path, guard_unavailable=True, official_featured=True)
    (rec,)=merge(old,unreadable)['featured_records']
    assert (rec['state'],rec['profit'])==('won',0.9)    # 收盤檔讀唔到都唔影響結算，亦唔再用返舊作廢


def test_d32_frozen_evaluators_and_shadow_keep_the_old_rule():
    """凍結評估器、shadow 臂、learning_split、slips 對數都唔准開 settle_withdrawn（預設舊口徑）。"""
    import inspect
    from services.nba_tracking import _featured_records, build_tracking, export_tracking
    for fn in (_featured_records, build_tracking, export_tracking):
        assert inspect.signature(fn).parameters['settle_withdrawn'].default is False
    repo=Path(__file__).resolve().parents[2]
    for rel in ('docs/experiments/patches/nba_featured/evaluate.py',
                'docs/experiments/patches/nba_featured_backfill/evaluate.py',
                'docs/experiments/patches/nba_featured_disagree/evaluate.py',
                'docs/experiments/patches/nba_ms2_profit/evaluate.py',
                '.agents/skills/nba/nba_daily_auto/nba_featured_shadow_record.py',
                '.agents/skills/shared_wong_choi/learning_split.py',
                '.agents/skills/shared_wong_choi/frozen_specs.py',
                '.agents/skills/nba/nba_engine/slips/reconcile.py'):
        assert 'settle_withdrawn' not in (repo/rel).read_text(encoding='utf-8'), rel


def test_d32_official_callers_enable_the_new_rule():
    repo=Path(__file__).resolve().parents[2]
    auto=repo/'.agents/skills/nba/nba_daily_auto'
    schedule=(auto/'nba_daily_schedule.py').read_text(encoding='utf-8')
    assert schedule.count('settle_withdrawn=True')==3        # 收盤檢查、覆盤文字、ROI 板
    for path in (auto/'nba_featured_card.py',
                 repo/'Horse_Racing_Dashboard/backend/services/multisport_exporter.py',
                 auto/'nba_featured_roi_rebuild.py'):
        assert 'settle_withdrawn=True' in path.read_text(encoding='utf-8'), path


def test_d32_shadow_settlement_keeps_old_void(tmp_path, monkeypatch):
    """shadow 臂直接叫 `_featured_records`（冇傳 settle_withdrawn）：收咗盤照舊 void。"""
    from services.nba_tracking import _featured_records
    import services.nba_tracking as nt
    folder=_featured(tmp_path);_pulled(tmp_path)
    monkeypatch.setattr(nt,'_daily_top',lambda picks:picks)
    args=(FDAY,[(PICK,TAG,folder/f'Game_{TAG}_Full_Analysis.md',{},'')],{(TAG,'First Player','pts'):{'actual':22}},[tmp_path/f'{FDAY} NBA Analysis'])
    assert _featured_records(*args)[0]['void_reason']=='market_withdrawn'
    assert _featured_records(*args, settle_withdrawn=True)[0]['state']=='won'


def _projection_sidecar():
    leg = lambda p, pid, team, m, line, **kw: {'player': p, 'player_id': pid, 'team': team, 'market': m, 'line': line, **kw}
    estimate = lambda p, team, **kw: {'player': p, 'team': team, 'model_id': 'nb', 'pts': 22.0, 'reb': 7.0, 'ast': 3.0, 'fg3m': 1.0, **kw}
    return {'legs': [leg('A', '1', 'BOS', 'pts', 20.0, explain={'expect': {'minutes': 34.0}}),
                     leg('A', '1', 'BOS', 'pts', 25.0, explain={'expect': {'minutes': 99.0}}),   # 同一項第二條線唔重覆計
                     leg('A', '1', 'BOS', 'reb', 6.0),
                     leg('B', '2', 'NYK', 'ast', 5.0),
                     leg('C', '3', 'NYK', 'pts', 10.0, explain={}),
                     leg('D', '4', 'NYK', 'reb', 4.0)],
            'new_base_estimates': {'1': estimate('A', 'BOS'), '2': estimate('B', 'NYK'), '4': estimate('D', 'NYK')}}


def _projection_actuals(day=DAY):
    row = lambda p, m, outcome, actual=None, **kw: ((TAG, p, m), {'game_tag': TAG, 'player': p, 'market': m, 'outcome': outcome, 'actual': actual, **kw})
    return dict([row('A', 'pts', 'hit', 30, minutes='36:30'), row('A', 'reb', 'miss', 4, minutes='36:30'),
                 row('B', 'ast', 'void', verify_status='↩️ VOID_DNP', minutes='0:00')])


def test_projection_pairs_use_sealed_values_and_never_fill_zero():
    from services.nba_tracking import projection_pairs
    rows = projection_pairs(DAY, TAG, _projection_sidecar(), _projection_actuals())
    by = {(r['player'], r.get('stat')): r for r in rows}
    assert (by['A', 'pts']['pred'], by['A', 'pts']['actual']) == (22.0, 30)
    assert (by['A', 'reb']['pred'], by['A', 'reb']['actual']) == (7.0, 4)
    assert (by['A', 'min']['pred'], by['A', 'min']['actual']) == (34.0, 36.5)
    assert ('A', 'ast') not in by and ('A', 'fg3m') not in by          # 冇封存腿嘅項目唔砌
    assert by['B', None] == {'day': DAY, 'game_tag': TAG, 'player': 'B', 'dnp': True}   # 冇上陣分開數
    assert ('B', 'ast') not in by
    assert by['C', 'pts']['pred'] is None and by['C', 'pts']['actual'] is None     # 冇新底估計、未結算：None 唔係 0
    assert by['C', 'min']['pred'] is None
    assert by['D', 'reb']['pred'] == 7.0 and by['D', 'reb']['actual'] is None and ('D', 'min') not in by
    void = {**_projection_actuals(), (TAG, 'A', 'pts'): {'outcome': 'void', 'verify_status': '↩️ VOID_GAME'}}
    assert not any(r['player'] == 'A' for r in projection_pairs(DAY, TAG, _projection_sidecar(), void))   # 成場作廢唔計


def test_projection_summary_daily_and_14_day_window():
    from services.nba_tracking import projection_pairs, projection_summary
    assert projection_summary([])['status'] == 'empty'
    pending = projection_pairs(DAY, TAG, _projection_sidecar(), {})
    assert projection_summary(pending) == {'status': 'empty', 'source': projection_summary([])['source'], 'days': [], 'trailing': None}
    rows = (projection_pairs('2026-12-20', TAG, _projection_sidecar(), _projection_actuals())
            + projection_pairs('2026-12-06', TAG, _projection_sidecar(), _projection_actuals())     # 14 日以外
            + [{'day': '2026-12-07', 'game_tag': TAG, 'player': 'E', 'stat': 'pts', 'pred': 10.0, 'actual': 14}])
    out = projection_summary(rows)
    assert out['window'] == {'from': '2026-12-07', 'to': '2026-12-20'}
    assert [d['day'] for d in out['days']] == ['2026-12-20', '2026-12-07']
    pts = out['trailing']['stats']['pts']
    assert pts == {'n': 2, 'missing': 1, 'pred': 16.0, 'actual': 22.0, 'abs_error': 6.0}   # (8+4)/2；C 未有
    assert out['days'][0]['stats']['reb'] == {'n': 1, 'missing': 1, 'pred': 7.0, 'actual': 4.0, 'abs_error': 3.0}
    assert out['days'][0]['stats']['ast'] == {'n': 0, 'missing': 0, 'pred': None, 'actual': None, 'abs_error': None}
    assert out['days'][0]['stats']['min']['abs_error'] == 2.5
    assert out['trailing']['dnp'] == 1 and out['days'][1]['dnp'] == 0
    assert out['source']['pts'] == 'new_base_estimates' and out['source']['min'] == 'pts_leg_explain_expect_minutes'


def test_projection_review_in_tracking_reads_first_publication_and_ledger(tmp_path):
    folder = publication(tmp_path)
    sidecar_path = folder / f'Game_{TAG}_Full_Analysis.md.market_legs.json'
    sidecar = {**json.loads(sidecar_path.read_text()), **_projection_sidecar()}
    sidecar_path.write_text(json.dumps(sidecar))
    manifest = json.loads((folder / 'manifest.json').read_text())
    for f in manifest['files']:
        if f['name'] == sidecar_path.name:
            f.update(bytes=sidecar_path.stat().st_size, sha256=hashlib.sha256(sidecar_path.read_bytes()).hexdigest())
    (folder / 'manifest.json').write_text(json.dumps(manifest))
    (tmp_path / 'ledger').mkdir()
    rows = [{'row_type': 'settlement', 'target_date': DAY, 'line': 1, 'results_sha256': 'a' * 64,
             'settled_at': '2026-10-25T03:00:00+00:00', **r} for r in _projection_actuals().values()]
    (tmp_path / 'ledger' / f'{DAY}.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
    out = build(tmp_path)['projection_review']
    assert out['status'] == 'valid' and out['window']['to'] == DAY
    assert out['trailing']['stats']['pts']['n'] == 1 and out['trailing']['stats']['pts']['pred'] == 22.0
    assert out['trailing']['dnp'] == 1
    assert 'projection_review' not in build_tracking([tmp_path], tmp_path, lambda *a, **kw: (True, []), cards_only=True)


def test_recal_forward_failure_does_not_break_tracking(tmp_path, monkeypatch):
    import importlib.util
    from services.nba_tracking import _recal_forward

    def fail(*args, **kwargs):
        raise OSError("missing evaluator")

    monkeypatch.setattr(importlib.util, "spec_from_file_location", fail)
    assert _recal_forward(tmp_path) == {"status": "unavailable", "error": "OSError: missing evaluator"}


def test_clv_annotation_failure_does_not_break_tracking(tmp_path, monkeypatch):
    _featured(tmp_path)
    import nba_featured_clv
    def fail(*args, **kwargs):
        raise RuntimeError('CLV failure')
    monkeypatch.setattr(nba_featured_clv, 'annotate', fail)
    out = build(tmp_path)
    assert len(out['featured_records']) == 1
    assert out['featured_clv'] is None


def test_featured_forward_board_counts(tmp_path, monkeypatch):
    from services import nba_tracking
    import json
    monkeypatch.setenv('WC_FORWARD_BOARD_ROOT', str(tmp_path))
    assert nba_tracking._featured_forward_counts() is None
    (tmp_path / 'nba.json').write_text(json.dumps({'tests': [
        {'key': 'featured_250', 'count': 240},
        {'key': 'featured_1000', 'count': 240},
        {'key': 'ou_sgm_buffer', 'count': 12},
        {'key': 'ou_sgm_value', 'count': 7},
    ]}))
    assert nba_tracking._featured_forward_counts() == {
        'featured_250': 240,
        'featured_1000': 240,
        'ou_sgm_buffer': 12,
        'ou_sgm_value': 7,
    }
    (tmp_path / 'nba.json').write_text('{')
    assert nba_tracking._featured_forward_counts() == {}


def test_ou_sgm_records_reads_one_miss_and_skips_malformed(tmp_path, caplog):
    from services import nba_tracking
    folder = tmp_path / 'forward'
    folder.mkdir()
    legs = [
        {'player': 'A', 'team': 'BOS', 'market': 'pts', 'ou_line': 20.5, 'side': 'over', 'p_model': .6, 'p_fair': .5, 'edge': .1, 'price': 2.0, 'signed_buffer': 1.5},
        {'player': 'B', 'team': 'LAL', 'market': 'reb', 'ou_line': 6.5, 'side': 'under', 'p_model': .62, 'p_fair': .52, 'edge': .1, 'price': 1.9, 'signed_buffer': 1.2},
        {'player': 'C', 'team': 'BOS', 'market': 'ast', 'ou_line': 4.5, 'side': 'over', 'p_model': .58, 'p_fair': .5, 'edge': .08, 'price': 2.0, 'signed_buffer': None},
    ]
    rows = [
        'null',
        json.dumps({'row_type': 'decision', 'status': 'selected', 'day': '2026-12-22', 'ticket_id': 't1',
                    'game_tag': 'BOS_LAL', 'price': 6.0, 'p_win': .21, 'p_one_miss': .42,
                    'ev': .26, 'ev_return': .554, 'legs': legs, 'sportsbet_event_id': '12345'}),
        json.dumps({'row_type': 'settlement', 'day': '2026-12-22', 'ticket_id': 't1',
                    'outcome': 'miss', 'ticket_state': 'one_miss', 'pnl': -0.3,
                    'leg_outcomes': [{'outcome': 'won', 'actual': 22}, {'outcome': 'lost', 'actual': 8}, {'outcome': 'won', 'actual': 5}]}),
    ]
    (folder / 'ou_sgm_buffer_v1.jsonl').write_text('\n'.join(rows) + '\n')
    out = nba_tracking._ou_sgm_records([tmp_path], 'ou_sgm_buffer_v1.jsonl')
    assert len(out) == 1
    assert out[0]['state'] == 'one_miss' and out[0]['profit'] == -0.3
    assert out[0]['sportsbet_event_id'] == '12345'
    assert 'malformed' in caplog.text
    assert nba_tracking._ou_sgm_records([tmp_path, tmp_path], 'ou_sgm_buffer_v1.jsonl') == []


def test_c_tracking_uses_published_combo_not_b2_shadow(tmp_path):
    folder = publication(tmp_path)
    path = folder / f'Game_{TAG}_Full_Analysis.md.market_legs.json'
    side = json.loads(path.read_text())
    side.update(strategy_profile='banker-steady-c-ms2-v1', sgm_rule='banker-c-ms2-v1',
                selection_diagnostics={'research_shadow': {'legs': [{'player': 'Shadow Only'}]}})
    content = json.dumps(side)
    path.write_text(content)
    manifest_path = folder / 'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    entry = next(f for f in manifest['files'] if f['name'] == path.name)
    entry.update(bytes=len(content.encode()), sha256=hashlib.sha256(content.encode()).hexdigest())
    manifest_path.write_text(json.dumps(manifest))
    results(tmp_path)
    rows = build(tmp_path)['records']
    assert len(rows) == 1 and rows[0]['rule'] == 'banker-c-ms2-v1'
    assert rows[0]['model_version'] == 'banker-c-ms2-v1'
    assert rows[0]['strategy_profile'] == 'banker-steady-c-ms2-v1'
    assert {l['player'] for l in rows[0]['legs']} == {'First Player', 'Second Player'}


def test_switch_day_c_refresh_replaces_b2_slip_with_c_policy(tmp_path, monkeypatch):
    from services import nba_tracking
    monkeypatch.setattr(nba_tracking, 'SGM_SWITCH_DAY', '2026-10-25')
    # EXP-20261129-10 修訂 2: B2 21:00 publication, C morning refresh with different legs -> C replaces it.
    first = publication(tmp_path, 'z-2100')
    _patch_sidecar(first, strategy_profile='banker-steady-b2-v1')
    refresh = publication(tmp_path, 'a-0830', role='final_refresh', created='2026-10-24T21:30:00+00:00')
    _swap_leg(refresh)
    _patch_sidecar(refresh, strategy_profile='banker-steady-c-ms2-v1', sgm_rule='banker-c-ms2-v1')
    results(tmp_path)
    row = build(tmp_path)['records'][0]
    assert row['snapshot_id'] == 'a-0830' and row['rule'] == 'banker-c-ms2-v1'
    assert row['strategy_profile'] == 'banker-steady-c-ms2-v1' and row['morning_update']['from']
    from nba_steady_policy import counted, POLICY, C_POLICY
    assert counted([row], policy=POLICY) == []


def test_switch_day_c_refresh_may_create_record_after_b2_no_bet(tmp_path, monkeypatch):
    from services import nba_tracking
    monkeypatch.setattr(nba_tracking, 'SGM_SWITCH_DAY', '2026-10-25')
    prod = publication(tmp_path, 'z-prod', probability=.2)
    _patch_sidecar(prod, sgm_rule='banker-b2-v1')
    refresh = publication(tmp_path, 'a-refresh', role='final_refresh', created='2026-10-24T21:30:00+00:00')
    _patch_sidecar(refresh, strategy_profile='banker-steady-c-ms2-v1', sgm_rule='banker-c-ms2-v1')
    rows = build(tmp_path)['records']
    assert len(rows) == 1 and rows[0]['rule'] == 'banker-c-ms2-v1'


def test_b2_refresh_never_replaces_c_publication(tmp_path):
    first = publication(tmp_path, 'z-2100')
    _patch_sidecar(first, strategy_profile='banker-steady-c-ms2-v1', sgm_rule='banker-c-ms2-v1')
    refresh = publication(tmp_path, 'a-0830', role='final_refresh', created='2026-10-24T21:30:00+00:00')
    _swap_leg(refresh)
    _patch_sidecar(refresh, strategy_profile='banker-steady-b2-v1', sgm_rule='banker-b2-v1')
    results(tmp_path)
    row = build(tmp_path)['records'][0]
    assert row['snapshot_id'] == 'z-2100' and row['rule'] == 'banker-c-ms2-v1' and 'morning_update' not in row


def test_upgrade_only_on_switch_day_and_c_no_bet_keeps_b2(tmp_path, monkeypatch):
    from services import nba_tracking
    first = publication(tmp_path, 'z-2100')
    _patch_sidecar(first, strategy_profile='banker-steady-b2-v1')
    refresh = publication(tmp_path, 'a-0830', role='final_refresh', created='2026-10-24T21:30:00+00:00', probability=.2)
    _patch_sidecar(refresh, strategy_profile='banker-steady-c-ms2-v1', sgm_rule='banker-c-ms2-v1')
    results(tmp_path)
    monkeypatch.setattr(nba_tracking, 'SGM_SWITCH_DAY', '2026-10-25')
    row = build(tmp_path)['records'][0]          # C refresh has no slip -> B2 slip kept, not voided
    assert row['rule'] == 'banker-b2-v1' and row['state'] != 'void' and 'morning_update' not in row
    assert nba_tracking._upgrade('banker-b2-v1', 'banker-c-ms2-v1', '2026-12-01', 'final_refresh') is False
    assert nba_tracking._upgrade('banker-b2-v1', 'banker-c-ms2-v1', nba_tracking.SGM_SWITCH_DAY, 'production') is False


def test_new_policy_never_creates_morning_bet_even_without_production_bet(tmp_path, monkeypatch):
    _no_morning_change(monkeypatch)
    publication(tmp_path, 'production', probability=.2)
    publication(tmp_path, 'morning', role='final_refresh', created='2026-10-24T21:30:00+00:00')
    assert build(tmp_path)['records'] == []


def test_new_policy_never_creates_morning_bet_without_production_snapshot(tmp_path, monkeypatch):
    _no_morning_change(monkeypatch)
    publication(tmp_path, 'morning', role='final_refresh')
    assert build(tmp_path)['records'] == []


def test_role_precedes_timestamp_when_selecting_sgm(tmp_path, monkeypatch):
    _no_morning_change(monkeypatch)
    publication(tmp_path, 'production', created='2026-10-24T10:00:00+00:00')
    publication(tmp_path, 'morning', role='final_refresh', created='2026-10-24T09:00:00+00:00')
    assert build(tmp_path)['records'][0]['snapshot_id'] == 'production'


def test_before_effective_day_keeps_original_chronological_order(tmp_path):
    """Sol 2026-12-02：生效日前唔好將 production 排先 —— 較早冇單嘅 refresh、較後有單嘅 production，原單維持（唔變 void）。"""
    publication(tmp_path, 'morning', role='final_refresh', created='2026-10-24T09:00:00+00:00', probability=.2)
    publication(tmp_path, 'production', created='2026-10-24T10:00:00+00:00')
    row = build(tmp_path)['records'][0]
    assert row['snapshot_id'] == 'production' and row['state'] != 'void' and 'morning_update' not in row


def test_merge_empty_local_records_preserves_both_cached_kinds():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from generate_static import _merge_sports_feed
    old={'status':'valid','records':[{'id':'sgm','day':DAY}], 'featured_records':[{'id':'featured','day':DAY}]}
    fresh={'status':'valid','covered_dates':[DAY],'records':[], 'featured_records':[]}
    result=_merge_sports_feed({'sports':{'nba':{'tracking':old}}}, {'sports':{'nba':{'tracking':fresh}}})['sports']['nba']['tracking']
    assert result['records'] == old['records']
    assert result['featured_records'] == old['featured_records']


def test_featured_pick_carries_milestone_leg_analysis(tmp_path):
    """Kelvin 2026-12-02：精選都要有「點解揀」—— 借同一球員同一 stat 嘅 milestone 腿 explain。"""
    import services.nba_tracking as nt
    report = tmp_path / 'Game_A_B_Full_Analysis.md'
    sidecar = {'legs': [{'player': 'P', 'market': 'reb', 'line': 4.0, 'price': 1.3, 'p_final': .7, 'p_s': .68,
                         'explain': {'l10': [5, 3, 4], 'avg': 4.0, 'expect': {'mu': 4.2}}},
                        {'player': 'P', 'market': 'reb', 'line': 5.0, 'price': 2.0, 'p_final': .4}]}
    Path(str(report) + '.market_legs.json').write_text(json.dumps(sidecar))
    why = nt._featured_why(report, {'player': 'P', 'market': 'reb', 'milestone_line': 4.0})
    assert why['l10'] == [5, 3, 4] and why['p_s'] == .68 and why['expect']['mu'] == 4.2
    assert nt._featured_why(report, {'player': 'Q', 'market': 'reb', 'milestone_line': 4.0}) is None
    assert nt._featured_why(tmp_path / 'missing.md', {'player': 'P', 'market': 'reb', 'milestone_line': 4.0}) is None


def test_ladbrokes_paper_settlement_and_isolation(tmp_path):
    import services.nba_tracking as nt
    TAG = 'HOU_CHI'
    day = '2026-12-04'
    folder = tmp_path / f'{day} NBA Analysis'
    folder.mkdir()
    legs = [{'player': 'Jabari Smith', 'roster_name': 'Jabari Smith Jr.', 'player_id': '4432639', 'team': 'HOU', 'market': 'pts', 'line': 20, 'side': 'over', 'lb_price': 1.5, 'sb_price': 1.4, 'p_final': .8},
            {'player': 'Second Player', 'team': 'CHI', 'market': 'reb', 'line': 6, 'side': 'over', 'lb_price': None, 'sb_price': 1.4, 'p_final': .7}]
    payload = {'target_date': day, 'tag': TAG, 'decision': 'BET', 'odds': 2.5, 'legs': legs, 'sb_combo': {},
               'captured_at': '2026-12-03T10:10:00+00:00', 'event_start_time': '2026-12-04T00:40:00+00:00'}
    (folder / f'Ladbrokes_SGM_{TAG}.json').write_text(json.dumps(payload))
    # 開波後先報價嘅紀錄唔計（EXP-20261203-41）
    (folder / 'Ladbrokes_SGM_LATE_TAG.json').write_text(json.dumps({**payload, 'tag': 'LATE_TAG', 'captured_at': '2026-12-04T01:00:00+00:00'}))
    (folder / 'Ladbrokes_SGM_NO_BET.json').write_text(json.dumps({**payload, 'tag': 'NO_BET', 'decision': 'NO_BET'}))
    ledger = tmp_path / 'ledger'
    ledger.mkdir()
    def settle(outcomes):
        rows = [{**leg, 'row_type': 'settlement', 'target_date': day, 'game_tag': TAG, 'outcome': outcome,
                 'actual': 25, 'results_sha256': 'a'*64, 'settled_at': '2026-10-25T03:00:00+00:00'} for leg, outcome in zip(legs, outcomes)]
        (ledger / f'{day}.jsonl').write_text(''.join(json.dumps(row)+'\n' for row in rows))
    settle(['hit', 'hit'])
    out = build(tmp_path)
    assert out['records'] == [] and out['featured_records'] == []
    assert len(out['ladbrokes_records']) == 1 and out['ladbrokes_records'][0]['profit'] == 1.5
    assert out['ladbrokes_summary']['bets'] == 1 and out['ladbrokes_summary']['wins'] == 1
    assert [(a['game_tag'], a['decision']) for a in out['ladbrokes_activity']] == [(TAG, 'BET'), ('NO_BET', 'NO_BET')]
    rec = out['ladbrokes_records'][0]   # 同 Sportsbet SGM 卡同一個形狀（Kelvin 2026-12-03）
    assert (rec['legs'][0]['roster_name'], rec['legs'][0]['player_id']) == ('Jabari Smith Jr.', '4432639')
    assert 'player_id' not in rec['legs'][1]
    assert rec['book'] == 'ladbrokes' and rec['tracking_kind'] == 'formal'
    assert rec['model_probability'] == .56
    assert [leg['price'] for leg in rec['legs']] == [1.5, None]
    assert all(leg['price_book'] == 'ladbrokes' and 'sb_price' not in leg for leg in rec['legs'])
    assert nt._ladbrokes_joint([{'p_final': .8}, {'p_final': None}]) is None
    assert nt._ladbrokes_joint([]) is None
    assert [leg['stat'] for leg in rec['legs']] == ['PTS', 'REB']
    settle(['miss', 'void'])
    out = build(tmp_path)
    assert out['ladbrokes_records'][0]['state'] == 'void'
    assert out['ladbrokes_summary']['bets'] == 0


def test_alias_export_adapter_and_settlement(monkeypatch, tmp_path):
    from datetime import timedelta
    from services.multisport_exporter import nba_combos
    from services import nba_tracking
    from nba_engine.slips import adapters
    from nba_engine.slips.settlement import settle

    now = datetime.now(timezone.utc)
    day = now.date().isoformat()
    leg = {'player': 'Jabari Smith', 'roster_name': 'Jabari Smith Jr.',
           'player_id': '4432639', 'team': 'HOU', 'market': 'pts',
           'line': 10, 'price': 1.5, 'p_final': .8}
    sidecar = {'combos': [{'combo_id': '1', 'sportsbet_sgm_price': 2.1, 'legs': [leg]}]}
    row = nba_combos(sidecar, day, 'HOU_CHI', [])[0]
    row.update(day=day, game_tag='HOU_CHI')
    row['legs'][0]['team'] = 'HOU'  # tracking adds the team from the sidecar
    decision, _ = adapters.sgm(row)
    brief = {'_version': 'RESULTS_BRIEF_V1', 'date': (now.date() - timedelta(days=1)).isoformat(),
             'games': [{'away': {'team': 'HOU'}, 'home': {'team': 'CHI'}, 'status': 'Final',
                        'players': [{'name': 'Jabari Smith Jr.', 'team': 'HOU', 'minutes': '25', 'pts': 9}]}]}
    raw = json.dumps(brief).encode()
    evidence = {'results_bytes': raw, 'results_sha256': hashlib.sha256(raw).hexdigest(),
                'observed_at': now.isoformat()}
    assert settle(decision, evidence, now)['source']['state'] == 'lost'
    assert settle(decision, evidence, now)['source']['state'] == 'lost'  # replay
    assert settle(decision, evidence, now - timedelta(seconds=1))['source']['state'] == 'pending'
    assert settle(decision, {}, now)['source']['state'] == 'pending'
    decision['source']['legs'][0]['player_id'] = 'wrong'
    assert settle(decision, evidence, now)['source']['state'] == 'pending'

    monkeypatch.setattr(nba_tracking, '_daily_top', lambda picks: picks)
    pick = {**leg, 'ou_line': 9.5, 'side': 'over', 'edge': .1}
    featured = nba_tracking._featured_records(day, [(pick, 'HOU_CHI', tmp_path / 'report', {}, '')], {})
    assert featured[0]['legs'][0]['player_id'] == '4432639'
    assert adapters.featured(featured[0])[0]['source']['legs'][0]['roster_name'] == 'Jabari Smith Jr.'


def test_ladbrokes_activity_records_no_bet_and_rejects_late_capture(tmp_path):
    day = '2026-12-05'
    folder = tmp_path / f'{day} NBA Analysis'
    folder.mkdir()
    base = {'target_date': day, 'decision': 'NO_BET', 'no_bet_reason': 'quote_under_2', 'odds': 1.89, 'legs': [],
            'captured_at': '2026-12-04T10:04:00+00:00', 'event_start_time': '2026-12-05T11:10:00+00:00',
            'lb_coverage': {'matched': 199, 'total': 237}}
    (folder / 'Ladbrokes_SGM_PHI_ATL.json').write_text(json.dumps({**base, 'tag': 'PHI_ATL'}))
    # 開波後先報價嘅 NO_BET 一樣要被擋走
    (folder / 'Ladbrokes_SGM_LATE_GAME.json').write_text(
        json.dumps({**base, 'tag': 'LATE_GAME', 'captured_at': '2026-12-05T12:00:00+00:00'})
    )
    # 壞掉嘅 BET（legs: [null]）被結算拒收時，唔可以殘留喺 ladbrokes_activity（Sol 2026-12-04）
    (folder / 'Ladbrokes_SGM_BAD_BET.json').write_text(
        json.dumps({**base, 'tag': 'BAD_BET', 'decision': 'BET', 'no_bet_reason': None, 'odds': 2.2, 'legs': [None]})
    )
    out = build(tmp_path)
    assert out['ladbrokes_records'] == []
    assert out['ladbrokes_summary']['bets'] == 0
    assert len(out['ladbrokes_activity']) == 1
    assert 'ladbrokes_unavailable:2026-12-05:Ladbrokes_SGM_BAD_BET.json' in out['warnings']
    act = out['ladbrokes_activity'][0]
    assert act['day'] == day and act['game_tag'] == 'PHI_ATL' and act['event_name'] == 'PHI @ ATL'
    assert act['decision'] == 'NO_BET' and act['no_bet_reason'] == 'quote_under_2' and act['odds'] == 1.89


def test_ladbrokes_multi_root_bet_overrides_no_bet_and_merge_drops_bad_cached_bet(tmp_path):
    """Sol r2/r3（2026-12-04）：多目錄 BET 覆蓋 NO_BET；ladbrokes_scanned_days 統一清走失效或轉為 NO_BET 嘅舊快取。"""
    import services.nba_tracking as nt
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from generate_static import _merge_sports_feed

    day = '2026-12-05'
    root_a, root_b = tmp_path / 'a', tmp_path / 'b'
    (root_a / f'{day} NBA Analysis').mkdir(parents=True)
    (root_b / f'{day} NBA Analysis').mkdir(parents=True)
    legs = [{'player': 'P1', 'team': 'PHI', 'market': 'pts', 'line': 20, 'side': 'over', 'lb_price': 1.5, 'sb_price': 1.4}]
    no_bet = {'target_date': day, 'tag': TAG, 'decision': 'NO_BET', 'no_bet_reason': 'quote_under_2', 'odds': 1.9,
              'legs': [], 'captured_at': '2026-12-04T10:00:00+00:00', 'event_start_time': '2026-12-05T11:10:00+00:00'}
    bet = {**no_bet, 'decision': 'BET', 'no_bet_reason': None, 'odds': 2.2, 'legs': legs, 'sb_combo': {}}
    (root_a / f'{day} NBA Analysis' / f'Ladbrokes_SGM_{TAG}.json').write_text(json.dumps(no_bet))
    (root_b / f'{day} NBA Analysis' / f'Ladbrokes_SGM_{TAG}.json').write_text(json.dumps(bet))
    ledger = tmp_path / 'ledger'
    ledger.mkdir()
    out = nt.build_tracking([root_a, root_b], ledger, lambda *a, **kw: [])
    assert out['ladbrokes_scanned_days'] == [day]
    assert len(out['ladbrokes_records']) == 1 and out['ladbrokes_records'][0]['odds'] == 2.2
    assert len(out['ladbrokes_activity']) == 1 and out['ladbrokes_activity'][0]['decision'] == 'BET'

    # 就算當日全部檔案都被拒收（例如低於 2.0 嘅 BAD_BET），ladbrokes_scanned_days 仍要包含嗰日
    root_bad = tmp_path / 'bad'
    (root_bad / f'{day} NBA Analysis').mkdir(parents=True)
    (root_bad / f'{day} NBA Analysis' / 'Ladbrokes_SGM_UNDER2.json').write_text(
        json.dumps({**no_bet, 'tag': 'UNDER2', 'decision': 'BET', 'odds': 1.85, 'legs': legs})
    )
    out_bad = nt.build_tracking([root_bad], ledger, lambda *a, **kw: [])
    assert out_bad['ladbrokes_records'] == [] and out_bad['ladbrokes_activity'] == []
    assert out_bad['ladbrokes_scanned_days'] == [day]

    # Case 1: ladbrokes_scanned_days 清走當日舊 BET，保留未被重掃嘅前一日紀錄
    prev_id = 'nba:2026-12-04:WAS_MIA:ladbrokes_sgm'
    bad_id = f'nba:{day}:BAD_BET:ladbrokes_sgm'
    old1 = {
        'status': 'valid', 'records': [], 'featured_records': [],
        'ladbrokes_records': [{'id': prev_id, 'day': '2026-12-04', 'state': 'won'}, {'id': bad_id, 'day': day, 'state': 'pending'}],
        'ladbrokes_activity': [{'id': prev_id, 'day': '2026-12-04', 'decision': 'BET'}, {'id': bad_id, 'day': day, 'decision': 'BET'}],
    }
    fresh1 = {
        'status': 'valid', 'covered_dates': [day], 'records': [], 'featured_records': [],
        'ladbrokes_records': [], 'ladbrokes_activity': [], 'ladbrokes_scanned_days': [day],
    }
    m1 = _merge_sports_feed({'sports': {'nba': {'tracking': old1}}}, {'sports': {'nba': {'tracking': fresh1}}})['sports']['nba']['tracking']
    assert [r['id'] for r in m1['ladbrokes_records']] == [prev_id]
    assert [r['id'] for r in m1['ladbrokes_activity']] == [prev_id]

    # Case 2: 同一 ID 由 cached BET 轉做 fresh NO_BET，兩張表同時替換，唔會同一 ID 既係 BET 又係 NO_BET
    flip_id = f'nba:{day}:PHI_ATL:ladbrokes_sgm'
    old2 = {
        'status': 'valid', 'records': [], 'featured_records': [],
        'ladbrokes_records': [{'id': flip_id, 'day': day, 'state': 'pending'}],
        'ladbrokes_activity': [{'id': flip_id, 'day': day, 'decision': 'BET'}],
    }
    fresh2 = {
        'status': 'valid', 'covered_dates': [day], 'records': [], 'featured_records': [],
        'ladbrokes_records': [],
        'ladbrokes_activity': [{'id': flip_id, 'day': day, 'decision': 'NO_BET'}],
    }
    m2 = _merge_sports_feed({'sports': {'nba': {'tracking': old2}}}, {'sports': {'nba': {'tracking': fresh2}}})['sports']['nba']['tracking']
    assert m2['ladbrokes_records'] == []
    assert [(r['id'], r['decision']) for r in m2['ladbrokes_activity']] == [(flip_id, 'NO_BET')]

    # Case 3: 全日 no_prediction 核銷（Sol r4）都要記落 ladbrokes_scanned_days，令 merge 清走舊快取 BET
    root_np = tmp_path / 'np'
    (root_np / f'{day} NBA Analysis').mkdir(parents=True)
    (root_np / f'{day} NBA Analysis' / f'Ladbrokes_SGM_{TAG}.json').write_text(json.dumps(bet))
    ledger_np = tmp_path / 'ledger_np'
    (ledger_np / 'ledger').mkdir(parents=True)
    (ledger_np / 'ledger' / f'{day}.jsonl').write_text(
        json.dumps({'row_type': 'no_prediction', 'target_date': day, 'game_tag': None}) + '\n'
    )
    out_np = nt.build_tracking([root_np], ledger_np, lambda *a, **kw: [])
    assert out_np['ladbrokes_records'] == [] and out_np['ladbrokes_activity'] == []
    assert out_np['ladbrokes_scanned_days'] == [day]
    m3 = _merge_sports_feed({'sports': {'nba': {'tracking': old1}}}, {'sports': {'nba': {'tracking': out_np}}})['sports']['nba']['tracking']
    assert [r['id'] for r in m3['ladbrokes_records']] == [prev_id]
    assert [r['id'] for r in m3['ladbrokes_activity']] == [prev_id]


def test_min_sgm_price_matches_engine():
    """Dashboard 同引擎嘅 ≥2.0 門檻只准一個數（兩間莊家共用 nba_engine.books）。"""
    from backend.services import nba_tracking
    path = Path(__file__).resolve().parents[2] / '.agents/skills/nba/nba_engine/books.py'
    import re
    found = re.findall(r'^MIN_SGM_PRICE = ([0-9.]+)\s*$', path.read_text(), re.M)
    assert found == [repr(nba_tracking.MIN_SGM_PRICE)]


def test_bet_return_export_reads_frozen_card_and_verified_settlement(tmp_path, monkeypatch):
    from services import nba_tracking as nt
    from nba_daily_auto import nba_bonus_sgm as bonus
    publication(tmp_path)
    results(tmp_path, ('hit', 'miss'))
    pick = {'target_date': DAY, 'game_tag': TAG, 'platform': 'Sportsbet', 'leg_count': 2,
            'legs': [{'player': 'First Player', 'market': 'pts', 'line': 20},
                     {'player': 'Second Player', 'market': 'reb', 'line': 6}]}
    path = tmp_path / 'bet_return_sgm_records.jsonl'
    path.write_text(json.dumps({'rule': bonus.RULE, 'target_date': DAY, 'picks': [pick]}) + '\n')
    monkeypatch.setattr(bonus, 'records', lambda: bonus.records_from_test(path))
    monkeypatch.setattr(bonus, 'records_from_test', lambda p: [json.loads(p.read_text())], raising=False)
    result = build(tmp_path)
    assert result['bet_return_days'][0]['picks'][0]['state'] == 'one_miss'
    legs = result['bet_return_days'][0]['picks'][0]['legs']
    assert [l['state'] for l in legs] == ['won', 'lost']
    assert all(isinstance(l['actual'], (int, float)) for l in legs)
    assert result['records'] == [] or all(r.get('rule') != bonus.RULE for r in result['records'])


def test_bet_return_legs_get_why_only_from_matching_frozen_probability(tmp_path, monkeypatch):
    """Kelvin 2026-12-13：Bet Return 腿要有「點解揀」；只認 p_final 一樣嘅已發佈 sidecar 腿，對唔上就唔估。"""
    from services import nba_tracking as nt
    from nba_daily_auto import nba_bonus_sgm as bonus
    folder = publication(tmp_path)
    sidecar_path = folder / f'Game_{TAG}_Full_Analysis.md.market_legs.json'
    sidecar = json.loads(sidecar_path.read_text())
    sidecar['legs'] = [{'player': 'First Player', 'market': 'pts', 'line': 20.0, 'price': 1.3, 'p_market': .74,
                        'p_final': .8123, 'p_s': .85, 'explain': {'l10': [25, 22, 18]}},
                       {'player': 'Second Player', 'market': 'reb', 'line': 6.0, 'price': 1.4, 'p_market': .7,
                        'p_final': .7, 'p_s': .72}]
    sidecar['selection_diagnostics'] = {'rule': 'banker_c'}
    sidecar_path.write_text(json.dumps(sidecar))
    manifest = json.loads((folder / 'manifest.json').read_text())
    for f in manifest['files']:
        if f['name'].endswith('.market_legs.json'):
            data = sidecar_path.read_bytes()
            f['bytes'], f['sha256'] = len(data), hashlib.sha256(data).hexdigest()
    (folder / 'manifest.json').write_text(json.dumps(manifest))
    pick = {'target_date': DAY, 'game_tag': TAG, 'platform': 'Ladbrokes', 'leg_count': 2,
            'legs': [{'player': 'First Player', 'market': 'pts', 'line': 20.0, 'side': 'over',
                      'price_book': 'Ladbrokes', 'p_final': .8123},
                     {'player': 'Second Player', 'market': 'reb', 'line': 6.0, 'side': 'over',
                      'price_book': 'Ladbrokes', 'p_final': .65}]}
    path = tmp_path / 'bet_return_sgm_records.jsonl'
    path.write_text(json.dumps({'rule': bonus.RULE, 'target_date': DAY, 'picks': [pick]}) + '\n')
    monkeypatch.setattr(bonus, 'records', lambda: [json.loads(path.read_text())])
    legs = build(tmp_path)['bet_return_days'][0]['picks'][0]['legs']
    first, second = legs
    assert first['why']['p_s'] == .85 and first['why']['l10'] == [25, 22, 18]
    assert first['why']['rule'] is None                       # 唔顯示穩膽 SGM 嘅入選剔號
    assert 'price' not in first['why'] and 'p_market' not in first['why']   # Ladbrokes 卡唔顯示 Sportsbet 價
    assert second['why'] is None                              # p_final 對唔上 = 唔係同一份快照
    assert first['p_final'] == .8123 and first['state'] == 'pending'


def test_ladbrokes_corrupt_file_keeps_cached_day(tmp_path):
    from generate_static import _merge_sports_feed
    day = '2026-12-05'
    folder = tmp_path / f'{day} NBA Analysis'
    folder.mkdir()
    (folder / 'Ladbrokes_SGM_BAD.json').write_text('{broken')
    fresh = build_tracking([tmp_path], tmp_path, lambda *args, **kwargs: True)
    old_row = {'id': f'nba:{day}:BAD:ladbrokes_sgm', 'day': day, 'state': 'pending'}
    old = {'ladbrokes_records': [old_row], 'ladbrokes_activity': []}
    result = _merge_sports_feed({'sports': {'nba': {'tracking': old}}}, {'sports': {'nba': {'tracking': fresh}}})['sports']['nba']['tracking']
    assert day in fresh['ladbrokes_scanned_days']
    assert result['ladbrokes_records'] == [old_row]


def test_ladbrokes_mixed_success_replaces_only_read_id(tmp_path):
    from generate_static import _merge_sports_feed

    day = '2026-12-05'
    folder = tmp_path / f'{day} NBA Analysis'
    folder.mkdir()
    (folder / 'Ladbrokes_SGM_A.json').write_text(json.dumps({
        'target_date': day, 'tag': 'A', 'decision': 'NO_BET', 'odds': 1.9,
        'captured_at': '2026-12-04T10:00:00+00:00',
        'event_start_time': '2026-12-05T11:10:00+00:00',
    }))
    (folder / 'Ladbrokes_SGM_B.json').write_text('{broken')
    a, b = (f'nba:{day}:{tag}:ladbrokes_sgm' for tag in ('A', 'B'))
    old = {'ladbrokes_records': [{'id': i, 'day': day, 'state': 'pending'} for i in (a, b)],
           'ladbrokes_activity': [{'id': i, 'day': day, 'decision': 'BET'} for i in (a, b)]}
    fresh = build_tracking([tmp_path], tmp_path, lambda *args, **kwargs: True)
    result = _merge_sports_feed({'sports': {'nba': {'tracking': old}}},
                                {'sports': {'nba': {'tracking': fresh}}})['sports']['nba']['tracking']
    assert fresh['ladbrokes_read_ids'] == [a]
    assert [row['id'] for row in result['ladbrokes_records']] == [b]
    assert {row['id']: row['decision'] for row in result['ladbrokes_activity']} == {a: 'NO_BET', b: 'BET'}


def test_ladbrokes_missing_excluded_game_clears_cached_bet_and_activity(tmp_path):
    from generate_static import _merge_sports_feed

    day = '2026-12-05'
    folder = tmp_path / f'{day} NBA Analysis'
    folder.mkdir()
    (folder / 'Ladbrokes_SGM_A.json').write_text(json.dumps({
        'target_date': day, 'tag': 'A', 'decision': 'NO_BET', 'odds': 1.9,
        'captured_at': '2026-12-04T10:00:00+00:00',
        'event_start_time': '2026-12-05T11:10:00+00:00',
    }))
    ledger = tmp_path / 'ledger'
    ledger.mkdir()
    (ledger / f'{day}.jsonl').write_text(json.dumps(
        {'row_type': 'no_prediction', 'target_date': day, 'game_tag': 'B'}) + '\n')
    a, b = (f'nba:{day}:{tag}:ladbrokes_sgm' for tag in ('A', 'B'))
    old = {'ladbrokes_records': [{'id': i, 'day': day, 'state': 'pending'} for i in (a, b)],
           'ladbrokes_activity': [{'id': i, 'day': day, 'decision': 'BET'} for i in (a, b)]}
    fresh = build_tracking([tmp_path], tmp_path, lambda *args, **kwargs: True)
    result = _merge_sports_feed({'sports': {'nba': {'tracking': old}}},
                                {'sports': {'nba': {'tracking': fresh}}})['sports']['nba']['tracking']
    assert result['ladbrokes_records'] == []
    assert [(row['id'], row['decision']) for row in result['ladbrokes_activity']] == [(a, 'NO_BET')]


def test_featured_buffer_uses_same_direction_and_unknowns(tmp_path):
    from services import nba_tracking as nt
    report = tmp_path / 'report.md'
    leg = {'player': 'P', 'market': 'ast', 'line': 5,
           'probability_model_id': 'nba_engine:ms2m3:v1', 'minutes_ratio_m3': 0.8,
           'explain': {'expect': {'mu': 5}}}
    Path(str(report) + '.market_legs.json').write_text(json.dumps({'legs': [leg]}))
    pick = {'player': 'P', 'market': 'ast', 'ou_line': 4.5, 'side': 'under'}
    assert nt._featured_buffer(report, pick) == 0.5
    assert nt._featured_buffer(report, {**pick, 'side': 'over'}) == -0.5
    assert nt._featured_buffer(report, {**pick, 'player': 'missing'}) is None
    assert nt._featured_buffer(tmp_path / 'missing', pick) is None


def test_operational_view_same_records_and_no_extra_work(tmp_path, monkeypatch):
    from services import nba_tracking as nt
    from nba_daily_auto import nba_combo_roi
    publication(tmp_path)
    results(tmp_path)
    full = build(tmp_path)
    def forbidden(*args, **kwargs):
        raise AssertionError('unrelated dashboard calculation')
    for name in ('_bet_return_days', '_featured_v2', '_recal_forward', '_featured_forward_counts'):
        monkeypatch.setattr(nt, name, forbidden)
    cards = nt.build_tracking([tmp_path], tmp_path, lambda *a, **k: (True, []), cards_only=True)
    assert cards['target_date'] is None and cards['cards_only'] is True
    nba_combo_roi.require_board_coverage(cards, DAY)
    for key in ('records', 'featured_records', 'covered_dates', 'warnings', 'ladbrokes_records',
                'ladbrokes_scanned_days', 'ladbrokes_activity', 'status', 'featured_clv'):
        assert full[key] == cards[key]
    assert full['records'][0]['state'] == 'won'


def test_day_scoped_tracking_ignores_other_dates_and_cannot_replace_roi(tmp_path, monkeypatch):
    from services import nba_tracking as nt
    from nba_daily_auto import nba_combo_roi
    publication(tmp_path)
    results(tmp_path, ('miss', 'hit'))
    other = '2026-11-25'
    publication(tmp_path, day=other)
    (tmp_path / 'ledger' / (other + '.jsonl')).write_text('corrupt')
    actual = nt.verified_published_reports
    verified_days = []
    def verify(folder, day, *args, **kwargs):
        verified_days.append(day)
        return actual(folder, day, *args, **kwargs)
    monkeypatch.setattr(nt, 'verified_published_reports', verify)
    def scoped(day):
        return nt.build_tracking([tmp_path], tmp_path, lambda *a, **k: (True, []),
                                 cards_only=True, target_date=day)
    card = scoped(DAY)
    assert verified_days == [DAY]
    assert card['target_date'] == DAY and card['covered_dates'] == [DAY]
    assert card['warnings'] == [] and card['records'][0]['state'] == 'lost'
    with pytest.raises(ValueError, match='coverage'):
        nba_combo_roi.require_board_coverage(card, DAY)
    assert 'settlement_unavailable:' + other in scoped(other)['warnings']
    assert scoped('2030-01-01')['status'] == 'unavailable'
    for invalid in ('2026-1-1', '2026-02-30', 1, True):
        with pytest.raises(ValueError):
            scoped(invalid)
    with pytest.raises(ValueError):
        nt.build_tracking([tmp_path], tmp_path, lambda *a, **k: (True, []), target_date=DAY)


def test_bet_return_pick_compares_ou_and_milestone_and_ignores_results():
    from services import nba_tracking as nt
    row = lambda day, tag, ev, state='pending', price=5.: {'day': day, 'game_tag': tag, 'ticket_id': tag + 't', 'ev_return': ev, 'state': state, 'price': price}
    leg = {'player': 'A', 'team': 'BOS', 'market': 'pts', 'line': 15., 'price': 1.25, 'p_final': .78, 'state': 'won', 'actual': 20}
    def ms(day, ev, state='pending', **kw):
        return {'target_date': day, 'picks': [{'rule': 'bet_return_sgm_v1', 'platform': 'Sportsbet', 'leg_count': 3, 'game_tag': 'M_S', 'odds': 2.1, 'p_win': .47,
                                               'p_one_miss': .4, 'ev_bonus': ev, 'state': state, 'legs': [leg] * 3, **kw}]}
    rows = [row('2026-12-22', 'O_L', .9), row('2026-12-23', 'B_A', .2, 'won'), row('2026-12-23', 'C_D', .4, 'lost'),
            row('2026-12-24', 'E_F', .1), row('2026-12-24', 'A_F', .9, price=1.9), row('2026-12-26', 'P_R', .3)]
    days = [ms('2026-12-23', .3, 'won'), ms('2026-12-24', .3, 'one_miss'), ms('2026-12-27', .3, 'void_refund'),
            ms('2026-12-28', .9, platform='Ladbrokes'), ms('2026-12-29', .9, leg_count=4), ms('2026-12-30', .9, odds=None), ms('2026-12-31', .9, rule='other'),
            ms('2026-12-20', .9, legs=[{**leg, 'price': 0}] * 3)]
    out = nt._bet_return_picks(rows, days)
    assert [(p['day'], p['source'], p['game_tag'], p['provisional'], p['state']) for p in out] == [
        ('2026-12-23', 'ou', 'C_D', False, 'lost'), ('2026-12-24', 'milestone', 'M_S', False, 'one_miss'),
        ('2026-12-26', 'ou', 'P_R', True, 'pending'), ('2026-12-27', 'milestone', 'M_S', False, 'void')]
    assert [p['compared'] for p in out] == [['milestone', 'ou'], ['milestone', 'ou'], ['ou'], ['milestone']]
    assert out[1]['profit'] == -1 and out[3]['profit'] == 0 and abs(out[1]['ev'] - (.47 * 2.1 - 1)) < 1e-9
    assert out[1]['legs'][0]['milestone'] == 15. and out[1]['leg_outcomes'][0] == {'outcome': 'won', 'actual': 20}
    assert [r['game_tag'] for r in nt._mark_bet_return_pick(rows, out) if r['bet_return_pick']] == ['C_D', 'P_R']
    assert nt._bet_return_picks([], []) == []
    for bad in (0, None):   # 缺單腿價只係顯示唔到 edge，唔可以令成個 tracking 爛或者漏揀
        got = nt._bet_return_picks([], [ms('2026-12-23', .3, legs=[{**leg, 'price': bad}] * 3)])
        assert got[0]['legs'][0]['price'] is None and got[0]['legs'][0]['edge'] is None
    assert nt._bet_return_picks([{**row('2026-12-23', 'A_B', .2, 'one_miss'), 'profit': -.3}], [])[0]['profit'] == -1


def test_feed_merge_recomputes_bet_return_pick_from_merged_candidates():
    import generate_static as g
    leg = {'player': 'A', 'market': 'pts', 'line': 15., 'price': 1.25, 'p_final': .78}
    day = {'target_date': '2026-12-23', 'picks': [{'rule': 'bet_return_sgm_v1', 'platform': 'Sportsbet', 'leg_count': 3, 'game_tag': 'M_S',
                                                    'odds': 2.5, 'p_win': .5, 'p_one_miss': .36, 'ev_bonus': .502, 'state': 'pending', 'legs': [leg] * 3}]}
    ou = lambda d: {'day': d, 'game_tag': 'O_U', 'ticket_id': 'o' + d, 'ev_return': .2, 'price': 5., 'state': 'pending'}
    feed = lambda **k: {'sports': {'nba': {'tracking': {'status': 'valid', 'records': [], 'featured_records': [], **k}}}}
    out = g._merge_sports_feed(feed(bet_return_days=[day], ou_sgm_over_records=[ou('2026-12-24')], ou_sgm_buffer_records=[{**ou('2026-12-24'), 'ev_return': .9}]),
                               feed(bet_return_days=[], ou_sgm_over_records=[ou('2026-12-23')], ou_sgm_buffer_records=[{**ou('2026-12-23'), 'ev_return': .9}], bet_return_picks=[]))['sports']['nba']['tracking']
    assert [(p['day'], p['source']) for p in out['bet_return_picks']] == [('2026-12-23', 'milestone'), ('2026-12-24', 'ou')]
    assert [(r['day'], r['bet_return_pick']) for r in out['ou_sgm_over_records']] == [('2026-12-23', False), ('2026-12-24', True)]
    # 混合版（有「細」）照保留兩日，但唔參選
    assert [(r['day'], 'bet_return_pick' in r) for r in out['ou_sgm_buffer_records']] == [('2026-12-23', False), ('2026-12-24', False)]


def test_ladbrokes_cross_quote_joins_only_quoted_same_ticket(tmp_path):
    from services import nba_tracking
    folder = tmp_path / 'forward'
    folder.mkdir()
    rows = [{'row_type': 'cross_quote', 'day': '2026-12-24', 'ticket_id': 'a', 'status': 'quoted', 'ladbrokes_price': 6.1},
            {'row_type': 'cross_quote', 'day': '2026-12-24', 'ticket_id': 'b', 'status': 'unmatched', 'ladbrokes_price': None}]
    (folder / 'ou_sgm_buffer_ladbrokes_v1.jsonl').write_text('\n'.join(json.dumps(r) for r in rows))
    records = [{'day': '2026-12-24', 'ticket_id': 'a'}, {'day': '2026-12-24', 'ticket_id': 'b'}, {'day': '2026-12-25', 'ticket_id': 'a'}]
    assert [r['ladbrokes_price'] for r in nba_tracking._with_ladbrokes_price(records, [tmp_path])] == [6.1, None, None]
    assert nba_tracking._with_ladbrokes_price(records, []) == records


def _single_book(tmp_path, **changes):
    book = {'tag': 'AAA_BBB', 'target_date': '2026-12-24', 'captured_at': '2026-12-23T10:05:00+00:00',
            'two_way': {'points': {'Luka Doncic': {'line': 24.5, 'over': {'price': 1.8}, 'under': {'price': 2.05}}}}, **changes}
    (tmp_path / 'Ladbrokes_Odds_AAA_BBB.json').write_text(json.dumps(book))


def _single_row(**leg):
    return {'day': '2026-12-24', 'game_tag': 'AAA_BBB', 'start_time_utc': '2026-12-24T11:00:00+11:00', 'odds': 1.9, 'profit': None,
            'legs': [{'player': 'Luka Doncic', 'market': 'pts', 'side': 'under', 'ou_line': 24.5, **leg}]}


def test_featured_single_shows_same_line_same_side_ladbrokes_price(tmp_path):
    from services import nba_tracking
    _single_book(tmp_path)
    row = nba_tracking._with_ladbrokes_single([_single_row()], [tmp_path])[0]
    assert (row['ladbrokes_price'], row['odds'], row['profit']) == (2.05, 1.9, None)
    assert row['ladbrokes_captured_at'].startswith('2026-12-23T10:05')


@pytest.mark.parametrize('book, leg', [
    ({}, {'ou_line': 25.5}), ({}, {'player': 'Someone Else'}), ({}, {'market': 'reb'}),
    ({'captured_at': '2026-12-24T00:00:00+00:00'}, {}), ({'target_date': '2026-12-23'}, {}), ({'tag': 'AAA_CCC'}, {}),
    ({'captured_at': '2026-12-22T01:00:00+00:00'}, {}), ({'captured_at': None}, {}), ({'two_way': None}, {}),
    ({'two_way': {'points': {'Luka Doncic': {'line': 24.5, 'under': {'price': True}}}}}, {}),
    ({'two_way': {'points': {'Luka Doncic': {'line': 24.5, 'under': {'price': 10 ** 400}}}}}, {}),
    ({'two_way': {'points': {'Luka Doncic': {'line': 24.5, 'under': {'price': 2.0}}, 'Luka Dončić': {'line': 24.5, 'under': {'price': 1.7}}}}}, {}),
])
def test_featured_single_never_guesses_a_ladbrokes_price(tmp_path, book, leg):
    from services import nba_tracking
    _single_book(tmp_path, **book)
    row = _single_row(**leg)
    assert nba_tracking._with_ladbrokes_single([row], [tmp_path, tmp_path / 'missing']) == [row]


def _real_quote(kind='model_obs', **extra):
    """真帳本嘅行有巢狀 dict，而且 sort_keys 令 row_type 排得好後。"""
    return json.dumps({'row_type': kind, 'target_date': DAY, 'game_tag': TAG, 'player': 'X', 'market': 'pts',
                       'prop_training': {'n': 5}, 'zone': {'a': {'b': 1}}, **extra}, sort_keys=True) + '\n'


def _count_parsed(monkeypatch):
    import services.nba_tracking as module
    parsed, real = [], json.loads

    def loads(text, *args, **kwargs):
        parsed.append(text)
        return real(text, *args, **kwargs)
    monkeypatch.setattr(module.json, 'loads', loads)
    return parsed


def _state(result):
    return result['records'][0]['state'], result['records'][0]['profit'], result['warnings']


def test_unchanged_ledger_is_not_parsed_twice_and_gives_the_same_answer(tmp_path, monkeypatch):
    publication(tmp_path); results(tmp_path)
    ledger = tmp_path / 'ledger' / f'{DAY}.jsonl'
    quote = _real_quote()
    ledger.write_text(quote * 50 + ledger.read_text())
    parsed = _count_parsed(monkeypatch)
    first = build(tmp_path)
    assert parsed.count(quote) == 50 and _state(first) == ('won', 1.5, [])
    parsed.clear()
    second = build(tmp_path)
    assert quote not in parsed and not any('"model_obs"' in text for text in parsed)
    first.pop('generated_at'); second.pop('generated_at')
    assert second == first
    # 加咗新賽果就要由頭解讀，唔可以攞舊快取
    results(tmp_path, ('hit', 'miss'))
    assert _state(build(tmp_path))[:2] == ('lost', -1)


@pytest.mark.parametrize('broken', [
    _real_quote()[:_real_quote().index('}') + 1] + '\n',                       # 停喺內層 }
    '{"actual": 25, "game_tag": "BOS_NYK", ' + _real_quote(),                 # 半截賽果行黏住新行
    '{"game_tag": null, "marked_at": "x", ' + _real_quote(),                  # 半截「冇預測」黏住新行
    '{corrupt}\n', '{"a": 1,}\n', '{"a": 1}{"b": 2}\n', '{"a": 1}\x0c\n', '[]\n', '\n',
    _real_quote().rstrip()[:-5],
])
def test_every_broken_row_still_warns_even_after_a_good_cached_read(tmp_path, broken):
    publication(tmp_path); results(tmp_path)
    ledger = tmp_path / 'ledger' / f'{DAY}.jsonl'
    good = _real_quote() * 3 + ledger.read_text()
    ledger.write_text(good)
    assert _state(build(tmp_path)) == ('won', 1.5, [])
    ledger.write_text(good + broken)
    for _ in range(2):    # 壞帳唔准入快取：第二次一樣要警告
        assert _state(build(tmp_path)) == ('pending', None, [f'settlement_unavailable:{DAY}'])
    ledger.write_text(good)
    assert _state(build(tmp_path)) == ('won', 1.5, [])


def test_same_size_same_mtime_corruption_is_not_hidden_by_the_cache(tmp_path):
    import os
    publication(tmp_path); results(tmp_path)
    ledger = tmp_path / 'ledger' / f'{DAY}.jsonl'
    ledger.write_text(_real_quote() + ledger.read_text())
    build(tmp_path)
    before = ledger.stat()
    text = ledger.read_text()
    ledger.write_text(text.replace('{', '[', 1))
    os.utime(ledger, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert ledger.stat().st_size == before.st_size
    assert f'settlement_unavailable:{DAY}' in build(tmp_path)['warnings']


@pytest.mark.parametrize('damage', ['', '{"rows"', '[]', '{"ledger_sha256": "x"}', 'edited'])
def test_a_damaged_cache_is_ignored_not_trusted(tmp_path, damage):
    publication(tmp_path); results(tmp_path)
    build(tmp_path)
    cache = tmp_path / 'reports' / 'nba-ledger-rows' / f'{DAY}.json'
    assert cache.is_file() and not list(cache.parent.glob('.*'))
    cache.write_text(cache.read_text().replace('"hit"', '"miss"') if damage == 'edited' else damage)
    assert _state(build(tmp_path)) == ('won', 1.5, [])


def test_an_unwritable_cache_does_not_block_or_warn(tmp_path):
    publication(tmp_path); results(tmp_path)
    (tmp_path / 'cachefile').write_text('not a folder')
    for _ in range(2):
        result = build_tracking([tmp_path], tmp_path, lambda *a, **kw: (True, []), cache_dir=tmp_path / 'cachefile')
        assert _state(result) == ('won', 1.5, [])


def test_a_ledger_growing_during_the_read_is_not_cached(tmp_path, monkeypatch):
    import services.nba_tracking as module
    publication(tmp_path); results(tmp_path)
    ledger = tmp_path / 'ledger' / f'{DAY}.jsonl'
    real, calls = module._sha256, []

    def growing(path):
        digest = real(path)
        calls.append(path)
        if len(calls) == 1:
            ledger.write_text(ledger.read_text() + _real_quote())
        return digest
    monkeypatch.setattr(module, '_sha256', growing)
    assert _state(build(tmp_path)) == ('won', 1.5, [])
    assert not (tmp_path / 'reports' / 'nba-ledger-rows' / f'{DAY}.json').exists()


def test_a_cached_settlement_is_still_verified_every_time(tmp_path, monkeypatch):
    """賽果證據檔之後先壞咗，快取唔可以令佢繼續過關。"""
    import services.nba_tracking as module
    publication(tmp_path); results(tmp_path)
    assert _state(build(tmp_path))[0] == 'won'
    monkeypatch.setattr(module, '_verified_settlement', lambda row: False)
    assert _state(build(tmp_path))[0] == 'pending'



def test_missing_settlement_warns_without_new_board_rejection(tmp_path):
    from nba_daily_auto import nba_combo_roi
    publication(tmp_path)
    tracking = build(tmp_path)
    assert f'settlement_file_missing:{DAY}' in tracking['warnings']
    nba_combo_roi.require_board_coverage(tracking, DAY)
    results(tmp_path)
    assert f'settlement_file_missing:{DAY}' not in build(tmp_path)['warnings']


def test_unreadable_manifest_warns_and_blocks_board(tmp_path, monkeypatch):
    from nba_daily_auto import nba_combo_roi
    folder = publication(tmp_path)
    results(tmp_path)
    original = Path.read_text
    def read(path, *args, **kwargs):
        if path == folder / 'manifest.json':
            raise OSError('temporary failure')
        return original(path, *args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(Path, 'read_text', read)
        tracking = build(tmp_path)
        assert any(w.startswith(f'publication_read_warning:{DAY}:') for w in tracking['warnings'])
        with pytest.raises(ValueError, match='preserve ROI board'):
            nba_combo_roi.require_board_coverage(tracking, DAY)
    assert not any(w.startswith('publication_read_warning:') for w in build(tmp_path)['warnings'])


def test_unreadable_availability_warns_without_new_board_rejection(tmp_path, monkeypatch):
    from nba_daily_auto import nba_combo_roi
    _featured(tmp_path)
    _box(tmp_path, 22)
    path = tmp_path / f'{FDAY} NBA Analysis' / 'Featured_Availability.json'
    path.write_text(json.dumps({TAG: {'pick': ['First Player', 'pts', 24.5, 'under'], 'withdrawn_at': '2026-11-07T12:00:00Z'}}))
    original = Path.read_text
    def read(file, *args, **kwargs):
        if file == path:
            raise OSError('temporary failure')
        return original(file, *args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(Path, 'read_text', read)
        tracking = build(tmp_path)
        assert f'publication_read_warning:{FDAY}:availability' in tracking['warnings']
        nba_combo_roi.require_board_coverage(tracking, FDAY)
    tracking = build(tmp_path)
    assert tracking['featured_records'][0]['state'] == 'void'
    assert not any(w.startswith('publication_read_warning:') for w in tracking['warnings'])


@pytest.mark.parametrize('answer, expected', [
    ((None, ['validator_error:OSError']), True),
    ((False, ['unreadable: OSError']), True),
    ((False, ['invalid content']), False),
    ((True, []), False),
])
def test_firewall_read_failure_warns_and_blocks_board(tmp_path, answer, expected):
    from nba_daily_auto import nba_combo_roi
    publication(tmp_path)
    results(tmp_path)
    tracking = build_tracking([tmp_path], tmp_path, lambda *a, **kw: answer)
    assert any(w.startswith('publication_read_warning:') for w in tracking['warnings']) == expected
    if expected:
        with pytest.raises(ValueError, match='preserve ROI board'):
            nba_combo_roi.require_board_coverage(tracking, DAY)
    else:
        nba_combo_roi.require_board_coverage(tracking, DAY)


def test_unreadable_availability_preserves_void_and_blocks_settlement(tmp_path, monkeypatch):
    from generate_static import _merge_sports_feed
    _featured(tmp_path); _box(tmp_path, 22)
    path = tmp_path / f'{FDAY} NBA Analysis' / 'Featured_Availability.json'
    path.write_text(json.dumps({TAG: {'pick': ['First Player', 'pts', 24.5, 'under'], 'withdrawn_at': '2026-11-07T12:00:00Z'}}))
    old = build(tmp_path)
    assert old['featured_records'][0]['state'] == 'void'
    original = Path.read_text
    def read(file, *args, **kwargs):
        if file == path: raise OSError('unavailable')
        return original(file, *args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(Path, 'read_text', read)
        # 預設（forward 評估器／營運入口）同基準一樣；保護只喺 dashboard 出口打開
        assert build(tmp_path)['featured_records'][0]['state'] == 'won'
        fresh = guarded(tmp_path)
        assert fresh['featured_records'][0]['state'] == 'pending'
        assert fresh['featured_records'][0]['profit'] is None
        merged = _merge_sports_feed({'sports': {'nba': {'tracking': old}}}, {'sports': {'nba': {'tracking': fresh}}})['sports']['nba']['tracking']
        # D32：merge 唔再保留舊口徑「收盤作廢」，否則舊紀錄永遠更正唔到
        assert merged['featured_records'][0]['state'] == 'pending'
        assert 'void_reason' not in merged['featured_records'][0]
    assert build(tmp_path)['featured_records'][0]['state'] == 'void'


def test_unreadable_availability_preserves_settled_identity(tmp_path, monkeypatch):
    from generate_static import _merge_sports_feed
    _featured(tmp_path); _box(tmp_path, 22)
    path = tmp_path / f'{FDAY} NBA Analysis' / 'Featured_Availability.json'
    path.write_text('{}')
    old = build(tmp_path)
    assert old['featured_records'][0]['state'] == 'won'
    original = Path.read_text
    calls = []
    def read(file, *args, **kwargs):
        if file == path:
            calls.append(file)
            raise OSError('unavailable')
        return original(file, *args, **kwargs)
    monkeypatch.setattr(Path, 'read_text', read)
    fresh = guarded(tmp_path)
    assert len(calls) == 1
    assert fresh['featured_records'][0]['state'] == 'pending'
    merged = _merge_sports_feed({'sports': {'nba': {'tracking': old}}}, {'sports': {'nba': {'tracking': fresh}}})['sports']['nba']['tracking']
    assert merged['featured_records'][0]['state'] == 'won'
    assert merged['featured_records'][0]['profit'] == old['featured_records'][0]['profit']
    again = _merge_sports_feed({'sports': {'nba': {'tracking': merged}}}, {'sports': {'nba': {'tracking': fresh}}})['sports']['nba']['tracking']
    assert again['featured_records'][0]['state'] == 'won'
    fresh['featured_records'][0]['legs'][0]['ou_line'] += 1
    conflict = _merge_sports_feed({'sports': {'nba': {'tracking': old}}}, {'sports': {'nba': {'tracking': fresh}}})['sports']['nba']['tracking']
    assert conflict['featured_records'][0]['state'] == 'pending'


def test_availability_failure_does_not_change_operational_settlement(tmp_path, monkeypatch):
    from services.nba_tracking import _featured_records
    folder = _featured(tmp_path)
    _box(tmp_path, 22)
    path = tmp_path / f'{FDAY} NBA Analysis' / 'Featured_Availability.json'
    path.write_text('{}')
    original = Path.read_text
    def read(file, *args, **kwargs):
        if file == path:
            raise OSError('unavailable')
        return original(file, *args, **kwargs)
    monkeypatch.setattr(Path, 'read_text', read)
    operational = build_tracking([tmp_path], tmp_path, lambda *a, **kw: (True, []), cards_only=True)
    assert operational['featured_records'][0]['state'] == 'won'
    assert operational['featured_records'][0]['profit'] == 0.9
    rows = _featured_records(FDAY, [(PICK, TAG, folder / f'Game_{TAG}_Full_Analysis.md', {}, '')],
                             {(TAG, 'First Player', 'pts'): {'actual': 22}}, [path.parent])
    assert rows[0]['state'] == 'won'


BTAG = 'LAL_GSW'
BPICK = {**PICK, 'rule': 'nba-featured-ou-backfill-v1', 'player': 'Third Player', 'team': 'LAL'}


def _main_and_backfill(root, monkeypatch):
    """同日一場正選（BOS_NYK）加一場補位（LAL_GSW）；兩注都係 Under 24.5 實際 22（贏）。"""
    _featured(root)
    with monkeypatch.context() as patch:
        patch.setitem(globals(), 'TAG', BTAG)
        folder = _featured(root, pick=None, name='bf')
        _patch_sidecar(folder, featured_v1_shadow=[BPICK], featured_backfill=[BPICK])
    rows = [{'row_type': 'settlement', 'target_date': FDAY, 'game_tag': tag, 'player': player, 'market': 'pts', 'line': 25,
             'outcome': 'hit', 'actual': 22, 'results_sha256': 'a' * 64, 'settled_at': '2026-11-08T03:00:00+00:00'}
            for tag, player in ((TAG, 'First Player'), (BTAG, 'Third Player'))]
    (root / 'ledger').mkdir(exist_ok=True)
    (root / 'ledger' / f'{FDAY}.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
    path = root / f'{FDAY} NBA Analysis' / 'Featured_Availability.json'
    path.write_text(json.dumps({BTAG: {'pick': ['Third Player', 'pts', 24.5, 'under'], 'withdrawn_at': '2026-11-07T12:00:00Z'}}))
    return path


def _kinds(tracking):
    return {r['tracking_kind']: r for r in tracking['featured_records']}


def test_main_and_backfill_each_read_availability_once(tmp_path, monkeypatch):
    path = _main_and_backfill(tmp_path, monkeypatch)
    normal = _kinds(build(tmp_path))
    assert normal['featured']['state'] == 'won'
    assert (normal['featured_backfill']['state'], normal['featured_backfill']['void_reason']) == ('void', 'market_withdrawn')
    original, calls = Path.read_text, []
    def read(file, *args, **kwargs):
        if file == path:
            calls.append(file)
            if len(calls) == 1:  # 第一次讀失敗、隨即恢復
                raise OSError('temporary failure')
        return original(file, *args, **kwargs)
    monkeypatch.setattr(Path, 'read_text', read)
    rows = _kinds(guarded(tmp_path))
    assert len(calls) == 2
    assert rows['featured']['state'] == 'pending' and rows['featured']['availability_unverified']
    assert (rows['featured_backfill']['state'], rows['featured_backfill']['void_reason']) == ('void', 'market_withdrawn')


def test_backfill_forward_status_keeps_baseline_count_when_availability_unreadable(tmp_path, monkeypatch):
    import importlib.util
    import services.nba_tracking as nt
    repo = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location('nba_featured_backfill_evaluate_test',
                                                  repo / 'docs/experiments/patches/nba_featured_backfill/evaluate.py')
    evaluator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(evaluator)
    monkeypatch.setattr(evaluator, 'START', FDAY)
    path = _main_and_backfill(tmp_path, monkeypatch)
    path.write_text('{}')  # 補位注冇撤回 → 正常應該贏、計入已結
    monkeypatch.setenv('WONGCHOI_NBA_MARKET_LEDGER_ROOT', str(tmp_path))
    monkeypatch.setattr(nt, '_firewall', lambda: (lambda *a, **kw: (True, [])))
    real = nt.export_tracking
    monkeypatch.setattr(nt, 'export_tracking', lambda _repo, *a, **kw: real(tmp_path, *a, **kw))
    normal = evaluator.status()['FEATURED_BACKFILL']['bets']
    assert normal == 1
    original = Path.read_text
    def read(file, *args, **kwargs):
        if file == path:
            raise OSError('unavailable')
        return original(file, *args, **kwargs)
    monkeypatch.setattr(Path, 'read_text', read)
    # 正式 forward 評估器用預設 export_tracking：收盤檔 OSError 時已結注數同基準一樣，唔會倒退
    assert evaluator.status()['FEATURED_BACKFILL']['bets'] == normal
    # dashboard 出口先會標「未能核對」
    assert _kinds(guarded(tmp_path))['featured_backfill']['state'] == 'pending'


def test_dashboard_exporter_enables_the_availability_guard():
    source = (Path(__file__).resolve().parents[1] / 'backend' / 'services' / 'multisport_exporter.py').read_text(encoding='utf-8')
    assert ('export_tracking(repo_root, guard_unavailable=True, official_featured=True,\n'
            '                                                        settle_withdrawn=True)') in source


def test_official_featured_and_frozen_legacy_use_separate_picks_and_withdrawals(tmp_path):
    from nba_engine.featured import NEW_BASE_LABEL, NEW_BASE_TOOLTIP
    from nba_featured_shadow_record import availability_file

    day = '2026-12-29'
    snap = publication(tmp_path, day=day, created='2026-10-24T09:00:00+00:00')
    path = snap / f'Game_{TAG}_Full_Analysis.md.market_legs.json'
    payload = json.loads(path.read_text())
    old = {'player': 'First Player', 'market': 'pts', 'side': 'under', 'ou_line': 20.5,
           'milestone_line': 21, 'p_model': .62, 'p_fair': .50, 'edge': .12, 'price': 1.9}
    live = {**old, 'player': 'Second Player', 'market': 'reb', 'ou_line': 5.5, 'milestone_line': 6,
            'p_model': .69, 'edge': .19, 'ev': .311, 'official_source': 'new_base'}
    payload.update(featured=[old], featured_v1_shadow=[old],
                   featured_official={'featured': [live], 'featured_v1_shadow': [live],
                                      'label': NEW_BASE_LABEL, 'tooltip': NEW_BASE_TOOLTIP})
    path.write_text(json.dumps(payload))
    manifest_path = snap / 'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    entry = next(f for f in manifest['files'] if f['name'] == path.name)
    entry.update(bytes=path.stat().st_size, sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    manifest_path.write_text(json.dumps(manifest))

    folder = snap.parents[1]
    (folder / availability_file('v3_card')).write_text(json.dumps({
        TAG: {'pick': ['First Player', 'pts', 20.5, 'under'], 'withdrawn_at': '2026-10-24T10:00:00+00:00'}}))

    frozen = build_tracking([tmp_path], tmp_path, lambda *a, **kw: (True, []), cards_only=True)
    official = build_tracking([tmp_path], tmp_path, lambda *a, **kw: (True, []),
                              cards_only=True, official_featured=True)
    legacy_record, = frozen['featured_records']
    official_record, = official['featured_records']
    assert legacy_record['legs'][0]['player'] == 'First Player' and legacy_record['state'] == 'void'
    assert official_record['legs'][0]['player'] == 'Second Player' and official_record['state'] == 'pending'
    assert official_record['official_source'] == 'new_base' and official_record['ev'] == .311
    assert official['featured_trial']['tooltip'] == NEW_BASE_TOOLTIP and 'featured_trial' not in frozen
    assert '市場＋新模型' in official['model_label'] and '市場＋S2' not in frozen['model_label']
    assert official['records'] == frozen['records']
    publication(tmp_path, day='2026-12-30')
    later = build_tracking([tmp_path], tmp_path, lambda *a, **kw: (True, []), cards_only=True, official_featured=True)
    assert later['model_label'] == frozen['model_label']


def test_estimates_only_enrich_the_same_sealed_sgm_and_featured_slips(tmp_path):
    day = '2026-12-29'
    prod = publication(tmp_path, day=day)
    refresh = publication(tmp_path, day=day, name='morning', role='final_refresh',
                          created='2026-10-24T10:00:00+00:00')
    estimates = dict(pts=21., reb=8., ast=5., fg3m=1.75)
    block = {'123': dict(player='First Player', team='BOS', model_id='fixture', **estimates)}
    row = dict(player='First Player', team='BOS', market='pts', line=20., p_final=.8,
               official_source='new_base', p_new_base=.64, p_official=.7)
    pick = dict(player=row['player'], team='BOS', market='pts', side='under', ou_line=19.5,
                milestone_line=20., p_model=.3, p_fair=.25, edge=.05, price=3.5, official_source='new_base')
    for snapshot in (prod, refresh):
        _patch_sidecar(snapshot, legs=[row], featured_official={'featured': [pick], 'label': 'fixture', 'tooltip': 'fixture'})
    _patch_sidecar(refresh, new_base_estimates={'123': dict(block['123'], pts=99.)})

    def cards():
        data = build_tracking([tmp_path], tmp_path, lambda *a, **kw: (True, []),
                              target_date=day, cards_only=True, official_featured=True)
        return [data[name][0] for name in ('records', 'featured_records')]

    old = cards()
    assert all('new_base_estimates' not in record['legs'][0]['why'] for record in old)
    _patch_sidecar(prod, new_base_estimates=block)
    current = cards()
    assert cards() == current
    for record in current:
        assert record['snapshot_id'] == prod.name
        assert record['legs'][0]['why'].pop('new_base_estimates') == estimates
    assert current == old


@pytest.mark.parametrize('bad', ['team', 'player_id', 'partial', 'duplicate', 'nonfinite', 'excluded'])
def test_estimates_reject_contradictory_or_incomplete_identity_and_values(bad):
    from services.nba_tracking import _why
    row = dict(player='First Player', team='BOS', player_id='1', official_source='new_base')
    record = dict(player='First Player', team='BOS', model_id='fixture', pts=21., reb=8., ast=5., fg3m=0.)
    block = {'1': record}
    assert _why(row, {'new_base_estimates': block})['new_base_estimates']['fg3m'] == 0.
    if bad == 'team':
        row['team'] = 'NYK'
    elif bad == 'player_id':
        row['player_id'] = '2'
    elif bad == 'duplicate':
        del row['player_id']
        block['2'] = record
    elif bad == 'excluded':
        row.update(official_source='excluded', official_reason='below_15_minutes')
    elif bad == 'partial':
        del record['reb']
    else:
        record['pts'] = float('nan')
    assert 'new_base_estimates' not in _why(row, {'new_base_estimates': block})


def test_shadow_estimates_use_the_ticket_snapshot_and_never_rewrite_frozen_fields(tmp_path):
    from services.nba_tracking import _with_ou_leg_why
    prod = publication(tmp_path)
    refresh = publication(tmp_path, name='refresh', role='final_refresh')
    estimates = dict(pts=21., reb=8., ast=5., fg3m=1.75)
    row = dict(player='First Player', team='BOS', market='pts', line=20., p_final=.8)
    for snap, points in [(prod, 21.), (refresh, 99.)]:
        _patch_sidecar(snap, legs=[row], new_base_estimates={'1': {
            **estimates, 'pts': points, 'player': row['player'], 'team': 'BOS', 'model_id': 'fixture'}})
    reports = {(DAY, TAG): [s / f'Game_{TAG}_Full_Analysis.md' for s in (refresh, prod)]}
    for leg in [row, dict(row, ou_line=19.5, side='under', p_model=.2)]:
        ticket = dict(day=DAY, game_tag=TAG, snapshot_id=prod.name, legs=[leg])
        def enrich(snapshot):
            result, = _with_ou_leg_why([dict(ticket, snapshot_id=snapshot)], reports, estimates_only=True)
            return result['legs'][0]
        assert enrich(prod.name) == dict(leg, why={'new_base_estimates': estimates})
        assert enrich('missing') == leg


def test_alias_estimates_require_the_matching_roster_id():
    from services.nba_tracking import _why
    row = dict(player='Cam Johnson', team='DEN', player_id='3138196')
    block = {'3138196': dict(player='Cameron Johnson', team='DEN', model_id='fixture',
                             pts=21., reb=8., ast=5., fg3m=0.)}
    assert _why(row, {'new_base_estimates': block})['new_base_estimates']['fg3m'] == 0
    assert 'new_base_estimates' not in _why(row, {'new_base_estimates': block}, dict(row, player_id='wrong'))


def test_bet_return_estimates_ignore_refresh_even_with_identical_frozen_probability(tmp_path):
    from services.nba_tracking import _bet_return_leg_why
    prod = publication(tmp_path)
    refresh = publication(tmp_path, name='morning', role='final_refresh', created='2026-10-24T10:00:00Z')
    leg = dict(player='First Player', team='BOS', market='pts', line=20., p_final=.8)
    reports = []
    for snap, points in [(refresh, 99.), (prod, 21.)]:
        _patch_sidecar(snap, legs=[dict(leg, explain={'avg': points})], new_base_estimates={'1': dict(
            player=leg['player'], team='BOS', model_id='test', pts=points, reb=8., ast=5., fg3m=1.75)})
        reports.append(snap / f'Game_{TAG}_Full_Analysis.md')
    def why(at):
        return _bet_return_leg_why(dict(game_tag=TAG, quoted_at=at), [leg], reports)[0]['why']
    assert why('2026-10-24T09:00:00Z')['new_base_estimates']['pts'] == 21.
    assert why('2026-10-24T09:00:00Z')['avg'] == 99.  # existing public field
    assert 'new_base_estimates' not in why('2026-10-24T08:59:59Z')


@pytest.mark.parametrize("new_pick", [False, True])
def test_partial_card_retry_uses_first_published_picks_and_fallback_reason(tmp_path, monkeypatch, new_pick):
    import nba_daily_schedule as schedule
    day = '2026-12-29'
    sent = []
    monkeypatch.setattr(schedule, 'NOTIFICATION_STATE', tmp_path / 'receipts.json')
    monkeypatch.setattr(schedule, 'PROJECT_ROOT', tmp_path)
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path / 'control'))
    monkeypatch.setenv('WONGCHOI_NBA_MARKET_LEDGER_ROOT', str(tmp_path))
    monkeypatch.setattr('services.nba_tracking._firewall', lambda: lambda *a, **kw: (True, []))
    monkeypatch.setattr(schedule, 'send_message', lambda msg, **kw: sent.append((kw['audience'], msg)) or {
        'ok': True, 'status': 'sent', 'sent_parts': 1, 'total_parts': 1, 'sent_targets': 1})
    class Log:
        def step(self, *a, **kw): pass

    pick = dict(PICK, official_source='legacy', official_reason='package:history_incomplete', ev=.1)
    added = 'MIN_DEN'
    for name, player, at in [('partial', 'Original', '09:00'), ('full', 'Replacement', '09:45')]:
        snap = publication(tmp_path, name, day=day, created=f'2026-10-24T{at}:00+00:00')
        p = dict(pick, player=player)
        _patch_sidecar(snap, legs=[p], featured_official={'featured': [p], 'label': '試上線・forward 監察中', 'tooltip': 'test'})
        mf = snap / 'manifest.json'
        m = json.loads(mf.read_bytes())
        if name == 'partial':
            m.update(completeness='partial', blocked_game_tags=[added])
        else:
            m.update(completeness='complete', game_tags=[TAG, added])
            for entry in m['files'][:]:
                path = snap / entry['name'].replace(TAG, added)
                data = (snap / entry['name']).read_bytes()
                if path.name.endswith('market_legs.json'):
                    side = json.loads(data)
                    second = dict(p, player='New', official_source='new_base' if new_pick else 'legacy')
                    side.update(legs=[second], featured_official={'featured':[second] if new_pick else []})
                    data = json.dumps(side).encode()
                path.write_bytes(data)
                m['files'].append({'name':path.name, 'bytes':len(data), 'sha256':hashlib.sha256(data).hexdigest()})
        mf.write_text(json.dumps(m))
        schedule._send_featured_card(day, snap, Log())
        schedule._send_featured_card(day, snap, Log())
    messages = [msg for audience, msg in sent if audience == 'content']
    assert len(messages) == 1 + int(new_pick)
    assert all('Original' in msg and 'Replacement' not in msg for msg in messages)
    assert '更新' not in messages[0] and '歷史數據未齊' in messages[0] and '退回舊底' in messages[0]
    assert len([1 for audience, _ in sent if audience == 'primary']) == int(not new_pick)
    tracking = build_tracking([tmp_path], tmp_path, lambda *a, **kw: (True, []), official_featured=True)
    assert ('featured_trial' in tracking) is new_pick
    names = {r['legs'][0]['player'] for r in tracking['featured_records']}
    assert names == ({'Original','New'} if new_pick else {'Original'})
    if new_pick:
        assert '更新' in messages[1] and 'New' in messages[1] and '試上線' in messages[1]


def test_dashboard_fallback_day_with_no_picks_and_stale_trial_label():
    import shutil
    import subprocess
    node = shutil.which('node')
    if not node:
        pytest.skip('node required for the dashboard template')
    html = (Path(__file__).resolve().parents[1] / 'static_template.html').read_text()
    functions = [html.split(f'function {name}(', 1)[1].split('\n}', 1)[0]
                 for name in ('nbaThreeLineDay', 'nbaNewSource', 'nbaFeaturedTrialBadge')]
    script = '\n'.join(f'function {name}({body}\n}}' for name, body in
                       zip(('nbaThreeLineDay', 'nbaNewSource', 'nbaFeaturedTrialBadge'), functions))
    script += """
const sydneyToday=()=>'2026-12-28', nbaSlateEnd=()=>'2026-12-29', nbaRecords=()=>[], esc=String;
const day='2026-12-29', rows=[], feed={featured_trial:{day,label:'試上線',tooltip:'T'},
  featured_bases:{[day]:{MIN_DEN:{source:'legacy',reason:'缺資料'}}}};
const nbaTrackingFeed=()=>feed, nbaFeaturedRows=()=>rows;
console.log(nbaThreeLineDay(),nbaFeaturedTrialBadge(nbaThreeLineDay()));
rows.push({day,official_source:'new_base'});
console.log(nbaFeaturedTrialBadge(nbaThreeLineDay()));
"""
    empty, mixed = subprocess.check_output([node, '-e', script], text=True).splitlines()
    assert empty.startswith('2026-12-29') and 'MIN@DEN 退回舊底：缺資料' in empty and '試上線' not in empty
    assert 'MIN@DEN' in mixed and '試上線' in mixed


@pytest.mark.parametrize('broken', [{'legs': ['invalid']}, {'captured_at': 'bad'}])
def test_ladbrokes_processing_error_preserves_cached_record(tmp_path, broken):
    from generate_static import _merge_sports_feed
    day = '2026-12-05'
    folder = tmp_path / f'{day} NBA Analysis'
    folder.mkdir()
    (folder / 'Ladbrokes_SGM_BAD.json').write_text(json.dumps({
        'target_date': day, 'tag': 'BAD', 'decision': 'BET', 'odds': 2.5,
        'captured_at': '2026-12-04T10:00:00+00:00',
        'event_start_time': '2026-12-05T11:10:00+00:00', 'legs': [{'player': 'A'}],
    } | broken))
    identity = f'nba:{day}:BAD:ladbrokes_sgm'
    old_row = {'id': identity, 'day': day, 'state': 'pending'}
    fresh = build_tracking([tmp_path], tmp_path, lambda *args, **kwargs: True)
    result = _merge_sports_feed({'sports': {'nba': {'tracking': {'ladbrokes_records': [old_row], 'ladbrokes_activity': []}}}},
                                {'sports': {'nba': {'tracking': fresh}}})['sports']['nba']['tracking']
    assert identity in fresh['ladbrokes_failed_ids']
    assert identity not in fresh['ladbrokes_read_ids']
    assert result['ladbrokes_records'] == [old_row]
    assert f'ladbrokes_unavailable:{day}:Ladbrokes_SGM_BAD.json' in fresh['warnings']


def test_d32_unreadable_availability_keeps_known_withdrawal_only_for_same_pick(tmp_path, monkeypatch):
    from generate_static import _merge_sports_feed
    _featured(tmp_path); _box(tmp_path, 22)
    path = tmp_path / f'{FDAY} NBA Analysis' / 'Featured_Availability.json'
    path.write_text(json.dumps({TAG: {'pick': ['First Player', 'pts', 24.5, 'under'], 'withdrawn_at': '2026-11-07T12:00:00Z'}}))
    from services.nba_tracking import build_tracking
    old = build_tracking([tmp_path], tmp_path, lambda *a, **kw: (True, []), settle_withdrawn=True)
    original = Path.read_text
    def read(file, *args, **kwargs):
        if file == path: raise OSError('unavailable')
        return original(file, *args, **kwargs)
    monkeypatch.setattr(Path, 'read_text', read)
    fresh = build_tracking([tmp_path], tmp_path, lambda *a, **kw: (True, []), settle_withdrawn=True)
    def merge():
        return _merge_sports_feed({'sports': {'nba': {'tracking': old}}}, {'sports': {'nba': {'tracking': fresh}}})['sports']['nba']['tracking']['featured_records'][0]
    assert merge()['withdrawn_at'] == '2026-11-07T12:00:00Z'
    assert merge()['state'] == 'won'
    fresh['featured_records'][0]['legs'][0]['ou_line'] += 1
    assert 'withdrawn_at' not in merge()
