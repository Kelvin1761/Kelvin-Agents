"""Capture an already-open public ITF draw page as a redacted research summary.

No navigation, HTTP, login, DB access or persistence is performed here. The
caller supplies a fresh browser page already displaying a supported URL and
controls browser/network policy. The page is checked before and after one DOM
read; captured data is untrusted and never authorizes settlement.
"""
from datetime import datetime, timezone
from importlib import util
from pathlib import Path
import re
from urllib.parse import urlsplit

_spec = util.spec_from_file_location('itf_official_structural_parser', Path(__file__).with_name('parser.py'))
_parser = util.module_from_spec(_spec)
_spec.loader.exec_module(_parser)

# Only the previously inspected official event/draws are supported. No caller
# can supply arbitrary URL, selector, JS, host, or user data to the page.
SUPPORTED_URLS = frozenset(
    f'https://www.world.tennis/en/tournament/{prefix}/{key}/draws-and-results/'
    for key, (prefix, _) in _parser.EVENTS.items()
)
ROUNDS = {'Final','Semi-final','Quarter-final','Round 1','Round 2','Round 3','Round 4',
          'Round of 16','Round of 32','Round of 64','Round of 128'}

# Runs inside the existing page: returns only structural fields and player IDs
# with URL slugs replaced. No participant text, scores, cookies, or raw HTML.
VISIBLE_DRAW_JS = r'''() => {
 const visible=e=>!!e && e.getClientRects().length && !e.closest('[hidden],.hidden,[aria-hidden="true"]') && getComputedStyle(e).visibility==='visible' && getComputedStyle(e).display!=='none' && Number(getComputedStyle(e).opacity)>0;
 const playerHref=a=>{ try { const u=new URL(a.href); const m=u.pathname.match(/^\/en\/players\/[^/]+\/(\d{5,12})\//); return u.protocol==='https:'&&u.host==='www.world.tennis'&&m ? `https://www.world.tennis/en/players/redacted/${m[1]}/` : ''; } catch { return ''; }};
 const safeLine=s=>['M15 Santiago','W15 Hua Hin','W50 Tauranga','14 Dec - 20 Dec 2026','SINGLES','MAIN DRAW'].includes(s);
 const text=(document.body?.innerText||'').split(/\r?\n/).map(s=>s.trim()).filter(safeLine).join('\n');
 const anchors=Array.from(document.querySelectorAll('a[href*="/en/players/"]')).filter(visible).map(playerHref).filter(Boolean).map(href=>({href,label:''}));
 const node=(q,allowText)=>{ const v=allowText?(q.innerText||'').trim().toUpperCase():''; return {cls:String(q.className||''),label:'',title:'',text:allowText?(['RETIRED','WALKOVER','W/O'].includes(v)?v:'__UNKNOWN__'):''}; };
 const labels=(e,selector,allowText=false)=>Array.from(e.querySelectorAll(selector)).filter(visible).map(q=>node(q,allowText));
 const boxes=Array.from(document.querySelectorAll('.drawsheet-widget__inner')).filter(visible).map(e=>{
  const r=e.closest('.drawsheet-round-container'),w=e.closest('.drawsheet-widget');
  const teams=Array.from(e.querySelectorAll('.drawsheet-widget__team-info')).filter(visible).map(t=>({
    cls:String(t.className||''),players:Array.from(t.querySelectorAll('.drawsheet-widget__team-singles .player-wrapper a')).filter(visible).map(playerHref).filter(Boolean),
    scores:labels(t,'.drawsheet-widget__score'),tick:labels(t,'.drawsheet-widget__winner-tick'),status:labels(t,'[class*="status"],[class*="retire"]',true)}));
  const validRounds=new Set(['Final','Semi-final','Quarter-final','Round 1','Round 2','Round 3','Round 4','Round of 16','Round of 32','Round of 64','Round of 128']);
  const titles=r?Array.from(r.querySelectorAll('h2,h3,h4,[class*="header"],[class*="round-name"],[class*="round-title"]')).filter(visible).map(x=>(x.innerText||'').trim()).filter(x=>validRounds.has(x)):[];
  return {outer:String(w?.className||''),round:String(r?.className||''),teams,state:labels(e,'[class*="status"],[class*="retire"]',true),titles};
 });
 const printed=Array.from(document.querySelectorAll('a')).filter(visible).filter(a=>(a.innerText||'').trim()==='Print').map(a=>a.href);
 return {text,anchors,boxes,printed};
}'''


def _player_href(value):
    if not isinstance(value,str): raise ValueError('invalid player link')
    u=urlsplit(value)
    if u.scheme!='https' or u.netloc!='www.world.tennis' or u.query or u.fragment:
        raise ValueError('untrusted player link')
    found=_parser.PLAYER_PATH.match(u.path)
    if not found: raise ValueError('invalid player id')
    return 'https://www.world.tennis/en/players/redacted/'+found.group(1)+'/'


def _nodes(nodes, *, special=False):
    if not isinstance(nodes,list) or len(nodes)>10: raise ValueError('node limit')
    result=[]
    for node in nodes:
        if not isinstance(node,dict) or not isinstance(node.get('cls'),str): raise ValueError('node schema')
        text=node.get('text','') if special else ''
        if special and (not isinstance(text,str) or text.strip().upper() not in ('RETIRED','WALKOVER','W/O')):
            raise ValueError('unknown explicit status')
        result.append({'cls':node['cls'],'label':'','title':'','text':text.strip().upper() if special else ''})
    return result


def _clean(raw):
    """Defence in depth against a compromised/malformed injected page adapter."""
    if not isinstance(raw,dict) or set(raw)!={'text','anchors','boxes','printed'}: raise ValueError('capture schema')
    if not isinstance(raw['text'],str) or len(raw['text'].encode())>100_000: raise ValueError('text budget')
    safe={name for _,name in _parser.EVENTS.values()} | {_parser.WEEK,'SINGLES','MAIN DRAW'}
    lines=[x.strip() for x in raw['text'].splitlines() if x.strip() in safe]
    anchors=raw['anchors'];boxes=raw['boxes'];printed=raw['printed']
    if not isinstance(anchors,list) or len(anchors)>1000 or not isinstance(boxes,list) or len(boxes)>128 or not isinstance(printed,list) or len(printed)>2:
        raise ValueError('capture budget')
    clean_anchors=[]
    for anchor in anchors:
        if not isinstance(anchor,dict): raise ValueError('anchor schema')
        clean_anchors.append({'href':_player_href(anchor.get('href')),'label':''})
    clean_boxes=[]
    for box in boxes:
        if not isinstance(box,dict) or not isinstance(box.get('teams'),list) or len(box['teams'])>2: raise ValueError('box schema')
        titles=box.get('titles')
        if not isinstance(titles,list) or len(titles)>10: raise ValueError('round budget')
        clean_titles=[x for x in titles if isinstance(x,str) and x in ROUNDS]
        teams=[]
        for team in box['teams']:
            if not isinstance(team,dict) or not isinstance(team.get('cls'),str): raise ValueError('team schema')
            players=team.get('players')
            if not isinstance(players,list) or len(players)>2: raise ValueError('player budget')
            teams.append({'cls':team['cls'],'players':[_player_href(x) for x in players],
                          'scores':_nodes(team.get('scores')),'tick':_nodes(team.get('tick')),
                          'status':_nodes(team.get('status'),special=True)})
        if not isinstance(box.get('outer'),str) or not isinstance(box.get('round'),str): raise ValueError('box classes')
        clean_boxes.append({'outer':box['outer'],'round':box['round'],'teams':teams,
                            'state':_nodes(box.get('state'),special=True),'titles':clean_titles})
    if any(not isinstance(x,str) for x in printed): raise ValueError('print schema')
    return {'text':'\n'.join(lines),'anchors':clean_anchors,'boxes':clean_boxes,'printed':printed}


def capture_visible(page, expected_url: str, *, now=None):
    """Read an already-open page once; return only redacted structural facts.

    Caller is responsible for opening a fresh unauthenticated browser context
    with service workers blocked and network policy restricted to official
    resources. This function never calls goto, routes, or any network method.
    """
    if expected_url not in SUPPORTED_URLS or page.url != expected_url:
        raise ValueError('unregistered or redirected page')
    observed=now if now is not None else datetime.now(timezone.utc)
    if not isinstance(observed,datetime) or observed.tzinfo is None or observed.utcoffset() is None:
        raise ValueError('aware capture timestamp required')
    try:
        raw=page.evaluate(VISIBLE_DRAW_JS)
    except Exception:
        raise ValueError('public DOM capture failed') from None
    if page.url != expected_url:
        raise ValueError('page changed during capture')
    clean=_clean(raw)
    if not clean['boxes']:
        raise ValueError('no visible draw boxes')
    payload={'url':expected_url,'observed':observed.astimezone(timezone.utc).isoformat(),**clean}
    # Per-box parsing avoids attributing a round after an earlier box is rejected.
    context=_parser.parse_team_snapshot({**payload,'boxes':[]})
    results=[];invalid=0
    for box in clean['boxes']:
        parsed=_parser.parse_team_snapshot({**payload,'boxes':[box]})
        if len(parsed['candidates'])!=1:
            invalid+=1;continue
        candidate=parsed['candidates'][0]
        rounds=set(box['titles'])
        results.append({'player_count':len(candidate['public_player_ids']),
                        'official_winner_marker_present':candidate['official_marked_winner_player_id'] is not None,
                        'explicit_special_statuses':candidate['explicit_special_statuses'],
                        'visible_round':next(iter(rounds)) if len(rounds)==1 else None})
    return {'source_url':expected_url,'observed_utc':context['observed_utc'],'event_key':context['event_key'],
            'source_tournament_id':context['source_tournament_id'],'week':_parser.WEEK,
            'visible_boxes':len(clean['boxes']),'invalid_boxes':invalid,'candidates':results,
            'independent_identity_verified':False,'settlement_authorized':False,
            'limitations':['caller_controls_existing_browser_network','page_can_change_between_checks',
                'capture_time_not_independently_attested','player_ids_redacted',
                'no_cross_provider_mapping','no_match_date_or_match_id']}
