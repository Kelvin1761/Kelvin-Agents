"""
AU Deep Parser — Parses full horse analysis from AU Racing Analysis.txt files.
Different section headers from HKJC: ⏱️/🐴/🧠/📊/💡 (5 blocks x 13 subfields).
"""
import re
import json
import csv
import io
from pathlib import Path
from typing import Optional
from .au_dimension_registry import read_registry_metadata
from .au_full_time_metadata import read_time_metadata
from .au_overlay_metadata import read_overlay_metadata
from .au_tag_metadata import read_tag_metadata
from .au_confidence_notice import confidence_notice


def _parse_data_readout(block: str) -> Optional[list]:
    """Parse the '📊 數據判讀' markdown block into structured rows for the UI.

    Supports the 2026-07-11 upgraded format (7D 綜合 digest + 逐維一覽) AND the
    legacy raw-anchor format. UI renders each row as {band} {label} {value/trend}
    with reason as tooltip, and prints the band string verbatim (any emoji OK).
    New-format line shapes:
      - <emoji> **<label>**：<value>              (7D 綜合 summary bullets)
      **<維度>：<score> 分　<band> <word>**        (per-dimension header)
      - <sub-label> <score> ← <note>              (per-dimension sub-score)
    Legacy:
      - <band> **<label>** <value> — <trend>（<reason>）
    """
    section_m = re.search(r'數據判讀\s*\n+(.*?)(?:\n#### |\n## |\Z)', block, re.DOTALL)
    if not section_m:
        return None
    rows = []
    dim_row = None          # 最近一個維度標題行，用嚟累加 sub-score 摘要
    for raw in section_m.group(1).splitlines():
        line = raw.strip()
        if not line or line.startswith('**逐維一覽'):
            continue

        # legacy raw-anchor: '- <band> **<label>** <rest>'
        m = re.match(r'^-\s*(✅|➖|⚠️)\s*\*\*(.+?)\*\*\s*(.*)$', line)
        if m:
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
            continue

        # 7D 綜合 summary bullet: '- <emoji> **<label>**：<value>'
        m = re.match(r'^-\s*(\S+)\s*\*\*(.+?)\*\*[：:]\s*(.*)$', line)
        if m:
            rows.append({'band': m.group(1).strip(), 'label': m.group(2).strip(),
                         'value': m.group(3).strip(), 'trend': '', 'reason': ''})
            continue

        # per-dimension header: '**<維度>：<score> 分　<band> <word>**'
        # 參考維度個標題係 `**檔位形勢：60.0 分　➖ 中性**　（參考·不入排名）` ——
        # tag 喺 `**` 之後。以前 regex 要求行尾係 `**`，對唔到，於是佢嘅 leaf
        # 被當成上一個維度嘅 leaf（`檔位分` 跌咗入「速度考驗背景」）。
        m = re.match(r'^\*\*(.+?)[：:]\s*([\d.]+)\s*分\s*([✅➖⚠️❌]+)\s*(.*?)\*\*\s*(（參考[^）]*）)?$', line)
        if m:
            # ⚠️ `reason` 一開始係空，跟住由下面嘅 sub-score 填返 —— 唔填嘅話
            # dashboard 只會見到「級數與負重 54.4 分 · 偏弱」而下面乜都冇，
            # 用戶睇唔到個分點嚟（Kelvin 2026-08-05 提出）。
            trend = m.group(4).strip()
            if m.group(5):
                trend = f"{trend}{m.group(5)}".strip()
            rows.append({'band': m.group(3).strip(), 'label': m.group(1).strip(),
                         'value': f"{m.group(2)} 分", 'trend': trend,
                         'reason': ''})
            dim_row = rows[-1]
            continue

        # Per-dimension sub-score: keep it inside the parent category's reason.
        # The full analysis already exposes every component. Rendering each leaf
        # as another preview card made 騎練訊號 + 騎師/練馬師/人馬配搭 and
        # 場地與地況適性 + 同場／地況往績分 look like separate votes even though they are a
        # parent/child calculation. One concept now appears once in the preview.
        m = re.match(r'^-\s*(.+?)\s+([\d.]+)\s*(?:←\s*(.*))?$', line)
        if m:
            label, value = m.group(1).strip(), m.group(2)
            note = (m.group(3) or '').strip()
            if dim_row is not None:
                head = note.split('；')[0].strip() if note else ''
                bit = f"{label} {value}" + (f"：{head}" if head else "")
                dim_row['reason'] = (dim_row['reason'] + '；' + bit).lstrip('；')
            else:
                # Legacy documents may expose a standalone leaf without a
                # parent dimension; do not silently discard genuine content.
                rows.append({'band': '·', 'label': label, 'value': value,
                             'trend': '', 'reason': note})
            continue

    return rows or None

from models.race import (
    HorseAnalysis, RaceAnalysis, TopPick, MonteCarloPick, RatingDimension,
    RatingMatrix, DimensionDetail
)


# ──────────────────────────────────────────────
# Horse block splitting (AU format)
# ──────────────────────────────────────────────

# AU format:
#   ### 【No.1】Northern Eyes（檔位：13）
#   ### 【No.7】 Angelic Rise | 騎師: Luke Currie | ...
#   【No.1】Campaldino（檔位：7）
AU_HORSE_HEADER_RE = re.compile(
    r'^(?:###\s*)?【No\.(\d+)】\s*(.+?)(?=\s*(?:\||（|[\(]|$))',
    re.MULTILINE
)

# AU actual format in files: [#1] NORTHERN EYES (Barrier 13)
AU_HORSE_BRACKET_RE = re.compile(
    r'^\[#(\d{1,2})\]\s+([A-Za-z][A-Za-z0-9\s\'\-.&/]+?)(?:\s*\(Barrier|\s*$)',
    re.MULTILINE
)

# Fallback: **[1] HorseName** | Jockey | Weight | Barrier
AU_HORSE_HEADER_ALT_RE = re.compile(
    r'^\*\*\[?(\d{1,2})\]?\s+(.+?)\*\*\s*\|',
    re.MULTILINE
)


def _split_au_horse_blocks(text: str) -> list[tuple[int, str, str]]:
    """Split AU analysis text into individual horse blocks."""
    # Try patterns in order of specificity
    patterns = [
        AU_HORSE_HEADER_RE,
        AU_HORSE_BRACKET_RE,
        AU_HORSE_HEADER_ALT_RE,
    ]
    matches = []
    for pattern in patterns:
        matches = list(pattern.finditer(text))
        if matches:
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
        block_text = text[start:end]
        for marker in ['🏆 Top 3', '🏆 Top 4', '## 🏆', '#### 🏆']:
            idx = block_text.find(marker)
            if idx > 0:
                block_text = block_text[:idx]
                break
        
        blocks.append((horse_num, horse_name, block_text.strip()))
    
    return blocks


# ──────────────────────────────────────────────
# Section extraction helpers  
# ──────────────────────────────────────────────

# Engine type mapping for label extraction
ENGINE_LABELS = {
    'A': '前領均速型',
    'B': '末段爆發型',
    'C': '持續衝刺型',
    'A/B': '混合型',
    'B/C': '混合型',
    'A/C': '混合型',
}


def _extract_engine_type(text: str) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """Extract engine type, label, and full summary from horse analysis block.
    Returns: (engine_type, engine_type_label, engine_distance_summary)
    """
    # Match: 引擎距離：Type A (Grinder/前領均速型)。Sire ...
    # Match: 引擎距離：Type A/B 混合。...
    # Match: 引擎距離：**Type A (領放型)！**
    m = re.search(
        r'引擎距離[：:]\s*\*{0,2}\s*(Type\s*([A-C](?:/[A-C])?)\s*(?:\(([^)]+)\))?[！!]?)\*{0,2}[。.]?\s*(.+?)(?:\n|$)',
        text
    )
    if not m:
        return None, None, None
    
    full_match = m.group(0).strip()
    type_code = m.group(2).strip()  # e.g. 'A', 'B', 'A/B'
    desc = m.group(3)  # e.g. 'Grinder/前領均速型' or '後追型'
    remaining = m.group(4).strip() if m.group(4) else ''
    
    # Determine label from description or fallback to mapping
    label = None
    if desc:
        # Extract Chinese label if present (e.g. 'Grinder/前領均速型' → '前領均速型')
        cn_m = re.search(r'([\u4e00-\u9fff][\u4e00-\u9fff/]*型)', desc)
        if cn_m:
            label = cn_m.group(1)
        else:
            label = desc.strip()
    
    if not label:
        label = ENGINE_LABELS.get(type_code, type_code)
    
    engine_type = f'Type {type_code}'
    # Build summary: engine type + key distance info (clean markdown)
    summary = full_match.replace('- **引擎距離：** ', '').replace('- **引擎距離：**', '').strip()
    summary = re.sub(r'\*{1,2}', '', summary).strip()  # Remove all markdown bold
    summary = re.sub(r'^引擎距離[：:]\s*', '', summary).strip()  # Remove prefix
    if not summary:
        summary = engine_type
    
    return engine_type, label, summary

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
    if end_markers:
        end_pos = len(text)
        for marker in end_markers:
            pos = text.find(marker, start_pos + 10)
            if 0 < pos < end_pos:
                end_pos = pos
        return text[start_pos:end_pos].strip()
    return text[start_pos:].strip()


# ──────────────────────────────────────────────
# AU Horse analysis parsing
# ──────────────────────────────────────────────

def _parse_au_header(header_line: str, block: str) -> dict:
    """Parse AU header info. Supports both:
    - ### 【No.1】Northern Eyes（檔位：13） | 騎師：Anna Roper
    - [#1] NORTHERN EYES (Barrier 13) + Block 2: Horse Profile lines
    """
    result = {}
    
    # Extract jockey: 騎師：Name or Jockey: Name
    jockey_m = re.search(r'(?:騎師|Jockey)[：:]\s*(.+?)(?:\s*/\s*|\s*\||\s*$|\n)', block[:800])
    if jockey_m:
        result['jockey'] = jockey_m.group(1).strip()
    
    # Extract trainer: 練馬師：Name or Trainer: Name
    trainer_m = re.search(r'(?:練馬師|Trainer)[：:]\s*(.+?)(?:\s*\||\s*$|\n)', block[:800])
    if trainer_m:
        result['trainer'] = trainer_m.group(1).strip()
    
    # Extract weight: 負重：58kg or Weight: 58kg
    weight_m = re.search(r'(?:負重|Weight)[：:]\s*(.+?)(?:\s*\||\s*$|\n)', block[:800])
    if weight_m:
        result['weight'] = weight_m.group(1).strip()
    
    # Extract barrier: 檔位：13 or (Barrier 13) or Bar X
    barrier_m = re.search(r'(?:檔位|Barrier|Bar)[：:\s]\s*(\d+)', block[:800])
    if barrier_m:
        result['barrier'] = int(barrier_m.group(1))
    
    return result


_NEW_MATRIX_HEADER_RE = re.compile(
    r'^#####\s+(.+?)[：:]\s*`?([\d.]+)\s*分`?[　\s]+([✅➖❌]+)\s*(\S*)\s*$',
    re.MULTILINE,
)
_NEW_MATRIX_RATIONALE_RE = re.compile(r'\*\*點解[：:]\*\*\s*(.+?)\s*$', re.MULTILINE)


def _parse_new_format_rating_matrix(text: str) -> Optional[RatingMatrix]:
    """Parse the current 🧮 評分矩陣 (7D 數值拆解) report format (shipped 2026-07-01,
    same header shape in both HK and AU renderers): per-dimension header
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


def _parse_au_rating_matrix(text: str) -> Optional[RatingMatrix]:
    """Parse AU 📊 評級矩陣 (8 dimensions)."""
    new_format = _parse_new_format_rating_matrix(text)
    if new_format:
        return new_format
    section = _extract_section(text,
        ['📊 評級矩陣', '**📊 評級矩陣'],
        ['💡 結論', '**💡 結論', '⭐ 最終評級']
    )
    if not section:
        return None
    
    dimensions = []
    # Support both: [✅] and `✅` and `✅✅` wrapped values
    dim_re = re.compile(
        r'-\s*\*{0,2}(.+?)\*{0,2}\s*\[(\w+)\]:\s*[\[`]?(✅✅|✅|➖|❌❌|❌)[\]`]?\s*\|\s*理據[：:]\s*[\[`]?(.*?)[\]`]?\s*$',
        re.MULTILINE
    )
    for m in dim_re.finditer(section):
        dimensions.append(RatingDimension(
            name=m.group(1).strip().strip('*'),
            category=m.group(2).strip(),
            value=m.group(3).strip(),
            rationale=m.group(4).strip()
        ))
    
    base_re = re.search(r'(?:14\.2|基礎)\s*(?:基礎)?評級[：:]\s*[\[`]?([A-DS][+\-]?)[\]`]?', text)
    adj_re = re.search(r'(?:14\.2B|微調)[：:]\s*[\[`]?(.*?)[\]`]?\s*(?:\||$|\n)', text)
    ovr_re = re.search(r'(?:14\.3|覆蓋)[：:]\s*[\[`]?(.*?)[\]`]?(?:\n|$)', text)
    
    return RatingMatrix(
        dimensions=dimensions,
        base_rating=base_re.group(1) if base_re else None,
        adjustment=adj_re.group(1).strip() if adj_re else None,
        override=ovr_re.group(1).strip() if ovr_re else None,
    )


def _parse_au_final_grade(text: str) -> Optional[str]:
    """Extract final grade from AU analysis."""
    patterns = [
        r'⭐\s*最終評級[：:]\s*\*{0,2}\[?`?([A-DS][+\-]?)\]?`?\*{0,2}',
        r'\*\*⭐\s*最終評級[：:]\*\*\s*\*{0,2}\[?`?([A-DS][+\-]?)\]?`?\*{0,2}',
        r'最終評級[：:]\s*\*{0,2}`?([A-DS][+\-]?)`?\*{0,2}',
        # AU header format: ### 【No.1】Lafite ... | 評級: A
        r'評級[：:]\s*\*{0,2}`?([A-DS][+\-]?)`?\*{0,2}',
    ]
    for pat in patterns:
        m = re.search(pat, text)
        if m:
            return m.group(1)
    return None


# ──────────────────────────────────────────────
# Structured score / evidence extraction
#
# Everything below reads numbers the AU engine already computes and writes into
# Race_N_Auto_Analysis.md. Audited 2026-09-02 across 477 horses in 48 races:
# rank, ability_score, confidence_score, advantage and risk were present in
# 477/477 files and reached the dashboard payload 0% of the time -- two
# separate causes. `rank` / `ability_score` were simply never read. `advantage`
# / `risk` WERE read, but only in the inline `競爭優勢: xxx` shape; the
# generator now writes them as `#### 主要優勢` headings, so the regex quietly
# missed and the field became None without an error anywhere.
#
# tests/test_parser_au_structured.py counts file-has vs parsed so the next
# format change fails loudly instead of silently emptying a column.
# ──────────────────────────────────────────────

# ⭐ 最終評級: **B-** | 綜合戰力分: **64.5** | 排名: **1**
AU_SCORELINE_RE = re.compile(
    r'綜合戰力分[：:]\s*\*{0,2}(-?[\d.]+)\*{0,2}\s*\|\s*排名[：:]\s*\*{0,2}(\d+)\*{0,2}')
# **📎 參考分（不直接入六維公式）：** 路程分 60.0、信心分 83.0、備戰 …
# 2026-11-13 起叫「資料覆蓋分」（計嘅係資料錨點數目，唔係預測信心）；舊檔仍然係「信心分」。
AU_CONFIDENCE_RE = re.compile(r'(?:資料覆蓋分|信心分)\s*([\d.]+)')
# - 📶 **數據信心**：5/5 維度有實測數據
AU_EVIDENCE_RE = re.compile(r'數據信心\*{0,2}[：:]\s*(\d+)\s*/\s*(\d+)')
# | 狀態與穩定性 | 72.4 | 35.2% | 25.46 | ✅ |
# Two table shapes, both live in the archive:
#   legacy  | 狀態與穩定性 | 60.1 | 35.2% | 0.03 | ➖ |     ranking weight, percent
#   current | 狀態與穩定性 | 60.1 | 0.3710 | -0.76 | ➖ |    composition coefficient
# EXP-20260902-07 folded the display gains into a single coefficient and dropped
# the `%`; contributions can also be negative now. The old pattern demanded
# `([\d.]+)%` and an unsigned contribution, so from that release on it matched
# nothing, `table` came back empty, and every ranking dimension was flagged
# 「參考·不入排名」 -- the dashboard showed zero scoring dimensions.
AU_DIM_TABLE_ROW_RE = re.compile(
    r'^\|\s*([^|]+?)\s*\|\s*([-+]?[\d.]+)\s*\|\s*([-+]?[\d.]+)\s*(%?)\s*\|'
    r'\s*([-+]?[\d.]+)\s*\|\s*(\S+)\s*\|\s*$',
    re.M)
# ##### 狀態與穩定性：72.4 分　✅ 偏強　（參考·不入排名）
AU_DIM_HEADING_RE = re.compile(
    r'^#{4,6}\s*([^：:\n]+?)[：:]\s*([\d.]+)\s*分\s*(\S+)\s*([^\n（(]*)(（參考[^）]*）)?\s*$',
    re.M)
# "9 場樣本", "共 1 次試閘", "近 4 場", "3 課"
AU_SAMPLE_COUNT_RE = re.compile(r'(\d+)\s*(場|次|課|仗)')
# Career/track records are written as starts:win-place-show -- "生涯背景: 15 : 1-4-3",
# "場地/路線紀錄: 6:0-1-1 | 同程: 5:0-1-2". The leading number IS the sample size,
# and without this two dimensions (官方評分對位, 場地與地況適性) came back with an
# EMPTY sample_counts list -- which a UI would honestly but wrongly render as
# "no evidence" when the horse in fact had 15 career starts behind the judgement.
AU_RECORD_COUNT_RE = re.compile(r'(\d+)\s*:\s*\d+-\d+-\d+')


def _parse_au_scoreline(block: str) -> tuple[Optional[float], Optional[int]]:
    """Read 綜合戰力分 and 排名 off the horse's score line.

    Returns (ability_score, rank). Both live on one line directly under the
    horse heading, which is why neither was ever picked up by the section-based
    extractors.
    """
    m = AU_SCORELINE_RE.search(block)
    if not m:
        return None, None
    try:
        return float(m.group(1)), int(m.group(2))
    except ValueError:
        return None, None


# 市場參考層（D1，2026-10-14）：引擎 `market_reference.horse_line` 出嘅一行，
#   📊 市場參考（最早賽前盤 10-14 00:43 · 去水 · 非模型、唔入評分）: 市場第 1/10
#   · 勝 43.5% · 位 79.3%（3 位） · 推算前三 79.4% · 前四 87.6%
# 純顯示，唔參與 dashboard 任何排序。改格式要兩邊一齊改（test_parsers 有釘）。
AU_MARKET_REF_RE = re.compile(r"^📊 市場參考（(?P<source>[^·）]+?)\s*·[^）]*）:\s*(?P<body>.+)$", re.M)


# 首選早盤分歧（2026-10-27）：引擎 `market_reference.divergence_lines` 第一行，
#   > **📊 市場分歧：🚨 大分歧**（首選 #8 Joliestar 喺最早賽前盤 10-17 04:43排第 5/12，$17.00）
# 純顯示信心提示，唔參與任何排序。改格式要兩邊一齊改（test_market_reference 有釘）。
AU_MARKET_DIVERGENCE_RE = re.compile(
    r"📊 市場分歧：(?P<icon>\S+)\s+(?P<level>[^*]+?)\*\*（首選 #(?P<pick>\d+).*?排第\s*(?P<rank>\d+)/(?P<priced>\d+)")


def _parse_au_market_divergence(text: str) -> Optional[dict]:
    m = AU_MARKET_DIVERGENCE_RE.search(text or "")
    if not m:
        return None
    return {"level": m.group("level").strip(), "icon": m.group("icon"), "top_pick": int(m.group("pick")),
            "market_rank": int(m.group("rank")), "priced": int(m.group("priced"))}


def _parse_au_market_reference(block: str) -> dict:
    out: dict = {}
    m = AU_MARKET_REF_RE.search(block)
    if not m:
        return out
    body = m.group("body")
    out["market_reference_source"] = m.group("source").strip()
    rm = re.search(r"市場第\s*(\d+)/(\d+)", body)
    if rm:
        out["market_rank"] = int(rm.group(1))
        out["market_priced_runners"] = int(rm.group(2))
    for key, pattern in (
        ("market_win_prob", r"勝\s*([\d.]+)%"),
        ("market_place_prob", r"位\s*([\d.]+)%"),
        ("market_top3_prob", r"推算前三\s*([\d.]+)%"),
        ("market_top4_prob", r"前四\s*([\d.]+)%"),
    ):
        pm = re.search(r"(?:^|·)\s*" + pattern, body)
        if pm:
            out[key] = round(float(pm.group(1)) / 100.0, 4)
    pk = re.search(r"位\s*[\d.]+%（(\d+)\s*位）", body)
    if pk:
        out["market_places_paid"] = int(pk.group(1))
    return out


def _parse_au_confidence_score(block: str) -> Optional[float]:
    """信心分 from the 參考分 line. Explicitly NOT part of the six-dimension
    formula -- the file says so -- so it is surfaced as context, not a score."""
    m = AU_CONFIDENCE_RE.search(block)
    if not m:
        return None
    try:
        return float(m.group(1))
    except ValueError:
        return None


def _parse_au_evidence_confidence(block: str) -> tuple[Optional[int], Optional[int]]:
    """數據信心 X/Y -- how many dimensions have measured data."""
    m = AU_EVIDENCE_RE.search(block)
    if not m:
        return None, None
    try:
        return int(m.group(1)), int(m.group(2))
    except ValueError:
        return None, None


def _parse_au_heading_list(block: str, heading: str) -> Optional[str]:
    """Collect the bullet list under a `#### <heading>` section.

    The generator moved 優勢/風險 from inline `競爭優勢: xxx` to heading+bullets
    at some point; both shapes are handled (the inline one by the caller) so an
    older archived meeting still parses.
    """
    m = re.search(
        r'^#{3,6}\s*' + re.escape(heading) + r'\s*$\n((?:\s*[-*]\s+.+\n?)+)',
        block, re.M)
    if not m:
        return None
    items = [re.sub(r'^\s*[-*]\s+', '', ln).strip()
             for ln in m.group(1).strip().split('\n') if ln.strip()]
    items = [i for i in items if i]
    return '\n'.join(items) or None


def _extract_sample_counts(text: str) -> list[str]:
    """Pull the sample sizes a dimension's judgement rests on.

    This is the evidence-thickness signal worth reading. The engine's own
    數據信心 counter is near-constant (93.9% of horses read 5/5 on 2026-09-02),
    but the per-dimension text says things like "L600 環境 9 場" and "共 1 次
    試閘" -- which is what actually separates a well-evidenced 72.4 from a
    thinly-evidenced one.
    """
    seen: list[str] = []

    def add(num: str, unit: str) -> None:
        # "其中 0 次跑入前三" and "重地: 0:0-0-0" are outcomes and empty records,
        # not evidence depth. Counting them would put a "0 次" badge under a
        # judgement that actually rests on ten starts.
        if int(num) <= 0:
            return
        token = f'{num} {unit}'
        if token not in seen:
            seen.append(token)

    for num, unit in AU_SAMPLE_COUNT_RE.findall(text):
        add(num, unit)
    for num in AU_RECORD_COUNT_RE.findall(text):
        add(num, '戰')
    # 狀態與穩定性 states its evidence as the form sequence itself ("近績序列:
    # 4-5-6-6-2") with no counted noun, so it scored 1 次 off the trial line --
    # understating five starts as one. The sequence length is the sample size.
    form = re.search(r'近績序列[：:]\s*([\dxX\-]+)', text)
    if form:
        runs = [p for p in form.group(1).split('-') if p]
        if runs:
            add(str(len(runs)), '戰')
    return seen


def _parse_au_dimension_details(block: str) -> Optional[list[DimensionDetail]]:
    """Merge the weighted summary table with the per-dimension breakdown.

    The table (`#### 🔢 評分總覽`) carries score/weight/contribution but only for
    the dimensions that actually score. The breakdown (`##### <name>：72.4 分`)
    covers those PLUS the two the engine marks 「參考·不入排名」. Dimensions are
    keyed by name and merged so a reference dimension survives with
    ranking_weighted=False rather than being dropped -- the dashboard used to
    show 5 of the 7 the file prints, with nothing saying the other two exist.
    """
    table: dict[str, dict] = {}
    for name, score, weight, pct, contrib, symbol in AU_DIM_TABLE_ROW_RE.findall(block):
        name = name.strip()
        if name in ('維度', ':---') or not name:
            continue
        try:
            row = {
                'score': float(score),
                'contribution': float(contrib),
                'symbol': symbol.strip(),
            }
            # A coefficient is not a percentage; keeping them in one field would
            # render 0.3710 as "0.37%".
            row['weight_pct' if pct else 'coefficient'] = float(weight)
        except ValueError:
            continue
        table[name] = row

    details: list[DimensionDetail] = []
    seen: set[str] = set()
    headings = list(AU_DIM_HEADING_RE.finditer(block))
    for i, m in enumerate(headings):
        name = m.group(1).strip()
        if name in seen:
            continue
        seen.add(name)
        start = m.end()
        end = headings[i + 1].start() if i + 1 < len(headings) else len(block)
        body = block[start:end]
        # Dimension headings are `#####`; the sections that follow the breakdown
        # (`#### 主要優勢`, `#### 主要風險`) are shallower. Without this the LAST
        # dimension in the block swallowed them -- 賽績線 came back with 16
        # evidence lines, six of which were the advantage/risk bullets.
        shallower = re.search(r'^#{1,4}\s', body, re.M)
        if shallower:
            body = body[:shallower.start()]

        verdict_m = re.search(r'\*{0,2}判讀[：:]\*{0,2}\s*(.+?)(?=\n\s*[-*]\s*\*{0,2}(?:數據|判讀)|\n\s*\n|\Z)',
                              body, re.S)
        verdict = ' '.join(verdict_m.group(1).split()) if verdict_m else None

        data_m = re.search(r'[-*]\s*\*{0,2}數據[：:]\*{0,2}\s*(.*?)(?=\n\s*[-*]\s*\*{0,2}(?:判讀|評分構成)|\Z)',
                           body, re.S)
        evidence: list[str] = []
        if data_m:
            for ln in data_m.group(1).strip().split('\n'):
                ln = re.sub(r'^\s*[-*]\s*', '', ln).strip()
                if ln:
                    evidence.append(ln)

        row = table.get(name, {})
        # 「參考·不入排名」 wins over anything the summary table says. Legacy
        # tables do list the reference dimensions with a weight, and loosening
        # the row pattern to accept negative contributions let those rows in --
        # a reference dimension must never carry a ranking weight.
        reference = bool(m.group(5))
        try:
            score = float(m.group(2))
        except ValueError:
            score = row.get('score')
        details.append(DimensionDetail(
            name=name,
            score=score,
            weight_pct=None if reference else row.get('weight_pct'),
            coefficient=None if reference else row.get('coefficient'),
            contribution=row.get('contribution'),
            symbol=(m.group(3) or row.get('symbol') or '').strip() or None,
            category=(m.group(4) or '').strip() or None,
            verdict=verdict,
            evidence=evidence,
            sample_counts=_extract_sample_counts(' '.join(evidence) + ' ' + (verdict or '')),
            ranking_weighted=not reference and name in table,
        ))
    return details or None


def parse_au_horse_block(horse_num: int, horse_name: str, block: str) -> HorseAnalysis:
    """Parse a single AU horse analysis block.
    Supports both:
    - Emoji format: ⏱️ 近績解構 / 🐴 馬匹剖析 / 🧠 核心分析 / 📊 評級矩陣 / 💡 結論
    - Block format: Block 1: Recent Form / Block 2: Horse Profile / Block 3: Core Analysis / Block 4: Rating Matrix / Block 5: Conclusion
    """
    
    header_info = _parse_au_header(block.split('\n')[0], block)
    
    # Try emoji format first, fallback to Block format
    recent_performance = _extract_section(block,
        ['⏱️ 近績解構', '**⏱️ 近績解構', 'Block 1: Recent Form', 'Block 1:'],
        ['🐴 馬匹剖析', '**🐴 馬匹剖析', 'Block 2:', '\n\n[#']
    )
    
    horse_profile = _extract_section(block,
        ['🐴 馬匹剖析', '**🐴 馬匹剖析', 'Block 2: Horse Profile', 'Block 2:'],
        ['🧠 核心分析', '**🧠 核心分析', 'Block 3:', '\n\n[#']
    )
    
    core_analysis = _extract_section(block,
        ['🧠 核心分析推演', '**🧠 核心分析推演', '🧠 核心分析', 'Block 3: Core Analysis', 'Block 3:'],
        ['📊 評級矩陣', '**📊 評級矩陣', 'Block 4:', '\n\n[#']
    )
    
    # Rating matrix — try emoji format first then Block 4
    rating_matrix = _parse_au_rating_matrix(block)
    
    # Final grade — try emoji format then "Overall Rating: X"
    final_grade = _parse_au_final_grade(block)
    if not final_grade:
        grade_m = re.search(r'Overall Rating:\s*([A-DS][+\-]?)', block)
        if grade_m:
            final_grade = grade_m.group(1)
    
    # Conclusion — try emoji format then Block 5
    conclusion = _extract_section(block,
        ['💡 結論', '**💡 結論', 'Block 5: Conclusion', 'Block 5:'],
        ['⭐ 最終評級', '---', '🐴⚡', 'Potential Horse Signals', '====']
    )
    
    advantage = None
    risk = None
    betting_verdict = None
    core_logic = None

    # Extract core_logic from 核心邏輯 pattern anywhere in block
    # Supports: > - **核心邏輯:** text  AND  **核心邏輯:** text
    cl_m = re.search(r'\*{0,2}核心邏輯\*{0,2}[：:]\s*\*{0,2}\s*(.+?)(?:\n|$)', block)
    if cl_m:
        core_logic = cl_m.group(1).strip().rstrip('*').strip()

    # Extract advantage: from 📌 情境標記 or 優勢 or 競爭優勢
    if conclusion:
        adv_m = re.search(r'(?:最大)?競爭優勢[：:]\s*(.+?)(?:\n|$)', conclusion)
        if adv_m:
            advantage = adv_m.group(1).strip()
        risk_m = re.search(r'(?:最大)?(?:失敗|風險)(?:原因)?[：:]\s*(.+?)(?:\n|$)', conclusion)
        if risk_m:
            risk = risk_m.group(1).strip()
    
    # AU-specific: extract advantage from 情境標記 if not found
    if not advantage:
        tag_m = re.search(r'📌\s*情境標記[：:]\s*`?(.+?)`?\s*(?:\n|$)', block)
        if tag_m:
            advantage = tag_m.group(1).strip()
    
    # AU-specific: extract risk from 風險儀表板
    if not risk:
        risk_m = re.search(r'(?:⚠️\s*)?(?:重大)?風險[：:]\s*\*{0,2}(.+?)(?:\n|$)', block)
        if risk_m:
            risk = risk_m.group(1).strip().rstrip('*').strip()

    # The generator writes these as `#### 主要優勢` / `#### 主要風險` headings with
    # a bullet list under them. The inline patterns above never matched that
    # shape, so both fields were None for every AU horse (477/477 files had the
    # sections; 0% reached the payload). Checked after the inline attempts so an
    # older meeting that still uses the inline form keeps its existing value.
    if not advantage:
        advantage = _parse_au_heading_list(block, '主要優勢')
    if not risk:
        risk = _parse_au_heading_list(block, '主要風險')

    # Betting verdict from Block 4
    verdict_m = re.search(r'Betting Verdict:\s*(.+?)(?:\n|$)', block)
    if verdict_m:
        betting_verdict = verdict_m.group(1).strip()

    
    # Recent form — try Chinese format then "Run String:"
    form_m = re.search(r'近績序列[：:]\s*`?(.+?)`?\s*(?:\*\*)?(?:\n|$)', block)
    if not form_m:
        form_m = re.search(r'Run String:\s*(.+?)(?:\n|$)', block)
    recent_form = form_m.group(1).strip() if form_m else None
    
    # Extract jockey from Block 2 if not found in header
    if not header_info.get('jockey'):
        jockey_m = re.search(r'Jockey:\s*(.+?)(?:\s*\(|$|\n)', block)
        if jockey_m:
            header_info['jockey'] = jockey_m.group(1).strip()
    
    # Extract trainer from Block 2 if not found cleanly
    trainer_m = re.search(r'Trainer:\s*(.+?)(?:\s*\(|$|\n)', block)
    if trainer_m:
        header_info['trainer'] = trainer_m.group(1).strip()
    
    # Potential horse signals (with 3-tier level detection)
    uh_section = _extract_section(block,
        ['Potential Horse Signals:', '🐴⚡'],
        ['====', '---', '\n\n[#']
    )
    uh_triggered = False
    uh_reason = None
    uh_level = None
    # Check for negative indicators: 未觸發, None, not triggered
    _uh_negative = ['未觸發', 'None positive', 'None', '沒有觸發', 'not triggered', 'No signal']
    _uh_is_negative = uh_section and any(neg in uh_section for neg in _uh_negative)
    if uh_section and not _uh_is_negative:
        uh_triggered = True
        uh_reason = uh_section.split(':', 1)[-1].strip() if ':' in uh_section else uh_section
        # Detect 3-tier signal level
        if '強力觸發' in uh_section or '🔴' in uh_section or 'STRONG' in uh_section.upper():
            uh_level = 'strong'
        elif '中度觸發' in uh_section or '🟡' in uh_section or 'MODERATE' in uh_section.upper():
            uh_level = 'moderate'
        elif '微弱觸發' in uh_section or '🟢' in uh_section or 'LIGHT' in uh_section.upper():
            uh_level = 'light'
        else:
            uh_level = 'light'  # Default to light if triggered but no level specified
    
    # Engine type extraction from horse_profile or full block
    engine_type, engine_label, engine_summary = _extract_engine_type(block)
    
    # 賽前市場盤：報告出「💰 市場盤（賽前）: 贏 $1.85 / 位 $1.25　（唔入評分）」。
    # 只攞嚟預填 dashboard 個落注格，唔參與任何評分或排序。
    _mw = _mp = None
    _om = re.search(
        r"市場盤（賽前）:\s*(?:贏\s*\$([\d.]+))?\s*/?\s*(?:位\s*\$([\d.]+))?", block)
    if _om:
        for _raw, _which in ((_om.group(1), "w"), (_om.group(2), "p")):
            if not _raw:
                continue
            try:
                _v = float(_raw)
            except ValueError:
                continue
            if 1.0 < _v < 1000.0:
                if _which == "w":
                    _mw = _v
                else:
                    _mp = _v

    market_ref = _parse_au_market_reference(block)

    # 官方讓磅分（RA）：引擎寫「今場官方 rating 為 84.0」。2026-11-02 之前 `rating` 從來冇填，
    # dashboard 冇一處顯示評分。冇評分（處女／進口馬）就留 None。
    _rm = re.search(r"今場官方 rating 為\s*(\d+(?:\.\d+)?)", block)
    official_rating = int(round(float(_rm.group(1)))) if _rm else None

    ability_score, rank = _parse_au_scoreline(block)
    evidence_dims, evidence_total = _parse_au_evidence_confidence(block)

    return HorseAnalysis(
        horse_number=horse_num,
        horse_name=horse_name,
        market_win_odds=_mw,
        market_place_odds=_mp,
        **market_ref,
        ability_score=ability_score,
        rank=rank,
        confidence_score=_parse_au_confidence_score(block),
        evidence_dimensions=evidence_dims,
        evidence_dimensions_total=evidence_total,
        dimension_details=_parse_au_dimension_details(block),
        jockey=header_info.get('jockey'),
        trainer=header_info.get('trainer'),
        weight=header_info.get('weight'),
        barrier=header_info.get('barrier'),
        rating=official_rating,
        recent_form=recent_form,
        horse_profile=horse_profile,
        core_analysis=core_analysis,
        core_logic=core_logic,
        data_readout=_parse_data_readout(block),
        engine_type=engine_type,
        engine_type_label=engine_label,
        engine_distance_summary=engine_summary,
        rating_matrix=rating_matrix,
        final_grade=final_grade,
        conclusion=conclusion,
        advantage=advantage or betting_verdict,
        risk=risk,
        underhorse_triggered=uh_triggered,
        underhorse_level=uh_level,
        underhorse_reason=uh_reason,
        raw_text=block,
    )


# ──────────────────────────────────────────────
# SIP-RR01: Dual-scenario Top 4 extraction
# ──────────────────────────────────────────────

# Matches: 📗 **Good 4 場地 Top 4：**  or  📙 **Soft 5 場地 Top 4：**
SCENARIO_HEADER_RE = re.compile(
    r'(?:📗|📙)\s*\*{0,2}([A-Za-z ]+\d)\s*(?:場地)?\s*Top\s*4[：:]\*{0,2}',
    re.IGNORECASE
)


def _parse_au_scenario_top_picks(text: str) -> Optional[dict]:
    """Parse SIP-RR01 dual-scenario Top 4 blocks from AU verdict section.
    
    Returns dict like {"Good 4": [TopPick, ...], "Soft 5": [TopPick, ...]},
    or None if no dual-scenario blocks found.
    """
    headers = list(SCENARIO_HEADER_RE.finditer(text))
    if len(headers) < 2:
        return None
    
    scenarios = {}
    for i, header in enumerate(headers):
        label = header.group(1).strip()  # e.g. "Good 4", "Soft 5"
        # Block runs from this header to next header (or end)
        block_start = header.end()
        block_end = headers[i + 1].start() if i + 1 < len(headers) else len(text)
        block = text[block_start:block_end]
        
        picks = _parse_au_verdict_picks(block)
        # Tag each pick with its scenario label
        for pick in picks:
            pick.scenario = label
        if picks:
            scenarios[label] = picks
    
    return scenarios if scenarios else None


# ──────────────────────────────────────────────
# Top 3 extraction (AU uses Top 3 not Top 4)
# ──────────────────────────────────────────────

def _parse_au_csv_block(text: str) -> list[TopPick]:
    """Parse CSV data block."""
    csv_match = re.search(r'```csv\s*\n(.+?)```', text, re.DOTALL)
    if not csv_match:
        return []
    
    picks = []
    csv_text = csv_match.group(1).strip()
    reader = csv.DictReader(io.StringIO(csv_text))
    for rank, row in enumerate(reader, 1):
        try:
            horse_number = int(row.get('Horse Number', 0))
            horse_name = row.get('Horse Name', '').strip()
            # Skip invalid rows with missing essential data
            if not horse_number or not horse_name:
                continue
            picks.append(TopPick(
                rank=rank,
                horse_number=horse_number,
                horse_name=horse_name,
                grade=row.get('Grade', '').strip(),
            ))
        except (ValueError, KeyError):
            continue
    return picks


def _parse_au_verdict_picks(text: str) -> list[TopPick]:
    """Parse Top 3/4 from verdict section.
    Handles 3 AU formats:
    1) Block: 🥇 **第一選** ... 馬號及馬名：8 My Phar Lady ... 評級：`A`
    2) Table: | 🥇 | 1 | Campaldino | A+ | 8 | ...
    3) Inline: 🥇 第一名：#2 Skyhook（A-）
    """
    picks = []
    medals = {'🥇': 1, '🥈': 2, '🥉': 3, '🏅': 4}
    rank_labels = {1: '🥇', 2: '🥈', 3: '🥉', 4: '🏅'}
    
    # --- Format 2: Markdown table rows like | 🥇 | 1 | Campaldino | A+ | 8 | ... |
    table_pattern = re.compile(r'\|\s*(🥇|🥈|🥉|🏅)\s*\|\s*(\d+)\s*\|\s*(.+?)\s*\|\s*([A-DS][+\-]?)\s*\|')
    table_matches = table_pattern.findall(text)
    if table_matches:
        for medal_str, num, name, grade in table_matches:
            rank = medals.get(medal_str, 0)
            if rank:
                picks.append(TopPick(
                    rank=rank,
                    rank_label=rank_labels.get(rank, ''),
                    horse_number=int(num),
                    horse_name=name.strip(),
                    grade=grade.strip(),
                ))
        if picks:
            return picks
    
    # --- Format 3: Inline like "🥇 第一名：#2 Skyhook（A-）"
    inline_pattern = re.compile(r'(🥇|🥈|🥉|🏅)\s*第[一二三四]名[：:]\s*#?(\d+)\s+(.+?)[（(]([A-DS][+\-]?(?:\s*Place)?)[）)]')
    inline_matches = inline_pattern.findall(text)
    if inline_matches:
        for medal_str, num, name, grade in inline_matches:
            rank = medals.get(medal_str, 0)
            if rank:
                picks.append(TopPick(
                    rank=rank,
                    rank_label=rank_labels.get(rank, ''),
                    horse_number=int(num),
                    horse_name=name.strip(),
                    grade=grade.strip(),
                ))
        if picks:
            return picks
    
    # --- Format 1: Block format with 🥇 **第一選** ... 馬號及馬名：8 My Phar Lady
    for medal, rank in medals.items():
        idx = text.find(medal)
        if idx < 0:
            continue
        # Get block up to next medal or 500 chars
        end_idx = len(text)
        for other_medal in medals:
            if other_medal == medal:
                continue
            other_idx = text.find(other_medal, idx + 1)
            if 0 < other_idx < end_idx:
                end_idx = other_idx
        block = text[idx:end_idx]
        
        # Extract horse number and name:
        # Supports: "馬號及馬名：8 My Phar Lady", "馬號及馬名：[8] Peyton", "**馬號及馬名:** [8] Peyton"
        hn_m = re.search(r'馬號[及與]?馬名[：:][^\n]*?\[?(\d+)\]?\s+([A-Za-z\u4e00-\u9fff][^\n*]+?)(?:\n|$)', block)
        if not hn_m:
            # English: "8 My Phar Lady" at start of a line
            hn_m = re.search(r'^(\d+)\s+([A-Z][A-Za-z \'-]+?)(?:\n|$)', block, re.MULTILINE)
        if not hn_m:
            continue

        # Extract grade: "`[S+]`", "`A`", "Grade: A", "評級：A"
        grade_m = re.search(r'(?:評級|Grade)[^：:]*[：:]\s*\*{0,2}\s*`?\[?([A-DS][+\-]?)\]?`?', block)
        grade = grade_m.group(1) if grade_m else None

        picks.append(TopPick(
            rank=rank,
            horse_number=int(hn_m.group(1)),
            horse_name=hn_m.group(2).strip().rstrip('*').strip(),
            grade=grade,
        ))
    
    return picks


# ──────────────────────────────────────────────
# Monte Carlo simulation table parser (AU + HKJC)
# ──────────────────────────────────────────────

def _parse_monte_carlo_table(text: str) -> list['MonteCarloPick']:
    """Parse MC table from both AU format (## [第四點五部分]) and HKJC format (#### 📊 Monte Carlo).
    
    Uses header-based column detection to handle multiple table layouts:
    - Old format (no place odds): icon | hnum | name | win% | odds | top3% | top4% | frank | diverg
    - V2 format (with place odds): icon | hnum | name | win% | odds | top3% | place_odds | top4% | frank | diverg
    - HKJC core format: icon | name | win% | CI | odds | top3% | place_odds | top4% | avg_rank | match
    """
    picks = []
    
    # Find MC section — try AU header first, then HKJC header
    mc_section = _extract_section(text,
        ['## [第四點五部分]', '#### 📊 Monte Carlo', '#### 📊 Monte Carlo 概率模擬'],
        ['## [第五部分]', '---\n## ', '\n---\n---']
    )
    if not mc_section:
        return []
    
    lines = mc_section.split('\n')
    
    # Step 1: Find header row and build column map
    col_map = {}
    header_line_idx = -1
    
    # Keywords that identify each column type
    _COL_DETECT = {
        'rank':       ['MC排名', '排名'],
        'hnum':       ['馬號'],
        'name':       ['馬名'],
        'win':        ['勝出', 'MC 勝率'],
        'ci':         ['CI', '95%'],
        'win_odds':   ['MC獨贏', '預測賠率', '獨贏'],
        'top3':       ['三甲', 'Top 3'],
        'place_odds': ['MC位置', '位置賠率'],
        'top4':       ['四甲', 'Top 4'],
        'avg_rank':   ['平均名次', '名次'],
        'frank':      ['法證', '法醫'],
        'match':      ['吻合', '差異'],
    }
    
    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped.startswith('|'):
            continue
        cells = [c.strip() for c in stripped.split('|')]
        cells = [c for c in cells if c]
        
        # Check if this looks like a header row (contains known keywords)
        header_keywords_found = sum(
            1 for cell in cells
            for col_keys in _COL_DETECT.values()
            for kw in col_keys
            if kw in cell
        )
        if header_keywords_found >= 2:
            header_line_idx = i
            for j, cell in enumerate(cells):
                for col_name, keywords in _COL_DETECT.items():
                    if col_name in col_map:
                        continue  # Already assigned — don't overwrite
                    if any(kw in cell for kw in keywords):
                        col_map[col_name] = j
                        break
            break
    
    if header_line_idx < 0:
        return []
    
    # Step 2: Parse data rows
    for line in lines[header_line_idx + 1:]:
        stripped = line.strip()
        if not stripped.startswith('|') or not stripped.endswith('|'):
            continue
        # Skip separator rows
        if '---' in stripped and not any(c.isalpha() for c in stripped.replace('|', '')):
            continue
        
        cells = [c.strip() for c in stripped.split('|')]
        cells = [c for c in cells if c]
        
        if len(cells) < 3:
            continue
        
        def get_cell(key):
            idx = col_map.get(key)
            if idx is not None and idx < len(cells):
                return cells[idx]
            return None
        
        # Horse name
        name = get_cell('name')
        if not name:
            # Fallback: assume column 1 or 2 is name
            name = cells[2] if len(cells) > 2 and col_map.get('hnum') is not None else cells[1] if len(cells) > 1 else None
        if not name or '---' in name or '馬名' in name:
            continue
        
        # Win percentage
        win_str = get_cell('win') or ''
        win_m = re.search(r'([\d.]+)', win_str)
        if not win_m:
            continue
        try:
            win_pct = float(win_m.group(1))
        except ValueError:
            continue
        
        # Horse number
        hnum = get_cell('hnum')
        if hnum in ('—', '-', '', None):
            hnum = None
        
        # Win odds
        odds_str = get_cell('win_odds')
        
        # Place odds (V2 only)
        place_odds_str = get_cell('place_odds')
        
        # Top 3%
        top3_str = get_cell('top3') or ''
        top3_m = re.search(r'([\d.]+)', top3_str)
        top3 = float(top3_m.group(1)) if top3_m else None
        
        # Top 4%
        top4_str = get_cell('top4') or ''
        top4_m = re.search(r'([\d.]+)', top4_str)
        top4 = float(top4_m.group(1)) if top4_m else None
        
        # Forensic rank
        frank = get_cell('frank')
        
        # Divergence / match
        diverg = get_cell('match')
        
        picks.append(MonteCarloPick(
            mc_rank=len(picks) + 1,
            horse_number=hnum,
            horse_name=name,
            win_pct=win_pct,
            predicted_odds=odds_str.strip() if odds_str else None,
            predicted_place_odds=place_odds_str.strip() if place_odds_str else None,
            top3_pct=top3,
            top4_pct=top4,
            forensic_rank=frank.strip() if frank else None,
            divergence=diverg.strip() if diverg else None,
        ))
    
    return picks


def parse_mc_results_json(filepath: str) -> list['MonteCarloPick']:
    """Parse a standalone Race_N_MC_Results.json file produced by mc_simulator.py.
    
    The JSON has a 'results' dict keyed by horse name, each with:
      win_pct, top3_pct, top4_pct, avg_rank, ci_95, predicted_win_odds, predicted_place_odds
    
    Also reads 'power_index_breakdown' for forensic rank info and 'concordance' for divergence.
    """
    import json as _json
    path = Path(filepath)
    if not path.exists():
        return []
    
    try:
        data = _json.loads(path.read_text(encoding='utf-8'))
    except Exception:
        return []
    
    results = data.get('results', {})
    pi_breakdown = data.get('power_index_breakdown', {})
    concordance = data.get('concordance', {})
    # Older MC archives used an integer concordance score instead of the
    # current object schema.  They still contain valid simulation results, so
    # treat the missing rank lists as optional rather than aborting a full
    # dashboard build.
    if not isinstance(concordance, dict):
        concordance = {}
    logic_top4 = concordance.get('logic_top4', [])
    mc_top4 = concordance.get('mc_top4', [])

    if not isinstance(results, dict):
        return []
    if not isinstance(logic_top4, list):
        logic_top4 = []
    if not isinstance(mc_top4, list):
        mc_top4 = []
    
    if not results:
        return []
    
    # Sort by win_pct descending
    valid_results = {
        horse_name: stats
        for horse_name, stats in results.items()
        if isinstance(stats, dict)
    }
    sorted_horses = sorted(valid_results.items(), key=lambda x: x[1].get('win_pct', 0), reverse=True)
    
    picks = []
    for rank, (horse_name, stats) in enumerate(sorted_horses, 1):
        win_pct = stats.get('win_pct', 0)
        top3_pct = stats.get('top3_pct', 0)
        top4_pct = stats.get('top4_pct', 0)
        avg_rank = stats.get('avg_rank', 0)
        
        # Predicted odds — format as "$X.X" for display
        win_odds = stats.get('predicted_win_odds', 0)
        place_odds = stats.get('predicted_place_odds', 0)
        odds_str = f"${win_odds:.1f}" if win_odds and win_odds < 9999 else None
        place_str = f"${place_odds:.1f}" if place_odds and place_odds < 9999 else None
        
        # Forensic rank — derive from logic_top4 position
        forensic_rank = None
        if horse_name in logic_top4:
            f_pos = logic_top4.index(horse_name) + 1
            icons = {1: '🥇', 2: '🥈', 3: '🥉', 4: '🏅'}
            forensic_rank = f"{icons.get(f_pos, '')} #{f_pos}"
        
        # Divergence — compare MC rank vs forensic rank
        divergence = None
        if horse_name in mc_top4 and horse_name in logic_top4:
            mc_pos = mc_top4.index(horse_name) + 1
            f_pos = logic_top4.index(horse_name) + 1
            diff = f_pos - mc_pos
            if diff == 0:
                divergence = "✅ 一致"
            elif diff > 0:
                divergence = f"❌ ⬆️{diff}"
            else:
                divergence = f"❌ ⬇️{abs(diff)}"
        elif horse_name in mc_top4 and horse_name not in logic_top4:
            divergence = "❌ MC Only"
        elif horse_name not in mc_top4 and horse_name in logic_top4:
            divergence = "❌ Logic Only"
        
        # Try to find horse number from pi_breakdown (not always available)
        horse_number = None
        
        picks.append(MonteCarloPick(
            mc_rank=rank,
            horse_number=horse_number,
            horse_name=horse_name,
            win_pct=win_pct,
            predicted_odds=odds_str,
            predicted_place_odds=place_str,
            top3_pct=top3_pct,
            top4_pct=top4_pct,
            forensic_rank=forensic_rank,
            divergence=divergence,
        ))
    
    return picks


# ──────────────────────────────────────────────
# Full race parse
# ──────────────────────────────────────────────

def _parse_au_race_header(text: str) -> dict:
    """Parse AU race specs."""
    info = {}
    
    race_m = re.search(r'Race\s+(\d+)', text, re.IGNORECASE)
    if race_m:
        info['race_number'] = int(race_m.group(1))
    
    dist_m = re.search(r'(\d{3,4})\s*m', text)
    if dist_m:
        info['distance'] = dist_m.group(1) + 'm'
    
    # Try table format first: | 賽事格局 | BM72 讓磅賽 / 1300m / Rosehill Gardens / Soft 6 |
    format_m = re.search(r'\|\s*賽事格局\s*\|\s*([^/]+?)(?:\s*讓磅賽|\s*平磅賽)?\s*/\s*(\d{3,4})\s*m\s*/', text)
    modern_m = re.search(
        r'^\|\s*賽事格局\s*\|\s*Race\s+(\d+)\s*/\s*([^/|\n]*?)\s*/\s*([^|\n]*?)\s*\|',
        text, re.MULTILINE | re.IGNORECASE,
    )
    if modern_m:
        info['race_number'] = int(modern_m.group(1))
        distance = re.fullmatch(r'(\d{3,4})\s*m', modern_m.group(2).strip(), re.IGNORECASE)
        info['distance'] = distance.group(1) + 'm' if distance else None
        race_class = modern_m.group(3).strip()
        info['race_class'] = race_class if race_class not in {'', '—', 'Unknown', 'None'} else None
    elif format_m:
        info['race_class'] = format_m.group(1).strip()
        info['distance'] = format_m.group(2).strip() + 'm'
    else:
        class_m = re.search(r'(?:Class|Grade|Group)\s*[：:]\s*(.+?)(?:\n|$)', text, re.IGNORECASE)
        if not class_m:
            class_m = re.search(r'(BM\d+|G[123]|Listed|Maiden|CL\d|Open|Benchmark)', text, re.IGNORECASE)
        if class_m:
            info['race_class'] = class_m.group(1).strip() if class_m else None
        
    # Extract race name from AU "Race: Venue Race N" line
    race_name_m = re.search(r'Race:\s*(.+?)\s*$', text[:500], re.MULTILINE)
    if not race_name_m:
        # Fallback for MD header: # Race 1 — 1300m | Midway BM72 Handicap | Rosehill Gardens
        race_name_m = re.search(r'^#\s*Race\s*\d+\s*(?:—|-|\|)[^\|]+\|\s*([^\|]+)\s*\|', text, re.MULTILINE)
    if race_name_m:
        info['race_name'] = race_name_m.group(1).strip()
    
    table_going = re.search(r'^\|\s*場地狀況\s*\|\s*([^|\n]*?)\s*\|', text, re.MULTILINE)
    if table_going:
        value = table_going.group(1).strip()
        if value not in {'', '—', 'Unknown', 'None'}:
            info['going'] = value
    else:
        going_m = re.search(r'(?:預測掛牌|Track Condition|Going)[：:]\s*(.+?)(?:\n|$)', text, re.IGNORECASE)
        if going_m:
            info['going'] = going_m.group(1).strip()
    
    return info


def _attach_au_run_style(horses, analysis_path: Path):
    """Copy the engine's display-only prediction; never infer a style here."""
    if not analysis_path.name.endswith("_Auto_Analysis.md"):
        return
    logic_path = analysis_path.with_name(analysis_path.name.replace("_Auto_Analysis.md", "_Logic.json"))
    try:
        payload = json.loads(logic_path.read_text(encoding="utf-8"))
        entries = payload["horses"]
        if not isinstance(entries, dict):
            return
    except (OSError, ValueError, KeyError, TypeError):
        return
    for horse in horses:
        entry = entries.get(str(horse.horse_number))
        if not isinstance(entry, dict) or str(entry.get("horse_name", "")).casefold().strip() != horse.horse_name.casefold().strip():
            continue
        auto = entry.get("python_auto")
        rows = auto.get("data_readout") if isinstance(auto, dict) else None
        if not isinstance(rows, list):
            continue
        for row in rows:
            if isinstance(row, dict) and row.get("label") == "預測跑法" and isinstance(row.get("value"), str) and row["value"].strip():
                horse.run_style_outlook = {"source": "au", "label": row["value"].strip(),
                                           "consistency": row.get("trend") if isinstance(row.get("trend"), str) else ""}
                break


_REPO = Path(__file__).resolve().parents[3]
_SHARED_SCRIPTS = _REPO / ".agents" / "skills" / "shared_racing" / "scripts"


def _apply_au_model_blend(horses, top_picks, folder: Path, race_number: int):
    """有效混合收據（`blend_receipt.official`）→ 頁面名次、分數、grade、top picks、chip 跟混合。

    冇收據、收據過期／壞咗、報告分數同收據純引擎分唔夾 → 原封不動回傳 (None, top_picks)。
    原有模型分同名次留喺 `engine_ability_score`／`engine_rank`；報告內文（判語、觀察名單）係純引擎。
    """
    import sys
    if str(_SHARED_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(_SHARED_SCRIPTS))
    import blend_receipt
    if not race_number or not blend_receipt.has_receipts(folder):
        return None, top_picks
    official = blend_receipt.official(folder, race_number)
    board = blend_receipt.board(folder, race_number, official) if official else None
    if not board or not horses:
        return None, top_picks
    for horse in horses:
        n = str(horse.horse_number)
        if n not in board:
            return None, top_picks
        if n in official.engine and (horse.ability_score is None
                                     or abs(float(horse.ability_score) - official.engine[n]) > 0.0501):
            return None, top_picks          # 報告（一位小數）同收據唔係同一版純引擎分
    for horse in horses:
        n, got = str(horse.horse_number), board[str(horse.horse_number)]
        horse.engine_ability_score, horse.engine_rank = horse.ability_score, horse.rank
        horse.rank = got["rank"]
        if n not in official.score:
            continue
        delta = official.delta[n]
        horse.ability_score = round(official.score[n], 1)     # 同報告一樣一位小數
        horse.final_grade = got["grade"]
        if isinstance(horse.score_overlays, dict):
            overlays = list(horse.score_overlays.get("overlays") or [])
            overlays.append({"key": "model_blend", "label": "新模型（試上線・forward 監察中）",
                             "dimension": "總分", "value": round(delta, 4)})
            horse.score_overlays = {**horse.score_overlays, "overlays": overlays, "ability_score": horse.ability_score}
        tone = "note" if abs(delta) < 0.5 else "good" if delta > 0 else "bad"
        tags = {k: list(v) for k, v in ((horse.analysis_summary or {}).get("tags") or {}).items() if isinstance(v, list)}
        tags.setdefault(tone, []).insert(0, {
            "label": f"新模型 {delta:+.1f} 分・試上線",
            "why": f"新模型（試上線・forward 監察中）：賽前估頭馬機率 {official.p[n]:.1%}，同原有模型分合併後呢匹加減 "
                   f"{delta:+.2f} 分（全場加埋係零）。原有模型分 {official.engine[n]:.2f}、名次 {horse.engine_rank or '-'}；"
                   "報告內文係原有模型分析。",
            "scored": True, "impact": delta})
        horse.analysis_summary = {**(horse.analysis_summary or {}), "tags": tags}
    horses.sort(key=lambda h: (h.rank or 999, h.horse_number))
    if top_picks:
        old = {p.horse_number: p for p in top_picks}
        labels = {1: '🥇', 2: '🥈', 3: '🥉', 4: '🏅'}
        ordered = sorted(board, key=lambda k: board[k]["rank"])[:len(top_picks)]
        by_number = {h.horse_number: h for h in horses}
        top_picks = [TopPick(rank=i, rank_label=labels.get(i, ''), horse_number=int(k),
                             horse_name=(by_number.get(int(k)).horse_name if by_number.get(int(k)) else board[k]["name"]),
                             grade=board[k]["grade"],
                             checkmarks=old[int(k)].checkmarks if int(k) in old else None,
                             core_rationale=old[int(k)].core_rationale if int(k) in old else None,
                             max_risk=old[int(k)].max_risk if int(k) in old else None)
                     for i, k in enumerate(ordered, 1)]
    return {"label": blend_receipt.CHIP, "tooltip": blend_receipt.TOOLTIP, "experiment": "EXP-20261224-61",
            "receipt_sha256": official.receipt_sha256}, top_picks


def parse_au_analysis(filepath: str, race_date: Optional[str] = None) -> Optional[RaceAnalysis]:
    """Parse a complete AU Racing Analysis.txt file."""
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
    
    time_metadata, text = read_time_metadata(text)
    overlay_metadata, text = read_overlay_metadata(text)
    tag_metadata, text = read_tag_metadata(text)
    dimension_registry, text = read_registry_metadata(text)

    race_num_m = re.search(r'Race\s+(\d+)', path.name, re.IGNORECASE)
    race_number = int(race_num_m.group(1)) if race_num_m else 0
    
    header_info = _parse_au_race_header(text)
    if not race_number and 'race_number' in header_info:
        race_number = header_info['race_number']
    
    # Parse horse blocks
    horse_blocks = _split_au_horse_blocks(text)
    horses = []
    last_horse_end = 0
    for h_num, h_name, h_block in horse_blocks:
        horse = parse_au_horse_block(h_num, h_name, h_block)
        horse.raw_text = h_block.strip()  # Store full analysis text
        horses.append(horse)
        # Track where in the original text the last horse block ends
        idx = text.rfind(h_block[:50])
        if idx >= 0:
            last_horse_end = max(last_horse_end, idx + len(h_block))
    
    _attach_au_run_style(horses, path)

    # Top picks
    top_picks = _parse_au_csv_block(text)
    if not top_picks:
        verdict = _extract_section(text,
            ['🏆 全場最終決策', '🏆 Top 3', '🏆 Top 4', '[第三部分]',
             'Top 4 位置精選', 'Top 3 位置精選', 'Top 4 精選排名', '精選排名'],
            ['[第四部分]', '🔒 COMPLIANCE', '```csv']
        )
        if verdict:
            top_picks = _parse_au_verdict_picks(verdict)
        # Fallback: search text AFTER the last horse block only
        if not top_picks and last_horse_end > 0:
            after_horses = text[last_horse_end:]
            top_picks = _parse_au_verdict_picks(after_horses)
    
    # SIP-RR01: Dual-scenario Top 4 (Good 4 / Soft 5 blocks)
    after_horses_text = text[last_horse_end:] if last_horse_end > 0 else text
    scenario_top_picks = _parse_au_scenario_top_picks(after_horses_text)

    # Monte Carlo simulation table
    monte_carlo = _parse_monte_carlo_table(text)

    # Battlefield overview (戰場全景) — AU format: ## [第一部分] 🗺️ 戰場全景
    battlefield = _extract_section(text,
        ['## [第一部分]', '[第一部分]', '🗺️ 戰場全景', '## 第一部分'],
        ['## [第二部分]', '###', '\n\n---\n', '#### ']
    )

    if time_metadata:
        for horse in horses:
            captured = (time_metadata.get("horses") or {}).get(str(horse.horse_number)) or {}
            clean = lambda value: re.sub(r"[^a-z0-9]", "", re.sub(r"\([^)]*\)", "", str(value or "").lower()))
            if clean(captured.get("name")) == clean(horse.horse_name):
                horse.full_time_speed = captured.get("detail")
    if overlay_metadata:
        clean_name = lambda value: re.sub(r"[^a-z0-9]", "", re.sub(r"\([^)]*\)", "", str(value or "").lower()))
        for horse in horses:
            captured = (overlay_metadata.get("horses") or {}).get(str(horse.horse_number)) or {}
            if captured and clean_name(captured.get("name")) == clean_name(horse.horse_name):
                horse.score_overlays = {k: captured.get(k) for k in ("pure_7d_score", "ability_score", "overlays", "trip_change")}
    if tag_metadata:
        # 同 HKJC 一樣經 analysis_summary.tags 畫 chip（renderTagChips）；名對唔上就唔掛，免得掛錯馬。
        clean_name = lambda value: re.sub(r"[^a-z0-9]", "", re.sub(r"\([^)]*\)", "", str(value or "").lower()))
        for horse in horses:
            captured = (tag_metadata.get("horses") or {}).get(str(horse.horse_number)) or {}
            tags = captured.get("tags")
            if captured and isinstance(tags, dict) and clean_name(captured.get("name")) == clean_name(horse.horse_name):
                horse.analysis_summary = {**(horse.analysis_summary or {}), "tags": tags}
    # 混合排名（D11 試上線；收據式 K187）：有效收據 → 名次／分數／grade／chip 跟混合；內文照純引擎
    from services.race_snapshot import card_scores_version
    score_version = card_scores_version(        # 混合套用之前計：版本身份係原有模型原始分
        [(h.horse_number, h.ability_score, (h.score_overlays or {}).get("ability_score")) for h in horses], "au")
    model_blend = None
    try:
        model_blend, top_picks = _apply_au_model_blend(horses, top_picks, path.parent, race_number)
    except Exception as exc:  # noqa: BLE001 — 套唔到 = 照原有模型，唔可以令解析失敗
        print(f"   ⚠️ 混合排名略過：{type(exc).__name__}: {exc}")
    market_divergence = _parse_au_market_divergence(text)
    if model_blend and market_divergence and top_picks and str(market_divergence.get("top_pick")) != str(top_picks[0].horse_number):
        market_divergence = None      # 報告講嘅係原有模型首選；混合換咗首選就唔好同頁講兩匹
    # 校準機率（shadow · 未入分）：同判決尺同一條公式；條件唔符合就唔掛（見 model_prob_display）
    try:
        from services.model_prob_display import attach as _attach_prob
        _attach_prob(horses, path.parent / f"Race_{race_number}_Auto_Scoring.csv", "au", race_date=race_date)
    except Exception as exc:  # noqa: BLE001 — 純顯示，唔可以令解析失敗
        print(f"   ⚠️ 機率顯示略過：{type(exc).__name__}: {exc}")
    return RaceAnalysis(
        full_time_speed=time_metadata.get("race") if time_metadata else None,
        race_number=race_number,
        dimension_registry=dimension_registry,
        distance=header_info.get('distance'),
        race_class=header_info.get('race_class'),
        going=header_info.get('going'),
        race_name=header_info.get('race_name'),
        horses=horses,
        top_picks=top_picks,
        scenario_top_picks=scenario_top_picks,
        monte_carlo_simulation=monte_carlo if monte_carlo else None,
        battlefield_overview=battlefield,
        market_divergence=market_divergence,
        confidence_notice=confidence_notice(header_info.get('going')),
        model_blend=model_blend,
        score_version=score_version,
        analysis_type='auto' if path.name.endswith("_Auto_Analysis.md") else 'classic',
    )
