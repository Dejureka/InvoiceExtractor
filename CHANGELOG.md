# 改動紀錄

最新的寫在上面。日期為台北時間（UTC+8）。每次併進 `main` 請在這裡加一筆。

## 2026-12-08

hisense_qingdao_v1：支援沒有行號的明細行、免費備件行、PO 尾碼；修正 PACKING LIST 切分與件數／毛重；品名改為「品牌 賣方型號（買方型號）」。

## 2026-12-02

報單擷取（merge `aab8b02`）。GUI 最下方可切到「報單 Customs」，拖入有文字層的電子 PDF，按「Extract 報單」，另外寫出 `CustomsExtract_Result.xlsx`（Summary / Lines；不動發票 Result）。掃描檔不做 OCR。

提單號碼只取分提單（沒有就留空，不用主提單）；報單號碼照印出的樣子。PN 依序看 `P/N`／`PART NO`／`PN:`、`P#`、`DRAWING NO`、像料號的第一行，否則空白並標需確認。Des 有自己的品名就用自己的；剩下的只是料號、材質括號或 `BRAND:`／`MODEL:` 這類屬性時，會在前面補上大品名。Uom 取 Qty 那一行的單位；Amt = Qty×Unt，四捨五入到小數 3 位；各列 Amt 加總會拿來對表頭金額。需確認欄是整份報單一行摘要。

## 2026-11-30

- CLI 若全部失敗，不再用空的 Result 覆寫舊檔；GUI「略過」不再擴散到沒有 PKL 的列（merge `819db89`）。
- 預設視窗改為 655×760（merge `6079e26`；稍早同日曾改過開啟尺寸並記住大小）。
- 讀 Excel 輸入時忽略隱藏工作表（merge `51003ce`）。

## 2026-11-25

一批抽取規則與 SOP 整理併入 main（套件數量／毛重、日期、文字層、gold 與 fallback 等，Auditor 通過）。

更早的改動請看 `git log`。
