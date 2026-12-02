"""Compare the customs (報單) parser with a private hand-read gold JSON.

Usage: PYTHONPATH=src:vendor python3 tools/customs_gold_compare.py GOLD.json PDF_DIR
Gold and PDFs live in the private sample store, never in git.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from invoice_extractor.customs.extract import extract_customs  # noqa: E402

HEADER = ("declaration_no", "bl_no", "shipper", "consignee", "packages", "package_unit",
          "gross_weight_kg", "incoterm")
LINE = ("part_no", "description", "qty", "qty_unit", "unit_price", "amount", "currency",
        "country_of_origin", "hs_code", "incoterm")


def norm(v):
    if isinstance(v, (int, float)):
        return round(float(v), 4)
    if isinstance(v, str):
        return re.sub(r"\s+", " ", v).strip()
    return v


def compare(gold: dict, pdf_dir: Path) -> list[str]:
    diffs: list[str] = []
    for name, g in gold["files"].items():
        d = extract_customs(pdf_dir / name).to_dict()
        for k in HEADER:
            if norm(g.get(k)) != norm(d.get(k)):
                diffs.append(f"{name} header.{k}: gold={g.get(k)!r} got={d.get(k)!r}")
        got = {ln["item"]: ln for ln in d["lines"]}
        if len(d["lines"]) != len(g["lines"]):
            diffs.append(f"{name} line count: gold={len(g['lines'])} got={len(d['lines'])}")
        if len(got) != len(d["lines"]):
            diffs.append(f"{name} duplicate ITEM numbers in parser output")
        for gl in g["lines"]:
            pl = got.get(gl["item"])
            if pl is None:
                diffs.append(f"{name} ITEM {gl['item']}: missing")
                continue
            for k in LINE:
                if norm(gl.get(k)) != norm(pl.get(k)):
                    diffs.append(f"{name} ITEM {gl['item']}.{k}: gold={gl.get(k)!r} got={pl.get(k)!r}")
    return diffs


def main(argv: list[str]) -> int:
    gold = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
    diffs = compare(gold, Path(argv[2]))
    for line in diffs:
        print(line)
    n_lines = sum(len(g["lines"]) for g in gold["files"].values())
    print(f"files={len(gold['files'])} lines={n_lines} diffs={len(diffs)}")
    return 1 if diffs else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
