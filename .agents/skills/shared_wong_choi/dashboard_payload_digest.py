#!/usr/bin/env python3
"""Canonical digest for matching a deployed dashboard JSON to its live copy."""
import hashlib
import json
import sys
from pathlib import Path


def dashboard_digest(path):
    return payload_digest(json.loads(Path(path).read_text(encoding="utf-8")))


def payload_digest(payload):
    """Hash the same in-memory response whose clock and meeting keys were verified."""
    if not isinstance(payload, dict) or not isinstance(payload.get("meta"), dict) or not payload["meta"].get("generated_at"):
        raise ValueError("dashboard payload missing generated_at")
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


if __name__ == "__main__":
    print(dashboard_digest(sys.argv[1]))
