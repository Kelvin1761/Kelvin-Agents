"""Independently pass corrected inputs through the entire official scorer on specified real dev cases."""
import contextlib
import io
import json
from unittest.mock import patch

import pandas as pd

from rebuild import (ARMS, OUT, PACK, dev_pedigrees, replay,
                     replay_race, repaired_section)

CASES = [('2026-08-05 Belmont Race 1-8',1),('2026-10-13 Kilmore Race 1-7',2),
         ('2026-10-17 Bendigo Race 1-7',5),('2026-11-20 Gold Coast Race 1-8',7)]


def main():
    corpus = PACK/'corpus'
    au = corpus/'au_dev_racing'
    replay.configure_isolated_env(corpus,au,OUT/'_control')
    from prepare import FROZEN, check_model_feature_columns, build_feature_matrix, verify_live_matrix, locked_inputs
    deps = replay._import_engine_deps()
    import au_auto_orchestrator as orch
    from au_tabicl_features import build_feature_row, parse_distance_m
    from engine_score import engine_score
    frame,_ = locked_inputs()
    index = dev_pedigrees(frame,au)
    enrich = orch.enrich_logic_from_facts
    checked = []
    for meeting,number in CASES:
        day = meeting[:10]
        rid = f'{day}|{meeting}|{number}'
        field = frame[frame.race_id==rid]
        path = au/meeting/f'Race_{number}_Logic.json'
        rows,_ = replay_race(path,rid,dict(zip(field.horse_no,field.horse)),deps,index)
        for arm in ARMS:
            def injected(logic,facts_path):
                logic = enrich(logic,facts_path)
                for horse in logic['horses'].values():
                    data = horse['_data']
                    section = replay.FACTS_MARKET_LINE_RE.sub('',data.get('facts_section') or '')
                    text,stats = (section,{}) if arm=='official' else repaired_section(section,day,index,
                        trials=arm in ('trial','clean'),identity=arm in ('identity','clean'))
                    data['facts_section'] = text
                    if text != section:
                        import re
                        headline = re.search(r'\*\*綜合評估:\*\* ([^\n]+)',text)
                        data['formline_line'] = headline[1] if headline else ''
                return logic
            raw,_ = replay.strip_current_market_and_results(json.loads(path.read_text()))
            going = (raw['race_analysis'].get('going_refresh') or {}).get('applied')
            with patch.object(orch,'enrich_logic_from_facts',injected), contextlib.redirect_stdout(io.StringIO()):
                full = orch.score_logic_data(path,going,logic_data=raw)
            direct = []
            for n,h in full['horses'].items():
                pa = h['python_auto']
                direct.append(build_feature_row(race_id=rid,date_str=day,horse_no=int(n),horse_name=deps['get_true_horse_name'](h),
                    horse=h,ability_score=engine_score(pa),matrix_scores=pa['matrix_scores'],feature_scores=pa['feature_scores'],
                    matrix_keys=deps['matrix_keys'],feature_keys=deps['feature_keys'],distance_m=parse_distance_m(full['race_analysis'].get('distance')),
                    field_size=len(full['horses'])))
            a,b = [pd.DataFrame(records)[FROZEN['input_columns']].sort_values('horse_no').reset_index(drop=True)
                   for records in (direct,rows[arm])]
            pd.testing.assert_frame_equal(a,b,check_exact=True)
            cols = check_model_feature_columns(a.columns)
            matrix = build_feature_matrix(a,cols)
            verify_live_matrix(b,cols,matrix)
            checked.append(dict(race_id=rid,arm=arm,rows=len(a),columns=matrix.shape[1]))
        print(meeting,number,len(field),flush=True)
    (OUT/'direct_verification.json').write_text(json.dumps(checked,indent=2))


if __name__ == '__main__':
    main()
