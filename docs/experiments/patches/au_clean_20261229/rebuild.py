"""EXP-20261229-07. Local-only dev replay, with one shared official preprocessing pass per race."""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
SCRIPTS = ROOT / ".agents/scripts"
AU = ROOT / ".agents/skills/au_racing"
sys.path.extend(map(str, (ROOT, SCRIPTS, AU, AU / "au_daily_auto", AU / "au_wong_choi_auto/scripts",
                          HERE.parent / "au_tabicl_20261222")))
import inject_fact_anchors as anchors
import replay_features as replay
from au_tabicl_features import START, MAX_DEV_END, build_feature_row, parse_distance_m
from sb_horse_index import build_slug, _identity

EVIDENCE = re.compile(r'<!--\s*AU_FORMLINE_EVIDENCE:\s*(.*?)\s*-->', re.S)
BLOCK = re.compile(r'^- \*\*🔗 賽績線[^\n]*\n.*?(?=^- \*\*🔧|^### |\Z)', re.M | re.S)
NAMES = {'all-business', 'no-drama'}
PLACINGS = {1: '(頭馬)', 2: '(亞軍)', 3: '(季軍)'}
ARMS = ('official', 'trial', 'identity', 'clean')
ARCHIVE = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive')
SCRATCH = ARCHIVE / "scratch"
PACK = SCRATCH / "au-colab-dev/pack"
V3 = SCRATCH / "au-tabicl-20261222/full_v3"
OUT = SCRATCH / "au-clean-20261229"


def pedigree_index(guide_paths):
    """Earliest observable card per pedigree and historical date/venue/race/finish."""
    index = defaultdict(dict)
    for path in guide_paths:
        day = path.parent.name[:10]
        if not START <= day <= MAX_DEV_END:
            raise ValueError(f"non-dev formguide: {path}")
        text = path.read_text()
        for m in re.finditer(r'^\[(\d+)\] (All Business|No Drama)(?:\s*\([^\n]*\))*\s*\n[^\n]*?Sire: ([^|\n]+)\| Dam: ([^|\n]+)', text, re.M | re.I):
            no, name, sire, dam = m.groups()
            pedigree = (sire.strip().casefold(), dam.strip().casefold())
            if any(x in ('', '-', 'unknown') for x in pedigree):
                continue
            records = anchors.parse_formguide_for_horse(text, int(no), name, [], as_of=day)
            # The current card also identifies the horse on that date; it supplies no finish.
            venue = path.parent.name[11:].rsplit(' Race ', 1)[0]
            current_no = re.search(r'Race (\d+) Formguide', path.name)[1]
            for run in records + [dict(date=day, venue=venue, race_no=current_no, finish_pos=None)]:
                d, v, n = _identity(run)
                key = (build_slug(name), d, v)
                observation = (n, run['finish_pos'], pedigree)
                index[key][observation] = min(day, index[key].get(observation, day))
    return index


def dev_pedigrees(frame, au):
    guides = []
    for rid in frame.loc[frame.horse.map(build_slug).isin(NAMES),'race_id'].unique():
        day,meeting,rn = rid.split('|')
        if not START <= day <= MAX_DEV_END or meeting[:10] != day or Path(meeting).name != meeting or not rn.isdigit():
            raise ValueError(f'invalid dev race {rid}')
        path = au/meeting/f'{day[5:]} Race {rn} Formguide.md'
        if path.is_file():
            guides.append(path)
    return pedigree_index(guides)


def identities(index, name, day, venue, race, finish, as_of):
    _, v, _ = _identity(dict(venue=venue))
    return {ped for (n, pos, ped), seen in index.get((name, day, v), {}).items()
            if seen < as_of and (not race or n == str(race)) and (pos is None or pos == finish)}


def opponent_lines(block):
    return [line for line in block.splitlines() if line.startswith('|') and re.search(r'\| \[\d+\] ',line)]


def same_opponents(lines, rows):
    if len(lines) != len(rows):
        return False
    source = None
    for line,row in zip(lines,rows):
        fields = [c.strip() for c in line.strip('|').split('|')]
        if len(fields) != 8:
            return False
        if fields[1] or fields[2]:
            source = fields[1], fields[2]
        pos = row['opponent_finish']
        expected = f"[{pos}] {row['opponent']} {PLACINGS[pos]}"
        if source != (row['source_race_date'], f"{row['venue']} R{row['race_no']}") or fields[4] != expected:
            return False
    return True


def repaired_section(section, date, pedigree, *, trials, identity, proof=None):
    """Return original bytes for an unaffected runner. Quarantine evidence without a usable cutoff."""
    block = BLOCK.search(section)
    if not block:
        return section, {}
    match = EVIDENCE.search(block[0])
    if not match:
        # Old positive summaries without underlying observations cannot support a clean context.
        if trials and re.search(r'\d+\s*勝|(?:超強|強|中|弱)組\s*\|', block[0]):
            return section[:block.start()] + section[block.end():], {'unverifiable_summary': 1}
        return section, {'no_evidence': 1}
    evidence = json.loads(match[1])
    if identity and not trials and not any(build_slug(r['opponent']) in NAMES for r in evidence['rows']):
        return section, {}
    if evidence['schema'] != 'au/formline-evidence-v1' or evidence['as_of'] != date:
        if trials or identity:
            return section[:block.start()] + section[block.end():], {'wrong_as_of': 1}
    stats = Counter()
    queries, profiles, changed = [], [], []
    last = None
    race_idx = -1
    for row in evidence['rows']:
        source = row['source_race_date']
        if not source or source >= date:
            stats['invalid_source'] += 1
            continue
        name = build_slug(row['opponent'])
        check_id = identity and name in NAMES
        owner = identities(pedigree, name, source, row['venue'], row['race_no'],
                           row['opponent_finish'], date) if check_id else set()
        kept = []
        for run in row['followups']:
            if not source < (run.get('date') or '') < date:
                stats['outside_window'] += 1
                continue
            if trials and not anchors.eligible_followup(run):
                stats['trial_or_invalid'] += 1
                continue
            if check_id:
                after = identities(pedigree, name, run['date'], run['venue'], None, run['finish'], date)
                if len(owner) == 1 and owner == after:
                    status = 'matched'
                elif owner and after and owner.isdisjoint(after):
                    status = 'other_pedigree'
                else:
                    status = 'unresolved_pedigree'
                if proof is not None:
                    proof.append(dict(opponent=name,source_date=source,source_venue=row['venue'],
                                      followup_date=run['date'],followup_venue=run['venue'],status=status,
                                      source_pedigrees=sorted(owner),followup_pedigrees=sorted(after)))
                if status != 'matched':
                    stats[status] += 1
                    continue
            kept.append(run)
        race = (source, row['venue'], row['race_no'])
        if race != last:
            race_idx += 1
            last = race
        pos = row['opponent_finish']
        queries.append(dict(race_idx=race_idx, date_dt=datetime.fromisoformat(source), date_str=source,
                            venue=row['venue'], race_no=row['race_no'], my_pos=row['own_finish'],
                            margin=row['own_margin'], opp_pos=pos, opp_name=row['opponent'],
                            opp_prefix=PLACINGS[pos]))
        profiles.append({'runs': kept})
        changed.append(len(kept) != len(row['followups']))
    if not stats:
        return section, {}
    rendered = anchors.render_form_lines(queries, profiles, date, accept=lambda record: True)
    old_rows = opponent_lines(block[0])
    if same_opponents(old_rows, rendered['evidence']['rows']):
        # Keep unaffected historical rows byte-exact, including historical counting conventions.
        table = [new if edit else old for new, old, edit in zip(rendered['table_lines'], old_rows, changed)]
    else:
        # Source/table disagreement: only the dated rows are reproducible.
        table = rendered['table_lines']
        stats['table_mismatch'] += 1
    from au_racing_engine.engine_core import RacingEngine
    support, total = RacingEngine({}, {}, '\n'.join([block[0].splitlines()[0],*table]))._formline_support_summary()
    rating, summary = anchors.form_line_rating(support, total, True, bool(table))
    new = [block[0].splitlines()[0],
           f"  - **綜合評估:** {rating} (對手強度分／有效對手數: {summary})",
           '| # | 日期 | 賽事 | 我嘅名次 | 對手 | 後續比賽Class | 對手後續成績 | 強度評估 |',
           '|---|---|---|---|---|---|---|---|', *table,
           '<!-- AU_FORMLINE_EVIDENCE:' + json.dumps(rendered['evidence'], ensure_ascii=False) + ' -->', '','']
    return section[:block.start()] + '\n'.join(new) + section[block.end():], dict(stats)


def replay_race(path, rid, roster, deps, pedigree):
    import au_auto_orchestrator as orch
    from engine_score import engine_score
    logic, _ = replay.strip_current_market_and_results(json.loads(path.read_text()))
    day = rid[:10]
    going = (logic['race_analysis'].get('going_refresh') or {}).get('applied')
    facts = orch._facts_path_for_logic(path, logic['race_analysis']['race_number'])
    # Historical enrich may reinsert current-market text from Facts. Strip after its final read.
    enrich = orch.enrich_logic_from_facts
    def sanitized(data, facts_path):
        data = enrich(data, facts_path)
        for h in data['horses'].values():
            d = h.get('_data', {})
            d['facts_section'] = replay.FACTS_MARKET_LINE_RE.sub('', d.get('facts_section') or '')
        return data
    from unittest.mock import patch
    with patch.object(orch, 'enrich_logic_from_facts', sanitized), contextlib.redirect_stdout(io.StringIO()):
        scored = orch.score_logic_data(path, going, logic_data=logic)
    horses, ctx = scored['horses'], scored['race_analysis']
    if {int(n) for n in horses} != set(roster):
        raise ValueError(f"roster mismatch {rid}")
    rows, audit = {a: [] for a in ARMS}, []
    for num, horse in horses.items():
        data = horse['_data']
        section = data.get('facts_section') or ''
        orig = horse['python_auto']
        if orig.get('lpos_adj'):
            raise ValueError(f"nonzero post-engine overlay requires full separate replay {rid}")
        name = deps['get_true_horse_name'](horse)
        if name != roster[int(num)]:
            raise ValueError(f"name mismatch {rid} #{num}: {name} vs {roster[int(num)]}")
        cache = {section: orig}
        for arm in ARMS:
            text, stats = (section, {}) if arm == 'official' else repaired_section(
                section, day, pedigree, trials=arm in ('trial','clean'), identity=arm in ('identity','clean'))
            if text not in cache:
                headline = re.search(r'\*\*綜合評估:\*\* ([^\n]+)', text)
                fixed = {**horse, '_data': {**data, 'facts_section': text,
                                             'formline_line': headline[1] if headline else ''}}
                cache[text] = orch.RacingEngine(fixed, ctx, facts_section=text, facts_path=facts).analyze_horse()
            pa = cache[text]
            rows[arm].append(build_feature_row(race_id=rid, date_str=day, horse_no=int(num), horse_name=name,
                horse=horse, ability_score=engine_score(pa), matrix_scores=pa['matrix_scores'],
                feature_scores=pa['feature_scores'], matrix_keys=deps['matrix_keys'], feature_keys=deps['feature_keys'],
                distance_m=parse_distance_m(ctx.get('distance')), field_size=len(horses)))
            if stats:
                audit.append(dict(race_id=rid, horse_no=int(num), arm=arm, counts=stats))
    return rows, audit


def materialize(shards, frame, out):
    """Verify each completed meeting against the frozen roster before publishing the tables."""
    records = {arm:[] for arm in (*ARMS,'audit')}
    cols = [c for c in frame.columns if c!='meeting']
    for meeting,field in frame.groupby('meeting',sort=True):
        part = json.loads((shards/(meeting+'.json')).read_bytes())
        expected = set(field[['race_id','horse_no','horse','date']].itertuples(index=False,name=None))
        if len(expected)!=len(field):
            raise ValueError(f'duplicate frozen runner {meeting}')
        for arm in ARMS:
            rows = part[arm]
            actual = {(r['race_id'],r['horse_no'],r['horse'],r['date']) for r in rows}
            if actual!=expected or len(rows)!=len(expected):
                raise ValueError(f'incomplete meeting {meeting} {arm}')
            records[arm].extend(rows)
        records['audit'].extend(part['audit'])
    for arm in ARMS:
        replay._atomic_write_gzip_csv(out/(arm+'.csv.gz'),cols,records.pop(arm))
    replay._atomic_write_text(out/'evidence.jsonl',''.join(json.dumps(r)+'\n' for r in records['audit']))


def main():
    import hashlib
    import tempfile
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--out', type=Path, default=OUT)
    ap.add_argument('--meeting', action='append')
    args = ap.parse_args()
    out = args.out
    if not ARCHIVE.parent.is_mount():
        raise ValueError('external archive is not mounted')
    if args.meeting and out.resolve() == OUT.resolve():
        ap.error('a partial replay needs a separate --out directory')
    out.mkdir(parents=True, exist_ok=True)
    dev = replay.load_dev_dates(PACK)
    corpus = PACK / 'corpus'
    au = corpus / 'au_dev_racing'
    if not (au / 'AU_SB_FullTime_Events.json.gz').is_file():
        raise ValueError('missing dev S2')
    replay.configure_isolated_env(corpus, au, out / '_control')
    deps = replay._import_engine_deps()
    from prepare import locked_inputs
    frame, _ = locked_inputs()
    frame['meeting'] = frame.race_id.str.split('|', regex=False).str[1]
    if not set(frame.date) <= dev or not (frame.meeting.str[:10] == frame.date).all():
        raise ValueError('non-dev v3 roster')
    # Only open historical cards from the sealed dev roster, in directories checked above.
    pedigree = dev_pedigrees(frame,au)
    if args.meeting:
        frame = frame[frame.meeting.isin(args.meeting)]
        if set(frame.meeting) != set(args.meeting):
            raise ValueError('unknown meeting')
    signature = hashlib.sha256(Path(__file__).read_bytes() + Path(anchors.__file__).read_bytes()).hexdigest()[:16]
    # A later invocation can see different source files or a different engine at this path.
    # Keep interrupted work inspectable without ever reusing its rows in another build.
    shards = Path(tempfile.mkdtemp(prefix='shards-'+signature+'-', dir=out))
    for i, (meeting, group) in enumerate(frame.groupby('meeting'), 1):
        dest = shards / (meeting + '.json')
        content = {a: [] for a in ARMS}
        content['audit'] = []
        for rid, field in group.groupby('race_id'):
            day, name, rn = rid.split('|')
            if day != meeting[:10] or name != meeting or day not in dev or not rn.isdigit():
                raise ValueError(f'invalid race key {rid}')
            roster = dict(zip(field.horse_no, field.horse))
            rows, audit = replay_race(au / name / f'Race_{rn}_Logic.json',rid,roster,deps,pedigree)
            for arm in ARMS:
                content[arm].extend(rows[arm])
            content['audit'].extend(audit)
        replay._atomic_write_text(dest, json.dumps(content, ensure_ascii=False))
        if i % 5 == 0 or i == 1:
            print(i, meeting, flush=True)
    materialize(shards,frame,out)


if __name__ == '__main__':
    main()
