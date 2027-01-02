"""Accessibility checks for the standalone merchant review page."""

import re
from pathlib import Path

PAGE = (Path(__file__).resolve().parents[2] / "mcp_server" / "review.html").read_text(
    encoding="utf-8"
)


def test_review_decisions_have_order_context_and_a_focus_target():
    label = re.search(r"""setAttribute\(\s*['"]aria-label['"],\s*(.+?)\)""", PAGE)
    assert label
    for field in ("label", "items", "amount", "r.id"):
        assert field in label[1]
    status = re.search(r'<aside\b[^>]*id="status"[^>]*>', PAGE)
    assert status and 'role="status"' in status[0] and 'tabindex="-1"' in status[0]
    assert re.search(r"""if\s*\(update\)\s*\$\(['"]#status['"]\)\.focus\(\)""", PAGE)


def test_reviewer_input_border_contrasts_with_white():
    border = re.search(r"input\{border:1px solid #([0-9a-fA-F]{6});", PAGE)
    assert border, "Expected a visible reviewer input border"
    rgb = bytes.fromhex(border[1])

    def linear(value):
        s = value / 255
        return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4

    luminance = 0.2126 * linear(rgb[0]) + 0.7152 * linear(rgb[1]) + 0.0722 * linear(rgb[2])
    assert 1.05 / (luminance + 0.05) >= 3


def test_review_page_explains_an_unreachable_merchant():
    assert "Could not reach sellable-merchant. Check that it is still running, then refresh." in PAGE
    # Only the failed fetch gets the new text; a refused decision keeps its own message.
    assert "Could not complete request" in PAGE
    assert "Review token rejected." in PAGE
