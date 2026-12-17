"""Landing page accessibility regression tests (issue #127)."""

import re
from pathlib import Path

LANDING = Path(__file__).resolve().parents[1] / "mcp_server" / "landing.html"


def _html() -> str:
    return LANDING.read_text(encoding="utf-8")


def test_every_copy_button_has_a_distinct_aria_label():
    html = _html()
    copy_buttons = re.findall(r'<button[^>]*data-copy="[^"]+"[^>]*>Copy</button>', html)
    assert copy_buttons, "expected Copy buttons on the landing page"
    labels = []
    for button in copy_buttons:
        match = re.search(r'aria-label="([^"]+)"', button)
        assert match, f"Copy button without aria-label: {button}"
        labels.append(match.group(1))
    assert len(labels) == len(set(labels)), f"duplicate Copy aria-labels: {labels}"


def test_tabs_are_wired_to_tabpanels():
    html = _html()
    tabs = re.findall(r'role="tab"[^>]*id="(tab-[^"]+)"[^>]*aria-controls="(pane-[^"]+)"', html)
    assert tabs, "expected ARIA tabs on the landing page"
    for tab_id, pane_id in tabs:
        assert f'id="{pane_id}" role="tabpanel" aria-labelledby="{tab_id}"' in html


def test_tools_table_has_caption_and_headers_and_status_is_separate():
    html = _html()
    assert "<caption>" in html
    assert '<th scope="col">Tool</th>' in html
    assert '<h3 id="verdict" role="status">' not in html
    assert 'id="verdict-status" role="status"' in html
