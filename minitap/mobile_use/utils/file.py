import json
import re
from typing import IO

# Single pass: string literals are matched first (and kept), so comment markers
# inside strings are left alone. Anything else matching is a comment and dropped.
_JSONC_TOKEN = re.compile(
    r'("(?:\\.|[^"\\])*")|//[^\r\n]*|/\*.*?\*/',
    re.DOTALL,
)


def strip_json_comments(text: str) -> str:
    return _JSONC_TOKEN.sub(lambda m: m.group(1) or "", text)


def load_jsonc(file: IO) -> dict:
    return json.loads(strip_json_comments(file.read()))
