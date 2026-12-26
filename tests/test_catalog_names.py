"""An agent picks a product by name, so two demo products cannot share one (#287)."""
import pytest

from apps.api.products import CATALOG
from scripts import verify_catalog


def test_the_catalog_has_no_duplicate_names():
    names = [product["name"] for product in CATALOG.values()]
    assert len(names) == len(set(names))


def test_verify_catalog_reports_a_duplicate_name(monkeypatch, capsys):
    catalog = {sku: dict(product) for sku, product in CATALOG.items()}
    first, second = list(catalog)[:2]
    catalog[second]["name"] = catalog[first]["name"]
    monkeypatch.setattr(verify_catalog, "CATALOG", catalog)

    with pytest.raises(SystemExit) as exit_info:
        verify_catalog.verify()

    assert exit_info.value.code == 1
    assert "duplicate product name" in capsys.readouterr().out
