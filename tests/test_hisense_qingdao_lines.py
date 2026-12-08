"""hisense_qingdao_v1: unnumbered continuation rows, no-PO free parts, PKGS != PLTS.

Synthetic text only (public repo): shaped like the Excel text layer
(tab-joined, empty cells dropped), invented models and numbers.
"""

import pytest

from invoice_extractor.formats import hisense_qingdao_v1 as fmt

TEXT = """=== Sheet: INV ===
QINGDAO HISENSE BOSCH AIR-CONDITIONING SYSTEM CO.,LTD.

COMMERCIAL  INVOICE

SHIPED BY:\tSEA\tCI DATE:\t2030-01-02
SHIPPER FROM:\tQINGDAO CHINA\tCI NO.:\tCIHT-TW-30010001
DEST. COUNTRY:\tTW\tTRADE TERM:\tFOB

NO.\tDESCRIPTION\tBRAND\tBUYER'S MODEL\tSELLER'S MODEL\tSETS\tUNIT PRICE\tAMOUNT\tBUYER'S NO.
USD\tUSD
1\tHITACHI\tAAA-100\tAAA-100\t10\t100\t1000\tP10000001-60
2\tHITACHI\tBBB-200\tBBB-200\t5\t20\t100\tP10000002-10
HITACHI\tCCC-300\tXYZ300\t4\t2.5\t10\tP10000003-10
3\t免费备件\tSPF0001\t9ZZ99999A\t1\t1\t1
20\t1111

=== Sheet: PL ===
QINGDAO HISENSE BOSCH AIR-CONDITIONING SYSTEM CO.,LTD.

PACKING   LIST

CONTAINER\tITEM\tSELLER'S MODEL\tBUYER'S MODEL\tBUYER'S PI/PO NO.\tREMARK\tQTY.OF\tQTY.OF\tQTY.OF\tQTY.OF\tG.W.\tN.W.\tM3
NO1(40HQ)\tAAA-100\tAAA-100\tP10000001\t10\t10\t2\t2\t300\t250\t3.5
TOTAL\t20\t12\t3\t4\t321.5\t260\t4.5
"""


def test_unnumbered_and_free_rows_are_items():
    r = fmt.extract_from_text(TEXT, source_file="x.xlsx")
    assert [it.part_no for it in r.items] == ["AAA-100", "BBB-200", "XYZ300", "9ZZ99999A"]
    assert [it.qty for it in r.items] == [10, 5, 4, 1]
    assert [it.amount for it in r.items] == [1000, 100, 10, 1]
    h = r.header
    assert (h.item_line_count, h.total_quantity, h.amount) == (4, 20.0, 1111.0)
    assert r.meta.needs_gold is False


def test_pkgs_column_need_not_equal_plts():
    r = fmt.extract_from_text(TEXT, source_file="x.xlsx")
    assert (r.header.total_pkg, r.header.gross_weight_kg) == (4.0, 321.5)


def test_packing_total_row_is_not_an_item():
    r = fmt.extract_from_text(TEXT, source_file="x.xlsx")
    assert "TOTAL" not in [it.description for it in r.items]
    assert len(r.items) == 4


def test_row_without_line_number_or_po_is_dropped():
    """A goods-shaped row with neither NO. nor BUYER'S NO. is not an item."""
    text = TEXT.replace(
        "HITACHI\tCCC-300\tXYZ300\t4\t2.5\t10\tP10000003-10\n",
        "HITACHI\tCCC-300\tXYZ300\t4\t2.5\t10\tP10000003-10\n"
        "HITACHI\tDDD-400\tDDD-400\t2\t3\t6\n",
    )
    r = fmt.extract_from_text(text, source_file="x.xlsx")
    assert [it.part_no for it in r.items] == ["AAA-100", "BBB-200", "XYZ300", "9ZZ99999A"]
    assert "DDD-400" not in {it.part_no for it in r.items}
    assert r.header.item_line_count == 4


def test_description_is_brand_seller_plus_buyer_when_different():
    r = fmt.extract_from_text(TEXT, source_file="x.xlsx")
    assert [it.description for it in r.items] == [
        "HITACHI AAA-100",  # buyer model == seller model
        "HITACHI BBB-200",
        "HITACHI XYZ300（買方型號 CCC-300）",
        "免费备件 9ZZ99999A（買方型號 SPF0001）",  # brand kept as printed
    ]


def test_description_without_buyer_model():
    assert fmt._description("HITACHI", "XYZ300", "") == "HITACHI XYZ300"
