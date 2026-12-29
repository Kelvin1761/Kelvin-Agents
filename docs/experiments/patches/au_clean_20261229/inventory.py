"""Reconcile original archived Facts and D11 fit exposure. Local diagnostic, no predictions or prices in uploads."""
import json
import sys
from collections import Counter
from itertools import groupby

import pandas as pd

from prepare import KEY, OUT, V3, locked_inputs
from rebuild import AU, PACK, EVIDENCE, BLOCK, anchors, same_opponents, opponent_lines, dev_pedigrees, repaired_section
sys.path.insert(0,str(AU/'au_wong_choi_auto/scripts'))
from au_racing_engine.source_alignment import HORSE_HEADER_RE


def fact_sections(path):
    text = path.read_text() if path.is_file() else ''
    heads = list(HORSE_HEADER_RE.finditer(text))
    return {int(h[1]):text[h.end():heads[j+1].start() if j+1<len(heads) else len(text)]
            for j,h in enumerate(heads)}


def verify_identities():
    features,_ = locked_inputs()
    au = PACK/'corpus/au_dev_racing'
    pedigree = dev_pedigrees(features,au)
    with (OUT/'evidence.jsonl').open() as f:
        affected = [r for r in map(json.loads,f) if r['arm']=='identity' and
                    {'other_pedigree','unresolved_pedigree'} & r['counts'].keys()]
    counts = Counter()
    with (OUT/'identity_pairs.jsonl').open('w') as dest:
        for rid,group in groupby(affected,key=lambda r:r['race_id']):
            day,meet,n = rid.split('|')
            sections = fact_sections(au/meet/f'{day[5:]} Race {n} Facts.md')
            for item in group:
                no = item['horse_no']
                if no not in sections:
                    logic = json.loads((au/meet/f'Race_{n}_Logic.json').read_text())
                    sections[no] = logic['horses'][str(no)]['_data']['facts_section']
                proof = []
                _,stats = repaired_section(sections[no],day,pedigree,trials=False,identity=True,proof=proof)
                for k in ('other_pedigree','unresolved_pedigree'):
                    if stats.get(k) != item['counts'].get(k):
                        raise ValueError(f'identity evidence differs from replay {rid} #{no}')
                for row in proof:
                    counts[row['opponent']+' / '+row['status']] += 1
                    dest.write(json.dumps(dict(race_id=rid,horse_no=no,**row))+'\n')
    (OUT/'identity_counts.json').write_text(json.dumps(counts,indent=2))
    print(dict(counts))


def table_issues(lines, evidence, day):
    reasons = []
    if len(lines) != len(evidence['rows']):
        reasons.append('source_row_count')
    elif not same_opponents(lines,evidence['rows']):
        reasons.append('same_length_source_disagreement')
    if any(line.strip('|').rsplit('|',1)[1].strip() not in
           ('-', '✅✅ 超強組','✅ 強組','⚠️ 中組','❌ 弱組') for line in lines):
        reasons.append('other_strength_label')
    if evidence['as_of'] != day or evidence['schema'] != 'au/formline-evidence-v1':
        reasons.append('different_cutoff_or_schema')
    return reasons


def main():
    if sys.argv[1:] == ['--identities']:
        return verify_identities()
    tables_only = sys.argv[1:] == ['--tables']
    feats,labels = locked_inputs()
    pred = pd.read_csv(V3.parent/'pred_v3.csv',usecols=KEY)
    fit = pred.merge(labels[KEY+['finish_pos']],on=KEY,validate='one_to_one')
    fit_ids = fit.loc[fit.finish_pos.eq(1),'race_id']
    fit_keys = set(map(tuple,fit.loc[fit.race_id.isin(fit_ids),KEY].values))
    sizes, discrepancies = [], []
    table_count = 0
    for i,(rid,field) in enumerate(feats.groupby('race_id'),1):
        day,name,rn = rid.split('|')
        p = PACK/'corpus/au_dev_racing'/name/f'{day[5:]} Race {rn} Facts.md'
        blocks = fact_sections(p)
        if tables_only and len(blocks) != len(field):
            logic = json.loads((p.parent/f'Race_{rn}_Logic.json').read_text())
            for n,h in logic['horses'].items():
                blocks.setdefault(int(n),(h.get('_data') or {}).get('facts_section') or '')
        for n in field.horse_no:
            match = EVIDENCE.search(blocks.get(n,''))
            if tables_only:
                if not match:
                    continue
                e = json.loads(match[1])
                block = BLOCK.search(blocks[n])
                if block:
                    table_count += 1
                    lines = opponent_lines(block[0])
                    reasons = table_issues(lines,e,day)
                    if reasons:
                        discrepancies.append(dict(race_id=rid,horse_no=int(n),reasons=reasons))
                continue
            obs = [run for row in json.loads(match[1])['rows'] for run in row['followups']] if match else []
            trial = sum(bool(r.get('is_trial') or 'trial' in str(r.get('venue')).lower()) for r in obs)
            sizes.append(dict(race_id=rid,horse_no=n,evidence=bool(match),observations=len(obs),trials=trial,
                              eligible=sum(anchors.eligible_followup(r) for r in obs),fit=(rid,n) in fit_keys))
        if i%250==0:
            print(i,flush=True)
    if tables_only:
        (OUT/'table_verification.json').write_text(json.dumps(dict(tables=table_count,discrepancies=discrepancies)))
        print('tables, flagged',table_count,len(discrepancies))
        return
    x = pd.DataFrame(sizes).merge(labels[KEY+['finish_pos']],on=KEY,validate='one_to_one')
    x.to_csv(OUT/'exposure_local.csv.gz',index=False)
    touched = x[x.trials>0]
    only = touched[touched.trials==touched.observations]
    print(dict(rows=len(x),dated=x.evidence.sum(),touched=len(touched),labelled=touched.finish_pos.count(),
               fit=touched.fit.sum(),only_trial=len(only),only_trial_labelled=only.finish_pos.count(),
               only_trial_fit=only.fit.sum()))


if __name__ == '__main__':
    main()
