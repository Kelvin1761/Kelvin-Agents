"""Seal EVERY priced prop (not just 精選) at pricing time, and read back first-seen rows.

Why: the 精選 learning seal only freezes what was picked, and it guesses the match prediction
afterwards from timestamps. This seal records the full priced slate straight from the pricing
run (``price_date_witnessed``), with the prediction id the pricing actually used.
Diagnostic/research input only: nothing here changes a price or a pick.
"""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from tennis_wc.pricing.families import family_for_market
from tennis_wc.pricing.props import PRICED_FAMILIES
from tennis_wc.select.featured import _utc
from tennis_wc.select.learning_seal import default_output_root, earliest_known_start, resolve_event_start

# Spread families grade player A's margin for BOTH rows; the bet is on A when side == 'over', on B otherwise.
_SPREAD_FAMILIES = frozenset({'player_game_handicap', 'player_first_set_game_handicap', 'player_set_handicap'})

SCHEMA_VERSION = 2
SEAL_NAME = "prop_seal.json"
RECEIPT_NAME = "prop_seal_receipt.json"
KEY_FIELDS = ("event_id", "market_key", "prop_scope", "subject_player_id", "line", "side")


def _load(value) -> dict:
    try:
        parsed = json.loads(value) if value else {}
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def seal_priced_rows(conn, match_date, rows, prediction_ids, now, run_id, root=None,
                     sealed_at=None, published_clock=None) -> Path | None:
    """Freeze the priced rows of one pricing run.

    ``now`` = the pricing clock (str or aware datetime): prediction/quote evidence is as of then.
    ``sealed_at`` = the real write-time clock (default: now()); it fixes which fixture observations
    the seal knows and is the immutable snapshot's ``at``.
    Eligibility is judged at PUBLISH time: once the seal is published a receipt (a second immutable
    snapshot, ``Prop_Seal_Receipt/<run_id>``) records ``published_at`` (``published_clock()``, default
    now()) plus the sha256 of the seal's manifest. No receipt = never eligible.
    Rows without a quote id are skipped here (never sealed): nothing to audit them against.
    """
    priced = _utc(now) if not isinstance(now, datetime) else now
    if priced is None or priced.tzinfo is None or priced.utcoffset() is None:
        raise ValueError("aware pricing time required")
    moment = sealed_at or datetime.now(timezone.utc)
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("aware sealing time required")
    if any(not value or Path(value).name != value or value in (".", "..")
           for value in (match_date, run_id)):
        raise ValueError("unsafe snapshot path")
    kept = [r for r in rows if family_for_market(r.get("market_key") or "") in PRICED_FAMILIES]
    prediction_ids = prediction_ids or {}
    names: dict[int, tuple] = {}
    sealed_rows, event_ids = [], []
    for row in kept:
        evidence = _load(row.get("pricing_evidence_json"))
        quote = evidence.get("quote") or {}
        if quote.get("id") is None:
            continue
        # A pricing slate can combine snapshots from separate fetches. Never
        # present that slate as a verified two-sided Sportsbet response.
        quotes = evidence.get("pricing_quotes")
        if quotes is not None:
            response_id, fetched_at = quote.get("raw_response_id"), quote.get("fetched_at")
            verified = (bool(quotes) and quote in quotes and response_id is not None and bool(fetched_at)
                        and str(quote.get("source_provider") or "").lower() == "sportsbet"
                        and all(q.get("raw_response_id") == response_id
                                and q.get("fetched_at") == fetched_at
                                and str(q.get("source_provider") or "").lower() == "sportsbet"
                                for q in quotes))
            if not verified:
                evidence["pricing_quotes"] = None
                evidence["two_sided_unverified"] = True
        match_id = int(row["match_id"])
        if match_id not in names:
            meta = conn.execute(
                "SELECT m.player_a_id, m.player_b_id, pa.name, pb.name, m.market_event_id "
                "FROM matches m LEFT JOIN players pa ON pa.id = m.player_a_id "
                "LEFT JOIN players pb ON pb.id = m.player_b_id WHERE m.id = ?", (match_id,)).fetchone()
            names[match_id] = tuple(meta) if meta else (None,) * 5
            event_ids.append(match_id)
        a_id, b_id, a_name, b_name, market_event_id = names[match_id]
        fixture = evidence.get("fixture") or {}
        subject = row.get("subject_player_id")
        subject_position = "A" if subject is not None and subject == a_id else (
            "B" if subject is not None and subject == b_id else None)
        if family_for_market(row.get("market_key") or "") in _SPREAD_FAMILIES:
            position = {"over": "A", "under": "B"}.get(row.get("side"))
        else:
            position = subject_position
        prediction_id = prediction_ids.get(match_id)
        prediction = conn.execute(
            "SELECT feature_set_version, created_at, pricing_json FROM predictions WHERE id=?",
            (prediction_id,)).fetchone() if prediction_id is not None else None
        sealed_rows.append({
            "event_id": match_id,
            "sportsbet_event_id": fixture.get("market_event_id") or market_event_id,
            "market_key": row.get("market_key"), "prop_scope": row.get("prop_scope"),
            "subject_player_id": subject, "subject_position": subject_position,
            "player_position": position,
            "player_id": a_id if position == "A" else b_id if position == "B" else None,
            "player_name": a_name if position == "A" else b_name if position == "B" else None,
            "player_a_id": a_id, "player_b_id": b_id, "player_a_name": a_name, "player_b_name": b_name,
            "line": row.get("line"), "side": row.get("side"), "selection": row.get("selection"),
            "decimal_odds": row.get("decimal_odds"), "quote_id": quote.get("id"),
            "feed_market_key": row.get("feed_market_key"), "feed_line": row.get("feed_line"),
            "model_prob": row.get("model_prob"), "model_prob_raw": row.get("model_prob_raw"), "model_version": row.get("model_version"),
            "is_value": row.get("is_value"), "priced_at": evidence.get("priced_at"),
            "match_prediction_id": prediction_id,
            "match_prediction_at": prediction[1] if prediction else None,
            "match_feature_set_version": prediction[0] if prediction else None,
            # Preserve the inputs actually captured at pricing and prediction time;
            # never reconstruct them from today's mutable history tables.
            "pricing_evidence": evidence,
            "match_prediction": _load(prediction[2]) if prediction else None,
        })
    if not sealed_rows:
        return None
    events = []
    for event_id in event_ids:
        event = resolve_event_start(conn, event_id, moment)
        earliest = earliest_known_start(conn, event_id, moment)
        event["earliest_start_utc"] = _iso(earliest) if earliest else None
        event["players"] = (names[event_id][2], names[event_id][3])
        events.append(event)
    payload = {"schema_version": SCHEMA_VERSION, "run_id": run_id, "match_date": match_date,
               "priced_at": _iso(priced), "sealed_at": _iso(moment), "events": events, "rows": sealed_rows,
               "pricing_inputs_complete": False}
    output_root = default_output_root(root)
    destination = (output_root / match_date / "Prop_Seal" / run_id).resolve()
    skills = Path(__file__).resolve().parents[4] / ".agents" / "skills"
    if str(skills) not in sys.path:
        sys.path.insert(0, str(skills))
    from shared_wong_choi.immutable_snapshot import create_immutable_snapshot
    with tempfile.TemporaryDirectory(prefix="tennis-prop-seal-") as temporary:
        source = Path(temporary)
        (source / SEAL_NAME).write_text(
            json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n",
            encoding="utf-8")
        sealed = create_immutable_snapshot(source, domain="tennis", event_id=match_date,
                                           patterns=[SEAL_NAME], root_name=str(destination), at=moment)
    published = (published_clock or (lambda: datetime.now(timezone.utc)))()  # strictly after publication
    receipt = {"run_id": run_id, "match_date": match_date, "seal_dir": sealed.name,
               "seal_manifest_sha256": hashlib.sha256((sealed / "manifest.json").read_bytes()).hexdigest(),
               "published_at": _iso(published),
               # Re-derived AFTER publication from every observation seen up to published_at.
               "earliest_start_by_event": {
                   str(e): (_iso(t) if (t := earliest_known_start(conn, e, published)) else None)
                   for e in event_ids}}
    with tempfile.TemporaryDirectory(prefix="tennis-prop-seal-receipt-") as temporary:
        source = Path(temporary)
        (source / RECEIPT_NAME).write_text(json.dumps(receipt, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        create_immutable_snapshot(
            source, domain="tennis", event_id=match_date, patterns=[RECEIPT_NAME],
            root_name=str((output_root / match_date / "Prop_Seal_Receipt" / run_id).resolve()), at=published)
    return sealed


def _published_at(directory: Path, seal: dict) -> tuple[datetime, dict] | None:
    """(publish time, {event_id: earliest known start at that time}) from the earliest valid receipt.

    None = no valid receipt, or a receipt without the per-event start map."""
    manifest_sha = hashlib.sha256((directory / "manifest.json").read_bytes()).hexdigest()
    found = []
    base = directory.parents[2] / "Prop_Seal_Receipt" / str(seal["run_id"])
    for file in base.glob(f"*/{RECEIPT_NAME}"):
        if file.parent.name.startswith(".") or file.parent.name.endswith(".tmp"):
            continue
        try:
            raw = file.read_bytes()
            listed = json.loads((file.parent / "manifest.json").read_bytes())["files"]
            if not any(f.get("name") == file.name and f.get("sha256") == hashlib.sha256(raw).hexdigest()
                       for f in listed):
                continue
            data = json.loads(raw)
            if data.get("seal_dir") == directory.name and data.get("seal_manifest_sha256") == manifest_sha:
                moment = _utc(data.get("published_at"))
                starts = data.get("earliest_start_by_event")
                if moment is not None and isinstance(starts, dict):
                    found.append((moment, starts))
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
    return min(found, key=lambda f: f[0]) if found else None


def first_sealed_rows(root, since, until) -> list[dict]:
    """Earliest pre-start sealed row per (event, market, scope, subject, line, side).

    Only published seals are read: a non-hidden directory whose manifest.json lists the file with a
    matching sha256. A row counts only if it has a quote id, its event status is ok, and
    the verified publish time is strictly before the EARLIEST kick-off any observation (seen by then) ever gave.
    First-seen is decided over ALL history; only afterwards is the since/until window applied.
    """
    output_root = default_output_root(root)
    first: dict[tuple, dict] = {}
    for file in sorted(output_root.glob(f"*/Prop_Seal/*/*/{SEAL_NAME}")):
        directory = file.parent
        if directory.name.startswith(".") or directory.name.endswith(".tmp"):
            continue  # unpublished staging directory
        try:
            raw = file.read_bytes()
            manifest = json.loads((directory / "manifest.json").read_bytes())
            if not any(f.get("name") == file.name and f.get("sha256") == hashlib.sha256(raw).hexdigest()
                       for f in manifest["files"]):
                continue
            seal = json.loads(raw)
            receipt = _published_at(directory, seal)  # judged at publish time, not write start
            if receipt is None:
                continue
            sealed_at, receipt_starts = receipt
            starts = {}
            for event in seal["events"]:
                raw_start = receipt_starts.get(str(event["event_id"]))
                earliest = _utc(raw_start)
                if event.get("status") == "ok" and earliest is not None and sealed_at < earliest:
                    starts[event["event_id"]] = raw_start
            for row in seal["rows"]:
                if row["event_id"] not in starts or row.get("quote_id") is None:
                    continue
                key = tuple(row.get(k) for k in KEY_FIELDS)
                if key in first and first[key]["sealed_at_dt"] <= sealed_at:
                    continue
                first[key] = {**row, "sealed_at": seal["sealed_at"], "published_at": _iso(sealed_at), "sealed_at_dt": sealed_at,
                              "match_date": seal["match_date"], "run_id": seal["run_id"],
                              "event_start_utc": starts[row["event_id"]]}
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
    out = []
    for row in first.values():
        row.pop("sealed_at_dt")
        if since <= str(row["match_date"]) <= until:
            out.append(row)
    return sorted(out, key=lambda r: (r["sealed_at"], r["event_id"], str(r["market_key"]), str(r["side"])))
