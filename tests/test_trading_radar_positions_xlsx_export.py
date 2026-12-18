import ast
import os
from pathlib import Path

import openpyxl
import pytest

from trading_radar_five_part import (
    _xlsx_master_position_rows_from_bytes,
    _xlsx_position_rows_from_bytes,
)


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "Trading_Radar_Alleinauswertung.py"
TREE = ast.parse(SOURCE.read_text(encoding="utf-8"))
NODES = [
    node for node in TREE.body
    if isinstance(node, ast.FunctionDef)
    and node.name in {
        "_trading_radar_xlsx_download_tmp_path",
        "_trading_radar_export_google_sheet_xlsx",
    }
]
NAMESPACE = {"os": os}
exec(compile(ast.Module(body=NODES, type_ignores=[]), str(SOURCE), "exec"), NAMESPACE)
xlsx_download_tmp_path = NAMESPACE["_trading_radar_xlsx_download_tmp_path"]
export_google_sheet_xlsx = NAMESPACE["_trading_radar_export_google_sheet_xlsx"]


class _FakeRequest:
    def __init__(self, payload):
        self.payload = payload

    def execute(self):
        return self.payload


class _FakeFiles:
    def __init__(self, payload):
        self.payload = payload
        self.last_args = None

    def export_media(self, **kwargs):
        self.last_args = kwargs
        return _FakeRequest(self.payload)


class _FakeService:
    def __init__(self, payload):
        self._files = _FakeFiles(payload)

    def files(self):
        return self._files


def _xlsx_bytes(tabs):
    from io import BytesIO

    workbook = openpyxl.Workbook()
    first = True
    for name, headers in tabs:
        if first:
            sheet = workbook.active
            sheet.title = name
            first = False
        else:
            sheet = workbook.create_sheet(name)
        sheet.append(headers)
        sheet.append(["TEST", "Test Corp"])
    buffer = BytesIO()
    workbook.save(buffer)
    workbook.close()
    return buffer.getvalue()


def test_download_temp_path_retains_xlsx_extension_for_openpyxl(tmp_path):
    destination = tmp_path / "Offene Positionen+Check.xlsx"
    temporary = Path(xlsx_download_tmp_path(str(destination)))

    assert temporary.name == "Offene Positionen+Check.download.tmp.xlsx"
    assert temporary.suffix == ".xlsx"

    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Offene Positionen+Check"
    sheet.append(["Ticker", "Name"])
    sheet.append(["TEST", "Test Corp"])
    workbook.save(temporary)
    workbook.close()

    reopened = openpyxl.load_workbook(temporary, read_only=True, data_only=True)
    try:
        assert reopened.sheetnames == ["Offene Positionen+Check"]
        assert list(reopened["Offene Positionen+Check"].values)[1] == ("TEST", "Test Corp")
    finally:
        reopened.close()


def test_download_temp_path_rejects_non_xlsx_destination():
    with pytest.raises(ValueError, match=r"auf \.xlsx enden"):
        xlsx_download_tmp_path("Offene Positionen+Check.csv")


def test_master_export_validates_both_original_tabs_and_publishes_atomically(tmp_path):
    payload = _xlsx_bytes([
        ("Offene Positionen+Check", ["Ticker", "Name"]),
        ("Geschlossene Positionen", ["Ticker", "Name"]),
    ])
    service = _FakeService(payload)
    destination = tmp_path / "Offene Positionen+Check.xlsx"

    result = export_google_sheet_xlsx(
        service,
        "master-id",
        str(destination),
        required_tabs=("Offene Positionen+Check", "Geschlossene Positionen"),
    )

    assert result == str(destination)
    assert destination.exists()
    assert service.files().last_args["fileId"] == "master-id"
    assert service.files().last_args["mimeType"] == (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    workbook = openpyxl.load_workbook(destination, read_only=True, data_only=True)
    try:
        assert set(workbook.sheetnames) == {
            "Offene Positionen+Check", "Geschlossene Positionen"
        }
    finally:
        workbook.close()
    assert not (tmp_path / "Offene Positionen+Check.download.tmp.xlsx").exists()
    parsed = _xlsx_master_position_rows_from_bytes(destination.read_bytes())
    assert len(parsed["open_positions"]) == 1
    assert len(parsed["closed_positions"]) == 1


def test_secondary_export_requires_exact_named_tab_and_validates_ticker_header(tmp_path):
    payload = _xlsx_bytes([("Offene_Positionen", ["Ticker", "Name"])])
    service = _FakeService(payload)
    destination = tmp_path / "Offene_Positionen.xlsx"

    export_google_sheet_xlsx(
        service,
        "secondary-id",
        str(destination),
        required_sheet="Offene_Positionen",
    )

    assert destination.exists()
    workbook = openpyxl.load_workbook(destination, read_only=True, data_only=True)
    try:
        assert workbook.sheetnames == ["Offene_Positionen"]
    finally:
        workbook.close()
    parsed = _xlsx_position_rows_from_bytes(destination.read_bytes())
    assert len(parsed) == 1
    assert parsed[0]["Ticker"] == "TEST"


def test_master_export_fails_closed_when_required_tab_is_missing(tmp_path):
    payload = _xlsx_bytes([("Offene Positionen+Check", ["Ticker", "Name"])])
    service = _FakeService(payload)
    destination = tmp_path / "Offene Positionen+Check.xlsx"

    with pytest.raises(RuntimeError, match="nicht alle erforderlichen Tabs"):
        export_google_sheet_xlsx(
            service,
            "master-id",
            str(destination),
            required_tabs=("Offene Positionen+Check", "Geschlossene Positionen"),
        )

    assert not destination.exists()


def test_secondary_export_fails_closed_when_named_tab_is_missing_even_if_first_tab_has_ticker(tmp_path):
    payload = _xlsx_bytes([("Unrelated", ["Ticker", "Name"])])
    service = _FakeService(payload)
    destination = tmp_path / "Offene_Positionen.xlsx"

    with pytest.raises(RuntimeError, match="erforderlichen Tabellenreiter 'Offene_Positionen' nicht"):
        export_google_sheet_xlsx(
            service,
            "secondary-id",
            str(destination),
            required_sheet="Offene_Positionen",
        )

    assert not destination.exists()
    assert not (tmp_path / "Offene_Positionen.download.tmp.xlsx").exists()


def test_secondary_position_parser_rejects_unrelated_first_sheet():
    payload = _xlsx_bytes([("Unrelated", ["Ticker", "Name"])])
    with pytest.raises(ValueError, match="Erforderlicher Tabellenreiter fehlt: Offene_Positionen"):
        _xlsx_position_rows_from_bytes(payload)
