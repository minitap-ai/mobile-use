import json

from minitap.mobile_use.utils.ui_hierarchy import format_ui_hierarchy


def test_hierarchy_keeps_literal_false_text_but_drops_boolean_defaults():
    hierarchy = [
        {
            "text": "false",
            "content-desc": "false",
            "label": "false",
            "value": "false",
            "clickable": "false",
            "focused": "false",
            "children": [
                {
                    "text": "false",
                    "enabled": "false",
                    "accessibilityText": "false",
                    "content-desc": "false",
                },
                {"text": "", "selected": "true"},
            ],
        }
    ]

    compact = json.loads(format_ui_hierarchy(hierarchy))

    assert compact == [
        {
            "text": "false",
            "content-desc": "false",
            "label": "false",
            "value": "false",
            "children": [
                {"text": "false", "content-desc": "false"},
                {"selected": "true"},
            ],
        }
    ]
