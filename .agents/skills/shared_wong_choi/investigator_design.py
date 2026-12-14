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
    ('au', ('data_gap',), ('trial',), (r'disabled_neutral', N60), 'au_trial_disabled', '六場停用'),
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

def relabel(domain, finding):
    """Return a copy, retaining original finding and evidence; merged claims stay unlabelled."""
    result = dict(finding)
    # Recompute, so an earlier label cannot survive a later merge or rule change.
    if result.get('label') == LABEL:
        for key in ('label', 'reason', 'rule_id'):
            result.pop(key, None)
    if result.get('merged_claims') or (result.get('count') or 1) > 1:
        return result
    claim = re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(result.get('claim') or '')).lower())
    if EXCLUDE.search(claim):
        return result
    field = result.get('field')
    if isinstance(field, str):
        field = re.sub(r'\s+', '', unicodedata.normalize('NFKC', field).lower())
        field = re.sub(r'_score$', '', field)
    for dom, types, fields, patterns, rule_id, reason in RULES:
        if domain != dom or result.get('type') not in types or field not in fields:
            continue
        if rule_id == 'au_trial_disabled' and re.search(r'初出|(?<!\d)[0-5]場正式', claim):
            continue
        if all(re.search(pattern, claim) for pattern in patterns):
            result.update(label=LABEL, reason=reason, rule_id=rule_id)
            break
    return result
