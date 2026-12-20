"""Synthetic-only section geometry adapter; no scoring or source attestation."""
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / 'docs/experiments/patches/au_mobile_sectionals'))
sys.path.insert(0, str(REPO / '.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts'))
from rq_split_quality import row_quality, safe_seconds
from hkjc_racing_engine.last200 import valid_sub200


def intervals(horse):
    """Return actual cumulative geometry and m/s; no fabricated first 200m."""
    if not row_quality(horse)['valid']:
        return None
    sections = horse.findall('./Sections/SectionSummary')
    last = 0.0
    out = []
    for section in sections:
        end = float(section.attrib['CumulatedDistance'])
        seconds = safe_seconds(section.find('SectionTime').attrib['Time'])
        out.append({'start_m': last, 'end_m': end, 'length_m': end-last,
                    'seconds': seconds, 'speed_m_per_s': (end-last)/seconds})
        last = end
    return out


def tail_consistency(parts, independent_400_seconds):
    """HK's 0.02-second check only if independently provided 400m total exists."""
    if not parts or len(parts) < 2 or independent_400_seconds is None:
        return 'unknown'
    a, b = parts[-2:]
    if a['length_m'] != 200 or b['length_m'] != 200 or a['end_m'] != b['start_m']:
        return 'unknown'
    checked = valid_sub200({'sub200': [a['seconds'], b['seconds']], 'time': independent_400_seconds})
    return 'consistent' if checked else 'inconsistent'
