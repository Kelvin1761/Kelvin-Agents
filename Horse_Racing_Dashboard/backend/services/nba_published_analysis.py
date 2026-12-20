"""Read-only analysis from hash-verified, saved pre-tip NBA snapshots."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys


def _ledger_cache():
    auto = Path(__file__).resolve().parents[3] / ".agents" / "skills" / "nba" / "nba_daily_auto"
    if str(auto) not in sys.path:
        sys.path.insert(0, str(auto))
    import nba_ledger_cache
    return nba_ledger_cache


def _time(value):
    try:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return result if result.tzinfo else None
    except (TypeError, ValueError):
        return None


def verified_published_reports(folder, target_date, firewall, *, include_warmup=False, all_publications=False):
    roles = {"production", "final_refresh"} | ({"warmup"} if include_warmup else set())
    root = Path(folder) / "_prediction_snapshots"
    seen = set()
    result = []
    cache = _ledger_cache()
    run = cache.active_run_cache()
    root_resolved = root.resolve() if root.exists() else None
    for manifest_path in sorted(root.glob("*/manifest.json"), reverse=True):
        try:
            manifest = cache.read_json_cached(manifest_path) if run is not None else json.loads(manifest_path.read_text())
            captured = _time(manifest.get("created_at"))
            if (manifest.get("sport") != "nba"
                    or manifest.get("target_date") != target_date
                    or manifest.get("append_only") is not True
                    or manifest.get("snapshot_role") not in roles
                    or not captured or captured > datetime.now(timezone.utc)):
                continue
            files = {row["name"]: row for row in manifest["files"]}
            if len(files) != len(manifest["files"]):
                continue
            for tag in manifest.get("game_tags", []):
                if tag in manifest.get("blocked_game_tags", []):
                    continue
                if ((tag in seen and not all_publications) or not isinstance(tag, str)
                        or not all(c.isalnum() or c == "_" for c in tag)):
                    continue
                names = [f"Game_{tag}_Full_Analysis.md", f"Sportsbet_Odds_{tag}.json",
                         f"Game_{tag}_Full_Analysis.md.market_legs.json", f"nba_game_data_{tag}.json"]
                paths = [manifest_path.parent / name for name in names]
                bad = False
                for path in paths:
                    if not path.is_file():
                        bad = True
                        break
                    resolved = path.resolve()
                    if root_resolved is None or not resolved.is_relative_to(root_resolved):
                        bad = True
                        break
                    if path.stat().st_size != files[path.name]["bytes"]:
                        bad = True
                        break
                    digest = cache.file_sha256(path) if run is not None else hashlib.sha256(path.read_bytes()).hexdigest()
                    if digest != files[path.name]["sha256"]:
                        bad = True
                        break
                if bad:
                    continue
                odds = cache.read_json_cached(paths[1]) if run is not None else json.loads(paths[1].read_text())
                tip = _time(odds.get("event_start_time"))
                if not tip or captured >= tip:
                    continue
                fw_key = None
                if run is not None:
                    fw_key = (
                        "pub_fw",
                        id(firewall),
                        tuple(cache.stat_key(p) for p in paths),
                        captured.isoformat(),
                    )
                    if fw_key in run.values:
                        passed = run.values[fw_key]
                    else:
                        passed, _ = firewall(paths[0], paths[1], validation_time=captured)
                        run.values[fw_key] = passed
                else:
                    passed, _ = firewall(paths[0], paths[1], validation_time=captured)
                if passed is not True:
                    continue
                seen.add(tag)
                result.append((tag, paths[0], paths[1], captured.isoformat()))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return result
