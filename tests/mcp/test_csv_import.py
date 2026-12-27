from pathlib import Path

import pytest

from examples.shop_mcp import read_catalog
from mcp_server.sources import local


def test_local_import_csv(tmp_path: Path):
    csv_file = tmp_path / "products.csv"
    csv_file.write_text(
       "sku,name,category,price_paise,stock\n"
       "A1,Book,books,1500,3\n",
       encoding="utf-8",
    )

    products = local(csv_file)

    assert products["A1"]["price_paise"] == 1500
    assert products["A1"]["stock"] == 3


def test_local_import_csv_with_reordered_columns(tmp_path: Path):
    csv_file = tmp_path / "products.csv"
    csv_file.write_text(
       "sku,name,category,stock,price_paise\n"
       "A1,Book,books,3,1500\n",
       encoding="utf-8",
    )

    products = local(csv_file)

    assert products["A1"]["price_paise"] == 1500
    assert products["A1"]["stock"] == 3

def test_local_import_csv_with_extra_columns(tmp_path: Path):
    csv_file = tmp_path / "products.csv"
    csv_file.write_text(
       "sku,name,category,price_paise,stock,somekey\n"
       "A1,Book,books,1500,3,somevalue\n",
       encoding="utf-8",
    )

    products = local(csv_file)

    assert products["A1"]["price_paise"] == 1500
    assert products["A1"]["stock"] == 3


def test_local_import_csv_with_missing_required_column(tmp_path: Path):
    csv_file = tmp_path / "products.csv"
    csv_file.write_text(
        "sku,name,category,stock\nA1,Book,books,3\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="CSV is missing column: price_paise"):
        local(csv_file)


def test_local_import_empty_csv(tmp_path: Path):
    csv_file = tmp_path / "products.csv"
    csv_file.write_text("", encoding="utf-8")

    with pytest.raises(ValueError, match="CSV is missing column:"):
        local(csv_file)


def test_read_catalog_import_csv_with_reordered_columns():
    products = read_catalog(
        b"sku,name,category,stock,price_paise\nA1,Book,books,3,1500\n"
    )

    assert products["A1"]["price_paise"] == 1500
    assert products["A1"]["stock"] == 3


@pytest.mark.parametrize("extra_value", ["somevalue", ""])
def test_read_catalog_import_csv_with_extra_columns(extra_value: str):
    data = (
        "sku,name,category,price_paise,stock,somekey\n"
        f"A1,Book,books,1500,3,{extra_value}\n"
    ).encode()

    products = read_catalog(data)

    assert products["A1"]["price_paise"] == 1500
    assert products["A1"]["stock"] == 3
    assert "somekey" not in products["A1"]


def test_read_catalog_import_csv_with_missing_required_column():
    data = b"sku,name,category,stock\nA1,Book,books,3\n"

    with pytest.raises(ValueError, match="CSV is missing column: price_paise"):
        read_catalog(data)


def test_read_catalog_import_empty_csv():
    with pytest.raises(ValueError, match="CSV is missing column:"):
        read_catalog(b"")


def test_local_import_csv_with_empty_extra_column(tmp_path: Path):
    csv_file = tmp_path / "products.csv"
    csv_file.write_text(
        "sku,name,category,price_paise,stock,somekey\nA1,Book,books,1500,3,\n",
        encoding="utf-8",
    )

    products = local(csv_file)

    assert products["A1"]["price_paise"] == 1500
    assert products["A1"]["stock"] == 3
    assert "somekey" not in products["A1"]


def test_local_import_csv_with_price_inr(tmp_path: Path):
    csv_file = tmp_path / "products.csv"
    csv_file.write_text(
        "sku,name,category,price_inr,stock\n"
        "A1,Pen,office,275.50,3\n",
        encoding="utf-8",
    )

    products = local(csv_file)

    assert products["A1"]["price_paise"] == 27550
    assert products["A1"]["stock"] == 3


def test_local_import_csv_price_inr_rejects_more_than_two_decimals(tmp_path: Path):
    csv_file = tmp_path / "products.csv"
    csv_file.write_text(
        "sku,name,category,price_inr,stock\n"
        "A1,Pen,office,1.234,3\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="at most two decimals"):
        local(csv_file)


def test_local_import_csv_rejects_both_price_columns(tmp_path: Path):
    csv_file = tmp_path / "products.csv"
    csv_file.write_text(
        "sku,name,category,price_paise,price_inr,stock\n"
        "A1,Pen,office,27550,275.50,3\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="both price_paise and price_inr"):
        local(csv_file)


def test_local_import_csv_missing_price_mentions_price_inr(tmp_path: Path):
    csv_file = tmp_path / "products.csv"
    csv_file.write_text(
        "sku,name,category,stock\nA1,Book,books,3\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match=r"CSV is missing column: price_paise \(or price_inr\)"):
        local(csv_file)
