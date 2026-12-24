"""評分常數指紋：任何一個加減分改咗都要紅燈（變異測試發現 golden 樣本捉唔到細項常數）。"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import golden_scoring as G  # noqa: E402


def _engine(tmp_path, monkeypatch, source):
    engine = tmp_path / "engine"
    engine.mkdir(exist_ok=True)
    (engine / "scoring.py").write_text(source, encoding="utf-8")
    monkeypatch.setitem(G.PLATFORMS, "au", {"engine": engine, "golden": tmp_path / "golden" / "scoring_golden.json"})


BASE = '''W = {"base": 60.0, "pen": -4.0, "note": "文字"}
STEPS = ((1200, 0.0077), (None, 0.0060))
FLAG = False
_CAP: float = 7.0
LABEL = "純文字"
if FLAG:
    NESTED = 3
def f():
    LOCAL = 9
'''


def test_reports_which_constant_moved(tmp_path, monkeypatch):
    _engine(tmp_path, monkeypatch, BASE)
    assert G.record_constants("au") == 0 and G.verify_constants("au") == []
    for old, new, where in [("-4.0", "-4.4", "W['pen']"), ("0.0077", "0.0085", "STEPS"), ("= False", "= True", "FLAG"),
                            ("7.0", "7.7", "_CAP"), ("NESTED = 3", "NESTED = 4", "NESTED")]:
        _engine(tmp_path, monkeypatch, BASE.replace(old, new))
        out = "\n".join(G.verify_constants("au"))
        assert out.startswith("2 個評分常數變咗") and "骨架" in out and where in out
    _engine(tmp_path, monkeypatch, BASE.replace('"pen": -4.0, ', ""))
    assert "剷走咗" in "\n".join(G.verify_constants("au"))
    _engine(tmp_path, monkeypatch, BASE + 'EXTRA = 1\n')
    assert "（冇） → 1" in "\n".join(G.verify_constants("au"))
    _engine(tmp_path, monkeypatch, BASE.replace("純文字", "改字"))
    assert "LABEL" in "\n".join(G.verify_constants("au"))            # 標籤可以係查表嘅 key，一樣要計


@pytest.mark.parametrize("before,after", [
    ("ACTIVE = NEW", "ACTIVE = LEGACY"),                           # 純引用
    ("X = 1\nX += 2", "X = 1\nX -= 2"),
    ("A, b = 1, 2", "A, b = 1, 3"),
    ("W = {}\nW['a'] = 1", "W = {}\nW['a'] = 2"),
    ("W = {}\nW.update(a=1)", "W = {}\nW.update(a=2)"),
    ("for k in (1, 2):\n    W = k", "for k in (1, 3):\n    W = k"),
    ("class C:\n    CAP = 1", "class C:\n    CAP = 2"),
    ("S = Spec('pace', 0.5, '說明')", "S = Spec('draw', 0.5, '說明')"),
    ("M = {'鼻位': 0.05, '頭位': 0.2}", "M = {'頭位': 0.05, '鼻位': 0.2}"),
    ("M = [('鼻位', 0.05), ('頭位', 0.2)]", "M = [('頭位', 0.05), ('鼻位', 0.2)]"),
    ("W = {'a': 1}\ndel W['a']", "W = {'a': 1}"),
    ("X = 1\nif False:\n    X = 2", "X = 1\nX = 2"),
    ("def f(x, default=60.0):\n    return x", "def f(x, default=66.0):\n    return x"),
    ("def f(*, cap=1):\n    return cap", "def f(*, cap=2):\n    return cap"),
    ("class C:\n    def f(self, cap=1):\n        return cap", "class C:\n    def f(self, cap=2):\n        return cap"),
    ("@scale(1.0)\ndef f():\n    return 1", "@scale(1.1)\ndef f():\n    return 1"),
])
def test_other_ways_to_change_a_value(tmp_path, monkeypatch, before, after):
    _engine(tmp_path, monkeypatch, before)
    G.record_constants("au")
    _engine(tmp_path, monkeypatch, after)
    assert G.verify_constants("au")


def test_docstrings_and_function_bodies_do_not_trip(tmp_path, monkeypatch):
    _engine(tmp_path, monkeypatch, '"""說明一"""\nX = 1\ndef f():\n    return 1')
    G.record_constants("au")
    _engine(tmp_path, monkeypatch, '"""說明二"""\nX = 1  # 註解\ndef f():\n    return 2')
    assert G.verify_constants("au") == []


def test_text_is_the_same_on_every_python(tmp_path, monkeypatch):
    # 呢句 ast.unparse 喺 3.9 同 3.12 出嘅字唔同；骨架要一樣
    _engine(tmp_path, monkeypatch, "D = {k: v for k, v in X.items()}")
    got = G.engine_constants(tmp_path / "engine")
    assert got == {"scoring.py:<骨架>": "26829671bcb8e020"}


def test_only_the_skeleton_decides(tmp_path, monkeypatch):
    # 3.9 將 lambda 寫成「lambda : 60」、3.12 寫「lambda: 60」：文字唔同唔算變
    _engine(tmp_path, monkeypatch, "DEFAULT = lambda: 60")
    G.record_constants("au")
    path = G.constants_path("au")
    saved = json.loads(path.read_text(encoding="utf-8"))
    for text in ("lambda : 60", "lambda: 60"):
        path.write_text(json.dumps({**saved, "scoring.py:DEFAULT": text}), encoding="utf-8")
        assert G.verify_constants("au") == []
    _engine(tmp_path, monkeypatch, "DEFAULT = lambda: 66")
    assert "scoring.py:DEFAULT" in "\n".join(G.verify_constants("au"))


def test_missing_baseline_is_not_green(tmp_path, monkeypatch):
    _engine(tmp_path, monkeypatch, BASE)
    assert "未有常數基準" in G.verify_constants("au")[0]
    assert G.main(["--platform", "au"]) == 1                       # 2 會畀 檢查.sh 當跳過
    G.record_constants("au")
    monkeypatch.setitem(G.PLATFORMS["au"], "golden", G.constants_path("au").with_name("冇呢個.json"))
    monkeypatch.setattr(G, "verify_constants", lambda platform: [])
    assert G.main(["--platform", "au"]) == 1


def test_main_fails_when_only_a_constant_moved(tmp_path, monkeypatch, capsys):
    _engine(tmp_path, monkeypatch, BASE)
    G.record_constants("au")
    monkeypatch.setattr(G, "verify", lambda platform: (0, []))
    assert G.main(["--platform", "au"]) == 0
    _engine(tmp_path, monkeypatch, BASE.replace("60.0", "66.0"))
    assert G.main(["--platform", "au"]) == 1
    assert "W['base']" in capsys.readouterr().out


@pytest.mark.parametrize("platform", ["au", "hkjc"])
def test_live_engine_matches_its_baseline(platform):
    assert G.verify_constants(platform) == []
    assert len(json.loads(G.constants_path(platform).read_text(encoding="utf-8"))) > 300
