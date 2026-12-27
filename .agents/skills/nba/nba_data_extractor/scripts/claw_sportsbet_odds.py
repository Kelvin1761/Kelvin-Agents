#!/usr/bin/env python3
from __future__ import annotations
import os
os.environ.setdefault('PYTHONUTF8', '1')
import sys
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
"""
claw_sportsbet_odds.py — Sportsbet NBA Zero-Navigation Extractor (Claw Code V2)
Replaces the old manual navigation.

Architecture:
- HTTP API call to get all NBA matches for today
- curl_cffi to spoof browser TLS and fetch raw HTML
- Regex extraction of window.__PRELOADED_STATE__ Redux cache
- Direct parsing of the sportsbook objects

Runs automatically. No manual user steps.
"""
import json
import hashlib
import math
import re
import tempfile
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
try:
    from curl_cffi import requests
except ImportError:
    print("❌ 缺少 curl_cffi 套件。請執行: pip install curl_cffi")
    sys.exit(1)

TEAM_NAMES = {
    "Atlanta Hawks": "ATL", "Boston Celtics": "BOS", "Brooklyn Nets": "BKN", "Charlotte Hornets": "CHA",
    "Chicago Bulls": "CHI", "Cleveland Cavaliers": "CLE", "Dallas Mavericks": "DAL", "Denver Nuggets": "DEN",
    "Detroit Pistons": "DET", "Golden State Warriors": "GSW", "Houston Rockets": "HOU", "Indiana Pacers": "IND",
    "Los Angeles Clippers": "LAC", "LA Clippers": "LAC", "Los Angeles Lakers": "LAL", "Memphis Grizzlies": "MEM", "Miami Heat": "MIA",
    "Milwaukee Bucks": "MIL", "Minnesota Timberwolves": "MIN", "New Orleans Pelicans": "NOP", "New York Knicks": "NYK",
    "Oklahoma City Thunder": "OKC", "Orlando Magic": "ORL", "Philadelphia 76ers": "PHI", "Phoenix Suns": "PHX",
    "Portland Trail Blazers": "POR", "Sacramento Kings": "SAC", "San Antonio Spurs": "SAS", "Toronto Raptors": "TOR",
    "Utah Jazz": "UTA", "Washington Wizards": "WAS"
}

NBA_SKILL_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(NBA_SKILL_DIR))
from nba_schedule import load_espn_schedule

AU_TZ = ZoneInfo("Australia/Sydney")
SPORTSBET_API = "https://www.sportsbet.com.au/apigw/sportsbook-sports/Sportsbook/Sports"
SPORTSBET_COMPETITIONS = (
    {"id": 6927, "slug": "nba"},
    {"id": 3079, "slug": "nba-preseason-matches"},
)

class SportsbetNBAExtractor:
    _INDIVIDUAL = re.compile(r"(.+?)\s*-\s*(Points|Rebounds|Assists|Made Threes)")

    @staticmethod
    def _unavailable(entity):
        """Redux may retain prices after a market/selection is hidden or suspended."""
        return (entity.get("active") is False or entity.get("displayed") is False
                or entity.get("statusCode") not in (None, "A") or entity.get("isOpen") is False
                or any(entity.get(flag) is True for flag in (
                    "isSuspended", "isClosed", "hasBIRStarted", "isLive", "inPlay", "isInPlay")))

    def __init__(self, outdir=".", target_date=None, required_tags=None):
        self.competition_api = f"{SPORTSBET_API}/Competitions"
        self.base_event_url = "https://www.sportsbet.com.au/betting/basketball-us"
        self.competitions = SPORTSBET_COMPETITIONS
        self.outdir = outdir
        self.target_date = target_date
        self.required_tags = None if required_tags is None else set(required_tags)
        self.session = requests.Session(impersonate="chrome120")

    def _parse_matchup_tag(self, raw_name):
        matchup_str = raw_name.lower().replace(" at ", "|")
        parts = matchup_str.split("|")
        if len(parts) != 2:
            return None
        away_name = next((k for k in TEAM_NAMES.keys() if k.lower() == parts[0].strip()), None)
        home_name = next((k for k in TEAM_NAMES.keys() if k.lower() == parts[1].strip()), None)
        if not away_name or not home_name:
            return None
        return f"{TEAM_NAMES[away_name]}_{TEAM_NAMES[home_name]}"

    def _parse_event_datetime(self, raw_value):
        if raw_value in (None, ""):
            return None

        if isinstance(raw_value, (int, float)):
            try:
                ts = float(raw_value)
                if ts > 10_000_000_000:
                    ts /= 1000.0
                return datetime.fromtimestamp(ts, tz=timezone.utc).astimezone(AU_TZ)
            except Exception:
                return None

        if not isinstance(raw_value, str):
            return None

        text = raw_value.strip()
        if not text:
            return None

        candidates = [
            text,
            text.replace("Z", "+00:00"),
            text.replace(" ", "T"),
        ]

        for candidate in candidates:
            try:
                parsed = datetime.fromisoformat(candidate)
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                return parsed.astimezone(AU_TZ)
            except ValueError:
                continue

        for fmt in (
            "%Y-%m-%dT%H:%M:%S.%fZ",
            "%Y-%m-%dT%H:%M:%SZ",
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d",
        ):
            try:
                parsed = datetime.strptime(text, fmt)
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                return parsed.astimezone(AU_TZ)
            except ValueError:
                continue
        return None

    def _extract_event_local_date(self, event):
        candidate_keys = (
            "startTime",
            "startDate",
            "eventStartTime",
            "eventStartDate",
            "advertisedStartTime",
            "advertisedStartDate",
            "scheduledStartTime",
            "openDate",
            "date",
            "displayDate",
        )

        for key in candidate_keys:
            parsed = self._parse_event_datetime(event.get(key))
            if parsed:
                return parsed.strftime("%Y-%m-%d"), parsed.isoformat()

        for key, value in event.items():
            if not isinstance(value, dict):
                continue
            for nested_key in candidate_keys:
                parsed = self._parse_event_datetime(value.get(nested_key))
                if parsed:
                    return parsed.strftime("%Y-%m-%d"), parsed.isoformat()

        return None, None

    def fetch_daily_matches(self):
        print(f"[{datetime.now().strftime('%H:%M:%S')}] 🔍 正在探索 Sportsbet 當日 NBA 賽事...")
        urls = []
        seen_event_ids = set()
        exact_date_hits = 0
        unresolved_date = 0
        reachable_sources = 0
        for competition in self.competitions:
            competition_id = competition["id"]
            competition_url = f"{self.competition_api}/{competition_id}"
            try:
                req = urllib.request.Request(competition_url, headers={'User-Agent': 'Mozilla/5.0'})
                with urllib.request.urlopen(req, timeout=10) as response:
                    data = json.loads(response.read().decode('utf-8'))
                reachable_sources += 1
                events = data.get('events', [])
                competition_slug = competition["slug"]
                for event in events:
                    raw_name = event.get('name', '')
                    event_id = event.get('id', '')
                    if not raw_name or not event_id or event_id in seen_event_ids:
                        continue
                    event_local_date, event_start_time = self._extract_event_local_date(event)
                    if self.target_date and event_local_date and event_local_date != self.target_date:
                        continue
                    if self.target_date and event_local_date == self.target_date:
                        exact_date_hits += 1
                    elif self.target_date and not event_local_date:
                        unresolved_date += 1
                    slug = re.sub(r'[^a-z0-9]+', '-', raw_name.lower()).strip('-')
                    full_url = f"{self.base_event_url}/{competition_slug}/{slug}-{event_id}"
                    seen_event_ids.add(event_id)
                    urls.append({
                        "game_name": raw_name,
                        "url": full_url,
                        "event_id": event_id,
                        "event_local_date": event_local_date,
                        "event_start_time": event_start_time,
                        "tag": self._parse_matchup_tag(raw_name),
                    })
            except Exception as e:
                print(f"⚠️ Sportsbet competition {competition_id} 讀取失敗: {e}")

        if not reachable_sources:
            print("❌ 所有 Sportsbet NBA competition 來源都讀取失敗。")
            return []
        print(f"[{datetime.now().strftime('%H:%M:%S')}] ✅ 成功發現 {len(urls)} 場候選 NBA 賽程！")
        if self.target_date:
            print(
                f"[{datetime.now().strftime('%H:%M:%S')}] 📅 日期檢查: "
                f"{exact_date_hits} 場明確屬於 {self.target_date}"
                + (f" | {unresolved_date} 場缺少開賽時間 metadata" if unresolved_date else "")
            )
        return urls

    def _allowed_tags_from_espn(self):
        if not self.target_date:
            return set()
        tags, reachable = load_espn_schedule(self.target_date)
        return tags if reachable else None

    def _group_json(self, url):
        response = self.session.get(url, timeout=5)
        response.raise_for_status()
        return response.json()

    @staticmethod
    def _group_outcome(selection, individual):
        """Project an active REST selection onto the Redux outcome contract."""
        name = selection["name"].strip()
        price = selection.get("price") or {}
        win = price.get("winPrice", selection.get("winPrice"))
        if price.get("winPriceNum") is not None and price.get("winPriceDen") is not None:
            win = {"num": price["winPriceNum"], "den": price["winPriceDen"]}
        if isinstance(win, dict):
            num, den = win["num"], win["den"]
            if not all(type(x) in (float, int) and math.isfinite(x) and x > 0 for x in (num, den)):
                raise ValueError("invalid fractional price")
        elif type(win) not in (int, float) or not math.isfinite(win) or win <= 1:
            raise ValueError("invalid price")

        outcome = {"id": selection["id"], "name": name, "winPrice": win,
                   "externalId": selection.get("externalId") or selection["id"]}
        if not name:
            raise ValueError("missing selection name")
        if individual:
            # REST may put the player before Over/Under and the line in price.
            side = re.search(r"\b(Over|Under)(?:\s+\+?(\d+\.5)0*)?$", name)
            if not side:
                raise ValueError("missing side")
            if side.group(2) is not None:
                outcome["name"] = name[:side.start()] + side.group(1) + " +" + side.group(2)
            if side.group(2) is None:
                lines = set()
                for obj in (selection, price):
                    for key in ("handicap", "handicapValue", "displayHandicap", "line"):
                        line = obj.get(key)
                        if isinstance(line, dict):
                            line = line.get("display") or line.get("value")
                        match = re.fullmatch(r"\+?(\d+\.5)0*", str(line).strip())
                        if match:
                            lines.add(match.group(1))
                if len(lines) != 1:
                    raise ValueError("missing or conflicting half-point line")
                outcome["handicap"] = {"display": "+" + lines.pop()}
        return outcome

    @staticmethod
    def _milestone_player(label):
        label = re.sub(r'\s*[+-]?\d+\.50*\s*$', '', label).strip()
        return label.replace(" Over", "").replace(" Under", "")

    @classmethod
    def _leg_key(cls, outcome, individual):
        """Deduplicate reissued ids even when only one feed prefixes the player."""
        label = (outcome.get("name") or "").strip()
        if not individual:
            return cls._milestone_player(label)
        side = re.search(r"\b(Over|Under)\b", label)
        hc = outcome.get("handicap") or {}
        line = hc.get("display") or hc.get("value") if isinstance(hc, dict) else hc
        match = re.search(r"(\d+\.5)0*\b", f"{label} {line}")
        if side and match:
            return side.group(1), match.group(1)
        raise ValueError("invalid O/U label")

    @staticmethod
    def _group_id(entity):
        value = entity["id"]
        if type(value) not in (int, str) or not str(value).strip():
            raise ValueError("invalid id")
        return str(value)

    def _group_selections(self, row, event_id, individual, outcomes, existing):
        """Stage one response row, skipping bad selections without losing later players."""
        legs = {}
        ids = set()
        incomplete = False
        for selection in row["selections"]:
            try:
                if (str(selection.get("eventId", event_id)) != str(event_id)
                        or str(selection.get("marketId", row["id"])) != str(row["id"])):
                    incomplete = True
                    continue
                if self._unavailable(selection):
                    continue
                oid = self._group_id(selection)
                if oid in outcomes and oid not in existing:
                    raise ValueError("outcome belongs to another market")
                outcome = self._group_outcome(selection, individual)
                if not individual:
                    label = outcome["name"]
                    milestone = re.search(r'(\d+)\+', row["name"])
                    suffix = re.search(r'\b(Over|Under)(?:\s+\+?(\d+\.5)0*)?$', label)
                    if (re.search(r'\bUnder\b', label, re.I)
                            or (suffix and suffix.group(2) and milestone
                                and float(suffix.group(2)) + 0.5 != int(milestone.group(1)))):
                        raise ValueError("contradictory milestone")
                key = self._leg_key(outcome, individual)
                if key and oid not in ids:
                    legs.setdefault(key, outcome)
                    ids.add(oid)
            except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
                incomplete = True
        return legs, incomplete

    @classmethod
    def _market_key(cls, name):
        # Use the same player/stat identity as the formatter, even if the id changes.
        match = cls._INDIVIDUAL.fullmatch(name.strip())
        return match.groups() if match else name.strip()

    def _merge_group_row(self, row, event_id, markets, outcomes, names):
        """Keep one snapshot per O/U market. Only milestones merge player by player."""
        name = row["name"].strip()
        if not name:
            raise ValueError("missing market name")
        if (self._classify_market(name) not in {"points", "rebounds", "assists", "threes_made"}
                or str(row.get("eventId", event_id)) != str(event_id)):
            return False
        mid = self._group_id(row)
        key = self._market_key(name)
        if self._unavailable(row):
            markets.pop(mid, None)
            if names.get(key) == mid:
                names.pop(key, None)
            return False
        if not isinstance(row["selections"], list):
            raise ValueError("missing selections")
        if not row["selections"]:
            markets.pop(mid, None)
            if names.get(key) == mid:
                names.pop(key, None)
            return True
        individual = "+" not in name
        old_id = names.get(key, mid)
        old = markets.get(old_id, {})
        if (any(old.get(flag) is True for flag in ("hasBIRStarted", "isLive", "inPlay", "isInPlay"))
                or self._market_key(old.get("name", name)) != key
                or (old.get("eventId") is not None and str(old["eventId"]) != str(event_id))
                or (old_id != mid and mid in markets)):
            return True

        existing = {str(i) for i in old.get("outcomeIds", [])}
        if any(any(outcomes.get(oid, {}).get(flag) is True for flag in
                   ("hasBIRStarted", "isLive", "inPlay", "isInPlay")) for oid in existing):
            return True
        legs, incomplete = self._group_selections(row, event_id, individual, outcomes, existing)
        if individual and len({line for _, line in legs}) > 1:
            raise ValueError("conflicting O/U lines")
        # Preserve known external identifiers only when the internal identity matches.
        for outcome in legs.values():
            oid = str(outcome["id"])
            prior = outcomes.get(oid, {}) if oid in existing and old_id == mid else {}
            if outcome.get("externalId") == outcome["id"] and prior.get("externalId"):
                outcome["externalId"] = prior["externalId"]
            if individual:
                player = self._INDIVIDUAL.fullmatch(name).group(1).strip()
                prefix = player + " "
                if outcome["name"].startswith(prefix):
                    outcome["name"] = outcome["name"][len(prefix):]
        markets.pop(old_id, None)
        names.pop(key, None)
        if not legs:
            return incomplete
        external = row.get("externalId") or (old.get("externalId") if old_id == mid else None) or row["id"]
        market = {"id": row["id"], "eventId": event_id, "name": name,
                  "sameGameMultiEnabled": row.get("sameGameMultiEnabled", old.get("sameGameMultiEnabled", False)),
                  "externalId": external, "outcomeIds": []}
        for outcome in legs.values():
            outcomes[str(outcome["id"])] = outcome
            market["outcomeIds"].append(outcome["id"])
        markets[mid] = market
        names[key] = mid
        return incomplete

    def _merge_group_markets(self, sportsbook, event_id, rows):
        markets = sportsbook.setdefault("markets", {})
        outcomes = sportsbook.setdefault("outcomes", {})
        names = {self._market_key(m.get("name", "")): key for key, m in markets.items()
                 if m.get("eventId") is None or str(m["eventId"]) == str(event_id)}
        incomplete = False
        # Process suspended rows first so a reissued open market wins regardless of order.
        def closed(row):
            return (isinstance(row, dict) and (self._unavailable(row) or
                    (isinstance(row.get("selections"), list) and bool(row["selections"])
                     and all(isinstance(s, dict) and self._unavailable(s) for s in row["selections"]))))

        for row in sorted(rows, key=lambda r: 0 if closed(r) else 1):
            try:
                incomplete |= self._merge_group_row(row, event_id, markets, outcomes, names)
            except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
                incomplete = True
        return incomplete

    def _add_player_groups(self, sportsbook, event_id, captured_at, event_start_time=None):
        """The HTML may hydrate only Top Markets. Discover the other tabs per event."""
        start = self._parse_event_datetime(event_start_time)
        if start and datetime.now(timezone.utc) >= start:
            return "skipped_live", captured_at
        base = f"{SPORTSBET_API}/Events/{event_id}"
        incomplete = False
        try:
            card = self._group_json(
                f"{base}/SportCard?displayWinnersPriceMkt=true&includeLiveMarketGroupings=false&includeCollection=true")
            event = card.get("event") if isinstance(card.get("event"), dict) else card
            if str(event.get("id", event_id)) != str(event_id):
                raise ValueError("wrong event")
            if (self._unavailable(card) or self._unavailable(event)
                    or card.get("bettingStatus", "PRICED") != "PRICED"
                    or event.get("bettingStatus", card.get("bettingStatus")) != "PRICED"
                    or event.get("statusCode", card.get("statusCode")) != "A"):
                return "skipped_live", captured_at
            groups = card.get("marketGrouping", event.get("marketGrouping"))
            if not isinstance(groups, list):
                raise ValueError("missing marketGrouping")
            ids = set()
            for group in groups:
                if not isinstance(group, dict) or not isinstance(group.get("name"), str):
                    continue
                if re.fullmatch(r"Player (?:Points|Rebounds|Assists|Three(?: Point(?:ers|s)?)?)(?: Markets)?",
                                group["name"].strip(), re.I):
                    group_id = str(group.get("id") or group.get("marketGroupingId"))
                    if self._unavailable(group) or not group_id.isdigit():
                        incomplete = True
                        continue
                    ids.add(group_id)
            if not ids:
                return "no_tabs", captured_at
        except Exception as exc:  # Optional tab discovery must never block HTML.
            print(f"   ⚠️ SportCard {event_id}: {exc}")
            return "failed", captured_at

        failed = 0
        for group_id in sorted(ids):
            try:
                if start and datetime.now(timezone.utc) >= start:
                    return "skipped_live", captured_at
                body = self._group_json(f"{base}/MarketGroupings/{group_id}/Markets")
                completed = datetime.now(timezone.utc)
                if start and completed >= start:
                    return "skipped_live", captured_at
                rows = body.get("markets") if isinstance(body, dict) else body
                if not isinstance(rows, list):
                    raise ValueError("missing markets")
                captured_at = completed.isoformat()
                if self._merge_group_markets(sportsbook, event_id, rows):
                    incomplete = True
            except Exception as exc:  # Keep successful tabs and the original HTML.
                failed += 1
                print(f"   ⚠️ MarketGroupings {event_id}/{group_id}: {exc}")
        if failed and failed == len(ids):
            return "failed", captured_at
        return ("partial" if failed or incomplete else "ok"), captured_at

    def traverse_and_extract(self, matches):
        all_odds_data = {}
        for idx, match in enumerate(matches, 1):
            game_name = match["game_name"]
            url = match["url"]
            print(f"\n[{idx}/{len(matches)}] 🕵️ 讀取賽事: {game_name}")
            try:
                resp = self.session.get(url, timeout=15)
                captured_at = datetime.now(timezone.utc).isoformat()
                html = resp.text
                
                idx_state = html.find("window.__PRELOADED_STATE__ = ")
                if idx_state == -1:
                    print(f"   ⚠️ 失敗：頁面內找不到 __PRELOADED_STATE__")
                    continue
                    
                start = idx_state + len("window.__PRELOADED_STATE__ = ")
                end = html.find("\n", start)
                state_str = html[start:end].strip()
                if state_str.endswith(";"): state_str = state_str[:-1]
                
                state = json.loads(state_str)
                sportsbook = state.get("entities", {}).get("sportsbook", {})
                
                group_status, source_at = self._add_player_groups(
                    sportsbook, match.get("event_id"), captured_at, match.get("event_start_time"))
                extracted = self._parse_normalized_markets(sportsbook, event_id=match.get("event_id"))
                # Ledger-only: Sportsbet external ids, so a published SGM can be
                # re-priced with Sportsbet's public multi-pricer (no login).
                self._sgm_context = self._sgm_pricing_context(sportsbook, match.get("event_id"))
                
                if extracted:
                    # Format matching Wong Choi
                    cleaned = self._clean_markets(extracted)
                    
                    # Split game name into Away/Home
                    matchup_str = game_name.lower().replace(" at ", "|")
                    parts = matchup_str.split("|")
                    if len(parts) == 2:
                        away_name = next(k for k in TEAM_NAMES.keys() if k.lower() == parts[0].strip())
                        home_name = next(k for k in TEAM_NAMES.keys() if k.lower() == parts[1].strip())
                        away_abbr = TEAM_NAMES[away_name]
                        home_abbr = TEAM_NAMES[home_name]
                        
                        formatted = self._format_as_sportsbet(game_name, away_abbr, home_abbr, cleaned, match)
                        formatted["two_way_capture"]["group_api"] = group_status
                        formatted["research_markets"] = self._research_markets(
                            sportsbook, match.get("event_id"), captured_at)
                        # Research-only: never change existing odds or clocks if
                        # a source identity cannot be captured safely.
                        try:
                            receipt = self._research_source_capture(
                                sportsbook, match.get("event_id"), source_at, extracted, formatted)
                            if receipt is not None:
                                formatted["research_source_capture"] = receipt
                        except Exception:  # noqa: BLE001 - optional evidence must not block extraction
                            pass
                        all_odds_data[f"{away_abbr}_{home_abbr}"] = formatted
                        print(f"   ✅ 成功提取 {len(cleaned)} 種類別，已格式化為 {away_abbr} @ {home_abbr}")
                    else:
                        print(f"   ⚠️ 失敗：無法解析球隊名稱 {game_name}")
                else:
                    print(f"   ⚠️ 失敗：未能解析到 Player Props 數據。")
            except Exception as e:
                print(f"   ⚠️ 讀取時發生錯誤: {e}")
                
        return all_odds_data

    def _research_markets(self, sportsbook, event_id, captured_at):
        """Capture raw full-game market sides separately from all decision inputs."""
        # Player O/U two-way prices already live in `player_props_two_way`
        # (one source per concept); this block adds only game-level markets.
        result = {"captured_at": captured_at, "game_totals": [], "game_spreads": []}
        outcomes = sportsbook.get("outcomes") or {}
        for market in (sportsbook.get("markets") or {}).values():
            if self._unavailable(market):
                continue
            market_event = market.get("eventId")
            if event_id is not None and market_event is not None and str(market_event) != str(event_id):
                continue
            name = market.get("name", "")
            if name == "Total Points":
                category = "game_totals"
            elif name in {"Line", "Line Betting", "Handicap Betting"}:
                category = "game_spreads"
            else:
                continue
            sides = []
            for outcome_id in market.get("outcomeIds", []):
                outcome = outcomes.get(str(outcome_id)) or {}
                if not outcome or self._unavailable(outcome):
                    continue
                price = outcome.get("winPrice")
                try:
                    if isinstance(price, dict):
                        denominator = float(price["den"])
                        price = round(1 + float(price["num"]) / denominator, 2) if denominator > 0 else None
                    elif type(price) not in (int, float):
                        price = None
                except (KeyError, TypeError, ValueError, OverflowError):
                    price = None
                handicap = outcome.get("handicap")
                line = handicap.get("display", handicap.get("value")) if isinstance(handicap, dict) else handicap
                if outcome.get("name") and price is not None:
                    sides.append({"name": outcome["name"], "line": line, "price": price})
            if sides:
                result[category].append({"market": name, "selections": sides})
        return result

    def _research_source_capture(self, sportsbook, event_id, captured_at, extracted, formatted):
        """Minimised projection timed at the last response used (HTML or group).
        Local clock only, not independent proof.

        Map only uniquely identified active sources that survived the existing
        normalized parser and market classifier. Ambiguous fields remain absent.
        Do not preserve HTML, response headers, cookies, or unrelated entities.
        """
        at = datetime.fromisoformat(captured_at.replace('Z', '+00:00'))
        if at.utcoffset() is None or not isinstance(event_id, (int, str)) or isinstance(event_id, bool) or not str(event_id).strip():
            return None
        markets, outcomes = sportsbook.get('markets') or {}, sportsbook.get('outcomes') or {}
        if not isinstance(markets, dict) or not isinstance(outcomes, dict):
            return None
        # The source response can reuse an outcome under a different event
        # or a suspended/unclassified market. Count before filtering it.
        from collections import Counter
        refs = Counter()
        for other in markets.values():
            if not isinstance(other, dict):
                return None
            ids = other.get('outcomeIds', [])
            if not isinstance(ids, list) or any(type(key) not in (str, int) or not str(key).strip() for key in ids):
                return None
            refs.update(str(key) for key in ids)
        ambiguous = {k for k, n in refs.items() if n > 1}
        candidates = {}
        observed = Counter()
        for market_id, market in markets.items():
            if not isinstance(market, dict) or self._unavailable(market):
                continue
            name = market.get('name')
            if (not isinstance(name, str) or self._classify_market(name) is None
                    or (market.get('eventId') is not None and str(market['eventId']) != str(event_id))
                    or name not in extracted):
                continue
            for outcome_id in market.get('outcomeIds') or []:
                outcome = outcomes.get(str(outcome_id))
                if not isinstance(outcome, dict) or self._unavailable(outcome):
                    continue
                selection = outcome.get('name')
                if not isinstance(selection, str) or not selection:
                    continue
                handicap = outcome.get('handicap')
                if handicap and isinstance(handicap, dict):
                    selection = f"{selection} {handicap.get('display') or handicap.get('value')}"
                selection = selection.strip()
                # Count before any provenance/price rejection. Otherwise two
                # same-price source legs can accidentally appear unique.
                identity = (name, selection)
                observed[identity] += 1
                if str(outcome_id) in ambiguous:
                    continue
                if any(key in outcome and (type(outcome[key]) not in (str, int)
                                           or str(outcome[key]) != str(expected))
                       for key, expected in (('eventId', event_id), ('marketId', market_id), ('id', outcome_id))):
                    continue
                if ('id' in market and (type(market['id']) not in (str, int)
                                         or str(market['id']) != str(market_id))):
                    continue
                price = outcome.get('winPrice')
                if isinstance(price, dict):
                    num, den = price.get('num'), price.get('den')
                    if (type(num) not in (int, float) or type(den) not in (int, float)
                            or not math.isfinite(num) or not math.isfinite(den) or den <= 0):
                        continue
                    raw_price = {'num': num, 'den': den}
                    normal_price = str(round(1 + num / den, 2))
                elif type(price) in (int, float) and math.isfinite(price):
                    raw_price, normal_price = price, str(price)
                else:
                    continue
                candidates.setdefault(identity, []).append({
                    'market_id': str(market_id), 'outcome_id': str(outcome_id),
                    '_event_bound': market.get('eventId') is not None, 'market': name, 'selection': selection,
                    'source_price': raw_price, 'normalized_price': normal_price,
                })
        rows = [{k: v for k, v in values[0].items() if k != '_event_bound'}
                for (name, selection), values in sorted(candidates.items())
                if observed[name, selection] == 1 and len(values) == 1 and values[0]['_event_bound']
                and extracted.get(name, {}).get(selection) == values[0]['normalized_price']
                and float(values[0]['normalized_price']) > 1]
        if not rows:
            return None
        normalized = {key: formatted.get(key) for key in ('game_lines', 'player_props', 'player_props_two_way')}
        raw = json.dumps(normalized, sort_keys=True, ensure_ascii=False,
                         separators=(',', ':'), allow_nan=False).encode('utf-8')
        return {'version': 1, 'source': 'sportsbet_response_projection',
                'mapping_scope': 'partial_unverified', 'event_id': str(event_id), 'response_completed_at_utc': at.astimezone(timezone.utc).isoformat(),
                'normalized_odds_sha256': hashlib.sha256(raw).hexdigest(),
                'source_rows': rows, 'ambiguous_rows_omitted': len(ambiguous) + sum(n > 1 for n in observed.values())}

    @staticmethod
    def _sgm_pricing_context(sportsbook, event_id):
        """External ids for /apigw/multi-pricer/combinations/price.

        Returns {"event": {...ids}, "outcomes": {market name: {selection: ids}}}
        with selection names built exactly like _parse_normalized_markets.
        """
        try:
            events = sportsbook.get("events", {}) or {}
            event = events.get(str(event_id)) or {}
            competition = (sportsbook.get("competitions", {}) or {}).get(
                str(event.get("competitionId"))) or {}
            klass = (sportsbook.get("classes", {}) or {}).get(
                str(competition.get("classId"))) or {}
            outcomes_db = sportsbook.get("outcomes", {}) or {}
            outcomes = {}
            for market in (sportsbook.get("markets", {}) or {}).values():
                if SportsbetNBAExtractor._unavailable(market):
                    continue
                if market.get("eventId") not in (None, event_id) and str(market.get("eventId")) != str(event_id):
                    continue
                ids = {}
                for out_id in market.get("outcomeIds", []):
                    out = outcomes_db.get(str(out_id), {})
                    if SportsbetNBAExtractor._unavailable(out):
                        continue
                    name = out.get("name", "")
                    hc = out.get("handicap")
                    if hc and isinstance(hc, dict):
                        name = f"{name} {hc.get('display') or hc.get('value')}"
                    if name and out.get("externalId") and market.get("externalId"):
                        ids[name.strip()] = {
                            "market_external_id": market["externalId"],
                            "outcome_external_id": out["externalId"],
                        }
                if ids:
                    outcomes[market.get("name", "")] = ids
            return {
                "event": {
                    "class_external_id": klass.get("externalId"),
                    "competition_external_id": competition.get("externalId"),
                    "event_external_id": event.get("externalId"),
                    "same_game_multi": any(
                        m.get("sameGameMultiEnabled") for m in (sportsbook.get("markets", {}) or {}).values()
                    ),
                },
                "outcomes": outcomes,
            }
        except Exception:  # noqa: BLE001 - ledger metadata must never break extraction
            return {"event": {}, "outcomes": {}}

    def _parse_normalized_markets(self, sportsbook, event_id=None):
        """
        Parse normalized Redux sportsbook entities into structured market data.

        Sportsbet has TWO distinct market formats:
        ─────────────────────────────────────────────────────────────────
        TYPE A: Individual Player O/U  (e.g. "LaMelo Ball - Points")
          → Selections: "Over +22.5" / "Under +22.5"
          → Line comes from handicap object on the outcome
          → Market name format: "{Player Name} - {Category}"

        TYPE B: Multi-Player Milestone  (e.g. "To Score 5+ Points",
                "To Record 4+ Rebounds", "3+ Made Threes")
          → Selections: Player names (each a separate outcome)
          → Line comes from the market name itself  (N+)
          → Market name format: "To Score/Record N+ ..." or "N+ Made Threes"
        ─────────────────────────────────────────────────────────────────
        Both must be parsed correctly and mapped to the right prop category
        WITHOUT cross-contamination.
        """
        structured = {}
        markets = sportsbook.get("markets", {})
        outcomes_db = sportsbook.get("outcomes", {})

        for m_id, m_data in markets.items():
            if self._unavailable(m_data):
                continue
            if event_id is not None and m_data.get("eventId") not in (None, event_id) and str(m_data.get("eventId")) != str(event_id):
                continue
            name = m_data.get("name", "")
            if not any(x in name for x in ['Point', 'Rebound', 'Assist', 'Match Betting',
                                            'Line', 'Handicap', 'Threes', 'Three']):
                continue

            sels = {}
            for out_id in m_data.get("outcomeIds", []):
                out_data = outcomes_db.get(str(out_id), {})
                if self._unavailable(out_data):
                    continue
                s_name = out_data.get("name", "")

                price_val = None
                win_price = out_data.get("winPrice")
                if isinstance(win_price, dict) and "num" in win_price and "den" in win_price:
                    num = float(win_price["num"])
                    den = float(win_price["den"])
                    if den > 0:
                        price_val = round(1 + (num / den), 2)
                elif type(win_price) in [int, float]:
                    price_val = win_price

                hc_obj = out_data.get("handicap")
                if hc_obj and isinstance(hc_obj, dict):
                    hc = hc_obj.get("display") or hc_obj.get("value")
                    s_name = f"{s_name} {hc}"

                if price_val and s_name:
                    sels[s_name.strip()] = str(price_val)

            if sels:
                structured[name] = sels

        return structured

    # ── Market Classification Helpers ────────────────────────────────────
    # These patterns are derived from actual Sportsbet Redux state dumps.
    #
    # TYPE A (Individual Player O/U) — "{Player} - Points/Rebounds/..."
    #   Selections: "Over +22.5", "Under +22.5"
    #
    # TYPE B (Multi-Player Milestone)
    #   Points:   "To Score N+ Points"  (EXCLUDE quarter/half/minute variants)
    #   Rebounds:  "To Record N+ Rebounds"
    #   Assists:  "To Record N+ Assists"
    #   Threes:   "N+ Made Threes"
    #
    # POISON markets to EXCLUDE:
    #   "1st Quarter - To Score N+ Points"  (quarter milestone)
    #   "Player to Score N+ Points in the First 3 Minutes" (minute milestone)
    #   "1st Half Total Points", "Away Team Total Points" (team totals)
    #   "Total Points Odd / Even", "Race to N Points" (game-level)
    #   "{Player} - 1st Qtr Points" (quarter-level player prop)

    _EXCLUDE_KEYWORDS = frozenset([
        'Quarter', 'Half', 'Qtr', 'Total', 'Race to', 'Odd', 'Even',
        'First Team', 'Minute', '3 Minutes', 'Away Team', 'Home Team',
    ])

    def _is_excluded(self, m_name: str) -> bool:
        """Return True if a market name contains any exclusion keyword."""
        return any(kw in m_name for kw in self._EXCLUDE_KEYWORDS)

    def _classify_market(self, m_name: str) -> str | None:
        """
        Classify a Sportsbet market name into a canonical category.
        Returns one of: 'points', 'rebounds', 'assists', 'threes_made',
                         'match_betting', 'line', or None (skip).
        """
        # ── Game-level markets ───────────────────────────────────────
        # Only the named full-game markets may supply game context. Quarter/
        # half moneylines and alternate handicaps are different contracts.
        if m_name == "Match Betting":
            return "match_betting"
        if m_name in {"Line", "Line Betting", "Handicap Betting"}:
            return "line"

        # ── Skip junk / game-level / quarter / half markets ──────────
        if self._is_excluded(m_name):
            return None

        # Accept only the two documented full-game contract shapes. The plus
        # in a milestone is part of its threshold, not a combined-stat market.
        individual = self._INDIVIDUAL.fullmatch(m_name)
        if individual:
            player, stat = individual.groups()
            if re.search(r"\+|\b(?:points?|rebounds?|assists?|pts|reb|ast|steals?|blocks?|double|triple|threes?)\b", player, re.I):
                return None
            return {"Points": "points", "Rebounds": "rebounds",
                    "Assists": "assists", "Made Threes": "threes_made"}[stat]

        milestone = re.fullmatch(
            r"(?:To Score (\d+)\+ (Points)|To Record (\d+)\+ (Rebounds|Assists)|(\d+)\+ (Made Threes))",
            m_name,
        )
        if milestone:
            stat = milestone.group(2) or milestone.group(4) or milestone.group(6)
            return {"Points": "points", "Rebounds": "rebounds",
                    "Assists": "assists", "Made Threes": "threes_made"}[stat]
        return None

    def _clean_markets(self, raw_markets):
        """
        Classify raw sportsbet market names into canonical categories.
        Uses strict ordering (Threes before Points) to prevent cross-contamination.
        """
        cleaned = {
            "Points": {}, "Rebounds": {}, "Assists": {},
            "Threes Made": {}, "Game Lines": {}
        }
        _cat_to_key = {
            "points": "Points", "rebounds": "Rebounds", "assists": "Assists",
            "threes_made": "Threes Made", "match_betting": "Game Lines",
            "line": "Game Lines",
        }

        for m_name, sels in raw_markets.items():
            cat = self._classify_market(m_name)
            if cat is None:
                continue

            target_key = _cat_to_key[cat]
            if cat == "match_betting":
                cleaned["Game Lines"]["Match Betting"] = sels
            elif cat == "line":
                cleaned["Game Lines"]["Line"] = sels
            else:
                cleaned[target_key][m_name] = sels

        # Remove empty categories
        return {k: v for k, v in cleaned.items() if v}

    def _format_as_sportsbet(self, raw_game_name, away_abbr, home_abbr, cleaned_markets, match_meta=None):
        """
        Converts sportsbet internal dict into the standard Sportsbet_Odds JSON
        format expected by downstream (generate_nba_reports.py).

        Handles both market formats:
        - TYPE A (Individual O/U):  "LaMelo Ball - Points"
            → selections have handicap (e.g. "Over +22.5")
            → player name is in the market name before " - "
        - TYPE B (Multi-Player Milestone):  "To Score 5+ Points"
            → line value (e.g. 5) is in the market name
            → selection names ARE the player names
        """
        import re

        formatted = {
            "source": "Sportsbet_Extractor",
            "extraction_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "captured_at_utc": datetime.now(timezone.utc).isoformat(),
            "target_analysis_date": self.target_date,
            "sportsbet_event_id": match_meta.get("event_id") if match_meta else None,
            "event_local_date": match_meta.get("event_local_date") if match_meta else None,
            "event_start_time": match_meta.get("event_start_time") if match_meta else None,
            "matchup": f"{away_abbr} @ {home_abbr}",
            "away_team": away_abbr,
            "home_team": home_abbr,
            "game_lines": {},
            "player_props": {}
        }

        # ── Game lines ───────────────────────────────────────────────
        gl = cleaned_markets.get("Game Lines", {})
        if "Line" in gl:
            line_keys = list(gl["Line"].keys())
            if line_keys:
                for k in line_keys:
                    match = re.search(r"\s([+-]\d+(?:\.\d+)?)$", k)
                    if match and TEAM_NAMES.get(k[:match.start()].strip()) == away_abbr:
                        formatted["game_lines"]["spread_away"] = match.group(1)
                        break
        if "Match Betting" in gl:
            for k, v in gl["Match Betting"].items():
                if away_abbr in TEAM_NAMES.get(k, k):
                    formatted["game_lines"]["ml_away"] = str(v)
                elif home_abbr in TEAM_NAMES.get(k, k):
                    formatted["game_lines"]["ml_home"] = str(v)

        # ── Player Props ─────────────────────────────────────────────
        pp = {"points": {}, "rebounds": {}, "assists": {}, "threes_made": {}}
        two_way = {"points": {}, "rebounds": {}, "assists": {}, "threes_made": {}}
        available_sides = {"points": {}, "rebounds": {}, "assists": {}, "threes_made": {}}
        sgm_ctx = getattr(self, "_sgm_context", None) or {"event": {}, "outcomes": {}}
        sgm_ids = {}
        under_ids = {}

        def _remember_ids(category, player, line, market_name, selection_name, *, under=False):
            ids = (sgm_ctx.get("outcomes") or {}).get(market_name, {}).get(selection_name)
            if ids:
                target = under_ids if under else sgm_ids
                target.setdefault(category, {}).setdefault(player, {})[str(line)] = ids
        cat_map = {
            "Points": "points", "Rebounds": "rebounds",
            "Assists": "assists", "Threes Made": "threes_made",
        }

        for sp_cat, mapped_cat in cat_map.items():
            cat_data = cleaned_markets.get(sp_cat, {})
            for market_name, selections in cat_data.items():

                # ─── Detect market TYPE ──────────────────────────────
                # TYPE A: "{Player Name} - {Category}"
                #   e.g. "LaMelo Ball - Points", "Bam Adebayo - Rebounds"
                #   Selections: "Over +22.5" @1.85, "Under +22.5" @1.95
                type_a_match = self._INDIVIDUAL.fullmatch(market_name)

                # TYPE B: "To Score N+ Points", "To Record N+ Rebounds",
                #          "N+ Made Threes"
                #   Selections: player names
                type_b_match = re.fullmatch(r'(?:To Score |To Record )?(\d+)\+ (?:Points|Rebounds|Assists|Made Threes)', market_name)
                if self._classify_market(market_name) != mapped_cat:
                    continue

                if type_a_match:
                    # ─── TYPE A: Individual Player O/U ────────────────
                    player_name = type_a_match.group(1).strip()
                    sides = {}
                    for sel_name, odds in selections.items():
                        # Extract line from selection name: "Over +22.5" → "22.5"
                        line_match = re.search(r'([+-]?\d+\.5)', sel_name)
                        if line_match:
                            side = (
                                "under" if "Under" in sel_name
                                else "over" if "Over" in sel_name
                                else None
                            )
                            if side:
                                sides.setdefault(line_match.group(1).replace("+", ""), {})[side] = str(odds)
                        # player_props keeps only "Over" lines (picks are unchanged);
                        # Under odds and pricing ids are kept separately.
                        if "Under" in sel_name:
                            if line_match:
                                _remember_ids(mapped_cat, player_name, line_match.group(1).replace("+", ""),
                                              market_name, sel_name, under=True)
                            continue
                        if line_match:
                            line_val = line_match.group(1).replace("+", "")
                            if player_name not in pp[mapped_cat]:
                                pp[mapped_cat][player_name] = {"lines": {}}
                            pp[mapped_cat][player_name]["lines"][str(line_val)] = str(odds)
                            _remember_ids(mapped_cat, player_name, line_val, market_name, sel_name)
                    for line_val, pair in sides.items():
                        available_sides[mapped_cat].setdefault(player_name, {})[line_val] = pair
                        if "over" in pair and "under" in pair:
                            two_way[mapped_cat].setdefault(player_name, {})[line_val] = pair

                elif type_b_match:
                    # ─── TYPE B: Multi-Player Milestone ───────────────
                    line_val = type_b_match.group(1)
                    for player_name, odds in selections.items():
                        # Clean player name (remove any trailing handicap artifacts)
                        clean_player = self._milestone_player(player_name)
                        if not clean_player:
                            continue
                        if clean_player not in pp[mapped_cat]:
                            pp[mapped_cat][clean_player] = {"lines": {}}
                        pp[mapped_cat][clean_player]["lines"][str(line_val)] = str(odds)
                        _remember_ids(mapped_cat, clean_player, line_val, market_name, player_name)

        formatted["player_props"] = pp
        # Market-evaluation data only; no report/pick code reads this key.
        # "{Player} - Points" O/U markets (Over/Under at X.5) are priced on
        # both sides, so they can be de-vigged; Over X.5 is the same event as
        # the milestone "X+0.5+".  The "To Score N+" milestone ladders list
        # player names only (no Under / "No" side), so a milestone price can
        # never be de-vigged per line.
        formatted["player_props_available_sides"] = {category: players for category, players in available_sides.items() if players}
        formatted["player_props_two_way"] = {
            category: players for category, players in two_way.items() if players
        }
        # Ledger-only: ids to quote Sportsbet's own SGM price for a combo.
        formatted["sgm_pricing"] = {
            **(sgm_ctx.get("event") or {}),
            # Both keyed by category -> player -> line. Keep Over / X+ in
            # outcomes and never overwrite those ids with the Under leg.
            "outcomes": sgm_ids,
            "outcomes_under": under_ids,
        }
        formatted["two_way_capture"] = {
            "version": 1,
            "ou_pairs": sum(len(lines) for players in two_way.values() for lines in players.values()),
            "milestone_ladders": "one_sided_no_devig",
        }
        return formatted

    def run(self) -> int:
        matches = self.fetch_daily_matches()
        if not matches:
            print("❌ 沒有發現任何 NBA 賽事，程式終止。")
            return 75

        allowed_tags = (self._allowed_tags_from_espn() if self.required_tags is None
                        else self.required_tags)
        if allowed_tags is None:
            print("❌ ESPN 賽程不完整，停止抓盤並重試。")
            return 75
        if allowed_tags:
            print(f"📅 目標日期白名單: {len(allowed_tags)} 個 ESPN tags — {sorted(allowed_tags)}")
        if self.required_tags is not None:
            matches = [m for m in matches if m.get("tag") in self.required_tags]
        if self.target_date:
            strict_matches = [m for m in matches if m.get("event_local_date") == self.target_date]
            unresolved_matches = [m for m in matches if not m.get("event_local_date")]
            if self.required_tags is not None:
                dated_tags = {m.get("tag") for m in strict_matches}
                matches = [m for m in matches if m.get("event_local_date") == self.target_date
                           or (not m.get("event_local_date") and m.get("tag") not in dated_tags)]
                print(f"📌 按必刷場次選擇目標日期或無日期賽事: 保留 {len(matches)} 場")
            elif strict_matches:
                matches = strict_matches
                print(f"📌 以 Sportsbet 開賽日期嚴格過濾: 保留 {len(matches)} 場 {self.target_date} 賽事")
            elif allowed_tags:
                matches = [m for m in matches if m.get("tag") in allowed_tags]
                print(f"📌 無明確開賽日期 metadata，退回 ESPN tag 白名單: 保留 {len(matches)} 場")
            else:
                if unresolved_matches:
                    print("❌ 找到候選賽事，但 Sportsbet event 缺少可用日期 metadata，且 ESPN 白名單為空。為避免跨日誤抓，已停止。")
                else:
                    print(f"❌ Sportsbet 未返回任何屬於 {self.target_date} 嘅 NBA 賽事。")
                return 75

        if self.required_tags is not None:
            events_by_tag = {}
            for match in matches:
                events_by_tag.setdefault(match.get("tag"), set()).add(str(match.get("event_id")))
            conflicts = {tag: sorted(ids) for tag, ids in events_by_tag.items() if len(ids) > 1}
            if conflicts:
                for tag, event_ids in sorted(conflicts.items()):
                    print(f"❌ 必刷場次 {tag} 有多個候選 event ID: {', '.join(event_ids)}；保留舊檔、重試。")
                return 75

        expected_tags = self.required_tags if self.required_tags is not None else {
            m["tag"] for m in matches
            if m.get("tag") and (not allowed_tags or m["tag"] in allowed_tags)
        }
        print(f"\n--- 開始逐場萃取 Player Props ---")
        odds_data = self.traverse_and_extract(matches)
        if allowed_tags:
            before = len(odds_data)
            odds_data = {tag: data for tag, data in odds_data.items() if tag in allowed_tags}
            skipped = before - len(odds_data)
            print(f"📅 日期過濾完成: 保留 {len(odds_data)} 場，排除 {skipped} 場非目標日期賽事")
            if not odds_data:
                print("❌ Sportsbet 有盤但冇任何賽事符合目標日期白名單。")
                return 75
        if not odds_data:
            print("❌ 沒有成功萃取任何 NBA 賠率，保留重試。")
            return 75
        missing_tags = sorted(expected_tags - set(odds_data))
        if missing_tags:
            print(f"❌ 部份場次萃取失敗（缺 {len(missing_tags)} 場：{', '.join(missing_tags)}），唔覆寫舊檔、保留重試。")
            return 75

        try:
            # Write individual files atomically so interrupted writes never corrupt disk cache
            os.makedirs(self.outdir, exist_ok=True)
            count = 0
            for match_key, data in odds_data.items():
                out_path = os.path.join(self.outdir, f"Sportsbet_Odds_{match_key}.json")
                fd, tmp_path = tempfile.mkstemp(prefix=f".{match_key}.", suffix=".tmp", dir=self.outdir)
                try:
                    with os.fdopen(fd, 'w', encoding='utf-8') as f:
                        json.dump(data, f, ensure_ascii=False, indent=2)
                    os.replace(tmp_path, out_path)
                except Exception:
                    try:
                        os.unlink(tmp_path)
                    except OSError:
                        pass
                    raise
                count += 1
            print(f"\n🎉 完美！所有賠率已成功導出至 {self.outdir}/Sportsbet_Odds_*.json")
            print(f"   總共捕獲: {count} 場賽事數據")
        except Exception as e:
            print(f"\n❌ 儲存 JSON 失敗: {e}")
            return 75
        return 0


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--outdir', default='.', help="Directory to save the Sportsbet_Odds_*.json files")
    parser.add_argument('--date', default=None, help="Target analysis date in YYYY-MM-DD")
    parser.add_argument('--required-tag', action='append', default=None, help="Game tag that must be refreshed (repeatable)")
    args = parser.parse_args()
    
    extractor = SportsbetNBAExtractor(outdir=args.outdir, target_date=args.date, required_tags=args.required_tag)
    raise SystemExit(extractor.run())
