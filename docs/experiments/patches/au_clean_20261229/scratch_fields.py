"""Apply the independently timestamped pre-race withdrawals before official field preparation."""
import json
import shutil
from unittest.mock import patch

import pandas as pd

from rebuild import OUT, PACK, dev_pedigrees, replay, replay_race
from withdrawals import REMOVED


def active_roster(horses, removed):
    if not removed <= {int(n) for n in horses}:
        raise ValueError('withdrawal outside original field')
    return {n:h for n,h in horses.items() if int(n) not in removed}


def main():
    status = pd.read_csv(OUT/'status_local.csv.gz')
    changes = status[status.prior.isin(REMOVED)]
    pairs = [('official','scratch'),('clean','combined')]
    if changes.empty:
        for source, dest in pairs:
            tmp = OUT/(dest+'.tmp.gz')
            shutil.copyfile(OUT/(source+'.csv.gz'),tmp)
            tmp.replace(OUT/(dest+'.csv.gz'))
        print('prerace_removed=0, races=0')
        return
    corpus = PACK/'corpus'
    au = corpus/'au_dev_racing'
    replay.configure_isolated_env(corpus, au, OUT/'_control')
    from prepare import locked_inputs
    frame,_ = locked_inputs()
    deps = replay._import_engine_deps()
    import au_auto_orchestrator as orch
    enrich = orch.enrich_logic_from_facts
    pedigree = dev_pedigrees(frame,au)
    replacement = {'official':[], 'clean':[]}
    for rid, field in changes.groupby('race_id'):
        removed = set(field.horse_no)
        day, meeting, rn = rid.split('|')
        roster = frame[(frame.race_id == rid) & ~frame.horse_no.isin(removed)]
        path = au / meeting / f'Race_{rn}_Logic.json'
        if not orch._facts_path_for_logic(path,rn):
            raise ValueError('missing Facts for scratch replay')
        def subset(data, path):
            # Verify the full source roster before projecting the pre-race active field.
            data = enrich(data, path)
            data['horses'] = active_roster(data['horses'], removed)
            return data
        with patch.object(orch,'enrich_logic_from_facts',subset):
            rows,_ = replay_race(path,rid,dict(zip(roster.horse_no,roster.horse)),deps,pedigree)
        for arm in replacement:
            replacement[arm].extend(rows[arm])
    for arm,dest in pairs:
        base = pd.read_csv(OUT/(arm+'.csv.gz'), float_precision='round_trip')
        frame_out = pd.concat([base[~base.race_id.isin(changes.race_id)],pd.DataFrame(replacement[arm])],ignore_index=True)
        tmp = OUT/(dest+'.tmp.gz')
        frame_out[base.columns].to_csv(tmp,index=False)
        tmp.replace(OUT/(dest+'.csv.gz'))
    print(json.dumps(dict(prerace_removed=len(changes),races=changes.race_id.nunique())))


if __name__ == '__main__':
    main()
