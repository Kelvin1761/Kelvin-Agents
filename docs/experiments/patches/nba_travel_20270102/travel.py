"""I560. Point-in-time team itinerary from published venues; no player outcomes or prices."""
from datetime import date, timedelta
from functools import lru_cache
import math
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nba_opp_adv_20261231.build import us_day_ok
from nba_absence_share_20261231.judge_sealed_ref import season_of

FEATURES = ["z_rest_flight_km", "z_rest_zone_shift", "z_rest_away_run",
            "z_rest_altitude_guest", "z_rest_local_hour"]
COLUMNS = ["game_id", "season", "game_date", "start_date", "time_valid", "neutral_site",
           "venue_address_city", "venue_full_name", "home_id", "away_id", "status_type_name"]
# Approximate arena coordinates. Aliases on one row refer to the same building.
# Cities alone are ambiguous in Detroit, Sacramento, San Antonio, Milwaukee and Orlando.
SITES = """
Atlanta|33.757|-84.396|America/New_York|State Farm Arena
Austin|30.280|-97.731|America/Chicago|Moody Center
Berlin|52.506|13.444|Europe/Berlin|Uber Arena
Boston|42.366|-71.062|America/New_York|TD Garden
Brooklyn|40.683|-73.975|America/New_York|Barclays Center
Charlotte|35.225|-80.839|America/New_York|Spectrum Center
Charlotte|35.186|-80.913|America/New_York|Charlotte Coliseum
Chicago|41.881|-87.674|America/Chicago|United Center
Cleveland|41.496|-81.688|America/New_York|Rocket Arena|Rocket Mortgage FieldHouse
Dallas|32.790|-96.810|America/Chicago|American Airlines Center
Denver|39.749|-105.008|America/Denver|Ball Arena
Detroit|42.341|-83.055|America/Detroit|Little Caesars Arena
Detroit|42.697|-83.246|America/Detroit|The Palace of Auburn Hills
East Rutherford|40.812|-74.067|America/New_York|IZOD Center
Houston|29.751|-95.362|America/Chicago|Toyota Center (Houston)
Indianapolis|39.764|-86.156|America/Indiana/Indianapolis|Gainbridge Fieldhouse
Inglewood|33.944|-118.343|America/Los_Angeles|Intuit Dome
Lake Buena Vista|28.338|-81.557|America/New_York|ESPN Wide World of Sports Complex
Las Vegas|36.103|-115.179|America/Los_Angeles|T-Mobile Arena
Las Vegas|36.105|-115.144|America/Los_Angeles|Thomas & Mack Center
London|51.503|0.003|Europe/London|The O2|O2 Arena (ENG)
Los Angeles|34.043|-118.267|America/Los_Angeles|crypto.com Arena
Memphis|35.138|-90.051|America/Chicago|FedExForum
Mexico City|19.496|-99.175|America/Mexico_City|Arena CDMX|Mexico City Arena|Arena Ciudad de Mexico
Miami|25.781|-80.188|America/New_York|Kaseya Center
Milwaukee|43.045|-87.917|America/Chicago|Fiserv Forum
Milwaukee|43.043|-87.917|America/Chicago|BMO Harris Bradley Center
Milwaukee|43.041|-87.917|America/Chicago|UW-Milwaukee Panther Arena
Minneapolis|44.980|-93.276|America/Chicago|Target Center
New Orleans|29.949|-90.082|America/Chicago|Smoothie King Center
New York|40.751|-73.994|America/New_York|Madison Square Garden
Newark|40.734|-74.171|America/New_York|Prudential Center
Oakland|37.751|-122.203|America/Los_Angeles|ORACLE Arena
Oklahoma City|35.463|-97.515|America/Chicago|Paycom Center
Orlando|28.539|-81.384|America/New_York|Kia Center|Amway Center
Orlando|28.549|-81.387|America/New_York|Amway Arena
Paris|48.839|2.379|Europe/Paris|Accor Arena|Bercy Arena
Philadelphia|39.901|-75.172|America/New_York|Xfinity Mobile Arena|Wells Fargo Center
Phoenix|33.446|-112.071|America/Phoenix|Mortgage Matchup Center|PHX Arena|Footprint Center
Portland|45.532|-122.667|America/Los_Angeles|Moda Center
Sacramento|38.580|-121.500|America/Los_Angeles|Golden 1 Center
Sacramento|38.649|-121.518|America/Los_Angeles|Sleep Train Arena
Salt Lake City|40.768|-111.901|America/Denver|Delta Center|Vivint Arena
San Antonio|29.427|-98.438|America/Chicago|Frost Bank Center|AT&T Center
San Antonio|29.416|-98.479|America/Chicago|Alamodome
San Francisco|37.768|-122.388|America/Los_Angeles|Chase Center
Seattle|47.622|-122.354|America/Los_Angeles|KeyArena
Tampa|27.943|-82.452|America/New_York|Amalie Arena
Toronto|43.643|-79.379|America/Toronto|Scotiabank Arena
Washington|38.898|-77.021|America/New_York|Capital One Arena
"""
ARENAS = {}
for record in SITES.strip().splitlines():
    city, lat, lon, zone, *names = record.split("|")
    for name in names:
        ARENAS[name.casefold()] = (city, float(lat), float(lon), ZoneInfo(zone))

NEUTRAL = {"Berlin", "Las Vegas", "London", "Mexico City", "Paris"}
NAN = float("nan")


def venue(city, arena):
    place = ARENAS.get(str(arena).strip().casefold())
    if place and pd.notna(city) and city != place[0]:
        raise ValueError(f"conflicting city and arena: {city}, {arena}")
    return place


@lru_cache(maxsize=4096)
def distance(previous, current):
    a, b = map(math.radians, (previous[1], current[1]))
    dlon = math.radians(current[2] - previous[2])
    h = math.sin((b-a)/2)**2 + math.cos(a)*math.cos(b)*math.sin(dlon/2)**2
    return 12742 * math.asin(math.sqrt(min(1., h)))


def november_us(day):
    syd = date.fromisoformat(day) + timedelta(days=1)
    return "2026-11-04" <= syd.isoformat() <= "2026-11-30" and us_day_ok(day)


def itineraries(schedule):
    games = schedule[COLUMNS].drop_duplicates()
    identity = ["game_id", "season", "game_date", "home_id", "away_id"]
    if games[identity].isna().any().any() or games.game_id.duplicated().any():
        raise ValueError("missing or conflicting game identity")
    if not games.status_type_name.isin(["STATUS_FINAL", "STATUS_POSTPONED"]).all():
        raise ValueError("unknown game status")
    if games.home_id.eq(games.away_id).any():
        raise ValueError("same team listed twice")
    history, rows = {}, []
    # Stage all games for one date before advancing history, even if tips differ.
    for (season, day), group in games.groupby(["season", "game_date"], sort=True):
        if season_of(day.isoformat()) != season:
            raise ValueError(f"season and game date disagree: {season}, {day}")
        updates = {}
        for g in group.sort_values("game_id").itertuples(index=False):
            place = venue(g.venue_address_city, g.venue_full_name)
            city = place[0] if place else None
            bubble = city == "Lake Buena Vista"
            neutral = True if city in NEUTRAL or bubble else g.neutral_site
            if place is None and (pd.isna(neutral) or not neutral):
                neutral = None  # cannot distinguish a relocated neutral host from a home game
            instant = pd.Timestamp(g.start_date) if pd.notna(g.start_date) and g.time_valid is True else None
            if instant is not None and instant.tzinfo is None:
                raise ValueError("tip lacks timezone")
            if instant is not None and instant.tz_convert("America/New_York").date() != day:
                raise ValueError("tip and game date disagree")
            local = instant.tz_convert(place[3]) if place and instant is not None else None
            for is_home, team in ((True, g.home_id), (False, g.away_id)):
                previous, streak = history.get((season, team), (None, 0))
                away = True if not is_home else neutral
                if bubble:
                    streak = 0
                    if not previous or previous[0] != city:
                        previous = None
                else:
                    streak = NAN if pd.isna(away) else streak + 1 if away else 0
                km = distance(previous, place) if previous and place else NAN
                shift = NAN
                if previous and local is not None:
                    shift = (local.utcoffset() - instant.tz_convert(previous[3]).utcoffset()).total_seconds()/3600
                high = NAN if not city else int((city, team) not in {("Denver", 7), ("Salt Lake City", 26)}
                                                and city in {"Denver", "Salt Lake City"})
                hour = local.hour + local.minute/60 if local is not None else NAN
                rows.append((g.game_id, day.isoformat(), team, int(is_home), km, shift, streak, high, hour))
                if g.status_type_name == "STATUS_FINAL":
                    if (season, team) in updates:
                        raise ValueError(f"team has two completed games on {day}: {team}")
                    updates[season, team] = place, streak
        history.update(updates)
    return pd.DataFrame(rows, columns=["game_id", "date", "team_id", "listed_home", *FEATURES])
