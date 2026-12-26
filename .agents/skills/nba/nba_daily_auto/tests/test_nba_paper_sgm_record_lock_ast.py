"""K221 語法樹守衛：紙上 SGM 嘅 record 只可以經 `_record_day_jsonl` 加鎖寫檔，而且超時唔准回字串。"""
import ast
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
ARMS = ('nba_sgm_edge.py', 'nba_sgm_buffer_shadow.py', 'nba_ou_sgm.py', 'nba_ou_sgm_ladbrokes.py')


def _func(tree, name):
    return next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)


def _calls(node):
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call):
            f = sub.func
            yield sub, f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else None


def test_every_arm_record_goes_through_shared_helper_only():
    for file in ARMS:
        record = _func(ast.parse((HERE / file).read_text(encoding='utf-8')), 'record')
        names = [name for _, name in _calls(record)]
        assert names.count('_record_day_jsonl') == 1, file
        for banned in ('flock', '_acquire_lock', '_atomic_rows'):
            assert banned not in names, (file, banned)
        returns = [n.value.value for n in ast.walk(record)
                   if isinstance(n, ast.Return) and isinstance(n.value, ast.Constant)]
        assert 'lock_timeout' not in returns, file


def test_helper_waits_with_record_ceiling_and_raises_on_timeout():
    tree = ast.parse((HERE / 'nba_sgm_edge.py').read_text(encoding='utf-8'))
    helper = _func(tree, '_record_day_jsonl')
    acquire = [call for call, name in _calls(helper) if name == '_acquire_lock']
    assert len(acquire) == 1
    kw = {k.arg: k.value for k in acquire[0].keywords}
    assert isinstance(kw.get('timeout'), ast.Name) and kw['timeout'].id == 'RECORD_LOCK_WAIT_S'
    assert any(isinstance(n, ast.Raise) for n in ast.walk(helper))
    assert not any(isinstance(n, ast.Return) and isinstance(n.value, ast.Constant) and n.value.value == 'lock_timeout'
                   for n in ast.walk(helper))
