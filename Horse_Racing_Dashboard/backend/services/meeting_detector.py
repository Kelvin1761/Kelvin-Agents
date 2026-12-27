"""Discover HKJC and AU race meetings from the configured analysis folders."""
import os
import re
from pathlib import Path
from typing import Optional
from models.race import Meeting, Region, AnalystName, RaceAnalysis
from services.parser_hkjc import parse_hkjc_analysis
from services.parser_au import parse_au_analysis, parse_mc_results_json
from services.au_refund_export import _latest_scratched
import config


# HKJC folder patterns:
#   Kelvin: "2026-03-22_ShaTin (Kelvin)" or "2026-04-04 Sha Tin (Kelvin)"
#   Heison: "2026-03-22_ShaTin (Heison)" or "2026-04-04 Sha Tin (Heison)"
HKJC_DATE_RE = re.compile(r'^(\d{4}-\d{2}-\d{2})_(\w+)(?:\s*\((Kelvin|Heison)\))?$')

# Space-separated HKJC folders with analyst tag:
#   "2026-04-04 Sha Tin (Heison)" or "2026-04-06 Happy Valley (Kelvin)"
HKJC_SPACE_RE = re.compile(r'^(\d{4}-\d{2}-\d{2})\s+(.+?)\s*\((Kelvin|Heison)\)$')

# AU folder pattern: "2026-03-21 Rosehill Gardens Race 1-10" or "2026-03-28 Flemington"
AU_FOLDER_RE = re.compile(r'^(\d{4}-\d{2}-\d{2})\s+(.+?)(?:\s+Race\s+(\d+)-(\d+))?$')

# Keywords that indicate non-racing folders (should be skipped)
NON_RACING_KEYWORDS = ['NBA', 'NFL', 'Soccer', 'Cricket', 'Tennis', 'Game Archieve']

HKJC_FOLDER_VENUE_MAP = {
    'ShaTin': '沙田',
    'HappyValley': '跑馬地',
    'Sha Tin': '沙田',
    'Happy Valley': '跑馬地',
}


def discover_meetings(root_dir: Optional[str] = None) -> list[Meeting]:
    """Scan one explicit folder, or the configured HKJC and AU analysis homes."""

    roots = [Path(root_dir)] if root_dir else [
        *config.HKJC_ANALYSIS_ROOTS,
        config.AU_ANALYSIS_ROOT,
    ]
    roots = [root for root in roots if root.exists()]
    if not roots:
        return []
    
    meetings = []
    hkjc_groups = {}  # (date, venue) -> dict with kelvin_path, heison_path
    hkjc_reflected_keys = set()
    
    items = []
    for root in roots:
        try:
            items.extend(root.iterdir())
        except OSError as exc:
            print(f"   ⚠️ 無法掃描場次目錄 {root}: {exc}")
            continue
    for item in sorted(items, key=lambda item: str(item)):
        if not item.is_dir() or item.name.startswith('.'):
            continue
        
        # Skip non-racing folders
        if any(kw.lower() in item.name.lower() for kw in NON_RACING_KEYWORDS):
            continue
        
        # Check HKJC space-separated pattern FIRST
        # e.g. "2026-04-04 Sha Tin (Heison)" — analyst tag means it's always HKJC
        hkjc_space_match = HKJC_SPACE_RE.match(item.name)
        if hkjc_space_match:
            folder_date = hkjc_space_match.group(1)
            venue = hkjc_space_match.group(2).strip().replace(' ', '')
            analyst_tag = hkjc_space_match.group(3)
            
            # Try to extract actual meeting date from filenames inside
            # Files are named like "04-06_Race_1_Analysis.md" or "04-06 Race 1 Analysis.md"
            actual_date = _extract_meeting_date_from_files(item, folder_date)
            
            key = (actual_date, venue)
            if _has_hkjc_reflection(item):
                hkjc_reflected_keys.add(key)
            if key not in hkjc_groups:
                hkjc_groups[key] = {"kelvin_path": None, "heison_path": None}
            
            if analyst_tag == "Kelvin":
                hkjc_groups[key]["kelvin_path"] = str(item)
            elif analyst_tag == "Heison":
                hkjc_groups[key]["heison_path"] = str(item)
            continue
        
        # Check AU folder pattern
        au_match = AU_FOLDER_RE.match(item.name)
        if au_match:
            date = au_match.group(1)
            venue = au_match.group(2).strip()
            # Verify it's actually an AU venue (not HKJC) by checking
            # that the folder name uses space-separated date format (not underscore)
            # and doesn't match HKJC underscore pattern
            # 19:00 預熱分析（AU 晚上拆段）未經 22:30 正式重做，唔准由任何全量／API 掃描上板。
            if (item / ".prewarm_only").exists():
                continue
            if '_' not in item.name.split(' ')[0]:  # AU uses "2026-03-28 Venue"
                # Verify the folder actually contains analysis files
                search_dir = item / "Race Analysis" if (item / "Race Analysis").exists() else item
                has_analysis = (
                    list(search_dir.glob("*Analysis*.md")) or
                    list(search_dir.glob("*Analysis*.txt")) or
                    list(item.glob("*Analysis*.md")) or
                    list(item.glob("*Analysis*.txt"))
                )
                if has_analysis:
                    meetings.append(Meeting(
                        date=date,
                        venue=venue,
                        region=Region.AU,
                        analysts=[AnalystName.KELVIN],  # AU has single analyst
                        folder_paths={"Kelvin": str(item)},
                    ))
            continue
        
        # Check HKJC folder pattern
        hkjc_match = HKJC_DATE_RE.match(item.name)
        if hkjc_match:
            date = hkjc_match.group(1)
            venue = hkjc_match.group(2).replace('_', '')
            analyst_tag = hkjc_match.group(3)  # 'Kelvin', 'Heison', or None
            key = (date, venue)
            if _has_hkjc_reflection(item):
                hkjc_reflected_keys.add(key)
            
            if key not in hkjc_groups:
                hkjc_groups[key] = {"kelvin_path": None, "heison_path": None}
            
            if analyst_tag == "Kelvin" or "(Kelvin)" in item.name:
                hkjc_groups[key]["kelvin_path"] = str(item)
            elif analyst_tag == "Heison" or "(Heison)" in item.name:
                # Folder explicitly tagged as Heison
                hkjc_groups[key]["heison_path"] = str(item)
            else:
                # Check if it has Heison-prefixed files
                heison_files = list(item.glob("Heison_*"))
                if heison_files:
                    hkjc_groups[key]["heison_path"] = str(item)
                elif not hkjc_groups[key]["kelvin_path"]:
                    # It's a Kelvin folder without the (Kelvin) suffix
                    hkjc_groups[key]["kelvin_path"] = str(item)
    
    drop_settled_keys = _hkjc_settled_keys_to_drop(hkjc_groups, hkjc_reflected_keys)

    # Build HKJC meetings
    for (date, venue), paths in sorted(hkjc_groups.items()):
        # A settled meeting (one with a materialized reflector report) is dropped
        # only once the NEXT meeting's analysis is ready to replace it -- see
        # _hkjc_keep_settled below. Dropping it the moment it settles left the
        # HKJC board empty for days between meetings.
        if (date, venue) in drop_settled_keys:
            continue
        analysts = []
        folder_paths = {}
        
        if paths["kelvin_path"]:
            analysts.append(AnalystName.KELVIN)
            folder_paths["Kelvin"] = paths["kelvin_path"]
        
        if paths["heison_path"]:
            analysts.append(AnalystName.HEISON)
            folder_paths["Heison"] = paths["heison_path"]
        
        if analysts:
            meetings.append(Meeting(
                date=date,
                venue=venue,
                region=Region.HKJC,
                analysts=analysts,
                folder_paths=folder_paths,
            ))
    
    return sorted(meetings, key=lambda m: m.date, reverse=True)


def _hkjc_has_analysis(paths: dict) -> bool:
    """Has this meeting actually been analysed, as opposed to merely extracted?

    A folder can hold racecards and form (排位表 / 賽績) for days before the
    analysis runs -- 2026-07-15 HappyValley was in exactly that state -- so the
    presence of a folder is not the same as having something to show.
    """
    for key in ("kelvin_path", "heison_path"):
        folder = paths.get(key)
        if not folder:
            continue
        try:
            if any(Path(folder).glob("*_Auto_Analysis.md")):
                return True
        except OSError:
            continue
    return False


def _hkjc_settled_keys_to_drop(hkjc_groups: dict, reflected_keys: set) -> set:
    """Which settled HKJC meetings should leave the pre-race dashboard.

    A settled meeting used to disappear the moment its reflector report landed,
    which left the board empty until the next meeting was analysed -- days, and
    the whole off-season. The rule instead is: keep showing the most recent
    settled meeting until a NEWER meeting's analysis is ready to take its place.

    Everything older than that most recent one still goes: the board shows the
    latest card, not an archive.
    """
    analysed = {key for key, paths in hkjc_groups.items() if _hkjc_has_analysis(paths)}
    # A folder with racecards but no analysis has nothing to render -- it showed
    # up as an empty meeting. Measured 2026-09-02: 6 of the 7 HKJC folders
    # reaching this point were in that state, including four from April.
    unanalysed = set(hkjc_groups) - analysed

    unsettled_ready = sorted(analysed - reflected_keys)
    if unsettled_ready:
        # A newer card is ready; every settled meeting can go.
        return set(reflected_keys) | unanalysed
    settled_ready = sorted(analysed & reflected_keys)
    if not settled_ready:
        return set(reflected_keys) | unanalysed
    keep = settled_ready[-1]          # most recent by (date, venue)
    return ({key for key in reflected_keys if key != keep}) | unanalysed


def _has_hkjc_reflection(folder: Path) -> bool:
    report = folder / "HKJC_Reflection_Report.md"
    try:
        return report.is_file() and report.stat().st_size > 0
    except OSError:
        return False


def _extract_meeting_date_from_files(folder: Path, fallback_date: str) -> str:
    """Extract actual meeting date from analysis filenames inside a folder.
    Files are named like '04-06_Race_1_Analysis.md' or '04-06 Race 1 Analysis.md'.
    Returns YYYY-MM-DD date string, using fallback_date's year prefix."""
    year_prefix = fallback_date[:5]  # e.g. '2026-'
    date_re = re.compile(r'^(\d{2})-(\d{2})[_ ]')
    
    for f in folder.iterdir():
        m = date_re.match(f.name)
        if m:
            month, day = m.group(1), m.group(2)
            return f"{year_prefix}{month}-{day}"
    
    return fallback_date


def load_meeting_races(meeting: Meeting) -> dict[str, list[RaceAnalysis]]:
    """Load all race analyses for a meeting, organized by analyst.
    Returns {analyst_name: [RaceAnalysis, ...]}."""
    
    results = {}
    
    for analyst_name, folder_path in meeting.folder_paths.items():
        folder = Path(folder_path)
        races = []
        
        if meeting.region == Region.HKJC:
            # HKJC: prefer Auto analysis, fallback to classic *_Analysis
            # Check if this is a dedicated Heison folder (has "(Heison)" in path)
            is_dedicated_heison_folder = "(Heison)" in folder.name
            if analyst_name == "Heison" and not is_dedicated_heison_folder:
                # Heison files mixed in with Kelvin — look for Heison_ prefix
                patterns = ["Heison_*Analysis.md", "Heison_*Analysis.txt"]
            else:
                # Full Python live output first, then classic fallback / legacy
                patterns = ["*_Auto_Analysis.md", "*_Analysis.md", "*_Analysis.txt"]
            
            seen_paths = set()
            analysis_files = []
            for pat in patterns:
                for f in folder.glob(pat):
                    if f not in seen_paths:
                        seen_paths.add(f)
                        analysis_files.append(f)
            
            # Filter out Heison files from Kelvin results
            if analyst_name != "Heison":
                analysis_files = [f for f in analysis_files if not f.name.startswith("Heison_")]

            # Prefer one file per race: Auto > classic markdown > txt
            grouped = {}
            race_key_re = re.compile(r'Race[_\s]+(\d+)')
            for fpath in sorted(analysis_files):
                match = race_key_re.search(fpath.name)
                if not match:
                    continue
                race_no = int(match.group(1))
                current = grouped.get(race_no)
                score = 0
                if fpath.name.endswith("_Auto_Analysis.md"):
                    score = 3
                elif fpath.name.endswith("_Analysis.md"):
                    score = 2
                elif fpath.name.endswith("_Analysis.txt"):
                    score = 1
                if not current or score > current[0]:
                    grouped[race_no] = (score, fpath)
            analysis_files = [item[1] for _race_no, item in sorted(grouped.items())]
            
            for fpath in analysis_files:
                race = parse_hkjc_analysis(str(fpath))
                if race:
                    canonical_venue = HKJC_FOLDER_VENUE_MAP.get(meeting.venue, meeting.venue)
                    if race.venue != canonical_venue:
                        race.venue = canonical_venue
                    races.append(race)
        
        elif meeting.region == Region.AU:
            # AU: look in "Race Analysis/" subfolder for "* Analysis.md" and "* Analysis.txt"
            # Also check root folder (files may be in either location)
            race_analysis_dir = folder / "Race Analysis"
            search_dirs = []
            if race_analysis_dir.exists():
                search_dirs.append(race_analysis_dir)
            search_dirs.append(folder)  # Always also check root folder
            
            seen_files = set()
            official = {}
            official_paths = set()
            for fpath in sorted(folder.glob('Race_*_Auto_Analysis.md')):
                official_paths.add(fpath)
                race = parse_au_analysis(str(fpath), race_date=meeting.date)
                if race:
                    if not race.horses:
                        raise ValueError(f'Empty AU official analysis: {fpath}')
                    official[race.race_number] = race
            for search_dir in search_dirs:
                for ext in ["*Analysis*.md", "*Analysis*.txt"]:
                    for fpath in sorted(search_dir.glob(ext)):
                        if fpath in official_paths:
                            continue
                        if fpath.name not in seen_files:
                            seen_files.add(fpath.name)
                            race = parse_au_analysis(str(fpath), race_date=meeting.date)
                            if race:
                                races.append(race)
            
            # Deduplicate: when multiple files parse to the same race number,
            # keep the one with the most horses (the complete file)
            seen = {}
            for race in races:
                rn = race.race_number
                if rn not in seen or len(race.horses) > len(seen[rn].horses):
                    seen[rn] = race
            seen.update(official)
            races = list(seen.values())
            # 退出馬唔可以做首選：只剔走首選，排名同分數照舊。
            scratched = _latest_scratched(folder)
            for race in races:
                out = (scratched.get(str(race.race_number)) or (None, None))[1]
                if not out:
                    continue
                def keep(picks):
                    return [p for p in picks if str(p.horse_number) not in out]
                if getattr(race, 'top_picks', None):
                    race.top_picks = keep(race.top_picks)
                if getattr(race, 'scenario_top_picks', None):
                    race.scenario_top_picks = {k: keep(v) for k, v in race.scenario_top_picks.items()}
                if race.market_divergence and str(race.market_divergence.get('top_pick')) in out:
                    race.market_divergence = None
        
        # ── Load standalone MC Results JSON files (Race_N_MC_Results.json) ──
        # These are produced by mc_simulator.py and apply to BOTH AU and HKJC meetings
        mc_pattern = re.compile(r'^Race_(\d+)_MC_Results\.json$')
        for mc_file in sorted(folder.glob("Race_*_MC_Results.json")):
            mc_match = mc_pattern.match(mc_file.name)
            if mc_match:
                mc_race_num = int(mc_match.group(1))
                mc_picks = parse_mc_results_json(str(mc_file))
                if mc_picks:
                    # Find matching race and inject MC data
                    target_race = next((r for r in races if r.race_number == mc_race_num), None)
                    if target_race and not target_race.monte_carlo_simulation:
                        target_race.monte_carlo_simulation = mc_picks
                        # Enrich MC picks with horse numbers from parsed race data
                        horse_name_map = {h.horse_name.lower(): str(h.horse_number) for h in target_race.horses}
                        for pick in mc_picks:
                            if not pick.horse_number and pick.horse_name:
                                pick.horse_number = horse_name_map.get(pick.horse_name.lower())

        # ── HKJC: Override top_picks from Logic.json verdict (authoritative source) ──
        if meeting.region == Region.HKJC:
            import json as _json
            logic_pattern = re.compile(r'^Race_(\d+)_Logic\.json$')
            for logic_file in sorted(folder.glob("Race_*_Logic.json")):
                logic_match = logic_pattern.match(logic_file.name)
                if logic_match:
                    logic_race_num = int(logic_match.group(1))
                    try:
                        logic_data = _json.loads(logic_file.read_text(encoding='utf-8'))
                        verdict = logic_data.get('python_auto_verdict', {})
                        if not verdict:
                            verdict = logic_data.get('race_analysis', {}).get('verdict', {})
                        top4 = verdict.get('top4', [])
                        if top4:
                            target_race = next((r for r in races if r.race_number == logic_race_num), None)
                            if target_race:
                                from models.race import TopPick
                                new_picks = []
                                for rank, entry in enumerate(top4[:4], 1):
                                    horse_num = int(entry.get('horse_number', 0))
                                    matching = next((h for h in target_race.horses if h.horse_number == horse_num), None)
                                    pick_name = (entry.get('horse_name') or '').strip()
                                    if matching is None or (pick_name and pick_name != matching.horse_name.strip()):
                                        raise ValueError(f'HKJC identity mismatch in {logic_file}: #{horse_num}')
                                    horse_logic = logic_data.get('horses', {}).get(str(horse_num), {})
                                    auto = horse_logic.get('python_auto', {}) if isinstance(horse_logic.get('python_auto'), dict) else {}
                                    new_picks.append(TopPick(
                                        rank=rank,
                                        horse_number=horse_num,
                                        horse_name=pick_name or matching.horse_name,
                                        grade=entry.get('grade') or auto.get('grade'),
                                    ))
                                if new_picks:
                                    target_race.top_picks = new_picks
                    except ValueError:
                        raise
                    except Exception:
                        pass

        # Sort by race number
        races.sort(key=lambda r: r.race_number)
        results[analyst_name] = races
    
    return results


def get_meeting_summary(meetings: list[Meeting]) -> list[dict]:
    """Return a lightweight summary of all meetings for the dashboard."""
    return [
        {
            "date": m.date,
            "venue": m.venue,
            "region": m.region.value,
            "analysts": [a.value for a in m.analysts],
            "folder_paths": m.folder_paths,
        }
        for m in meetings
    ]
