# 報單（Taiwan customs declaration）module

Separate from the invoice pipeline: its own schema, own checks, own output
`CustomsExtract_Result.xlsx` beside `InvoiceExtract_Result.xlsx`. It never
writes into the invoice Result, and the invoice checker never sees 報單 rows.
Only low-level helpers are shared (`text_layer.extract_layout_text`,
`export._save_workbook`, `cli.collect_pdfs`).

| file | role |
|---|---|
| `detect.py` | Is this PDF a 報單? Text layer only, no OCR. Strong signals: declaration title or 報單類別 (`G1外貨進口`), numbered form boxes (`主提單號碼(8)`), a CCC code with check digit (`7407.10.30.00-7`). Supporting signals: form labels, ROC dates, duty/tax lines. Needs at least 2 strong signals and 3 in total. |
| `extract.py` | Parses the 關務署 box-form print from `pdftotext -layout` text into `CustomsDeclaration` / `CustomsLine`. Every uncertain field adds a line to `uncertain`. |
| `schema.py` | Output columns and the default result path. |
| `export.py` | Writes the `Summary` sheet (one row per 報單, with a 需確認 column) and the `Lines` sheet (one row per item). |
| `batch.py` | Runs files → declarations → workbook. Shared by the CLI `--doc-type customs` and the GUI 報單 view. |

The invoice side blocks 報單: the CLI invoice extract and the GUI invoice view
remove 報單 PDFs before pairing, and `pipeline.strip_customs_declarations` is
the last guard before extraction.

## Fields (agreed with the user, 2026-11-30; updated 2026-12-01)

- Header: 報單號碼, 提單號碼, Shipper, CNEE, 件數, 件數單位, 毛重.
- Lines: ITEM | PN | Des | Qty | Uom | Unt | Amt | Currency | Coo | HS code | incoterm.
- Uom is the unit printed with Qty on the unit-price line (values stay as
  printed, usually uppercase: PCE, KGM, SET, UNT…).
- Unt is the unit **price**. Amt = Qty × Unt, computed here and rounded
  half-up to 3 decimals. The form's own line value is in TWD with freight and
  insurance spread in, so it is never used.
- 報單號碼 is kept as printed (e.g. `AW/ /15/555/15852`).
- HS code: the 11-digit Taiwan CCC code, digits only.
- incoterm: one per 報單, repeated on every line. If the lines disagree, the
  disagreement is flagged.

## Parsing rules (generic form anchors, no case values)

- 報單號碼: `XX/  /YY/CCC/NNNNN`, with whitespace collapsed.
- 提單號碼: 分提單號碼(9) only, as printed. An empty 分提單 leaves 提單號碼
  empty (the 主提單 is never used; it is kept in `master_bl_no` only).
- 件數／毛重: the left-column line `<count> <unit> … <weight>KGM`.
- CNEE: the English name line between the Chinese company line and the
  Chinese address in the 納稅義務人 block. The Chinese name is kept in
  `consignee_cn`.
- Shipper: the first line after that address. The block ends at the
  `CC  SELLERCODE` line.
- Item: `<no> COUNTRY- CC … CUR TERM <nw> KGM <TWD> <rate> <code>`. The next
  line holds `<text> <CCC> <unit price> <qty><unit>`. The HS code may sit on
  the following line when a 貨物稅 code takes its place.
- PN: a `P/N:` / `PART NO` / `PN:` label, then `P#:`, then `DRAWING NO.`, else
  a code-like first line, else blank (flagged). The P#, DRAWING NO and
  first-line fallbacks are flagged. Spec-like values (e.g. `φ6mm`) are kept as
  printed.
- Des: the item's own text, minus the PN text and `INV NO.` reference lines.
  If that leaves nothing, the `*` group heading (大品名) above the item is used.
  If what is left has no real goods name — only code / drawing numbers,
  material parentheses such as (塑膠), and LABEL:value attributes
  (BRAND:/MODEL:/SPEC:/TYPE:…) — Des = 大品名 + that text
  (e.g. `Sealed   Ring 3DZ41077A (塑膠) BRAND:NIL MODEL:4`). A real own
  name is kept as is, even when it also has BRAND:/MODEL: attributes.
- Page breaks: the repeated 報單號碼 and 主提單 lines are skipped. The footer
  block (from the 件數 line to the next page header) is ignored.
- Check: Σ of the (rounded) Amts must equal, within 0.01, the header money
  box the incoterm implies (E/F terms: box 17; C terms: box 17 + freight /
  insurance; D / none: those or the total box). If it doesn't, the 報單 is
  flagged.

## Verification

Real samples and the hand-read gold stay outside git
(`/workspace/invoice-samples/customs_1st/`). Compare with:

    PYTHONPATH=src:vendor python3 tools/customs_gold_compare.py GOLD.json PDF_DIR

Unit tests (`tests/test_customs.py`) use synthetic text only.
