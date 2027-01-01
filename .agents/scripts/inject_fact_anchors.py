#!/usr/bin/env python3
import os
os.environ.setdefault('PYTHONUTF8', '1')
import sys
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
"""
inject_fact_anchors.py — V2: 完整賽績檔案 (Full Race Dossier) Auto-Generator
============================================================================

Parses BOTH Racecard.md and Formguide.md to produce rich, pre-verified data
blocks for the LLM analyst. ALL computation is done by Python.

V2 Upgrades (2026-04-08):
  - Includes TRIALS in race dossier (up to 10 entries total)
  - Each entry tagged as 🏁 RACE or 🔰 TRIAL
  - Run-style and consumption extraction from Video commentary
  - Position Index (PI) trend computation (proxy for sectional quality)
  - Engine Type classification (A/B/C/AB) from running patterns
  - Distance Aptitude statistics (W-P-L by distance band)
  - Restructured output: 📌 Racecard → 📋 Full Dossier → 📊 Sectional →
    ⚡ 走位消耗 → 🔧 Engine/Distance

Python computes. LLM interprets. No arithmetic by the LLM.

Usage:
    python3 inject_fact_anchors.py <Racecard.md> [<Formguide.md>]
"""
from typing import Optional, Tuple
import re
import json
import shutil
from pathlib import Path
from datetime import datetime
import sys as _sys
_here = str(Path(__file__).resolve().parent)
if _here not in _sys.path:
    _sys.path.insert(0, _here)
_au_scripts = Path(__file__).resolve().parents[1] / 'skills/au_racing/au_wong_choi_auto/scripts'
_sys.path.insert(0, str(_au_scripts))
from au_racing_engine.formguide import RACE_HEADER, TRIAL_CLASS_RE
from au_racing_engine.formguide_dedupe import duplicate_alias_row

# B3（12-11）：舊 parse 將檔位當官方預計走位；新抽法讀 Speedmap data-position。只入顯示唔入分。env=0 退返舊行為。
USE_OFFICIAL_SETTLE_FIX = os.environ.get("USE_OFFICIAL_SETTLE_FIX", "1") != "0"

# ── Constants ────────────────────────────────────────────────────────────

# Known trial venue keywords (case-insensitive substring match)
TRIAL_VENUE_KEYWORDS = ['southside', 'picklebet', 'balnarring']
TRIAL_DISTANCES = {600, 650, 700, 750, 800, 900, 950}
TRIAL_MARKER = '**(TRIAL)**'

# Max real races for 完整賽績檔案 (and trials interspersed)
MAX_REAL_RACES_IN_DOSSIER = 10

# Max NON-TRIAL races for engine/distance/trend computation
MAX_REAL_RACES_FOR_COMPUTE = 10

# AU Track profiles resource directory (relative to script)
_SCRIPT_DIR = Path(__file__).resolve().parent
_TRACK_RESOURCE_DIR = _SCRIPT_DIR.parent / 'skills' / 'au_racing' / 'au_horse_analyst' / 'resources'

_PROVINCIAL_TRACK_FILE = '04b_track_provincial.md'

# Venue → track filename mapping (單場地檔；其餘一律行 provincial 合集)
VENUE_TRACK_MAP = {
    'randwick': '04b_track_randwick.md',
    'rosehill': '04b_track_rosehill.md',
    'flemington': '04b_track_flemington.md',
    'caulfield': '04b_track_caulfield.md',
    'moonee valley': '04b_track_moonee_valley.md',
    'eagle farm': '04b_track_eagle_farm.md',
    'doomben': '04b_track_doomben.md',
    'warwick farm': '04b_track_warwick_farm.md',
}


def _venue_section(text: str, venue: str) -> str:
    """由合集檔抽出該場地嘅一節（標題行 → 下一個標題行）。對唔到就返空。"""
    words = [re.escape(part) for part in re.split(r'\s+', str(venue or '').strip()) if part]
    if not words:
        return ''
    pattern = r'\s+'.join(words)
    match = re.search(
        rf'(^\#{{1,3}}[ \t]+[^\n]*{pattern}[^\n]*\n)(.*?)(?=^\#{{1,3}}[ \t]+|\Z)',
        text,
        re.I | re.M | re.S,
    )
    return (match.group(1) + match.group(2)).strip() if match else ''


def load_track_profile(venue: str, distance: int = 0) -> dict:
    """Parse a 04b_track_*.md file and extract structured track data.
    
    Args:
        venue: Venue name (e.g. 'Randwick', 'Caulfield') 
        distance: Today's race distance (to find specific barrier info)
    
    Returns: {
        'name': 'Caulfield',
        'circumference': '2080m',
        'straight': '367m',
        'direction': '逆時針',
        'key_traits': ['三角形跑道', 'On-pace bias', ...],
        'bias_good': '偏利前置/箱位',
        'distance_note': '1400m: 起步即入急彎,外檔(8+)嚴重蟀位',
        'raw_text': '...',
    }
    """
    venue_lower = venue.lower().strip()
    
    # Find matching track file
    track_file = None
    for key, fname in VENUE_TRACK_MAP.items():
        if key in venue_lower:
            track_file = _TRACK_RESOURCE_DIR / fname
            break
    
    # Fallback to provincial
    dedicated = track_file is not None and track_file.exists()
    if not dedicated:
        fallback = _TRACK_RESOURCE_DIR / _PROVINCIAL_TRACK_FILE
        if fallback.exists():
            track_file = fallback
        else:
            return {'name': venue, 'raw_text': ''}

    text = track_file.read_text(encoding='utf-8')

    # 合集檔（provincial）入面有幾個場地，下面啲 parser 係逐行掃**成份檔**再覆蓋，
    # 所以未收窄之前，任何對唔到名嘅場地都會攞到「最後一個表」嘅尺寸（Ascot 1860m/350m）
    # 加「第一節」嘅特性（Canterbury）—— 兩個唔同賽場砌出嚟嘅嵌合體。
    # 對唔到 `## <venue>` 就當冇資料，唔好砌。
    if not dedicated:
        text = _venue_section(text, venue)
        if not text:
            return {'name': venue, 'raw_text': ''}

    result = {
        'name': venue,
        'circumference': '',
        'straight': '',
        'direction': '',
        'surface': '',
        'key_traits': [],
        'bias_good': '',
        'distance_note': '',
        'raw_text': text,
    }
    
    # Parse table structure: | 項目 | 數據 |
    for line in text.split('\n'):
        if '|' not in line:
            continue
        parts = [p.strip() for p in line.split('|')]
        if len(parts) >= 3:
            key = parts[1].replace('**', '').strip()
            val = parts[2].replace('**', '').strip()
            # 要**逐字等於**，唔可以用 substring：Doomben 個表除咗
            # `| **直路** | 350m |` 之外仲有 `| **前後直路** | 各 320m |`，
            # 用 `'直路' in key` 就會被後者覆蓋成 320m。
            if key == '周長':
                result['circumference'] = val
            elif key == '直路':
                result['straight'] = val
            elif key == '方向':
                result['direction'] = val
            elif key == '場地':
                result['surface'] = val
    
    # 有啲檔（Warwick Farm）用 bullet 而唔係表：`- **賽道周長:** 1937m`。
    # 淨係識睇表嘅話，個場地會靜靜咁冇尺寸。
    for label, field in (('周長', 'circumference'), ('直路', 'straight'), ('方向', 'direction')):
        if result[field]:
            continue
        match = re.search(rf'^\s*[-*]\s*\**(?:賽道)?{label}(?:長度)?:\**\s*([^\n]+)', text, re.M)
        if match:
            result[field] = match.group(1).strip()

    # Extract key traits (bullet points under 關鍵特性)
    in_key_section = False
    for line in text.split('\n'):
        if '關鍵特性' in line:
            in_key_section = True
            continue
        if in_key_section:
            if line.startswith('##') or line.startswith('|'):
                in_key_section = False
                continue
            if line.strip().startswith('- '):
                trait = line.strip()[2:].split(' — ')[0].strip().replace('**', '')
                result['key_traits'].append(trait)
    
    # Extract bias for Good going
    for line in text.split('\n'):
        if 'Good' in line and '|' in line and '偏' in line:
            parts = [p.strip() for p in line.split('|')]
            if len(parts) >= 3:
                result['bias_good'] = parts[-2].strip()
    
    # Extract distance-specific note if distance provided
    if distance > 0:
        for line in text.split('\n'):
            if f'{distance}m' in line and '|' in line:
                parts = [p.strip() for p in line.split('|')]
                if len(parts) >= 5:
                    # Get the last 2 meaningful columns (barrier + traits)
                    barrier_impact = parts[-3].strip() if len(parts) > 4 else ''
                    traits = parts[-2].strip() if len(parts) > 4 else ''
                    result['distance_note'] = f"{distance}m: 檔位影響 {barrier_impact} | {traits}"
    
    return result


def format_track_profile_summary(tp: dict) -> str:
    """Format track profile as a compact summary for Facts.md header."""
    if not tp.get('circumference'):
        return ''
    
    lines = []
    lines.append(f"🏟️ **賽場檔案 — {tp['name']}** (Python 自動解析)")
    specs = []
    if tp['circumference']: specs.append(f"周長 {tp['circumference']}")
    if tp['straight']: specs.append(f"直路 {tp['straight']}")
    if tp['direction']: specs.append(tp['direction'])
    if tp['surface']: specs.append(tp['surface'])
    lines.append(f"  {' | '.join(specs)}")
    
    if tp['key_traits']:
        lines.append(f"  特性: {' / '.join(tp['key_traits'][:3])}")
    if tp['bias_good']:
        lines.append(f"  Good 偏差: {tp['bias_good']}")
    if tp['distance_note']:
        lines.append(f"  🎯 {tp['distance_note']}")
    
    return '\n'.join(lines)


# ── Racecard Parsing ─────────────────────────────────────────────────────

FORM_SEQUENCE = re.compile(r'(?:Sportsbet last6|Last 10):[^\S\n]*(\S+)')


def parse_last10(last10_str: str) -> list[int]:
    """Decode Last 10 string. '0' = 10th **or worse** (stored as 10), 'x' = skip.
    序列內嘅 10 唔係確實第 10 名；Facts 顯示保持純數字（入分 parser 讀），說明寫喺括號。"""
    positions = []
    for ch in last10_str:
        if ch == 'x':
            continue
        elif ch == '0':
            positions.append(10)
        elif ch.isdigit():
            positions.append(int(ch))
    positions.reverse()  # AU format: right-most is most recent
    return positions


def is_trial_venue(venue: str, distance_str: str = '') -> bool:
    """Heuristic: detect if a venue/distance combo is likely a trial."""
    venue_lower = venue.lower()
    for kw in TRIAL_VENUE_KEYWORDS:
        if kw in venue_lower:
            return True
    try:
        dist_m = int(re.search(r'(\d+)', distance_str).group(1))
        if dist_m in TRIAL_DISTANCES:
            return True
    except (AttributeError, ValueError):
        pass
    return False


def parse_racecard(filepath: str) -> list[dict]:
    """Parse Racecard.md and extract facts for each horse."""
    text = Path(filepath).read_text(encoding='utf-8')
    horses = []

    horse_pattern = re.compile(
        r'^(\d+)\.\s+(.+?)\s*\((\d+)\)\s*$', re.MULTILINE
    )
    matches = list(horse_pattern.finditer(text))

    for i, match in enumerate(matches):
        horse_num = int(match.group(1))
        horse_name = match.group(2).strip()
        barrier = int(match.group(3))

        start = match.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        block = text[start:end]

        horse_block = block.split('---')[0]
        if 'Scratched' in horse_block or 'status:Scratched' in horse_block:
            continue

        career_match = re.search(
            r'Career:\s*([^\n|]+?)(?=\s*\|\s*Win:|$)',
            block,
            re.MULTILINE,
        )
        career = career_match.group(1).strip() if career_match else 'N/A'

        last10_match = FORM_SEQUENCE.search(block)
        last10_raw = last10_match.group(1) if last10_match else 'None'

        last_match = re.search(
            r'Last:\s*(\d+)/(\d+)\s+(\S+)\s+(.+?)$', block, re.MULTILINE
        )
        if last_match:
            last_finish = int(last_match.group(1))
            last_field = int(last_match.group(2))
            last_dist = last_match.group(3).strip()
            last_venue = last_match.group(4).strip()
        else:
            last_finish = None
            last_field = None
            last_dist = 'N/A'
            last_venue = 'N/A'
            
        jockey_match = re.search(r'Jockey:\s*([^|]+)', block)
        jockey = jockey_match.group(1).strip() if jockey_match else 'Unknown'
        
        trainer_match = re.search(r'Trainer:\s*([^|]+)', block)
        trainer = trainer_match.group(1).strip() if trainer_match else 'Unknown'

        weight_match = re.search(r'Weight:\s*(\d+\.?\d*)\s*(?:kg)?', block)
        weight_kg = float(weight_match.group(1)) if weight_match else 0

        last_is_trial = is_trial_venue(last_venue, last_dist) if last_venue != 'N/A' else False
        decoded = parse_last10(last10_raw) if last10_raw not in ('None', '-') else []

        horses.append({
            'num': horse_num, 'name': horse_name, 'barrier': barrier,
            'jockey': jockey, 'trainer': trainer, 'weight': weight_kg,
            'career': career, 'last10_raw': last10_raw,
            'sportsbet_last6': bool(last10_match and last10_match[0].startswith('Sportsbet last6:')),
            'last_finish': last_finish, 'last_field': last_field,
            'last_dist': last_dist, 'last_venue': last_venue,
            'last_is_trial': last_is_trial,
            'decoded': decoded,
            # These will be enriched from Formguide
            'track_stats': 'N/A', 'dist_stats': 'N/A', 'trkdist_stats': 'N/A',
            'good_stats': 'N/A', 'soft_stats': 'N/A', 'heavy_stats': 'N/A',
            'first_up': 'N/A', 'second_up': 'N/A',
            'dossier_entries': [],
            'official_speed_pos': None,
        })
    return horses


# ── Formguide Stats Enrichment ────────────────────────────────────────────

def _formguide_header(fg_text: str, horse_num: int):
    """The stats block above a horse's first race entry, or None if absent."""
    pattern = re.compile(rf'^\[{horse_num}\]\s+', re.MULTILINE)
    match = pattern.search(fg_text)
    if not match:
        return None

    next_horse = re.search(r'^\[\d+\]\s+', fg_text[match.end():], re.MULTILINE)
    section_end = match.end() + next_horse.start() if next_horse else len(fg_text)
    section = fg_text[match.start():section_end]

    first_race = re.search(r'^\S.+?\s+R\d+\s+\d{4}-\d{2}-\d{2}', section, re.MULTILINE)
    return section[:first_race.start()] if first_race else section[:500]


def _enrich_last10_from_formguide(fg_text: str, horse: dict):
    """Fill `last10_raw`/`decoded` from the Formguide, which is where they live.

    `parse_racecard` looked for `Last 10:` in the **Racecard**, which has no such
    field — so `last10_raw` was the literal string `'None'` for every horse ever
    scored (760/760 on 2026-08-22), `decoded` was always `[]`, and the
    `pos_source='last10'` fallback in `parse_formguide_for_horse` was dead code.

    The consequence was not a missing nicety.  With the fallback starved, the only
    surviving source of a finishing position was the `1-x, 2-y, 3-z` placegetter
    line, which by construction names nobody who ran 4th or worse.  Those runs got
    `名次` = `-`, no ` /starters`, and therefore:

      * `_form_score` read the beaten margin as the placing (`- (-1.5L)` →
        `parse_float` → **-1.5**), which lands in the `place <= 5` bucket and
        scores **base 60** — the same neutral mid-field score whether the horse
        was beaten 0.3L or 24L.  18,394 of 27,932 scored form rows (65.9%).
      * `field_size` is parsed out of that same cell, so the field-size
        normalisation only ever applied to top-3 finishes.
      * PI (`settled - finish`) was computable on 19.1% of runs and **0%** of
        unplaced ones.  The surviving sample's mean PI is **+2.614** — a horse
        that led at the 800m and dropped to 4th left no record at all, so the
        closing-kick signal could only ever see horses running home well.

    Validated before shipping: the decoded positions agree with
    `AU_Historical_Raw_Race_Results.csv` on **97.91%** of 3,350 checkable past
    runs (2026-08-05+ corpus).  The remainder are alignment drift and the `0`
    figure, which means "10th or worse" rather than exactly 10th — which is why
    this stays a *fallback*: `parse_formguide_for_horse` still prefers the
    placegetter line and flags any disagreement in `pos_note`.
    """
    header = _formguide_header(fg_text, horse['num'])
    if header is None:
        return
    match = FORM_SEQUENCE.search(header)
    if not match:
        return
    raw = match.group(1).strip()
    if raw in ('None', '-', ''):
        return
    decoded = parse_last10(raw)
    if not decoded:
        return
    horse['last10_raw'] = raw
    horse['sportsbet_last6'] = match[0].startswith('Sportsbet last6:') or 'WinOdds:' in fg_text
    horse['decoded'] = decoded


def _enrich_speed_pos_from_formguide(fg_text: str, horse: dict):
    """Sportsbet 官方 Speedmap 嘅預測起步位序（`SpeedPos:` 行）。

    2026-09-02 之前呢一行永遠係 `-`（抽取層冇傳 `speedmaps=`），所以由來冇人讀過。
    駁返之後佢係一個**同我哋自己個步速圖近乎正交**嘅第二意見：
    353 場實測 ρ(官方, 實際起步位) = +0.241、ρ(我哋, 實際) = +0.443，
    但 ρ(官方, 我哋) = **+0.005**。詳見 EXP-20260902-03。
    """
    header = _formguide_header(fg_text, horse['num'])
    if header is None:
        return
    if USE_OFFICIAL_SETTLE_FIX and 'SpeedPosSource: map_position_v1' not in header:
        return
    m = re.search(r'SpeedPos:\s*(\d+)\b', header)
    if m:
        horse['official_speed_pos'] = int(m.group(1))


def _enrich_stats_from_formguide(fg_text: str, horse: dict):
    """Extract Track/Distance/Surface/Cycle stats from formguide header."""
    header = _formguide_header(fg_text, horse['num'])
    if header is None:
        return

    def _extract(key):
        # Sportsbet serialises record values with an internal space, for example
        # ``Track: 1: 0-0-0``.  The old ``\S+`` stopped at that space and wrote
        # only ``1:`` into Facts.md.  On the compound Facts line the engine could
        # then read the following Distance starts as Track wins.  Require the
        # complete starts:wins-seconds-thirds record and normalise it at this
        # schema boundary; a partial token is missing evidence, never a record.
        m = re.search(
            rf'{re.escape(key)}:\s*'
            r'(\d+\s*:\s*\d+\s*-\s*\d+\s*-\s*\d+)',
            header,
        )
        if not m:
            return 'N/A'
        return re.sub(r'\s+', '', m.group(1))

    horse['track_stats'] = _extract('Track')
    horse['dist_stats'] = _extract('Distance')
    horse['trkdist_stats'] = _extract('Trk/Dist')
    horse['good_stats'] = _extract('Good')
    horse['soft_stats'] = _extract('Soft')
    horse['heavy_stats'] = _extract('Heavy')
    horse['first_up'] = _extract('1st Up')
    horse['second_up'] = _extract('2nd Up')


# ── Formguide Parsing ─────────────────────────────────────────────────────

def _formguide_alias_duplicate_key(venue, race_no, date, distance, is_trial):
    """Only collapse the explicitly verified Cranbourne sponsor alias."""
    name = re.sub(r"\s+", " ", venue.replace(TRIAL_MARKER, "").strip()).casefold()
    if name not in {"cranbourne", "southside cranbourne"}:
        return None
    return ("cranbourne", race_no, date, distance, is_trial)


def parse_formguide_for_horse(fg_text: str, horse_num: int, horse_name: str,
                               decoded_positions: list[int], *,
                               as_of: str = "") -> list[dict]:
    """Extract up to MAX_REAL_RACES_IN_DOSSIER real race entries (plus trials)
    from Formguide for a single horse.

    Returns list of dicts, each representing one race/trial entry.
    """
    hn_clean = horse_name.split("(")[0].strip()
    pattern = re.compile(rf'^\[{horse_num}\]\s+', re.MULTILINE)
    match = pattern.search(fg_text)
    if not match:
        return []

    next_horse = re.search(r'^\[\d+\]\s+', fg_text[match.end():], re.MULTILINE)
    section_end = match.end() + next_horse.start() if next_horse else len(fg_text)
    section = fg_text[match.start():section_end]

    all_entries = []
    seen_aliases = {}
    non_trial_idx = 0  # Index into decoded_positions (skips trials)
    point_in_time = as_of or _AS_OF

    for rm in RACE_HEADER.finditer(section):
        venue = rm.group(1).strip()
        race_no = rm.group(2)
        date = rm.group(3)
        distance = rm.group(4)
        condition = rm.group(5)
        prize_str = rm.group(6).replace(',', '')

        # Detect trial
        header_line = section[rm.start():section.find('\n', rm.start())
                              if section.find('\n', rm.start()) != -1 else len(section)]
        is_trial = TRIAL_MARKER in header_line if prize_str == '-' else (
            TRIAL_MARKER in section[max(0, rm.start()-50):rm.start()+10])
        race_class = re.search(r'RaceClass:\[([^\]]*)\]', header_line)
        if race_class is not None:
            # Sportsbet 往績行有明確標記：`**(TRIAL)**`、`RaceClass:[… Barrier Trial]`、
            # 試閘獎金 $0。有呢啲資料就**唔再用距離／馬場估**。以前
            # `is_trial_venue` 將所有 600–950m 賽事當試閘，2026-08-05 起 2,188 場
            # 正式短途賽（900m 1,077、800m 549、950m 539）被錯標，於是唔入近績、
            # 穩定性、場數統計（2026-10-12 Tamworth R4 Smashit 嘅 Scone 900m MDN-SW）。
            if not is_trial:
                is_trial = bool(TRIAL_CLASS_RE.search(race_class.group(1))) or prize_str == '0'
        elif prize_str != '-':
            # 舊格式（冇 RaceClass）先保留估算；新抽取嘅缺獎金正式賽會寫 $-。
            if not is_trial:
                is_trial = is_trial_venue(venue, distance)
            if not is_trial and prize_str == '0':
                is_trial = True

        alias_trial = TRIAL_MARKER in header_line or prize_str == "0" or bool(
            race_class and TRIAL_CLASS_RE.search(race_class.group(1)))
        if duplicate_alias_row(seen_aliases, venue, race_no, date, distance, alias_trial):
            continue

        # A post-race refresh can expose the target race (or a later run) in the
        # same Formguide. Dossier evidence is strictly pre-race: censor it once
        # here so every downstream consumer shares the same time boundary.
        if point_in_time and date >= point_in_time:
            if not is_trial:
                non_trial_idx += 1
            continue

        # Get the full block
        block_end_match = RACE_HEADER.search(section, rm.end())
        block_end = block_end_match.start() if block_end_match else len(section)
        race_block = section[rm.start():block_end]

        # Extract jockey from the race header line
        jockey_match = re.match(
            r'\s+(.+?)\s+\(\d+\)\s+(\S+kg)',
            header_line[rm.end() - rm.start():]
        )
        jockey = jockey_match.group(1).strip() if jockey_match else ''
        weight = jockey_match.group(2).strip() if jockey_match else ''

        # Extract barrier from header
        barrier_match = re.search(r'\((\d+)\)\s+\S+kg', race_block.split('\n')[0])
        race_barrier = int(barrier_match.group(1)) if barrier_match else None

        # Extract race time
        time_match = re.search(r'(\d{2}:\d{2}\.\d{2,3})', race_block.split('\n')[0])
        race_time = time_match.group(1) if time_match else ''

        # Extract Margin and HC from crawler modification
        header_line = race_block.split('\n')[0]
        margin_match = re.search(r'margin:([0-9.]+)', header_line)
        hc_match = re.search(r'HC:(\d+)', header_line)
        race_margin = float(margin_match.group(1)) if margin_match else None
        race_hc = int(hc_match.group(1)) if hc_match else None
        # 馬群大細（2026-07-31）：crawler 由今日起寫 ` starters:N`。冇咗佢，賽績表
        # 只有絕對名次，`_form_score` 就會「6 匹跑第 4」同「16 匹跑第 4」一律當 base 60。
        # 5,066 場有真實馬群大細嘅 run 量到 21.5% base 評錯、11.0% 錯 ≥20 分。
        starters_match = re.search(r'starters:(\d+)', header_line)
        race_starters = int(starters_match.group(1)) if starters_match else None
        source_class_match = re.search(r'RaceClass:\[([^\]]+)\]', header_line)
        source_race_class = (
            re.sub(r'\s+', ' ', source_class_match.group(1)).strip()
            if source_class_match else ''
        )

        # Extract PuntingForm advanced metrics from PF[...] block
        #
        # ⚠️ **2026-09-07：呢六條 regex 全部係死嘅，而且修唔到。** `PF[...]` 個
        # 容器仍然存在（實測 56,384 個區塊），但 payload 喺 Racenet→Sportsbet
        # 搬遷之後**完全換咗**：
        #     舊（PuntingForm）：`Last 600: … Runner Time: … Early Runner Pace: …`
        #     新（Sportsbet）  ：`Source: sportsbet_race_context L600 Delta: 1.76`
        # 新 payload 只有 **兩個 key**（`Source`、`L600 Delta`），所以下面
        # `Last 600` / `Runner Time` / `Race Time` / `Early Runner Pace` /
        # `Early Race Pace` / `RT Rating` 六條**命中率全部 0.0%**。
        #
        # 後果：Facts 兩條欄 `早段步速` 同 `L600/RT` 喺 **73,452 行入面 0.0% 有值**。
        # `早段步速` 冇對應嘅新來源 → **修唔到**（唔似配備變更係 regex 落差）。
        #
        # ✅ 但 **L600 資訊冇丟** —— 佢經另一條路到引擎：`backfill_pf_metrics()`
        # 由 Facts 讀 `L600 Delta` 砌出 `pf_aggregates`，實測 555/579 匹（95.9%）
        # 有 `l600_delta_avg` / `own_l600_delta_avg`，`pace_figure` 正常食到。
        # 而 `latest_early_runner_pace` 永遠 `null`，只有 `au_ml_dataset` 讀佢
        # 做一個永遠 null 嘅特徵。
        #
        # ⚠️ **唔好「修」呢六條 regex** —— 唔係 pattern 寫錯，係欄位冇咗。
        # 亦唔好用 `L600 Delta` 去填 `L600/RT`：Delta 係場級差值，舊嗰個係
        # 逐駒絕對時間／評分，混埋就係 `au-race-level-l600-outweighs-own-sectional`
        # 警告嗰種混淆。兩條欄留住（下游用 `cols[12]`/`cols[13]` 位置解析）。
        # 見 `docs/experiments/EXP-20260907-04-au-pf-payload-drift.md`。
        pf_match = re.search(r'PF\[(.+?)\]', header_line)
        pf_last600 = None
        pf_runner_time = None
        pf_race_time = None
        pf_erp = None
        pf_erace_pace = None
        pf_rt_rating = None
        if pf_match:
            pf_text = pf_match.group(1)
            l6 = re.search(r'Last600:\s*([-\d.]+)', pf_text)
            rt = re.search(r'Runner Time:\s*([-\d.]+)', pf_text)
            rct = re.search(r'Race Time:\s*([-\d.]+)', pf_text)
            erp = re.search(r'Early Runner Pace:\s*([^.]+)\.', pf_text)
            erc = re.search(r'Early Race Pace:\s*([^.]+)\.', pf_text)
            rtr = re.search(r'RT Rating:\s*([-\d.]+)', pf_text)
            pf_last600 = float(l6.group(1)) if l6 else None
            pf_runner_time = float(rt.group(1)) if rt else None
            pf_race_time = float(rct.group(1)) if rct else None
            pf_erp = erp.group(1).strip() if erp else None
            pf_erace_pace = erc.group(1).strip() if erc else None
            pf_rt_rating = float(rtr.group(1)) if rtr else None

        # Extract positions (Xth@1200m Xth@800m Xth@400m Xth@Settled)
        pos_1200_match = re.search(r'(\d+)\w+@1200m', race_block)
        pos_800_match = re.search(r'(\d+)\w+@800m', race_block)
        pos_400_match = re.search(r'(\d+)\w+@400m', race_block)
        pos_settled_match = re.search(r'(\d+)\w+@Settled', race_block)

        pos_1200 = int(pos_1200_match.group(1)) if pos_1200_match else None
        pos_800 = int(pos_800_match.group(1)) if pos_800_match else None
        pos_400 = int(pos_400_match.group(1)) if pos_400_match else None
        settled = int(pos_settled_match.group(1)) if pos_settled_match else None
        # ── Settled 早段位置：2025-12 起短途賽已經冇咗，要 fall back 落 800m ──
        # Sportsbet 由 2025-11 開始逐步唔再出 `@Settled`，≤1200m 賽事實測：
        #     2025-10  94.1%  →  2025-11  51.9%  →  2025-12  0.6%  →  之後 ~0%
        # 同期 `@800m` 一直維持 91–98%。我哋淨係讀 `@Settled`，所以**九個月嚟
        # 每一場短途往績嘅早段位置同 PI 都係空**（2026 ≤1200m：起步位 0.3%、
        # PI 0.2%），而報告嘅「段速質素」欄仍然 100% 有值 —— 因為
        # `compute_sectional_quality(None)` 會出一個中性字串。典型「欄位仲喺度、
        # 值靜靜變空」。
        #
        # 800m 做代替嘅理由（80,523 條兩樣都有嘅往績實測）：
        #     ≤1200m      平均差 -0.00 位，|差|≤1 佔 99.9%，跑法標籤一致 99.9%
        #     1201-1600m  +0.01，89.6%，85.5%
        #     1601-2000m  +0.00，84.1%，80.2%
        #     2001m+      +0.04，80.9%，77.5%
        # 短途（即係真正缺數嗰批）幾乎完全等同；長途一致性較低，但長途本身
        # `@Settled` 覆蓋率仲有 76–91%，所以 fallback 好少 fire。
        # `settled_source` 留低係邊個 checkpoint 出嚟，唔准當成同一回事。
        settled_source = 'settled' if settled is not None else ''
        if settled is None and pos_800 is not None:
            settled, settled_source = pos_800, '800m'
        else:
            # 1000-1200m 嘅 400m 標記仍然喺前半段；再長就唔算早段，寧可留空。
            _dm = re.search(r'(\d+)', distance or '')
            if settled is None and pos_400 is not None and _dm and int(_dm.group(1)) <= 1200:
                settled, settled_source = pos_400, '400m'

        # Extract field size from result line
        result_match = re.search(r'^(1-.+?)$', race_block, re.MULTILINE)
        result_line = result_match.group(1).strip() if result_match else ''

        # Video, Note, Stewards
        #
        # ⚠️ 2026-09-07 修：原本用 `\s*`，而 `\s` **包括換行**，所以一個空欄位
        # 會跳去捕捉下一行。Sportsbet 三個欄成日係空嘅（實測 21,127 行
        # **0.0% 有內容**），於是：
        #     Video    → `'Note:'`                     （188/915 block）
        #     Note     → `'Stewards:'`                 （188/915）
        #     Stewards → `'========================'`  （70/915）
        #                甚至 `'Belmont **(TRIAL)** R10 '` —— **下一場賽事嘅標題**
        # 呢個就係 Facts 「備註」欄 **73,452 行 100% 都係 `Note:; Stewards:`** 嘅成因
        # —— 一個常數扮成「100% 有數據」，會騙過任何覆蓋率審計（我自己都中過）。
        #
        # 而 `entry['stewards']` 會餵入 `_recent_shape_*` 同走位推斷嘅 token 掃描
        # （engine_core 7088 / 7109），所以污染係一條**活嘅**路，唔止係顯示問題。
        # 實測 73,452 個 block：修前修後**冇一個 token 命中狀態改變**，所以呢個
        # 改動行為不變 —— 但條路要封。
        #
        # `[^\S\n]*` = 只食同一行嘅空白，唔跨行。
        video_match = re.search(r'^Video:[^\S\n]*(.+?)$', race_block, re.MULTILINE)
        note_match = re.search(r'^Note:[^\S\n]*(.+?)$', race_block, re.MULTILINE)
        stewards_match = re.search(r'^Stewards:[^\S\n]*(.+?)$', race_block, re.MULTILINE)

        video = video_match.group(1).strip() if video_match else ''
        note = note_match.group(1).strip() if note_match else ''
        stewards = stewards_match.group(1).strip() if stewards_match else ''

        # `finish:N/M` —— crawler 由源頁面 `Finished N/M` 直寫（源頭覆蓋 100%）。
        # 呢個係**最高優先**來源：精確、包含馬匹數、唔需要對齊任何其他 token。
        # 舊 formguide 冇呢個 token，就跌落下面兩層 fallback（上名行 → Last 6）。
        finish_explicit = finish_field = None
        fx = re.search(r"\bfinish:(\d+)\s*/\s*(\d+)\b", race_block)
        if fx:
            fp, ff = int(fx.group(1)), int(fx.group(2))
            if ff >= 2 and 1 <= fp <= ff:
                finish_explicit, finish_field = fp, ff

        # Determine finish position
        finish_from_result = None
        if result_line and hn_clean:
            for pos_m in re.finditer(r'(\d+)-([^,()]+?)\s*\(', result_line):
                name_in_result = pos_m.group(2).strip()
                if hn_clean.lower()[:6] in name_in_result.lower() or \
                   name_in_result.lower()[:6] in hn_clean.lower():
                    finish_from_result = int(pos_m.group(1))
                    break

        # Assign finish position using Last 10 for non-trial races
        result_status = 'NON_STANDARD' if 'ResultStatus:NON_STANDARD' in header_line else ''
        if result_status:
            # A negative provider result is not a placing or a beaten margin.
            # Keep the formal start; never reconstruct it from Last10/top-three.
            finish_pos = None
            pos_source = 'non_standard_result'
            pos_note = '非標準正式賽果（取消資格等）；不當作有效名次'
            race_margin = None
            non_trial_idx += int(not is_trial)
        elif is_trial:
            # ⚠️ 試閘名次一定要照收 `finish:N/M`。原本只信上名行，而上名行按定義
            # 唔會提到跑第 4 或以後嘅馬 —— 於是 `_trial_places` **結構上只裝得到
            # 前三名**。實測 8,862 個入到 trial_places 嘅名次，**100.0% 係第 1/2/3**，
            # 一個第 4 名都冇。試閘跑第 4+ 就同「從來冇試閘」一模一樣，
            # `_trial_score` 走 `if not trial_places` 分支回中性 60。
            # 呢個同 2026-08-22 修好嘅正式賽 PI 生存偏差係同一個病，只係留喺試閘層。
            if finish_from_result is not None:
                finish_pos = finish_from_result
                pos_source = 'result'
            elif finish_explicit is not None:
                finish_pos = finish_explicit
                pos_source = 'finish_token'
            else:
                finish_pos = None
                pos_source = 'trial'
            pos_note = ''
        elif finish_explicit is not None:
            finish_pos = finish_explicit
            pos_source = 'finish_token'
            pos_note = ''
            rp = finish_from_result
            if rp is not None and rp != finish_explicit:
                pos_note = f'⚠️ finish:{finish_explicit} ≠ Result={rp}'
            non_trial_idx += 1
        else:
            result_pos = finish_from_result
            last10_pos = decoded_positions[non_trial_idx] if non_trial_idx < len(decoded_positions) else None

            if result_pos is not None:
                finish_pos = result_pos
                pos_source = 'result'
                pos_note = ''
                if last10_pos is not None and last10_pos != result_pos:
                    pos_note = f'⚠️ 近績字串[{non_trial_idx}]={last10_pos} ≠ Result={result_pos}'
            elif last10_pos is not None:
                finish_pos = last10_pos
                pos_source = 'last10'
                pos_note = ''
            else:
                finish_pos = None
                pos_source = 'unknown'
                pos_note = ''

            non_trial_idx += 1

        # 舊 Sportsbet Formguide 可能已經將 `Finished 1/N 5.75L` 寫成
        # `margin:5.75L`。嗰個數係勝距，唔係 beaten margin；即使舊檔未重抓，
        # 重建 Facts 時都唔可以再將佢寫成「1 (5.75L)」並誤觸 form_flattered。
        if finish_pos == 1 and race_margin is not None:
            race_margin = 0.0

        # Extract distance as integer
        dist_m = int(re.search(r'(\d+)', distance).group(1))

        # Extract flucs
        flucs_match = re.search(r'Flucs:([\$\d\s.]+)', race_block.split('\n')[0])
        flucs = flucs_match.group(1).strip() if flucs_match else ''
        last_flucs = ''
        if flucs:
            parts = flucs.split()
            last_flucs = parts[-1].replace('$', '') if parts else ''

        # Parse date
        try:
            race_date = datetime.strptime(date, '%Y-%m-%d')
        except ValueError:
            race_date = None

        entry = {
            'venue': venue, 'race_no': race_no, 'date': date,
            'date_dt': race_date,
            'distance': distance, 'dist_m': dist_m,
            'condition': condition,
            'is_trial': is_trial,
            'jockey': jockey, 'weight': weight, 'barrier': race_barrier, 'prize': prize_str,
            'race_time': race_time, 'last_flucs': last_flucs,
            'margin': race_margin, 'hc': race_hc,
            'starters': race_starters,
            'source_race_class': source_race_class,
            'pos_1200': pos_1200, 'pos_800': pos_800,
            'pos_400': pos_400, 'settled': settled,
            'settled_source': settled_source,
            'finish_pos': finish_pos, 'result_status': result_status, 'pos_source': pos_source,
            'pos_note': pos_note if not is_trial else '',
            'result_line': result_line,
            'video': video, 'note': note, 'stewards': stewards,
            'pf_last600': pf_last600, 'pf_runner_time': pf_runner_time,
            'pf_race_time': pf_race_time, 'pf_erp': pf_erp,
            'pf_erace_pace': pf_erace_pace, 'pf_rt_rating': pf_rt_rating,
        }

        all_entries.append(entry)

    # Take up to MAX_REAL_RACES_IN_DOSSIER real races (plus trials)
    entries = []
    real_count = 0
    for e in all_entries:
        entries.append(e)
        if not e['is_trial']:
            real_count += 1
            if real_count >= MAX_REAL_RACES_IN_DOSSIER:
                break

    # Compute derived metrics for non-trial entries
    real_races = [e for e in entries if not e['is_trial']]

    for entry in entries:
        if entry['is_trial']:
            entry['pi'] = None
            entry['l400_pi'] = None
            entry['l800_pi'] = None
            entry['sectional_quality'] = 'N/A'
            entry['class_change'] = 'N/A'
            entry['run_profile'] = extract_run_profile_from_video(entry['video'])
            continue

        # Position Index (PI) = Settled - Finish
        if entry['settled'] is not None and entry['finish_pos'] is not None:
            entry['pi'] = entry['settled'] - entry['finish_pos']
        else:
            entry['pi'] = None

        # L400 PI = pos_400 - finish
        if entry['pos_400'] is not None and entry['finish_pos'] is not None:
            entry['l400_pi'] = entry['pos_400'] - entry['finish_pos']
        else:
            entry['l400_pi'] = None

        # L800 PI = pos_800 - finish
        if entry['pos_800'] is not None and entry['finish_pos'] is not None:
            entry['l800_pi'] = entry['pos_800'] - entry['finish_pos']
        else:
            entry['l800_pi'] = None

        # Sectional quality from PI
        entry['sectional_quality'] = compute_sectional_quality(entry['pi'])

        # Run-style / consumption from video
        entry['run_profile'] = extract_run_profile_from_video(entry['video'])

    # Compute class change between consecutive real races
    for i, entry in enumerate(entries):
        if entry['is_trial']:
            entry['class_change'] = 'N/A'
            continue
        # Find the next non-trial entry after this one
        next_real = None
        for j in range(i + 1, len(entries)):
            if not entries[j]['is_trial']:
                next_real = entries[j]
                break
        if next_real and entry['prize'] != '-' and next_real['prize'] != '-':
            entry['class_change'] = compute_class_change(int(entry['prize']), int(next_real['prize']))
        else:
            entry['class_change'] = '?'

    return entries


# ── Sectional Quality ─────────────────────────────────────────────────────

def compute_sectional_quality(pi: Optional[int]) -> str:
    """Compute 段速質量 from Position Index (PI = Settled - Finish).
    Positive = gained positions (faster sectionals).
    """
    if pi is None:
        return '未知'
    if pi >= 5:
        return '極快'
    elif pi >= 2:
        return '較快'
    elif pi >= -1:
        return '一般'
    elif pi >= -3:
        return '較慢'
    else:
        return '極慢'


def compute_class_change(current_prize: int, prev_prize: int) -> str:
    """Compute 班次落差 from prize money comparison."""
    if prev_prize == 0 or current_prize == 0:
        return '?'
    ratio = current_prize / prev_prize
    if ratio >= 2.5:
        return '↑↑大幅升班'
    elif ratio >= 1.3:
        return '↑升班'
    elif ratio <= 0.4:
        return '↓↓大幅降班'
    elif ratio <= 0.7:
        return '↓降班'
    else:
        return '='


# ── Form Lines (賽績線 API) ────────────────────────────────────────────────

import subprocess

# 賽績線查對手後續走勢。以前呢度 shell out 去 `claw_profile_scraper.py`（Racenet），
# 而 Racenet 全封之後每個名都回 {"error": "HTTP 202"} —— 實測 307/307 條對手行
# 「查冊失敗」，賽績線全場坐 60。`sb_horse_index.py` 由我哋自己抓過嘅 runner block
# 砌索引，離線、零請求，輸出格式逐個 key 一樣。Racenet 那條 fallback 已經剷走：
# 佢唯一嘅作用係喺索引未砌好嗰陣靜靜咁失敗，而唔係話畀我哋知索引未砌好。
_SB_INDEX_PATH = str(_SCRIPT_DIR.parent / 'skills' / 'au_racing' / 'sb_horse_index.py')

# 2026-10-10：以前每匹馬開一個 subprocess，每次重讀成份 34 MB 索引 ——
# 一個 10 場場次 110 次，佔本機流程 ~70 秒（85%）。而家同一個 process 只 load
# 一次（按檔案 mtime／大細失效），查詢照用 `sb_horse_index.lookup`，再行一次
# JSON 來回令型別同 subprocess 輸出逐個一樣。
_SB_INDEX_CACHE: dict = {}


def _sb_index_lookup(names, as_of=''):
    au_dir = str(Path(_SB_INDEX_PATH).parent)
    if au_dir not in sys.path:
        sys.path.insert(0, au_dir)
    import sb_horse_index
    index_path = Path(sb_horse_index.DEFAULT_INDEX)
    try:
        st = index_path.stat()
        key = (str(index_path), st.st_mtime_ns, st.st_size)
    except OSError:
        key = (str(index_path), None, None)
    if _SB_INDEX_CACHE.get('key') != key:
        _SB_INDEX_CACHE.clear()
        _SB_INDEX_CACHE['key'] = key
        _SB_INDEX_CACHE['index'] = sb_horse_index.load(index_path)
        if not _SB_INDEX_CACHE['index']:
            # `load()` 讀唔到／壞檔都回 `{}`，之後每個對手都變「查冊失敗」、
            # 賽績線全場坐 60，而以前一句警告都冇（2026-10-10 審計實測 109/110 匹）。
            print(f"  ⚠️ [FormLines] 對手索引係空或者讀唔到：{index_path} —— "
                  "賽績線會全部變「查冊失敗」", file=sys.stderr)
    out = sb_horse_index.lookup(names, index_path, as_of, index=_SB_INDEX_CACHE['index'])
    return json.loads(json.dumps(out, ensure_ascii=False))


# ⚠️ 賽績線嘅時點閘。`compute_form_lines_via_api` 數「對手喺**呢條往績行之後**有冇
# 再出賽／贏」，而條往績行係過去嘅。如果索引唔設上限，對手**當日**（即係我哋要
# 預測嗰場）嘅成績會被當成「後續走勢」計入去 —— 同 Sportsbet 表格頁嗰個賽後洩漏
# 一模一樣，只係由另一道門入。所以由 Racecard 路徑抽返場次日期做上限。
_AS_OF = ''


def _derive_as_of(path) -> str:
    """由 `.../2026-08-01 Flemington Race 1-9/08-01 Race 5 Racecard.md` 抽 2026-08-01。"""
    for part in reversed(Path(path).resolve().parts):
        m = re.match(r'(\d{4}-\d{2}-\d{2})\s', part)
        if m:
            return m.group(1)
    return ''


def compute_form_lines_via_api(entries: list[dict], max_races: int = 5) -> dict:
    """Extract Top-3 opponents per race and track their future form.
    
    V2 Upgrade (2026-04-08):
      - Tracks Top-3 opponents (1st/2nd/3rd) per race, excluding self
      - Adds Class tracking column (venue-based inference)
      - 3-tier strength: ✅✅超強 / ✅強 / ⚠️中 / ❌弱
      - 5-level overall rating
      - Graceful fallback when scraper unavailable
      - 8-column table format aligned with HKJC
    
    Returns markdown table strings and strong-form rating.
    """
    real_races = [e for e in entries if not e['is_trial']][:max_races]
    
    # 1. Identify Top-3 opponents per race
    queries = []
    for race_idx, race in enumerate(real_races):
        result_line = race.get('result_line', '')
        my_pos = race.get('finish_pos')
        if not result_line or my_pos is None:
            continue
            
        # Parse '1-Perfect Night (57kg), 2-Angling Angel...'
        pos_map = {}
        for pos_m in re.finditer(r'(\d+)-([^,(]+)\s*\(', result_line):
            pos_int = int(pos_m.group(1))
            horse_name = pos_m.group(2).strip()
            pos_map[pos_int] = horse_name
        
        # Collect Top-3 opponents (excluding self)
        lbl_map = {1: '(頭馬)', 2: '(亞軍)', 3: '(季軍)'}
        for target_pos in [1, 2, 3]:
            if target_pos == my_pos:
                continue
            if target_pos in pos_map:
                queries.append({
                    'race_idx': race_idx,
                    'date_dt': race.get('date_dt'),
                    'date_str': race.get('date', ''),
                    'venue': race.get('venue', ''),
                    'race_no': race.get('race_no', ''),
                    'my_pos': race.get('finish_pos'),
                    'margin': race.get('margin'),
                    'opp_pos': target_pos,
                    'opp_name': pos_map[target_pos],
                    'opp_prefix': lbl_map[target_pos],
                })
    
    if not queries:
        return {'table_lines': [], 'rating': '無資料', 'stats': 'N/A'}
    
    # 2. 查對手 —— `sb_horse_index.py`，離線索引
    unique_names = list(set(q['opp_name'] for q in queries))
    profile_data = {}
    scraper_available = True
    
    au_dir = str(Path(_SB_INDEX_PATH).parent)
    if au_dir not in sys.path:
        sys.path.insert(0, au_dir)
    if unique_names:
        # `as_of` 係時點閘，唔係優化 —— 冇 as-of 就等於畀對手當日成績漏入去。
        try:
            profile_data = _sb_index_lookup(unique_names, _AS_OF)
        except Exception as e:
            print(f"  [FormLines] 對手索引查詢失敗: {type(e).__name__}: {e}", file=sys.stderr)
            scraper_available = False
            
    from sb_horse_index import build_slug
    profiles = [profile_data.get(build_slug(q['opp_name']), {}) for q in queries]
    return render_form_lines(queries, profiles, _AS_OF, scraper_available)


def eligible_followup(record):
    if record.get('is_trial') or re.search(r'trial', record.get('venue') or '', re.I):
        return False
    try:
        return int(record.get('finish')) > 0
    except (ValueError, TypeError):
        return False


def render_form_lines(queries, profiles, as_of, scraper_available=True, *, accept=eligible_followup):
    """Render the same opponent evidence for an online lookup or a sealed replay."""
    from sb_horse_index import counting_runs
    if len(queries) != len(profiles):
        raise ValueError("opponent queries and profiles must have the same length")
    table_lines = []
    evidence_rows = []
    strong_score = 0.0
    total_valid = 0
    prev_race_idx = -1
    for q, opp_data in zip(queries, profiles):
        # ⚠️ 索引有兩種記錄，唔可以混住數（2026-08-04）：
        #   完整記錄  —— 由 runner block 嚟，嗰匹馬每一仗都見到（包括跑第八）
        #   partial   —— 由**對手名單**嚟，只喺佢入前三嗰陣先見到
        # partial 令覆蓋由 12.8% 升到 99.9%，但佢對「出賽次數」係有偏差嘅：
        # 淨計 partial 嘅話 future_places / future_runs 永遠 = 100%，
        # 於是每隻對手都變「中組」以上。
        #
        # 所以：已觀察勝出/上名次數兩種記錄都數，但**上名率分子同分母
        # 都只用完整記錄**。partial 只係見過嘅上名，唔保證涵蓋所有出賽。
        future_wins = 0
        future_places = 0        # observed Top-3 finishes (may be partial)
        future_places_complete = 0
        future_runs = 0          # 顯示用：見到嘅將來出賽（含 partial）
        future_runs_complete = 0 # 上名率分母：只計完整記錄
        future_classes = set()
        followups = []

        if 'runs' in opp_data:
            eligible = [r for r in opp_data['runs'] if accept(r)]
            for record in counting_runs(eligible):
                r = record
                try:
                    r_dt = datetime.strptime(r['date'], '%Y-%m-%d')
                    if not (q['date_dt'] and r_dt > q['date_dt']):
                        continue
                    if as_of and r['date'] >= as_of:
                        continue
                    followups.append({k: r.get(k) for k in
                                      ('date', 'finish', 'venue', 'class', 'partial')})
                    future_runs += 1
                    if not r.get('partial'):
                        future_runs_complete += 1
                    if r.get('class') in {'Metro', '省賽'}:
                        future_classes.add(r['class'])
                    finish = r.get('finish')
                    if finish == 1:
                        future_wins += 1
                    if finish is not None and 1 <= finish <= 3:
                        future_places += 1
                        if r.get('_complete_placed'):
                            future_places_complete += 1
                except Exception:
                    pass
        
        # Infer class from venues (AU-specific heuristic)
        class_str = '-'
        if future_classes:
            # The index owns venue classification. A second list here omitted
            # Warwick Farm and disagreed on Sandown/Kensington variants.
            has_metro = 'Metro' in future_classes
            has_country = '省賽' in future_classes
            if has_metro and not has_country:
                class_str = 'Metro'
            elif has_metro and has_country:
                class_str = 'Metro+省'
            else:
                class_str = '省賽'
        
        # 3-tier strength evaluation
        strength_lbl = "-"
        if not scraper_available:
            perf_str = "查冊不可用"
        elif 'error' in opp_data:
            perf_str = "查冊失敗"
        elif future_runs == 0:
            perf_str = "未有出賽"
        else:
            total_valid += 1
            # 只有 partial 記錄嗰陣「出 N 次」係錯嘅講法 —— 我哋只見到佢入前三
            # 嗰幾次。講真話，唔好講到似完整往績。
            if future_runs_complete == future_runs:
                perf_str = f"出 {future_runs} 次: {future_wins} 勝"
            else:
                perf_str = f"見前三 {future_places} 次: {future_wins} 勝"
                if future_runs_complete:
                    perf_str += f"（另有完整出賽 {future_runs_complete} 次記錄）"

            if future_wins >= 2 or (future_wins >= 1 and class_str == 'Metro'):
                strength_lbl = "✅✅ 超強組"
                strong_score += 2
            elif future_wins >= 1:
                strength_lbl = "✅ 強組"
                strong_score += 1
            elif future_runs_complete:
                # 有完整記錄先算得上名率
                # Numerator and denominator must describe the same sample.
                # Partial top-3 sightings cannot inflate this complete-run rate.
                place_rate = future_places_complete / future_runs_complete
                if place_rate >= 0.4:
                    strength_lbl = "⚠️ 中組"
                    strong_score += 0.5
                else:
                    strength_lbl = "❌ 弱組"
            elif future_places:
                # 只有 partial：見到佢入過前三但冇贏。呢個係正面證據，
                # 但**唔可以**當「上名率高」—— 佢跑輸嗰啲仗我哋見唔到。
                strength_lbl = "⚠️ 中組"
                strong_score += 0.5
            else:
                # 只有 partial 而且冇見過佢入前三 → 冇證據，唔係「弱」。
                # 判佢弱就係把「我哋見唔到」當成「佢差」，
                # 而呢個 repo 已經因為同一個錯誤改過兩個 leaf 嘅零點。
                perf_str = "未見前三"
                strength_lbl = "-"
                total_valid -= 1
        
        # Build table row — show race details only on first opponent row per race
        evidence_rows.append({
            'source_race_date': q['date_dt'].strftime('%Y-%m-%d') if q['date_dt'] else '',
            'venue': q['venue'], 'race_no': q['race_no'],
            'own_finish': q['my_pos'], 'own_margin': q['margin'],
            'opponent': q['opp_name'], 'opponent_finish': q['opp_pos'],
            'followups': followups,
        })
        is_first_opp = (q['race_idx'] != prev_race_idx)
        prev_race_idx = q['race_idx']
        
        race_num_str = str(q['race_idx'] + 1) if is_first_opp else ""
        date_col = q['date_str'] if is_first_opp else ""
        venue_col = f"{q['venue']} R{q['race_no']}" if is_first_opp else ""
        
        my_pos_str = str(q['my_pos']) if q['my_pos'] and is_first_opp else ''
        if is_first_opp and q['margin'] is not None and q['margin'] > 0:
            my_pos_str += f" (-{q['margin']}L)"
        
        table_lines.append(
            f"| {race_num_str} | {date_col} | {venue_col} | "
            f"{my_pos_str} | [{q['opp_pos']}] {q['opp_name']} {q['opp_prefix']} | {class_str} | {perf_str} | {strength_lbl} |"
        )
        
    rating, stats_str = form_line_rating(strong_score, total_valid, scraper_available, bool(table_lines))
    return {
        'table_lines': table_lines,
        'rating': rating,
        'stats': stats_str,
        'evidence': {'schema': 'au/formline-evidence-v1', 'as_of': as_of or '',
                     'rows': evidence_rows},
    }


def form_line_rating(strong_score, total_valid, scraper_available, has_rows):
    # 5-level overall rating. "無資料" is reserved for no opponent-line sample.
    # If Top-3 opponent rows exist but none has subsequent form yet, keep the
    # sample visible as pending instead of collapsing it to no-data.
    rating = "無資料"
    stats_str = "N/A"
    if total_valid > 0:
        ratio = strong_score / total_valid
        score_text = str(int(strong_score)) if float(strong_score).is_integer() else f"{strong_score:.1f}"
        stats_str = f"{score_text}/{total_valid}"
        if strong_score >= 2 and ratio >= 0.7:
            rating = "✅✅ 極強"
        elif strong_score >= 1 and ratio >= 0.5:
            rating = "✅ 強"
        elif ratio >= 0.3:
            rating = "中強"
        elif ratio >= 0.15:
            rating = "中弱"
        else:
            rating = "❌ 弱"
    elif not scraper_available:
        rating = "查冊不可用"
    elif has_rows:
        rating = "待驗證"
        stats_str = "0/0"
            
    return rating, stats_str


# ── Run-Style / Consumption Extraction ───────────────────────────────────

def extract_run_profile_from_video(video: str) -> dict:
    """Extract run-style / consumption data from Video commentary.

    Parses English abbreviations commonly used in AU race videos:
    - Running style: Led, handy, MF, WTMF, tail, last, S/A
    - Width: XW, XWNC (X wide no cover)
    - Effort: keen, faded, DGO, ROS, flashed home
    """
    result = {
        'run_style': '未知',
        'run_style_en': '',
        'width': 0,
        'no_cover': False,
        'effort_signals': [],
        'consumption': '未知',
    }

    if not video or video == 'None':
        return result

    v = video.upper()

    # ── Running style detection ──
    # Check for settled position first, which is the most reliable indicator
    settled_match = re.search(r'\b(?:SETT|SETTLED)\s+([A-Z0-9/]+(?:-[A-Z0-9/]+)*)\b', v)
    if settled_match:
        pos_str = settled_match.group(1)
        if 'LED' in pos_str or 'LEAD' in pos_str or '1ST' in pos_str:
            result['run_style'] = '前領'
            result['run_style_en'] = 'Led'
        elif '2ND' in pos_str or '3RD' in pos_str:
            result['run_style'] = '居中前'
            result['run_style_en'] = 'Handy'
        elif '4TH' in pos_str or '5TH' in pos_str or '6TH' in pos_str:
            result['run_style'] = '居中'
            result['run_style_en'] = 'Mid'
        elif 'WTMF' in pos_str:
            result['run_style'] = '中後'
            result['run_style_en'] = 'WTMF'
        elif 'MF' in pos_str:
            result['run_style'] = '居中'
            result['run_style_en'] = 'MF'
        elif 'LAST' in pos_str or 'TAIL' in pos_str or 'BACK' in pos_str:
            result['run_style'] = '後追'
            result['run_style_en'] = 'Last/Tail'
        elif re.search(r'(?:7|8|9|1[0-9])(?:TH)\b', pos_str):
            result['run_style'] = '居中後'
            result['run_style_en'] = 'Mid-rear'
            
    # Also catch "LED SETT"
    if result['run_style'] == '未知' and re.search(r'\bLED\s+(?:SETT|SETTLED)\b', v):
        result['run_style'] = '前領'
        result['run_style_en'] = 'Led'

    # Fallback to general keyword search if settled position not found or not matched
    if result['run_style'] == '未知':
        if re.search(r'\bLED\b', v) and not re.search(r'O/L', v) and not re.search(r'OUTSIDE LEAD', v):
            result['run_style'] = '前領'
            result['run_style_en'] = 'Led'
        elif re.search(r'\bS/A\b', v) or re.search(r'\bSLOW\s*(TO\s*)?BEGIN', v):
            result['run_style'] = '慢出'
            result['run_style_en'] = 'S/A'
        elif re.search(r'\bWTMF\b', v):
            result['run_style'] = '中後'
            result['run_style_en'] = 'WTMF'
        elif re.search(r'\bLAST\b', v) or re.search(r'\bTAIL\b', v) or re.search(r'\bBACK\b', v):
            result['run_style'] = '後追'
            result['run_style_en'] = 'Last/Tail'
        elif re.search(r'\bMF\b', v) and re.search(r'HANDY', v):
            result['run_style'] = '居中前'
            result['run_style_en'] = 'MF/handy'
        elif re.search(r'\bMF\b', v):
            result['run_style'] = '居中'
            result['run_style_en'] = 'MF'
        elif re.search(r'\bHANDY\b', v):
            result['run_style'] = '居中前'
            result['run_style_en'] = 'Handy'
        elif re.search(r'[2-3](?:RD|ND|TH)\b', v):
            result['run_style'] = '居中前'
            result['run_style_en'] = 'Handy'
        elif re.search(r'[4-6](?:TH)\b', v):
            result['run_style'] = '居中'
            result['run_style_en'] = 'Mid'
        elif re.search(r'[7-9](?:TH)\b|1[0-9](?:TH)\b', v):
            result['run_style'] = '居中後'
            result['run_style_en'] = 'Mid-rear'

    # ── Width extraction ──
    width_matches = re.findall(r'(\d+)W', v)
    if width_matches:
        widths = [int(w) for w in width_matches]
        result['width'] = max(widths)

    # ── No cover ──
    if 'NC' in v or 'NO COVER' in v or 'WITHOUT COVER' in v:
        result['no_cover'] = True

    # ── Effort signals ──
    if re.search(r'\bKEEN\b', v) or 'HEAD UP' in v or 'OVER RAC' in v:
        result['effort_signals'].append('搶口')
    if re.search(r'\bFADED\b', v) or re.search(r'\bDROPPED\b', v) or 'STRUGGLED' in v:
        result['effort_signals'].append('乏力')
    if 'DGO' in v or 'DIDN\'T GO ON' in v:
        result['effort_signals'].append('無以為繼')
    if 'DRO' in v:
        result['effort_signals'].append('無反應')
    if re.search(r'ROS\b', v) or 'RAN ON STRONG' in v:
        result['effort_signals'].append('後勁強')
    if 'FLASHED HOME' in v or 'CHARGED HOME' in v:
        result['effort_signals'].append('末段急衝')
    if 'KEPT COMING' in v or 'FOUGHT' in v or 'GAMELY' in v:
        result['effort_signals'].append('鬥志強')
    if 'HELD UP' in v or 'BLOCKED' in v:
        result['effort_signals'].append('受困')
    if re.search(r'U/P\b', v) or 'URGED' in v or 'SCRUBBED' in v:
        result['effort_signals'].append('催策')
    if 'EASED' in v:
        result['effort_signals'].append('收韁')

    # ── Consumption level ──
    w = result['width']
    nc = result['no_cover']
    has_keen = '搶口' in result['effort_signals']
    has_faded = '乏力' in result['effort_signals'] or '無以為繼' in result['effort_signals']

    if w >= 5 or (w >= 4 and nc):
        result['consumption'] = '極高'
    elif w >= 4 or (w >= 3 and nc) or (w >= 3 and has_keen):
        result['consumption'] = '高'
    elif w >= 3 or (w >= 2 and nc) or has_keen:
        result['consumption'] = '中等'
    elif w >= 2:
        result['consumption'] = '中低'
    elif w >= 1:
        result['consumption'] = '低'
    else:
        # No width info — guess from style
        if result['run_style'] in ('前領',):
            result['consumption'] = '中等'  # Leading = steady effort
        elif result['run_style'] in ('後追', '慢出'):
            result['consumption'] = '低'
        else:
            result['consumption'] = '中低'

    return result


# ── PI Trend Computation ──────────────────────────────────────────────────

def compute_pi_trends(entries: list[dict]) -> dict:
    """Compute Position Index trends from the configured window of formal starts.

    Returns trend info for:
    - PI (Settled - Finish): overall positional gain
    - L400 PI (pos_400 - Finish): last 400m ability
    """
    real_races = [e for e in entries if not e['is_trial']][:MAX_REAL_RACES_FOR_COMPUTE]

    result = {
        'pi_values': [],
        'l400_pi_values': [],
        'pi_trend': '數據不足',
        'l400_pi_trend': '數據不足',
        'pi_summary': '',
    }

    for field in ('pi', 'l400_pi'):
        available = [(i, r) for i, r in enumerate(real_races, 1) if r[field] is not None]
        result[field + '_values'] = [r[field] for _, r in available]
        result[field + '_coverage'] = (f"涵蓋最近 {available[-1][0]} 場，" +
                                       '、'.join(str(r.get('date') or '日期未載') for _, r in available)) if available else ''
    pis, l400s = result['pi_values'], result['l400_pi_values']

    # PI trend
    if len(pis) >= 3:
        delta = pis[0] - pis[2]

        if abs(delta) < 0.5:
            result['pi_trend'] = '穩定'
        elif delta > 1.5:
            result['pi_trend'] = '上升軌 ✅'
        elif delta > 0:
            result['pi_trend'] = '微升'
        elif delta < -1.5:
            result['pi_trend'] = '衰退中 ⚠️'
        else:
            result['pi_trend'] = '微跌'

    # L400 PI trend
    if len(l400s) >= 3:
        delta = l400s[0] - l400s[2]

        if abs(delta) < 0.5:
            result['l400_pi_trend'] = '穩定'
        elif delta > 1.5:
            result['l400_pi_trend'] = '上升軌 ✅'
        elif delta > 0:
            result['l400_pi_trend'] = '微升'
        elif delta < -1.5:
            result['l400_pi_trend'] = '衰退中 ⚠️'
        else:
            result['l400_pi_trend'] = '微跌'

    return result


# ── Cumulative Consumption ────────────────────────────────────────────────

def compute_cumulative_consumption(entries: list[dict]) -> dict:
    """Compute cumulative consumption from recent 3 real races.

    Weighting: last race 0.5, previous 0.3, before that 0.2
    """
    consumption_scores = {
        '極高': 5, '高': 4, '中等': 3, '中低': 2, '低': 1, '未知': 2.5
    }
    weights = [0.5, 0.3, 0.2]

    real_races = [e for e in entries if not e['is_trial']][:3]

    result = {
        'weighted_score': 0,
        'cumulative_level': '未知',
        'recent_consumptions': [],
    }

    if not real_races:
        return result

    total_weight = 0
    weighted_sum = 0
    for i, race in enumerate(real_races):
        c = race.get('run_profile', {}).get('consumption', '未知')
        result['recent_consumptions'].append(c)
        w = weights[i] if i < len(weights) else 0.1
        weighted_sum += consumption_scores.get(c, 2.5) * w
        total_weight += w

    if total_weight > 0:
        score = weighted_sum / total_weight
        result['weighted_score'] = round(score, 1)

        if score >= 4.5:
            result['cumulative_level'] = '嚴重'
        elif score >= 3.5:
            result['cumulative_level'] = '中等偏高'
        elif score >= 2.5:
            result['cumulative_level'] = '中等'
        elif score >= 1.5:
            result['cumulative_level'] = '輕微'
        else:
            result['cumulative_level'] = '極輕'

    return result


# ── Engine Type Classification ────────────────────────────────────────────

def classify_engine_type(entries: list[dict]) -> dict:
    """Classify horse engine type from running style patterns.

    Uses video-derived run_style and PI to determine:
    - Type A (前領均速): Consistently in front, even positional movement
    - Type B (末段爆發): Runs from behind, strong L400 PI
    - Type C (持續衝刺): Flexible positioning, consistent effort
    - Type A/B (混合): No clear pattern
    """
    result = {
        'type': 'A/B',
        'type_cn': '混合型',
        'confidence': '低',
        'evidence': [],
    }

    real_races = [e for e in entries if not e['is_trial']][:MAX_REAL_RACES_FOR_COMPUTE]

    if len(real_races) < 2:
        result['evidence'].append('數據不足 (少於2場正式賽事)')
        return result

    l400_gains = [r['l400_pi'] for r in real_races if r.get('l400_pi') is not None]
    # One classification per formal race, shared with the displayed evidence.
    n_formal = len(real_races)
    d_front = d_presser = d_mid = d_back = d_none = 0
    for _r in real_races:
        _style = _r.get('run_profile', {}).get('run_style', '未知')
        _settled = _r.get('settled')
        if _style == '前領':
            d_front += 1
        elif _style == '居中前':
            d_presser += 1
        elif _style in ('後追', '慢出', '居中後'):
            d_back += 1
        elif _style != '未知':
            d_mid += 1
        elif _settled is None:
            d_none += 1
        elif _settled == 1:
            d_front += 1
        elif _settled <= 3:
            d_presser += 1
        elif _settled >= 7:
            d_back += 1
        else:
            d_mid += 1

    def _disp_counts() -> str:
        return (f'前{d_front}/居中前{d_presser}/中{d_mid}/後{d_back}/無走位{d_none}'
                f' (正式賽{n_formal}場，試閘不計)')

    front_count, presser_count, mid_count, back_count = d_front, d_presser, d_mid, d_back
    total_valid = n_formal

    avg_l400_gain = sum(l400_gains) / len(l400_gains) if l400_gains else 0

    # V3: Classification with presser awareness
    combined_front = front_count + presser_count  # For evidence display
    if total_valid >= 3:
        front_pct = front_count / total_valid  # True leaders only
        presser_pct = presser_count / total_valid
        back_pct = back_count / total_valid

        if front_pct >= 0.4:  # V3: true front-runners (前領)
            result['type'] = 'A'
            result['type_cn'] = '前領均速型'
            result['evidence'].append(f'前領 {d_front}/{n_formal} 場正式賽')
            result['confidence'] = '高' if front_pct >= 0.6 else '中'
        elif (front_pct + presser_pct) >= 0.6 and front_pct >= 0.2:
            # Mix of front + presser = still front-biased
            result['type'] = 'A'
            result['type_cn'] = '前領均速型'
            result['evidence'].append(f'前領 {d_front} + 居中前 {d_presser}/{n_formal} 場正式賽')
            result['confidence'] = '中'
        elif presser_pct >= 0.5:
            # V3: Mostly tracking leader = presser type
            result['type'] = 'A/B'
            result['type_cn'] = '跟前型'
            result['evidence'].append(f'居中前 {d_presser}/{n_formal} 場正式賽 (非前領)')
            result['confidence'] = '中'
        elif back_pct >= 0.5 and avg_l400_gain >= 1.5:
            result['type'] = 'B'
            result['type_cn'] = '末段爆發型'
            result['evidence'].append(f'後段跑法 {d_back}/{n_formal} 場正式賽')
            result['evidence'].append(f'平均 L400 追前 {avg_l400_gain:.1f} 位')
            result['confidence'] = '高' if back_pct >= 0.7 and avg_l400_gain >= 2.0 else '中'
        elif back_pct >= 0.5 and avg_l400_gain < 1.5:
            result['type'] = 'B'
            result['type_cn'] = '後追型(爆發力一般)'
            result['evidence'].append(f'後段跑法但 L400 位移 {avg_l400_gain:.1f} 偏低；' + _disp_counts())
            result['confidence'] = '低'
        elif abs(front_pct - back_pct) < 0.2:
            result['type'] = 'C'
            result['type_cn'] = '持續衝刺型'
            result['evidence'].append('跑法多變 ' + _disp_counts())
            result['confidence'] = '中'
        else:
            result['type'] = 'A/B'
            result['type_cn'] = '混合型'
            result['evidence'].append(_disp_counts())
            result['confidence'] = '低'
    else:
        result['evidence'].append('場次不足，未能可靠分類')

    return result


STYLE_WEIGHTS_RECENT = [3.0, 2.0, 1.5, 1.0, 0.75, 0.5]


def _confidence_rank(label: str) -> int:
    return {'高': 2, '中': 1, '低': 0, 'High': 2, 'Medium': 1, 'Low': 0}.get(label, 0)


def _aggregate_confidence(labels: list[str]) -> str:
    if not labels:
        return 'Low'
    avg = sum(_confidence_rank(x) for x in labels) / len(labels)
    if avg >= 1.5:
        return 'High'
    if avg >= 0.75:
        return 'Medium'
    return 'Low'


def _pace_confidence(style_profiles: list[dict], n_leaders: int, n_pressers: int, field_size: int,
                     venue: str = '') -> str:
    if not style_profiles or field_size == 0:
        return 'Low'
    low_count = sum(1 for p in style_profiles if p.get('confidence') == '低')
    high_or_mid = sum(1 for p in style_profiles if p.get('confidence') in ('高', '中'))
    if low_count / max(field_size, 1) >= 0.45:
        return 'Low'
    if high_or_mid / max(field_size, 1) < 0.6:
        return 'Low'
    if not venue:
        return 'Mixed'
    if n_leaders == 0 and n_pressers <= 1:
        return 'Mixed'
    return 'Clear'


def _au_style_from_entry(entry: dict) -> Tuple[Optional[str], str]:
    """Return running-style signal using in-race video/settled evidence only.

    Finishing position and Last10 are deliberately excluded: AU data is already
    sparse, and result position is a poor proxy for early/mid-race map position.
    """
    style = entry.get('run_profile', {}).get('run_style', '未知')
    if style == '前領':
        return 'front', 'video=Led'
    if style == '居中前':
        return 'presser', 'video=Handy'
    if style in ('後追', '慢出', '居中後'):
        return 'closer', f'video={style}'
    if style in ('居中', '中後'):
        return 'mid_pack', f'video={style}'

    settled = entry.get('settled')
    if settled is not None:
        try:
            settled_i = int(settled)
        except (TypeError, ValueError):
            settled_i = 0
        if settled_i == 1:
            return 'front', 'settled=1'
        if 2 <= settled_i <= 3:
            return 'presser', f'settled={settled_i}'
        if 4 <= settled_i <= 6:
            return 'mid_pack', f'settled={settled_i}'
        if settled_i >= 7:
            return 'closer', f'settled={settled_i}'

    return None, '無 video/settled 走位證據'


def weighted_au_running_style(entries: list[dict]) -> dict:
    """V5: Weighted recent AU running style profile, Sportsbet video/settled only.

    V4 將**兩種完全唔同**嘅情況都寫成「守中」：
      (a) 完全冇 video/settled 走位證據 —— 我哋唔知佢點跑；
      (b) 有證據但冇一種跑法佔優 —— 佢真係跑法多變。
    兩者夾埋令「守中」佔咗 68.7% 嘅 runner，於是任何量跑法判別力嘅嘗試都會被
    呢舊預設值溝淡：2026-09-02 實測，溝埋量場內 AUC 0.5149，剔走之後
    **0.5489 [0.5241, 0.5781]**（EXP-20260902-01）。所以呢度改為三態分開：
      unknown  —— 冇證據，落唔到任何跑法結論
      mixed    —— 有證據，但跑法多變
      <實測跑法> —— front / presser / mid_pack / closer

    `mid_pack` 而家係一個**實測到**嘅跑法（近仗真係守中），唔再係 fallback。
    """
    result = {
        'style': 'unknown',
        'style_cn': '未知',
        'style_3way': '未知',
        'confidence': '無',
        'evidence': ['冇 video/settled 走位證據 —— 唔預設守中'],
        'valid_races': 0,
    }
    real_entries = [e for e in entries if not e.get('is_trial')][:MAX_REAL_RACES_FOR_COMPUTE]
    scores = {'front': 0.0, 'presser': 0.0, 'mid_pack': 0.0, 'closer': 0.0}
    counts = {'front': 0, 'presser': 0, 'mid_pack': 0, 'closer': 0}
    notes = []
    total_weight = 0.0

    for i, entry in enumerate(real_entries[:6]):
        style, note = _au_style_from_entry(entry)
        if not style:
            continue
        weight = STYLE_WEIGHTS_RECENT[i] if i < len(STYLE_WEIGHTS_RECENT) else 0.5
        scores[style] += weight
        counts[style] += 1
        total_weight += weight
        if len(notes) < 3:
            notes.append(f"近{i+1}仗{note}")

    if total_weight <= 0:
        return result

    dominant = max(scores.items(), key=lambda x: x[1])
    dominant_pct = dominant[1] / total_weight
    style_map = {'front': '前領', 'presser': '跟前', 'mid_pack': '守中', 'closer': '後上'}
    three_way_map = {'front': '前置', 'presser': '前置', 'mid_pack': '守中', 'closer': '後上'}

    result['valid_races'] = sum(counts.values())
    settled_enough = dominant_pct >= 0.45 and counts[dominant[0]] >= 2
    if settled_enough:
        result['style'] = dominant[0]
        result['style_cn'] = style_map[dominant[0]]
        result['style_3way'] = three_way_map[dominant[0]]
        result['confidence'] = '高' if (dominant_pct >= 0.65 and counts[dominant[0]] >= 3) else '中'
    else:
        # 有走位證據但冇一種跑法佔優。呢個係「跑法多變」，唔係「守中」——
        # 寫成守中就係製造一個從來冇觀察過嘅跑法。
        result['style'] = 'mixed'
        result['style_cn'] = '多變'
        result['style_3way'] = '多變'
        result['confidence'] = '低'
    result['evidence'] = [
        f"{style_map[dominant[0]]}加權佔{dominant_pct:.0%} ({counts[dominant[0]]}/{result['valid_races']}場)",
        '；'.join(notes) if notes else '無具體走位註記',
    ]
    return result


# 官方 Speedmap 混合權重。EXP-20260902-03：353 場，w 只喺 dev（247 場，
# 2025-08→2026-05）揀，曲線平滑峰喺 0.3；未碰過嘅 holdout（106 場）
# 混合 ρ +0.433 vs 單用我哋 +0.370，差 +0.063 CI [+0.023, +0.102] ✅。
OFFICIAL_SPEEDMAP_WEIGHT = 0.3


def weighted_settle_estimate(entries: list[dict]) -> Optional[float]:
    """近仗起步位嘅加權平均（越細 = 越前）。冇走位證據就返 None。

    同 `weighted_au_running_style()` 食同一批證據、同一組權重 —— 分別係佢出
    四個 bucket，呢個出一個連續值，可以同官方 Speedmap 嘅位序直接溝。
    """
    total = weight_sum = 0.0
    index = 0
    for entry in entries:
        if entry.get('is_trial'):
            continue
        if index >= len(STYLE_WEIGHTS_RECENT):
            break
        settled = entry.get('settled')
        index += 1
        if settled is None:
            continue
        weight = STYLE_WEIGHTS_RECENT[index - 1]
        total += weight * float(settled)
        weight_sum += weight
    return total / weight_sum if weight_sum > 0 else None


def blend_settle_predictions(rows: list[dict]) -> dict:
    """{馬號: 混合預測定位序}。場內 z-score 溝完再排名，1 = 最前。

    兩個來源都有先溝；只得一個就用嗰個；兩個都冇就唔會出現喺結果度
    （唔可以當佢「排最後」—— 冇證據唔係後上）。
    """
    def zs(values):
        have = [v for v in values if v is not None]
        if len(have) < 2:
            return [0.0 if v is not None else None for v in values]
        mean = sum(have) / len(have)
        var = sum((v - mean) ** 2 for v in have) / len(have)
        sd = var ** 0.5
        if sd <= 0:
            return [0.0 if v is not None else None for v in values]
        return [None if v is None else (v - mean) / sd for v in values]

    z_ours = zs([r.get('ours') for r in rows])
    z_official = zs([r.get('official') for r in rows])
    scored = []
    for row, zo, zf in zip(rows, z_ours, z_official):
        if zo is not None and zf is not None:
            value = OFFICIAL_SPEEDMAP_WEIGHT * zf + (1 - OFFICIAL_SPEEDMAP_WEIGHT) * zo
        elif zo is not None:
            value = zo
        elif zf is not None:
            value = zf
        else:
            continue
        scored.append((value, row['num']))
    scored.sort()
    return {num: rank for rank, (_v, num) in enumerate(scored, 1)}


def _recent_au_running_style(entries: list[dict]) -> str:
    """Backward-compatible wrapper for scripts expecting a simple style string."""
    return weighted_au_running_style(entries)['style']


def _classify_pace_v2(n_leaders: int, n_on_pace: int, field_size: int,
                       distance: int = 1200, going: str = '',
                       n_pressers: int = 0) -> str:
    """V3: Multi-factor pace classification.

    Returns Chinese labels: 未明 / 極慢 / 慢 / 正常 / 快 / 極快
    Factors: leader count, front pressure ratio, distance, going.
    """
    if field_size == 0:
        return '正常'

    # ⚠️ 冇認出任何領放馬 = 「冇證據」，唔係「冇步速」。
    # `leaders` 只收跑法判定為 front 嘅馬（好嚴格），舊版喺呢度照計落去：
    # 0×2.5 + pressers×0.3 永遠 < 1.5 → 一律「極慢」。2026-09-09→10-08 實測
    # 653/653 場「極慢」都係 leaders=0，佔全部 53% 場次 —— 一半報告寫住極慢步速，
    # 其實係我哋唔知邊匹會帶。純報告欄位：race_shape 冇排名權重，
    # 步速形勢修正（WC_PACE_BIAS）已經剷走，所以唔郁排名。
    if n_leaders == 0:
        return '未明'

    # Base score from leader/presser pressure
    # V3: Pressers only contribute pace when leaders are present
    # Without leaders, pressers settle and tempo drops
    presser_weight = 1.0 if n_leaders >= 1 else 0.3  # Pressers chase leaders; no leaders = no pressure
    base_score = n_leaders * 2.5 + n_pressers * presser_weight + n_on_pace * 0.2

    # Distance modifier: shorter = inherently faster pace
    dist_mod = {1000: 1.4, 1100: 1.2, 1200: 1.1, 1300: 1.0,
                1400: 0.95, 1600: 0.9, 1800: 0.85, 2000: 0.8,
                2200: 0.75, 2400: 0.7}
    d = min(dist_mod.keys(), key=lambda k: abs(k - distance))
    base_score *= dist_mod[d]

    # Going modifier
    going_lower = str(going).lower()
    if any(w in going_lower for w in ['heavy', 'soft 7', 'soft 8']):
        base_score *= 0.8   # Heavy drains energy, slows pace
    elif 'soft' in going_lower:
        base_score *= 0.9
    elif any(w in going_lower for w in ['firm', 'good 1', 'good 2']):
        base_score *= 1.1   # Firm = leaders hold better

    # Map to 5-tier Chinese labels
    if base_score >= 7.0:
        return '極快'
    elif base_score >= 4.5:
        return '快'
    elif base_score >= 2.5:
        return '正常'
    elif base_score >= 1.5:
        return '慢'
    else:
        return '極慢'


def _classify_pace_volatility(n_leaders: int, n_closers: int, field_size: int) -> str:
    """Pace volatility: how predictable the pace scenario is.

    Returns: Stable / Volatile / Chaotic
    Used internally by MC simulator for sigma adjustment — NOT shown to LLM analysts.
    """
    if field_size == 0:
        return 'Stable'

    closer_ratio = n_closers / field_size

    if n_leaders >= 4 and n_closers >= 3:
        return 'Chaotic'
    elif n_leaders >= 3 and closer_ratio >= 0.3:
        return 'Volatile'
    else:
        return 'Stable'


def _going_line_fallback(display_going) -> str:
    """`- **going:**` 一行俾引擎 parse：以「未知」開頭 = 唔入分（data_prep._parse_speed_map）。
    官方場地有值就喺括號寫出真值（同「場地狀況（顯示）」同一來源），調查員／讀者唔會再見到光禿禿「未知」。
    唔可以直接寫 `Soft 5` —— 嗰樣會令 speed_map.going 有值而改變 track／wet 分。"""
    shown = str(display_going or '').strip()
    return f"未知（官方場地 {shown}，顯示用、未入步速圖計分）" if shown else '未知'


def build_au_speed_map_block(horses: list[dict], today_dist_m: int = 0,
                             venue: str = '', going: str = '', display_going=None) -> tuple[str, dict]:
    """V4: Build the first-class AU speed map at Facts generation time.
    Uses video/settled weighted run-style evidence, not finishing positions.
    """
    leaders, pressers, on_pace, mid_pack, closers = [], [], [], [], []
    unclassified = []   # 冇走位證據／跑法多變：唔可以扮 mid_pack 去撐大守中組
    style_profiles = []

    settle_rows = []
    for horse in horses:
        entries = horse.get('dossier_entries', [])
        engine = classify_engine_type(entries)
        style_profile = weighted_au_running_style(entries)
        style = style_profile['style']
        barrier = horse.get('barrier', 99)
        num = horse.get('num')
        if num:
            style_profiles.append({'num': num, **style_profile})
            settle_rows.append({
                'num': num,
                'ours': weighted_settle_estimate(entries),
                'official': horse.get('official_speed_pos'),
            })

        # Style takes priority over engine type. Low-confidence engine-only front
        # signals route to presser, not leader, to avoid false fast maps in AU.
        if style == 'front':
            leaders.append({'num': num, 'barrier': barrier})
        elif style == 'closer' or engine.get('type') == 'B':
            closers.append({'num': num, 'barrier': barrier})
        elif style == 'presser':
            pressers.append({'num': num, 'barrier': barrier})
        elif engine.get('type') == 'A' and style_profile.get('confidence') == '低':
            pressers.append({'num': num, 'barrier': barrier})
        elif engine.get('type') == 'A' and style == 'mid_pack':
            # Engine says front but recent style says mid — compromise to presser
            pressers.append({'num': num, 'barrier': barrier})
        elif engine.get('type') == 'C' and barrier and barrier <= 4:
            on_pace.append({'num': num, 'barrier': barrier})
        elif style == 'mid_pack':
            mid_pack.append({'num': num, 'barrier': barrier})
        else:
            # style 係 unknown / mixed 而引擎又冇話到 —— 呢啲馬我哋根本唔知點跑。
            # 舊版掃入 mid_pack，令守中組睇落好厚，其實大部分係「唔知」。
            unclassified.append({'num': num, 'barrier': barrier})

    for group in (leaders, pressers, on_pace, mid_pack, closers, unclassified):
        group.sort(key=lambda h: h['barrier'])

    field_size = len(horses)
    predicted_pace = _classify_pace_v2(len(leaders), len(on_pace), field_size,
                                       today_dist_m or 1200, going,
                                       n_pressers=len(pressers))
    pace_volatility = _classify_pace_volatility(len(leaders), len(closers), field_size)
    style_confidence = _aggregate_confidence([p.get('confidence', '低') for p in style_profiles])
    pace_confidence = _pace_confidence(style_profiles, len(leaders), len(pressers), field_size, venue)

    def _nums(group):
        return [h['num'] for h in group if h.get('num')]

    # Speedmap cache may predate scratchings. Only compress the order when
    # every current runner has a prediction; otherwise missing runners make
    # their relative places unknowable, so suppress impossible positions.
    official_values = [r['official'] for r in settle_rows]
    complete = len(settle_rows) == field_size and all(
        isinstance(v, int) and not isinstance(v, bool) and v > 0 for v in official_values
    )
    for row in settle_rows:
        value = row['official']
        if complete:
            row['official'] = 1 + sum(other < value for other in official_values)
        elif not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= field_size:
            row['official'] = None

    blended = blend_settle_predictions(settle_rows)
    official_map = {r['num']: r['official'] for r in settle_rows if r.get('official')}
    ours_map = {r['num']: round(r['ours'], 1) for r in settle_rows if r.get('ours') is not None}
    speed_map = {
        'predicted_pace': predicted_pace,
        'expected_pace': predicted_pace,   # backward-compatible alias
        'pace_confidence': pace_confidence,
        'style_confidence': style_confidence,
        'pace_volatility': pace_volatility,
        'leaders': _nums(leaders),
        'pressers': _nums(pressers),  # V3: new field
        'on_pace': _nums(on_pace),
        'mid_pack': _nums(mid_pack),
        'closers': _nums(closers),
        'unclassified': _nums(unclassified),
        # 三條並排嘅預測起步位（越細 = 越前）：
        #   official_settle —— 完整圖按現役馬重排；不完整圖剔除超出場數的值
        #   our_settle      —— 我哋近仗加權起步位
        #   blended_settle  —— 30/70 混合之後嘅場內排序（EXP-20260902-03）
        # 兩個來源近乎正交（ρ +0.005），所以佢哋唔同意本身就係一個訊號。
        'official_settle': official_map,
        'our_settle': ours_map,
        'blended_settle': blended,
        'going': going,  # V3: pass going for MC engine
        'track_bias': (
            f"FACTS_SPEED_MODEL: {venue or 'Unknown venue'} {today_dist_m or '?'}m; "
            "using barriers, video/settled weighted recent run style, and engine cross-check."
        ),
        'tactical_nodes': (
            f"FACTS_SPEED_MODEL: leaders={len(leaders)}, pressers={len(pressers)}, "
            f"on_pace={len(on_pace)}, mid={len(mid_pack)}, closers={len(closers)}, "
            f"unclassified={len(unclassified)}; "
            f"predicted pace {predicted_pace}; pace_confidence={pace_confidence}."
        ),
        'collapse_point': (
            "FACTS_SPEED_MODEL: high early pressure upgrades closers/savers; "
            "controlled tempo upgrades leaders/on-pace runners."
        ),
        'style_evidence': [
            f"#{p['num']} {p.get('style_3way', '?')}/{p.get('style_cn', '?')}({p.get('confidence', '低')})"
            for p in style_profiles
        ],
        'source': 'FACTS_SPEED_MODEL_V4',
    }

    def _fmt(nums):
        return '[' + ', '.join(str(n) for n in nums if n) + ']'

    def _fmt_map(mapping):
        return '[' + ', '.join(f"{k}:{v}" for k, v in sorted(mapping.items())) + ']'

    lines = [
        '### 🗺️ 自動步速圖 (Python Facts Model V4)',
        f"- **predicted_pace:** {speed_map['predicted_pace']}",
        f"- **pace_confidence:** {speed_map['pace_confidence']}",
        f"- **style_confidence:** {speed_map['style_confidence']}",
        f"- **leaders:** {_fmt(speed_map['leaders'])}",
        f"- **pressers:** {_fmt(speed_map['pressers'])}",
        f"- **on_pace:** {_fmt(speed_map['on_pace'])}",
        f"- **mid_pack:** {_fmt(speed_map['mid_pack'])}",
        f"- **closers:** {_fmt(speed_map['closers'])}",
        f"- **unclassified:** {_fmt(speed_map['unclassified'])}",
        f"- **official_settle:** {_fmt_map(speed_map['official_settle'])}",
        "- **official_settle_說明:** Sportsbet 預測走位；全體有預測時按現役馬重排，不完整時隱藏超出場數的值。與近仗跑法不同不代表出錯。",
        f"- **our_settle:** {_fmt_map(speed_map['our_settle'])}",
        f"- **blended_settle:** {_fmt_map(speed_map['blended_settle'])}",
        f"- **style_evidence:** {'; '.join(speed_map['style_evidence'])}",
        f"- **going:** {going or _going_line_fallback(display_going)}",
        *([f"- **場地狀況（顯示）:** {display_going}"] if display_going else []),
        f"- **track_bias:** {speed_map['track_bias']}",
        f"- **tactical_nodes:** {speed_map['tactical_nodes']}",
        f"- **collapse_point:** {speed_map['collapse_point']}",
        f"- **source:** {speed_map['source']}",
    ]
    return '\n'.join(lines), speed_map


# ── Distance Aptitude ──────────────────────────────────────────────────────

# 顯示用距離帶（B4）：(上限m, 標籤)。標籤寫明真正區間，唔再將 1101–1300m 全叫「1200m」。
# 分帶邊界同舊版一樣（≤1100／≤1300／≤1500／≤1700／≤1900／其他），唔郁。
_DIST_BANDS = [
    (1100, '≤1100m'),
    (1300, '1101–1300m'),
    (1500, '1301–1500m'),
    (1700, '1501–1700m'),
    (1900, '1701–1900m'),
    (10 ** 9, '≥1901m'),
]
_DIST_BAND_ORDER = [label for _, label in _DIST_BANDS]


def _distance_band(d: int) -> str:
    for upper, label in _DIST_BANDS:
        if d <= upper:
            return label
    return _DIST_BANDS[-1][1]


def compute_distance_aptitude(entries: list[dict], today_dist_m: int = 0) -> dict:
    """Compute distance aptitude from non-trial race history.

    只計 `entries`（Facts 顯示嘅近 N 仗正式賽）。`dist_bands[band]` = [勝, 2-3名, 4名或以後]。
    """
    dist_bands = {}  # {band: [win, place(2-3), unplaced(4th+)]}

    real_races = [e for e in entries if not e['is_trial']]

    for r in real_races:
        d = r.get('dist_m', 0)
        if d <= 0:
            continue

        band = _distance_band(d)

        if band not in dist_bands:
            dist_bands[band] = [0, 0, 0]

        finish = r.get('finish_pos')
        if finish is None:
            continue
        if finish == 1:
            dist_bands[band][0] += 1
        elif 2 <= finish <= 3:
            dist_bands[band][1] += 1
        elif finish > 0:
            dist_bands[band][2] += 1

    # Find best distance band
    best_band = ''
    best_rate = -1
    for band, (w, p, l) in dist_bands.items():
        total = w + p + l
        if total == 0:
            continue
        rate = (w * 3 + p * 1.5) / total
        if rate > best_rate:
            best_rate = rate
            best_band = band

    # Today's distance band
    today_band = _distance_band(today_dist_m)

    # Compute win sequence and tolerance
    win_list = []
    close_wins = []
    close_places = []
    
    # Iterate in reverse because entries are newest first, we want oldest first (chronological)
    for r in reversed([e for e in entries if not e['is_trial']]):
        d = r.get('dist_m', 0)
        f = r.get('finish_pos')
        if d <= 0 or not f:
            continue
            
        if f == 1:
            win_list.append(f"{d}m")
            if today_dist_m > 0 and abs(d - today_dist_m) <= 100:
                close_wins.append(d)
        elif 2 <= f <= 3:
            if today_dist_m > 0 and abs(d - today_dist_m) <= 100:
                close_places.append(d)
                
    # Remove duplicates from tolerance matches but keep order
    close_wins = list(dict.fromkeys(close_wins))
    close_places = list(dict.fromkeys(close_places))

    # Format
    n_real = len(real_races)
    dist_lines = []
    for band in _DIST_BAND_ORDER:
        if band not in dist_bands:
            continue
        w, p, l = dist_bands[band]
        total = w + p + l
        marker = ''
        if band == best_band:
            marker = ' ⭐最佳'
        if band == today_band:
            place_count = w + p
            rate = place_count / total * 100 if total > 0 else 0
            emoji = '✅' if rate >= 50 else ('⚠️' if rate >= 25 else '❌')
            marker += f' ← 今仗 {emoji}'
        dist_lines.append(f'{band}: {total}場 (勝{w}-2/3名{p}-未上名{l}){marker}')

    today_rec = dist_bands.get(today_band, [0, 0, 0])

    return {
        'best_band': best_band,
        'dist_bands': dist_bands,
        'dist_lines': dist_lines,
        'today_band': today_band,
        'today_record': today_rec,
        'win_seq': win_list,
        'close_wins': close_wins,
        'close_places': close_places,
        'n_real': n_real,
    }


# ── Output Generation ─────────────────────────────────────────────────────

def translate_notes(text):
    if not text or text == '-': return '-'
    dict_map = {
        r'(?i)\bled\b': '領放',
        r'(?i)\btackled\b': '受纏鬥',
        r'(?i)dropped away': '大幅轉弱',
        r'(?i)needs (much )?easier': '班次不合',
        r'(?i)one[- ]paced( effort)?': '均速',
        r'(?i)\bunlucky\b': '欠運',
        r'(?i)honest effort': '已盡所能',
        r'(?i)held up': '受困',
        r'(?i)clear (\d+m)?': r'\1望空',
        r'(?i)flashed home': '變速強勁',
        r'(?i)missed out': '無功而回',
        r'(?i)shaken[- ]up': '受推策',
        r'(?i)drifting wider': '向外斜跑',
        r'(?i)drifted wider': '向外斜跑',
        r'(?i)\bDGO\b': '毫無威脅',
        r'(?i)no threat': '毫無威脅',
        r'(?i)never likely': '殊無勝機',
        r'(?i)faded': '轉弱',
        r'(?i)weakened': '力弱',
        r'(?i)ran on( well)?': '後上跟前',
        r'(?i)stormed home': '後上強勁',
        r'(?i)slow away': '慢閘',
        r'(?i)\bs/a\b': '慢閘',
        r'(?i)jumped poorly': '出閘笨拙',
        r'(?i)j awk\b': '出閘笨拙',
        r'(?i)good effort': '表現良好',
        r'(?i)every chance': '全程順境',
        r'(?i)chased hard': '力拼',
        r'(?i)app t': '入直路',
        r'(?i)into strt': '入直路',
        r'(?i)tt': '轉彎',
        r'(?i)on pace': '跟前',
        r'(?i)U/p': '受推策',
        r'(?i)Urged along': '受推策',
        r'(?i)Scrubbed along': '受鞭策',
        r'(?i)Revved-up': '受推策',
        r'(?i)\bWTMF\b': '中後列',
        r'(?i)\bMF\b': '中游',
        r'(?i)Left behind': '被拋離',
        r'(?i)grinding': '均速力拚',
        r'(?i)\bstrt\b': '直路',
        r'(?i)straightening': '入直路',
        r'(?i)keen\b': '搶口',
        r'(?i)Forged line': '力拼到底',
        r'(?i)bob for \d+': '影相拼入',
        r'(?i)On improve': '發力上前',
        r'(?i)Wide run no help': '沿途外疊影響發揮',
        r'(?i)Pace slackened midrace': '中段步速收慢',
        r'(?i)Fanned wider': '被迫出大外疊',
        r'(?i)Stuck on( w)?': '保持走勢',
        r'(?i)Strode up': '展步上前',
        r'(?i)Forced wider losing ground': '被迫大外疊兼失地',
        r'(?i)Only battled': '僅能均速跟隨',
        r'(?i)Battled away': '均速力拚',
        r'(?i)About as good as can go': '已發揮最佳水準',
        r'(?i)Back t\'out': '全程居後',
        r'(?i)\bPoor\b': '表現欠佳',
        r'(?i)Worked to S/L rail': '發力上前單欄領放',
        r'(?i)Challenged': '受挑戰',
        r'(?i)Tried hard but no match': '已盡所能但未及對手',
        r'(?i)Wd to line': '直路力弱',
        r'(?i)Out of depth': '班次不合',
        r'(?i)Not up to this': '班次不合',
        r'(?i)K-up': '嚴重轉弱',
        r'(?i)Knocked up': '嚴重轉弱',
        r'(?i)\bMSG\b': '稍為追近',
        r'(?i)Made some ground': '稍為追近',
        r'(?i)Kept coming gamely': '奮力力拼',
        r'(?i)Found faster going in straight': '於直路移出較佳場地衝刺',
        r'(?i)Well out': '出閘伶俐',
        r'(?i)eased right back near tail': '留居包尾',
        r'(?i)\bDRO\b': '毫無威脅(DRO)',
        r'(?i)Failed to fire off quiet ride': '採取被動跑法下毫無表現',
        r'(?i)Passed a few runners late': '尾段趕過數匹疲馬',
        r'(?i)Lacked dash': '欠缺末段衝刺力',
        r'(?i)Plain performance': '表現平庸',
        r'(?i)Crept closer': '逐步迫近',
        r'(?i)Peaked and': '走勢見弱',
        r'(?i)Hit by kickback': '食泥沙影響發揮',
        r'(?i)Let unfold last': '順其自然留居包尾',
        r'(?i)\bROS\b': '後上強勁',
        r'(?i)Best closing splits': '締造全場最佳末段',
        r'(?i)\bSG\b': '移入內欄慳位',
        r'(?i)Fought evenly along inside': '沿內欄均速力拼',
        r'(?i)Lacked necessary acceleration': '欠缺凌厲變速力',
        r'(?i)Poked thru O/L': '穿插上前至領放馬外側',
        r'(?i)Edged ahead': '稍為帶出',
        r'(?i)Levelled-up': '平頭',
        r'(?i)Strong showing': '表現出色',
        r'(?i)taking closer order': '移近馬群',
        r'(?i)Vetted clear': '獸醫檢查無事'
    }
    res = text
    for eng, chi in dict_map.items():
        res = re.sub(eng, chi, res)
    return res.strip()

def _format_notes(video, note, stewards):
    note_parts = []
    if video and video != 'None':
        note_parts.append(video[:80])
    if note and note != 'None':
        note_parts.append(note[:60])
    raw = '; '.join(note_parts) if note_parts else '-'
    return raw


def _history_kind_label(entry: dict) -> str:
    """Label one historical row without confusing horse HC with race class.

    Racenet's ``HC`` value is the runner's handicap rating for that run.  It is
    not a BM race grade, and a missing HC does not imply a maiden/set-weights
    race.  Keep the existing table column position for downstream parsers while
    making the evidence semantics explicit.
    """
    if entry.get("is_trial"):
        return "試閘"
    hc = entry.get("hc")
    return f"HC{hc}" if hc is not None else "正式"

def generate_full_block(horse: dict, today_dist_m: int = 0,
                        max_display: int = 5) -> str:
    """Generate the complete fact anchor + dossier block for one horse.

    Args:
        max_display: Maximum number of race entries to show in the
                     Markdown table (default 5). All entries are still
                     used for PI/run-style/engine computations.
    """
    lines = []
    entries = horse.get('dossier_entries', [])

    # ═══════════════════════════════════════════════════
    # 📌 Racecard 事實錨點
    # ═══════════════════════════════════════════════════
    jockey_str = horse.get('jockey', 'Unknown')
    trainer_str = horse.get('trainer', 'Unknown')
    weight_str = f"{horse.get('weight', 0)}kg" if horse.get('weight', 0) > 0 else '未知'
    lines.append(f"### 馬匹 #{horse['num']} {horse['name']} (檔位 {horse['barrier']}) | 騎師: {jockey_str} | 練馬師: {trainer_str} | 負重: {weight_str}")
    lines.append(f"- **📌 事實錨點 (由 Python 預填，嚴禁修改):**")
    if horse.get('sportsbet_last6'):
        lines.append(f"  - Sportsbet last6 字串: `{horse['last10_raw']}`（最多六個字元，含休賽符號 x）")
    else:
        lines.append(f"  - 近績字串: `{horse['last10_raw']}`")

    if horse['last_finish'] is not None:
        trial_tag = ' ⚠️[試閘]' if horse['last_is_trial'] else ''
        lines.append(
            f"  - 上仗結果(Racecard): {horse['last_finish']}/{horse['last_field']}"
            f" @ {horse['last_venue']} {horse['last_dist']}{trial_tag}"
        )
    else:
        career_match = re.match(r'\s*(\d+)', str(horse.get('career') or ''))
        has_official_form = any(not entry.get('is_trial') for entry in entries) or bool(career_match and int(career_match.group(1)) > 0)
        if has_official_form:
            lines.append("  - 上仗結果: Racecard 未提供（已有正式賽績，唔當初出）")
        else:
            lines.append("  - 上仗結果: N/A (初出馬)")

    lines.append(f"  - 生涯: {horse['career']}")
    # Career tag classification (V2.2): only zero-start horses are debut.
    career_starts = 0
    career_raw = horse.get('career', 'N/A')
    if career_raw and career_raw != 'N/A':
        _cm = re.match(r'\s*(\d+)\s*(?::|$)', career_raw)
        if _cm:
            career_starts = int(_cm.group(1))
    if career_starts == 0:
        _ctag = 'DEBUT'
    elif career_starts <= 5:
        _ctag = 'EARLY_CAREER'
    else:
        _ctag = 'ESTABLISHED'
    lines.append(f"  - 生涯標記: `{_ctag}` (生涯 {career_starts} 場)")
    lines.append(f"  - 同場: {horse['track_stats']} | 同程: {horse['dist_stats']} | 同場同程: {horse['trkdist_stats']}")
    lines.append(f"  - 好地: {horse['good_stats']} | 軟地: {horse['soft_stats']} | 重地: {horse['heavy_stats']}")
    lines.append(f"  - 初出: {horse['first_up']} | 二出: {horse['second_up']}")

    if horse['decoded']:
        # 入分 parser（data_prep／scoring）只認純數字，所以序列必須保持純數字；
        # 「10」其實係「第10名或之後」，喺括號說明（backtick 之外）講清楚。
        pos_str = '-'.join(str(p) for p in horse['decoded'])
        lines.append(f"  - 近績序列解讀: `{pos_str}` (最新→最舊, 已跳過試閘, 序列內嘅 10 = 第10名或之後, 非確實第10)")

    # Cross-verify
    if horse['decoded'] and horse['last_finish'] is not None:
        if horse['last_is_trial']:
            lines.append(
                f"  - ℹ️ Racecard Last: 指向試閘 — 最近正式比賽名次 = {horse['decoded'][0]}"
                f" (從近績字串解碼)"
            )
        elif horse['decoded'][0] != horse['last_finish']:
            lines.append(
                f"  - ⚠️ 警告: 近績字串首位 ({horse['decoded'][0]})"
                f" ≠ Racecard Last ({horse['last_finish']})"
            )

    # ═══════════════════════════════════════════════════
    # 📋 完整賽績檔案 — Markdown Table (max_display rows)
    # ═══════════════════════════════════════════════════
    real_count = sum(1 for e in entries if not e['is_trial'])
    trial_count = sum(1 for e in entries if e['is_trial'])
    display_entries = entries
    llm_omitted = max(0, len(entries) - 5)

    lines.append(f"")
    lines.append(
        f"- **📋 完整賽績檔案 (全數列出 {len(display_entries)} 場"
        f"；共 {real_count} 正式 + {trial_count} 試閘，嚴禁修改數值):**"
    )
    # Table header
    # 獎金（2026-07-31）同 Sportsbet 原始班次（2026-08-25）依次追加做**最後兩欄**：
    # 引擎同 renderer 全部用位置索引讀 cols[1..17]，追加 cols[18..19] 唔會令任何
    # 舊欄位位移，舊 Facts 檔亦照樣 parse。
    # 用途：`_form_score` 個 class_mult 一直係全場統一常數（entry["class"] 呢個 key
    # 由來冇存在過），即係近績分完全冇班次調整。賽績表個「班次」欄 85% 係 fallback
    # "Maiden/SW"，但獎金喺 Formguide 每行都有，85,010 個 run 100% 密度。
    lines.append("| # | 類型／歷史HC | 日期 | 場地 | 路程 | 場地狀況 | 檔位 | 名次 | 獎金升降（代理） | 跑位軌跡 | PI | 段速 | 早段步速 | L600/RT | 走位跑法 | 走位消耗 | 備註 | 寬恕認定 | 獎金 | Sportsbet原始班次 |")
    lines.append("|---|------|------|------|------|---------|------|------|------|---------|-----|------|---------|---------|---------|---------|------|----------|------|------------------|")

    for idx, entry in enumerate(display_entries):
        tag = _history_kind_label(entry)

        cond = entry['condition'] if entry['condition'] != 'None' else '-'
        
        finish_str = ('非標準賽果' if entry.get('result_status') else
                      str(entry['finish_pos']) if entry['finish_pos'] is not None else '-')
        # 馬群大細嵌入「名次」格（2026-07-31）：寫成 `4/6` 而唔係加一個新欄位，
        # 因為 `_record_entries` / renderer 全部用位置索引讀 cols[7..17]，加欄會全部位移。
        # 所有下游 consumer 都用 `parse_float()` 抓頭一個數字（→ 4）或純顯示，
        # 所以 `4/6 (-12.0L)` 對舊 code 完全向後兼容，只係多咗馬群資訊。
        if (not entry['is_trial'] and entry.get('starters')
                and entry['finish_pos'] is not None):
            finish_str += f"/{entry['starters']}"
        if not entry['is_trial'] and entry.get('margin') is not None:
            # Show margin in brackets if > 0, otherwise just position
            if entry['margin'] > 0:
                finish_str += f" (-{entry['margin']}L)"

        class_ch = entry.get('class_change', '-')
        if class_ch in ('N/A', '?'):
            class_ch = '-'

        # Build position trajectory string
        pos_parts = []
        if entry['settled'] is not None:
            pos_parts.append(f"S{entry['settled']}")
        if entry['pos_800'] is not None:
            pos_parts.append(f"8th{entry['pos_800']}")
        if entry['pos_400'] is not None:
            pos_parts.append(f"4th{entry['pos_400']}")
        if entry['finish_pos'] is not None:
            pos_parts.append(f"F{entry['finish_pos']}")
        pos_str = '→'.join(pos_parts) if pos_parts else '-'

        # PI
        pi_str = '-'
        if entry.get('pi') is not None:
            pi = entry['pi']
            pi_str = f"{'+' if pi > 0 else ''}{pi}"

        sect_q = entry.get('sectional_quality', '-')
        if sect_q == 'N/A':
            sect_q = '-'

        # Run profile
        run_profile = entry.get('run_profile', {})
        run_style = run_profile.get('run_style', '-')
        if run_style == '未知':
            run_style = '-'
        width_str = ''
        if run_profile.get('width', 0) > 0:
            nc = '(無遮擋)' if run_profile.get('no_cover') else ''
            width_str = f" {run_profile['width']}疊{nc}"
        run_style_text = f"{run_style}{width_str}"
        consumption = run_profile.get('consumption', '-')
        if consumption == '未知':
            consumption = '-'

        notes = _format_notes(entry.get('video'), entry.get('note'), entry.get('stewards'))
        # Escape pipes in notes
        notes = notes.replace('|', '/')

        # 「寬恕認定」欄由 `[需判定]` 改做 `[-]`（2026-09-08，EXP-20260908-01）。
        #
        # `[需判定]` 係 LLM 年代嘅 placeholder（見 `generate_skeleton.py` 嘅
        # `[FILL: 基準/寬恕/不可饒恕/-]`）。AU 轉全 Python 之後**冇人接手判定**，
        # 所以佢喺 73,452 行入面 **100% 都係 `[需判定]`** —— 一個「待判定」講咗
        # 一年都冇人判。後果：`_confidence_score` 嗰個「條件式」`-1`
        # **每匹馬都中**，變咗常數。
        #
        # 試過真係判：由 `跑位軌跡`（80% 正式賽有完整 S→8th→4th→F）推三個規則，
        # 再驗證「被寬恕嘅馬下仗係咪跑贏佢上仗名次所暗示嘅水平」。
        # 7,658 個上仗大敗（名次 ≥4）嘅樣本，今仗入位率按馬匹數校正：
        #     （無寬恕）n=7,233  +0.4pp ±1.1
        #     尾段執位   n=  176  −2.3pp ±6.4
        #     全程守後   n=  126  **−11.1pp ±6.9**
        #     搶前消耗   n=  122  −6.8pp ±7.3
        # **三個都係負，方向同「寬恕」相反。** 走位形態量緊嘅係能力唔係運氣，
        # 而能力 `form_score` 已經捉咗。
        #
        # 真正嘅寬恕證據（受阻、被夾、大外無遮擋、慢步速）住喺 stewards／notes，
        # 而嗰三個欄實測 **21,127 行 0.0% 有內容**。即係**唔係我哋唔判，係冇嘢可判**。
        #
        # ⚠️ 一定要寫 `[-]` 唔可以寫 `-`：`_forgiveness_count()` 嘅排除集係
        # `{"[-]", "[需判定]"}`，寫 `-` 會令**每一場**都算成「有寬恕」，
        # 反手㨂着 `sectional_score` 嗰個 7.46 分 bonus。
        venue_short = f"{entry['venue']} R{entry['race_no']}"

        # PuntingForm advanced metrics
        pf_erp = entry.get('pf_erp') or '-'
        pf_l600 = entry.get('pf_last600')
        pf_rt = entry.get('pf_rt_rating')
        if pf_l600 is not None and pf_rt is not None:
            l600_sign = '+' if pf_l600 > 0 else ''
            pf_l600_rt_str = f"{l600_sign}{pf_l600}/RT{pf_rt}"
        elif pf_l600 is not None:
            l600_sign = '+' if pf_l600 > 0 else ''
            pf_l600_rt_str = f"{l600_sign}{pf_l600}"
        else:
            pf_l600_rt_str = '-'

        # 獎金：`prize` 由 crawler 嘅 `$40,000` 抽出，做班次代理（見表頭註釋）
        prize_str = str(entry.get('prize') or '').strip() or '-'
        source_race_class = (
            str(entry.get('source_race_class') or '').strip().replace('|', '/') or '-'
        )

        lines.append(
            f"| {idx+1} | {tag} | {entry['date']} | {venue_short} | "
            f"{entry['distance']} | {cond} | {entry.get('barrier') or '-'} | {finish_str} | {class_ch} | "
            f"{pos_str} | {pi_str} | {sect_q} | {pf_erp} | {pf_l600_rt_str} | {run_style_text} | {consumption} | {notes} | [-] | {prize_str} | {source_race_class} |"
        )

    # Output is already complete, no omitted string needed here



    # ═══════════════════════════════════════════════════
    # 📊 段速趨勢 (PI Trends)
    # ═══════════════════════════════════════════════════
    trends = compute_pi_trends(entries)

    if trends['pi_values']:
        lines.append(f"")
        coverage = f"最近有 PI 嘅 {len(trends['pi_values'])} 仗（{trends['pi_coverage']}）"
        if trends['l400_pi_values']:
            coverage += f"；最近有 L400 PI 嘅 {len(trends['l400_pi_values'])} 仗（{trends['l400_pi_coverage']}）"
        lines.append(f"- **📊 段速趨勢 ({coverage}):**")
        pi_str = ' → '.join(f"{'+' if v > 0 else ''}{v}" for v in trends['pi_values'])
        lines.append(f"  - PI (定位→終點): {pi_str} → 趨勢: {trends['pi_trend']}")
        if trends['l400_pi_values']:
            l400_str = ' → '.join(f"{'+' if v > 0 else ''}{v}" for v in trends['l400_pi_values'])
            lines.append(f"  - L400 PI (400m→終點): {l400_str} → 趨勢: {trends['l400_pi_trend']}")

    # ═══════════════════════════════════════════════════
    # ⚡ 走位消耗摘要
    # ═══════════════════════════════════════════════════
    cumulative_consumption = compute_cumulative_consumption(entries)
    if cumulative_consumption['recent_consumptions']:
        lines.append(f"")
        lines.append(f"- **⚡ 走位消耗摘要:**")
        cons_str = ' → '.join(cumulative_consumption['recent_consumptions'])
        lines.append(f"  - 近 {len(cumulative_consumption['recent_consumptions'])} 仗消耗: {cons_str}")
        lines.append(f"  - 加權累積消耗: {cumulative_consumption['weighted_score']}/5.0 → 等級: {cumulative_consumption['cumulative_level']}")

    # ═══════════════════════════════════════════════════
    # 🔗 賽績線分析 (API Form Profile)
    # ═══════════════════════════════════════════════════
    form_lines = compute_form_lines_via_api(entries)
    if form_lines['table_lines']:
        lines.append(f"")
        lines.append(f"- **🔗 賽績線 (近 5 場正式賽事，Top-3 對手追蹤):**")
        lines.append(f"  - **綜合評估:** {form_lines['rating']} (對手強度分／有效對手數: {form_lines['stats']})")
        lines.append(f"")
        lines.append("  - 強度分按超強 2、強 1、中 0.5 加權；分母為有有效後續資料嘅對手數。")
        lines.append(f"| # | 日期 | 賽事 | 我嘅名次 | 對手 | 後續比賽Class | 對手後續成績 | 強度評估 |")
        lines.append(f"|---|------|------|----------|------|---------------|--------------|----------|")
        for tl in form_lines['table_lines']:
            lines.append(tl)
        # Retain dated source evidence for future ML/proximity experiments.
        # The visible summary alone cannot establish point-in-time safety.
        lines.append('<!-- AU_FORMLINE_EVIDENCE:' +
                     json.dumps(form_lines['evidence'], ensure_ascii=False, separators=(',', ':')) + ' -->')

    # ═══════════════════════════════════════════════════
    # 🔧 引擎與距離
    # ═══════════════════════════════════════════════════
    engine = classify_engine_type(entries)
    run_style = weighted_au_running_style(entries)
    dist_apt = compute_distance_aptitude(entries, today_dist_m)

    lines.append(f"")
    lines.append(f"- **🔧 引擎與距離:**")
    lines.append(
        f"  - 引擎: Type {engine['type']} ({engine['type_cn']}) | "
        f"信心: {engine['confidence']} | "
        f"依據: {'; '.join(engine['evidence']) if engine['evidence'] else '數據不足'}"
    )
    lines.append(
        f"  - 跑法: {run_style['style_3way']} / {run_style['style_cn']} | "
        f"信心: {run_style['confidence']} | "
        f"依據: {'; '.join(run_style['evidence']) if run_style['evidence'] else '數據不足'}"
    )
    if dist_apt['dist_lines']:
        lines.append(f"  - 距離分佈: {' | '.join(dist_apt['dist_lines'])}")
        lines.append(
            f"  - 距離分佈註: 只計近 {dist_apt['n_real']} 仗正式賽（試閘不計），唔係全生涯；"
            f"括號 = 勝-2/3名-未上名(4名或以後)；全生涯同程見上面「同程」統計行"
        )
        
    win_seq_str = " → ".join(dist_apt['win_seq']) if dist_apt['win_seq'] else (f"近 {dist_apt['n_real']} 仗正式賽未有頭馬紀錄（全生涯見「同程」統計行）"
                                                        if dist_apt['n_real'] else "冇正式賽紀錄（初出／只有試閘）")
    lines.append(f"  - 頭馬距離序列: {win_seq_str}")
    
    today_rec = dist_apt['today_record']
    today_total = sum(today_rec)
    if today_dist_m > 0:
        if today_total > 0:
            lines.append(f"  - 今仗 {today_dist_m}m ({dist_apt['today_band']}): {today_total}場 ({today_rec[0]}-{today_rec[1]}-{today_rec[2]}) [勝-2/3名-未上名]")
        elif dist_apt['close_wins']:
            cw_str = ", ".join([f"{d}m" for d in dist_apt['close_wins']])
            lines.append(f"  - 今仗 {today_dist_m}m: 近績未見同距離段出賽，但有相近贏馬經驗 ({cw_str}) ✅")
        elif dist_apt['close_places']:
            cp_str = ", ".join([f"{d}m" for d in dist_apt['close_places']])
            lines.append(f"  - 今仗 {today_dist_m}m: 近績未見同距離段出賽，但有相近上名經驗 ({cp_str})")
        else:
            lines.append(f"  - 今仗 {today_dist_m}m: 近績未見同距離段出賽，亦無相近近績 (±100m) ⚠️")

    return '\n'.join(lines)


# ── Main ──────────────────────────────────────────────────────────────────

def main():
    import argparse as _ap
    parser = _ap.ArgumentParser(
        description='inject_fact_anchors.py V2 — 完整賽績檔案自動生成器'
    )
    parser.add_argument('racecard', help='Racecard.md 路徑')
    parser.add_argument('formguide', nargs='?', default=None,
                        help='Formguide.md 路徑（可選）')
    parser.add_argument('--distance', type=int, default=0,
                        help='今仗距離（米），若未指定則自動偵測')
    parser.add_argument('--output', '-o', default=None,
                        help='輸出 .md 文件路徑（默認 = 與 Racecard 同目錄）')
    parser.add_argument('--max-display', type=int, default=5,
                        help='每匹馬顯示嘅最近賽績場次數（默認 5）')
    parser.add_argument('--venue', type=str, default='',
                        help='賽場名稱 (e.g. Randwick, Caulfield) — 自動載入賽場檔案')
    parser.add_argument('--going', default='', help='與引擎相同時點的官方地況')
    args = parser.parse_args()

    racecard_path = args.racecard
    formguide_path = args.formguide
    today_dist_m = args.distance
    max_display = args.max_display

    global _AS_OF
    _AS_OF = _derive_as_of(racecard_path)
    if not _AS_OF:
        print("  [FormLines] ⚠️ 抽唔到場次日期，對手後續走勢冇時點上限",
              file=sys.stderr)

    if not Path(racecard_path).exists():
        print(f"❌ 找不到文件: {racecard_path}")
        sys.exit(1)

    # Try to extract distance from racecard HEADER only (not horse content)
    if today_dist_m == 0:
        rc_text = Path(racecard_path).read_text(encoding='utf-8')
        # Only match distance in the RACE header line (e.g. "RACE 1 — 900m | Maiden SW") or HKJC format ("路程: 1200米")
        header_dist = re.search(r'^RACE\s+\d+\s*[—–-]\s*(\d{3,5})m', rc_text, re.MULTILINE)
        hkjc_dist = re.search(r'^路程:\s*(\d{3,5})米', rc_text, re.MULTILINE)
        if header_dist:
            today_dist_m = int(header_dist.group(1))
        elif hkjc_dist:
            today_dist_m = int(hkjc_dist.group(1))
        else:
            print(f"\n❌ [FATAL] 無法從 Racecard header 提取今仗距離！")
            print(f"   Racecard: {racecard_path}")
            print(f"   Header 前 3 行:")
            for line in rc_text.splitlines()[:3]:
                print(f"     {line}")
            print(f"\n💡 可能原因: extractor.py 提取距離失敗，Racecard header 無 '— XXXm' 格式")
            print(f"   請用 --distance XXX 手動指定，或修復 extractor.py")
            sys.exit(1)

    horses = parse_racecard(racecard_path)
    if not horses:
        print("❌ Racecard 中找不到馬匹")
        sys.exit(1)

    # If Formguide provided, enrich with full dossier
    fg_enriched = 0
    if formguide_path:
        if not Path(formguide_path).exists():
            print(f"⚠️ Formguide 找不到: {formguide_path} — 使用 Racecard-only 模式")
        else:
            fg_text = Path(formguide_path).read_text(encoding='utf-8')
            for horse in horses:
                # Must run BEFORE parse_formguide_for_horse: that call consumes
                # `horse['decoded']` to recover the finishing position of any run
                # the placegetter line cannot name (i.e. every 4th-or-worse run).
                _enrich_last10_from_formguide(fg_text, horse)
                entries = parse_formguide_for_horse(
                    fg_text, horse['num'], horse['name'],
                    horse['decoded']
                )
                if entries:
                    horse['dossier_entries'] = entries
                    fg_enriched += 1
                _enrich_stats_from_formguide(fg_text, horse)
                _enrich_speed_pos_from_formguide(fg_text, horse)

    # Generate output
    mode = f"Racecard+Formguide ({fg_enriched} 匹已豐富)" if formguide_path else "僅 Racecard"
    dist_str = f" | 今仗距離: {today_dist_m}m" if today_dist_m > 0 else ''
    header = f"# 📌 V2 完整賽績檔案 — {len(horses)} 匹馬 [{mode}]{dist_str}\n"

    body_lines = [header]
    
    # Track profile injection (Phase 4A)
    if args.venue:
        tp = load_track_profile(args.venue, today_dist_m)
        tp_summary = format_track_profile_summary(tp)
        if tp_summary:
            body_lines.append(tp_summary)
            body_lines.append('')

    speed_map_block, speed_map = build_au_speed_map_block(horses, today_dist_m, args.venue, display_going=args.going)
    body_lines.append(speed_map_block)
    body_lines.append('')
    print(f"   🗺️ 自動步速圖: {speed_map['expected_pace']} ({speed_map['source']})", file=sys.stderr)
    
    body_lines.append('=' * 70)
    body_lines.append('')
    for horse in horses:
        body_lines.append(generate_full_block(horse, today_dist_m, max_display))
        body_lines.append('')
    body_lines.append('=' * 70)

    trial_count = sum(1 for h in horses if h.get('last_is_trial'))
    if trial_count:
        body_lines.append(f"\n⚠️ {trial_count} 匹馬嘅 Racecard Last: 指向試閘。")
        body_lines.append("   LLM 必須使用近績序列解讀 (來自近績字串) 取得真實上仗名次。")

    body_lines.append(f"\n✅ {len(horses)} 匹馬嘅完整賽績檔案已生成。")

    full_output = '\n'.join(body_lines)

    # Determine output path
    if args.output:
        output_path = Path(args.output)
    else:
        # Default: same directory as racecard, replace "Racecard" with "Facts"
        rc_dir = Path(racecard_path).parent
        rc_name = Path(racecard_path).stem
        out_name = rc_name.replace('Racecard', 'Facts')
        if out_name == rc_name:  # Fallback if no "Racecard" in name
            out_name = rc_name + ' Facts'
        output_path = rc_dir / f"{out_name}.md"

    # Write to file
    output_path.write_text(full_output, encoding='utf-8')
    print(f"📌 V2 完整賽績檔案 — {len(horses)} 匹馬 [{mode}]{dist_str}")
    print(f"✅ 已寫入 → {output_path}")
    if trial_count:
        print(f"⚠️ {trial_count} 匹馬嘅 Racecard Last: 指向試閘。")


if __name__ == '__main__':
    main()
