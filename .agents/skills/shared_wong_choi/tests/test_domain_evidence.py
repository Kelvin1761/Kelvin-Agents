from __future__ import annotations

import json
import hashlib
import sys
import pytest
from pathlib import Path


PACKAGE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE_ROOT.parent))

from shared_wong_choi.contracts import Domain  # noqa: E402
from shared_wong_choi.domain_evidence import (  # noqa: E402
    record_prediction_decision,
    record_settlement_for_event,
)
from shared_wong_choi.evidence import (  # noqa: E402
    DecisionState,
    EvidenceStore,
    ReleaseStage,
    SettlementState,
)
from shared_wong_choi.model_registry import (  # noqa: E402
    ModelRegistry,
    ModelReleaseRequest,
)


def register_model(root: Path, domain: Domain) -> str:
    result = ModelRegistry(root).register(
        ModelReleaseRequest(
            domain=domain,
            model_id=f"{domain.value}-model",
            code_commit="a" * 40,
            evaluation_contract_version="v2",
            target_stage=ReleaseStage.RESEARCH,
            evaluation_verdict="BASELINE_MIGRATION",
            created_at="2026-08-26T09:00:00+00:00",
        )
    )
    return result["record_id"]


@pytest.mark.parametrize("guard", [{}, {"/wrong": "a" * 64}, {"actual": "invalid"}, {"actual": "a" * 64}])
def test_artifact_guard_requires_exact_paths_and_bytes(tmp_path, guard):
    root, snapshot = tmp_path / "evidence", tmp_path / "snapshot"
    snapshot.mkdir()
    (snapshot / "manifest.json").write_text(json.dumps({"created_at": "2026-08-26T10:00:00+00:00"}))
    register_model(root, Domain.NBA)
    record_prediction_decision(domain=Domain.NBA, event_id="2026-08-26", snapshot=snapshot,
                               evidence_root=root, decision_state=DecisionState.SHADOW)
    artifact = tmp_path / "Result.json"
    artifact.write_bytes(b"original")
    pins = {str(artifact): value for key, value in guard.items() if key == "actual"}
    pins.update({key: value for key, value in guard.items() if key != "actual"})
    with pytest.raises((ValueError, RuntimeError), match="artifact"):
        record_settlement_for_event(domain=Domain.NBA, event_id="2026-08-26", evidence_root=root,
                                    summary={}, artifacts=[artifact], expected_artifact_hashes=pins)
    assert EvidenceStore(root).audit()["counts"].get("settlement", 0) == 0
    result = record_settlement_for_event(domain=Domain.NBA, event_id="2026-08-26", evidence_root=root,
        summary={}, artifacts=[artifact], expected_artifact_hashes={str(artifact): hashlib.sha256(b"original").hexdigest()})
    assert result["status"] == "created"


def test_settlement_expected_parent_guard_refuses_changed_decision(tmp_path: Path) -> None:
    root, snapshot = tmp_path / "evidence", tmp_path / "snapshot"
    snapshot.mkdir()
    (snapshot / "manifest.json").write_text(json.dumps({
        "created_at": "2026-08-26T10:00:00+00:00", "game_tags": ["BOS_LAL"],
    }))
    model = register_model(root, Domain.NBA)
    prediction = record_prediction_decision(
        domain=Domain.NBA, event_id="2026-08-26", snapshot=snapshot,
        evidence_root=root, decision_state=DecisionState.SHADOW, model_release_id=model,
    )
    with pytest.raises(RuntimeError, match="decision changed since source capture"):
        record_settlement_for_event(
            domain=Domain.NBA, event_id="2026-08-26", evidence_root=root, summary={},
            expected_decision_id="wc:nba:decision:not-the-captured-parent",
        )
    assert EvidenceStore(root).audit()["counts"]["settlement"] == 0
    result = record_settlement_for_event(
        domain=Domain.NBA, event_id="2026-08-26", evidence_root=root, summary={},
        expected_decision_id=prediction["decision_id"],
    )
    assert result["decision_id"] == prediction["decision_id"]


def test_scoring_snapshot_creates_prediction_and_decision_chain(tmp_path: Path) -> None:
    evidence = tmp_path / "evidence"
    model = register_model(evidence, Domain.AU)
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    (snapshot / "manifest.json").write_text(
        json.dumps({"created_at": "2026-08-26T10:00:00+00:00"}),
        encoding="utf-8",
    )
    (snapshot / "Meeting_Auto_Scoring.csv").write_text(
        "race_number,rank,horse_number,horse_name,grade\n"
        "1,1,4,Fast Horse,A\n1,2,8,Other Horse,B\n",
        encoding="utf-8",
    )
    first = record_prediction_decision(
        domain=Domain.AU,
        event_id="2026-08-26|Randwick",
        snapshot=snapshot,
        evidence_root=evidence,
        decision_state=DecisionState.RECOMMEND,
        model_release_id=model,
    )
    second = record_prediction_decision(
        domain=Domain.AU,
        event_id="2026-08-26|Randwick",
        snapshot=snapshot,
        evidence_root=evidence,
        decision_state=DecisionState.RECOMMEND,
        model_release_id=model,
    )
    assert first["status"] == "created"
    assert first["recommendation_count"] == 2
    assert first["requested_decision_state"] == "recommend"
    assert first["decision_state"] == "shadow"
    assert second["status"] == "duplicate"
    assert EvidenceStore(evidence).audit()["counts"] == {
        "model_release": 1,
        "prediction": 1,
        "decision": 1,
        "settlement": 0,
    }


def test_nba_snapshot_can_be_recorded_as_shadow(tmp_path: Path) -> None:
    evidence = tmp_path / "evidence"
    model = register_model(evidence, Domain.NBA)
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    (snapshot / "manifest.json").write_text(
        json.dumps(
            {
                "created_at": "2026-08-26T10:00:00+00:00",
                "game_tags": ["BOS_LAL"],
            }
        ),
        encoding="utf-8",
    )
    result = record_prediction_decision(
        domain=Domain.NBA,
        event_id="2026-08-26",
        snapshot=snapshot,
        evidence_root=evidence,
        decision_state=DecisionState.SHADOW,
        model_release_id=model,
    )
    assert result["recommendation_count"] == 1
    assert result["decision_state"] == "shadow"


def test_event_settlement_links_decision_and_retries_idempotently(
    tmp_path: Path,
) -> None:
    evidence = tmp_path / "evidence"
    model = register_model(evidence, Domain.TENNIS)
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    (snapshot / "manifest.json").write_text(
        json.dumps({"created_at": "2026-08-26T10:00:00+00:00"}),
        encoding="utf-8",
    )
    prediction = record_prediction_decision(
        domain=Domain.TENNIS,
        event_id="2026-08-27",
        snapshot=snapshot,
        evidence_root=evidence,
        decision_state=DecisionState.RECOMMEND,
        model_release_id=model,
    )
    report = tmp_path / "settlement.json"
    report.write_text('{"settled": 4}\n', encoding="utf-8")

    first = record_settlement_for_event(
        domain=Domain.TENNIS,
        event_id="2026-08-27",
        evidence_root=evidence,
        summary={"settled": 4},
        artifacts=[report],
    )
    second = record_settlement_for_event(
        domain=Domain.TENNIS,
        event_id="2026-08-27",
        evidence_root=evidence,
        summary={"settled": 4},
        artifacts=[report],
    )

    assert first["status"] == "created"
    assert second["status"] == "duplicate"
    assert first["decision_id"] == prediction["decision_id"]
    payload = EvidenceStore(evidence).load(first["settlement_id"])
    assert payload["body"]["settlement_state"] == "settled"
    assert payload["links"]["decision_id"] == prediction["decision_id"]
    decision = EvidenceStore(evidence).load(prediction["decision_id"])
    assert decision["body"]["decision_state"] == "shadow"


def test_event_settlement_can_record_void(tmp_path: Path) -> None:
    evidence = tmp_path / "evidence"
    model = register_model(evidence, Domain.AU)
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    (snapshot / "manifest.json").write_text(
        json.dumps({"created_at": "2026-10-03T03:00:00+10:00"}),
        encoding="utf-8",
    )
    record_prediction_decision(
        domain=Domain.AU,
        event_id="2026-10-03 Test Race 1-8",
        snapshot=snapshot,
        evidence_root=evidence,
        decision_state=DecisionState.RECOMMEND,
        model_release_id=model,
    )
    marker = tmp_path / "AU_Settlement_Status.json"
    marker.write_text('{"settlement_state":"void"}\n', encoding="utf-8")

    result = record_settlement_for_event(
        domain=Domain.AU,
        event_id="2026-10-03 Test Race 1-8",
        evidence_root=evidence,
        summary={"meeting": "2026-10-03 Test Race 1-8"},
        artifacts=[marker],
        settlement_state=SettlementState.VOID,
    )

    payload = EvidenceStore(evidence).load(result["settlement_id"])
    assert payload["body"]["settlement_state"] == "void"


def _two_csv_snapshot(tmp_path):
    snapshot = tmp_path / "2026-12-26_ShaTin" / "Prediction_Snapshots" / "s"
    snapshot.mkdir(parents=True)
    (snapshot / "manifest.json").write_text(json.dumps({"created_at": "2026-12-26T02:00:00+00:00"}))
    head = "race_number,rank,horse_number,horse_name,grade\n"
    rows = {1: "1,1,4,A,A\n1,2,8,B,B\n", 2: "2,1,3,C,A\n"}
    (snapshot / "HKJC_Auto_Scoring.csv").write_text(head + "".join(rows.values()))
    for race, text in rows.items():
        (snapshot / f"Race_{race}_Auto_Scoring.csv").write_text(head + text)
    return snapshot


def test_meeting_and_race_csvs_count_each_recommendation_once(tmp_path):
    from shared_wong_choi.domain_evidence import scoring_recommendations
    snapshot = _two_csv_snapshot(tmp_path)
    rows = scoring_recommendations(snapshot)
    assert [(r["race"], r["selection_id"], r["source"]) for r in rows] == [
        ("1", "4", "Race_1_Auto_Scoring.csv"), ("1", "8", "Race_1_Auto_Scoring.csv"),
        ("2", "3", "Race_2_Auto_Scoring.csv")]
    assert scoring_recommendations(snapshot, race=2) == rows[2:]
    (snapshot / "Race_2_Auto_Scoring.csv").unlink()                 # 冇逐場 CSV 嗰場先用全日
    assert sorted(r["race"] for r in scoring_recommendations(snapshot)) == ["1", "1", "2"]
    (snapshot / "Race_1_Auto_Scoring.csv").write_text(
        "race_number,rank,horse_number,horse_name,grade\n1,1,9,Z,A\n")
    with pytest.raises(ValueError, match="race 1"):
        scoring_recommendations(snapshot)


def test_rerun_of_a_snapshot_recorded_with_duplicates_stays_idempotent(tmp_path, monkeypatch):
    """升級前已入帳（重複一次）嘅快照再跑：唔准衝突、唔准改寫舊紀錄。"""
    from shared_wong_choi import domain_evidence as module
    snapshot, evidence = _two_csv_snapshot(tmp_path), tmp_path / "evidence"
    args = dict(domain=Domain.HKJC, event_id="2026-12-26|ShaTin", snapshot=snapshot, evidence_root=evidence,
                decision_state=DecisionState.SHADOW, model_release_id=register_model(evidence, Domain.HKJC))
    with monkeypatch.context() as old:
        old.setattr(module, "scoring_recommendations", module.legacy_scoring_recommendations)
        assert record_prediction_decision(**args)["recommendation_count"] == 6
    before = {p: p.read_bytes() for p in evidence.rglob("*.json")}
    again = record_prediction_decision(**args)
    assert (again["status"], again["recommendation_count"]) == ("duplicate", 6)
    assert {p: p.read_bytes() for p in evidence.rglob("*.json")} == before


def test_rerun_of_legacy_conflicting_csv_stays_idempotent(tmp_path, monkeypatch):
    from shared_wong_choi import domain_evidence as module
    snapshot, evidence = _two_csv_snapshot(tmp_path), tmp_path / "evidence"
    (snapshot / "Race_1_Auto_Scoring.csv").write_text(
        "race_number,rank,horse_number,horse_name,grade\n1,1,9,Z,A\n")
    args = dict(domain=Domain.HKJC, event_id="2026-12-26|ShaTin", snapshot=snapshot, evidence_root=evidence,
                decision_state=DecisionState.SHADOW, model_release_id=register_model(evidence, Domain.HKJC))
    with monkeypatch.context() as old:
        old.setattr(module, "scoring_recommendations", module.legacy_scoring_recommendations)
        record_prediction_decision(**args)
    assert record_prediction_decision(**args)["status"] == "duplicate"


def test_settlement_uses_verified_snapshot_not_later_decision(tmp_path):
    root = tmp_path / 'evidence'
    model = register_model(root, Domain.HKJC)
    decisions = []
    for hour in (10, 11):
        snapshot = tmp_path / str(hour)
        snapshot.mkdir()
        manifest = snapshot / 'manifest.json'
        manifest.write_text(json.dumps({'created_at': f'2026-08-26T{hour}:00:00+00:00'}))
        result = record_prediction_decision(domain=Domain.HKJC, event_id='2026-08-26|ShaTin',
            snapshot=snapshot, evidence_root=root, model_release_id=model, decision_state=DecisionState.RECOMMEND)
        decisions.append((result['decision_id'], hashlib.sha256(manifest.read_bytes()).hexdigest()))
    first = record_settlement_for_event(domain=Domain.HKJC, event_id='2026-08-26|ShaTin',
        evidence_root=root, summary={}, snapshot_manifest_sha256=decisions[0][1], required=True)
    assert first['decision_id'] == decisions[0][0]
    again = record_settlement_for_event(domain=Domain.HKJC, event_id='2026-08-26|ShaTin',
        evidence_root=root, summary={}, snapshot_manifest_sha256=decisions[0][1], required=True)
    assert again['settlement_id'] == first['settlement_id']
    with pytest.raises(RuntimeError):
        record_settlement_for_event(domain=Domain.HKJC, event_id='2026-08-26|ShaTin',
            evidence_root=root, summary={}, snapshot_manifest_sha256='0' * 64, required=True)
