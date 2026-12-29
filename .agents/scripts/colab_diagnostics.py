"""Redact Colab error details before storing, truncating or displaying them."""
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills'))
from shared_wong_choi.run_log import HIDDEN, redact as redact_secrets, redact_all


_AUTH_NAME = r"auth(?:orization|user)?|(?:oauth[_-]?)?code(?:_verifier)?|client_secret|[\w-]{0,64}token"
_URL = re.compile(r"""(?ix)
    \b(?:https?|wss?|socks[45]?)(?:://|%(?:25)?3a(?:%(?:25)?2f){2})[^\s"<>]+?
    (?=[,;&?][\w-]+[=:]["'\s] | [\s"<>] | $)
    """)


def redact(text):
    # Hide a complete proxy URL (including its query) before masking token values.
    # Leave adjacent field names in place so a quoted or spaced value is masked too.
    text = redact_secrets(_URL.sub(HIDDEN, text))
    return re.sub(rf"""(?ix)
        (?P<status>\b(?:error|status|exit)\s+code\s*[=:]\s*[0-9]{{1,3}}(?=[\s,;]|$))
        | (?P<name> (?:\b(?:{_AUTH_NAME})
            ["']? (?:\s*[=:]\s* | %(?:25)?3d | \\u003d | \s*,\s*b? ))
          | (?:--(?:{_AUTH_NAME})\s+) )
        (?: "(?:\\.|[^"\\\r\n])*" | '[^'\r\n]*' | [^\s&;,]+ )
        """, lambda m: m['status'] or m['name'] + HIDDEN, text)


def redact_errors(value, *, in_error=False):
    if isinstance(value, str) and in_error:
        return redact(value)
    if isinstance(value, list):
        return [HIDDEN if in_error and i and isinstance(value[i - 1], str)
                and re.fullmatch(rf"--(?:{_AUTH_NAME})", value[i - 1], re.I)
                else redact_errors(item, in_error=in_error) for i, item in enumerate(value)]
    if not isinstance(value, dict):
        return value
    result = {}
    for key, item in value.items():
        if in_error and re.fullmatch(_AUTH_NAME, key, re.I):
            result[key] = HIDDEN
            continue
        diagnostic = in_error or key in ('error', 'errors', 'problem', 'reason') or key.endswith('_error')
        if key == 'text' and value.get('status') in ('waiting', 'error'):
            diagnostic = True
        if key == 'judge_text' and isinstance(item, str):
            if isinstance(value.get('judge'), dict) and value['judge'].get('status') in ('waiting', 'error'):
                diagnostic = True
            else:
                output, sep, err = item.partition('\n--- stderr\n')
                item = output + sep + redact(err) if sep else output
        item = redact_errors(item, in_error=diagnostic)
        result[key] = redact_all(item) if diagnostic and not in_error and isinstance(item, (dict, list)) else item
    return result
