"""Taiwan customs declaration (報單) support: detect, parse, write.

Separate from the invoice pipeline on purpose (own schema, own
CustomsExtract_Result.xlsx). See ``DESIGN.md`` in this folder.
"""

from invoice_extractor.customs.detect import (
    CUSTOMS_SKIP_MESSAGE,
    customs_markers,
    customs_signals,
    is_customs_declaration_file,
    looks_like_customs_declaration,
    split_customs_declarations,
)
from invoice_extractor.customs.schema import (
    CUSTOMS_RESULT_NAME,
    HEADER_FIELDS,
    LINE_FIELDS,
    default_customs_result_path,
)

__all__ = [
    "CUSTOMS_RESULT_NAME",
    "CUSTOMS_SKIP_MESSAGE",
    "HEADER_FIELDS",
    "LINE_FIELDS",
    "customs_markers",
    "customs_signals",
    "default_customs_result_path",
    "is_customs_declaration_file",
    "looks_like_customs_declaration",
    "split_customs_declarations",
]
