"""收據式（K187）一致性：同一份收據，所有「正式排名」讀者講同一個次序；所有純引擎讀者講原本次序。

正式：dashboard parser、`au_betting.official_top_two`、`top_picks_snapshot`、`official_prediction_rows`（覆盤）、
`blend_receipt.official_picks`／`board`。純引擎：Analysis.md、`au_betting.top_two`、`load_prediction_rows`。
"""
import datetime as dt
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

HERE = Path(__file__).resolve().parent
SKILLS = HERE.parents[2]
REPO = SKILLS.parents[1]
for item in (HERE.parent, SKILLS / "shared_racing/tests", SKILLS / "shared_racing/scripts",
             SKILLS / "shared_racing/race_reflector/scripts", REPO / "Horse_Racing_Dashboard/backend"):
    if str(item) not in sys.path:
        sys.path.insert(0, str(item))
import au_betting as B  # noqa: E402
import au_daily_schedule as S  # noqa: E402
import blend_fixture as X  # noqa: E402
import unified_reflector_core as core  # noqa: E402

R = X.R
NOW = dt.datetime(2026, 12, 26, 22, tzinfo=dt.timezone.utc)
OFFICIAL = [4, 3, 2, 1]          # blend_fixture 預設機率令名次倒轉
ENGINE = [1, 2, 3, 4]


@pytest.fixture
def folder(tmp_path):
    path = tmp_path / "2026-12-27 Randwick Race 1-1"
    X.blended_meeting(path, now=NOW, start=NOW + dt.timedelta(hours=3))
    return path


def _dashboard(folder):
    from services.parser_au import TopPick, _apply_au_model_blend
    lg = X.logic(1)
    horses = [SimpleNamespace(horse_number=int(n), horse_name=h["horse_name"], ability_score=round(h["python_auto"]["ability_score"], 1),
                              rank=h["python_auto"]["rank"], final_grade=h["python_auto"]["grade"], score_overlays=None,
                              analysis_summary=None, engine_ability_score=None, engine_rank=None)
              for n, h in lg["horses"].items()]
    picks = [TopPick(rank=i, rank_label="", horse_number=n, horse_name=f"H{n}", grade="B") for i, n in enumerate(ENGINE[:3], 1)]
    chip, picks = _apply_au_model_blend(horses, picks, folder, 1)
    return chip, horses, picks


def test_every_official_reader_agrees(folder):
    assert [n for _r, n, _nm in R.official_picks(folder, 1)] == OFFICIAL
    board = R.board(folder, 1)
    assert sorted(board, key=lambda n: board[n]["rank"]) == [str(n) for n in OFFICIAL]
    assert [n for n, _nm in B.official_top_two(folder, 1)] == OFFICIAL[:2]
    assert [n for _r, n, _nm in S.top_picks_snapshot(folder)[1]] == OFFICIAL[:3]
    review = core.official_prediction_rows(folder, "au")[1]
    assert [int(r["horse_no"]) for r in review] == OFFICIAL
    assert [int(r["engine_rank"]) for r in review] == [ENGINE.index(n) + 1 for n in OFFICIAL]
    chip, horses, picks = _dashboard(folder)
    assert chip["label"] == R.CHIP == "試上線・forward 監察中"
    assert "報告內文係原有模型分析" in chip["tooltip"] and chip["tooltip"] == R.TOOLTIP
    assert [h.horse_number for h in horses] == OFFICIAL and [p.horse_number for p in picks] == OFFICIAL[:3]
    official = R.official(folder, 1)
    for h in horses:                                       # 分數、grade 同收據一樣；原有分留低
        assert h.ability_score == round(official.score[str(h.horse_number)], 1)
        assert h.final_grade == board[str(h.horse_number)]["grade"]
        assert h.engine_rank == h.horse_number
        assert h.analysis_summary["tags"] and any("試上線" in t["label"] for v in h.analysis_summary["tags"].values() for t in v)


def test_every_pure_reader_stays_on_the_engine(folder):
    assert "| 1 | 1 | H1 |" in (folder / "Race_1_Auto_Analysis.md").read_text(encoding="utf-8")
    assert [n for n, _nm in B.top_two(folder, 1)] == ENGINE[:2]
    pure = core.load_prediction_rows(folder, "au")[1]
    assert [int(r["horse_no"]) for r in sorted(pure, key=lambda r: -float(r["ability_score"]))] == ENGINE
    assert {int(r["horse_no"]): float(r["ability_score"]) for r in pure} == dict(zip(ENGINE, X.SCORES))
    assert not any(k.startswith("model_blend_") or k.startswith("engine_") for r in pure for k in r)


def test_withdrawn_receipt_sends_every_reader_back_to_the_engine(folder):
    assert R.withdraw(folder, 1)
    assert R.official_picks(folder, 1) is None and R.board(folder, 1) is None
    assert [n for n, _nm in B.official_top_two(folder, 1)] == ENGINE[:2]
    assert [n for _r, n, _nm in S.top_picks_snapshot(folder)[1]] == ENGINE[:3]
    assert core.official_prediction_rows(folder, "au") == core.load_prediction_rows(folder, "au")
    chip, horses, picks = _dashboard(folder)
    assert chip is None and [h.horse_number for h in horses] == ENGINE and [p.horse_number for p in picks] == ENGINE[:3]


OFFICIAL_READERS = {   # 登記：AU 正式 production 目錄入面准讀收據嘅檔（§4b 名單）；名單外照純引擎
    "au_daily_auto/au_daily_schedule.py", "au_daily_auto/au_model_blend_live.py", "au_daily_auto/au_model_blend_forward.py",
    "au_daily_auto/au_betting.py", "au_daily_auto/au_research_evidence.py", "au_daily_auto/au_race_versions.py",
    "au_daily_auto/au_blend_usage.py",   # 唯讀用量統計（I436），唔出排名
}


def test_only_registered_production_files_read_receipts():
    """只掃正式 production 目錄（唔掃 tests、docs、patches）；字串搵到先算，寧願漏報唔誤報。"""
    au = SKILLS / "au_racing"
    files = [*sorted((au / "au_daily_auto").glob("*.py")), *sorted((au / "au_wong_choi_auto/scripts").glob("*.py"))]
    readers = {p.relative_to(au).as_posix() for p in files if "blend_receipt" in p.read_text(encoding="utf-8", errors="replace")}
    assert readers <= OFFICIAL_READERS, sorted(readers - OFFICIAL_READERS)


def test_engine_and_orchestrator_never_write_blend_fields():
    scripts = SKILLS / "au_racing/au_wong_choi_auto/scripts"
    for path in [scripts / "au_auto_orchestrator.py", *sorted((scripts / "au_racing_engine").glob("*.py"))]:
        if path.name == "model_blend.py":
            continue      # 舊引擎內混合；要 git rm（見交付說明），唔喺 import 路徑
        text = path.read_text(encoding="utf-8")
        assert "model_blend" not in text and "blend_receipt" not in text, path.name


def test_dashboard_refuses_a_report_from_another_engine_version(folder):
    """報告一位小數分同收據純引擎分唔夾（例如重評分後收據未更新）→ 唔套混合，chip 都唔出。"""
    from services.parser_au import _apply_au_model_blend
    horse = SimpleNamespace(horse_number=1, horse_name="H1", ability_score=67.0, rank=1, final_grade="A",
                            score_overlays=None, analysis_summary=None, engine_ability_score=None, engine_rank=None)
    others = [SimpleNamespace(horse_number=n, horse_name=f"H{n}", ability_score=s, rank=n, final_grade="B", score_overlays=None,
                              analysis_summary=None, engine_ability_score=None, engine_rank=None)
              for n, s in ((2, 62.5), (3, 58.0), (4, 50.0))]
    chip, picks = _apply_au_model_blend([horse, *others], None, folder, 1)
    assert chip is None and picks is None and horse.rank == 1 and horse.ability_score == 67.0


def test_legacy_snapshot_validation_uses_official_blend(folder):
    import hashlib
    import json
    from au_research_evidence import PROJECTION_NAME, validate_snapshot_projection
    from shared_wong_choi.domain_evidence import legacy_scoring_recommendations
    (folder / 'Meeting_Auto_Scoring.csv').write_bytes((folder / 'Race_1_Auto_Scoring.csv').read_bytes())
    digest = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
    logic = folder / 'Race_1_Logic.json'
    (folder / PROJECTION_NAME).write_text(json.dumps({'logic_files': [{'name': logic.name, 'sha256': digest(logic), 'horses': {}}], 'market': {'artifact': None}}))
    (folder / 'manifest.json').write_text(json.dumps({'files': [{'name': p.name, 'sha256': digest(p)} for p in folder.iterdir()]}))
    pure = legacy_scoring_recommendations(folder)
    official = R.scoring_recommendations(folder, legacy=True)
    assert len(official) == 8 and next(x for x in official if x['rank'] == 1)['selection_id'] == '4'
    assert validate_snapshot_projection(folder, official) == [1]
    with pytest.raises(ValueError, match='ranking differs'):
        validate_snapshot_projection(folder, pure)


def test_strict_quote_uses_published_snapshot_ranking(folder, monkeypatch, tmp_path):
    published = tmp_path / 'published'
    published.mkdir()
    (published / 'Race_1_Auto_Analysis.md').write_text((folder / 'Race_1_Auto_Analysis.md').read_text())
    monkeypatch.setattr(B, '_published_top_two', lambda f, r: B.top_two(published, r))
    monkeypatch.setattr(B, 'odds_at', lambda *a, **k: ('time', {1: [5, 3], 2: [5, 3], 3: [5, 3], 4: [5, 3]}))
    assert [p[0] for p in B._race_quote(folder, 1, 'first', strict=True)[2]] == ENGINE[:2]
    assert [p[0] for p in B._race_quote(folder, 1, 'first')[2]] == OFFICIAL[:2]


def test_sealed_official_orders_dst_by_manifest(folder, monkeypatch):
    import json
    from types import SimpleNamespace
    root = folder / '_prediction_snapshots'
    for name, timestamp, value in [('0255', '2026-04-05T02:55:00+11:00', 'early'),
                                   ('0205', '2026-04-05T02:05:00+10:00', 'late')]:
        snap = root / name
        snap.mkdir(parents=True)
        (snap / 'Race_1_Blend_Receipt.json').write_text(value)
        (snap / 'manifest.json').write_text(json.dumps({'created_at': timestamp, 'files': [{'name': 'Race_1_Logic.json'}]}))
    monkeypatch.setattr(S.blend_receipt, 'official', lambda snapshot, race, **kw: SimpleNamespace(receipt_sha256=(snapshot / 'Race_1_Blend_Receipt.json').read_text()))
    assert S._sealed_official(folder, 1) == 'late'


def test_published_pointer_verified_and_missing_falls_back(folder, monkeypatch, tmp_path):
    import hashlib
    import json
    import au_race_versions as versions
    index_path = tmp_path / 'index.sqlite'
    monkeypatch.setattr(versions, 'INDEX_PATH', index_path)
    assert B._published_top_two(folder, 1) is None
    index = versions.RaceVersions(index_path)
    assert B._published_top_two(folder, 1) is None
    snap = folder / '_prediction_snapshots' / 'published'
    snap.mkdir(parents=True)
    name = 'Race_1_Auto_Analysis.md'
    content = (folder / name).read_bytes()
    (snap / name).write_bytes(content)
    manifest = {'append_only': True, 'domain': 'au', 'event_id': folder.name,
                'files': [{'name': name, 'sha256': hashlib.sha256(content).hexdigest()}]}
    raw = json.dumps(manifest).encode()
    (snap / 'manifest.json').write_bytes(raw)
    sha = hashlib.sha256(raw).hexdigest()
    with index._connect() as db:
        db.execute('INSERT INTO candidates VALUES (?, ?, ?, ?, ?, ?)', (folder.name, 1, 'id', 'published', sha, NOW.isoformat()))
        db.execute('INSERT INTO published VALUES (?, ?, ?)', (folder.name, 1, 'id'))
    assert [n for n, _ in B._published_top_two(folder, 1)] == ENGINE[:2]
    assert [n for n, _ in B._published_top_two(folder, 1)] == ENGINE[:2]
    (snap / name).write_text('tampered')
    with pytest.raises(Exception):
        B._published_top_two(folder, 1)


def test_published_blend_and_invalid_receipt(folder, monkeypatch, tmp_path):
    import hashlib
    import json
    import au_race_versions as versions
    index_path = tmp_path / 'index.sqlite'
    monkeypatch.setattr(versions, 'INDEX_PATH', index_path)
    index = versions.RaceVersions(index_path)
    snapshot = folder / '_prediction_snapshots' / 'published'
    snapshot.mkdir(parents=True)
    files = []
    for name in ('Race_1_Blend_Receipt.json', 'Race_1_Logic.json'):
        content = (folder / name).read_bytes()
        (snapshot / name).write_bytes(content)
        files.append({'name': name, 'sha256': hashlib.sha256(content).hexdigest()})
    raw = json.dumps({'append_only': True, 'event_id': folder.name, 'domain': 'au', 'files': files}).encode()
    (snapshot / 'manifest.json').write_bytes(raw)
    with index._connect() as db:
        db.execute('INSERT INTO candidates VALUES (?, ?, ?, ?, ?, ?)', (folder.name, 1, 'id', 'published', hashlib.sha256(raw).hexdigest(), NOW.isoformat()))
        db.execute('INSERT INTO published VALUES (?, ?, ?)', (folder.name, 1, 'id'))
    assert [n for n, _ in B._published_top_two(folder, 1)] == OFFICIAL[:2]
    (snapshot / 'Race_1_Blend_Receipt.json').unlink()
    with pytest.raises(Exception):
        B._published_top_two(folder, 1)


def test_published_stale_receipt_uses_sealed_engine(folder, monkeypatch, tmp_path):
    import hashlib
    import json
    import au_race_versions as versions
    index_path = tmp_path / 'index.sqlite'
    monkeypatch.setattr(versions, 'INDEX_PATH', index_path)
    index = versions.RaceVersions(index_path)
    snapshot = folder / '_prediction_snapshots' / 'published'
    snapshot.mkdir(parents=True)
    logic = json.loads((folder / 'Race_1_Logic.json').read_text())
    logic['horses']['1']['python_auto']['ability_score'] += 1
    files = []
    for name in ('Race_1_Blend_Receipt.json', 'Race_1_Logic.json', 'Race_1_Auto_Analysis.md'):
        content = (json.dumps(logic).encode() if name.endswith('Logic.json') else (folder / name).read_bytes())
        (snapshot / name).write_bytes(content)
        files.append({'name': name, 'sha256': hashlib.sha256(content).hexdigest()})
    raw = json.dumps({'append_only': True, 'event_id': folder.name, 'domain': 'au', 'files': files}).encode()
    (snapshot / 'manifest.json').write_bytes(raw)
    with index._connect() as db:
        db.execute('INSERT INTO candidates VALUES (?, ?, ?, ?, ?, ?)', (folder.name, 1, 'id', 'published', hashlib.sha256(raw).hexdigest(), NOW.isoformat()))
        db.execute('INSERT INTO published VALUES (?, ?, ?)', (folder.name, 1, 'id'))
    for _ in range(2):
        assert [n for n, _ in B._published_top_two(folder, 1)] == ENGINE[:2]
    (snapshot / 'Race_1_Auto_Analysis.md').write_text('tampered')
    with pytest.raises(Exception):
        B._published_top_two(folder, 1)


def test_sealed_official_ignores_interrupted_hidden_snapshot(folder, monkeypatch):
    import json
    from types import SimpleNamespace
    root = folder / '_prediction_snapshots'
    for name, timestamp, receipt in [('official', '2026-12-26T10:00:00+00:00', False),
                                     ('.snapshot-interrupted.tmp', '2026-12-26T11:00:00+00:00', True)]:
        snap = root / name
        snap.mkdir(parents=True)
        (snap / 'manifest.json').write_text(json.dumps({'created_at': timestamp, 'files': [{'name': 'Race_1_Logic.json'}]}))
        if receipt:
            (snap / 'Race_1_Blend_Receipt.json').write_text('unsealed')
    monkeypatch.setattr(S.blend_receipt, 'official', lambda snapshot, race, **kw: SimpleNamespace(receipt_sha256='unsealed') if snapshot.name.startswith('.') else None)
    assert S._sealed_official(folder, 1) is None
