"""Canonical ISO 4217 currency validation and minor-unit precision table.

Kept inside ``apps.api.gateway`` so both the standalone gateway / MCP bundle
and the FastAPI server share a single source of truth with zero external
dependencies.
"""
from __future__ import annotations

MINOR_DIGITS: dict[str, int] = {
    # ISO 4217 currencies with zero minor units.
    **dict.fromkeys(
        (
            "BIF", "CLP", "DJF", "GNF", "ISK", "JPY", "KMF", "KRW",
            "PYG", "RWF", "UGX", "UYI", "VND", "VUV", "XAF", "XOF", "XPF",
        ),
        0,
    ),
    # ISO 4217 currencies with three minor units.
    **dict.fromkeys(("BHD", "IQD", "JOD", "KWD", "LYD", "OMR", "TND"), 3),
}

# Active ISO 4217 currency codes accepted on the money path (strict uppercase).
ISO_4217_CURRENCIES: frozenset[str] = frozenset(MINOR_DIGITS.keys()) | frozenset(
    (
        "AED", "AFN", "ALL", "AMD", "ANG", "AOA", "ARS", "AUD", "AWG", "AZN",
        "BAM", "BBD", "BDT", "BGN", "BMD", "BND", "BOB", "BRL", "BSD", "BTN",
        "BWP", "BYN", "BZD", "CAD", "CDF", "CHF", "CNY", "COP", "CRC", "CUP",
        "CVE", "CZK", "DKK", "DOP", "DZD", "EGP", "ERN", "ETB", "EUR", "FJD",
        "FKP", "GBP", "GEL", "GHS", "GIP", "GMD", "GTQ", "GYD", "HKD", "HNL",
        "HTG", "HUF", "IDR", "ILS", "INR", "IRR", "JMD", "KES", "KGS", "KHR",
        "KPW", "KYD", "KZT", "LAK", "LBP", "LKR", "LRD", "LSL", "MAD", "MDL",
        "MGA", "MKD", "MMK", "MNT", "MOP", "MRU", "MUR", "MVR", "MWK", "MXN",
        "MYR", "MZN", "NAD", "NGN", "NIO", "NOK", "NPR", "NZD", "PAB", "PEN",
        "PGK", "PHP", "PKR", "PLN", "QAR", "RON", "RSD", "RUB", "SAR", "SBD",
        "SCR", "SDG", "SEK", "SGD", "SHP", "SLE", "SOS", "SRD", "SSP", "STN",
        "SVC", "SYP", "SZL", "THB", "TJS", "TMT", "TOP", "TRY", "TTD", "TWD",
        "TZS", "UAH", "USD", "UYU", "UZS", "VED", "VES", "WST", "XCD", "XCG",
        "YER", "ZAR", "ZMW", "ZWG",
    )
)


def is_valid_currency(code: object) -> bool:
    """True iff `code` is a known uppercase ISO 4217 currency code."""
    return isinstance(code, str) and code == code.upper() and code in ISO_4217_CURRENCIES


def currency_minor_digits(code: str) -> int:
    """Return minor-unit exponent (0, 2, or 3) for a valid uppercase ISO 4217 code."""
    if not is_valid_currency(code):
        raise ValueError(f"Unsupported or unknown currency: {code!r}")
    return MINOR_DIGITS.get(code, 2)
