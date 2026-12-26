#!/usr/bin/env python3
"""發佈前檢查公開檔，唔輸出私人內容。"""
import json
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from generate_static import _public_roi, load_snapshot


def check_value(value):
    """同生成器用同一份定義：再過濾一次都一樣，先算乾淨。"""
    if _public_roi(value) != value:
        raise ValueError('有私人投注欄位')


def check_dist(root):
    root = Path(root)
    for path in root.rglob('*'):
        if not path.is_file() or path.suffix.lower() not in {'.json', '.html'}:
            continue
        rel = path.relative_to(root)
        if path.suffix.lower() == '.json':
            if not (str(rel) in {'dashboard-data.json', 'deploy-manifest.json'} or
                    len(rel.parts) == 2 and rel.parts[0] == 'analysis'):
                raise ValueError(f'非預期 JSON：{rel}')
            data = load_snapshot(path)
            check_value(data)
        else:
            text = path.read_text(encoding='utf-8')
            matches = list(re.finditer(r'\b(?:const|let|var)\s+DASHBOARD_DATA\s*=\s*', text))
            if len(matches) != 1:
                raise ValueError(f'HTML 資料區數目錯誤：{rel}')
            value, _ = json.JSONDecoder().raw_decode(text[matches[0].end():])
            # 同 JSON 使用相同解包方法，避免壓縮內容漏檢。
            with tempfile.TemporaryDirectory(prefix='wc-privacy-') as tmp:
                snapshot = Path(tmp) / 'snapshot.json'
                snapshot.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
                check_value(load_snapshot(snapshot))


if __name__ == '__main__':
    try:
        check_dist(sys.argv[1])
    except (ValueError, OSError, IndexError) as exc:
        print(f'❌ 發佈私隱檢查失敗：{exc}', file=sys.stderr)
        sys.exit(1)
    print('✅ 發佈私隱檢查通過')
