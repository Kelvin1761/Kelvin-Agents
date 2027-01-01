"""Offline adaptation of ~/wt/logs/nbaadv/offparse.py. Retain its old/new header repair."""

from collections import defaultdict
from datetime import datetime
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from nba_official_recheck import measure as m
from nba_tipmoney_20270101.market import opp


def fix(words):
    by = defaultdict(list)
    for w in words:
        by[round(w["top"])].append(w)
    out = []
    for line in by.values():
        line.sort(key=lambda w: w["x0"])
        tokens = [w["text"] for w in line]
        if tokens[0] == "Page" and "of" in tokens:
            continue
        if tokens == "Game Date Game Time Matchup Team Player Name Current Status Reason".split():
            line = [dict(line[i], text=c) for i, c in zip((0, 2, 4, 5, 6, 8, 10), m.COLUMNS)]
        out.extend(line)
    return out


def parse(path):
    import pdfplumber

    day, slot = path.stem.split("_")
    if slot != "05PM" or not opp.us_day_ok(day):
        raise ValueError("unexpected report slot or date")
    expected = datetime.fromisoformat(day).strftime("%m/%d/%y 05:00 PM")
    with pdfplumber.open(path) as pdf:
        title = pdf.pages[0].extract_text().splitlines()[0]
        if re.sub(r"\s+", " ", title).strip() != "Injury Report: " + expected:
            raise ValueError(f"PDF title and filename disagree: {path.name} {title}")
        rows = m.parse_words([fix(page.extract_words()) for page in pdf.pages])
    us = datetime.fromisoformat(day).strftime("%m/%d/%Y")
    return dict(
        date=day,
        slot=slot,
        err=None,
        n=len(rows),
        noteam=sum(not r["team"] for r in rows),
        rows=[r for r in rows if r["game_date"] == us],
    )


if __name__ == "__main__":
    from tempfile import NamedTemporaryFile

    folder, target = map(Path, sys.argv[1:])
    # No downloads, and no reader ever sees a partially parsed JSONL file.
    with NamedTemporaryFile("w", dir=target.parent, delete=False) as tmp:
        for p in sorted(folder.glob("*_05PM.pdf")):
            day = p.stem[:10]
            if day >= "2026-10-20" and opp.us_day_ok(day):
                print(json.dumps(parse(p)), file=tmp)
    Path(tmp.name).replace(target)
