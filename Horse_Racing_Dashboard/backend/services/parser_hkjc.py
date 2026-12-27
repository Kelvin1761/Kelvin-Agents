"""
HKJC Deep Parser — Parses full horse analysis from Analysis.txt files.
Supports both Kelvin format (with CSV block) and Heison format (without CSV block).
"""
import re
import csv
import io
import json
import logging
import math
from pathlib import Path
from typing import Optional

from models.race import (
    HorseAnalysis, RaceAnalysis, TopPick, MonteCarloPick, RatingDimension, RatingMatrix, DimensionDetail
)
from services.parser_au import _parse_monte_carlo_table
from services.hkjc_summary_text import enrich_summary
from services.hkjc_rating_manage import load_rating_manage

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────
# Horse block splitting
# ──────────────────────────────────────────────

# Kelvin format: **[1] 機械之星** or horsename with bracket number
# Heison format: **1 機械之星** or just number + name bold
HORSE_HEADER_RE = re.compile(
    r'^\*{0,2}(?:\[?(\d{1,2})\]?\s+(.+?))\*{0,2}\s*\|',
    re.MULTILINE
)

# Alternative: capture "### 【No.X】HorseName" (AU format but also seen in some HKJC)
HORSE_HEADER_ALT_RE = re.compile(
    r'^###\s*【No\.(\d+)】\s*(.+?)(?:（|[\(])', re.MULTILINE
)

# Happy Valley Kelvin format: **【No.1】 鄉村樂韻** | 騎師:... (no ### prefix)
HORSE_HEADER_HKJC_NO_RE = re.compile(
    r'^\*{0,2}【No\.(\d+)】\s*(.+?)\*{0,2}\s*\|',
    re.MULTILINE
)

# Heison simple: **1 光年魅力** |
HORSE_HEADER_HEISON_RE = re.compile(
    r'^\*\*(\d{1,2})\s+(.+?)\*\*\s*\|', re.MULTILINE
)

# Heison markdown heading: ### 1 部族高手 | 周俊樂(-2) | ...
HORSE_HEADER_HEISON_MD_RE = re.compile(
    r'^###\s+(\d{1,2})\s+(.+?)\s*\|', re.MULTILINE
)

# Kelvin bracketed: **[1] 機械之星**
HORSE_HEADER_KELVIN_RE = re.compile(
    r'^\*\*\[(\d{1,2})\]\s+(.+?)\*\*', re.MULTILINE
)


def _split_into_horse_blocks(text: str) -> list[tuple[int, str, str]]:
    """Split analysis text into individual horse blocks.
    Returns list of (horse_number, horse_name, block_text)."""

    # Normalize fused separators: "---**3 Name**" → newline + "**3 Name**"
    # Some Heison files omit the newline between --- and the next horse header
    text = re.sub(r'---(\*\*\d{1,2}\s+)', r'---\n\1', text)

    # Try different header patterns — priority order matters
    patterns = [
        HORSE_HEADER_HEISON_MD_RE,
        HORSE_HEADER_HKJC_NO_RE,   # HV format: **【No.X】 Name** |
        HORSE_HEADER_HEISON_RE,
        HORSE_HEADER_KELVIN_RE,
        HORSE_HEADER_ALT_RE,
        HORSE_HEADER_RE,
    ]

    matches = []
    for pattern in patterns:
        matches = list(pattern.finditer(text))
        if len(matches) >= 2:  # Need at least 2 horses to validate pattern
            break

    if not matches:
        return []

    blocks = []
    for i, match in enumerate(matches):
        horse_num = int(match.group(1))
        horse_name = match.group(2).strip().rstrip('*').strip()

        start = match.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)

        # Stop at Part 3 (Verdict) if it appears
        verdict_markers = ['#### [第三部分]', '## [第三部分]', '🏆 Top 4', '🏆 Top 3']
        block_text = text[start:end]
        for marker in verdict_markers:
            idx = block_text.find(marker)
            if idx > 0:
                block_text = block_text[:idx]
                break

        blocks.append((horse_num, horse_name, block_text.strip()))

    return blocks


# ──────────────────────────────────────────────
# Section extraction
# ──────────────────────────────────────────────

# Engine type mapping for HKJC label extraction
ENGINE_LABELS = {
    'A': '前領均速型',
    'B': '末段爆發型',
    'C': '持續衝刺型',
    'A/B': '混合型',
    'B/C': '混合型',
    'A/C': '混合型',
}

AUTO_SCORELINE_RE = re.compile(
    r"綜合戰力分\s*`?([0-9]+(?:\.[0-9]+)?)`?.*?信心分\s*`?([0-9]+(?:\.[0-9]+)?)`?.*?風險分\s*`?([0-9]+(?:\.[0-9]+)?)`?",
    re.S,
)


def _extract_engine_type_hkjc(text: str) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """Extract engine type from HKJC horse analysis block.

    Supports:
    1. New format (future): 引擎距離：Type A (前領均速型) | ...
    2. Current format: 路程場地適性 section mentioning 引擎/前領/後追 patterns

    Returns: (engine_type, engine_type_label, engine_distance_summary)
    """
    # Try new explicit format first (for future analyses)
    m = re.search(
        r'引擎距離[：:]\s*\*{0,2}\s*(Type\s*([A-C](?:/[A-C])?)\s*(?:\(([^)]+)\))?[！!]?)\*{0,2}[。.]?\s*(.+?)(?:\n|$)',
        text
    )
    if m:
        type_code = m.group(2).strip()
        desc = m.group(3)
        full_line = m.group(0).strip()

        label = None
        if desc:
            cn_m = re.search(r'([\u4e00-\u9fff/]+型)', desc)
            if cn_m:
                label = cn_m.group(1)
            else:
                label = desc.strip()
        if not label:
            label = ENGINE_LABELS.get(type_code, type_code)

        engine_type = f'Type {type_code}'
        summary = full_line.replace('- **引擎距離：** ', '').replace('- **引擎距離：**', '').strip()
        return engine_type, label, summary

    # Fallback: infer from existing 馬匹分析 or 馬匹特性 section
    # Look for running style keywords
    style_section = text[:3000]  # Check first part of analysis

    # Pattern: 前領/居前/放頭 = Type A; 後上/後追/後段 = Type B
    front_keywords = ['前領型', '放頭馬', '居前型', '均速型', '前速型']
    back_keywords = ['後上型', '後追型', '爆發型', '後段追近', '末段爆發']

    front_count = sum(1 for kw in front_keywords if kw in style_section)
    back_count = sum(1 for kw in back_keywords if kw in style_section)

    if front_count > 0 and back_count == 0:
        return 'Type A', '前領均速型', None
    elif back_count > 0 and front_count == 0:
        return 'Type B', '末段爆發型', None
    elif front_count > 0 and back_count > 0:
        return 'Type A/B', '混合型', None

    return None, None, None

def _extract_section(text: str, start_markers: list[str],
                     end_markers: Optional[list[str]] = None) -> Optional[str]:
    """Extract a section between start and end markers."""
    start_pos = -1
    for marker in start_markers:
        pos = text.find(marker)
        if pos >= 0:
            start_pos = pos
            break

    if start_pos < 0:
        return None

    # Find end
    if end_markers:
        end_pos = len(text)
        for marker in end_markers:
            pos = text.find(marker, start_pos + len(start_markers[0]))
            if 0 < pos < end_pos:
                end_pos = pos
        return text[start_pos:end_pos].strip()

    return text[start_pos:].strip()


def _extract_between(text: str, start: str, end: str) -> Optional[str]:
    """Extract text between two strings."""
    s = text.find(start)
    if s < 0:
        return None
    s += len(start)
    e = text.find(end, s)
    if e < 0:
        return text[s:].strip()
    return text[s:e].strip()


# ──────────────────────────────────────────────
# Horse analysis parsing
# ──────────────────────────────────────────────

def _strip_label(val: str) -> str:
    """Strip common Chinese prefix labels from header fields.
    e.g. '騎師:奧爾民' -> '奧爾民', '負磅:135' -> '135', '檔位:5' -> '5'
    """
    return re.sub(r'^(?:騎師|練馬師|負磅|檔位|Jockey|Trainer|Weight|Barrier)[：:]\s*', '', val).strip()


def _parse_jockey_trainer_weight_barrier(header_line: str) -> dict:
    """Parse header info like: **1 光年魅力** | 麥文堅 | 游達榮 | 135 | 10
    Or without Trainer: **1 千杯敬典** | 潘明輝 | 135 | 9
    Or Heison MD: ### 1 部族高手 | 周俊樂(-2) | 廖康銘 | 135磅 | 檔5
    Or HV format: **【No.1】 鄉村樂韻** | 騎師:奧爾民 | 練馬師:蔡約翰 | 負磅:135 | 檔位:5"""
    parts = [p.strip() for p in header_line.split('|')]
    result = {}
    if len(parts) < 2:
        return result

    raw_jockey = re.sub(r'\([^)]*\)', '', parts[1]).strip()  # strip (a-2) etc.
    result['jockey'] = _strip_label(raw_jockey)

    idx = 2
    # If the next part is not numeric (e.g. not '135'), it must be the Trainer
    # Handle HV prefix: "練馬師:蔡約翰" → "蔡約翰"
    raw_part = _strip_label(parts[idx]) if idx < len(parts) else ''
    part_stripped = re.sub(r'[磅kg]', '', raw_part).strip()
    if idx < len(parts) and not part_stripped.isdigit() and not part_stripped.replace('.', '', 1).isdigit():
        result['trainer'] = re.sub(r'\([^)]*\)', '', raw_part).strip()  # strip (C Fownes) etc.
        idx += 1

    if idx < len(parts):
        # Strip Chinese prefix + '磅' suffix: "負磅:135" → "135", "135磅" → "135"
        weight_raw = _strip_label(parts[idx])
        weight_val = re.sub(r'[磅kg]', '', weight_raw).strip()
        # Handle "實際129磅" or "實際" prefix
        weight_val = re.sub(r'實際\s*', '', weight_val).strip()
        result['weight'] = weight_val
        idx += 1

    if idx < len(parts):
        try:
            # Strip '檔位:' / '檔' prefix: "檔位:5" → "5", "檔5" → "5"
            barrier_raw = _strip_label(parts[idx])
            barrier_str = re.sub(r'[檔位]', '', barrier_raw).strip()
            result['barrier'] = int(barrier_str)
        except ValueError:
            pass

    return result


_NEW_MATRIX_HEADER_RE = re.compile(
    r'^#####\s+(.+?)[：:]\s*`?([\d.]+)\s*分`?[　\s]+([✅➖❌]+)\s*(\S*)\s*$',
    re.MULTILINE,
)
_NEW_MATRIX_RATIONALE_RE = re.compile(r'\*\*點解[：:]\*\*\s*(.+?)\s*$', re.MULTILINE)


def _parse_new_format_rating_matrix(text: str) -> Optional[RatingMatrix]:
    """Parse the current 🧮 評分矩陣 (7D 數值拆解) report format (shipped 2026-07-01,
    both HK and AU renderers): per-dimension header
    `##### {label}：{score}分 {emoji} {band}` followed by 評分構成/點解/數據.
    Tier tags ([核心]/[半核心]/[輔助]) were removed from this format, so `category`
    holds the band word instead of the old role tag."""
    headers = list(_NEW_MATRIX_HEADER_RE.finditer(text))
    if not headers:
        return None
    dimensions = []
    for i, m in enumerate(headers):
        name, score, symbol, band_word = m.group(1), m.group(2), m.group(3), m.group(4)
        end = headers[i + 1].start() if i + 1 < len(headers) else len(text)
        chunk = text[m.end():end]
        rationale_m = _NEW_MATRIX_RATIONALE_RE.search(chunk)
        rationale = rationale_m.group(1).strip() if rationale_m else f"{name.strip()} {score}分"
        dimensions.append(RatingDimension(
            name=name.strip(),
            category=band_word.strip() or symbol.strip(),
            value=symbol.strip(),
            rationale=rationale,
        ))
    grade_m = re.search(r'⭐\s*最終評級[：:]\s*\*{0,2}\[?`?([A-DS][+\-]?)\]?`?\*{0,2}', text)
    return RatingMatrix(
        dimensions=dimensions,
        base_rating=grade_m.group(1) if grade_m else None,
        adjustment=None,
        override=None,
    )


def _parse_rating_matrix(text: str) -> Optional[RatingMatrix]:
    """Parse the 📊 評級矩陣 section."""
    new_format = _parse_new_format_rating_matrix(text)
    if new_format:
        return new_format
    section = _extract_section(text,
        ['**📊 評級矩陣', '📊 評級矩陣', '#### 📊 評級矩陣'],
        ['**14.2', '**💡', '💡 結論', '💡 評語', '⭐ 最終評級']
    )
    if not section:
        return None

    dimensions = []
    # Match formats:
    # Kelvin:  - 穩定性 [核心]: ❌ | 理據: 0/4三甲全差
    # Heison:  - 穩定性[核心]: ❌ | 近10仗0次入三甲，穩定性極低
    # Both: backticks and brackets around values are optional
    dim_re = re.compile(
        r'-\s*(.+?)\s*\[(\w+)\]:\s*`?\[?([✅➖❌])\]?`?\s*\|\s*(?:理據:\s*)?`?\[?(.*?)\]?`?\s*$',
        re.MULTILINE
    )
    for m in dim_re.finditer(section):
        dimensions.append(RatingDimension(
            name=m.group(1).strip(),
            category=m.group(2).strip(),
            value=m.group(3).strip(),
            rationale=m.group(4).strip()
        ))

    # Extract base rating
    base_re = re.search(r'14\.2\s*基礎評級[：:]\s*\[?([A-DS][+\-]?)\]?', text)
    adj_re = re.search(r'14\.2B\s*微調[：:]\s*\[?(.*?)\]?\s*\|', text)
    ovr_re = re.search(r'14\.3\s*覆蓋[：:]\s*\[?(.*?)\]?(?:\n|$)', text)

    return RatingMatrix(
        dimensions=dimensions,
        base_rating=base_re.group(1) if base_re else None,
        adjustment=adj_re.group(1).strip() if adj_re else None,
        override=ovr_re.group(1).strip() if ovr_re else None,
    )


def _parse_final_grade(text: str) -> Optional[str]:
    """Extract ⭐ 最終評級 value."""
    # Try multiple patterns
    patterns = [
        r'⭐\s*最終評級[：:]\s*\[?`?\[?([A-DS][+\-]?)\]?`?\]?',
        r'\*\*⭐\s*最終評級[：:]\*\*\s*\[?`?\[?([A-DS][+\-]?)\]?`?\]?',
        r'最終評級[：:]\s*`?\[?([A-DS][+\-]?)\]?`?',
    ]
    for pat in patterns:
        m = re.search(pat, text)
        if m:
            return m.group(1)
    return None


def _parse_underhorse(text: str) -> tuple[bool, Optional[str], Optional[str], Optional[str]]:
    """Parse 🐴⚡ 冷門馬訊號 / 潛力馬訊號.
    Returns: (triggered, condition, reason, level)
    Level: 'light' (🟢/微弱), 'moderate' (🟡/中度), 'strong' (🔴/強力), or None
    """
    section = _extract_section(text, ['🐴⚡', '冷門馬訊號', '潛力馬訊號'])
    if not section:
        return False, None, None, None

    if '未觸發' in section:
        return False, None, None, None

    triggered = '觸發' in section
    condition = None
    reason = None
    level = None

    # Detect 3-tier signal level
    if '強力觸發' in section or '🔴' in section:
        level = 'strong'
    elif '中度觸發' in section or '🟡' in section:
        level = 'moderate'
    elif '微弱觸發' in section or '輕微觸發' in section or '🟢' in section:
        level = 'light'
    elif triggered:
        level = 'light'  # Default to light if triggered but no level specified

    cond_m = re.search(r'受惠條件[：:]\s*(.+)', section)
    if cond_m:
        condition = cond_m.group(1).strip()

    reason_m = re.search(r'理由[：:]\s*(.+)', section)
    if reason_m:
        reason = reason_m.group(1).strip()

    # Heison inline format: [觸發] | [reason text]
    if triggered and not reason:
        inline_m = re.search(r'\[觸發\]\s*\|\s*\[(.+?)\]', section)
        if inline_m:
            reason = inline_m.group(1).strip()

    return triggered, condition, reason, level


def _parse_situation_tag(text: str) -> Optional[str]:
    """Parse 📌 情境標記."""
    # Kelvin format: 情境標記：`[情境A-升級]`
    m = re.search(r'情境標記[：:]\s*`?\[?(情境[A-D][^\]`]*)\]?`?', text)
    if m:
        return m.group(1).strip()
    # Heison format: **📌** `[情境D-默認]`  or  📌 `[情境C-正路]`
    m2 = re.search(r'`\[(情境[A-D][^\]`]*)\]`', text)
    if m2:
        return m2.group(1).strip()
    return None


def _parse_data_readout(block: str) -> Optional[list]:
    """Parse the '📊 數據判讀' markdown block into structured rows for the UI.
    Each line: '- <band> **<label>**<value> — <trend>（<reason>）'."""
    section_m = re.search(r'數據判讀\s*\n+(.*?)(?:\n#### |\n## |\Z)', block, re.DOTALL)
    if not section_m:
        return None
    rows = []
    for line in section_m.group(1).splitlines():
        line = line.strip()
        m = re.match(r'^-\s*(✅|➖|⚠️)\s*\*\*(.+?)\*\*\s*(.*)$', line)
        if not m:
            continue
        band, label, rest = m.group(1), m.group(2).strip(), m.group(3).strip()
        reason = ''
        rm = re.search(r'（(.+?)）\s*$', rest)
        if rm:
            reason = rm.group(1).strip()
            rest = rest[:rm.start()].strip()
        value, trend = rest, ''
        if '—' in rest:
            value, trend = [p.strip() for p in rest.split('—', 1)]
        rows.append({'band': band, 'label': label, 'value': value, 'trend': trend, 'reason': reason})
    return rows or None


def parse_horse_block(horse_num: int, horse_name: str, block: str) -> HorseAnalysis:
    """Parse a single horse analysis block into structured data."""

    # Header info
    first_line = block.split('\n')[0]
    header_info = _parse_jockey_trainer_weight_barrier(first_line)

    # Situation tag
    situation = _parse_situation_tag(block)

    # Recent form
    form_m = re.search(r'近六場[：:]\s*\*?\*?`?(.+?)`?\*?\*?\s*(?:\*\*)?(?:\(|$|\n)', block)
    recent_form = form_m.group(1).strip() if form_m else None

    # Form cycle
    cycle_m = re.search(r'狀態週期[：:]\s*`?(.+?)`?\s*(?:\n|$)', block)
    form_cycle = cycle_m.group(1).strip() if cycle_m else None

    # Statistics
    stats_m = re.search(r'統計[：:]\s*(.+?)(?:\n|$)', block)
    statistics = stats_m.group(1).strip() if stats_m else None

    # Key runs (逆境表現 + 際遇分析)
    key_runs = []
    adversity = _extract_section(block, ['逆境表現'], ['際遇分析', '馬匹分析', '🔬', '🐴'])
    if adversity:
        key_runs.append(adversity)
    experience = _extract_section(block, ['際遇分析'], ['馬匹分析', '🔬', '🐴', '📊'])
    if experience:
        key_runs.append(experience)

    # Trend summary
    trend_m = re.search(r'趨勢總評[：:]\s*(.+?)(?:\n\n|\n(?=\*\*)|$)', block, re.DOTALL)
    trend_summary = trend_m.group(1).strip() if trend_m else None

    # HKJC sections with emoji markers
    speed_forensics = _extract_section(block,
        ['🔬 段速法醫', '**🔬 段速法醫'],
        ['⚡ 形勢與走位', '**⚡ 形勢與走位', '⚡ EEM', '**⚡ EEM', '📋', '📊', '💡']
    )

    positional_assessment = _extract_section(block,
        ['⚡ 形勢與走位', '**⚡ 形勢與走位', '⚡ EEM', '**⚡ EEM'],
        ['📋 寬恕', '**📋 寬恕', '🔗', '📊', '💡']
    )

    forgiveness = _extract_section(block,
        ['📋 寬恕', '**📋 寬恕'],
        ['🔗 賽績', '**🔗 賽績', '📊', '💡']
    )

    form_line = _extract_section(block,
        ['🔗 賽績線', '**🔗 賽績線'],
        ['📊 評級', '**📊 評級', '💡']
    )

    # Rating matrix
    rating_matrix = _parse_rating_matrix(block)

    # Final grade
    final_grade = _parse_final_grade(block)

    ability_score = None
    confidence_score = None
    risk_score = None
    scoreline_m = AUTO_SCORELINE_RE.search(block)
    if scoreline_m:
        try:
            ability_score = float(scoreline_m.group(1))
            confidence_score = float(scoreline_m.group(2))
            risk_score = float(scoreline_m.group(3))
        except ValueError:
            pass

    # Conclusion
    conclusion_section = _extract_section(block,
        ['💡 結論', '💡 評語', '**💡 結論', '**💡 評語', '💡 優勢', '**💡 優勢'],
        ['⭐ 最終評級', '🐴⚡ 冷門馬', '🐴⚡ 潛力馬', '---']
    )

    advantage = None
    risk = None
    core_logic = None
    if conclusion_section:
        # Try multiple patterns for core logic
        logic_m = re.search(r'(?:核心邏輯|結論)[：:]\s*\*{0,2}\s*(.+?)(?:\n|$)', conclusion_section)
        if logic_m:
            core_logic = logic_m.group(1).strip()
        adv_m = re.search(r'(?:最大)?競爭優勢[：:]\s*(.+?)(?:\n|$)', conclusion_section)
        if adv_m:
            advantage = adv_m.group(1).strip()
        risk_m = re.search(r'(?:最大)?(?:失敗|風險)(?:原因|風險)?[：:]\s*(.+?)(?:\n|$)', conclusion_section)
        if risk_m:
            risk = risk_m.group(1).strip()

    # Underhorse signal
    uh_triggered, uh_condition, uh_reason, uh_level = _parse_underhorse(block)

    # Engine type extraction
    engine_type, engine_label, engine_summary = _extract_engine_type_hkjc(block)

    return HorseAnalysis(
        horse_number=horse_num,
        horse_name=horse_name,
        jockey=header_info.get('jockey'),
        trainer=header_info.get('trainer'),
        weight=header_info.get('weight'),
        barrier=header_info.get('barrier'),
        situation_tag=situation,
        recent_form=recent_form,
        form_cycle=form_cycle,
        statistics=statistics,
        key_runs=key_runs if key_runs else None,
        trend_summary=trend_summary,
        speed_forensics=speed_forensics,
        eem_energy=positional_assessment,
        forgiveness_file=forgiveness,
        form_line=form_line,
        engine_type=engine_type,
        engine_type_label=engine_label,
        engine_distance_summary=engine_summary,
        rating_matrix=rating_matrix,
        final_grade=final_grade,
        ability_score=ability_score,
        confidence_score=confidence_score,
        risk_score=risk_score,
        conclusion=conclusion_section,
        core_logic=core_logic,
        data_readout=_parse_data_readout(block),
        advantage=advantage,
        risk=risk,
        underhorse_triggered=uh_triggered,
        underhorse_level=uh_level,
        underhorse_condition=uh_condition,
        underhorse_reason=uh_reason,
        raw_text=block,
    )


# ──────────────────────────────────────────────
# Top 4 extraction
# ──────────────────────────────────────────────

def _parse_csv_block(text: str, race_number: int = 0) -> list[TopPick]:
    """Parse the CSV data block at end of analysis (primary method).
    Supports two CSV layouts:
    Layout A (English): Race, Distance, Jockey, Trainer, Number, Name, Rating
    Layout B (Chinese): 馬號, 馬名, 騎師, 練馬師, 檔位, 負磅, 評級, 預測排名, 核心論點
    """
    csv_match = re.search(r'```csv\s*\n(.+?)```', text, re.DOTALL)
    if not csv_match:
        return []

    picks = []
    csv_text = csv_match.group(1).strip()
    lines = csv_text.strip().split('\n')

    # Detect header and column layout
    first = lines[0]
    first_lower = first.lower()
    has_header = ('race' in first_lower or 'horse' in first_lower or
                  'number' in first_lower or '馬號' in first or
                  '馬名' in first or 'Race' in first or 'Name' in first)

    # Detect layout from header or first data line
    is_chinese_layout = '馬號' in first or '馬名' in first
    if not is_chinese_layout and has_header:
        # English header — check if Number column is at index 4
        is_chinese_layout = False
    elif not has_header:
        # No header — detect from first data line
        parts = [p.strip() for p in lines[0].split(',')]
        # If first field is a small number (horse number) and second contains Chinese, it's Chinese layout
        if parts and parts[0].isdigit() and len(parts) >= 7:
            try:
                num = int(parts[0])
                if num <= 20:  # Horse numbers are typically 1-14
                    is_chinese_layout = True
            except ValueError:
                pass

    data_lines = lines[1:] if has_header else lines

    # Limit to reasonable number of top picks (max 4)
    MAX_PICKS = 4

    for rank, line in enumerate(data_lines, 1):
        if rank > MAX_PICKS:
            break
        parts = [p.strip() for p in line.split(',')]
        try:
            if is_chinese_layout and len(parts) >= 3:
                # Layout B: 馬號(0), 馬名(1), ..., 評級(6)
                horse_num = int(parts[0])
                horse_name = parts[1].strip()
                grade = parts[6].strip() if len(parts) > 6 else (parts[2].strip() if len(parts) > 2 else None)
            elif len(parts) >= 6:
                # Layout A: Race(0), Distance(1), Jockey(2), Trainer(3), Number(4), Name(5), Rating(6)
                horse_num = int(parts[4])
                horse_name = parts[5].strip()
                grade = parts[6].strip() if len(parts) > 6 else None
            else:
                continue

            picks.append(TopPick(
                rank=rank,
                horse_number=horse_num,
                horse_name=horse_name,
                grade=grade,
            ))
        except (ValueError, IndexError):
            continue
    # Validate picks: reject if horse numbers are 0 or names lack Chinese chars
    # (indicates CSV was a performance table, not a top picks table)
    import re as _re
    valid_picks = [p for p in picks if p.horse_number > 0 and _re.search(r'[\u4e00-\u9fff]', p.horse_name)]
    return valid_picks if len(valid_picks) >= len(picks) * 0.5 else []


def _parse_verdict_top_picks(text: str) -> list[TopPick]:
    """Parse Top 4/Top 3 from verdict section (fallback method).
    Supports multiple Heison formats:
    Format A:
        🥇 **第一選**
        - **馬號及馬名：** 13 時時歡聞
        - **評級與✅數量：** [A+] | ✅ 7
    Format B (inline with em-dash):
        **🥇 第一選 — 11 劍無情 (S-)**
    Format C (table):
        | 11 | 劍無情 | **S-** | reason |
    """
    picks = []

    # --- Format B: Inline with em-dash
    # **🥇 第一選 — 11 劍無情 (S-)** or 🥇 第一選 — 11 劍無情 (S-)
    inline_re = re.compile(
        r'(?:🥇|🥈|🥉|🏅)\s*(?:\*\*)?第([一二三四])選\s*(?:—|-|–)\s*(\d+)\s+(.+?)\s*[（(]([A-DS][+\-]?(?:\(⚠️[^)]*\))?)\s*[）)]',
    )
    inline_matches = list(inline_re.finditer(text))
    rank_map = {'一': 1, '二': 2, '三': 3, '四': 4}

    if inline_matches:
        for m in inline_matches:
            rank = rank_map.get(m.group(1), 0)
            grade = m.group(4).strip()
            # Clean grade: remove ⚠️ annotations
            grade_clean = re.sub(r'[⚠️()]', '', grade).strip()
            if rank:
                picks.append(TopPick(
                    rank=rank,
                    horse_number=int(m.group(2)),
                    horse_name=m.group(3).strip().rstrip('*'),
                    grade=grade_clean if grade_clean else grade,
                ))
        if picks:
            return picks

    # --- Format A: Block with 第X選 header + 馬號及馬名
    pick_headers = re.finditer(
        r'(?:🥇|🥈|🥉|🏅)\s*\*\*第([一二三四])選\*\*',
        text
    )

    headers = list(pick_headers)

    for i, hdr in enumerate(headers):
        rank = rank_map.get(hdr.group(1), 0)
        start = hdr.end()
        end = headers[i + 1].start() if i + 1 < len(headers) else len(text)
        block = text[start:end]

        # Extract horse number and name — handles: "3 皇龍飛將", "[3] 皇龍飛將"
        name_m = re.search(
            r'馬號及馬名[:：]\s*(?:\*\*)?\s*\[?(\d+)\]?\s+(.+?)(?:\*\*)?\s*$',
            block, re.MULTILINE
        )
        if not name_m:
            # Alternate: without bold, with optional brackets
            name_m = re.search(r'\[?(\d+)\]?\s+([\u4e00-\u9fff\w]+)', block)

        # Extract grade — supports [A+] (brackets), `A+` (backticks), and bare A+ after 評級
        grade_m = re.search(r'(?:\[|`)([A-DS][+\-]?)(?:\]|`)', block)
        if not grade_m:
            # Fallback: bare grade after 評級 keyword, e.g. "評級與✅數量：** A+ | ✅"
            grade_m = re.search(r'評級[^:：]*[:：]\s*(?:\*\*)?\s*([A-DS][+\-]?)(?:\s|\|)', block)

        # Extract checkmarks count
        check_m = re.search(r'✅\s*(\d+)', block)

        if name_m:
            picks.append(TopPick(
                rank=rank,
                horse_number=int(name_m.group(1)),
                horse_name=name_m.group(2).strip(),
                grade=grade_m.group(1) if grade_m else None,
                checkmarks=int(check_m.group(1)) if check_m else None,
            ))

    return picks


# The seven-dimension weighted table -- score × weight = contribution -- is what
# the dashboard's ranking strip is drawn from. HKJC prints it into the markdown
# only for meetings between 2026-06-24 and 2026-07-04 (42 of 264 race files,
# 15.9%); it stopped after that even though the DATA never went away. Measured
# 2026-09-02: Logic.json carries grade_transparency for 07-04, 07-08 and 07-12
# alike, while only 07-04's markdown prints it. So read the sidecar, not the
# report -- that is 100% coverage instead of 16%.
#
# The weights must come from the file that produced the report, never from the
# live engine constant: 2026-07-04's own table reads 9.2 / 18.5 / 25.6 / 22.1 /
# 3.8 / 7.5 / 13.4 while today's MATRIX_WEIGHTS are 9.83 / 12.85 / 27.37 /
# 23.62 / 4.04 / 8.01 / 14.28. Using the constant would restate an old report
# with weights it never used.
#
# grade_transparency comes in three shapes across the archive, so read them in
# order of trustworthiness. Measured over 264 race files / 3,318 horses:
#   `rows`         structured {key,label,score,weight,contribution,band} — newer
#                  meetings (07-08 onward). Preferred: nothing to parse.
#   detail_lines   "| 狀態與穩定性 | 67.3 | 9.8% | 6.61 | ➖ |"  (table form)
#              or  "  - 狀態與穩定性 [半核心]: 85.4分 × 9.2% = 7.85 → ✅✅"
# Supporting only the bullet form reached 92.3% and missed every meeting that
# had switched to the table form — with no error, because a regex that matches
# nothing returns an empty list.
HKJC_MATRIX_BULLET_RE = re.compile(
    r'^\s*-\s*(.+?)\s*(\[[^\]]+\])?\s*[:：]\s*([\d.]+)\s*分\s*[×x]\s*([\d.]+)%\s*=\s*([\d.]+)\s*(?:→\s*(\S+))?\s*$'
)
HKJC_MATRIX_ROW_RE = re.compile(
    r'^\s*\|\s*([^|]+?)\s*\|\s*(?:([\d.]+)\s*\|\s*)?([\d.]+)\s*\|\s*([\d.]+)%\s*\|\s*([\d.]+)\s*\|\s*(\S+)?\s*\|\s*$'
)


def _matrix_detail_from_line(line):
    text = str(line)
    row = HKJC_MATRIX_ROW_RE.match(text)
    if row:
        # Six-column reports print display score BEFORE raw score. The raw
        # score is the one multiplied by the ranking weight, as in the sidecar.
        name, _display_score, score, weight, contribution, symbol = row.groups()
        tier = None
    else:
        bullet = HKJC_MATRIX_BULLET_RE.match(text)
        if not bullet:
            return None
        name, tier, score, weight, contribution, symbol = bullet.groups()
    if name.strip() in ('維度', '---'):
        return None
    try:
        return DimensionDetail(
            name=name.strip(),
            score=float(score),
            weight_pct=float(weight),
            contribution=float(contribution),
            symbol=(symbol or '').strip() or None,
            category=(tier or '').strip('[]') or None,
            ranking_weighted=True,
        )
    except ValueError:
        return None


def _optional_float(value):
    try:
        return None if value is None or value == "" else float(value)
    except (TypeError, ValueError):
        return None


def _load_matrix_details(analysis_path: Path) -> tuple[dict[int, list], dict[int, dict]]:
    """Read details and extras together, scoped to this parse."""
    logic_path = analysis_path.with_name(
        analysis_path.name.replace("_Auto_Analysis.md", "_Logic.json"))
    if not logic_path.exists():
        return {}, {}
    try:
        payload = json.loads(logic_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}, {}
    horses = payload.get("horses")
    if not isinstance(horses, dict):
        return {}, {}

    blend = payload.get("python_auto_model_blend")
    blended = isinstance(blend, dict) and blend.get("applied") is True
    mapping: dict[int, list] = {}
    extras: dict[int, dict] = {}
    for key, horse in horses.items():
        try:
            horse_num = int(key)
        except (TypeError, ValueError):
            continue
        python_auto = (horse or {}).get("python_auto") or {}
        transparency = python_auto.get("grade_transparency") or {}
        structured = transparency.get("rows")
        if isinstance(structured, list) and structured:
            details = []
            for row in structured:
                if not isinstance(row, dict):
                    continue
                try:
                    # 晨操退出排名（Kelvin 2026-11-20）：唔畀分數（永遠係中性 60），歸入「參考 · 不入排名」，顯示晨操類型
                    retired = bool(row.get("retired"))
                    details.append(DimensionDetail(
                        name=str(row.get("label") or row.get("key") or "").strip(),
                        score=None if retired else float(row["score"]),
                        # `weight` is a fraction here; weight_pct is a percentage.
                        weight_pct=float(row["weight"]) * 100,
                        contribution=float(row["contribution"]),
                        score_raw=_optional_float(row.get("score_raw")),
                        impact=_optional_float(row.get("impact")),
                        symbol=None if retired else ((row.get("band") or "").strip() or None),
                        verdict=(str(row.get("read") or "").strip() or None) if retired else None,
                        ranking_weighted=not retired,
                    ))
                except (KeyError, TypeError, ValueError):
                    continue
            if details:
                mapping[horse_num] = details
                timeline = ((horse or {}).get("python_auto") or {}).get("trackwork_timeline")
                extras[horse_num] = {
                    "adjustments": [a for a in transparency.get("adjustments") or [] if isinstance(a, dict)],
                    "raw_total": _optional_float(transparency.get("ability_score_raw")),
                    # 版本身份：評分檔自己嘅原始分、頁面分同混合狀態，一齊讀一齊用
                    "identity": (python_auto.get("ability_score_raw"), python_auto.get("ability_score"), blended),
                    "impact_baseline": _optional_float(transparency.get("impact_baseline")),
                    "trackwork_timeline": timeline if isinstance(timeline, dict) else None,
                }
                continue
        lines = transparency.get("detail_lines")
        if not isinstance(lines, list):
            continue
        details = [d for d in (_matrix_detail_from_line(line) for line in lines) if d]
        if details:
            mapping[horse_num] = details
    return mapping, extras


def _load_auto_scoring_map(analysis_path: Path) -> dict[int, dict]:
    csv_path = analysis_path.with_name(analysis_path.name.replace("_Auto_Analysis.md", "_Auto_Scoring.csv"))
    if not csv_path.exists():
        return {}
    mapping = {}
    try:
        with csv_path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            for row in reader:
                if None in row:
                    logger.warning("Malformed HKJC scoring CSV row in %s", csv_path)
                    continue
                try:
                    horse_num = int(row.get("horse_number") or 0)
                except ValueError:
                    continue
                if horse_num <= 0:
                    continue
                mapping[horse_num] = row
    except (OSError, csv.Error, UnicodeError) as exc:
        logger.warning("Failed to read HKJC scoring CSV %s: %s", csv_path, exc)
        return {}
    return mapping


HKJC_FEATURE_SCORE_KEYS = (
    "form_score", "speed_score", "class_score", "jockey_score",
    "trainer_score", "draw_score", "distance_score", "track_going_score",
    "weight_score", "consistency_score", "risk_score", "confidence_score",
)
HKJC_DERIVED_SCORE_KEYS = (
    "formline_strength_score", "margin_trend_score", "same_distance_signal_score",
    "trackwork_trend_score", "race_shape_context_score",
)


def _number_or_none(value):
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _int_or_none(value):
    number = _number_or_none(value)
    return int(number) if number is not None and math.isfinite(number) else None


def _numeric_map(source: dict, keys) -> dict:
    output = {}
    for key in keys:
        value = _number_or_none(source.get(key))
        if value is not None:
            output[key] = value
    return output


def _csv_scoring_payload(row: dict) -> dict:
    """Group every numeric HKJC scoring column without mixing score scales."""
    ranking = _numeric_map(row, (
        "rank", "ability_score", "official_ranking_score", "ability_percentile",
    ))
    features = _numeric_map(row, HKJC_FEATURE_SCORE_KEYS)
    derived = _numeric_map(row, HKJC_DERIVED_SCORE_KEYS)
    matrix_raw = {
        key.removeprefix("matrix_"): value
        for key, raw in row.items()
        if key.startswith("matrix_") and (value := _number_or_none(raw)) is not None
    }
    matrix_display = {
        key.removeprefix("matrixdisp_"): value
        for key, raw in row.items()
        if key.startswith("matrixdisp_") and (value := _number_or_none(raw)) is not None
    }
    distance = {
        "raw_adjustment": _number_or_none(row.get("distance_suitability_adjustment")),
        "signal": row.get("distance_suitability_signal") or None,
        "same_distance_starts": _int_or_none(row.get("same_distance_starts")),
        "same_distance_places": _int_or_none(row.get("same_distance_places")),
    }
    distance = {key: value for key, value in distance.items() if value is not None}
    payload = {
        "ranking": ranking,
        "feature_scores": features,
        "derived_scores": derived,
        "matrix_raw": matrix_raw,
        "matrix_display": matrix_display,
        "distance_suitability": distance,
    }
    return {key: value for key, value in payload.items() if value}


# 預計跑法（參考 label，唔入評分；Kelvin 2026-11-05）。2026-11-16 起唔再自己計：直接讀引擎寫低嘅
# python_auto.run_style（引擎 run_style.py，同檔位×跑法入分同一個標準）。
# 舊 Logic 冇呢個欄位 → 唔出 label（唔准退返用另一套計法）。
def _load_run_style_map(analysis_path: Path) -> dict[int, dict]:
    logic_path = analysis_path.with_name(
        analysis_path.name.replace("_Auto_Analysis.md", "_Logic.json"))
    if not logic_path.exists():
        return {}
    try:
        payload = json.loads(logic_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    mapping = {}
    for raw_number, horse in (payload.get("horses") or {}).items():
        try:
            number = int(raw_number)
        except (TypeError, ValueError):
            continue
        outlook = ((horse or {}).get("python_auto") or {}).get("run_style")
        if isinstance(outlook, dict) and outlook.get("label"):
            mapping[number] = outlook
    return mapping


def _load_logic_ages(analysis_path: Path) -> dict[int, int]:
    logic_path = analysis_path.with_name(analysis_path.name.replace("_Auto_Analysis.md", "_Logic.json"))
    try:
        payload = json.loads(logic_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out = {}
    for raw_number, horse in (payload.get("horses") or {}).items():
        try:
            age = int(((horse or {}).get("_data") or {}).get("age") or 0)
            if age:
                out[int(raw_number)] = age
        except (TypeError, ValueError):
            continue
    return out


def _load_prerace_odds(analysis_path: Path, race_number: int) -> tuple[dict[int, tuple], Optional[str]]:
    """HKJC_Odds_History.json → {馬號: (獨贏, 位置)}、抓取時間。只用 `pre_race`（兩個池仲賣緊）嘅最後一個快照，
    已跑嘅場次就係開跑前最後嗰個價。純 dashboard 顯示（Kelvin 2026-11-17「即場幾 win 幾 place」），唔入評分。"""
    path = analysis_path.parent / "HKJC_Odds_History.json"
    if not race_number or not path.exists():
        return {}, None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}, None
    return prerace_odds(payload, race_number)


def prerace_odds(payload: dict, race_number: int, *, now=None) -> tuple[dict[int, tuple], Optional[str]]:
    from services.hkjc_jackpot_display import _instant
    import math
    from datetime import datetime, timezone
    now = now or datetime.now(timezone.utc)
    best = None
    for snap in payload.get("snapshots") or []:
        try:
            at = _instant(snap.get("captured_at"))
            race = (snap.get("races") or {}).get(str(race_number)) or {}
            if at > now or not race:
                continue
            if type(race.get("pre_race")) is not bool:
                raise ValueError("invalid pre_race")
            if not race["pre_race"]:
                continue
            if not isinstance(race.get("runners"), dict):
                raise ValueError("invalid runners")
            out = {}
            for no, odds in race["runners"].items():
                if not isinstance(odds, dict) or not {'win', 'place'} & odds.keys():
                    raise ValueError("missing odds fields")
                values = (odds.get("win"), odds.get("place"))
                if any(v is not None and (type(v) not in (int, float) or not math.isfinite(v) or v <= 0) for v in values):
                    raise ValueError("invalid odds")
                out[int(no)] = values
            if not any(win is not None or place is not None for win, place in out.values()):
                continue
            if best is None or at > best[0]:
                best = (at, out, snap["captured_at"])
        except (TypeError, ValueError, AttributeError, KeyError, OverflowError) as exc:
            print(f"   ⚠️ R{race_number} 賠率快照無效（{type(exc).__name__}: {exc}）")
            continue
    return (best[1], best[2]) if best else ({}, None)




def _load_logic_scoring_map(analysis_path: Path) -> dict[int, dict]:
    """Read the canonical engine score objects for the dashboard score ledger."""
    logic_path = analysis_path.with_name(
        analysis_path.name.replace("_Auto_Analysis.md", "_Logic.json"))
    if not logic_path.exists():
        return {}
    try:
        payload = json.loads(logic_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    mapping = {}
    field_scores = [
        float((h.get("python_auto") or {}).get("ability_score") or 0)
        for h in (payload.get("horses") or {}).values()
        if isinstance(h, dict) and h.get("python_auto")
    ]
    for raw_number, horse in (payload.get("horses") or {}).items():
        try:
            horse_number = int(raw_number)
        except (TypeError, ValueError):
            continue
        auto = (horse or {}).get("python_auto") or {}
        if not auto:
            continue
        enrich_summary(auto, field_scores)
        distance = dict(auto.get("distance_suitability_adjustment") or {})
        ranking = {
            "rank": _number_or_none(auto.get("rank")),
            "ability_score": _number_or_none(auto.get("ability_score")),
            "ability_score_raw": _number_or_none(auto.get("ability_score_raw")),
            "official_ranking_score": _number_or_none(auto.get("official_ranking_score")),
            "ability_percentile": _number_or_none(auto.get("ability_percentile")),
        }
        ranking = {key: value for key, value in ranking.items() if value is not None}
        mapping[horse_number] = {
            "horse_name": horse.get("horse_name"),
            "guest_jockey": auto.get("guest_jockey"),
            "ranking": ranking,
            "feature_scores": dict(auto.get("feature_scores") or {}),
            "derived_scores": dict(auto.get("derived_feature_scores") or {}),
            "matrix_raw": dict(auto.get("matrix_scores") or {}),
            "matrix_display": dict(auto.get("matrix_scores_display") or {}),
            "distance_suitability": distance,
            "summary": auto.get("summary") if isinstance(auto.get("summary"), dict) else None,
        }
    return mapping


def _load_logic_race_summary(analysis_path: Path) -> Optional[dict]:
    logic_path = analysis_path.with_name(analysis_path.name.replace("_Auto_Analysis.md", "_Logic.json"))
    try:
        payload = json.loads(logic_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    summary = payload.get("python_auto_race_summary")
    return summary if isinstance(summary, dict) and summary.get("lines") else None


def _parse_auto_top_picks_from_table(text: str) -> list[TopPick]:
    lines = text.splitlines()
    picks = []
    capture = False
    for line in lines:
        if "| 排名 | 馬號 | 馬名 | 綜合戰力分 | Grade |" in line:
            capture = True
            continue
        if not capture:
            continue
        if not line.startswith("|"):
            if picks:
                break
            continue
        if "---" in line or "排名" in line:
            continue
        cols = [part.strip() for part in line.strip().strip("|").split("|")]
        if len(cols) < 7:
            continue
        try:
            rank = int(cols[0])
            horse_number = int(cols[1])
        except ValueError:
            continue
        horse_name = cols[2]
        grade = cols[4] or None
        picks.append(
            TopPick(
                rank=rank,
                horse_number=horse_number,
                horse_name=horse_name,
                grade=grade,
            )
        )
    return picks[:4]


# ──────────────────────────────────────────────
# Race-level parsing
# ──────────────────────────────────────────────

def _parse_race_header(text: str) -> dict:
    """Parse race specifications from Part 1."""
    info = {}
    header_slice = text
    for marker in ['[第二部分]', '## [第二部分]', '#### [第二部分]']:
        idx = text.find(marker)
        if idx > 0:
            header_slice = text[:idx]
            break

    # Race number
    race_m = re.search(r'第\s*(\d+)\s*場', header_slice)
    if race_m:
        info['race_number'] = int(race_m.group(1))

    # Distance
    dist_m = re.search(r'(\d{3,4})(?:米|m)', header_slice)
    if dist_m:
        info['distance'] = dist_m.group(1) + 'm'

    # Class
    class_m = re.search(r'(第[一二三四五]班|[一二三四五]班)', header_slice)
    if class_m:
        info['race_class'] = class_m.group(1)

    # Track
    track_m = re.search(r'(草地|全天候|泥地)\s*(?:-\s*)?[「"]?([A-C])[」"]?\s*賽道', header_slice)
    if track_m:
        info['track'] = f"{track_m.group(1)} {track_m.group(2)} 賽道"
    elif re.search(r'全天候跑道|\bAWT\b', header_slice):
        # 全天候冇 A/B/C 賽道字母（報告寫「沙田全天候跑道」），以前對唔到就留空（Kelvin 2026-11-27）
        info['track'] = "全天候跑道"

    # Race name — try explicit 賽事名稱 first
    name_m = re.search(r'賽事名稱[：:]\s*\*{0,2}(.+?)\*{0,2}\s*(?:\n|$)', header_slice)
    if name_m:
        info['race_name'] = name_m.group(1).strip()
    else:
        # Fallback: extract from 賽事規格 line — race name is typically the last segment
        # Format: 第1場 / 第五班 / 2200米 / 草地 B 賽道 / 跑馬地 / 屯門讓賽
        spec_m = re.search(r'賽事規格[：:]\s*\*{0,2}(.+?)(?:\n|$)', header_slice)
        if spec_m:
            segments = [s.strip() for s in spec_m.group(1).split('/')]
            for seg in segments:
                if seg in ('沙田', '跑馬地'):
                    info['venue'] = seg
                    break
            # Race name is after venue (沙田/跑馬地) — take remaining segments
            venue_idx = None
            for i, seg in enumerate(segments):
                if '沙田' in seg or '跑馬地' in seg:
                    venue_idx = i
                    break
            if venue_idx is not None and venue_idx + 1 < len(segments):
                race_name = ' '.join(segments[venue_idx + 1:]).strip().strip('*')
                if race_name and not re.match(r'^第\d+場$', race_name):
                    info['race_name'] = race_name
    if 'venue' not in info:
        venue_m = re.search(r'(?:^|[|｜/\s])(沙田|跑馬地)(?=$|[|｜/\s]|草地|全天候|泥地)', header_slice, re.MULTILINE)
        if venue_m:
            info['venue'] = venue_m.group(1)

    # Pace prediction — try backtick-delimited first, then generic
    pace_m = re.search(r'步速預測[：:]\s*\*{0,2}\s*`([^`]+)`', header_slice)
    if not pace_m:
        pace_m = re.search(r'步速預測[：:]\s*\*{0,2}\s*(.+?)\s*(?:\n|$)', header_slice)
    if pace_m:
        val = pace_m.group(1).strip().strip('*').strip('`').strip()
        if val and val != '*':
            info['pace_prediction'] = val

    return info


def _attach_scratched_starts(horses, meeting: Path, race_number: int) -> None:
    """Show only identity-matched count changes recorded in the shadow file."""
    try:
        payload = json.loads((meeting / 'HKJC_Scratched_Starts_Shadow.json').read_text(encoding='utf-8'))
        if payload.get('meeting') != meeting.name:
            return
        if any(str(item['race']) == str(race_number) for item in payload.get('control_mismatch', [])):
            return
        rows = payload['races'].get(str(race_number), [])
        by_number = {int(row['horse_no']): row for row in rows}
        for horse in horses:
            row = by_number.get(horse.horse_number)
            if not row or row.get('horse_name') != horse.horse_name:
                continue
            new, old = row.get('new_starts'), row.get('legacy_starts')
            if type(new) is not int or type(old) is not int or new == old:
                continue
            summary = dict(horse.analysis_summary or {})
            tags = {k: list(v) if isinstance(v, list) else v for k, v in (summary.get('tags') or {}).items()}
            notes = [t for t in tags.get('note', []) if t.get('key') != 'scratched_starts_fix']
            notes.append({'key': 'scratched_starts_fix', 'label': '試上線・forward 監察中（出賽數唔再計退出）',
                          'why': f'新出賽數 {new}；舊出賽數 {old}。', 'scored': True, 'tone': 'note'})
            tags['note'] = notes
            summary['tags'] = tags
            horse.analysis_summary = summary
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return


def parse_hkjc_analysis(filepath: str) -> Optional[RaceAnalysis]:
    """Parse a complete HKJC Analysis.txt file into structured data.

    Supports:
    - Kelvin format (with CSV block, detailed 11-field analysis)
    - Heison format (without CSV block, variable depth)
    """
    path = Path(filepath)
    if not path.exists():
        return None

    try:
        text = path.read_text(encoding='utf-8')
    except UnicodeDecodeError:
        try:
            text = path.read_text(encoding='utf-8-sig')
        except Exception:
            return None

    # Extract race number from filename
    race_num_m = re.search(r'Race[_\s]+(\d+)', path.name)
    race_number = int(race_num_m.group(1)) if race_num_m else 0

    # Parse Part 1 header
    header_info = _parse_race_header(text)
    if not race_number and 'race_number' in header_info:
        race_number = header_info['race_number']

    # Extract Part 1 (battlefield overview)
    part1 = _extract_section(text,
        ['[第一部分]', '## [第一部分]', '#### [第一部分]'],
        ['[第二部分]', '## [第二部分]', '#### [第二部分]']
    )

    # Extract Part 3 (verdict) - Handle dynamic batch numbers (can be Part 3, 5, 7, etc.)
    part3 = _extract_section(text,
        ['最終結論 (The Verdict)', '最終結論', '賽事總結與預期崩潰點', '[第三部分]', '## [第三部分]', '#### [第三部分]'],
        ['分析盲區', '[第四部分]', '## [第四部分]', '#### [第四部分]', '```csv', '🔒 COMPLIANCE', '🐴⚡ 冷門馬總計']
    )

    # Extract Part 4 (blind spots)
    part4 = _extract_section(text,
        ['分析盲區', '[第四部分]', '## [第四部分]', '#### [第四部分]'],
        ['```csv', '🔒 COMPLIANCE', '📂 分析檔案更新完成', '---']
    )

    # Parse individual horses
    horse_blocks = _split_into_horse_blocks(text)
    horses = []
    for h_num, h_name, h_block in horse_blocks:
        horse = parse_horse_block(h_num, h_name, h_block)
        horses.append(horse)

    is_auto = path.name.endswith("_Auto_Analysis.md")
    auto_scoring = _load_auto_scoring_map(path) if is_auto else {}
    if is_auto:
        logic_path = path.with_name(path.name.replace('_Auto_Analysis.md', '_Logic.json'))
        if logic_path.exists():
            logic = json.loads(logic_path.read_text(encoding='utf-8'))
            names = {h.horse_number: h.horse_name.strip() for h in horses}
            for number, entry in (logic.get('horses') or {}).items():
                try:
                    number = int(number)
                except (TypeError, ValueError):
                    raise ValueError(f'HKJC invalid horse number in {logic_path}: {number}')
                name = (entry.get('horse_name') or '').strip()
                # 舊 Logic 冇 horse_name 係正常格式；有名先核對。
                if number in names and name and name != names[number]:
                    raise ValueError(f'HKJC identity mismatch in {logic_path}: #{number}')
                row = auto_scoring.get(number) or {}
                auto = entry.get('python_auto') or {}
                for field in ('rank', 'ability_score'):
                    if row.get(field) not in (None, '') and auto.get(field) not in (None, ''):
                        if float(row[field]) != float(auto[field]):
                            raise ValueError(f'HKJC scoring mismatch in {logic_path}: #{number} {field}')
    for horse in horses:
        row = auto_scoring.get(horse.horse_number) or {}
        name = (row.get('horse_name') or '').strip()
        if name and name != horse.horse_name.strip():
            raise ValueError(f'HKJC identity mismatch in {path}: #{horse.horse_number}')
    logic_scoring = _load_logic_scoring_map(path) if is_auto else {}
    run_styles = _load_run_style_map(path) if is_auto else {}
    for horse in horses:
        horse.run_style_outlook = run_styles.get(horse.horse_number)
        horse.guest_jockey = (logic_scoring.get(horse.horse_number) or {}).get("guest_jockey")
    try:
        rating_manage = load_rating_manage(path) if is_auto else {}
    except Exception:
        import logging
        logging.getLogger(__name__).exception("HKJC rating history unavailable: %s", path)
        rating_manage = {}
    for horse in horses:
        horse.rating_manage = rating_manage.get(horse.horse_number)
    ages = _load_logic_ages(path) if is_auto else {}
    for horse in horses:
        horse.age = ages.get(horse.horse_number)
    odds, odds_at = ({}, None)
    if is_auto:
        # The same identity checks apply to initial parsing and snapshot refresh.
        from services.hkjc_live_odds import validated_odds_for_folder
        odds, odds_at = validated_odds_for_folder(path.parent, race_number, [{"horse_number": h.horse_number, "horse_name": h.horse_name} for h in horses])
    for horse in horses:
        win, place = odds.get(horse.horse_number, (None, None))
        if win or place:
            horse.market_win_odds, horse.market_place_odds = win, place
            horse.market_odds_captured_at = odds_at
    matrix_details, matrix_extras = _load_matrix_details(path) if is_auto else ({}, {})
    for horse in horses:
        details = matrix_details.get(horse.horse_number)
        if not details and is_auto:
            # Extraction can replace Logic before scoring finishes while the
            # prior report still contains its own complete ranking table.
            # Read that report's values; never substitute live engine weights.
            details = [d for d in (
                _matrix_detail_from_line(line) for line in horse.raw_text.splitlines()
            ) if d]
        if details:
            horse.dimension_details = details
            extras = matrix_extras.get(horse.horse_number, {})
            if extras:
                horse.score_adjustments = extras.get("adjustments") or None
                horse.score_raw_total = extras.get("raw_total")
                horse.score_impact_baseline = extras.get("impact_baseline")
                horse.trackwork_timeline = extras.get("trackwork_timeline")
    if is_auto:
        for horse in horses:
            row = auto_scoring.get(horse.horse_number) or {}
            if not row:
                logic = logic_scoring.get(horse.horse_number)
                if not logic:
                    continue
                name = logic.get("horse_name")
                if name and str(name).strip() != horse.horse_name.strip():
                    logger.warning("HKJC Logic horse name mismatch for %s horse %s", path, horse.horse_number)
                    continue
            if row:
                try:
                    horse.rank = int(row.get("rank") or 0) or None
                except ValueError:
                    horse.rank = None
                try:
                    horse.ability_score = float(row.get("ability_score") or 0) or horse.ability_score
                except ValueError:
                    pass
                try:
                    horse.confidence_score = float(row.get("confidence_score") or 0) or horse.confidence_score
                except ValueError:
                    pass
                try:
                    horse.risk_score = float(row.get("risk_score") or 0) or horse.risk_score
                except ValueError:
                    pass
            csv_payload = _csv_scoring_payload(row)
            score_payload = logic_scoring.get(horse.horse_number) or csv_payload
            # Logic JSON is canonical and richer, but a newly-added CSV field
            # can exist before old Logic fixtures are regenerated.  Fill only
            # missing groups from CSV; never overwrite canonical engine data.
            if score_payload is not csv_payload:
                for group, values in csv_payload.items():
                    if group not in score_payload:
                        score_payload[group] = values
                    elif isinstance(values, dict) and isinstance(score_payload.get(group), dict):
                        for key, value in values.items():
                            score_payload[group].setdefault(key, value)
            ranking = score_payload.get("ranking") or {}
            distance = score_payload.get("distance_suitability") or {}
            horse.official_ranking_score = _number_or_none(ranking.get("official_ranking_score"))
            horse.ability_percentile = _number_or_none(
                ranking.get("ability_percentile")
            )
            horse.distance_score = _number_or_none(
                (score_payload.get("feature_scores") or {}).get("distance_score")
            )
            horse.distance_suitability_adjustment = _number_or_none(distance.get("raw_adjustment"))
            horse.distance_suitability_signal = distance.get("signal") or None
            horse.same_distance_starts = _int_or_none(distance.get("same_distance_starts"))
            horse.same_distance_places = _int_or_none(distance.get("same_distance_places"))
            horse.analysis_summary = (logic_scoring.get(horse.horse_number) or {}).get("summary")
            horse.scoring_breakdown = {k: v for k, v in score_payload.items() if k not in ("summary", "horse_name")} or None
            horse.model_pick_status = row.get("model_pick_status") or None
            if row.get("grade"):
                horse.final_grade = row.get("grade")

    _attach_scratched_starts(horses, path.parent, race_number)

    # Parse Top picks — try CSV block first, then verdict section, then full text fallback
    top_picks = _parse_auto_top_picks_from_table(text) if is_auto else _parse_csv_block(text, race_number)
    if not top_picks and part3:
        top_picks = _parse_verdict_top_picks(part3)
    if not top_picks:
        # Fallback: parse full text (handles cases where part3 extraction is too narrow)
        top_picks = _parse_verdict_top_picks(text)

    # Confidence
    conf_m = re.search(r'信心指數[：:]\s*\[?(.+?)\]?(?:\n|$)', text)
    confidence = conf_m.group(1).strip() if conf_m else None

    # Key variable
    key_m = re.search(r'關鍵變數[：:]\s*(.+?)(?:\n|$)', text)
    key_variable = key_m.group(1).strip() if key_m else None

    # Pace flip
    pace_flip = _extract_section(text,
        ['步速逆轉保險', '步速逆轉'],
        ['緊急煞車', '---', '[第四部分]']
    )

    # Underhorse signals summary
    uh_summary = _extract_section(text,
        ['冷門馬總計', '潛力馬總計', 'Underhorse Signal Summary'],
        ['```csv', '🔒', '---']
    )
    uh_signals = None
    if uh_summary:
        uh_signals = [line.strip() for line in uh_summary.split('\n')
                      if line.strip().startswith('- 🐴⚡')]

    # Monte Carlo simulation table (HKJC format uses #### 📊 Monte Carlo 概率模擬)
    monte_carlo = _parse_monte_carlo_table(text)

    score_version = None
    if is_auto:
        from services.race_snapshot import card_scores_version
        read = [(h, matrix_extras.get(h.horse_number, {}).get("identity") or (None, None, None)) for h in horses]
        score_version = card_scores_version([(h.horse_number, (h.ability_score, shown), raw) for h, (raw, shown, _) in read],
                                            "hkjc", blend_applied=all(b for _, (_, _, b) in read))
    return RaceAnalysis(
        score_version=score_version,
        race_number=race_number,
        distance=header_info.get('distance'),
        race_class=header_info.get('race_class'),
        track=header_info.get('track'),
        venue=header_info.get('venue'),
        race_name=header_info.get('race_name'),
        pace_prediction=header_info.get('pace_prediction'),
        horses=horses,
        top_picks=top_picks,
        confidence=confidence,
        key_variable=key_variable,
        pace_flip=pace_flip,
        underhorse_signals=uh_signals,
        battlefield_overview=part1,
        verdict_text=part3,
        blind_spots=part4,
        analysis_type='auto' if is_auto else 'classic',
        scoring_file=str(path.with_name(path.name.replace("_Auto_Analysis.md", "_Auto_Scoring.csv"))) if is_auto else None,
        monte_carlo_simulation=monte_carlo if monte_carlo else None,
        race_summary=_load_logic_race_summary(path) if is_auto else None,
    )
