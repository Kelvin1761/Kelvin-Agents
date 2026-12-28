"""用 2026-12-27 封存賽前輸入離線重出卡。只用舊 SGM 報價，唔讀今場賽果。"""
import argparse
from collections import Counter
from datetime import datetime, timedelta
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

DAY = "2026-12-27"
REPO = Path(__file__).resolve().parents[4]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("snapshot", type=Path)
    ap.add_argument("out", type=Path)
    a = ap.parse_args()
    sys.path[:0] = [str(Path(__file__).resolve().parent), str(REPO / ".agents/skills/nba"),
                    str(REPO / ".agents/skills/nba/nba_daily_auto")]
    from nba_engine import new_base, report, run
    import nba_featured_card as card
    import nba_new_base_features as features
    from nba_schedule import history_cutoff_day
    from nba_sgm_quote import legs_identity, quote_valid

    manifest = json.loads((a.snapshot / "manifest.json").read_bytes())
    if (manifest.get("target_date"), manifest.get("snapshot_role"), manifest.get("completeness")) != (DAY, "production", "complete"):
        raise SystemExit("需要 12-27 已封存嘅完整 production 快照")
    entries = {f["name"]: f for f in manifest["files"]}

    def sealed(filename):
        blob = (a.snapshot / filename).read_bytes()
        entry = entries[filename]
        if len(blob) != entry["bytes"] or hashlib.sha256(blob).hexdigest() != entry["sha256"]:
            raise ValueError(f"封存 hash 錯：{filename}")
        return json.loads(blob)

    _, _, teams, _ = features.load_prior()
    features.espn_records = lru_cache()(features.espn_records)
    run.nba_steady_policy.paused_reason = lambda **_: None
    outputs = {name: a.out / name for name in ("legacy", "official")}
    for folder in outputs.values():
        folder.mkdir(parents=True, exist_ok=True)
    result = {"snapshot": a.snapshot.name, "featured": {}, "sgm": {}, "coverage": {}}
    for tag in manifest["game_tags"]:
        name = f"Game_{tag}_Full_Analysis.md"
        odds = sealed(f"Sportsbet_Odds_{tag}.json")
        package = sealed(f"nba_game_data_{tag}.json")
        archived = sealed(f"{name}.market_legs.json")
        meta = package["meta"]
        if meta.get("season_phase") != "REGULAR_SEASON":
            raise ValueError(f"快照賽事類型矛盾：{tag}")
        tip_day = history_cutoff_day(meta["date"])
        cutoff = (tip_day - timedelta(days=1)).strftime("%m/%d/%Y")
        if cutoff != meta["history_date_to"]:
            raise ValueError(f"封存資料截止日矛盾：{tag}")
        game = {"season": {"type": 2}, **{side: {"abbreviation": team, "id": teams[team]}
                                         for side, team in (("away", odds["away_team"]), ("home", odds["home_team"]))}}
        candidate_quotes = [*archived.get("quote_attempts", {}).values(),
                            (archived.get("selection_diagnostics", {}).get("research_shadow") or {}).get("sgm_quote")]

        def quote(_, payload):
            identity = legs_identity(payload)
            return SimpleNamespace(quote=next((q for q in candidate_quotes if q and q.get("legs_sha256") == identity), None))

        def valid(q, offered, payload):
            now = datetime.fromisoformat(q["captured_at"].replace("Z", "+00:00"))
            return quote_valid(q, offered, payload, now=now)

        legacy_payload = None
        for mode, folder in outputs.items():
            os.environ[new_base.ENV] = "1" if mode == "official" else "0"
            if mode == "official":
                package["new_base"] = features.game_context(meta["roster_season"], cutoff, tip_day, game, package["players"],
                                                            offline=True)
            legs, combo, q, diag = run.analyse(odds, package, quote=quote, valid=valid)
            text = report.render(odds, package, legs, combo, q, diag)
            payload = report.sidecar(text, odds, package, legs, combo, q, diag)
            report.write(str(folder / name), text, payload)
            result["sgm"].setdefault(tag, {})[mode] = [
                f"{leg.player} {leg.label} {leg.line:g}+" for leg in combo]
            if mode == "legacy":
                legacy_payload = payload
            else:
                new_fields = {"p_new_base", "p_official", "official_source", "official_reason"}
                for key in set(legacy_payload) - {"report_sha256"}:
                    actual = payload[key]
                    if key in ("legs", "two_way_legs"):
                        actual = [{k: v for k, v in row.items() if k not in new_fields} for row in actual]
                    if actual != legacy_payload[key]:
                        raise ValueError(f"舊 sidecar 欄變咗：{tag}: {key}")
                source = Counter(leg.official_source for leg in legs)
                reason = Counter(leg.official_reason for leg in legs if leg.official_reason)
                missing = {pid: why for team in package["new_base"].get("missing", {}).values()
                           for pid, why in team.items()}
                priced_ids = {leg.player_id for leg in legs}
                result["coverage"][tag] = {"lines": dict(source), "reasons": dict(reason),
                                           "roster_missing": dict(Counter(missing.values())),
                                           "priced_missing": dict(Counter(why for pid, why in missing.items() if pid in priced_ids)),
                                           "history": package["new_base"].get("source")}
    for mode, folder in outputs.items():
        picks = card.snapshot_picks(folder)
        result["featured"][mode] = [{"game": p["game_tag"], "player": p["player"], "market": p["market"],
                                      "side": p["side"], "line": p["ou_line"]} for p in picks]
        (folder / "featured.txt").write_text(card.card(DAY, picks, trial=mode == "official") + "\n", encoding="utf-8")
    summary = json.dumps(result, ensure_ascii=False, indent=2)
    (a.out / "replay.json").write_text(summary + "\n", encoding="utf-8")
    print(summary)


if __name__ == "__main__":
    main()
