import csv
import os
import subprocess
import sys
from pathlib import Path

import pytest

from mcp_server import server, sources
from mcp_server.server import read_catalog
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


@pytest.mark.parametrize("header", [
    "SKU,Name,Category,Price_INR,Stock",
    "sku, name, category, price_inr, stock",
    "sku,name,category,price_inr,stock,,",
])
def test_local_normalizes_headers(tmp_path: Path, header: str):
    path = tmp_path / "products.csv"
    row = "A1,Book,books,15,3"
    path.write_text("sku,name,category,price_inr,stock\n" + row + "\n", encoding="utf-8")
    expected = local(path)
    path.write_text(header + "\n" + row + "," * (header.count(",") - 4) + "\n", encoding="utf-8")
    assert local(path) == expected


@pytest.mark.parametrize(("header", "message"), [
    ("SKU, sku ,name,category,price_inr,stock", "duplicate column"),
    ("SKU,name,Price_INR,stock", "missing column: category"),
    ("SKU,name,category,Price_INR,price_paise,stock", "both price_paise and price_inr"),
])
def test_local_validates_normalized_headers(tmp_path: Path, header: str, message: str):
    path = tmp_path / "products.csv"
    path.write_text(header + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        local(path)


def test_local_import_empty_csv(tmp_path: Path):
    csv_file = tmp_path / "products.csv"
    csv_file.write_text("", encoding="utf-8")

    with pytest.raises(ValueError, match="CSV is empty"):
        local(csv_file)


def test_read_catalog_import_csv_with_reordered_columns(tmp_path: Path):
    csv_file = tmp_path / "products.csv"
    csv_file.write_text(
        "sku,name,category,stock,price_paise\nA1,Book,books,3,1500\n",
        encoding="utf-8",
    )
    products = read_catalog(csv_file)
    assert products["A1"]["price_paise"] == 1500
    assert products["A1"]["stock"] == 3


@pytest.mark.parametrize("extra_value", ["somevalue", ""])
def test_read_catalog_import_csv_with_extra_columns(tmp_path: Path, extra_value: str):
    csv_file = tmp_path / "products.csv"
    csv_file.write_text(
        "sku,name,category,price_paise,stock,somekey\n"
        f"A1,Book,books,1500,3,{extra_value}\n",
        encoding="utf-8",
    )
    products = read_catalog(csv_file)
    assert products["A1"]["price_paise"] == 1500
    assert products["A1"]["stock"] == 3
    assert "somekey" not in products["A1"]


def test_read_catalog_import_csv_with_missing_required_column(tmp_path: Path):
    csv_file = tmp_path / "products.csv"
    csv_file.write_text("sku,name,category,stock\nA1,Book,books,3\n", encoding="utf-8")
    with pytest.raises(ValueError, match="CSV is missing column: price_paise"):
        read_catalog(csv_file)


def test_extract_catalog_scopes_state_and_catalog(tmp_path: Path, monkeypatch):
    csv_file = tmp_path / "products.csv"
    csv_file.write_text(
        "sku,name,category,price_paise,stock\nA1,Book,books,1500,3\n", encoding="utf-8"
    )
    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path / "state"))
    original = dict(server.CATALOG)
    try:
        argv = ["--catalog", str(csv_file), "mission", "new"]
        assert server._extract_catalog(argv) == ["mission", "new"]
        assert list(server.CATALOG) == ["A1"]
        assert server.store.home().parent.name == "snapshots"
        assert server.os.environ["SELLABLE_HOME"] == str(tmp_path / "state")
    finally:
        server._catalog_home.close()
        server.CATALOG.clear()
        server.CATALOG.update(original)


def test_catalog_snapshot_uses_the_bytes_that_were_hashed(tmp_path: Path, monkeypatch):
    csv_file = tmp_path / "products.csv"
    original = "sku,name,category,price_paise,stock\nA1,Book,books,1500,3\n"
    csv_file.write_bytes(original.encode())
    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path / "state"))
    original_catalog = dict(server.CATALOG)
    real_read_bytes = Path.read_bytes

    def read_then_replace(self):
        data = real_read_bytes(self)
        if self == csv_file.resolve():
            csv_file.write_text(
                "sku,name,category,price_paise,stock\nB2,Pen,stationery,200,5\n",
                encoding="utf-8",
            )
        return data

    monkeypatch.setattr(Path, "read_bytes", read_then_replace)
    try:
        server._extract_catalog(["--catalog", str(csv_file), "mission", "new"])
        assert list(server.CATALOG) == ["A1"]
        digest = server.hashlib.sha256(
            server.os.fsencode(csv_file.resolve()) + bytes([0]) + original.encode()
        ).hexdigest()
        assert server.store.home().name == digest
    finally:
        server._catalog_home.close()
        server.CATALOG.clear()
        server.CATALOG.update(original_catalog)


def test_extract_catalog_requires_a_path():
    with pytest.raises(SystemExit, match="--catalog requires a CSV path"):
        server._extract_catalog(["--catalog"])


def test_extract_catalog_rejects_invalid_csv(tmp_path: Path):
    csv_file = tmp_path / "products.csv"
    csv_file.write_text("sku,name\nA1,Book\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="--catalog: CSV is missing column"):
        server._extract_catalog(["serve", "--catalog", str(csv_file)])


def test_extract_catalog_reports_a_missing_file(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as exit_info:
        server._extract_catalog(["--catalog", "nofile.csv", "catalog", "categories"])
    assert exit_info.value.code == "--catalog: CSV file not found: nofile.csv"


def test_extract_catalog_reports_a_folder(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "examples").mkdir()
    with pytest.raises(SystemExit) as exit_info:
        server._extract_catalog(["--catalog", "examples", "catalog", "categories"])
    assert exit_info.value.code == "--catalog: CSV path must be a file, but examples is a folder"


def test_extract_catalog_reports_an_unreadable_file(tmp_path: Path, monkeypatch):
    def refuse(path):
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.chdir(tmp_path)
    (tmp_path / "shop.csv").write_text("", encoding="utf-8")
    monkeypatch.setattr(Path, "read_bytes", refuse)
    with pytest.raises(SystemExit) as exit_info:
        server._extract_catalog(["--catalog", "shop.csv", "catalog", "categories"])
    assert exit_info.value.code == "--catalog: CSV file cannot be read: shop.csv"


def test_read_catalog_import_empty_csv(tmp_path: Path):
    csv_file = tmp_path / "products.csv"
    csv_file.write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="CSV is empty"):
        read_catalog(csv_file)


def test_read_catalog_rejects_header_only_csv(tmp_path: Path):
    csv_file = tmp_path / "products.csv"
    csv_file.write_text("sku,name,category,price_paise,stock\n", encoding="utf-8")
    with pytest.raises(ValueError, match="catalog is empty"):
        read_catalog(csv_file)


def test_read_catalog_uses_shared_local_reader(tmp_path: Path, monkeypatch):
    csv_file = tmp_path / "products.csv"
    seen = []

    def fake_local(path, data=None):
        seen.append((path, data))
        return {"A1": {"name": "Book"}}

    monkeypatch.setattr("mcp_server.sources.local", fake_local)
    assert read_catalog(csv_file) == {"A1": {"name": "Book"}}
    assert seen == [(csv_file, None)]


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


@pytest.mark.parametrize(("raw_price", "expected_paise"), [
    ("1,299", 129900),
    ("1,299.00", 129900),
    ("1,29,999", 12999900),
    ("1,29,999.50", 12999950),
    ("129,999", 12999900),
    ("₹1,299", 129900),
    ("₹ 1,299.25", 129925),
    ("₹10", 1000),
    ("1299", 129900),
    (".50", 50),
    ("१२९९", 129900),
])
def test_local_import_csv_price_inr_accepts_rupee_and_valid_commas(
    tmp_path: Path, raw_price: str, expected_paise: int
):
    csv_file = tmp_path / "products.csv"
    csv_file.write_text(
        f'sku,name,category,price_inr,stock\nA1,Pen,office,"{raw_price}",3\n',
        encoding="utf-8",
    )

    products = local(csv_file)

    assert products["A1"]["price_paise"] == expected_paise


@pytest.mark.parametrize("bad_price", [
    "1,2",
    "12,99",
    "1,299,00",
    "1,234,56",
    "123,45,678",
    ",1299",
    "1299,",
    "1,,299",
    "0,500",
    "₹0,299",
    "01,299",
    "0,00,500",
    "0",
    "-10",
    "-1,299",
    "₹-10",
    "$1,299",
    "",
])
def test_local_import_csv_price_inr_rejects_bad_commas_and_invalid_prices(
    tmp_path: Path, bad_price: str
):
    csv_file = tmp_path / "products.csv"
    csv_file.write_text(
        f'sku,name,category,price_inr,stock\nA1,Pen,office,"{bad_price}",3\n',
        encoding="utf-8",
    )

    with pytest.raises(ValueError):
        local(csv_file)


@pytest.mark.parametrize("bad_paise", ["1,500", "₹1500", "15.00"])
def test_local_import_csv_price_paise_still_requires_digits_only(tmp_path: Path, bad_paise: str):
    csv_file = tmp_path / "products.csv"
    csv_file.write_text(
        f'sku,name,category,price_paise,stock\nA1,Pen,office,"{bad_paise}",3\n',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match=r"row 2: price_paise"):
        local(csv_file)

def test_invalid_csv_stock_identifies_column(tmp_path):
    csv_file = tmp_path / "invalid_stock.csv"
    csv_file.write_text(
        "sku,name,category,price_paise,stock\n"
        "ABC,Notebook,Stationery,5000,ten\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match=r"row 2: stock"):
        local(csv_file)


@pytest.mark.parametrize(("price", "stock", "column"), [
    ("5000", "5.5", "stock"),
    ("5000", "-1", "stock"),
    ("5000", "", "stock"),
    ("ten", "5", "price_paise"),
    ("5.5", "5", "price_paise"),
    ("-1", "5", "price_paise"),
    ("", "5", "price_paise"),
    ("0", "5", "price_paise"),
])
def test_csv_bad_cells_identify_column(tmp_path, price, stock, column):
    path = tmp_path / "products.csv"
    path.write_text(
        f"sku,name,category,price_paise,stock\nABC,Book,books,{price},{stock}\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match=rf"row 2: {column}"):
        local(path)


def test_csv_whitespace_in_numeric_cells(tmp_path):
    path = tmp_path / "products.csv"
    path.write_text(
        "sku,name,category,price_paise,stock\nABC,Book,books, 5000 , 5 \n",
        encoding="utf-8",
    )
    result = local(path)
    assert result["ABC"]["price_paise"] == 5000
    assert result["ABC"]["stock"] == 5


def test_csv_extra_cells_have_clear_error(tmp_path):
    path = tmp_path / "products.csv"
    path.write_text(
        "sku,name,category,price_paise,stock\nABC,Book,books,5000,5,extra\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="row 2: too many CSV cells"):
        local(path)


@pytest.mark.parametrize("price", ["ten", "", "1.234", "0", "1,2"])
def test_csv_inr_errors_identify_column(tmp_path, price):
    path = tmp_path / "products.csv"
    path.write_text(
        f'sku,name,category,price_inr,stock\nABC,Book,books,"{price}",5\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="row 2: price_inr"):
        local(path)


def test_csv_invalid_cell_error_redacts_sensitive_text(tmp_path):
    path = tmp_path / "products.csv"
    path.write_text(
        "sku,name,category,price_paise,stock\nABC,Book,books,5000,password=secret123\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="row 2: stock") as err:
        local(path)
    assert "secret123" not in str(err.value)


def _write_csv_bytes(tmp_path: Path, name: str, payload: bytes) -> Path:
    path = tmp_path / name
    path.write_bytes(payload)
    return path


def test_local_csv_non_utf8_cp1252_raises_value_error_with_guidance(tmp_path: Path):
    # Contains Windows-1252 smart quotes (0x93 / 0x94), which are invalid UTF-8 bytes.
    raw = (
        b"sku,name,category,stock,price_inr\n"
        b'SKU-1,\x93Classic Mug\x94,Drinkware,10,499\n'
    )
    csv_path = _write_csv_bytes(tmp_path, "cp1252_products.csv", raw)

    with pytest.raises(ValueError) as exc_info:
        sources.local(csv_path)

    message = str(exc_info.value)
    assert "UTF-8" in message
    assert "CSV UTF-8" in message
    assert isinstance(exc_info.value.__cause__, UnicodeDecodeError)


def test_local_csv_utf8_without_bom_imports_products(tmp_path: Path):
    content = (
        "sku,name,category,stock,price_inr\n"
        "SKU-10,Copper Bottle,Drinkware,5,799\n"
    )
    csv_path = _write_csv_bytes(tmp_path, "utf8_no_bom.csv", content.encode("utf-8"))

    products = sources.local(csv_path)

    assert "SKU-10" in products
    assert products["SKU-10"]["name"] == "Copper Bottle"
    assert products["SKU-10"]["stock"] == 5
    assert products["SKU-10"]["price_paise"] == 79900


def test_local_csv_utf8_with_bom_and_rupee_symbol_imports_products(tmp_path: Path):
    content = (
        "sku,name,category,stock,price_inr\n"
        'SKU-20,Handloom Shawl,Apparel,3,"\u20b91,299.50"\n'
    )
    csv_path = _write_csv_bytes(tmp_path, "utf8_bom.csv", content.encode("utf-8-sig"))

    products = sources.local(csv_path)

    assert "SKU-20" in products
    assert products["SKU-20"]["name"] == "Handloom Shawl"
    assert products["SKU-20"]["stock"] == 3
    assert products["SKU-20"]["price_paise"] == 129950


def test_extract_catalog_after_mission_new(monkeypatch):
    applied = []
    monkeypatch.setattr(server, '_apply_catalog', applied.append)
    argv = ['mission', 'new', '--budget', '2000', '--catalog', 'shop.csv']
    assert server._extract_catalog(argv) == ['mission', 'new', '--budget', '2000']
    assert applied == ['shop.csv']
    assert server._extract_catalog(['serve', '--http', '--catalog', 'shop.csv']) == [
        'serve',
        '--http',
    ]
    assert server._extract_catalog(['demo', '--catalog', 'shop.csv']) == [
        'demo',
        '--catalog',
        'shop.csv',
    ]
    assert applied == ['shop.csv', 'shop.csv']


@pytest.mark.parametrize(("content", "expected_row"), [
    (
        'sku,name,category,price_inr,stock\n'
        'A-1,Pen,office,10,5\n'
        'A-2,"Pad,office,20,5\n',
        3,
    ),
    (
        '"sku,name,category,price_inr,stock\n'
        'A-1,Pen,office,10,5\n',
        1,
    ),
    (
        'sku,name,category,price_inr,stock\n'
        'A-1,"Pen\nblue",office,10,5\n'
        'A-2,"Pad,office,20,5\n',
        4,
    ),
])
def test_local_csv_unclosed_quote_names_row(tmp_path: Path, content: str, expected_row: int):
    csv_file = tmp_path / "bad.csv"
    csv_file.write_text(content, encoding="utf-8")

    with pytest.raises(ValueError, match=rf"row {expected_row}: CSV quotes are not closed") as exc_info:
        local(csv_file)
    assert isinstance(exc_info.value.__cause__, csv.Error)


def test_local_csv_invalid_quoting_names_row(tmp_path: Path):
    csv_file = tmp_path / "bad_quote.csv"
    csv_file.write_text(
        'sku,name,category,price_inr,stock\n'
        'A-1,"Pen"x,office,10,5\n',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match=r"row 2: invalid CSV quoting") as exc_info:
        local(csv_file)
    assert isinstance(exc_info.value.__cause__, csv.Error)


def test_local_csv_valid_multiline_quoted_field_imports(tmp_path: Path):
    csv_file = tmp_path / "multiline.csv"
    csv_file.write_text(
        'sku,name,category,price_inr,stock\n'
        'A-1,"Pen\nblue",office,10,5\n',
        encoding="utf-8",
        newline="\n",
    )

    products = local(csv_file)

    assert products["A-1"]["name"] == "Pen\nblue"
    assert products["A-1"]["price_paise"] == 1000
    assert products["A-1"]["stock"] == 5


@pytest.mark.parametrize(("module", "args"), [
    ("mcp_server.server", ["--catalog", "{csv}", "catalog", "categories"]),
    ("mcp_server.merchant", ["check", "csv", "{csv}"]),
])
def test_cli_unclosed_quote_reports_single_line_without_traceback(
    tmp_path: Path, module: str, args: list[str]
):
    csv_file = tmp_path / "bad.csv"
    csv_file.write_text(
        'sku,name,category,price_inr,stock\n'
        'A-1,Pen,office,10,5\n'
        'A-2,"Pad,office,20,5\n',
        encoding="utf-8",
    )
    env = dict(os.environ, SELLABLE_HOME=str(tmp_path / "state"))
    command = [sys.executable, "-m", module, *(part.format(csv=csv_file) for part in args)]
    result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", env=env)

    assert result.returncode == 1
    assert result.stdout == ""
    lines = result.stderr.strip().splitlines()
    assert len(lines) == 1
    assert "row 3" in lines[0]
    assert "quotes are not closed" in lines[0]
    assert "Traceback" not in result.stderr
    assert "_csv.Error" not in result.stderr
