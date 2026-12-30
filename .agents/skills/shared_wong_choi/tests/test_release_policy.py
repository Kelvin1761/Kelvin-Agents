from __future__ import annotations

import sys
from pathlib import Path

import pytest


PACKAGE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE_ROOT.parent))

from shared_wong_choi.release_policy import (
    ReleaseRisk,
    activation_plan,
    classify_release,
)


def test_docs_only_can_auto_merge_after_quick_gate() -> None:
    policy = classify_release(["docs/architecture/adr-003.md", "tests/test_docs.py"])
    assert policy.risk is ReleaseRisk.DOCS_TESTS
    assert policy.check == "quick"
    assert policy.auto_push is True
    assert policy.auto_merge is True
    assert policy.auto_activate is False


@pytest.mark.parametrize(
    ("path", "risk"),
    [
        (
            ".agents/skills/au_racing/au_wong_choi_auto/scripts/au_racing_engine/scoring.py",
            ReleaseRisk.MODEL,
        ),
        ("docs/model-evaluation-contract.md", ReleaseRisk.EVALUATION),
        (
            ".agents/skills/shared_wong_choi/resources/evaluation_rulers/tennis-v1.json",
            ReleaseRisk.EVALUATION,
        ),
        (
            ".agents/skills/nba/nba_daily_auto/nba_daily_schedule.py",
            ReleaseRisk.AUTOMATION,
        ),
        ("Horse_Racing_Dashboard/deploy.sh", ReleaseRisk.DEPLOYMENT),
        ("wongchoi_paths.py", ReleaseRisk.CODE),
    ],
)
def test_risky_scope_pushes_but_never_auto_merges(path: str, risk: ReleaseRisk) -> None:
    policy = classify_release([path])
    assert policy.risk is risk
    assert policy.check == "full"
    assert policy.auto_push is True
    assert policy.auto_merge is False
    assert policy.auto_activate is False


def test_shared_racing_data_contract_is_the_evaluation_ruler() -> None:
    policy = classify_release([".agents/skills/shared_racing/scripts/data_contract.py"])
    assert policy.risk is ReleaseRisk.EVALUATION


def test_nba_data_contract_is_runtime_code_not_evaluation() -> None:
    policy = classify_release([".agents/skills/nba/nba_data_contract.py"])
    assert policy.risk is ReleaseRisk.CODE


def test_nba_data_contract_can_ship_with_nba_model_code() -> None:
    # 2026-11-01 the ESPN work had to split into two releases because this
    # pair raised "evaluation ruler and candidate model must use a separate release".
    policy = classify_release(
        [
            ".agents/skills/nba/nba_data_contract.py",
            ".agents/scripts/nba_ml/nba_ml_predictor.py",
        ]
    )
    assert policy.risk is ReleaseRisk.MODEL


def test_highest_risk_wins_for_mixed_scope() -> None:
    policy = classify_release(
        ["docs/readme.md", "tests/test_x.py", "Horse_Racing_Dashboard/deploy.sh"]
    )
    assert policy.risk is ReleaseRisk.DEPLOYMENT


def test_evaluation_ruler_and_candidate_model_require_separate_releases() -> None:
    with pytest.raises(ValueError, match="separate release"):
        classify_release(
            [
                ".agents/skills/shared_wong_choi/resources/evaluation_rulers/au-v2.json",
                ".agents/skills/au_racing/au_wong_choi_auto/scripts/au_racing_engine/scoring.py",
            ]
        )


def test_nested_tests_do_not_inherit_runtime_risk_or_activation() -> None:
    paths = [
        ".agents/skills/nba/nba_daily_auto/tests/test_nba_daily_schedule.py",
        "Horse_Racing_Dashboard/backend/tests/test_parsers.py",
    ]

    policy = classify_release(paths)
    plan = activation_plan(paths)

    assert policy.risk is ReleaseRisk.DOCS_TESTS
    assert policy.check == "quick"
    assert plan["production_sync_domains"] == []
    assert plan["dashboard_deploy"] is False


def test_empty_or_parent_scope_is_rejected() -> None:
    with pytest.raises(ValueError):
        classify_release([])
    with pytest.raises(ValueError):
        classify_release(["../outside"])


def test_activation_plan_routes_shared_code_to_four_domains() -> None:
    plan = activation_plan([".agents/skills/shared_wong_choi/central_status.py"])
    assert plan["production_sync_domains"] == ["au", "hkjc", "nba", "tennis"]
    assert plan["dashboard_deploy"] is False


@pytest.mark.parametrize(
    "path",
    [
        ".agents/scripts/inject_hkjc_fact_anchors.py",
        ".agents/scripts/hkjc_standard_times.json",
        ".agents/scripts/hkjc_reference_sectionals.json",
    ],
)
def test_activation_plan_routes_hkjc_root_runtime_files(path: str) -> None:
    plan = activation_plan([path])

    assert plan["production_sync_domains"] == ["hkjc"]
    assert plan["dashboard_deploy"] is False


@pytest.mark.parametrize(
    "path",
    [
        ".agents/scripts/nba_ml/nba_ml_features.py",
        ".agents/scripts/nba_ml/nba_ml_predictor.py",
        ".agents/scripts/nba_ml/train_nba_xgboost.py",
    ],
)
def test_activation_plan_routes_nba_ml_root_runtime_files(path: str) -> None:
    plan = activation_plan([path])

    assert plan["production_sync_domains"] == ["nba"]
    assert plan["dashboard_deploy"] is False


def test_activation_plan_routes_b84d747c_scope_to_nba() -> None:
    # The 2026-11-01 release that merged but synced nothing.
    plan = activation_plan(
        [
            ".agents/scripts/nba_ml/build_nba_ml_dataset.py",
            ".agents/scripts/nba_ml/nba_ml_features.py",
            ".agents/scripts/nba_ml/nba_ml_predictor.py",
            ".agents/scripts/nba_ml/train_nba_xgboost.py",
            ".agents/skills/nba/nba_daily_auto/tests/test_nba_ml_temporal_contract.py",
        ]
    )

    assert plan["production_sync_domains"] == ["nba"]


def test_activation_plan_nba_ml_docs_and_tests_do_not_activate() -> None:
    plan = activation_plan(
        [
            ".agents/scripts/nba_ml/README.md",
            ".agents/scripts/nba_ml/tests/test_nba_ml_train_serve_parity.py",
        ]
    )

    assert plan["production_sync_domains"] == []


def test_activation_plan_routes_colab_queue_runtime() -> None:
    # 55a3d998c: merged, but the queue kept running the old notifier.
    assert activation_plan([".agents/scripts/colab_followup.py"])["production_sync_domains"] == ["au"]
    assert activation_plan([".agents/scripts/tests/test_colab_followup.py"])["production_sync_domains"] == []


def test_activation_plan_routes_central_job_root_scripts() -> None:
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[4]
    # 正常：每個 launchd run_*.sh／install_*.sh 直接跑嘅 .agents/scripts/*.py 都要有路由
    found = set()
    for sh in (root / ".agents/skills").rglob("*.sh"):
        if sh.name.startswith(("run_", "install_")):
            found.update(re.findall(r"\.agents/scripts/([A-Za-z0-9_]+\.py)", sh.read_text(encoding="utf-8")))
    assert {"self_repair.py", "worktree_gc.py", "offsite_backup.py"} <= found   # 掃描冇失效
    for name in sorted(found):
        assert activation_plan([f".agents/scripts/{name}"])["production_sync_domains"] == ["au"], name
    # 同目錄 import 嘅模組
    for name in ("job_freshness", "self_repair_triage", "unsaved_work_audit", "offsite_receipt"):
        assert activation_plan([f".agents/scripts/{name}.py"])["production_sync_domains"] == ["au"], name
    # 矛盾／唔相關：測試、同名唔同目錄、文件、冇列名嘅工具都唔觸發
    for path in (
        ".agents/scripts/tests/test_self_repair.py",
        ".agents/scripts/self_repair.md",
        ".agents/scripts/sub/self_repair.py",
        "other/.agents/scripts/self_repair.py",
    ):
        assert activation_plan([path])["production_sync_domains"] == [], path
    # 重跑：同一輸入結果一致
    paths = [".agents/scripts/self_repair.py", ".agents/scripts/cold_tier.py"]
    assert activation_plan(paths) == activation_plan(paths + paths)


def test_activation_plan_does_not_guess_for_unlisted_root_script() -> None:
    plan = activation_plan([".agents/scripts/unrelated_utility.py"])

    assert plan["production_sync_domains"] == []


def test_activation_plan_marks_dashboard_and_launchd_installer() -> None:
    plan = activation_plan(
        [
            "Horse_Racing_Dashboard/app.js",
            ".agents/skills/nba/nba_daily_auto/install_macos_launchd.sh",
        ]
    )
    assert plan["dashboard_deploy"] is True
    assert plan["manual_required"] is True
    assert plan["production_sync_domains"] == ["au", "hkjc", "nba", "tennis"]


def test_central_durability_installer_alone_requires_manual_activation() -> None:
    plan = activation_plan(
        [
            ".agents/skills/central_wong_choi/install_macos_launchd.sh",
            ".agents/skills/central_wong_choi/launchd/com.antigravity.central-wong-choi.durability.plist.template",
        ]
    )

    assert plan["manual_required"] is True
    assert plan["installers"] == []
    assert plan["production_sync_domains"] == ["au"]


def test_unified_runtime_installer_consumes_domain_launchd_cutover() -> None:
    unified = ".agents/skills/central_wong_choi/install_production_runtime.sh"
    plan = activation_plan(
        [
            unified,
            ".agents/skills/central_wong_choi/install_macos_launchd.sh",
            ".agents/skills/hkjc_racing/hkjc_daily_auto/install_macos_launchd.sh",
            ".agents/skills/nba/nba_daily_auto/install_macos_launchd.sh",
            "tennis-wong-choi/scripts/install_macos_launchd.sh",
            "tennis-wong-choi/launchd/com.antigravity.tennis-wong-choi.card.plist.template",
        ]
    )

    assert plan["production_sync_domains"] == ["au", "hkjc", "nba", "tennis"]
    assert plan["installers"] == [unified]
    assert plan["manual_required"] is False


def test_unified_runtime_installer_does_not_consume_au_or_unrelated_installer() -> None:
    plan = activation_plan(
        [
            ".agents/skills/central_wong_choi/install_production_runtime.sh",
            ".agents/skills/au_racing/au_daily_auto/install_macos_launchd.sh",
            "ops/install_macos_launchd.sh",
        ]
    )

    assert plan["manual_required"] is True
    assert plan["manual_reasons"] == [
        "launchd_install:.agents/skills/au_racing/au_daily_auto/install_macos_launchd.sh",
        "launchd_install:ops/install_macos_launchd.sh",
    ]


def test_dashboard_only_release_updates_all_automatic_publishers() -> None:
    plan = activation_plan(["Horse_Racing_Dashboard/static_template.html"])
    assert plan["dashboard_deploy"] is True
    assert plan["production_sync_domains"] == ["au", "hkjc", "nba", "tennis"]
    assert plan["manual_required"] is False
