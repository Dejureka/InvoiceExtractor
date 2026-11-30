"""Customs declaration (報單): detection, parsing, export — synthetic text only.

The layout mimics the 關務署 box-form print as pdftotext -layout renders it;
every company, number and code below is invented.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from invoice_extractor.customs import detect
from invoice_extractor.customs.detect import customs_signals, looks_like_customs_declaration
from invoice_extractor.customs.extract import parse_customs_text

P = " " * 40  # right-column padding

DECL = f"""\
                                          海運               G1外貨進口                                              1           2

                                          ZZ/   /15/999/00001                                                         100001
                                                                          ZZ    1599900001                            0001
          TEST VESSEL 1234567                   主提單號碼(8) TESTMBL0001                                                  30.00

               ABCD                   001S      分提單號碼(9)                                 離 岸 價 格 (17) USD           1,250.00
                            JPXXX                                         115/01/12
         Testport                                   115/01/06                                           USD             10.00
                650A0000                 12                               115/01/13                                        NIL
             測試倉儲股
               份有限公司                                                                                                     NIL
             00000000        海關監管編號(25)                             135           3
                                                                                                                         NIL
               測試冷氣股份有限公司                                                                           USD         1,260.00
               TEST AIRCON TAIWAN CO., LTD.
                                                                                                        TWD        40,000.00
               臺北市中正區測試路一段一號                                                                      AAA000000000


               EXAMPLE PARTS MAKER CO., LTD.
               1-2-3 Sample Street, Example City, JAPAN

               JP                   EXPAMA




*
    WIDGET PARTS
1                                   JAPAN- JP                                  USD FOB       5.0 KGM     10,000      4%       31
    P/N: AB1234X (ZZ999)                          8421.39.90.00-1               10.5          50 PCE
    FILTER ELEMENT                                                                             50 SET
2                                   JAPAN- JP                                  USD FOB       2.0 KGM      9,000      4%       31
    CD5678Y                                       8421.39.90.00-1               12.5          30 PCE

                      7    CTN                                                                                 21.50KGM
                                                                                                                  1,000.00
TEST MARKS
INV NO.:TEST-0001                                                                            營業稅                    2,000.00
                                                                                          測試報關行股份                王小明
SK0000000001    tester                              TESTREF                                                 3股      小單
                                    ZZ/   /15/999/00001                                          2         2

                                     TESTMBL0001




    ORDER NOTE A
*
    GADGET
3                                   CHINA- CN      CI000000000000              USD FOB       1.0 KGM      5,000      1%       31
    EF9012Z                                       EPA00000000001               8.75           20 UNT                        20%
    (室外機)                                        8415.10.10.20-5                               20 SET
                                                                        TOTAL         8.000KGM     24,000
"""


def test_detects_synthetic_declaration():
    sig = customs_signals(DECL)
    assert sig["title"] and sig["ccc_code"] and len(sig["numbered_boxes"]) >= 2
    assert looks_like_customs_declaration(DECL)


@pytest.mark.parametrize(
    "text",
    [
        # workflow note quoting the field name
        "八、報單與後續欄位：放行日、報單號碼、各項費用，目前都由你更新。Bot 不核對報單。",
        # forwarder arrival notice: MBL/HBL, ROC date, VAT — but no declaration form
        "到貨通知書 主提單號碼 ABC123 分提單號碼 XYZ9 到港日 115/11/05 營業稅 1,200 報單號碼 ZZ/ /15/999/1",
        # ordinary commercial invoice with an HS code
        "COMMERCIAL INVOICE  INVOICE NO. 123  HS CODE 8415.90.90.00-5  FOB USD 1,000.00",
        "",
    ],
)
def test_non_declarations_are_not_blocked(text):
    assert not looks_like_customs_declaration(text)


def test_non_pdf_and_missing_files_are_never_customs(tmp_path: Path):
    x = tmp_path / "a.xlsx"
    x.write_bytes(b"PK")
    assert not detect.is_customs_declaration_file(x)
    assert not detect.is_customs_declaration_file(tmp_path / "missing.pdf")
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"%PDF-1.4 not really")
    assert not detect.is_customs_declaration_file(bad)


def test_split_customs_keeps_order(monkeypatch, tmp_path: Path):
    files = [tmp_path / n for n in ("a.pdf", "decl.pdf", "b.pdf")]
    monkeypatch.setattr(detect, "is_customs_declaration_file", lambda p: Path(p).name == "decl.pdf")
    kept, customs = detect.split_customs_declarations(files)
    assert [p.name for p in kept] == ["a.pdf", "b.pdf"]
    assert [p.name for p in customs] == ["decl.pdf"]


def test_header_fields():
    d = parse_customs_text(DECL, "x.pdf")
    assert d.declaration_no == "ZZ/ /15/999/00001"
    assert d.master_bl_no == "TESTMBL0001" and d.house_bl_no is None
    assert d.bl_no == "TESTMBL0001"
    assert d.consignee == "TEST AIRCON TAIWAN CO., LTD."
    assert d.consignee_cn == "測試冷氣股份有限公司"
    assert d.shipper == "EXAMPLE PARTS MAKER CO., LTD."
    assert (d.packages, d.package_unit, d.gross_weight_kg) == (7, "CTN", 21.5)
    assert d.incoterm == "FOB" and d.currency == "USD"


def test_lines_amount_is_qty_times_unit_price():
    d = parse_customs_text(DECL, "x.pdf")
    assert [ln.item for ln in d.lines] == [1, 2, 3]
    l1, l2, l3 = d.lines
    assert (l1.part_no, l1.qty, l1.unit_price, l1.amount) == ("AB1234X (ZZ999)", 50, 10.5, 525)
    assert l1.hs_code == "84213990001" and l1.country_of_origin == "JP"
    assert l1.description == "FILTER ELEMENT"  # statistical qty "50 SET" stripped
    # code-like first line is the PN; text continued after the page break
    # belongs to item 2, the footer block (marks / INV NO.) does not
    assert (l2.part_no, l2.description, l2.amount) == ("CD5678Y", "ORDER NOTE A", 375)
    assert l2.group_text == "WIDGET PARTS"
    # excise code on the qty line; HS printed on the next line
    assert l3.hs_code == "84151010205" and l3.qty == 20 and l3.unit_price == 8.75
    assert l3.amount == 175 and l3.description == "(室外機)"
    assert all(ln.incoterm == "FOB" for ln in d.lines)


def test_group_heading_is_des_when_item_has_no_own_text():
    text = DECL.replace("    ORDER NOTE A\n", "")
    d = parse_customs_text(text, "x.pdf")
    assert d.lines[1].description == "WIDGET PARTS"


def test_sum_matches_box_17_so_nothing_flagged():
    d = parse_customs_text(DECL, "x.pdf")
    # 525 + 375 + 175 = 1075, not 1250 -> flagged
    assert any("對不上表頭金額" in u for u in d.uncertain)
    fixed = DECL.replace("1,250.00", "1,075.00")
    d2 = parse_customs_text(fixed, "x.pdf")
    assert not any("對不上" in u for u in d2.uncertain)


def test_cif_total_is_running_sum_of_header_amounts():
    text = DECL.replace("1,250.00", "1,065.00")  # FOB 1065 + freight 10 = 1075
    d = parse_customs_text(text, "x.pdf")
    assert not any("對不上" in u for u in d.uncertain)


def test_house_bl_preferred_and_flagged():
    text = DECL.replace("分提單號碼(9)  ", "分提單號碼(9) HBL777")
    d = parse_customs_text(text, "x.pdf")
    assert d.bl_no == "HBL777" and d.master_bl_no == "TESTMBL0001"
    assert any("分提單" in u for u in d.uncertain)


def test_pn_from_drawing_no_and_p_hash_are_flagged():
    text = DECL.replace("P/N: AB1234X (ZZ999)    ", "TYPE ABC-1             ").replace(
        "    FILTER ELEMENT                     ", "    (BUYER DRAWING NO.9XX00001A)       "
    )
    d = parse_customs_text(text, "x.pdf")
    assert d.lines[0].part_no == "9XX00001A"
    assert d.lines[0].description == "TYPE ABC-1"
    assert any("DRAWING NO" in u for u in d.uncertain)
    text2 = DECL.replace("P/N: AB1234X (ZZ999)    ", "AIR PARTS               ").replace(
        "    FILTER ELEMENT                     ", "    ORDER P#:QQ 100 001                "
    )
    d2 = parse_customs_text(text2, "x.pdf")
    assert d2.lines[0].part_no == "QQ 100 001"
    assert d2.lines[0].description == "AIR PARTS"
    assert any("P#" in u for u in d2.uncertain)


def test_empty_text_flags_everything():
    d = parse_customs_text("", "x.pdf")
    assert not d.lines
    assert any("報單號碼" in u for u in d.uncertain)
    assert any("品項" in u for u in d.uncertain)


def test_export_writes_separate_customs_workbook(tmp_path: Path):
    from openpyxl import load_workbook

    from invoice_extractor.customs.export import write_customs_xlsx
    from invoice_extractor.customs.schema import CUSTOMS_RESULT_NAME, default_customs_result_path

    assert default_customs_result_path(tmp_path).name == CUSTOMS_RESULT_NAME == "CustomsExtract_Result.xlsx"
    d = parse_customs_text(DECL, str(tmp_path / "decl.pdf"))
    out = write_customs_xlsx([d], tmp_path / CUSTOMS_RESULT_NAME)
    wb = load_workbook(out)
    assert wb.sheetnames == ["Summary", "Lines"]
    head = [c.value for c in wb["Summary"][1]]
    for col in ("報單號碼", "提單號碼", "Shipper", "CNEE", "件數", "毛重", "需確認"):
        assert col in head
    lines_head = [c.value for c in wb["Lines"][1]]
    assert lines_head[2:] == ["ITEM", "PN", "Des", "Qty", "Unt", "Amt", "Currency", "Coo", "HS code", "incoterm"]
    row = [c.value for c in wb["Lines"][2]]
    assert row[2:] == [1, "AB1234X (ZZ999)", "FILTER ELEMENT", 50, 10.5, 525, "USD", "JP", "84213990001", "FOB"]
    assert wb["Lines"].max_row == 4


def test_customs_result_is_never_read_as_input():
    from invoice_extractor.excel_text import should_skip_input

    assert should_skip_input("CustomsExtract_Result.xlsx")


def test_cli_customs_doc_type_writes_customs_result(tmp_path: Path, monkeypatch):
    from invoice_extractor import cli
    from invoice_extractor.customs import extract as cx

    pdf = tmp_path / "decl.pdf"
    pdf.write_bytes(b"%PDF")
    monkeypatch.setattr(detect, "is_customs_declaration_file", lambda p: True)
    monkeypatch.setattr(cx, "extract_customs", lambda p: parse_customs_text(DECL, str(p)))
    out = tmp_path / "CustomsExtract_Result.xlsx"
    assert cli.main(["--doc-type", "customs", str(pdf), "--out", str(out)]) == 0
    assert out.is_file()


def test_cli_customs_doc_type_skips_non_declarations(tmp_path: Path, monkeypatch, capsys):
    from invoice_extractor import cli

    pdf = tmp_path / "inv.pdf"
    pdf.write_bytes(b"%PDF")
    monkeypatch.setattr(detect, "is_customs_declaration_file", lambda p: False)
    out = tmp_path / "c.xlsx"
    assert cli.main(["--doc-type", "customs", str(pdf), "--out", str(out)]) == 1
    assert not out.exists()
    assert "不是報單" in capsys.readouterr().err


def test_batch_writes_nothing_without_declarations(tmp_path: Path, monkeypatch):
    from invoice_extractor.customs.batch import run_customs_batch

    out = tmp_path / "CustomsExtract_Result.xlsx"
    out.write_bytes(b"old")
    monkeypatch.setattr(detect, "is_customs_declaration_file", lambda p: False)
    events = []
    res = run_customs_batch([tmp_path / "inv.pdf"], out, on_file=lambda k, p, d: events.append(k))
    assert res.written is None and out.read_bytes() == b"old" and events == ["skip"]


def test_batch_reports_failures_and_writes_the_rest(tmp_path: Path, monkeypatch):
    from invoice_extractor.customs import extract as cx
    from invoice_extractor.customs.batch import run_customs_batch

    monkeypatch.setattr(detect, "is_customs_declaration_file", lambda p: True)

    def fake(p):
        if Path(p).name == "bad.pdf":
            raise RuntimeError("broken")
        return parse_customs_text(DECL, str(p))

    monkeypatch.setattr(cx, "extract_customs", fake)
    out = tmp_path / "c.json"
    res = run_customs_batch([tmp_path / "good.pdf", tmp_path / "bad.pdf"], out)
    assert res.written == out and len(res.declarations) == 1
    assert res.failures == [(tmp_path / "bad.pdf", "broken")]


# --- round 2 -----------------------------------------------------------------

DOMESTIC_INVOICE = """\
                     測試電機股份有限公司  統一發票（三聯式）
     發票號碼 AB-12345678        中華民國 115/11/05        統一編號 12345678
     品名                     數量      單價       金額
     風扇馬達 FM-100            10      1,200     12,000
       稅則 8501.10.00.00-1
     銷售額合計                                  12,000
     營業稅                                         600
     總計                                        12,600
     備註(1) 貨物請於三日內驗收
     備註(2) 付款條件：月結 30 天
     附件(3) 出貨單
"""


def test_domestic_invoice_with_numbered_notes_is_not_blocked():
    sig = customs_signals(DOMESTIC_INVOICE)
    # CCC code + ROC date + 營業稅 are there, but no 報單 box labels / title
    assert sig["ccc_code"] and sig["roc_date"] and sig["tax"]
    assert sig["numbered_boxes"] == []
    assert not looks_like_customs_declaration(DOMESTIC_INVOICE)


def test_box_labels_never_join_across_lines():
    text = "主提單號碼\n(8) 分提單號碼\n(9)"
    assert customs_signals(text)["numbered_boxes"] == []
    assert customs_signals("主 提 單 號 碼 (8)  分提單號碼(9)")["numbered_boxes"] == [
        "主提單號碼(8)", "分提單號碼(9)"
    ]


def test_batch_says_no_text_layer_for_scans(tmp_path: Path, monkeypatch):
    from invoice_extractor.customs import batch as cb

    scan = tmp_path / "scan.pdf"
    scan.write_bytes(b"%PDF")
    monkeypatch.setattr(detect, "is_customs_declaration_file", lambda p: False)
    monkeypatch.setattr(detect, "has_text_layer", lambda p: False)
    msgs = []
    res = cb.run_customs_batch([scan], tmp_path / "c.xlsx", on_file=lambda k, p, d: msgs.append(d))
    assert res.no_text_layer == [scan] and msgs == [cb.NO_TEXT_LAYER_MESSAGE]
    monkeypatch.setattr(detect, "has_text_layer", lambda p: True)
    msgs.clear()
    cb.run_customs_batch([scan], tmp_path / "c.xlsx", on_file=lambda k, p, d: msgs.append(d))
    assert msgs == [cb.NOT_CUSTOMS_MESSAGE]


def test_sum_tolerance_is_one_cent():
    ok = DECL.replace("1,250.00", "1,075.01")
    assert not any("對不上" in u for u in parse_customs_text(ok, "x.pdf").uncertain)
    off = DECL.replace("1,250.00", "1,075.02")
    assert any("對不上" in u for u in parse_customs_text(off, "x.pdf").uncertain)


def test_round2_flags_first_line_pn_spec_pn_and_code_only_des():
    d = parse_customs_text(DECL, "x.pdf")
    assert any(u.startswith("ITEM 2: PN 取自沒有標籤的第一行") for u in d.uncertain)
    spec = DECL.replace("P/N: AB1234X (ZZ999)", "P/N: φ8mm           ")
    d2 = parse_customs_text(spec, "x.pdf")
    assert d2.lines[0].part_no == "φ8mm"
    assert any("尺寸／規格" in u for u in d2.uncertain)
    code = DECL.replace("    FILTER ELEMENT    ", "    9ZZ12345A         ")
    d3 = parse_customs_text(code, "x.pdf")
    assert d3.lines[0].description == "9ZZ12345A"
    assert any(u.startswith("ITEM 1: Des 只有一個料號／圖號") for u in d3.uncertain)
