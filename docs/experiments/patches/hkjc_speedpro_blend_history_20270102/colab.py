"""EXP-20270102-24（D37）Colab：現役 TabICL 補計歷史賽日前三機率。輸入全部喺 /content。

同正式每晚一樣：逐個賽日各自 fresh fit（同一三份訓練表、random_state=0、n_estimators=2、同一 `feats`）再預測；
之後再 fit＋預測一次，逐位一樣先寫結果。唔重訓任何比重、唔讀賽果。
"""
import hashlib
import importlib.util
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path('/content')
# 由 hkjc_tabicl_frozen.json 抄落嚟；judge.py 會用本機凍結檔再核一次
CLOUD_SHA = 'e14ef706b419f6b4fb42da618bc631131a039ed76e1f01fde22b987033573ed6'
TRAIN_SHA = ['f72d308366bd58874aaa31bba0e92033d2c49fdcdfc7b3d9e7701b8ef3c0fff1',
             '2bf188ed0be972a5fcfed95359b22e69abd8a9488c57a339beffd0c6dbd7ab4c',
             '9a16518ddb1996978671ca2b568be67180dff04d4f6d48926092d742558f3601']
MODEL = {'name': 'TabICLv2', 'random_state': 0, 'n_estimators': 2}


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def main():
    cloud_path = ROOT / 'hkjc_tabicl_cloud.py'
    train_paths = [ROOT / f'features_{i}.csv' for i in range(3)]
    pack = ROOT / 'd37_features.csv'
    if sha256(cloud_path) != CLOUD_SHA or [sha256(p) for p in train_paths] != TRAIN_SHA:
        raise ValueError('雲端檔或者訓練表唔係現役版本')
    spec = importlib.util.spec_from_file_location('hkjc_tabicl_cloud', cloud_path)
    cloud = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cloud)                      # 用正式嗰份 feats，唔自己抄
    from tabicl import TabICLClassifier

    train = pd.concat([pd.read_csv(p) for p in train_paths], ignore_index=True)
    current = pd.read_csv(pack)
    if list(current.columns) != [c for c in train.columns if c != 'pos']:
        raise ValueError('包欄位同訓練表唔一樣')
    if not train['date'].between('2020-09-01', '2024-07-31').all():
        raise ValueError('訓練表超出 dev 期')
    X, y = cloud.feats(train), (train.pos <= 3).astype(int).to_numpy()

    def predict(day):
        model = TabICLClassifier(random_state=MODEL['random_state'], n_estimators=MODEL['n_estimators'])
        model.fit(X, y)
        return model.predict_proba(cloud.feats(day))[:, 1]

    parts = []
    for date, day in current.groupby('date', sort=True):
        day = day.reset_index(drop=True)                 # 同正式一樣：一個賽日一份
        p1, p2 = predict(day), predict(day)
        if not np.array_equal(p1, p2):
            raise ValueError(f'{date}：重複預測唔一樣')
        if not np.isfinite(p1).all() or (p1 < 0).any() or (p1 > 1).any():
            raise ValueError(f'{date}：機率無效')
        out = day[['date', 'race', 'n']].copy()
        out['p'] = p1
        parts.append(out)
        print(date, len(day), flush=True)
    pd.concat(parts, ignore_index=True).to_csv(ROOT / 'pred.csv', index=False)
    import tabicl
    meta = {'script_sha256': sha256(__file__), 'cloud_sha256': CLOUD_SHA, 'training_sha256': TRAIN_SHA,
            'input_sha256': sha256(pack), 'output_sha256': sha256(ROOT / 'pred.csv'), 'model': MODEL,
            'meetings': len(parts), 'repeat_identical': True, 'tabicl_version': getattr(tabicl, '__version__', '')}
    (ROOT / 'pred_meta.json').write_text(json.dumps(meta, sort_keys=True), encoding='utf-8')


if __name__ == '__main__':
    main()
