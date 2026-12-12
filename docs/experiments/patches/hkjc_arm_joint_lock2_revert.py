"""Counterfactual: disable J1 lock2 without modifying the model."""

def apply():
    from hkjc_racing_engine import joint_lock2
    joint_lock2.ENABLED = False
