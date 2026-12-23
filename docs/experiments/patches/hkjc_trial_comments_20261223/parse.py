"""官方試閘頁「沿途走勢評述」→ 固定欄位（EXP-20261223-05）。分類只由字面意思定，冇睇過賽果。"""
import glob, gzip, html, os, re

EASY = r'紋風未動|大把在手|未曾騎過|騎落唔多|唔使騎|冇點騎|未點騎|按實|拖住|直路收工|輕抒|隨意|俾住|拉住|攬住|搣住|收起|唔使|無需|未騎|冇騎|養住|未曾催|按住|按返|按韁|韁而|輕鬆|放鬆|含蓄|點到即止|未有考驗|未見真章|未有全力|未有力|未盡|未試|留力|未受催|未有催|未催|收慢|收韁|收步|勒|自然|不用催|毋須|無需催|冇催|稍騎|一鬆|慳力|漫步|操練'
HARD = r'騎足|鞭下|狂騎|落力|搏殺|使勁|力策|催策|開鞭|已騎|大力|貫注|全力|推騎|催騎|受催|受騎|鞭策|加鞭|用鞭|力騎|猛騎'
NOT_HARD = r'未受催|未有催|未催|不用催|毋須催|無需催|冇催|未有全力|未有力策|未用鞭|未開鞭'
GOOD = r'絕塵|直領到底|一放到底|一氣呵成|大勇大熟|天馬行空|悅目|表現不差|走勢不弱|未處下風|前後俱備|有前有後|愈騎愈有|愈走愈|越走越|越騎越|奪冠|掄元|終點贏|竄上|直奔終點|大把在手|好睇|順利|不差|甚佳|頗佳|漂亮|凌厲|銳利|犀利|貼近|拋離|反應良好|反應理想|反應不俗|反應佳|勁|引人|話過就過|應聲|穩步|節節上|步步|追近|逐步上|奪勝|勝出|出色|理想|走勢良好|走勢不俗|走勢不錯|加快|加速第|搶眼|可取|佳作|強勁|有力|後上|從容|輕易|突出|進步|續有'
BAD = r'散晒|無段好睇|騎落一般|走勢減弱|減弱|追勢平|平均|不上不落|上落不大|保持同速|力不足|吃力|全程包|大敗|無走勢|無氣|無力|全無|冇走勢|追趕無|乏力|墮退|後退|洩氣|墮後|漸退|轉弱|反應普通|反應一般|反應平|反應欠|無反應|未見加速|進展不大|進展有限|未見佳處|包尾|無甚|未及水準|平常|平平|平淡|走勢不太強|落後|不繼|欠佳|未如理想|無勁|未見起色|不濟|力弱|轉慢|脫腳|放棄|未能'
NOT_GOOD = r'無段好睇|不好睇|無走勢|不太強|無勁|欠勁|未如理想|不理想|未見進步|乏力|無力|沒有力'
SLOW = r'缺乏前速|冇前速|無前速|(起步|出閘|出步)[^，,。；]{0,3}(慢|笨|拖後|不快|緩|遲|失地)|慢閘|慢步出'


def flags(text):
    parts = [p.strip() for p in re.split('[，,。；;]', text or '') if p.strip()]
    hard = any(re.search(HARD, p) and not re.search(NOT_HARD, p) for p in parts)
    return {'easy': any(re.search(EASY, p) for p in parts), 'hard': hard,
            'good': any(re.search(GOOD, p) and not re.search(NOT_GOOD, p) for p in parts),
            'bad': any(re.search(BAD, p) for p in parts), 'slow': any(re.search(SLOW, p) for p in parts)}


def _cells(tr):
    return [re.sub(r'\s+', ' ', html.unescape(re.sub('<[^>]+>', ' ', x))).strip()
            for x in re.findall(r'<t[dh][^>]*>(.*?)</t[dh]>', tr, re.S)]


def load(root, until):
    """→ [{day, code, order, field, margin_text, comment, **flags}]；只讀 day <= until 嘅檔。"""
    out = []
    for f in sorted(glob.glob(os.path.join(root, '20??-??-??.html.gz'))):
        day = os.path.basename(f)[:10]
        if day > until:
            continue
        with gzip.open(f, 'rt', encoding='utf-8') as fh:
            page = fh.read()
        group = []
        for tr in re.findall(r'<tr[^>]*>(.*?)</tr>', page, re.S):
            c = _cells(tr)
            m = re.search(r'\(([A-Z]\d{3})\)', c[0]) if len(c) == 10 else None
            if m:
                group.append({'day': day, 'code': m.group(1), 'order': len(group) + 1, 'jockey': c[1], 'gear': c[4],
                              'margin_text': c[5], 'run': c[6], 'time': c[7], 'result': c[8], 'comment': c[9], **flags(c[9])})
            elif group:
                for r in group:
                    r['field'] = len(group)
                out += group
                group = []
        for r in group:
            r['field'] = len(group)
        out += group
    return out


if __name__ == '__main__':
    import collections, random
    R = load('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/hkjc-history/raw/trials', '2024-07-31')
    print(len(R), {k: round(sum(r[k] for r in R) / len(R), 3) for k in ('easy', 'hard', 'good', 'bad', 'slow')},
          'none', round(sum(not any(r[k] for k in ('easy', 'hard', 'good', 'bad', 'slow')) for r in R) / len(R), 3),
          'good&bad', round(sum(r['good'] and r['bad'] for r in R) / len(R), 3))
    miss = collections.Counter(p for r in R if not any(r[k] for k in ('easy', 'hard', 'good', 'bad', 'slow')) for p in re.split('[，,]', r['comment']))
    print(miss.most_common(60))
    random.seed(3)
    for r in random.sample(R, 22):
        print(r['comment'], [k for k in ('easy', 'hard', 'good', 'bad', 'slow') if r[k]])
    print(collections.Counter(r['field'] for r in R).most_common(8))
