"""The two J1 arms must use the same feature implementation."""
import importlib.util
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from hkjc_racing_engine import joint_lock2


def test_shadow_arms_share_j1_definition():
    root = Path(__file__).resolve().parents[5]
    for name in ("hkjc_arm_joint_signals_shadow.py", "hkjc_arm_joint_signals_lock2_shadow.py"):
        spec = importlib.util.spec_from_file_location(name[:-3], root / "docs/experiments/patches" / name)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        assert module.features is joint_lock2.features
        assert module.BETA is joint_lock2.BETA
        assert len(module.BETA) == 13
