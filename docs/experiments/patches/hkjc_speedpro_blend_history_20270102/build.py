#!/usr/bin/env python3
"""EXP-20270102-24：用賽前封存輸入砌 Colab 特徵包（D37）。全部唯讀資料根，只寫 --out。

    build.py parity --root <HK_Racing> [--meeting 2026-12-23_ShaTin ...]   # 12-23 起幾個賽日逐匹比特徵同引擎分
    build.py pack   --root <HK_Racing> --out <資料根以外>                    # 2026-10-14～12-20
    build.py job    --pack <pack 資料夾> --out job.json

特徵一律由 `hkjc_tabicl_paper.prepare`（正式 hkjc_model_blend_live 用嗰個）計；輸入係首場開跑前最後一份封存快照嘅
Logic 同排位表，加截點核實過嘅往績快取同報名表。賽果、今場賠率永遠唔入包；上仗賠率欄未有 Kelvin 明文批就停。
報名表（HKJC_Entries）2026-11-17 先開始抓（EXP-20261117-04）；之前嘅賽日用快照排位表場號，要連續兼同最終場數一樣
（prepare 只用報名表對場次 1..N，唔入特徵）。
只有 `Ineligible`（賽日唔合資格）會列原因剔走；外置碟離線、快照壞、JSON 壞、I/O 錯一律停。
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import functools
import hashlib
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
for p in ('.agents/scripts', '.agents/skills/hkjc_racing/hkjc_daily_auto',
          '.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts', '.agents/skills/shared_wong_choi', ''):
    sys.path.insert(0, str(REPO / p))
import colab_job  # noqa: E402  上傳閘同一份名單
import hkjc_model_blend_live as live  # noqa: E402
import hkjc_shadow_monitor as monitor  # noqa: E402
from hkjc_racing_engine import model_blend as B  # noqa: E402

paper = live.paper
START, END = colab_job.D37_START, colab_job.D37_END
SEALED_FROM = dt.date(2026, 12, 23)
FORBIDDEN = paper.RESULT_NAMES | {'owner', '馬主', 'account', '帳戶'}


class Ineligible(Exception):
    """賽日唔合資格（截點、缺料）：列原因剔走。其他錯誤唔係呢類，一律停。"""


def prerace_snapshot(meeting: Path):
    """同 monitor._prerace_snapshot；只有「冇首場時間／冇首場前快照」當唔合資格，離線、壞快照、雜湊唔對照拋。"""
    post = monitor._first_post_time(meeting)
    if post is None:
        for card in meeting.glob('* Race * 排位表.md'):          # 上游會吞 OSError 回 None：自己讀一次，I/O 錯就拋，唔可以當唔合格
            card.read_bytes()
        raise Ineligible('冇首場開跑時間')
    try:
        snap, manifest = monitor._prerace_snapshot(meeting)
    except RuntimeError as exc:
        if type(exc) is RuntimeError and str(exc).startswith('no prediction snapshot before first post'):
            raise Ineligible('冇首場前封存快照') from exc
        raise
    return snap, manifest, post


def stop_if_unapproved():
    """現役輸入有未批欄（上仗賠率、含賠率嘅 raw）就停，唔會自己拎走或者填空（拎走 = 唔再係現役模型）。"""
    frozen = json.loads(paper.FROZEN.read_text())
    cols = frozen['input_columns']
    if frozen.get('feature_version'):
        raise SystemExit('現役係研究版 F2，唔係 D37 講嘅模型，停')
    bad = [c for c in cols if c not in colab_job.D37_COLUMNS and c not in colab_job.D37_PRICE_APPROVED]
    if bad:
        raise SystemExit('停：現役新模型輸入有 D37 未批嘅欄：' + '、'.join(bad)
                         + '。x_l*_odds＝上仗官方獨贏賠率；raw 含 market_history_delta（上仗 log 賠率）。'
                           '要 Kelvin 明文批先可以加入 colab_job.D37_PRICE_APPROVED。')
    if set(cols) & FORBIDDEN:
        raise SystemExit('停：輸入有賽果／馬主／帳戶欄')
    return frozen


def meetings(root: Path, lo: dt.date, hi: dt.date):
    out = []
    for m in sorted(root.glob('20??-??-??_*')):
        try:
            day = dt.date.fromisoformat(m.name[:10])
        except ValueError:
            continue
        if m.is_dir() and lo <= day <= hi:
            out.append(m)
    return out


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


EXTRA_PROFILES: Path | None = None
BORROW_ONLY = False  # parity --borrow：自己快取排最後，證明借返嚟嘅往績都砌到一模一樣嘅特徵


@functools.lru_cache(maxsize=None)
def card_ids(meeting: Path) -> frozenset:
    return frozenset(x for p in meeting.glob('* Race * 排位表.md') for x in re.findall(r'HK_\d{4}_[A-Z]\d+', p.read_text(encoding='utf-8')))


def ran_between(meeting: Path, since: str, ident: str) -> bool:
    return any(ident in card_ids(m) for m in meetings(meeting.parent, dt.date.fromisoformat(since), dt.date.max)
               if m.name[:10] < meeting.name[:10])


def other_caches(meeting: Path):
    """其他賽日往績快取：之後嘅由近到遠，再到之前嘅由近到遠；壞 JSON 照拋。"""
    days = sorted((m for m in meetings(meeting.parent, START, dt.date.max) if m != meeting
                   and (m / '.hkjc_cache/profile_cache.json').is_file()), key=lambda m: m.name)
    later = [m for m in days if m.name[:10] > meeting.name[:10]]
    earlier = [m for m in reversed(days) if m.name[:10] < meeting.name[:10]]
    for m in later:
        yield m.name[:10], json.loads((m / '.hkjc_cache/profile_cache.json').read_text(encoding='utf-8'))
    if EXTRA_PROFILES:                                           # 事後重抓嘅馬會公開往績頁（全份，一樣剪到當日之前）
        yield '9999-12-31', json.loads(EXTRA_PROFILES.read_text(encoding='utf-8'))
    for m in earlier:
        yield m.name[:10], json.loads((m / '.hkjc_cache/profile_cache.json').read_text(encoding='utf-8'))


def stage(meeting: Path, work: Path):
    """→ (暫存賽日資料夾, 證明)；截點唔合格拋 Ineligible（原因）；壞檔／離線照拋其他錯誤。"""
    snap, manifest, post = prerace_snapshot(meeting)          # 首場前最後一份，Logic 雜湊已核
    created = dt.datetime.fromisoformat(manifest['created_at'])
    if created >= post:
        raise Ineligible('快照唔係首場開跑前')
    hashes = {r['name']: r['sha256'] for r in manifest['files']}
    picked = sorted([*snap.glob('Race_*_Logic.json'), *snap.glob('* Race * 排位表.md')])
    if not picked or any(p.name not in hashes for p in picked):
        raise Ineligible('快照冇 Logic／排位表，或者冇登記雜湊')
    if bad := [p.name for p in picked if hashes[p.name] != sha(p)]:
        raise RuntimeError(f'{meeting.name}：快照檔雜湊唔對（壞快照）：{bad[:3]}')
    profile = meeting / '.hkjc_cache/profile_cache.json'
    if not profile.is_file():
        raise Ineligible('冇往績快取')
    # 賽日後多數會刷新幾匹馬，所以唔靠檔案時間：逐行剪走當日或之後嘅往績（舊賽事行唔會再變；prepare 只用 entries）。
    # 剪得啱唔啱由 parity 對 12-23 起嘅封存特徵逐匹證實。
    day = meeting.name[:10]
    cache = json.loads(profile.read_text(encoding='utf-8'))      # 壞 JSON = 停（load_profiles 會靜靜返 {}）
    # 場次自己嘅快取只係當日有重抓嘅馬；冇嘅馬由之後最近嗰個賽日嘅快取補（舊賽事行一樣），再冇先用之前嘅。
    own = [(day, cache)]
    sources = [*other_caches(meeting), *own] if BORROW_ONLY else [*own, *other_caches(meeting)]
    cache, cut, borrowed = {}, 0, 0
    for source_day, other in sources:
        for ident, value in other.items():
            if ident in cache:
                continue
            data = (value or {}).get('data') or {}
            rows = data.get('entries') or []
            # 海外行日期係 29/09/24 格式：非清理路徑唔讀，清理路徑會讀，所以用正式解析再核；兩個都讀唔到就剪
            kept = [e for e in rows if (d := paper._entry_date(e) or str(paper._profile_entry_date(e.get('date')) or '')) and d < day]
            if source_day < day and (not rows or ran_between(meeting, source_day, ident)):
                continue                                         # 舊快取之後再跑過＝會漏仗，唔准用
            cache[ident] = {**value, 'data': {**data, 'entries': kept}}
            cut += len(rows) - len(kept)
            borrowed += source_day != day
    entries = [p for p in sorted((meeting.parent / 'HKJC_Entries').glob(day + '_*.json'))
               if dt.datetime.fromtimestamp(p.stat().st_mtime, dt.timezone.utc) < post]
    staged = work / 'HK' / meeting.name
    (staged / '.hkjc_cache').mkdir(parents=True)
    (work / 'HK' / 'HKJC_Entries').mkdir(exist_ok=True)
    if entries:
        shutil.copy2(entries[-1], work / 'HK' / 'HKJC_Entries' / entries[-1].name)
        source = 'HKJC_Entries/' + entries[-1].name
    else:
        # 11-17 前未有報名表快照：用快照排位表場號，要由 1 連續，而且同賽日資料夾最終排位表場數一樣（快照漏場就剔走）
        race_no = lambda ps: sorted(int(re.search(r'Race (\d+) 排位表', p.name)[1]) for p in ps)
        nums = race_no(p for p in picked if p.name.endswith('排位表.md'))
        if nums != list(range(1, len(nums) + 1)) or nums != race_no(meeting.glob('* Race * 排位表.md')):
            raise Ineligible('快照排位表場次唔齊')
        (work / 'HK' / 'HKJC_Entries' / f'{day}_snapshot-cards.json').write_text(
            json.dumps({'date': day, 'races': [{'no': n} for n in nums]}), encoding='utf-8')
        source = 'snapshot cards'
    for p in picked:
        shutil.copy2(p, staged / p.name)
    (staged / '.hkjc_cache/profile_cache.json').write_text(json.dumps(cache, ensure_ascii=False), encoding='utf-8')
    return staged, {'snapshot': str(snap), 'snapshot_name': snap.name, 'snapshot_created': created.isoformat(),
                    'first_post': post.isoformat(),
                    'logic_sha256': {p.name: hashes[p.name] for p in picked if p.name.endswith('_Logic.json')},
                    'race_list': source, 'profile_rows_cut': cut, 'profiles_borrowed': borrowed}


def prepared(meeting: Path, work: Path):
    """→ (prepare manifest, 證明, CSV 行)；唔合格拋 Ineligible；壞 JSON、I/O 照拋。"""
    staged, proof = stage(meeting, work)
    try:
        manifest = paper.prepare(staged, work / 'out')
    except json.JSONDecodeError:
        raise
    except ValueError as exc:                                    # prepare 嘅資料核對（場次、馬匹、負磅……）
        raise Ineligible(f'prepare：{exc}') from exc
    text = (work / 'out' / 'prerace.csv').read_text(encoding='utf-8').splitlines()
    return manifest, proof, text


def market_rows(staged_logic_dir: Path) -> int:
    n = 0
    for p in staged_logic_dir.glob('Race_*_Logic.json'):
        n += sum(abs(float((h.get('python_auto') or {}).get('market_history_delta') or 0)) > 1e-9
                 for h in (json.loads(p.read_text())['horses'] or {}).values() if isinstance(h, dict))
    return n


def cmd_pack(a):
    global EXTRA_PROFILES
    EXTRA_PROFILES = a.extra_profiles
    frozen = stop_if_unapproved()
    out = a.out.resolve()
    if a.root.resolve() in out.parents or out == a.root.resolve() or (Path.home() / 'WongChoiData').resolve() in out.parents:
        raise SystemExit('--out 唔可以喺資料根入面')
    out.mkdir(parents=True, exist_ok=False)
    header, rows, book, excluded = None, [], {}, []
    for m in meetings(a.root, START, END):
        with tempfile.TemporaryDirectory(prefix='d37-') as t:
            try:
                manifest, proof, text = prepared(m, Path(t))
                proof['market_history_horses'] = market_rows(Path(t) / 'HK' / m.name)
            except Ineligible as exc:                            # 離線、壞檔、I/O 唔會去到呢度：照拋、停
                excluded.append({'meeting': m.name, 'reason': str(exc)})
                print('  剔走', m.name, exc)
                continue
        if text[0].split(',') != frozen['input_columns']:
            raise SystemExit(f'{m.name}：欄位同現役唔一樣')
        header = header or text[0]
        rows += text[1:]
        book[m.name] = {**proof, 'prepare': manifest, 'rows': len(text) - 1}
        print(f'  {m.name} {len(manifest["races"])} 場 {len(text) - 1} 匹；上仗賠率組件有郁 {proof["market_history_horses"]} 匹')
    if not rows:
        raise SystemExit('冇合格賽日')
    pack = out / colab_job.D37_PACK_NAME
    pack.write_text(header + '\n' + '\n'.join(rows) + '\n', encoding='utf-8')
    doc = {'experiment': colab_job.D37_EXPERIMENT, 'pack_sha256': sha(pack), 'frozen_sha256': sha(paper.FROZEN),
           'meetings': book, 'excluded': excluded}
    (out / 'pack_manifest.json').write_text(json.dumps(doc, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    print(f'\n{len(book)} 個賽日、{sum(len(v["prepare"]["races"]) for v in book.values())} 場、{len(rows)} 匹；剔走 {len(excluded)} 個賽日')
    print('包指紋（覆核後填入 colab_job.D37_PACK_SHA256）：', doc['pack_sha256'])
    print('colab.py 指紋（填入 D37_SCRIPT_SHA256）：', sha(Path(__file__).with_name('colab.py')))


def cmd_parity(a):
    global BORROW_ONLY, EXTRA_PROFILES
    EXTRA_PROFILES = a.extra_profiles
    BORROW_ONLY = a.borrow
    """逐匹比：重砌嘅特徵 vs 正式當晚上傳嗰份（Model_Blend.json 記住個雜湊）；指紋 vs 封存。唔需要上傳。"""
    picked = [a.root / m for m in a.meeting] if a.meeting else [
        m for m in meetings(a.root, SEALED_FROM, dt.date.today()) if (m / B.FILE_NAME).is_file()][:a.limit]
    ok = bool(picked)
    for m in picked:
        sealed = json.loads((m / B.FILE_NAME).read_text())
        with tempfile.TemporaryDirectory(prefix='d37p-') as t:
            try:
                manifest, proof, text = prepared(m, Path(t))
            except Ineligible as exc:
                print(f'{m.name}：重砌唔到 {exc}')
                ok = False
                continue
            logic = {r: json.loads((Path(t) / 'HK' / m.name / f'Race_{r}_Logic.json').read_text())['horses'] for r in manifest['races']}
        same = manifest['prerace_sha256'] == sealed['input_sha256']
        fp = [(r, n) for r, race in sealed['races'].items() for n, h in race['horses'].items()
              if n not in logic.get(r, {}) or B.fingerprint(logic[r][n]) != h['fingerprint']]
        print(f'{m.name}：特徵雜湊{"一樣" if same else "唔同"}；借用往績 {proof["profiles_borrowed"]} 匹；指紋唔同 {len(fp)} 匹 {fp[:5]}')
        if not same:
            ok = False
            live_csv = paper.DEFAULT_TRAIN / 'uploads' / sealed['input_sha256'] / 'prerace.csv'
            if live_csv.is_file():
                with live_csv.open(encoding='utf-8', newline='') as f:
                    diff(list(csv.DictReader(text)), list(csv.DictReader(f)))
            else:
                print('  搵唔到當晚上傳嗰份 CSV（外置碟未插？），逐匹比唔到')
        ok &= not fp
    print('parity：' + ('通過' if ok else '唔通過'))
    return 0 if ok else 1


def diff(mine, theirs):
    key = lambda r: (r['race'], r['n'])
    a, b = {key(r): r for r in mine}, {key(r): r for r in theirs}
    if set(a) != set(b):
        print('  馬匹唔同：', sorted(set(a) ^ set(b))[:10])
    def close(x, y):
        try:
            return bool(x and y) and abs(float(x) - float(y)) <= 1e-9
        except ValueError:                                       # 例如 date 欄：非數字就只比字面
            return False
    bad = []
    for k in sorted(set(a) & set(b)):
        for c in a[k]:
            x, y = a[k][c], b[k].get(c)
            if x != y and not close(x, y):
                bad.append((k, c, x, y))
    print(f'  {len(bad)} 格唔同（raw＝引擎分）：', bad[:20])


def cmd_job(a):
    stop_if_unapproved()
    a.pack = a.pack.resolve()                                    # job.json 要絕對路徑：launchd 喺其他工作目錄跑
    pack = a.pack / colab_job.D37_PACK_NAME
    doc = json.loads((a.pack / 'pack_manifest.json').read_text())
    if sha(pack) != doc['pack_sha256'] or sha(paper.FROZEN) != doc['frozen_sha256']:
        raise SystemExit('包或者凍結模型同打包嗰陣唔一樣')
    job = {'script': str(Path(__file__).with_name('colab.py')),
           'input': [*(str(paper.DEFAULT_TRAIN / f'features_{i}.csv') for i in range(3)), str(paper.CLOUD), str(pack)],
           'gpu': 'T4', 'timeout': 7200, 'pip': ['tabicl==2.2.1'],
           'output': ['/content/pred.csv', '/content/pred_meta.json']}
    a.out.write_text(json.dumps(job, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    print('寫咗', a.out, '；入隊標題一定要以', colab_job.D37_EXPERIMENT, '開頭')


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('pack'); p.add_argument('--root', type=Path, required=True); p.add_argument('--out', type=Path, required=True)
    p.add_argument('--extra-profiles', type=Path)
    p = sub.add_parser('parity'); p.add_argument('--root', type=Path, required=True)
    p.add_argument('--meeting', action='append', default=[]); p.add_argument('--limit', type=int, default=3)
    p.add_argument('--extra-profiles', type=Path)
    p.add_argument('--borrow', action='store_true', help='先借其他賽日快取，冇先用自己，證明特徵一樣')
    p = sub.add_parser('job'); p.add_argument('--pack', type=Path, required=True); p.add_argument('--out', type=Path, required=True)
    a = ap.parse_args(argv)
    return {'pack': cmd_pack, 'parity': cmd_parity, 'job': cmd_job}[a.cmd](a) or 0


if __name__ == '__main__':
    raise SystemExit(main())
