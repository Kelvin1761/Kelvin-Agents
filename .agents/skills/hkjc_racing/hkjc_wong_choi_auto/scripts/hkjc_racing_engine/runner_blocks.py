"""Split runner records and identify ambiguous horse numbers."""
import re


def runner_blocks(text):
    blocks, duplicates = {}, set()
    for block in re.split(r'\n(?=馬號:\s*\d+\b)', str(text or '')):
        match = re.match(r'\s*馬號:\s*(\d+)\b', block)
        if not match:
            continue
        number = int(match.group(1))
        if number in blocks:
            duplicates.add(number)
        else:
            blocks[number] = block
    return blocks, duplicates
