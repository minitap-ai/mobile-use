import io
from pathlib import Path

from minitap.mobile_use.utils.file import load_jsonc, strip_json_comments


def _load(text: str) -> dict:
    return load_jsonc(io.StringIO(text))


def test_double_slash_inside_string_is_preserved():
    assert _load('{"url": "https://example.com/v1"}') == {"url": "https://example.com/v1"}


def test_block_comment_inside_string_is_preserved():
    assert _load('{"k": "a/*b*/c"}') == {"k": "a/*b*/c"}


def test_escaped_quote_before_double_slash_inside_string():
    assert _load(r'{"k": "say \"//not a comment\""}') == {"k": 'say "//not a comment"'}


def test_escaped_backslash_before_closing_quote_then_real_comment():
    assert _load('{"k": "path\\\\" // real comment\n}') == {"k": "path\\"}


def test_block_open_inside_line_comment_does_not_start_block():
    text = '{\n// start /* not a block comment\n"key": "val" // end */\n}'
    assert _load(text) == {"key": "val"}


def test_real_comments_are_stripped():
    text = '{\n  // line\n  "a": 1, /* block\n spanning */ "b": 2 // trailing\n}'
    assert _load(text) == {"a": 1, "b": 2}


def test_strip_json_comments_keeps_strings_verbatim():
    assert strip_json_comments('"http://x" // c') == '"http://x" '


def test_default_llm_config_parses():
    path = Path(__file__).parents[2] / "llm-config.defaults.jsonc"
    with open(path) as f:
        assert isinstance(load_jsonc(f), dict)
