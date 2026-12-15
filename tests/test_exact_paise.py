"""#47: rupee amounts must become paise without float truncation."""
import pytest

from apps.api.money_types import MoneyError, to_paise


@pytest.mark.parametrize("rupees, paise", [
    ("64.35", 6435), ("4.35", 435), ("100.00", 10000), ("1,299.50", 129950),
    (64.35, 6435), (2000, 200000), ("0.005", 1),
])
def test_known_values(rupees, paise):
    assert to_paise(rupees) == paise


def test_every_two_decimal_price_is_exact():
    # The sweep from the report: int(x * 100) got 8,887 of these wrong.
    for p in range(5000, 200000):
        assert to_paise(f"{p // 100}.{p % 100:02d}") == p
        assert to_paise(p / 100) == p


@pytest.mark.parametrize("bad", ["nan", "inf", "abc"])
def test_rejects_non_amounts(bad):
    with pytest.raises(MoneyError):
        to_paise(bad)


@pytest.mark.parametrize("text, paise", [
    ("Price: Rs 64.35", 6435), ("₹1,299.50", 129950), ("INR 100.00", 10000),
])
def test_observed_price_is_exact(text, paise):
    from apps.api.discovery.pipeline import _extract_price_from_text
    got = _extract_price_from_text(text)
    assert got["price_paise"] == paise
    assert got["price_source_verified"] is True


def test_observed_price_sweep():
    from apps.api.discovery.pipeline import _extract_price_from_text
    for p in range(5000, 200000, 7):
        assert _extract_price_from_text(f"Rs {p // 100}.{p % 100:02d}")["price_paise"] == p
