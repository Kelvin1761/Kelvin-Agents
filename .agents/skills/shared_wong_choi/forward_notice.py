"""四個 forward tracker 共用嘅通知口徑。只分類已判結果；未知結果留畀人核對。"""


import json
from pathlib import Path


REGISTERED_VERDICTS = ('PASS', 'NO_PASS', 'UNDETERMINED')


def registered_judgment(root, domain, aid, manifest):
    """只讀已封存嘅家族結果，核對家族版本同 arm。缺檔代表未判。"""
    family = manifest.get('family_id')
    if not family:
        return None
    path = Path(root) / 'learning/forward' / domain / (family + '.verdict.json')
    try:
        if path.is_symlink():
            raise ValueError('unexpected verdict symlink')
        frozen = json.loads(path.read_text())
        if (frozen['state'] != 'evaluated' or frozen['family_id'] != family
                or frozen['family_sha256'] != manifest['family_digest']
                or frozen['evaluations'][aid]['verdict'] not in REGISTERED_VERDICTS):
            raise ValueError('family or arm verdict mismatch')
        return frozen
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return {'state': 'error', 'detail': f'凍結證據讀唔到：{exc}'}


def quiet_verdict(verdict, note=""):
    if "請用同版本歷史資料重跑" in note:
        return False
    text = str(verdict or '').strip()
    return text in {
        'FAIL', 'NO_PASS', 'REJECT', 'REJECTED', 'NOT_PROVEN', 'CONTINUE_TO_600', 'UNDECIDED',
        'retain_experimental_live', 'keep', '留低', '續跑', '唔上線', '保留', '保留試上線',
        '未分到', '未證實', 'SGM 揀腿唔改', '盈利冇分別', '蝕緊', '唔值得', '價差唔係訊號', '❌ 冇 edge',
    } or text.startswith(('維持', '未分到，維持現狀', '未證實（', '未分到好壞', '撤回門檻未達',
                          '繼續監察', '未有證據', 'REJECT（', '❌ 未過', '➡️ 繼續', '➡️ 中期只報'))


def short_message(message):
    """保留已凍結數字同決定，舊待發長文最多五行。"""
    lines = [line.strip() for line in message.splitlines() if line.strip()]
    if len(lines) > 5:
        lines = [line.replace("剔走有爭議賽果：", "剔爭議：") for line in lines]
        if len(lines) > 5 and lines[3].startswith("剔爭議："):
            lines[2:4] = ["；".join(lines[2:4])]
        if len(lines) > 5:
            lines[4:] = [' '.join(lines[4:])]
    return '\n'.join(lines)
