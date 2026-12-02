"""Parse a Taiwan import declaration (報單, 關務署 box-form print) from layout text.

Works on ``pdftotext -layout`` text of the standard G1 form print, where data
sits in numbered boxes and most labels are not in the text layer. Anchors are
generic form features, never a broker / case value:

- 報單號碼: ``XX/  /YY/CCC/NNNNN`` near the top.
- 主提單號碼(8) / 分提單號碼(9): first token after the box label.
- 件數／毛重: the left-column line ``<count> <unit> ... <weight>KGM``.
- 納稅義務人 (CNEE) block: Chinese company line, English name, Chinese
  address; 賣方 (Shipper) is the next name line, closed by ``CC  SELLERCODE``.
- Item: ``<no>  COUNTRY- CC ... CUR TERM <nw> KGM <TWD value> <rate> <code>``
  then ``<text> <CCC 11-digit> <unit price> <qty> <unit>``.

Amt is always Qty × unit price (the form's own line value is TWD with
freight/insurance spread in, so it is never used).
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Optional

_NUM = r"[0-9][0-9,]*(?:\.[0-9]+)?"
_DECL_NO = re.compile(r"\b([A-Z]{2}/[ A-Z0-9]*/[0-9]{2}/[0-9A-Z]{3}/[0-9]{5})\b")
# The box value is printed right after its label (one space on the form); a
# token further right belongs to the next box, e.g. the 運費 amount.
_MBL = re.compile(r"主提單號碼[(（]8[)）][ \t]{0,3}(\S*)")
_HBL = re.compile(r"分提單號碼[(（]9[)）][ \t]{0,3}(\S*)")
_AMOUNT_TOKEN = re.compile(r"^[0-9][0-9,]*\.[0-9]{2}$")
_BOX17 = re.compile(r"[(（]17[)）]\s*([A-Z]{3})\s+(" + _NUM + ")")
_HEADER_AMT = re.compile(r"\b([A-Z]{3})\s+(" + _NUM + r")\s*$")
_PKG_LINE = re.compile(
    r"^\s*(?P<n>[0-9][0-9,]*)\s+(?P<unit>[A-Z]{2,4})\s{6,}(?P<gw>" + _NUM + r")\s*KGM\s*$"
)
# Fallback 件數 line: left/middle column "<count> <unit>" with nothing else.
_PKG_LOOSE = re.compile(r"^\s{10,40}(?P<n>[0-9][0-9,]*)\s+(?P<unit>[A-Z]{2,4})\s*$")
_ITEM_LINE = re.compile(
    r"^\s{0,6}(?P<no>[0-9]{1,3})\s{2,}(?P<country>[A-Z][A-Z .,'&()]*?)-\s*(?P<cc>[A-Z]{2})\b"
    r"(?P<mid>.*?)\s(?P<cur>[A-Z]{3})(?:\s+(?P<term>[A-Z&]{3}))?\s+(?P<nw>" + _NUM + r")\s*KGM"
    r"\s+(?P<twd>[0-9][0-9,]*)\s+(?P<rate>\S+)\s+(?P<code>[0-9]+)\s*$"
)
_CCC = re.compile(r"(?<![0-9.])[0-9]{4}\.[0-9]{2}\.[0-9]{2}\.[0-9]{2}-[0-9](?![0-9])")
# right end of the detail line: <unit price> <qty><unit> [excise rate%]
_PRICE_QTY = re.compile(
    r"(?:(?P<price>" + _NUM + r")\s+)?(?P<qty>" + _NUM + r")\s*(?P<unit>[A-Z]{2,4})"
    r"(?:\s+\S+%)?\s*$"
)
_TOTAL_LINE = re.compile(r"^\s*TOTAL\s+" + _NUM + r"\s*KGM")
_STAT_QTY = re.compile(r"\s{3,}" + _NUM + r"\s*[A-Z]{2,4}\s*$")
_SELLER_CODE = re.compile(r"^\s*[A-Z]{2}\s{3,}[A-Z0-9]{3,}\s*$")
_CJK = re.compile(r"[\u4e00-\u9fff]")
_LATIN = re.compile(r"[A-Za-z]")
_ADDR_CN = re.compile(r"[\u4e00-\u9fff].*[路街段].*號")
# Part-number labels, strongest first.
_PN_LABELS: tuple[tuple[str, re.Pattern], ...] = (
    ("P/N", re.compile(r"(?:\bP/N|\bPART\s*NO\.?|\bPN)\s*[:：]\s*(?P<pn>\S+(?:\s\([^)]*\))?)", re.I)),
    ("P#", re.compile(r"\bP#\s*[:：]\s*(?P<pn>\S+(?:\s\S+)*)", re.I)),
    ("DRAWING NO", re.compile(r"\bDRAWING\s*NO\.?\s*[:：]?\s*(?P<pn>[A-Z0-9][A-Z0-9\-]+)", re.I)),
)
# Reference lines that are not part of the goods description.
_REF_LINE = re.compile(r"^(?:INV(?:OICE)?\.?\s*NO\.?|P/?O\s*NO\.?)\s*[:：]", re.I)
# Left over after a PN label is cut out: empty, brackets, or one qualifier word.
_LEFTOVER = re.compile(r"^[\s()（）\[\]]*(?:[A-Za-z]+\.?)?[\s()（）\[\]]*$")
_CODE_TOKEN = re.compile(r"^(?=.*[0-9])[A-Z0-9][A-Z0-9\-_/.]{4,}$")
# Attribute / spec tokens written as LABEL:value, e.g. BRAND:NIL, MODEL:4, SPEC:7.0*0.25+0.12.
# "Type STF-H0319" (no colon) is a product model line, not an attribute token.
_ATTR_TOKEN = re.compile(
    r"(?:[A-Za-z]{2,}|[\u4e00-\u9fff]{2,})\s*[:：]\s*\S+"
)
# Material notes in parentheses, e.g. (塑膠), (鋼). Mixed / Latin parens are left alone.
_MATERIAL_PAREN = re.compile(r"[\(（][\u4e00-\u9fff]+[\)）]")

SUM_TOLERANCE = 0.01 + 1e-9

AMOUNT_DECIMALS = 3

# Footer wording that never belongs to a goods description.
_FOOTER_WORDS: tuple[str, ...] = ("營業稅", "推廣貿易服務費", "報關行", "專責人員", "繳稅")

# Which header money boxes Σ(Qty×Unt) must equal, by incoterm group.
# E/F terms: the box-17 value. C terms: box 17 plus the freight / insurance
# boxes printed after it. D terms / unknown: those, or the total box.
_E_F_TERMS = frozenset("EXW FCA FAS FOB".split())
_C_TERMS = frozenset("CFR C&F CPT CIF CIP C&I".split())

INCOTERMS = frozenset(
    "EXW FCA FAS FOB CFR CIF CPT CIP DAP DPU DAT DDP DDU C&F C&I".split()
)


@dataclass
class CustomsLine:
    item: int
    part_no: Optional[str] = None
    description: Optional[str] = None
    qty: Optional[float] = None
    qty_unit: Optional[str] = None
    unit_price: Optional[float] = None
    amount: Optional[float] = None
    currency: Optional[str] = None
    country_of_origin: Optional[str] = None
    hs_code: Optional[str] = None
    incoterm: Optional[str] = None
    group_text: Optional[str] = None


@dataclass
class CustomsDeclaration:
    source_file: str = ""
    declaration_no: Optional[str] = None
    bl_no: Optional[str] = None
    master_bl_no: Optional[str] = None
    house_bl_no: Optional[str] = None
    shipper: Optional[str] = None
    consignee: Optional[str] = None
    consignee_cn: Optional[str] = None
    packages: Optional[float] = None
    package_unit: Optional[str] = None
    gross_weight_kg: Optional[float] = None
    incoterm: Optional[str] = None
    currency: Optional[str] = None
    lines: list[CustomsLine] = field(default_factory=list)
    uncertain: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _num(s: Optional[str]) -> Optional[float]:
    if s is None or s == "":
        return None
    try:
        v = float(s.replace(",", ""))
    except ValueError:
        return None
    return int(v) if v.is_integer() else v


def _left(line: str, max_indent: int = 40) -> str:
    """Left-column text of a layout line ('' if the line starts far right)."""
    stripped = line.lstrip()
    if not stripped or len(line) - len(stripped) > max_indent:
        return ""
    return re.split(r"\s{3,}", stripped)[0].strip()


def _hs11(ccc: str) -> str:
    return re.sub(r"[^0-9]", "", ccc)


def _bl_token(tok: str) -> bool:
    """A plausible B/L number token (not empty, a label, or a money amount)."""
    return bool(tok) and not _CJK.search(tok) and not _AMOUNT_TOKEN.match(tok)


def _pkg_line_index(lines: list[str]) -> tuple[Optional[int], bool]:
    """Index of the 件數／毛重 line and whether it is the standard form.

    Falls back to a left-column ``<count> <unit>`` line without the weight
    only when no standard line exists, so the footer is still recognised.
    """
    for i, ln in enumerate(lines):
        if _PKG_LINE.match(ln):
            return i, True
    for i, ln in enumerate(lines):
        if _PKG_LOOSE.match(ln):
            return i, False
    return None, False


def _parse_header(dec: CustomsDeclaration, lines: list[str]) -> None:
    text = "\n".join(lines)
    m = _DECL_NO.search(text)
    if m:
        dec.declaration_no = re.sub(r"\s+", " ", m.group(1))
    m = _MBL.search(text)
    if m and _bl_token(m.group(1)):
        dec.master_bl_no = m.group(1)
    m = _HBL.search(text)
    if m and _bl_token(m.group(1)):
        dec.house_bl_no = m.group(1)
    # 提單號碼 is the house B/L (分提單) only; an empty 分提單 box stays empty
    # (never the master B/L), per the user's rule.
    dec.bl_no = dec.house_bl_no

    i, standard = _pkg_line_index(lines)
    if i is not None:
        m = (_PKG_LINE if standard else _PKG_LOOSE).match(lines[i])
        dec.packages = _num(m.group("n"))
        dec.package_unit = m.group("unit")
        if standard:
            dec.gross_weight_kg = _num(m.group("gw"))
        else:
            dec.uncertain.append("件數那一行沒有毛重（格式跟一般報單不同）")

    # 納稅義務人 / 賣方 block: from 海關監管編號 down to the seller-code line.
    start = next((i for i, ln in enumerate(lines) if "海關監管編號" in ln), None)
    if start is None:
        return
    end = next(
        (i for i in range(start + 1, min(len(lines), start + 40)) if _SELLER_CODE.match(lines[i])),
        None,
    )
    if end is None:
        return
    block = lines[start + 1 : end]
    addr = next((i for i, ln in enumerate(block) if _ADDR_CN.search(_left(ln))), None)
    if addr is None:
        return
    for ln in reversed(block[:addr]):
        left = _left(ln)
        if left and _LATIN.search(left) and not _CJK.search(left):
            dec.consignee = left
            break
    for ln in reversed(block[:addr]):
        left = _left(ln)
        if left.endswith("公司") and len(left) >= 6:
            dec.consignee_cn = left
            break
    if not dec.consignee:
        dec.consignee = dec.consignee_cn
    for ln in block[addr + 1 :]:
        left = _left(ln)
        if left:
            dec.shipper = left
            break


def _is_page_header(line: str, dec: CustomsDeclaration) -> bool:
    s = line.strip()
    if not s:
        return False
    if dec.declaration_no and dec.declaration_no in re.sub(r"\s+", " ", line):
        return True
    return bool(dec.master_bl_no and s == dec.master_bl_no)


def _only_codes(text: str) -> bool:
    """True when every word of ``text`` is a code / drawing-number token."""
    words = text.split()
    return bool(words) and all(_CODE_TOKEN.match(w) for w in words)


def _lacks_product_name(text: str) -> bool:
    """True when leftover Des has no real goods name.

    After stripping code-like tokens, all-CJK material parentheses such as
    ``(塑膠)``, and ``LABEL:value`` attributes (BRAND:/MODEL:/SPEC:/TYPE:…),
    nothing meaningful remains. A leftover that is only a parenthetical
    qualifier (e.g. ``(室外機)``) and has no code or LABEL:value is kept
    as the item's own name. Empty text is handled by the caller.
    """
    if not (text or "").strip():
        return False
    has_code_or_attr = bool(_ATTR_TOKEN.search(text)) or any(
        _CODE_TOKEN.match(w) for w in text.split()
    )
    t = _ATTR_TOKEN.sub(" ", text)
    t = _MATERIAL_PAREN.sub(" ", t)
    remain = []
    for w in t.split():
        if _CODE_TOKEN.match(w):
            continue
        if re.fullmatch(r"[\W_]+", w):
            continue
        remain.append(w)
    return has_code_or_attr and not remain


def line_amount(qty, unit_price):
    """Amt = Qty × Unt, rounded half-up to AMOUNT_DECIMALS (int when whole)."""
    q = Decimal(str(qty)) * Decimal(str(unit_price))
    v = q.quantize(Decimal(1).scaleb(-AMOUNT_DECIMALS), rounding=ROUND_HALF_UP)
    return int(v) if v == v.to_integral_value() else float(v)


def _finish_line(cur: dict, dec: CustomsDeclaration) -> None:
    ln: CustomsLine = cur["line"]
    own = [t for t in cur["own"] if t]
    pn = None
    pn_src = None
    for name, rx in _PN_LABELS:
        for t in own:
            m = rx.search(t)
            if m:
                pn, pn_src = m.group("pn").strip(), name
                break
        if pn:
            break
    if pn is None and own:
        first = own[0].split()
        if len(first) == 1 and _CODE_TOKEN.match(first[0]):
            pn, pn_src = first[0], "first"
    label_rx = dict(_PN_LABELS).get(pn_src)
    desc_parts: list[str] = []
    for t in own:
        if _REF_LINE.match(t):
            continue
        t2 = t
        if label_rx is not None and label_rx.search(t):
            # Cut the PN text out of the description; drop what is left when it
            # is only a qualifier such as "ORDER" / "DEL." or brackets.
            t2 = re.sub(r"\(\s*\)", "", label_rx.sub("", t)).strip()
            if _LEFTOVER.match(t2):
                continue
        if pn and t2 == pn:
            continue
        if t2:
            desc_parts.append(t2)
    ln.part_no = pn
    group = " ".join(cur["group"]).strip() or None
    ln.group_text = group
    own_des = " ".join(desc_parts).strip()
    group_applied = False
    if not own_des:
        ln.description = group
        group_applied = group is not None
    elif group and _lacks_product_name(own_des):
        # own text is only codes / material parens / LABEL:value attributes:
        # keep the shared goods name (大品名) in front, e.g.
        # 'Sealed   Ring 3DZ41077A (塑膠) BRAND:NIL MODEL:4'
        ln.description = f"{group} {own_des}"
        group_applied = True
    else:
        ln.description = own_des
    if ln.qty is not None and ln.unit_price is not None:
        ln.amount = line_amount(ln.qty, ln.unit_price)
    tag = f"ITEM {ln.item}"
    if not ln.part_no:
        dec.uncertain.append(f"{tag}: PN 找不到（沒有 P/N 標籤，第一行也不像料號）")
    elif pn_src in ("P#", "DRAWING NO"):
        dec.uncertain.append(f"{tag}: PN 取自「{pn_src}」= {ln.part_no}")
    elif pn_src == "first":
        dec.uncertain.append(f"{tag}: PN 取自沒有標籤的第一行 = {ln.part_no}")
    if ln.description and not group_applied and _lacks_product_name(ln.description):
        dec.uncertain.append(f"{tag}: Des 只有料號／圖號（沒有大品名可用）= {ln.description}")
    if any(w in t for t in own for w in _FOOTER_WORDS):
        dec.uncertain.append(f"{tag}: Des 可能混入頁尾文字（請核對）")
    if ln.incoterm is None:
        dec.uncertain.append(f"{tag}: 這一行沒有 incoterm（用整份報單的）")
    if ln.unit_price is None:
        dec.uncertain.append(f"{tag}: 單價（Unt）讀不到，Amt 空白")
    if not ln.hs_code:
        dec.uncertain.append(f"{tag}: HS code 讀不到")
    if not ln.description:
        dec.uncertain.append(f"{tag}: Des 空白")
    dec.lines.append(ln)


PAGE_BREAK = "\f"


def _parse_lines(dec: CustomsDeclaration, lines: list[str]) -> None:
    """``lines`` may contain PAGE_BREAK entries between pages."""
    cur: Optional[dict] = None
    group: list[str] = []
    in_group = False
    # None | "footer" (after the 件數 line, up to the page end) |
    # "page_top" (new page, up to its header / first item)
    skip_zone: Optional[str] = None
    awaiting_detail = False
    pkg_i, _std = _pkg_line_index([ln for ln in lines if ln != PAGE_BREAK])
    real_i = -1
    for raw in lines:
        if raw == PAGE_BREAK:
            if skip_zone is not None:
                skip_zone = "page_top"
            continue
        real_i += 1
        if real_i == pkg_i:
            skip_zone = "footer"
            continue
        if _is_page_header(raw, dec):
            skip_zone = None
            continue
        if skip_zone is not None:
            im = _ITEM_LINE.match(raw)
            if skip_zone == "page_top" and (raw.strip() == "*" or im):
                # continuation page without a reprinted header: items resume
                skip_zone = None
            else:
                if im:
                    dec.uncertain.append(
                        f"ITEM {int(im.group('no'))} 在頁尾／頁首區被略過（請核對）"
                    )
                continue
        if _TOTAL_LINE.match(raw):
            if cur:
                _finish_line(cur, dec)
                cur = None
            continue
        m = _ITEM_LINE.match(raw)
        if m and (m.group("term") is None or m.group("term") in INCOTERMS):
            if cur:
                _finish_line(cur, dec)
            cur = {
                "line": CustomsLine(
                    item=int(m.group("no")),
                    currency=m.group("cur"),
                    incoterm=m.group("term"),
                    country_of_origin=m.group("cc"),
                ),
                "own": [],
                "group": list(group),
            }
            in_group = False
            awaiting_detail = True
            continue
        if cur is None and not in_group:
            if raw.strip() == "*":
                in_group = True
                group = []
            continue
        s = raw.strip()
        if s == "*":
            if cur:
                _finish_line(cur, dec)
                cur = None
            in_group = True
            group = []
            continue
        if not s:
            continue
        if in_group:
            group.append(_STAT_QTY.sub("", raw).strip())
            continue
        if awaiting_detail:
            awaiting_detail = False
            ln = cur["line"]
            hs = _CCC.search(raw)
            # unit price / qty sit right of the HS code; never read into it
            pq = _PRICE_QTY.search(raw, hs.end()) if hs else _PRICE_QTY.search(raw)
            if pq:
                ln.unit_price = _num(pq.group("price"))
                ln.qty = _num(pq.group("qty"))
                ln.qty_unit = pq.group("unit")
            if hs:
                ln.hs_code = _hs11(hs.group(0))
            else:
                cur["need_hs"] = True
            if not pq:
                dec.uncertain.append(f"ITEM {ln.item}: 單價／數量那一行讀不到")
            txt = _left(raw)
            if txt and not _CCC.fullmatch(txt):
                cur["own"].append(txt)
            continue
        if cur.get("need_hs"):
            hs = _CCC.search(raw)
            if hs:
                cur["line"].hs_code = _hs11(hs.group(0))
                cur["need_hs"] = False
                txt = _left(raw)
                if txt and not _CCC.fullmatch(txt):
                    cur["own"].append(txt)
                continue
        cur["own"].append(_STAT_QTY.sub("", raw).strip())
    if cur:
        _finish_line(cur, dec)


def _check(dec: CustomsDeclaration, text: str) -> None:
    terms = {ln.incoterm for ln in dec.lines if ln.incoterm}
    curs = {ln.currency for ln in dec.lines if ln.currency}
    dec.incoterm = next(iter(terms)) if len(terms) == 1 else None
    dec.currency = next(iter(curs)) if len(curs) == 1 else None
    if len(terms) > 1:
        dec.uncertain.append(
            f"incoterm 不只一種（每份報單應只有一種，各行照原樣輸出）：{sorted(terms)}"
        )
    if len(curs) > 1:
        dec.uncertain.append(f"幣別不只一種，沒有做 Σ 金額校驗：{sorted(curs)}")
    # 提單號碼 (分提單) is legitimately empty on many declarations: not flagged.
    for name, val in (
        ("報單號碼", dec.declaration_no),
        ("Shipper", dec.shipper),
        ("CNEE", dec.consignee),
        ("件數", dec.packages),
        ("毛重", dec.gross_weight_kg),
    ):
        if val in (None, ""):
            dec.uncertain.append(f"{name} 讀不到")
    if dec.bl_no and not re.fullmatch(r"[A-Z0-9\-]+", dec.bl_no):
        dec.uncertain.append(f"提單號碼含特殊字元：{dec.bl_no}（照報單原樣）")
    if not dec.lines:
        dec.uncertain.append("一個品項都沒讀到")
        return
    nums = [ln.item for ln in dec.lines]
    if nums != list(range(1, len(nums) + 1)):
        dec.uncertain.append(f"ITEM 編號不連續：{nums}")
    # Cross-check: Σ Qty×Unt against the header money box(es) its incoterm implies.
    amts = [ln.amount for ln in dec.lines if ln.amount is not None]
    if len(amts) == len(dec.lines) and dec.currency:
        # Σ of the same rounded Amts that are written to the Lines sheet
        total = float(sum(Decimal(str(a)) for a in amts))
        cands = sum_candidates(text, dec.currency, dec.incoterm)
        if not cands:
            dec.uncertain.append(f"表頭找不到 {dec.currency} 金額，沒有做 Σ 金額校驗")
        elif not any(abs(total - c) <= SUM_TOLERANCE for c in cands):
            dec.uncertain.append(
                f"Σ(Qty×Unt)={total:,.2f} {dec.currency} 對不上表頭金額 {cands}"
            )


def sum_candidates(text: str, currency: str, incoterm: Optional[str]) -> list[float]:
    """Header amounts Σ(Qty×Unt) may equal, for this currency and incoterm.

    Header money boxes print in order: box 17 (FOB/EXW... value), then
    freight, insurance, adjustments, and the total box last. Only amounts
    from box 17 on are used.
    """
    head = text.splitlines()[:25]
    amounts: list[float] = []
    started = False
    for line in head:
        if not started and _BOX17.search(line):
            started = True
        if not started:
            continue
        for m in re.finditer(r"\b([A-Z]{3})\s+(" + _NUM + r")", line):
            v = _num(m.group(2))
            if m.group(1) == currency and v:
                amounts.append(float(v))
    if not amounts:
        return []
    box17, rest = amounts[0], amounts[1:]
    middle, total = (rest[:-1], rest[-1]) if rest else ([], None)
    plus = []
    run = box17
    for v in middle:
        run += v
        plus.append(round(run, 2))
    if incoterm in _E_F_TERMS:
        return [box17]
    if incoterm in _C_TERMS:
        return plus or ([total] if total is not None else [box17])
    out = [box17] + plus + ([total] if total is not None else [])
    return list(dict.fromkeys(out))


def parse_customs_text(text: str, source_file: str = "") -> CustomsDeclaration:
    dec = CustomsDeclaration(source_file=source_file)
    lines = (text or "").splitlines()
    paged: list[str] = []
    for i, page in enumerate((text or "").split("\f")):
        if i:
            paged.append(PAGE_BREAK)
        paged.extend(page.splitlines())
    _parse_header(dec, lines)
    _parse_lines(dec, paged)
    _check(dec, text or "")
    return dec


def extract_customs(path: str | Path) -> CustomsDeclaration:
    from invoice_extractor.text_layer import extract_layout_text

    p = Path(path)
    text, _backend, needs_ocr = extract_layout_text(p)
    dec = parse_customs_text(text, source_file=str(p))
    if needs_ocr:
        dec.uncertain.insert(0, "沒有文字層（報單應為電子 PDF）")
    return dec
