"""Conservative, deterministic labels for known investigator design findings."""
import re
import unicodedata

LABEL = '設計（非 bug）'
N60 = r'(?<!\d)60(?!\d|\.\d*[1-9])'
N58 = r'(?<!\d)58(?!\d|\.\d*[1-9])'
N78 = r'(?<!\d)78(?!\d|\.\d*[1-9])'
# EXP-20261114-12：賽績線「中弱／弱 卻攞 78」或「強 分數低過弱」係刻意保留設計（中弱攞 78 數據上啱過 54；修正令 dev capture@5 −0.14pp）
FORMLINE_78 = (
    r'(?:(?:中?弱.{0,24}' + N78 + r'|' + N78 + r'.{0,16}中?弱)'
    r'|強.{0,18}(?:低[過於]|少[過於]|細過|不及|不如).{0,12}中?弱'
    r'|中?弱.{0,18}(?:高[過於]|多[過於]|大過|勝過).{0,12}強)'
)
# domain, types, fields (None means null), all patterns, id, reason
RULES = (
    ('au', ('data_gap',), ('jockey_horse_fit',), (r'j/h:?0:0-0-0', N58), 'au_jockey_fit', '配搭未觸發'),
    ('au', ('data_gap',), ('form', 'sectional', 'pace_figure', 'form_quality'), (r'初出馬|(?<!\d)0場正式|[無冇]正式賽', N60), 'au_debut', '初出中性'),
    ('au', ('data_gap',), ('rating',), (r'class_proxy',), 'au_rating', '班次代理'),
    ('au', ('data_gap',), ('form_quality',), (r'composite|綜合後備|後備綜合',), 'au_form_quality', '綜合後備'),
    ('au', ('data_gap',), ('performance_quality',), (r'consistency_fallback',), 'au_performance', '沿用穩定性'),
    ('au', ('data_gap',), ('class',), (r'class:-', N60), 'au_class', '固定佔位'),
    ('au', ('model_misuse',), ('pace_map',), (r'barrier_rank_big_field|只[按看睇計用].{0,8}檔位',), 'au_pace_map', '檔位排名'),
    ('au', ('data_gap',), (None,), (r'消耗', r'未知', r'2\.5'), 'au_effort', '預設消耗'),
    ('hkjc', ('model_misuse', 'pre_race_hint'), ('trackwork_trend',), (r'晨操|trackwork', N60), 'hk_trackwork', 'Kelvin關閉晨操入分'),
    ('hkjc', ('model_misuse', 'pre_race_hint'), ('track_going',), (r'policy_neutral',), 'hk_going', '場地中性'),
    ('hkjc', ('model_misuse', 'pre_race_hint'), ('formline_strength', 'form_line', 'formline'), (FORMLINE_78,), 'hk_formline_78', 'EXP-20261114-12保留設計'),
)
EXCLUDE = re.compile(r'重[複覆]|漏|錯|誤|partial|observed|(?<!_)going|矛盾|不符|不一致|未滿|少過6|初出備戰|weight_score|trial_speed_score')

CLASS_LABEL_FIELD = 'au_facts_prize_column_mislabeled'


def normalized_field(field):
    if isinstance(field, str):
        return re.sub(r'_score$', '', re.sub(r'\s+', '', unicodedata.normalize('NFKC', field).lower()))
    return None


def evidence_key(field, claim):
    if field == 'reason_codes' and 'class_drop_strong_formline' in claim:
        return 'class'
    if field in ('race_shape', 'pace_map', 'pace_confidence') and '領放' in claim and '未明' in claim:
        return 'predicted_pace'
    if field in (None, 'days_since_last_run') and re.search(r'(?<![a-z])days(?![a-z])|抓頁日', claim, re.I):
        return 'days'
    if field in (None, 'injuries', 'availability') and re.search(r'傷停|傷兵|availability', claim, re.I):
        return 'availability'
    return field


def relabel(domain, finding):
    """Return a copy, retaining original finding and evidence; merged claims stay unlabelled."""
    result = dict(finding)
    # Recompute, so an earlier label cannot survive a later merge or rule change.
    if result.get('label') == LABEL:
        for key in ('label', 'reason', 'rule_id'):
            result.pop(key, None)
    claim = re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(result.get('claim') or '')).lower())
    field = normalized_field(result.get('field'))
    inputs = result.get('design_inputs') or {}
    if domain == 'au':
        # Only the packet reader can supply a verified, horse-bound table header.
        if field == CLASS_LABEL_FIELD:
            result['field'] = result.pop('reported_field', None)
            field = normalized_field(result['field'])
        cols = inputs.get('facts_header') if isinstance(inputs, dict) else None
        if (isinstance(cols, list) and len(cols) >= 20 and cols[0] == '#' and cols[7:9] == ['名次', '班次']
                and cols[18:20] == ['獎金', 'Sportsbet原始班次'] and re.search(r'班次|獎金|class', claim)):
            result.update(reported_field=result.get('field'), field=CLASS_LABEL_FIELD)
            return result
    if result.get('merged_claims') or (result.get('count') or 1) > 1:
        return result
    if result.get('type') in ('data_gap', 'model_misuse', 'pre_race_hint') and inputs:
        # Keep EXCLUDE for unverified claims; only this one field can explain its own name.
        text = claim.replace('trial_speed_score', '') if field == 'trial_speed' else claim
        if not EXCLUDE.search(text):
            key = evidence_key(field, claim)
            try:
                match = structured_rule(domain, key, claim, inputs[key])
            except (AttributeError, KeyError, TypeError, ValueError, IndexError, OverflowError):
                match = None
            if match:
                result.update(label=LABEL, rule_id=match[0], reason=match[1])
                return result
    if EXCLUDE.search(claim):
        return result
    for dom, types, fields, patterns, rule_id, reason in RULES:
        if domain != dom or result.get('type') not in types or field not in fields:
            continue
        if all(re.search(pattern, claim) for pattern in patterns):
            result.update(label=LABEL, reason=reason, rule_id=rule_id)
            break
    return result


def _record_header(facts):
    for line in facts.splitlines():
        cols = [c.strip() for c in line.strip().strip('|').split('|')]
        if len(cols) >= 20 and cols[:1] == ['#'] and cols[7] == '名次' and cols[18] == '獎金':
            return cols
    return []


def au_packet_evidence(horse, race, field, facts, fg, day, captured):
    """Extract compact, horse-bound diagnostics from the verified files before packet text truncation."""
    from au_racing_engine import data_prep as prep, engine_core as engine
    from au_racing_engine import sb_full_time, people_overlays
    import inject_fact_anchors as anchors
    auto = horse.get('python_auto') or {}
    hno = horse['horse_number']
    # An absent or mismatched source must not turn into an observed zero.
    identity = prep.HORSE_BLOCK_RE.match(facts)
    if not identity or identity[1] != str(hno) or identity[2].strip() != horse.get('horse_name'):
        return {}
    header = _record_header(facts)
    out = {'facts_header': header}
    if not fg or not facts or not day or not re.search(r'^\[\d+\]', fg, re.M):
        return out
    prep._validate_formguide_horse_alignment(fg, {str(hno): horse}, source='調查封包')
    e = engine.RacingEngine(dict(horse), race, facts_section=facts)
    pf = prep._parse_formguide_pf_metrics(None, formguide_text=fg, target_date=day).get(str(hno))
    if pf is None:
        return out
    scores = auto.get('feature_scores') or {}
    states = auto.get('feature_evidence_state') or {}
    sources = auto.get('score_provenance') or {}
    starts = horse.get('career_race_starts')
    trial = auto.get('trial_speed_detail') or {}
    decoded = anchors.parse_last10((horse.get('_data') or {}).get('last10_raw') or '')
    history = anchors.parse_formguide_for_horse(fg, hno, horse['horse_name'], decoded, as_of=day)
    trials = [r for r in history if r['is_trial']]
    source_raw = engine.trial_speed_raw({**horse, '_data': {'pf_metrics': pf}})
    if trials and trial:
        raw = [engine.trial_speed_raw(h) for h in field.values() if not h.get('scratched')]
        observed = [x for x in raw if x is not None]
        out['trial_speed'] = dict(trial, score=scores.get('trial_speed_score'), state=states.get('trial_speed_score'),
            trial_count=len(trials), source_raw=source_raw, valid_count=len(observed),
            field_flat=len(set(observed)) <= 1, source=sources.get('trial_speed_score'),
            # A visible PF token that neither parser decoded is still an investigation.
            source_delta_text=any(re.search(r'L600\s+Delta\s*:', line, re.I) and re.search(r'TRIAL|Jump\s*Out|\$0(?:\s|$)', line, re.I)
                                  for line in fg.splitlines()))
    if any(not r['is_trial'] for r in history):
        trends = anchors.compute_pi_trends(history)
        model_trend = e._sectional_trends()
        e._consistency_score()
        out['consistency'] = dict(replayed=e.consistency_detail, detail=(auto.get('stability_detail') or {}).get('consistency'),
            score=scores.get('consistency_score'), pi=trends['pi_values'], l400=trends['l400_pi_values'],
            pi_trend=trends['pi_trend'], l400_trend=trends['l400_pi_trend'], recorded=model_trend,
            method='整體 PI 同 L400 PI 分開取有值嘅正式仗，最新一筆減第三新一筆',
            pi_coverage=trends['pi_coverage'], l400_coverage=trends['l400_pi_coverage'])
    tdetail = (auto.get('pace_perf_detail') or {}).get('trial') or {}
    if starts is not None and trials:
        out['trial'] = dict(starts=starts, places=e._trial_places(), detail=tdetail, score=scores.get('trial_score'),
            source=sources.get('trial_score'), applies=engine.trial_performance_applies(horse),
            replay=e._trial_score()[0], preparation=auto.get('preparation_detail'), prep_score=scores.get('preparation_score'),
            density=e._formguide_trial_counts())
    for kind in ('jockey', 'trainer'):
        key = kind + '_score'
        record = (auto.get('people_prize_evidence') or {}).get(key) or {}
        detail = (auto.get('jt_signal_detail') or {}).get(kind) or {}
        if record and detail.get('source') == 'neutral':
            base = detail.get('final', 60 if kind == 'jockey' else None)
            out[kind] = dict(record, base=base, source=sources.get(key), state=states.get(key),
                             mix=people_overlays.PRIZE_LEAF_MIX, score=scores.get(key))
    s2 = auto.get('s2_full_time_detail') or {}
    if s2.get('status') == 'ok' and horse.get('sb_full_time') and s2.get('original') is not None:
        replay, detail = sb_full_time.blend(s2['original'], horse)
        out['pace_figure'] = dict(original=s2['original'], detail_matches=detail == s2, replay=replay,
            raw=s2.get('raw'), z=s2.get('z'), state=states.get('pace_figure_score'),
            score=scores.get('pace_figure_score'), source=sources.get('pace_figure_score'))
    formal = e._official_entries()
    source_form = [r for r in history if not r['is_trial']]
    recent = formal[:5]
    if (len(recent) >= 2 and len(source_form) >= len(recent)
            and all(stored['date'] == raw['date'] and stored['prize'] and stored['prize'] == prep.parse_float(raw['prize'])
                    for stored, raw in zip(recent, source_form))):
        moves = [(r['class_move'], prep.today_class_move(r['prize'], prev['prize']))
                 for r, prev in zip(formal[:4], formal[1:5])]
        out['class'] = dict(moves=moves, reason_codes=auto.get('reason_codes'), today_prize=race.get('prize'),
            last_prize=formal[0]['prize'], today_move=e._class_move_today(),
            expected_today_move=prep.today_class_move(race.get('prize'), source_form[0]['prize']), score=scores.get('class_score'),
            replay=e._class_score()[0], detail=(auto.get('class_weight_detail') or {}).get('class'))
    speed = race.get('speed_map') or {}
    confidence = [(h.get('_data') or {}).get('style_confidence_line') for h in field.values()]
    if (speed.get('leaders') == [] and isinstance(speed.get('pressers'), list) and confidence
            and all(c in ('高', '中', '低', '無') for c in confidence)):
        out['predicted_pace'] = dict(leaders=[], predicted=speed.get('predicted_pace'), confidence=speed.get('pace_confidence'),
            expected=anchors._pace_confidence([{'confidence': c} for c in confidence], 0,
                len(speed['pressers']), len(confidence), (race.get('meeting_intelligence') or {}).get('venue')),
            expected_pace=anchors._classify_pace_v2(0, 0, len(confidence)))
    days = re.search(r'^Days:\s*(\d+)\b', fg, re.M)
    fetched = re.search(r'^Sportsbet 表格抓頁日: (\d{4}-\d\d-\d\d)$', fg, re.M)
    if days and fetched and formal and source_form and formal[0]['date'] == source_form[0]['date']:
        out['days'] = dict(page_days=int(days[1]), page_date=fetched[1], race_date=day, seal_date=captured,
                           last=formal[0]['date'], model_days=(auto.get('preparation_cycle') or {}).get('days_since_last_run'))
    return out


def _near(a, b, tolerance=0.011):
    from math import isfinite
    return all(type(x) in (float, int) and isfinite(x) for x in (a, b)) and abs(a - b) <= tolerance


def _adds(detail, score):
    if not isinstance(detail, dict) or not isinstance(detail.get('adjustments'), list):
        return False
    values = [detail.get('base')] + [a.get('delta') for a in detail['adjustments']]
    return all(_near(v, v) for v in values) and _near(max(0, min(100, sum(values))), detail.get('final')) and _near(detail.get('final'), score)


def structured_rule(domain, field, claim, d):
    """Every affirmative label is scoped to one question and replayable evidence from that packet."""
    from datetime import date, datetime
    if domain == 'nba' and field == 'availability' and re.search(r'抽取|extract', claim) and re.search(r'更新|遲|晚|refresh', claim):
        clocks = [datetime.fromisoformat(d[k].replace('Z', '+00:00')) for k in
                  ('extracted_at', 'captured_at', 'sealed_at', 'published_at', 'tip')]
        if d['snapshot_id'] and all(t.tzinfo for t in clocks) and clocks[0] < clocks[1] < clocks[2] <= clocks[3] < clocks[4]:
            return 'nba_pick_availability', '揀注快照核實咗較新嘅傷停版本'
    if domain != 'au':
        return None
    if field == 'trial_speed' and re.search(r'試閘|trial|winningtime', claim):
        if (d['applies'] is True and d['trial_count'] > 0 and d['source'] == 'missing_neutral' and d['state'] == 'missing'
                and d['score'] == d['final'] == 60 and type(d['valid_count']) is int and d['field_count'] == d['valid_count']
                and _near(d['stdev'], d['stdev']) and d['stdev'] >= 0):
            missing = d['raw'] is None and d['source_raw'] is None and d['source_delta_text'] is False
            observed = _near(d['raw'], d['source_raw']) and d['valid_count'] > 0
            if missing or (observed and (d['valid_count'] < 3 or (d['stdev'] == 0 and d['field_flat'] is True))):
                return 'au_trial_speed_neutral', '試閘個體 L600 或同場比較樣本不足'
    if field == 'consistency' and re.search(r'穩定|consistency|pi', claim):
        t = d['recorded']
        if (d['detail'] == d['replayed'] and _adds(d['detail'], d['score']) and t['pi_values'] == d['pi'] and t['l400_values'] == d['l400']
                and (not d['pi'] or t['pi_trend'] == d['pi_trend']) and (not d['l400'] or t['l400_trend'] == d['l400_trend'])
                and ('l400' not in claim or len(d['l400']) >= 3)
                and any('PI 走勢穩定' in a['factor'] for a in d['detail']['adjustments']) == ('穩定' in d['pi_trend'])):
            return 'au_consistency_sum', '近績穩定性加減項及整體 PI 核對一致'
    if field == 'trial' and re.search(r'試閘|trial|disabled_neutral', claim) and _near(d['replay'], d['score']):
        if (3 <= d['starts'] <= 5 and d['applies'] is True and d['places'] and d['source'] == 'trial_table'
                and _adds(d['detail'], d['score'])):
            return 'au_trial_early', '三至五場正式賽仍計試閘名次'
        if (d['starts'] >= 6 and d['applies'] is False and d['source'] == 'disabled_neutral'
                and d['detail']['excluded_by_career_starts'] is True and d['score'] == d['detail']['final'] == 60
                and '初出' not in claim and not re.search(r'(?<!\d)[0-5]場正式', claim)
                and _adds(d['preparation'], d['prep_score']) and d['density'][1] >= 2
                and any(a['factor'] == '試閘交代密度足夠' for a in d['preparation']['adjustments'])):
            return 'au_trial_disabled', '六場停用試閘表現，密度另計'
    if field in ('trainer', 'jockey') and re.search(r'獎金|missing_neutral|中性', claim):
        if (d['base'] == 60 and d['state'] == 'derived' and d['base_state'] in ('fallback', 'missing')
                and d['source'] == d['base_source'] == ('jockey_missing_neutral' if field == 'jockey' else 'trainer_name+trainer_track_stats') and _near(d['prize_score'], d['prize_score'])
                and _near(60 + d['mix'] * (d['prize_score'] - 60), d['score'])):
            return 'au_people_blend', '中性基礎分同已知獎金分混合'
    if field == 'pace_figure' and re.search(r'中性|missing|l600', claim):
        if (d['original'] == 60 and d['source'] == 'missing_neutral' and d['detail_matches'] is True
                and d['state'] == 'derived' and _near(d['raw'], d['raw']) and _near(d['z'], d['z'])
                and _near(d['score'], max(0, min(100, d['replay'])))):
            return 'au_s2_blend', '中性 L600 基礎分同已知全程速度混合'
    if field == 'class' and re.search(r'降班|class_drop_strong_formline', claim):
        if ('class_drop_strong_formline' in d['reason_codes'] and d['today_move'] and d['today_prize'] and d['last_prize']
                and d['today_move'] == d['expected_today_move'] and d['moves'] and all(a == b and b for a, b in d['moves']) and any('降班' in a for a, b in d['moves'])
                and _adds(d['detail'], d['score']) and _near(d['score'], d['replay'])):
            return 'au_historical_class_drop', '近四仗獎金降班旗標，今仗級數分另核'
    if field == 'predicted_pace' and re.search(r'領放|未明', claim):
        if d['leaders'] == [] and d['predicted'] == d['expected_pace'] == '未明' and d['confidence'] in ('Clear', 'Mixed', 'Low') and d['confidence'] == d['expected']:
            return 'au_no_leader', '零領放用未明，信心按走位證據另計'
    if field == 'days' and re.search(r'days|日數|相隔', claim):
        last, page, race, seal = (date.fromisoformat(d[k]) for k in ('last', 'page_date', 'race_date', 'seal_date'))
        if last <= page <= seal <= race and (page-last).days == d['page_days'] and (race-last).days == d['model_days']:
            return 'au_days_as_of', '抓頁日同賽日各自對上上一仗'
    return None
