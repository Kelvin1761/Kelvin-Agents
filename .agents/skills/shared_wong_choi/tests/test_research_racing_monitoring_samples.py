import json
from datetime import timedelta

import pytest

from shared_wong_choi.contracts import Domain
from shared_wong_choi.domain_evidence import record_settlement_for_event
from shared_wong_choi.research_index import _hash
from shared_wong_choi.research_racing_monitoring_samples import (
    inspect_racing_monitoring_samples,
    monitoring_sample_snapshot,
    verify_racing_monitoring_sample_report,
)
from test_research_au_feature_provenance import (
    AS_OF as AU_PREDICTED_AT,
    EVENT as AU_EVENT,
    fixture as au_feature_fixture,
)
from test_research_hkjc_feature_provenance import (
    AS_OF as HKJC_PREDICTED_AT,
    EVENT as HKJC_EVENT,
    fixture as hkjc_feature_fixture,
)


def _au_source(tmp_path, *, feature_mode="valid", label=True):
    evidence = au_feature_fixture(tmp_path, feature_mode)
    meeting = tmp_path / "hot" / AU_EVENT
    result = meeting / "Race_Results_Reflector.md"
    result.write_text(
        "# Results\n\n## Race 1\n"
        "1st: #7 Fast Horse SP$3.00\n"
        "2nd: #4 Second Horse (0.20L) SP$4.00\n"
        "3rd: #2 Third Horse (0.50L) SP$5.00\n",
        encoding="utf-8",
    )
    rendered = meeting / f"{AU_EVENT}_Reflector_Report.md"
    rendered.write_text("# AU reflector\n", encoding="utf-8")
    record_settlement_for_event(
        domain=Domain.AU,
        event_id=AU_EVENT,
        evidence_root=evidence,
        summary={"meeting": AU_EVENT},
        artifacts=[rendered, result] if label else [rendered],
        settled_at=AU_PREDICTED_AT + timedelta(hours=1),
        required=True,
    )
    return evidence, AU_PREDICTED_AT + timedelta(hours=2), result


def _hkjc_source(tmp_path, *, feature_mode="valid", label=True):
    evidence, snapshot = hkjc_feature_fixture(tmp_path, feature_mode)
    meeting = snapshot.parents[1]
    result = meeting / "full_day_results.json"
    result.write_text(json.dumps({
        "1": {"venue": "ST", "results": [
            {"pos": "1", "horse_no": 7, "horse_name": "快馬", "lbw": "-", "win_odds": 3.0},
            {"pos": "2", "horse_no": 4, "horse_name": "第二馬", "lbw": "0.2", "win_odds": 4.0},
            {"pos": "3", "horse_no": 2, "horse_name": "第三馬", "lbw": "0.5", "win_odds": 5.0},
        ]},
    }, ensure_ascii=False) + "\n", encoding="utf-8")
    rendered = meeting / "HKJC_Reflection_Report.md"
    rendered.write_text("# HKJC reflector\n", encoding="utf-8")
    record_settlement_for_event(
        domain=Domain.HKJC,
        event_id=HKJC_EVENT,
        evidence_root=evidence,
        summary={"meeting": meeting.name},
        artifacts=[rendered, result] if label else [rendered],
        settled_at=HKJC_PREDICTED_AT + timedelta(hours=10),
        required=True,
    )
    return evidence, HKJC_PREDICTED_AT + timedelta(hours=12), result


@pytest.mark.parametrize(
    ("domain", "source"),
    [(Domain.AU, _au_source), (Domain.HKJC, _hkjc_source)],
)
def test_verified_label_and_feature_provenance_make_one_settled_race_sample(
        tmp_path, domain, source):
    evidence, as_of, _result = source(tmp_path)
    report = inspect_racing_monitoring_samples(
        root=evidence, domain=domain, as_of=as_of,
    )
    snapshot = monitoring_sample_snapshot(report)

    assert report["qualified_races"] == 1
    assert report["candidate_settlements"] == 1
    assert report["blocked_settlements"] == 0
    assert snapshot.domain is domain
    assert snapshot.scope == "all"
    assert snapshot.basis == "settled_races"
    assert snapshot.evidence_digest == report["content_hash"]
    assert snapshot.unit_ids == frozenset({report["units"][0]["unit_id"]})
    assert report["model_promotion_allowed"] is False
    assert report["terminal_labels_emitted"] is False


@pytest.mark.parametrize(
    ("domain", "source", "change"),
    [
        (Domain.AU, _au_source, {"feature_mode": "legacy"}),
        (Domain.HKJC, _hkjc_source, {"feature_mode": "legacy"}),
        (Domain.AU, _au_source, {"label": False}),
        (Domain.HKJC, _hkjc_source, {"label": False}),
    ],
)
def test_missing_feature_or_label_never_becomes_a_sample(tmp_path, domain, source, change):
    evidence, as_of, _result = source(tmp_path, **change)
    report = inspect_racing_monitoring_samples(
        root=evidence, domain=domain, as_of=as_of,
    )

    assert report["qualified_races"] == 0
    assert report["blocked_settlements"] == 1
    assert report["units"] == []
    assert monitoring_sample_snapshot(report).unit_ids == frozenset()


@pytest.mark.parametrize(
    ("domain", "source"),
    [(Domain.AU, _au_source), (Domain.HKJC, _hkjc_source)],
)
def test_parent_verifier_rebuilds_from_sources_and_rejects_rehashed_unit(
        tmp_path, domain, source):
    evidence, as_of, _result = source(tmp_path)
    report = inspect_racing_monitoring_samples(root=evidence, domain=domain, as_of=as_of)
    report["units"][0]["unit_id"] += ":forged"
    report["content_hash"] = _hash({key: value for key, value in report.items()
                                    if key != "content_hash"})

    with pytest.raises((ValueError, RuntimeError)):
        verify_racing_monitoring_sample_report(
            report, root=evidence, domain=domain, as_of=as_of,
        )


def test_snapshot_conversion_cannot_skip_source_reverification(tmp_path):
    evidence, as_of, _result = _au_source(tmp_path)
    report = inspect_racing_monitoring_samples(
        root=evidence, domain=Domain.AU, as_of=as_of,
    )
    report["units"][0]["event_id"] = "forged-but-shaped"
    report["content_hash"] = _hash({key: value for key, value in report.items()
                                    if key != "content_hash"})

    with pytest.raises((ValueError, RuntimeError)):
        monitoring_sample_snapshot(report)


@pytest.mark.parametrize(
    ("domain", "source"),
    [(Domain.AU, _au_source), (Domain.HKJC, _hkjc_source)],
)
def test_mutated_hash_pinned_result_is_rejected_not_dropped(tmp_path, domain, source):
    evidence, as_of, result = source(tmp_path)
    result.write_text("mutated after settlement\n", encoding="utf-8")

    with pytest.raises((ValueError, RuntimeError)):
        inspect_racing_monitoring_samples(root=evidence, domain=domain, as_of=as_of)


def test_only_au_and_hkjc_are_accepted(tmp_path):
    with pytest.raises((ValueError, RuntimeError)):
        inspect_racing_monitoring_samples(
            root=tmp_path, domain=Domain.TENNIS,
            as_of=AU_PREDICTED_AT,
        )


def test_prediction_manifest_must_match_frozen_digest(tmp_path):
    import hashlib
    import json
    from shared_wong_choi.research_prediction_artifacts import _Blobs
    from shared_wong_choi.research_racing_monitoring_samples import _predicted_races
    manifest = tmp_path / 'manifest.json'
    manifest.write_text(json.dumps({'files': [{'name': 'Race_1_Logic.json'}]}))
    digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
    assert _predicted_races(str(tmp_path), digest, _Blobs(lambda: None)) == {1}
    manifest.write_text(json.dumps({'files': [{'name': 'Race_8_Logic.json'}]}))
    with pytest.raises(ValueError):
        _predicted_races(str(tmp_path), digest, _Blobs(lambda: None))


@pytest.mark.parametrize(("logic_race", "expected"), [(1, [1]), (9, [])])
def test_full_day_results_only_count_races_with_verified_logic(
        tmp_path, monkeypatch, logic_race, expected):
    """全日賽果連住逐場封存：得有 Logic 嗰場先係樣本，唔可以一場當八場。"""
    import test_research_au_feature_provenance as au
    event = "2026-08-31 Feature Track Race 1-8"
    monkeypatch.setattr(au, "EVENT", event)
    evidence = au.fixture(tmp_path, "valid", logic_race=logic_race)
    meeting = tmp_path / "hot" / event
    result = meeting / "Race_Results_Reflector.md"
    result.write_text("# Results\n" + "".join(
        f"\n## Race {n}\n1st: #7 Fast Horse SP$3.00\n2nd: #4 Second Horse (0.20L) SP$4.00\n"
        "3rd: #2 Third Horse (0.50L) SP$5.00\n" for n in range(1, 9)), encoding="utf-8")
    record_settlement_for_event(
        domain=Domain.AU, event_id=event, evidence_root=evidence, summary={"meeting": event},
        artifacts=[result], settled_at=AU_PREDICTED_AT + timedelta(hours=1), required=True)

    report = inspect_racing_monitoring_samples(
        root=evidence, domain=Domain.AU, as_of=AU_PREDICTED_AT + timedelta(hours=2))

    assert [item["race_number"] for item in report["units"]] == expected
    assert report["verified_monitoring_samples"] == len(expected)
    assert report["candidates"][0]["blockers"] == ["settled_race_logic_missing"]
    assert report["source_coverage_complete"] is False


def test_join_requires_prediction_record_in_frozen_inventory(tmp_path):
    from shared_wong_choi.research_racing_monitoring_samples import _sources, _join_reports
    from shared_wong_choi.research_prediction_pages import freeze_prediction_inventory
    root, as_of, _ = _au_source(tmp_path)
    settlements, features, _ = _sources(Domain.AU)
    common = dict(root=root, as_of=as_of, relocation_roots=(), checkpoint=lambda: None)
    labels, inputs = settlements(**common), features(**common)
    inventory = freeze_prediction_inventory(root=root, domain=Domain.AU, as_of=as_of)
    args = dict(settlements=labels, features=inputs, domain=Domain.AU, **common)
    assert _join_reports(**args, source_files=inventory['source_files'])['qualified_races'] == 1
    with pytest.raises(ValueError, match='frozen inventory'):
        _join_reports(**args, source_files={})
