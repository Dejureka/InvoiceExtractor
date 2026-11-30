"""CLI must not write (or overwrite) a Result when every unit is skipped."""

from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook, load_workbook


def _old_result(path: Path) -> None:
    wb = Workbook()
    wb.active["A1"] = "previous run"
    wb.save(path)


def test_all_skipped_does_not_overwrite_existing_result(tmp_path: Path, monkeypatch, capsys):
    from invoice_extractor import cli as cli_mod
    import invoice_extractor.pairing as pairing_mod

    pkl = tmp_path / "PACKING LIST 123.pdf"
    pkl.write_bytes(b"%PDF-1.4 fake")
    out = tmp_path / "InvoiceExtract_Result.xlsx"
    _old_result(out)
    before = out.read_bytes()

    def must_not_extract(row, format_id=None):
        raise AssertionError(f"PKL-only unit should be skipped, got {row}")

    monkeypatch.setattr(pairing_mod, "extract_pair_row", must_not_extract)
    monkeypatch.setattr(cli_mod, "write_extracts", lambda *a, **k: (_ for _ in ()).throw(AssertionError("wrote")))

    code = cli_mod.main([str(pkl), "--out", str(out)])

    assert code == 1
    assert out.read_bytes() == before
    assert load_workbook(out).active["A1"].value == "previous run"
    assert "Nothing to write" in capsys.readouterr().err


def test_all_skipped_writes_no_new_file(tmp_path: Path, monkeypatch):
    from invoice_extractor import cli as cli_mod
    import invoice_extractor.pairing as pairing_mod

    pkl = tmp_path / "PACKING LIST 123.pdf"
    pkl.write_bytes(b"%PDF-1.4 fake")
    out = tmp_path / "new_result.xlsx"
    monkeypatch.setattr(pairing_mod, "extract_pair_row", lambda row, format_id=None: None)

    assert cli_mod.main([str(pkl), "--out", str(out)]) == 1
    assert not out.exists()


def test_extract_returning_none_for_every_unit_writes_nothing(tmp_path: Path, monkeypatch):
    from invoice_extractor import cli as cli_mod
    import invoice_extractor.pairing as pairing_mod

    inv = tmp_path / "INVOICE 1.pdf"
    inv.write_bytes(b"%PDF-1.4 fake")
    out = tmp_path / "InvoiceExtract_Result.xlsx"
    _old_result(out)
    before = out.read_bytes()
    monkeypatch.setattr(pairing_mod, "extract_pair_row", lambda row, format_id=None: None)

    assert cli_mod.main([str(inv), "--out", str(out)]) == 1
    assert out.read_bytes() == before
