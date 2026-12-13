"""Lossless compaction of superseded payloads, retaining every source byte.

Original row IDs, timestamps and metadata remain unchanged. Bodies move to a
hash-verified, compressed SQLite store in the same transaction; readers use
payload_archive to resolve both inline and retained representations. Latest
and recent bodies remain inline. This does not restore legacy destructive
prunes, establish historical availability, or qualify model evidence.
"""

from __future__ import annotations

import sqlite3

from tennis_wc.store.payload_archive import compact_payloads


# Full-replacement payloads only. `sportsbet`/`odds` bodies are deliberately
# excluded even though they are also superseded daily: they total ~37MB, and
# scripts/backfill_match_start_times.py scans them ALL for `startTime`, so
# blanking them would silently shrink a corpus for 3% of the benefit.
REPLACEABLE_ENTITY_TYPES = ("match_history", "ranking", "ranking_source_evidence", "match")


def prune_raw_response_bodies(
    conn: sqlite3.Connection,
    entity_types: tuple[str, ...] = REPLACEABLE_ENTITY_TYPES,
    keep_days: int = 7,
    dry_run: bool = False,
) -> dict:
    """Compact old, superseded bodies with archive-aware readers losslessly."""
    if type(keep_days) is not int or keep_days < 0:
        raise ValueError("keep_days must be a nonnegative integer")
    if not entity_types or any(kind not in REPLACEABLE_ENTITY_TYPES for kind in entity_types):
        raise ValueError("unsupported raw response entity type for compaction")
    placeholders = ",".join("?" for _ in entity_types)
    predicate = f"""
        entity_type IN ({placeholders})
          AND (entity_type != 'match' OR
               (provider_name = 'composite' AND endpoint = '/mock/upcoming-matches'))
          AND response_json != ''
          AND fetched_at < date('now', ?)
          AND id NOT IN (
                SELECT MAX(id) FROM raw_api_responses
                WHERE entity_type IN ({placeholders})
                GROUP BY entity_type, provider_name, endpoint, COALESCE(entity_external_id, '')
          )
    """
    params = (*entity_types, f"-{int(keep_days)} day", *entity_types)
    result = compact_payloads(conn, "raw_response", predicate, params, dry_run=dry_run)
    return {**result, "keep_days": keep_days}


def prune_superseded_feature_snapshots(
    conn: sqlite3.Connection,
    keep_days: int = 7,
    dry_run: bool = False,
) -> dict:
    """Keep superseded feature text losslessly; latest/recent remain inline."""
    if type(keep_days) is not int or keep_days < 0:
        raise ValueError("keep_days must be a nonnegative integer")
    predicate = """
        features_json != ''
          AND created_at < date('now', ?)
          AND id NOT IN (
                SELECT MAX(id) FROM feature_snapshots
                GROUP BY match_id, player_id, feature_set_version
          )
    """
    params = (f"-{int(keep_days)} day",)
    result = compact_payloads(conn, "feature_snapshot", predicate, params, dry_run=dry_run)
    return {**result, "keep_days": keep_days}


def archive_settled_feature_snapshots(
    conn: sqlite3.Connection,
    keep_days: int = 30,
    dry_run: bool = False,
) -> dict:
    """Also compact the latest snapshot bodies once they are old (slimming 2026-12-13).

    No live reader parses features_json (pricing and evidence read only
    data_quality_score); research and audit readers resolve archived bodies via
    payload_archive. Rows, ids, scores and timestamps stay unchanged.
    """
    if type(keep_days) is not int or keep_days < 7:
        raise ValueError("keep_days must be an integer of at least 7")
    predicate = """
        features_json != ''
          AND created_at < date('now', ?)
    """
    params = (f"-{int(keep_days)} day",)
    result = compact_payloads(conn, "feature_snapshot", predicate, params, dry_run=dry_run)
    return {**result, "keep_days": keep_days}
