"""Official HKJC finishing positions, including Chinese dead heats."""
import re


def result_position(pos):
    match = re.fullmatch(r"(\d+)(?:\s+平頭馬)?", str(pos or "").strip())
    return int(match.group(1)) if match and int(match.group(1)) >= 1 else None
