#!/usr/bin/env python3
"""Build a local-only, redacted review pack; never invokes a model."""
import argparse
import json
import os
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills/shared_wong_choi'))
import review_ai as ai

DOMAINS = ('au', 'hkjc', 'nba', 'tennis')
SECRET_KEY = re.compile(r'(?:password|passwd|secret|token|api.?key|credential|authorization|cookie|account|username|email|帳號|密碼)', re.I)
PATTERNS = [
    re.compile(r'(?i)\b(?:bearer\s+|sk-|ghp_|github_pat_|AIza)[A-Za-z0-9_./+\-=]{8,}'),
    re.compile(r'(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b'),
    re.compile(r'(?<![\w:])(?:/Users/|/home/|/private/|/Volumes/|/tmp/|~/)[^\s"\'<>，。；,]*'),
    re.compile(r'(?i)\b(?:token|password|passwd|api[_-]?key|secret|account|username)\s*[:=]\s*[^\s,;]+'),
]

def redact(obj, counts):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if SECRET_KEY.search(str(k)):
                out[k] = '[REDACTED]'; counts['sensitive_fields'] += 1
            else:
                out[k] = redact(v, counts)
        return out
    if isinstance(obj, list):
        return [redact(v, counts) for v in obj]
    if isinstance(obj, str):
        for pat in PATTERNS:
            obj, n = pat.subn('[REDACTED]', obj); counts['patterns'] += n
    return obj

def build(root, output):
    stats = {}
    fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as out:
        for domain in DOMAINS:
            folder = root / domain
            paths = sorted(folder.glob('????-??-??.ai.json'), reverse=True)
            selected = []
            for ap in paths:
                day = ap.name[:10]
                try:
                    date.fromisoformat(day)
                    with ap.open(encoding='utf-8') as f: original = json.load(f)
                    if original.get('status') != 'ok' or not original.get('writer') or 'python' in original['writer'].lower(): continue
                    with (folder / (day + '.json')).open(encoding='utf-8') as f: review = json.load(f)
                    if not isinstance(review, dict): continue
                except (OSError, ValueError, TypeError):
                    continue
                counts = {'sensitive_fields': 0, 'patterns': 0}
                safe = redact(review, counts)
                raw = json.dumps(safe, ensure_ascii=False, indent=1)
                text = raw[:55000]  # review_ai._run_colab_writer uses characters, not bytes
                prompt = ai.GEMINI_TASK.format(domain_zh=ai.DOMAIN_ZH[domain], review_json='review.json（見下方）', max_hyp=ai.MAX_HYP)
                row = {'domain': domain, 'date': day, 'review': text, 'prompt': prompt,
                       'reduction': {'rule': 'first 55000 characters', 'original_chars': len(raw), 'kept_chars': len(text), 'redactions': counts}}
                out.write(json.dumps(row, ensure_ascii=False) + '\n')
                selected.append(day)
                if len(selected) == 7: break
            stats[domain] = selected
    return stats

def main():
    p = argparse.ArgumentParser(); p.add_argument('--root', type=Path, default=Path.home() / 'WongChoiData/WongChoiControl/reviews'); p.add_argument('--output', required=True, type=Path)
    a = p.parse_args(); print(json.dumps(build(a.root, a.output), ensure_ascii=False))
if __name__ == '__main__': main()
