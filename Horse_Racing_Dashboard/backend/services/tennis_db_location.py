"""Single resolver for the live Tennis SQLite database.

Moved verbatim from ``generate_static._resolve_tennis_db_path`` so the deploy
build and the 18:00 settlement job share one rule instead of two copies.
``generate_static`` re-exports it under its old private name.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional


def resolve_tennis_db_path() -> Optional[Path]:
    """Resolve the live Tennis DB without tying deploys to one checkout.

    AU/HKJC deploys can run from a versioned release checkout while the live
    Tennis SQLite database stays in its stable runtime directory.  The
    production runtime installer writes the pointer after validating the DB.
    An explicit environment override remains useful for one-off recovery runs.
    """
    explicit = os.environ.get("WC_TENNIS_DB_PATH", "").strip()
    if explicit:
        return Path(explicit).expanduser()

    pointer = Path.home() / ".wongchoi_tennis_db"
    try:
        pointed = pointer.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return Path(pointed).expanduser() if pointed else None
