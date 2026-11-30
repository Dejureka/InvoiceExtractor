"""Simple tkinter GUI for InvoiceExtractor (drag-drop optional via tkinterdnd2).

Adds INV+PKL+提單 pairing table under Selected files (BHC split-first; MA combined OK).
"""

from __future__ import annotations

import os
import re
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any

from invoice_extractor import gui_views, gui_window
from invoice_extractor.pairing import (
    STATUS_BL_ONLY,
    STATUS_INV_ONLY,
    STATUS_INV_PKL,
    STATUS_PKL_ONLY,
    STATUS_UNMATCHED,
    PairRow,
    auto_pair,
    extract_pair_row,
)


def _tcl_interp():
    """Headless Tcl interpreter for list splitting (cached)."""
    interp = getattr(_tcl_interp, "_interp", None)
    if interp is None:
        import tkinter

        interp = tkinter.Tcl()
        _tcl_interp._interp = interp
    return interp


def _tcl_splitlist(raw: str, tcl=None) -> list[str] | None:
    """Split a Tcl list with the given interpreter, or a headless Tcl()."""
    candidates = []
    if tcl is not None:
        candidates.append(tcl)
        tk = getattr(tcl, "tk", None)
        if tk is not None:
            candidates.append(tk)
    try:
        candidates.append(_tcl_interp())
    except Exception:
        pass
    seen: set[int] = set()
    for interp in candidates:
        if interp is None or id(interp) in seen:
            continue
        seen.add(id(interp))
        splitlist = getattr(interp, "splitlist", None)
        if splitlist is None:
            continue
        try:
            return [str(p) for p in splitlist(raw)]
        except Exception:
            continue
    return None


def _parse_dnd_paths_fallback(raw: str) -> list[str]:
    """Best-effort parser when Tcl splitlist is unavailable.

    Only a ``{`` at the *start of a token* begins a brace-quoted path. A
    literal ``}`` in an unquoted token is part of the filename, not a closer.
    Does **not** interpret Tcl backslash escapes, so a real tkdnd payload
    like ``...EA\\}1.pdf`` is left with a stray backslash (path not found).
    """
    if not raw:
        return []
    parts: list[str] = []
    i = 0
    n = len(raw)
    while i < n:
        while i < n and raw[i] in " \t\r\n":
            i += 1
        if i >= n:
            break
        if raw[i] == "{":
            i += 1
            start = i
            while i < n and raw[i] != "}":
                i += 1
            parts.append(raw[start:i])
            if i < n and raw[i] == "}":
                i += 1
        else:
            start = i
            while i < n and raw[i] not in " \t\r\n":
                i += 1
            parts.append(raw[start:i])
    return [p.strip() for p in parts if p.strip()]


def _normalize_dnd_path(p: str) -> str:
    """Strip quotes and normalize slashes; accept file:// URIs."""
    s = str(p).strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in {'"', "'"}:
        s = s[1:-1].strip()
    if s.startswith("{") and s.endswith("}") and len(s) >= 2:
        s = s[1:-1].strip()
    if s.lower().startswith("file://"):
        from urllib.parse import unquote

        s = unquote(s[7:])
        # file:///C:/Users/... → C:/Users/...
        if re.match(r"^/[A-Za-z]:", s):
            s = s[1:]
    return os.path.normpath(s)


_DND_SUFFIXES = frozenset(
    {".pdf", ".xlsx", ".xlsm", ".xls", ".jpg", ".jpeg", ".png", ".tif", ".tiff"}
)
_DND_ABS = re.compile(r"^[A-Za-z]:[\\/]|^\\\\|^/")


def _dnd_path_score(parts: list[str]) -> int:
    """Prefer Tcl-unescaped, well-formed file/folder paths over mangled ones."""
    if not parts:
        return -100
    score = 0
    for p in parts:
        if any(ord(c) < 32 for c in p):
            score -= 50
        if "\\}" in p or "\\{" in p:
            score -= 20
        path = Path(p)
        suf = path.suffix.lower()
        if suf in _DND_SUFFIXES:
            score += 5
        elif not suf:
            score += 2
        if _DND_ABS.match(p):
            score += 3
        else:
            score -= 10
        try:
            if path.exists():
                score += 20
        except OSError:
            pass
    return score


def _parse_dnd_paths(raw: str | None, *, tcl=None) -> list[str]:
    """Parse a tkdnd / Tcl-list drop payload into filesystem paths.

    Prefer ``root.tk.splitlist`` (or a headless ``tkinter.Tcl()``) so
    backslash-escaped ``}`` and brace-quoted spaces are unescaped correctly.
    The custom parser is only a fallback for unquoted Windows paths or when
    Tcl is unavailable. Each path is then ``os.path.normpath``'d.
    """
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        return [_normalize_dnd_path(p) for p in raw if str(p).strip()]
    raw = str(raw)
    if not raw.strip():
        return []
    tcl_parts = _tcl_splitlist(raw, tcl=tcl)
    fb_parts = _parse_dnd_paths_fallback(raw)
    tcl_norm = [_normalize_dnd_path(p) for p in (tcl_parts or []) if str(p).strip()]
    fb_norm = [_normalize_dnd_path(p) for p in fb_parts if str(p).strip()]
    if _dnd_path_score(tcl_norm) >= _dnd_path_score(fb_norm):
        chosen = tcl_norm or fb_norm
    else:
        chosen = fb_norm or tcl_norm
    return chosen


def _drop_debug_log(raw, parts, errors: list[str] | None = None) -> Path | None:
    """Append a failed-drop dump next to the tool (and return the log path)."""
    preview = repr(raw)[:300]
    lines = [
        f"[{datetime.now().isoformat(timespec='seconds')}] "
        "Drop ignored: no PDF/Excel inputs found",
        f"event.data={preview}",
        f"parsed={parts!r}",
    ]
    if errors:
        lines.append(f"collect_errors={errors!r}")
    text = "\n".join(lines) + "\n"
    try:
        from invoice_extractor.export import tool_root

        path = tool_root() / "InvoiceExtractor_drop.log"
        with path.open("a", encoding="utf-8") as fh:
            fh.write(text)
        return path
    except Exception:
        return None


def _skip_identity(row: PairRow) -> tuple[str, str] | None:
    """The document that identifies a pair unit: its invoice, else its PKL, else its BL.

    A missing document is never an identity, so rows without a PKL (or without an
    invoice) do not all look alike. A PKL shared by several invoices identifies
    none of them, because each of those rows has its own invoice.
    """
    for kind, path in (("inv", row.inv_path), ("pkl", row.pkl_path), ("bl", row.bl_path)):
        if path:
            return kind, str(path)
    return None


def _apply_skip_override(rows: list[PairRow], old: PairRow) -> None:
    """Re-apply a user "skip" from ``old`` onto freshly auto-paired ``rows``.

    Only the row with the same identifying document is skipped (see
    ``_skip_identity``); a skipped invoice stays skipped if re-pairing moves it
    into a different unit.
    """
    ident = _skip_identity(old)
    if ident is None:
        return
    for r in rows:
        if _skip_identity(r) == ident:
            r.skipped = True
            r.manual = True


def _expand_pdf_inputs(paths: list[str]) -> list[Path]:
    """Turn dropped/selected paths into PDF/Excel files (directories expanded)."""
    from invoice_extractor.cli import collect_pdfs

    files, _errs = collect_pdfs(paths)
    return files


def _extract_one(pdf: Path) -> dict[str, Any]:
    """Run extract + hard check for a single PDF (combined / legacy path)."""
    row = PairRow(pair_id="P1", inv_path=pdf, status=STATUS_INV_ONLY)
    data = extract_pair_row(row)
    if data is None:
        raise RuntimeError(f"Skipped or empty extract: {pdf}")
    return data


def _extract_many(pdfs: list[Path], out: Path | None) -> dict[str, Any]:
    """Legacy: treat each PDF as its own pair (no cross-file merge)."""
    rows = auto_pair(pdfs)
    return _extract_pairs(rows, out)


def _extract_pairs(rows: list[PairRow], out: Path | None) -> dict[str, Any]:
    """Extract pair rows into one Excel (or JSON); surface partial failures / skips.

    Thin wrapper over the shared :mod:`invoice_extractor.pipeline` (same code
    path as the CLI). ``extract_pair_row`` is looked up on this module at call
    time so tests can monkeypatch ``gui.extract_pair_row``.
    """
    from invoice_extractor import pipeline

    def _extract_row(row: PairRow, format_id: str | None = None):
        return extract_pair_row(row, format_id=format_id)

    res = pipeline.run_invoice_batch(rows, out, extract_row=_extract_row)
    return res.as_dict()


def _without_paths(paths: list[Path], drop: list[Path]) -> list[Path]:
    """``paths`` minus ``drop`` (order kept; compared as strings)."""
    gone = {str(p) for p in drop}
    return [p for p in paths if str(p) not in gone]


RESULT_OPEN_SUFFIXES = (".xlsx", ".xlsm")


def open_path(path: Path | str) -> None:
    """Open a file or folder with the system default app (raises on failure).

    Windows: ``os.startfile``; macOS: ``open``; Linux/other: ``xdg-open``.
    """
    import os
    import subprocess

    target = str(path)
    if hasattr(os, "startfile"):
        os.startfile(target)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", target])
    else:
        subprocess.Popen(["xdg-open", target])


def _auto_open_result(result: dict[str, Any], log) -> bool:
    """After a successful save, open the written Result workbook.

    Only opens when ``result['written']`` is an existing .xlsx/.xlsm (JSON output
    and runs that wrote nothing are left alone). Never raises: failures go to
    ``log`` as ``(open result failed: ...)``. Returns True if an open was issued.
    """
    written = (result or {}).get("written")
    if not written:
        return False
    path = Path(written)
    if path.suffix.lower() not in RESULT_OPEN_SUFFIXES or not path.is_file():
        return False
    try:
        open_path(path)
    except Exception as exc:
        try:
            log(f"(open result failed: {exc})")
        except Exception:
            pass
        return False
    try:
        log(f"Opened result: {path}")
    except Exception:
        pass
    return True


def run_gui() -> None:
    """Launch GUI; requires tkinter (optional tkinterdnd2 for drag-drop)."""
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox, scrolledtext, ttk
    except ModuleNotFoundError as exc:
        raise SystemExit(
            "GUI needs tkinter. Use CLI instead:\n"
            "  python -m invoice_extractor path.pdf\n"
            f"Original error: {exc}"
        ) from exc

    has_dnd = False
    try:
        from tkinterdnd2 import DND_FILES, TkinterDnD

        has_dnd = True
    except Exception:
        DND_FILES = None  # type: ignore
        TkinterDnD = None  # type: ignore

    window_path = gui_window.settings_dir() / "window.json"

    class Window(TkinterDnD.Tk if has_dnd else tk.Tk):
        def destroy(self) -> None:
            try:
                # Only a normal window has a trustworthy size and position
                # (minimized on Windows reports -32000 and a tiny size).
                if self.wm_state() != "normal":
                    raise RuntimeError("skip save: window not in normal state")
                gui_window.save_geometry(
                    window_path, self.winfo_x(), self.winfo_y(),
                    self.winfo_width(), self.winfo_height(),
                )
            except Exception:
                pass
            super().destroy()

    class App:
        def __init__(self) -> None:
            self._busy = False
            self._pdfs: list[Path] = []
            self._pairs: list[PairRow] = []
            self._pair_gen = 0
            self._last_drop_data = None
            self._last_drop_t = 0.0
            self._build()

        def _apply_theme(self, tk, ttk) -> None:
            """Clam ttk + tk.Button accent so Extract is visible on Windows."""
            import tkinter.font as tkfont
            bg = "#f4f6f8"
            surface = "#ffffff"
            accent = "#1b6ec2"
            if sys.platform.startswith("win"):
                family = "Segoe UI"
            else:
                family = tkfont.nametofont("TkDefaultFont").actual()["family"]
            font_ui = (family, 9)
            font_title = (family, 9, "bold")
            self._ui = {
                "bg": bg,
                "surface": surface,
                "accent": accent,
                "accent_hover": "#155a9c",
                "accent_active": "#0f4a80",
                "muted": "#5c6770",
                "font_ui": font_ui,
                "font_title": font_title,
                "font_extract": (family, 11, "bold"),
                "family": family,
            }
            self.root.configure(bg=bg)
            style = ttk.Style(self.root)
            try:
                style.theme_use("clam")
            except tk.TclError:
                pass
            style.configure(".", background=bg, foreground="#1f2a33")
            style.configure("TFrame", background=bg)
            style.configure("TLabel", background=bg, foreground="#1f2a33")
            style.configure(
                "TLabelframe",
                background=bg,
                bordercolor="#c5cdd4",
                relief="groove",
                padding=6,
            )
            style.configure(
                "TLabelframe.Label",
                background=bg,
                foreground="#16324f",
                font=font_title,
            )
            style.configure("TButton", padding=(9, 3))
            style.configure("TEntry", padding=3, fieldbackground=surface)
            style.configure(
                "Treeview",
                background=surface,
                fieldbackground=surface,
            )
            style.configure(
                "Treeview.Heading",
                font=font_title,
                background="#dfe7ee",
                foreground="#16324f",
            )
            style.map("Treeview.Heading", background=[("active", "#cfd9e3")])
            style.configure(
                "Status.TLabel",
                background="#e6eaee",
                foreground="#33404a",
                relief="sunken",
                font=font_ui,
                padding=(6, 3),
            )
            style.configure(
                "Author.TLabel",
                background=bg,
                foreground="#5c6770",
                font=font_ui,
            )
            style.configure("Hint.TLabel", background=bg, foreground="#5c6770", font=font_ui)

        def _build(self) -> None:
            self.root = Window()
            self.root.title("InvoiceExtractor — Published by Peter Yang")
            self.root.protocol("WM_DELETE_WINDOW", self.root.destroy)
            sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
            self.root.minsize(*gui_window.minimum_size(sw, sh))
            geometry = gui_window.load_geometry(window_path, sw, sh)
            if geometry is None:
                geometry = gui_window.default_geometry(sw, sh)
            self.root.geometry(gui_window.geometry_string(geometry))
            self._apply_theme(tk, ttk)
            pad = {"padx": 8, "pady": 5}
            ui = self._ui

            self.author_var = tk.StringVar(value="Published by Peter Yang")
            # Bottom row: view selector (left) + author (right). Kept in the
            # existing author row so the invoice view keeps its full height.
            frm_bottom = ttk.Frame(self.root)
            frm_bottom.pack(fill="x", side="bottom", padx=8, pady=(0, 2))
            author = ttk.Label(
                frm_bottom,
                textvariable=self.author_var,
                anchor="e",
                style="Author.TLabel",
            )
            author.pack(side="right")

            self.status_var = tk.StringVar(
                value="Ready — pairing: INV+PKL / 僅 INV / 僅 PKL / 僅 提單 / 未配對；mapping: audit ok / 已知未審 / 全新／需規則 / hard fail"
            )
            status = ttk.Label(
                self.root,
                textvariable=self.status_var,
                style="Status.TLabel",
                anchor="w",
            )
            status.pack(fill="x", side="bottom", padx=4, pady=2)

            # View selector (tkraise): both views share one grid cell; the
            # invoice view is the default and unchanged.
            self._view_var = tk.StringVar(value=gui_views.DEFAULT_VIEW)
            ttk.Style(self.root).configure(
                "View.Toolbutton", padding=(6, 0), font=ui["font_ui"]
            )
            for key, label in gui_views.VIEWS:
                ttk.Radiobutton(
                    frm_bottom,
                    text=label,
                    value=key,
                    variable=self._view_var,
                    command=lambda k=key: self._show_view(k),
                    style="View.Toolbutton",
                ).pack(side="left", padx=(0, 4))
            container = ttk.Frame(self.root)
            container.pack(fill="both", expand=True)
            container.grid_rowconfigure(0, weight=1)
            container.grid_columnconfigure(0, weight=1)
            self.invoice_view = ttk.Frame(container)
            self.invoice_view.grid(row=0, column=0, sticky="nsew")
            self.customs_view = ttk.Frame(container)
            self.customs_view.grid(row=0, column=0, sticky="nsew")
            self._views = {
                gui_views.VIEW_INVOICE: self.invoice_view,
                gui_views.VIEW_CUSTOMS: self.customs_view,
            }
            self._build_customs_view(self.customs_view)
            view = self.invoice_view

            frm_pdf = ttk.LabelFrame(view, text="Files (PDF / Excel; multi-select / folders OK)")
            frm_pdf.pack(fill="x", **pad)
            self.pdf_var = tk.StringVar()
            ttk.Entry(frm_pdf, textvariable=self.pdf_var).pack(
                side="left", fill="x", expand=True, padx=4, pady=4
            )
            ttk.Button(frm_pdf, text="Browse…", command=self._browse_pdf).pack(
                side="left", padx=2, pady=4
            )
            ttk.Button(frm_pdf, text="Add folder…", command=self._browse_folder).pack(
                side="left", padx=2, pady=4
            )

            frm_drop = ttk.LabelFrame(
                view,
                text="Drop zone (PDF / Excel / folder)"
                + (" — drag-drop on" if has_dnd else " — use Browse"),
            )
            frm_drop.pack(fill="x", **pad)
            self.drop_label = tk.Label(
                frm_drop,
                text="Drop PDFs/Excel or a folder here, or use Browse",
                anchor="center",
                justify="center",
                bg="#e8eef5",
                fg="#3d4f61",
                font=(ui["family"], 10),
                relief="groove",
                bd=2,
                highlightthickness=1,
                highlightbackground="#b7c4d1",
                padx=16,
                pady=16,
            )
            self.drop_label.pack(fill="x", padx=8, pady=8)
            # Listbox is created just below; register DND after the rest of
            # the widgets exist (see _register_drop_targets at end of _build).

            frm_list = ttk.LabelFrame(view, text="Selected files")
            frm_list.pack(fill="x", **pad)
            self.listbox = tk.Listbox(
                frm_list,
                height=4,
                selectmode="extended",
                bg=ui["surface"],
                fg="#1f2a33",
                font=ui["font_ui"],
                relief="solid",
                bd=1,
                highlightthickness=0,
                selectbackground="#cfe0f0",
            )
            self.listbox.pack(fill="x", expand=False, padx=4, pady=4)

            frm_pair = ttk.LabelFrame(
                view,
                text="配對 (INV+PKL+提單) — Extract 前可手配 PKL／提單／拆開／略過",
            )
            frm_pair.pack(fill="both", expand=False, **pad)
            cols = ("pair", "inv", "pkl", "bl", "status")
            self.pair_tree = ttk.Treeview(
                frm_pair,
                columns=cols,
                show="headings",
                height=5,
                selectmode="browse",
            )
            self.pair_tree.heading("pair", text="配對")
            self.pair_tree.heading("inv", text="INV")
            self.pair_tree.heading("pkl", text="PKL")
            self.pair_tree.heading("bl", text="提單")
            self.pair_tree.heading("status", text="狀態")
            self.pair_tree.column("pair", width=50, anchor="center")
            self.pair_tree.column("inv", width=200)
            self.pair_tree.column("pkl", width=200)
            self.pair_tree.column("bl", width=180)
            self.pair_tree.column("status", width=110, anchor="center")
            self.pair_tree.pack(fill="x", padx=4, pady=4)

            frm_pair_btns = ttk.Frame(frm_pair)
            frm_pair_btns.pack(fill="x", padx=4, pady=(0, 4))
            ttk.Button(
                frm_pair_btns, text="手配 PKL…", command=self._rematch_pkl
            ).pack(side="left", padx=2)
            ttk.Button(
                frm_pair_btns, text="手配 提單…", command=self._rematch_bl
            ).pack(side="left", padx=2)
            ttk.Button(frm_pair_btns, text="拆開", command=self._split_pair).pack(
                side="left", padx=2
            )
            ttk.Button(frm_pair_btns, text="略過", command=self._skip_pair).pack(
                side="left", padx=2
            )
            ttk.Button(
                frm_pair_btns, text="重新自動配對", command=self._rebuild_pairs
            ).pack(side="left", padx=2)

            frm_btns = ttk.Frame(view)
            frm_btns.pack(fill="x", **pad)
            # tk.Button (not ttk): vista/xpnative ttk ignores background on Windows.
            self.run_btn = tk.Button(
                frm_btns,
                text="Extract",
                command=self._run_extract,
                font=ui["font_extract"],
                bg=ui["accent"],
                fg="#ffffff",
                activebackground=ui["accent_active"],
                activeforeground="#ffffff",
                disabledforeground="#d0d7de",
                relief="raised",
                bd=1,
                highlightthickness=0,
                padx=22,
                pady=8,
                cursor="hand2",
            )

            def _extract_enter(_event) -> None:
                if str(self.run_btn["state"]) != "disabled":
                    self.run_btn.configure(bg=ui["accent_hover"])

            def _extract_leave(_event) -> None:
                self.run_btn.configure(bg=ui["accent"])

            self.run_btn.bind("<Enter>", _extract_enter)
            self.run_btn.bind("<Leave>", _extract_leave)
            self.run_btn.pack(side="right", padx=(8, 4), pady=2)
            ttk.Button(frm_btns, text="Clear", command=self._clear).pack(
                side="right", padx=4, pady=8
            )

            frm_ocr = ttk.Frame(view)
            frm_ocr.pack(fill="x", **pad)
            self.ocr_btn = ttk.Button(
                frm_ocr,
                text="OCR 成可複製 PDF",
                command=self._run_ocr_pdf,
            )
            self.ocr_btn.pack(side="left", padx=4)
            ttk.Label(
                frm_ocr,
                text="掃描 PDF → ocr_out/{檔名}.ocr.pdf（獨立於 Extract）",
                style="Hint.TLabel",
            ).pack(side="left", padx=4)

            frm_sum = ttk.LabelFrame(view, text="Summary")
            frm_sum.pack(fill="both", expand=True, **pad)
            self.summary = scrolledtext.ScrolledText(
                frm_sum,
                height=2,
                wrap="word",
                bg=ui["surface"],
                fg="#1f2a33",
                font=ui["font_ui"],
                relief="solid",
                bd=1,
                highlightthickness=0,
            )
            self.summary.pack(fill="both", expand=True, padx=4, pady=4)

            self._show_view(gui_views.DEFAULT_VIEW)
            self._register_drop_targets()
            self._log(
                "INV+PKL+提單: BHC 分檔為主；到貨／HBL 配入 Summary BL 欄。Extract 前可手配 PKL／提單。"
            )
            try:
                from pdf_layout_text.convert import find_pdftotext
                from invoice_extractor.text_layer import backend_warning
                from invoice_extractor.ocr import find_tesseract, tesseract_available

                if find_pdftotext():
                    self._log("Text engine: pdftotext (poppler) available")
                else:
                    self._log(
                        "WARNING: "
                        + (backend_warning("pymupdf/pdfminer fallback") or "")
                    )
                if tesseract_available():
                    self._log(f"OCR fallback: tesseract available ({find_tesseract()})")
                else:
                    self._log(
                        "OCR fallback: tesseract not found "
                        "(empty-text PDFs will stay needs_ocr; "
                        "see README / portable-ocr-test)"
                    )
            except Exception as exc:
                self._log(f"(text engine probe skipped: {exc})")

        def _build_customs_view(self, parent) -> None:
            """報單 view: file list + Extract 報單 -> CustomsExtract_Result.xlsx."""
            ui = self._ui
            self._customs_pdfs: list[Path] = []
            self._customs_busy = False
            frm = ttk.LabelFrame(parent, text=gui_views.CUSTOMS_TITLE)
            frm.pack(fill="x", padx=8, pady=5)
            ttk.Button(frm, text="Browse…", command=self._customs_browse).pack(
                side="left", padx=2, pady=4
            )
            ttk.Button(frm, text="Add folder…", command=self._customs_browse_folder).pack(
                side="left", padx=2, pady=4
            )
            ttk.Button(frm, text="Clear", command=self._customs_clear).pack(
                side="left", padx=2, pady=4
            )
            ttk.Label(parent, text=gui_views.CUSTOMS_HINT, style="Hint.TLabel",
                      wraplength=600).pack(fill="x", padx=12)
            frm_list = ttk.LabelFrame(parent, text="Selected 報單")
            frm_list.pack(fill="x", padx=8, pady=5)
            self.customs_listbox = tk.Listbox(
                frm_list, height=6, bg=ui["surface"], fg="#1f2a33", font=ui["font_ui"],
                relief="solid", bd=1, highlightthickness=0,
            )
            self.customs_listbox.pack(fill="x", padx=4, pady=4)
            frm_btn = ttk.Frame(parent)
            frm_btn.pack(fill="x", padx=8, pady=5)
            self.customs_run_btn = tk.Button(
                frm_btn, text="Extract 報單", command=self._run_customs_extract,
                font=ui["font_extract"], bg=ui["accent"], fg="#ffffff",
                activebackground=ui["accent_active"], activeforeground="#ffffff",
                disabledforeground="#d0d7de", relief="raised", bd=1,
                highlightthickness=0, padx=22, pady=8, cursor="hand2",
            )
            self.customs_run_btn.pack(side="right", padx=(8, 4), pady=2)
            frm_log = ttk.LabelFrame(parent, text="Summary")
            frm_log.pack(fill="both", expand=True, padx=8, pady=5)
            self.customs_log = scrolledtext.ScrolledText(
                frm_log, height=2, wrap="word", bg=ui["surface"], fg="#1f2a33",
                font=ui["font_ui"], relief="solid", bd=1, highlightthickness=0,
            )
            self.customs_log.pack(fill="both", expand=True, padx=4, pady=4)

        def _customs_logln(self, msg: str) -> None:
            self.customs_log.insert("end", msg + "\n")
            self.customs_log.see("end")

        def _customs_add(self, paths: list) -> None:
            from invoice_extractor.cli import collect_pdfs

            files, errors = collect_pdfs([str(p) for p in paths])
            seen = {str(p) for p in self._customs_pdfs}
            for f in files:
                if str(f) not in seen:
                    seen.add(str(f))
                    self._customs_pdfs.append(f)
            for e in errors:
                self._customs_logln(e)
            self.customs_listbox.delete(0, "end")
            for p in self._customs_pdfs:
                self.customs_listbox.insert("end", str(p))

        def _customs_browse(self) -> None:
            paths = filedialog.askopenfilenames(
                title="Select 報單 PDF(s)", filetypes=[("PDF", "*.pdf *.PDF"), ("All", "*.*")]
            )
            if paths:
                self._customs_add(list(paths))

        def _customs_browse_folder(self) -> None:
            d = filedialog.askdirectory(title="Select folder with 報單 PDFs")
            if d:
                self._customs_add([d])

        def _customs_clear(self) -> None:
            self._customs_pdfs = []
            self.customs_listbox.delete(0, "end")
            self.customs_log.delete("1.0", "end")

        def _run_customs_extract(self) -> None:
            if self._customs_busy:
                return
            if not self._customs_pdfs:
                messagebox.showwarning("Missing PDF", "先選或拖入報單 PDF。")
                return
            self._customs_busy = True
            self.customs_run_btn.configure(state="disabled")
            paths = list(self._customs_pdfs)
            self._customs_logln(f"Extracting {len(paths)} file(s) …")

            def work() -> None:
                from invoice_extractor.customs.batch import run_customs_batch

                try:
                    res = run_customs_batch(paths)

                    def ok() -> None:
                        for line in gui_views.customs_summary_lines(
                            res.declarations, res.not_customs, res.failures, res.written,
                            res.no_text_layer,
                        ):
                            self._customs_logln(line)
                        _auto_open_result(
                            {"written": str(res.written) if res.written else None},
                            self._customs_logln,
                        )

                    self.root.after(0, ok)
                except Exception:
                    err = traceback.format_exc()

                    def fail() -> None:
                        self._customs_logln("ERROR:\n" + err)
                        messagebox.showerror("Extract 報單 failed", err[-800:])

                    self.root.after(0, fail)
                finally:

                    def done() -> None:
                        self._customs_busy = False
                        self.customs_run_btn.configure(state="normal")

                    self.root.after(0, done)

            threading.Thread(target=work, daemon=True).start()

        def _current_view(self) -> str:
            return gui_views.normalize_view(self._view_var.get())

        def _show_view(self, view: str) -> None:
            view = gui_views.normalize_view(view)
            if self._view_var.get() != view:
                self._view_var.set(view)
            self._views[view].tkraise()
            if view == gui_views.VIEW_INVOICE:
                if getattr(self, "_invoice_status", None) is not None:
                    self.status_var.set(self._invoice_status)
                    self._invoice_status = None
            else:
                if getattr(self, "_invoice_status", None) is None:
                    self._invoice_status = self.status_var.get()
                self.status_var.set(
                    gui_views.status_for_view(view, self._invoice_status)
                )

        def _register_drop_targets(self) -> None:
            """Register tkdnd on the root, drop label, and file list.

            The drop zone is a tk.Label inside a ttk.LabelFrame; registering
            only the inner label misses drops on padding / other widgets, and
            a silent ``except: pass`` hid registration failures. Root + list
            cover the window. Registration is logged, never swallowed.
            """
            if not has_dnd:
                self._log("Drag-drop: not installed (Browse still works)")
                return
            dnd_types: list = []
            for tname in (DND_FILES, "DND_Files", "CF_HDROP"):
                if tname and tname not in dnd_types:
                    dnd_types.append(tname)
            registered: list[str] = []
            failed: list[str] = []
            for name, widget in (
                ("root", self.root),
                ("drop zone", self.drop_label),
                ("file list", self.listbox),
            ):
                try:
                    widget.drop_target_register(*dnd_types)
                    widget.dnd_bind("<<Drop>>", self._on_drop)
                    registered.append(name)
                except Exception:
                    try:
                        widget.drop_target_register(DND_FILES or "DND_Files")
                        widget.dnd_bind("<<Drop>>", self._on_drop)
                        registered.append(name)
                    except Exception as exc:
                        failed.append(f"{name}: {exc}")
            if registered:
                self._log("Drag-drop: enabled on " + ", ".join(registered))
            else:
                self._log("Drag-drop: registration failed on every target")
            for msg in failed:
                self._log(f"Drag-drop register failed ({msg})")

        def _log(self, msg: str) -> None:
            self.summary.insert("end", msg + "\n")
            self.summary.see("end")

        def _sync_pdf_var(self) -> None:
            self.listbox.delete(0, "end")
            for p in self._pdfs:
                self.listbox.insert("end", str(p))
            if not self._pdfs:
                self.pdf_var.set("")
            elif len(self._pdfs) == 1:
                self.pdf_var.set(str(self._pdfs[0]))
            else:
                self.pdf_var.set(f"{len(self._pdfs)} files selected")
            # Filename-only first so the list appears immediately; text peek
            # (no OCR) continues on a background thread.
            self._rebuild_pairs(sync_filename_only=True)

        def _manual_pair_map(self) -> dict:
            return {
                (
                    str(r.inv_path) if r.inv_path else "",
                    str(r.pkl_path) if r.pkl_path else "",
                    str(r.bl_path) if r.bl_path else "",
                ): r
                for r in self._pairs
                if r.manual or r.skipped
            }

        def _apply_manual_overrides(self, rows: list[PairRow], manual: dict) -> list[PairRow]:
            selected = {str(p.resolve()) if p.exists() else str(p) for p in self._pdfs}
            for old in manual.values():
                if old.skipped:
                    _apply_skip_override(rows, old)
                elif old.manual and old.inv_path and old.pkl_path:
                    inv_ok = str(old.inv_path.resolve()) if old.inv_path.exists() else str(old.inv_path)
                    pkl_ok = str(old.pkl_path.resolve()) if old.pkl_path.exists() else str(old.pkl_path)
                    if inv_ok in selected and pkl_ok in selected:
                        for r in rows:
                            if r.inv_path and str(r.inv_path.resolve()) == inv_ok:
                                r.pkl_path = old.pkl_path
                                r.manual = True
                                r.recompute_status()
                            elif r.pkl_path and str(r.pkl_path.resolve()) == pkl_ok:
                                if not (r.inv_path and str(r.inv_path.resolve()) == inv_ok):
                                    r.pkl_path = None
                                    r.recompute_status()
            return rows

        def _rebuild_pairs(self, sync_filename_only: bool = False) -> None:
            # Preserve manual overrides where possible by path keys
            manual = self._manual_pair_map()
            self._pair_gen += 1
            gen = self._pair_gen
            self._pairs = self._apply_manual_overrides(
                auto_pair(self._pdfs, peek_text=False, check_empty_excel=False),
                manual,
            )
            self._sync_pair_tree()
            if not self._pdfs:
                return
            # Button "重新自動配對" and file-add both schedule a text peek
            # off the UI thread. OCR is not used here (Extract still OCRs).

            def work(gen=gen, manual=manual, paths=list(self._pdfs)) -> None:
                try:
                    from invoice_extractor.customs.detect import split_customs_declarations

                    kept, customs = split_customs_declarations(paths)
                    rows = auto_pair(
                        kept,
                        peek_text=True,
                        allow_ocr=False,
                        check_empty_excel=True,
                    )
                except Exception:
                    return

                def apply() -> None:
                    if gen != self._pair_gen or [str(p) for p in self._pdfs] != [str(p) for p in paths]:
                        return
                    if customs:
                        from invoice_extractor.customs.detect import CUSTOMS_SKIP_MESSAGE

                        for c in customs:
                            self._log(f"已移除 {c.name}：{CUSTOMS_SKIP_MESSAGE}")
                        self._pdfs = _without_paths(self._pdfs, customs)
                        self._sync_pdf_var()  # re-pairs the remaining files
                        return
                    self._pairs = self._apply_manual_overrides(rows, self._manual_pair_map() or manual)
                    self._sync_pair_tree()

                try:
                    self.root.after(0, apply)
                except Exception:
                    pass

            threading.Thread(target=work, daemon=True).start()

        def _sync_pair_tree(self) -> None:
            for iid in self.pair_tree.get_children():
                self.pair_tree.delete(iid)
            for r in self._pairs:
                status = r.status + (" [略過]" if r.skipped else "")
                self.pair_tree.insert(
                    "",
                    "end",
                    iid=r.pair_id,
                    values=(r.pair_id, r.display_inv, r.display_pkl, r.display_bl, status),
                )

        def _selected_pair(self) -> PairRow | None:
            sel = self.pair_tree.selection()
            if not sel:
                return None
            pid = sel[0]
            for r in self._pairs:
                if r.pair_id == pid:
                    return r
            return None

        def _rematch_pkl(self) -> None:
            row = self._selected_pair()
            if not row:
                messagebox.showinfo("手配 PKL", "請先在配對表選一列。")
                return
            if not row.inv_path:
                messagebox.showwarning("手配 PKL", "此列沒有 INV，無法手配。")
                return
            inv_key = str(row.inv_path.resolve()) if row.inv_path.exists() else str(row.inv_path)
            path = filedialog.askopenfilename(
                title="選擇要配給此 INV 的 PKL 檔",
                filetypes=[("PDF/Excel/Image", "*.pdf *.PDF *.xlsx *.xlsm *.xls *.jpg *.jpeg *.png *.tif *.tiff"), ("PDF", "*.pdf *.PDF"), ("Excel", "*.xlsx *.xlsm *.xls"), ("All", "*.*")],
                initialdir=str(row.inv_path.parent) if row.inv_path else None,
            )
            if not path:
                return
            pkl = Path(path)
            # Add to selection without wiping manual state via full rebuild
            seen = {str(p.resolve()) if p.exists() else str(p) for p in self._pdfs}
            key = str(pkl.resolve()) if pkl.exists() else str(pkl)
            if key not in seen:
                self._pdfs.append(pkl)
                self.listbox.insert("end", str(pkl))
                self.pdf_var.set(f"{len(self._pdfs)} files selected")
            # Detach this PKL from any other pair; bind to this INV
            for r in self._pairs:
                if r.inv_path and (
                    (str(r.inv_path.resolve()) if r.inv_path.exists() else str(r.inv_path))
                    == inv_key
                ):
                    r.pkl_path = pkl
                    r.manual = True
                    r.skipped = False
                    r.recompute_status()
                elif r.pkl_path and r.pkl_path.resolve() == pkl.resolve():
                    if not (
                        r.inv_path
                        and (
                            str(r.inv_path.resolve())
                            if r.inv_path.exists()
                            else str(r.inv_path)
                        )
                        == inv_key
                    ):
                        r.pkl_path = None
                        r.recompute_status()
            # Drop orphan PKL-only rows for this file
            self._pairs = [
                r
                for r in self._pairs
                if not (
                    r.status == STATUS_PKL_ONLY
                    and r.pkl_path
                    and r.pkl_path.resolve() == pkl.resolve()
                )
            ]
            self._sync_pair_tree()
            self._log(f"手配 PKL: INV={Path(inv_key).name} → PKL={pkl.name}")

        def _rematch_bl(self) -> None:
            row = self._selected_pair()
            if not row:
                messagebox.showinfo("手配 提單", "請先在配對表選一列。")
                return
            if not row.inv_path:
                messagebox.showwarning("手配 提單", "此列沒有 INV，無法手配。")
                return
            inv_key = str(row.inv_path.resolve()) if row.inv_path.exists() else str(row.inv_path)
            path = filedialog.askopenfilename(
                title="選擇要配給此 INV 的提單檔",
                filetypes=[("PDF/Excel/Image", "*.pdf *.PDF *.xlsx *.xlsm *.xls *.jpg *.jpeg *.png *.tif *.tiff"), ("PDF", "*.pdf *.PDF"), ("Excel", "*.xlsx *.xlsm *.xls"), ("All", "*.*")],
                initialdir=str(row.inv_path.parent) if row.inv_path else None,
            )
            if not path:
                return
            bl = Path(path)
            # Add to selection without wiping manual state via full rebuild
            seen = {str(p.resolve()) if p.exists() else str(p) for p in self._pdfs}
            key = str(bl.resolve()) if bl.exists() else str(bl)
            if key not in seen:
                self._pdfs.append(bl)
                self.listbox.insert("end", str(bl))
                self.pdf_var.set(f"{len(self._pdfs)} files selected")
            # Detach this BL from any other pair; bind to this INV
            for r in self._pairs:
                if r.inv_path and (
                    (str(r.inv_path.resolve()) if r.inv_path.exists() else str(r.inv_path))
                    == inv_key
                ):
                    r.bl_path = bl
                    r.manual = True
                    r.skipped = False
                    r.recompute_status()
                elif r.bl_path and r.bl_path.resolve() == bl.resolve():
                    if not (
                        r.inv_path
                        and (
                            str(r.inv_path.resolve())
                            if r.inv_path.exists()
                            else str(r.inv_path)
                        )
                        == inv_key
                    ):
                        r.bl_path = None
                        r.recompute_status()
            # Drop orphan BL-only rows for this file
            self._pairs = [
                r
                for r in self._pairs
                if not (
                    r.status == STATUS_BL_ONLY
                    and r.bl_path
                    and r.bl_path.resolve() == bl.resolve()
                )
            ]
            self._sync_pair_tree()
            self._log(f"手配 提單: INV={Path(inv_key).name} → BL={bl.name}")

        def _split_pair(self) -> None:
            row = self._selected_pair()
            if not row:
                messagebox.showinfo("拆開", "請先在配對表選一列。")
                return
            if not row.pkl_path:
                messagebox.showinfo("拆開", "此列沒有 PKL。")
                return
            pkl = row.pkl_path
            row.pkl_path = None
            row.manual = True
            row.skipped = False
            row.recompute_status()
            # Add PKL-only row if not already present
            exists = any(
                r.pkl_path and r.pkl_path.resolve() == pkl.resolve() and not r.inv_path
                for r in self._pairs
            )
            if not exists:
                n = len(self._pairs) + 1
                self._pairs.append(
                    PairRow(
                        pair_id=f"P{n}",
                        pkl_path=pkl,
                        status=STATUS_PKL_ONLY,
                        manual=True,
                    )
                )
            self._sync_pair_tree()
            self._log(f"拆開: {row.pair_id} → 僅 INV；PKL={pkl.name} 獨立列")

        def _skip_pair(self) -> None:
            row = self._selected_pair()
            if not row:
                messagebox.showinfo("略過", "請先在配對表選一列。")
                return
            row.skipped = not row.skipped
            row.manual = True
            self._sync_pair_tree()
            self._log(
                f"{'略過' if row.skipped else '取消略過'}: {row.pair_id} {row.display_inv}"
            )

        def _set_pdfs(self, paths: list[Path], *, append: bool = False) -> None:
            if not append:
                self._pdfs = []
            seen = {str(p.resolve()) if p.exists() else str(p) for p in self._pdfs}
            for p in paths:
                key = str(p.resolve()) if p.exists() else str(p)
                if key not in seen:
                    seen.add(key)
                    self._pdfs.append(p)
            self._sync_pdf_var()

        def _clear(self) -> None:
            self._pdfs = []
            self._pairs = []
            self.pdf_var.set("")
            self.listbox.delete(0, "end")
            self._sync_pair_tree()
            self.summary.delete("1.0", "end")
            if hasattr(self, "status_var"):
                self.status_var.set(
                    "Ready — pairing: INV+PKL / 僅 INV / 僅 PKL / 僅 提單 / 未配對；mapping: audit ok / 已知未審 / 全新／需規則 / hard fail"
                )
            dnd_note = "enabled" if has_dnd else "not installed (Browse still works)"
            self._log(f"Drag-drop: {dnd_note}")

        def _on_drop(self, event) -> None:
            raw = getattr(event, "data", None)
            now = time.monotonic()
            # Root + drop-zone + list all receive the same Windows drop.
            if raw == self._last_drop_data and (now - self._last_drop_t) < 0.4:
                return
            self._last_drop_data = raw
            self._last_drop_t = now
            parts = _parse_dnd_paths(raw, tcl=self.root)
            if gui_views.drop_target(self._current_view()) == gui_views.VIEW_CUSTOMS:
                if parts:
                    self._customs_add(parts)
                return
            if not parts:
                self._log_ignored_drop(raw, parts, errors=["empty payload"])
                return
            from invoice_extractor.cli import collect_pdfs

            pdfs, errors = collect_pdfs(parts)
            if not pdfs:
                self._log_ignored_drop(raw, parts, errors=errors)
                return
            self._set_pdfs(pdfs, append=True)
            self._log(f"Added {len(pdfs)} file(s); total {len(self._pdfs)}")

        def _log_ignored_drop(self, raw, parts, errors: list[str] | None = None) -> None:
            preview = repr(raw)[:300]
            if not parts:
                self._log("Drop ignored: empty payload")
            else:
                self._log("Drop ignored: no PDF/Excel inputs found")
            self._log("Drop payload: " + preview)
            if parts:
                self._log("Drop parsed: " + repr(parts)[:300])
            for err in errors or []:
                self._log("Drop error: " + err)
            log_path = _drop_debug_log(raw, parts, errors)
            if log_path is not None:
                self._log(f"Drop log written: {log_path}")

        def _browse_pdf(self) -> None:
            paths = filedialog.askopenfilenames(
                title="Select invoice PDF/Excel file(s)",
                filetypes=[
                    ("PDF/Excel/Image", "*.pdf *.PDF *.xlsx *.xlsm *.xls *.jpg *.jpeg *.png *.tif *.tiff"),
                    ("PDF", "*.pdf *.PDF"),
                    ("Excel", "*.xlsx *.xlsm *.xls"),
                    ("All", "*.*"),
                ],
            )
            if paths:
                files = _expand_pdf_inputs(list(paths))
                if not files:
                    messagebox.showwarning(
                        "No inputs",
                        "No usable PDF/Excel files selected "
                        "(tool Result/Template Excel are skipped).",
                    )
                    return
                self._set_pdfs(files, append=True)
                self._log(f"Selected {len(files)} file(s); total {len(self._pdfs)}")

        def _browse_folder(self) -> None:
            folder = filedialog.askdirectory(title="Select folder of invoice PDF/Excel files")
            if folder:
                pdfs = _expand_pdf_inputs([folder])
                if not pdfs:
                    messagebox.showwarning(
                        "No inputs",
                        f"No PDF/Excel files in:\n{folder}\n"
                        "(tool Result/Template Excel and ocr_out/ are skipped)",
                    )
                    return
                self._set_pdfs(pdfs, append=True)
                self._log(f"Added folder ({len(pdfs)} files); total {len(self._pdfs)}")

        def _run_ocr_pdf(self) -> None:
            """Standalone: multi-select scan PDFs → searchable PDFs in ocr_out/."""
            if self._busy:
                return
            paths = filedialog.askopenfilenames(
                title="Select scan PDF(s) for OCR → searchable PDF",
                filetypes=[("PDF", "*.pdf"), ("All", "*.*")],
            )
            if not paths:
                return
            pdfs = []
            skipped = []
            for raw in paths:
                pdf = Path(raw)
                if not pdf.is_file():
                    messagebox.showerror("Not found", f"File not found:\n{pdf}")
                    return
                if pdf.suffix.lower() != ".pdf":
                    skipped.append(pdf.name)
                    continue
                pdfs.append(pdf)
            if skipped:
                messagebox.showwarning(
                    "OCR skips non-PDF",
                    "OCR only accepts PDF. Skipped:\n" + "\n".join(skipped),
                )
            if not pdfs:
                return

            from invoice_extractor.ocr import (
                default_ocr_out_dir,
                find_tesseract,
                pdfs_to_searchable_pdfs,
                resolve_ocr_lang,
                tesseract_available,
            )

            if not tesseract_available():
                messagebox.showerror(
                    "OCR unavailable",
                    "tesseract not found.\n"
                    "Install Tesseract OCR, set TESSERACT_CMD, "
                    "or place portable tesseract/ next to the app.",
                )
                return

            out_dir = default_ocr_out_dir()
            lang = resolve_ocr_lang(find_tesseract())
            self._busy = True
            self.ocr_btn.configure(state="disabled")
            # Keep Extract usable? Spec says don't block Extract — only disable OCR btn
            # but _busy is shared; allow Extract by not using shared busy for OCR,
            # or use separate flag. Use _ocr_busy to avoid blocking Extract.
            self._busy = False
            self._ocr_busy = True
            self._log(
                f"OCR → searchable PDF: {len(pdfs)} file(s) → {out_dir} (lang={lang}) …"
            )

            def work() -> None:
                try:
                    written, failures = pdfs_to_searchable_pdfs(pdfs, out_dir, lang=lang)

                    def ok() -> None:
                        lines = [f"OCR output dir: {out_dir}", f"lang: {lang}", "—"]
                        for w in written:
                            lines.append(f"OK  {w}")
                        for src, err in failures:
                            lines.append(f"FAIL {src}: {err}")
                        self._log("\n".join(lines))
                        msg = (
                            f"Wrote {len(written)} file(s) under:\n{out_dir}\n\n"
                            + "\n".join(str(w.name) for w in written)
                        )
                        if failures:
                            msg += "\n\nFailures:\n" + "\n".join(
                                f"- {s.name}: {e}" for s, e in failures
                            )
                            messagebox.showwarning("OCR done (with failures)", msg)
                        else:
                            open_folder = messagebox.askyesno(
                                "OCR done",
                                msg + "\n\nOpen ocr_out folder?",
                            )
                            if open_folder:
                                try:
                                    open_path(out_dir)
                                except Exception as exc:
                                    self._log(f"(open folder failed: {exc})")

                    self.root.after(0, ok)
                except Exception:
                    err = traceback.format_exc()

                    def fail() -> None:
                        self._log("OCR ERROR:\n" + err)
                        messagebox.showerror("OCR failed", err[-800:])

                    self.root.after(0, fail)
                finally:

                    def done() -> None:
                        self._ocr_busy = False
                        self.ocr_btn.configure(state="normal")

                    self.root.after(0, done)

            threading.Thread(target=work, daemon=True).start()

        def _run_extract(self) -> None:
            if self._busy:
                return
            typed = self.pdf_var.get().strip().strip('"')
            if typed and not typed.endswith("files selected") and not typed.endswith("PDFs selected") and Path(typed).is_file():
                if not self._pdfs or str(self._pdfs[0]) != typed:
                    self._set_pdfs([Path(typed)], append=False)

            if not self._pdfs:
                messagebox.showwarning(
                    "Missing PDF", "Select or drop one or more PDFs first."
                )
                return
            for pdf in self._pdfs:
                if not pdf.is_file():
                    messagebox.showerror("Not found", f"File not found:\n{pdf}")
                    return
            if not self._pairs:
                self._rebuild_pairs()
            pairs = list(self._pairs)

            self._busy = True
            self.run_btn.configure(state="disabled")
            active = sum(
                1 for r in pairs
                if not r.skipped and r.status != STATUS_PKL_ONLY
            )
            self._log(f"Extracting {active} pair(s) from {len(self._pdfs)} file(s) …")

            def work() -> None:
                try:
                    result = _extract_pairs(pairs, None)

                    def ok() -> None:
                        self._show_batch(result)
                        # Workbook already saved (save errors go to fail()); open it
                        _auto_open_result(result, self._log)
                        fails = result.get("failures") or []
                        skips = result.get("skipped") or []
                        msg = (
                            f"Wrote:\n{result.get('written')}\n\n"
                            f"OK: {result.get('successes', 0)}\n"
                            f"Failed: {len(fails)}\n"
                            f"Skipped: {len(skips)}"
                        )
                        if fails:
                            msg += "\n\nFailures:\n" + "\n".join(
                                f"- {f.get('source_file')}: {f.get('error')}"
                                for f in fails
                            )
                            messagebox.showwarning("Done (with failures)", msg)
                        else:
                            messagebox.showinfo("Done", msg)

                    self.root.after(0, ok)
                except Exception:
                    err = traceback.format_exc()

                    def fail() -> None:
                        self._log("ERROR:\n" + err)
                        messagebox.showerror("Extract failed", err[-800:])

                    self.root.after(0, fail)
                finally:

                    def done() -> None:
                        self._busy = False
                        self.run_btn.configure(state="normal")

                    self.root.after(0, done)

            threading.Thread(target=work, daemon=True).start()

        def _show_batch(self, result: dict[str, Any]) -> None:
            from invoice_extractor.mapping_status import (
                count_mapping_statuses,
                format_status_line,
            )

            lines = [
                f"Wrote: {result.get('written')}",
                f"successes: {result.get('successes')}",
                f"failures: {len(result.get('failures') or [])}",
                f"skipped: {len(result.get('skipped') or [])}",
                "—",
            ]
            map_labels: list[str] = []
            for s in result.get("summaries") or []:
                if s.get("ok"):
                    mlab = s.get("mapping_status") or "—"
                    map_labels.append(mlab)
                    lines.append(
                        format_status_line(
                            invoice_no=s.get("invoice_no"),
                            format_id=s.get("format_id"),
                            mapping=mlab,
                            checker_verdict=s.get("checker_verdict"),
                            pair_status=s.get("pair_status"),
                        )
                    )
                    detail = (
                        f"    file={Path(s.get('source') or '').name} "
                        f"amount={s.get('amount')} items={s.get('item_count')}"
                    )
                    lines.append(detail)
                    from invoice_extractor.ocr import is_ocr_backend

                    tb = s.get("text_backend") or ""
                    if is_ocr_backend(tb):
                        lines.append(f"    OCR used: {tb}")
                    if s.get("text_backend_warning"):
                        warn = s["text_backend_warning"]
                        if is_ocr_backend(tb):
                            lines.append("    NOTE: " + warn)
                        else:
                            lines.append("    WARNING: " + warn)
                else:
                    mlab = s.get("mapping_status") or "全新／需規則"
                    if not s.get("skipped"):
                        map_labels.append(mlab)
                    pst = s.get("pair_status") or "—"
                    lines.append(
                        f"— | — | {pst} | "
                        f"{'SKIP' if s.get('skipped') else 'FAIL'} "
                        f"{Path(s.get('source') or '').name}: {s.get('error')}"
                    )
            for c in result.get("customs_blocked") or []:
                from invoice_extractor.customs.detect import CUSTOMS_SKIP_MESSAGE

                lines.append(f"SKIP {Path(c).name}: {CUSTOMS_SKIP_MESSAGE}")
            for note in result.get("notes") or []:
                lines.append(f"NOTE {note}")
            for e in result.get("display_errors") or []:
                lines.append(f"DISPLAY ERROR {e}")
            counts = count_mapping_statuses(map_labels)
            footer_parts = [f"{k}={v}" for k, v in counts.items() if v]
            footer = "Batch mapping: " + (", ".join(footer_parts) if footer_parts else "none")
            lines.append("—")
            lines.append(footer)
            self._log("\n".join(lines))
            if hasattr(self, "status_var"):
                self.status_var.set(
                    f"Last run — OK {result.get('successes', 0)} / "
                    f"fail {len(result.get('failures') or [])} / "
                    f"skip {len(result.get('skipped') or [])} | {footer}"
                )

        def run(self) -> None:
            self.root.mainloop()

    App().run()


if __name__ == "__main__":
    run_gui()
