# -*- coding: utf-8 -*-
"""Import Excel schedules (.xlsx, .xlsm or .xls) as schedule views.

Pick one or more workbooks, then tick every tab to bring in. All of them
import together, as one undo.

Reads the workbook directly - no CSV needed. Cell colors are left out.
Keeps text, borders, merged cells, column widths and bold.
Uses the sheet's print area; skips hidden rows/columns and unused rows.

Each schedule remembers its Excel file. Save the workbook in Excel, then
click, pick it in the list and Reload: it updates in place on its sheets.
"""
__title__ = "Excel\nSchedules"
__author__ = "RJA Engineering"

import datetime
import json
import os
import re
import tempfile
import zipfile
from xml.etree import ElementTree

import xlrd

import revit_helpers
import sizer_dialogs
import ui_helpers

# ---- settings -------------------------------------------------------------
TITLE = "Excel Schedules"
PREFIX = "XL - "            # schedule name = PREFIX + file name + sheet name
TEXT_FACTOR = 0.9           # Excel 10 pt -> 9.0 = 3/32" (Revit uses 96 per inch)
FONT = "Arial"
# Excel decides which lines are thin or thick; these set how heavy each one
# is, matched to the RJA panel schedules. The first style found is used.
THICK_STYLES = ("Schedule-Wide", "Schedule - Wide", "Wide Lines")
THIN_STYLES = ("Thin Lines",)
TEMPLATE_FOLDER = "Z - Template Design Folder"   # warn before opening these
PX = 1.0 / 96.0 / 12.0      # one Excel pixel, in feet
EXCEL_TYPES = (".xlsx", ".xlsm", ".xls", ".xltx", ".xltm", ".xlt")
MAX_SCAN = 2000000          # cells looked at on one sheet
MAX_CELLS = 50000           # cells drawn in one schedule
PLACEHOLDERS = ("", "-", "0", "#DIV/0!", "#N/A", "#VALUE!", "#REF!",
                "#NAME?", "#NUM!", "#NULL!")


# ---- new Excel files (.xlsx / .xlsm) --------------------------------------
# These classes offer the same few attributes xlrd gives for .xls files, so
# read_sheet() below treats both formats the same way.
class Bag(object):
    def __init__(self, **kw):
        self.__dict__.update(kw)


BORDERS = {"thin": 1, "medium": 2, "dashed": 3, "dotted": 4, "thick": 5,
           "double": 6, "hair": 7, "mediumDashed": 8, "dashDot": 9,
           "mediumDashDot": 10, "dashDotDot": 11, "mediumDashDotDot": 12,
           "slantDashDot": 13}
ALIGN = {"left": 1, "center": 2, "right": 3, "fill": 4, "justify": 5,
         "centerContinuous": 6, "distributed": 7}
BUILTIN_FORMATS = {
    0: "General", 1: "0", 2: "0.00", 3: "#,##0", 4: "#,##0.00", 9: "0%",
    10: "0.00%", 12: "# ?/?", 13: "# ??/??", 37: "#,##0", 38: "#,##0",
    39: "#,##0.00", 40: "#,##0.00", 49: "@"}


def tag(e):
    return e.tag.split("}")[-1]


def kids(e, name):
    return [k for k in e if tag(k) == name] if e is not None else []


def kid(e, name):
    k = kids(e, name)
    return k[0] if k else None


def yes(e, name):
    return e is not None and e.get(name) in ("1", "true")


def rich_text(e):
    """Text of a string item, without phonetic hints."""
    out = []
    for k in e:
        if tag(k) == "t":
            out.append(k.text or "")
        elif tag(k) == "r":
            out.extend(t.text or "" for t in kids(k, "t"))
    return "".join(out)


def col_index(letters):
    n = 0
    for ch in letters.upper():
        n = n * 26 + ord(ch) - 64
    return n - 1


def cell_index(ref):
    m = re.match(r"\$?([A-Za-z]+)\$?(\d+)$", ref)
    r, c = int(m.group(2)) - 1, col_index(m.group(1))
    if r >= 1048576 or c >= 16384:
        raise ValueError("cell %s is outside the size of an Excel sheet" % ref)
    return r, c


def is_date_format(fid, fmt):
    if 14 <= fid <= 22 or 45 <= fid <= 47:
        return True
    bare = re.sub(r'"[^"]*"|\\.|\[[^\]]*\]|General', "", fmt or "")
    return re.search(r"[dmyhs]", bare, re.I) is not None


class XlsxSheet(object):
    def __init__(self, book, name, visible, root):
        self.name = name
        self.visibility = 0 if visible else 1
        self.colinfo_map, self.rowinfo_map = {}, {}
        self.merged_cells, self._cells = [], {}
        self._colxf, self._rowxf = {}, {}
        f = kid(root, "sheetFormatPr")
        self.defcolwidth = None
        self._rowpt = None
        if f is not None:
            if f.get("defaultColWidth"):
                self.defcolwidth = float(f.get("defaultColWidth"))
            if f.get("defaultRowHeight"):
                self._rowpt = float(f.get("defaultRowHeight"))
        for c in kids(kid(root, "cols"), "col"):
            w = float(c.get("width") or self.defcolwidth or 9.14)
            for i in range(int(c.get("min")) - 1,
                           min(int(c.get("max")), 1024)):
                self.colinfo_map[i] = Bag(width=w * 256,
                                          hidden=yes(c, "hidden"))
                self._colxf[i] = int(c.get("style") or 0)
        for m in kids(kid(root, "mergeCells"), "mergeCell"):
            a, _, b = m.get("ref").partition(":")
            r0, c0 = cell_index(a)
            r1, c1 = cell_index(b or a)
            self.merged_cells.append((r0, r1 + 1, c0, c1 + 1))

        formulas = uncalculated = 0
        last_r = last_c = r = -1
        for row in kids(kid(root, "sheetData"), "row"):
            r = int(row.get("r")) - 1 if row.get("r") else r + 1
            pt = float(row.get("ht") or self._rowpt or 12.75)
            self.rowinfo_map[r] = Bag(height=pt * 20,
                                      hidden=yes(row, "hidden"))
            if yes(row, "customFormat"):
                self._rowxf[r] = int(row.get("s") or 0)
            c = -1
            for e in kids(row, "c"):
                c = cell_index(e.get("r"))[1] if e.get("r") else c + 1
                xf = int(e.get("s") or 0)
                v = kid(e, "v")
                if kid(e, "f") is not None:
                    formulas += 1
                    uncalculated += v is None or (
                        not v.text and e.get("t") != "str")
                x = self._read(book, e, v, xf)
                self._cells[(r, c)] = x
                b = book.xf_list[xf].border
                if x.value != "" or b.left_line_style or \
                        b.right_line_style or b.top_line_style or \
                        b.bottom_line_style:
                    last_r, last_c = max(last_r, r), max(last_c, c)
        self.nrows, self.ncols = last_r + 1, last_c + 1
        self.uncalculated = formulas > 0 and formulas == uncalculated

    def _read(self, book, e, v, xf):
        kind = e.get("t") or "n"
        text = v.text if v is not None and v.text is not None else ""
        if kind == "inlineStr":
            i = kid(e, "is")
            text = rich_text(i) if i is not None else ""
        elif kind == "s" and text:
            text = book.strings[int(text)]
        if text == "":
            return Bag(ctype=xlrd.XL_CELL_BLANK, value="", xf_index=xf)
        if kind in ("s", "str", "inlineStr"):
            return Bag(ctype=xlrd.XL_CELL_TEXT, value=text, xf_index=xf)
        if kind == "e":
            return Bag(ctype=XLSX_ERROR, value=text, xf_index=xf)
        if kind == "b":
            return Bag(ctype=xlrd.XL_CELL_BOOLEAN, value=int(text),
                       xf_index=xf)
        if kind == "d":
            return Bag(ctype=xlrd.XL_CELL_TEXT, value=text[:10], xf_index=xf)
        date = book.xf_list[xf].is_date
        return Bag(ctype=xlrd.XL_CELL_DATE if date else xlrd.XL_CELL_NUMBER,
                   value=float(text), xf_index=xf)

    def cell(self, r, c):
        x = self._cells.get((r, c))
        if x is None:
            x = Bag(ctype=xlrd.XL_CELL_EMPTY, value="",
                    xf_index=self._rowxf.get(r, self._colxf.get(c, 0)))
        return x


XLSX_ERROR = 99     # an error cell that already holds its text, "#DIV/0!"


class XlsxBook(object):
    def __init__(self, path):
        # hand zipfile an open file: given a path, IronPython's zipfile
        # keeps the file locked afterwards
        f = open(path, "rb")
        try:
            self._load(zipfile.ZipFile(f))
        finally:
            f.close()

    def _load(self, z):
        parts = dict((n.lower(), n) for n in z.namelist())

        def xml(name):
            real = parts.get(name.lower())
            if not real:
                return None
            if z.getinfo(real).file_size > 200 * 1024 * 1024:
                raise ValueError("the workbook is too large")
            data = z.read(real)
            # Excel never writes one; it can blow a tiny file up to gigabytes
            if b"<!DOCTYPE" in data.replace(b"\0", b""):
                raise ValueError("this is not a normal Excel file")
            return ElementTree.fromstring(data)

        wb = xml("xl/workbook.xml")
        if wb is None:
            raise ValueError("this Excel format is not supported - save it "
                             "as .xlsx")
        self.datemode = 1 if yes(kid(wb, "workbookPr"), "date1904") else 0
        self.strings = [rich_text(si) for si in
                        kids(xml("xl/sharedStrings.xml"), "si")]
        self._styles(xml("xl/styles.xml"))

        targets = {}
        for rel in kids(xml("xl/_rels/workbook.xml.rels"), "Relationship"):
            t = rel.get("Target")
            targets[rel.get("Id")] = (
                rel.get("Type").split("/")[-1],
                t.lstrip("/") if t.startswith("/") else "xl/" + t)
        self._sheets, self._areas = [], {}
        for s in kids(kid(wb, "sheets"), "sheet"):
            rid = [v for k, v in s.attrib.items() if k.endswith("}id")][0]
            kind, target = targets[rid]
            root = xml(target) if kind == "worksheet" else None
            self._sheets.append(XlsxSheet(
                self, s.get("name"),
                root is not None and
                s.get("state", "visible") == "visible",
                root if root is not None else ElementTree.Element("none")))
        for n in kids(kid(wb, "definedNames"), "definedName"):
            if n.get("name", "").lower() == "_xlnm.print_area" and \
                    n.get("localSheetId"):
                i = int(n.get("localSheetId"))
                self._areas[i] = self._boxes(n.text or "", self._sheets[i])

    def _boxes(self, text, sh):
        """'MECH!$A$1:$P$115,...' -> [(row0, row1, col0, col1)]"""
        out = []
        for a, b, c, d in re.findall(
                r"!\$?([A-Z]*)\$?(\d*)(?::\$?([A-Z]*)\$?(\d*))?(?=,|$)",
                text):
            if not a and not b:
                continue
            if not c and not d:
                c, d = a, b
            out.append((int(b) - 1 if b else 0, int(d) if d else sh.nrows,
                        col_index(a) if a else 0,
                        col_index(c) + 1 if c else sh.ncols))
        return out

    def _styles(self, root):
        formats = dict(BUILTIN_FORMATS)
        for n in kids(kid(root, "numFmts"), "numFmt"):
            formats[int(n.get("numFmtId"))] = n.get("formatCode")
        self.font_list = []
        for f in kids(kid(root, "fonts"), "font"):
            sz, b = kid(f, "sz"), kid(f, "b")
            self.font_list.append(Bag(
                height=float(sz.get("val")) * 20 if sz is not None else 220,
                bold=b is not None and
                b.get("val", "1") not in ("0", "false")))
        if not self.font_list:
            self.font_list = [Bag(height=220, bold=False)]
        borders = []
        for b in kids(kid(root, "borders"), "border"):
            side = {}
            for k in b:
                side[tag(k)] = BORDERS.get(k.get("style"), 0)
            borders.append(Bag(
                left_line_style=side.get("left", side.get("start", 0)),
                right_line_style=side.get("right", side.get("end", 0)),
                top_line_style=side.get("top", 0),
                bottom_line_style=side.get("bottom", 0)))
        none = Bag(left_line_style=0, right_line_style=0,
                   top_line_style=0, bottom_line_style=0)
        self.xf_list, self.format_map = [], {}
        for x in kids(kid(root, "cellXfs"), "xf") or \
                [ElementTree.Element("xf")]:
            fid = int(x.get("numFmtId") or 0)
            fmt = formats.get(fid, "General")
            self.format_map[fid] = Bag(format_str=fmt)
            al = kid(x, "alignment")
            self.xf_list.append(Bag(
                format_key=fid, font_index=int(x.get("fontId") or 0),
                is_date=is_date_format(fid, fmt),
                border=borders[int(x.get("borderId") or 0)]
                if borders else none,
                alignment=Bag(
                    hor_align=ALIGN.get(al.get("horizontal"), 0)
                    if al is not None else 0,
                    text_wrapped=yes(al, "wrapText"))))

    def print_boxes(self, i):
        return self._areas.get(i, [])

    def sheet_names(self):
        return [s.name for s in self._sheets]

    def sheets(self):
        return self._sheets

    def sheet_by_index(self, i):
        return self._sheets[i]


def open_book(path):
    """Open either format. Goes by the file's content, not its extension."""
    with open(path, "rb") as f:
        head = f.read(4)
    if head[:2] == b"PK":
        return XlsxBook(path)
    try:
        return xlrd.open_workbook(path, formatting_info=True)
    except xlrd.XLRDError as ex:
        if "encrypt" in str(ex).lower() or "workbook" in str(ex).lower():
            raise ValueError("Excel could not be read - is the file password "
                             "protected? (%s)" % ex)
        raise


# ---- reading Excel --------------------------------------------------------
# Arial character widths, % of the font size, for characters 32-126
ARIAL = (28, 28, 35, 56, 56, 89, 67, 19, 33, 33, 39, 58, 28, 33, 28, 28, 56,
    56, 56, 56, 56, 56, 56, 56, 56, 56, 28, 28, 58, 58, 58, 56, 102, 67, 67,
    72, 72, 67, 61, 78, 72, 28, 50, 67, 56, 83, 72, 78, 67, 78, 72, 67, 61,
    72, 67, 94, 67, 67, 61, 28, 28, 28, 47, 56, 33, 56, 56, 50, 56, 56, 28,
    56, 56, 22, 22, 50, 22, 83, 56, 56, 56, 56, 33, 50, 28, 56, 50, 72, 50,
    50, 50, 33, 26, 33, 58)
ARIAL_BOLD = (28, 33, 47, 56, 56, 89, 72, 24, 33, 33, 39, 58, 28, 33, 28, 28,
    56, 56, 56, 56, 56, 56, 56, 56, 56, 56, 33, 33, 58, 58, 58, 61, 98, 72,
    72, 72, 72, 67, 61, 78, 72, 28, 56, 72, 61, 83, 72, 78, 67, 78, 72, 67,
    61, 72, 67, 94, 67, 67, 61, 33, 28, 33, 58, 56, 33, 56, 61, 56, 61, 56,
    33, 61, 61, 28, 28, 56, 28, 89, 61, 61, 61, 61, 39, 56, 33, 61, 56, 78,
    56, 56, 50, 39, 28, 39, 58)


def heavier(a, b):
    """The Excel border that wins where two cells share an edge."""
    return a if (a in (2, 5, 6) or b == 0) else b


def text_px(t, pt, bold, margin=4):
    """Width the text needs in a Revit cell, in Excel pixels."""
    table = ARIAL_BOLD if bold else ARIAL
    em = pt * TEXT_FACTOR * 1.4
    pct = max(sum(table[ord(ch) - 32] if 32 <= ord(ch) < 127 else 75
                  for ch in line) for line in t.split("\n"))
    return pct * em / 100.0 + margin


def spill(row, widths, free):
    """Which cells the text in one row runs into, the way Excel shows it.

    row: that row's cells, left to right. free(j): cell j is empty and not
    merged. Returns [(first col, last col)] and moves the text to the first.
    """
    out, taken = [], set()

    def ok(j):
        return 0 <= j < len(row) and j not in taken and free(j)

    for j, x in enumerate(row):
        if not x["t"] or not x["spills"] or j in taken:
            continue
        need = text_px(x["t"], x["pt"], x["b"],
                       4 if x["h"] == "C" else 8)
        a = b = j
        while sum(widths[a:b + 1]) < need:
            left = x["h"] in ("R", "C") and ok(a - 1)
            right = x["h"] in ("L", "C") and ok(b + 1)
            if x["h"] == "C":       # centered headings stay in their box
                left = left and not (row[a]["bd"][0] or
                                     row[a - 1]["bd"][1])
                right = right and not (row[b]["bd"][1] or
                                       row[b + 1]["bd"][0])
            if not left and not right:
                break
            if left:
                a -= 1
            if right:
                b += 1
        if b > a:
            out.append((a, b))
            taken.update(range(a, b + 1))
            if a != j:
                for k in ("t", "pt", "b", "h"):
                    row[a][k] = x[k]
                x["t"] = ""
    return out


def fmt_fraction(v, max_den):
    """0.5 -> 1/2, 1.5 -> 1-1/2 (closest fraction up to max_den)."""
    sign = "-" if v < 0 else ""
    v = abs(v)
    whole = int(v)
    rest = v - whole
    best = (rest, 0, 1)
    for d in range(1, max_den + 1):
        n = int(round(rest * d))
        err = abs(rest - float(n) / d)
        if err < best[0] - 1e-9:
            best = (err, n, d)
    n, d = best[1], best[2]
    if n == d:
        whole, n = whole + 1, 0
    if n == 0:
        return "%s%d" % (sign, whole)
    if whole == 0:
        return "%s%d/%d" % (sign, n, d)
    return "%s%d-%d/%d" % (sign, whole, n, d)


def fmt_number(v, fmt):
    f = (fmt or "General").split(";")[0]
    if "?/" in f:
        return fmt_fraction(v, 99 if "??" in f.split("/")[-1] else 9)
    bare = f.replace("_)", "").replace("\\", "").replace('"', "")
    digits = "".join(c for c in bare if c in "0#.,%")
    if "0" in digits:
        pct = "%" in digits
        dec = 0
        if "." in digits:
            dec = len([c for c in digits.split(".")[1] if c in "0#"])
        if pct:
            v = v * 100.0
        # round half up like Excel
        q = 10 ** dec
        v = (int(abs(v) * q + 0.5 + 1e-9) / float(q)) * (-1 if v < 0 else 1)
        s = ("%." + str(dec) + "f") % v
        if "," in digits:
            head, _, tail = s.partition(".")
            neg = head.startswith("-")
            head = head.lstrip("-")
            parts = []
            while len(head) > 3:
                parts.insert(0, head[-3:])
                head = head[:-3]
            s = ("-" if neg else "") + ",".join([head] + parts)
            s += ("." + tail) if tail else ""
        return s + ("%" if pct else "")
    if abs(v - round(v)) < 1e-9:
        return "%d" % int(round(v))
    return ("%.10g" % v)


def cell_text(book, sh, r, c):
    x = sh.cell(r, c)
    if x.ctype == xlrd.XL_CELL_TEXT:
        return x.value.strip()
    if x.ctype == XLSX_ERROR:
        return x.value
    if x.ctype == xlrd.XL_CELL_ERROR:
        return xlrd.error_text_from_code.get(x.value, "#ERR")
    if x.ctype == xlrd.XL_CELL_BOOLEAN:
        return "TRUE" if x.value else "FALSE"
    if x.ctype == xlrd.XL_CELL_DATE:
        t = xlrd.xldate_as_tuple(x.value, book.datemode)
        if t[0] == 0:
            return "%d:%02d" % (t[3], t[4])
        return "%d/%d/%d" % (t[1], t[2], t[0])
    if x.ctype == xlrd.XL_CELL_NUMBER:
        key = book.xf_list[x.xf_index].format_key
        return fmt_number(x.value, book.format_map[key].format_str)
    return ""


def print_areas(book, sheet_index, sh):
    """The sheet's print area(s) as [(row0, row1, col0, col1)], end-exclusive.

    Empty list when no print area is set in Excel.
    """
    if isinstance(book, XlsxBook):
        clipped = [(a, min(b, sh.nrows), c, min(d, sh.ncols))
                   for a, b, c, d in book.print_boxes(sheet_index)]
        return [x for x in clipped if x[0] < x[1] and x[2] < x[3]]
    for n in book.name_obj_list:
        if n.name.lower() == "print_area" and n.scope == sheet_index \
                and n.result is not None and n.result.value:
            out = []
            for ref in n.result.value:
                co = ref.coords
                box = (co[2], min(co[3], sh.nrows),
                       co[4], min(co[5], sh.ncols))
                if box[0] < box[1] and box[2] < box[3]:
                    out.append(box)
            return out
    return []


def area_text(areas):
    if not areas:
        return "none set - whole sheet"
    return ", ".join("%s%d:%s%d" % (
        xlrd.colname(a[2]), a[0] + 1, xlrd.colname(a[3] - 1), a[1])
        for a in areas)


def used_box(book, sh):
    """The part of a sheet holding text or borders (when no print area)."""
    rr, cc = [], []
    for r in range(sh.nrows):
        for c in range(sh.ncols):
            x = sh.cell(r, c)
            b = book.xf_list[x.xf_index].border
            if str_strip(x.value) or b.left_line_style or \
                    b.right_line_style or b.top_line_style or \
                    b.bottom_line_style:
                rr.append(r)
                cc.append(c)
    if not rr:
        return 0, 0, 0, 0
    return min(rr), max(rr) + 1, min(cc), max(cc) + 1


def str_strip(v):
    return v.strip() if hasattr(v, "strip") else True


def read_sheet(book, sheet_name):
    """Return a plain description of the table, no colors."""
    names = book.sheet_names()
    si = names.index(sheet_name)
    sh = book.sheet_by_index(si)
    if getattr(sh, "uncalculated", False):
        raise ValueError("the formulas have no saved results - open the "
                         "workbook in Excel and save it")
    areas = print_areas(book, si, sh)
    too_big = ValueError("the sheet is too large for a schedule - set a print "
                         "area in Excel")
    if not areas and sh.nrows * sh.ncols > MAX_SCAN:
        raise too_big
    boxes = areas or [used_box(book, sh)]
    all_rows = sorted(set(r for b in boxes for r in range(b[0], b[1])))
    all_cols = sorted(set(c for b in boxes for c in range(b[2], b[3])))
    if not all_rows or not all_cols:
        raise ValueError("the sheet is empty")
    if len(all_rows) * len(all_cols) > MAX_SCAN:
        raise too_big
    r0, r1 = all_rows[0], all_rows[-1] + 1
    c0, c1 = all_cols[0], all_cols[-1] + 1

    cols = [c for c in all_cols
            if not (c in sh.colinfo_map and sh.colinfo_map[c].hidden)]
    merges = [m for m in sh.merged_cells
              if m[0] < r1 and m[1] > r0 and m[2] < c1 and m[3] > c0]
    merge_rows = set()
    for m in merges:
        merge_rows.update(range(m[0], m[1]))

    texts, rows, errors, skipped, carry = {}, [], [], 0, {}
    for r in all_rows:
        info = sh.rowinfo_map.get(r)
        if info is not None and info.hidden:
            continue
        row = dict((c, cell_text(book, sh, r, c)) for c in cols)
        # Unused = only zeros, dashes or formula errors. Truly blank rows are
        # spacers and often carry a border, so they stay.
        if r not in merge_rows and any(row.values()) and \
                all(t in PLACEHOLDERS for t in row.values()):
            skipped += 1
            if rows:
                carry[rows[-1]] = r
            continue
        rows.append(r)
        texts[r] = row
        for c in cols:
            if row[c].startswith("#") and row[c] in PLACEHOLDERS:
                errors.append("%s%d" % (xlrd.colname(c), r + 1))

    if len(rows) * len(cols) > MAX_CELLS:
        raise too_big

    def width(c):
        info = sh.colinfo_map.get(c)
        chars = info.width / 256.0 if info else (sh.defcolwidth or 9.14)
        return max(int(round(chars * 7)), 8)

    cells, spans, covered = [], [], set()
    ri = dict((r, i) for i, r in enumerate(rows))
    ci = dict((c, i) for i, c in enumerate(cols))
    for m in merges:
        rr = [ri[r] for r in range(m[0], m[1]) if r in ri]
        cc = [ci[c] for c in range(m[2], m[3]) if c in ci]
        if rr and cc:
            for i in rr:
                for j in cc:
                    covered.add((i, j))
            if len(rr) > 1 or len(cc) > 1:
                spans.append([rr[0], cc[0], rr[-1], cc[-1]])

    widths = [width(c) for c in cols]
    heights, extra = [], {}
    for i, r in enumerate(rows):
        biggest = 0
        line = []
        for j, c in enumerate(cols):
            xf = book.xf_list[sh.cell(r, c).xf_index]
            font = book.font_list[xf.font_index]
            b = xf.border
            t = texts[r][c]
            pt = font.height / 20.0
            if t:
                biggest = max(biggest, pt)
            bottom = b.bottom_line_style
            if r in carry:
                under = book.xf_list[
                    sh.cell(carry[r], c).xf_index].border.bottom_line_style
                bottom = heavier(bottom, under)
            al = xf.alignment.hor_align
            is_text = sh.cell(r, c).ctype == xlrd.XL_CELL_TEXT
            line.append({
                "r": i, "c": j, "t": t, "pt": pt, "b": bool(font.bold),
                "h": {1: "L", 2: "C", 3: "R", 6: "C"}.get(
                    al, "L" if is_text else "R"),
                "spills": is_text and al != 6 and (i, j) not in covered and
                not xf.alignment.text_wrapped,
                "wrap": bool(xf.alignment.text_wrapped),
                "bd": [b.left_line_style, b.right_line_style,
                       b.top_line_style, bottom]})
            # "Center Across Selection": same look as merged cells
            if t and al == 6 and (i, j) not in covered:
                k = j
                while k + 1 < len(cols) and (i, k + 1) not in covered \
                        and not texts[r][cols[k + 1]] and book.xf_list[
                            sh.cell(r, cols[k + 1]).xf_index
                        ].alignment.hor_align == 6:
                    k += 1
                if k > j:
                    spans.append([i, j, i, k])
                    covered.update((i, q) for q in range(j, k + 1))
        for j, k in spill(line, widths, lambda q: not line[q]["t"] and
                          (i, q) not in covered):
            spans.append([i, j, i, k])
            covered.update((i, q) for q in range(j, k + 1))
        # Revit cuts text that is a hair too wide, so remember what each
        # column is short by (a quarter wider at most)
        ends = dict((sp[1], sp[3]) for sp in spans if sp[0] == i)
        for j, x in enumerate(line):
            k = ends.get(j, j)
            if x["t"] and not x["wrap"] and x["t"] not in PLACEHOLDERS and \
                    ((i, j) not in covered or j in ends):
                short = text_px(x["t"], x["pt"], x["b"]) - \
                    sum(widths[j:k + 1])
                if short > 0:
                    extra[k] = max(extra.get(k, 0),
                                   min(short, widths[k] * 0.25))
        cells.extend(line)
        info = sh.rowinfo_map.get(r)
        px = info.height / 20.0 * 96 / 72 if info else 17
        heights.append(max(px, biggest * 1.9))

    widths = [int(w + extra.get(j, 0) + 0.99) if j in extra else w
              for j, w in enumerate(widths)]
    return {"widths": widths, "heights": heights,
            "cells": cells, "spans": spans, "errors": errors,
            "skipped": skipped, "rows": len(rows),
            "area": area_text(areas)}


def sheet_choices(book):
    """[(sheet name, print area text)] for the visible, non-empty sheets."""
    return [(sh.name, area_text(print_areas(book, i, sh)))
            for i, sh in enumerate(book.sheets())
            if sh.visibility == 0 and sh.nrows > 0]


def copy_to_temp(path):
    """Copy first so a workbook that is open in Excel can still be read."""
    from System.IO import FileStream, FileMode, FileAccess, FileShare
    tmp = os.path.join(tempfile.gettempdir(), "rja_xl_%s.tmp" %
                       datetime.datetime.now().strftime("%H%M%S%f"))
    src = FileStream(path, FileMode.Open, FileAccess.Read,
                     FileShare.ReadWrite)
    try:
        dst = FileStream(tmp, FileMode.Create)
        try:
            src.CopyTo(dst)
        except Exception:
            dst.Close()
            remove_temp(tmp)
            raise
        finally:
            dst.Close()
    finally:
        src.Close()
    return tmp


def remove_temp(tmp):
    """A leftover temp copy must never stop an import."""
    try:
        os.remove(tmp)
    except EnvironmentError:
        pass


# ---- writing Revit --------------------------------------------------------
def line_styles(DB, doc):
    """Excel border number -> Revit line style id."""
    lines = doc.Settings.Categories.get_Item(DB.BuiltInCategory.OST_Lines)
    found = {}
    for sub in lines.SubCategories:
        # the category id, not its GraphicsStyle id: Revit accepts either
        # but draws every line thin when given the GraphicsStyle
        found[sub.Name.strip("<>")] = sub.Id
    none = DB.ElementId.InvalidElementId

    def first(*names):
        for n in names:
            if n in found:
                return found[n]
        return none

    thin = first(*THIN_STYLES)
    thick = first(*THICK_STYLES)

    def pick(n):
        if n == 0:
            return none
        # 2 medium, 5 thick, 6 double, 8/10/12 medium dashes
        return thick if n in (2, 5, 6, 8, 10, 12) else thin
    return pick


def new_schedule(DB, doc, name):
    """A schedule that never lists elements; the table lives in its header."""
    vs = DB.ViewSchedule.CreateSchedule(
        doc, DB.ElementId(DB.BuiltInCategory.OST_GenericModel))
    vs.Name = name
    d = vs.Definition
    want = DB.ElementId(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
    field = None
    for sf in d.GetSchedulableFields():
        if sf.ParameterId == want:
            field = d.AddField(sf)
            break
    d.AddFilter(DB.ScheduleFilter(
        field.FieldId, DB.ScheduleFilterType.Equal, "XL IMPORT - NO ROWS"))
    d.ShowTitle = True
    d.ShowHeaders = False
    return vs


def fill_schedule(DB, doc, vs, data):
    """Rebuild the header section from data. Call inside a transaction."""
    vs.Definition.ShowTitle = True
    vs.Definition.ShowGridLines = True   # off hides every border
    doc.Regenerate()
    sec = vs.GetTableData().GetSectionData(DB.SectionType.Header)
    nr, nc = data["rows"], len(data["widths"])

    # reset to a single cell
    while sec.NumberOfRows > 1:
        sec.RemoveRow(sec.LastRowNumber)
    while sec.NumberOfColumns > 1:
        sec.RemoveColumn(sec.LastColumnNumber)
    r0, c0 = sec.FirstRowNumber, sec.FirstColumnNumber
    sec.ClearCell(r0, c0)

    total = sum(data["widths"]) * PX
    vs.Definition.GetField(0).GridColumnWidth = total
    vs.Definition.GetField(0).SheetColumnWidth = total
    doc.Regenerate()
    sec = vs.GetTableData().GetSectionData(DB.SectionType.Header)

    for _ in range(nc - 1):
        sec.InsertColumn(sec.LastColumnNumber + 1
                         if sec.CanInsertColumn(sec.LastColumnNumber + 1)
                         else sec.LastColumnNumber)
    for _ in range(nr - 1):
        sec.InsertRow(sec.LastRowNumber + 1
                      if sec.CanInsertRow(sec.LastRowNumber + 1)
                      else sec.LastRowNumber)
    for j, w in enumerate(data["widths"]):
        sec.SetColumnWidth(c0 + j, w * PX)
    for i, h in enumerate(data["heights"]):
        sec.SetRowHeight(r0 + i, h * PX)

    # neighbors share an edge: the heavier Excel border wins
    grid = dict(((x["r"], x["c"]), list(x["bd"])) for x in data["cells"])
    for (i, j), bd in list(grid.items()):
        right = grid.get((i, j + 1))
        if right is not None:
            bd[1] = right[0] = heavier(bd[1], right[0])
        below = grid.get((i + 1, j))
        if below is not None:
            bd[3] = below[2] = heavier(bd[3], below[2])

    # a merged block takes its outer edges from the cells around its rim
    span_at = {}
    for s in data["spans"]:
        span_at[(s[0], s[1])] = s
        for i in range(s[0], s[2] + 1):
            for j in range(s[1], s[3] + 1):
                bd = grid[(i, j)]
                bd[0] = grid[(i, s[1])][0] if j == s[1] else 0
                bd[1] = bd[1] if j == s[3] else 0
                bd[2] = bd[2] if i == s[0] else 0
                bd[3] = bd[3] if i == s[2] else 0
        grid[(s[0], s[1])] = [grid[(s[0], s[1])][0],
                              grid[(s[0], s[3])][1],
                              grid[(s[0], s[1])][2],
                              grid[(s[2], s[1])][3]]

    pick = line_styles(DB, doc)
    H = {"L": DB.HorizontalAlignmentStyle.Left,
         "C": DB.HorizontalAlignmentStyle.Center,
         "R": DB.HorizontalAlignmentStyle.Right}
    for x in data["cells"]:
        r, c = r0 + x["r"], c0 + x["c"]
        bd = grid[(x["r"], x["c"])]
        st = DB.TableCellStyle()
        op = DB.TableCellStyleOverrideOptions()
        op.Font = op.FontSize = op.Bold = True
        op.HorizontalAlignment = op.VerticalAlignment = True
        op.BorderLeftLineStyle = op.BorderRightLineStyle = True
        op.BorderTopLineStyle = op.BorderBottomLineStyle = True
        st.SetCellStyleOverrideOptions(op)
        st.FontName = FONT
        st.TextSize = x["pt"] * TEXT_FACTOR
        st.IsFontBold = x["b"]
        st.FontHorizontalAlignment = H[x["h"]]
        st.FontVerticalAlignment = DB.VerticalAlignmentStyle.Middle
        st.BorderLeftLineStyle = pick(bd[0])
        st.BorderRightLineStyle = pick(bd[1])
        st.BorderTopLineStyle = pick(bd[2])
        st.BorderBottomLineStyle = pick(bd[3])
        sec.SetCellStyle(r, c, st)
        if x["t"]:
            sec.SetCellText(r, c, x["t"])
    for s in data["spans"]:
        sec.MergeCells(DB.TableMergedCell(
            r0 + s[0], c0 + s[1], r0 + s[2], c0 + s[3]))


# ---- the link back to Excel, stored on the schedule itself ----------------
SCHEMA_ID = "6f0c1f0a-5d0e-4a53-9a5b-2c7f3e1d8b46"


def link_schema():
    from System import Guid, String
    from Autodesk.Revit.DB import ExtensibleStorage as ES
    schema = ES.Schema.Lookup(Guid(SCHEMA_ID))
    if schema is None:
        b = ES.SchemaBuilder(Guid(SCHEMA_ID))
        b.SetSchemaName("RJAExcelScheduleLink")
        b.SetReadAccessLevel(ES.AccessLevel.Public)
        b.SetWriteAccessLevel(ES.AccessLevel.Public)
        b.AddSimpleField("Link", String)
        schema = b.Finish()
    return schema


def on_a_drive(path):
    return re.match(r"[A-Za-z]:[\\/]", path) is not None


def excel_type(path):
    return os.path.splitext(path)[1].lower() in EXCEL_TYPES


def link_ok(path):
    """Is this stored path an Excel file that is there?

    The path comes from the model, which may be another firm's, so it is
    checked before the disk is touched: a server path would make Windows sign
    in to that server just by listing the schedules.
    """
    return on_a_drive(path) and excel_type(path) and os.path.isfile(path)


# what the list shows for a link that cannot be used -> what to do about it
LINK_FAULTS = {
    "File not found": "file not found, use Change File",
    "Server path": "the link is a server path, use Change File and pick the "
                   "workbook from a drive letter, such as G:"}


def link_fault(path):
    """None for a usable link, else its LINK_FAULTS key. A server path is
    named without touching the server."""
    if re.match(r"[\\/]{2}", path):
        return "Server path"
    return None if link_ok(path) else "File not found"


def get_link(vs):
    """{'path', 'sheet', 'stamp'} or None, also for a damaged link."""
    from System import String
    e = vs.GetEntity(link_schema())
    if not e.IsValid():
        return None
    return read_link(e.Get[String]("Link"))


def read_link(text):
    try:
        link = json.loads(text)
        for key in ("path", "sheet", "stamp"):
            link[key].strip         # all three are text
        return link
    except (ValueError, TypeError, KeyError, AttributeError):
        return None


def link_text(path, sheet, stamp, area):
    # ensure_ascii=False: without it IronPython's json raises on any name
    # holding a character such as e acute, a degree sign or a slashed O
    return json.dumps({"path": path, "sheet": sheet, "stamp": stamp,
                       "area": area}, ensure_ascii=False)


def set_link(vs, path, sheet, stamp, area):
    from System import String
    from Autodesk.Revit.DB import ExtensibleStorage as ES
    e = ES.Entity(link_schema())
    e.Set[String]("Link", link_text(path, sheet, stamp, area))
    vs.SetEntity(e)


def file_stamp(path):
    return "%d-%d" % (int(os.path.getmtime(path)), os.path.getsize(path))


def status(link):
    if link is None:
        return "Not linked"
    fault = link_fault(link["path"])
    if fault:
        return fault
    try:
        changed = file_stamp(link["path"]) != link["stamp"]
    except EnvironmentError:        # the drive dropped out since the check
        return "File not found"
    return "Changed in Excel" if changed else "Up to date"


class Source(object):
    """One workbook, opened once however many of its tabs are used."""
    def __init__(self, path):
        if not on_a_drive(path):
            raise ValueError("open it from a drive letter, such as G:, not "
                             "from a server path")
        if not excel_type(path):    # or it would import and never reload
            raise ValueError("not an Excel file type this tool reads, save "
                             "it as .xlsx")
        self.path = path
        self.stamp = file_stamp(path)
        tmp = copy_to_temp(path)
        try:
            self.book = open_book(tmp)
            self.tabs = sheet_choices(self.book)
        except (zipfile.BadZipfile, ElementTree.ParseError, KeyError,
                xlrd.XLRDError, xlrd.compdoc.CompDocError):
            raise ValueError("damaged, or not a real Excel file - open it in "
                             "Excel, save it as .xlsx and try again")
        finally:
            remove_temp(tmp)

    def read(self, sheet):
        if sheet not in [n for n, _ in self.tabs]:
            raise ValueError('tab "%s" was renamed, hidden or emptied - pick '
                             'this schedule, click Change File and pick its '
                             'tab' % sheet)
        data = read_sheet(self.book, sheet)
        if not data["rows"]:
            raise ValueError("every row on the sheet is unused")
        return data


def imported(DB, doc):
    """Every schedule this tool made: [(view, link)], by name."""
    out = []
    for v in DB.FilteredElementCollector(doc).OfClass(DB.ViewSchedule):
        link = get_link(v)
        if link is not None or v.Name.startswith(PREFIX):
            out.append((v, link))
    return sorted(out, key=lambda x: x[0].Name)


def view_name(path, sheet):
    name = PREFIX + os.path.splitext(os.path.basename(path))[0] + \
        " - " + sheet.strip()
    for ch in "\\:{}[]|;<>?`~":
        name = name.replace(ch, "_")
    return name


def same_file(a, b):
    return os.path.normcase(a) == os.path.normcase(b)


def same_source(link, path, sheet):
    return same_file(link["path"], path) and link["sheet"] == sheet


def find_schedule(links, path, sheet):
    """Name of the project schedule a tab belongs to, or None when it is new.

    links: {schedule name: its link, or None}. The stored link counts before
    the name: a schedule can be renamed in Revit, or moved to another workbook
    by Change File, and still belong to this tab.
    """
    name = view_name(path, sheet)
    linked = [n for n in sorted(links) if links[n] and
              same_source(links[n], path, sheet)]
    if linked and name not in linked:
        return linked[0]
    return name if name in links else None


# ---- import and reload ----------------------------------------------------
def write_schedule(DB, doc, title, vs, name, src, sheet, data):
    """Fill one schedule in its own transaction; a new one when vs is None."""
    box = [vs]

    def action():
        if box[0] is None:
            box[0] = new_schedule(DB, doc, name)
        fill_schedule(DB, doc, box[0], data)
        set_link(box[0], src.path, sheet, src.stamp, data["area"])

    error = revit_helpers.run_in_transaction(doc, title, action)
    if error:
        raise ValueError(error)


def as_one_undo(doc, title, write):
    """write() fills and returns a list of the names written; one undo."""
    done = []

    def go():
        write(done)
        return {"rollback": not done, "reason": "nothing was written"}

    kept, _, error = revit_helpers.run_group(doc, title, go)
    if done and not kept:
        raise ValueError("Revit undid the whole run: %s" % error)
    return done


def reload_views(DB, doc, items):
    """Reload [(view, link)] as one undo; one bad file never stops the rest.

    Returns (message, True when something needs attention).
    """
    problems, errors, skipped, sources = [], [], [], {}

    def write(done):
        for vs, link in items:
            name = vs.Name
            try:
                if link is None:
                    raise ValueError("not linked - use Change File")
                fault = link_fault(link["path"])
                if fault:
                    raise ValueError(LINK_FAULTS[fault])
                key = os.path.normcase(link["path"])
                if key not in sources:
                    sources[key] = Source(link["path"])
                data = sources[key].read(link["sheet"])
                write_schedule(DB, doc, "Reload " + name, vs, name,
                               sources[key], link["sheet"], data)
            except Exception as ex:
                problems.append("%s: %s" % (name, ex))
                continue
            done.append(name)
            if data["errors"]:
                errors.append("%s: %s" % (name, cell_list(data["errors"])))
            if data["skipped"]:
                skipped.append("%s: %d" % (name, data["skipped"]))

    done = as_one_undo(doc, "Reload Excel Schedules", write)
    return report("Reloaded %d schedule(s)." % len(done) if done
                  else "Nothing was reloaded.", [
        ("NOT reloaded:", problems),
        ("Formula errors, fix in Excel and reload:", errors),
        ("Blank, zero or dash rows left out:", skipped)]), \
        bool(problems or errors)


def cell_list(cells, most=8):
    return ", ".join(cells[:most]) + (
        " and %d more" % (len(cells) - most) if len(cells) > most else "")


def report(first, sections):
    """The result text: first line, then each heading that has lines."""
    out = [first]
    for heading, lines in sections:
        if lines:
            out.append(heading)
            out.extend("  " + x for x in lines)
    return "\n".join(out)


def read_picks(items, picks):
    """Read every picked tab before anything is written.

    items: {schedule name: (view, link)}. picks: [(Source, tab)]. Returns
    (jobs, problems).
    """
    jobs, problems, seen = [], [], set()
    links = dict((n, link) for n, (_, link) in items.items())
    for src, sheet in picks:
        name = find_schedule(links, src.path, sheet) or \
            view_name(src.path, sheet)
        try:
            if name in seen:
                raise ValueError(
                    "another picked tab goes to this same schedule, leave one "
                    "out or rename one of the workbooks (%s)" % src.path)
            data = src.read(sheet)
        except Exception as ex:
            problems.append("%s: %s" % (name, ex))
            continue
        seen.add(name)
        jobs.append(Bag(src=src, sheet=sheet, name=name, data=data,
                        vs=items.get(name, (None, None))[0]))
    return jobs, problems


class Cancelled(Exception):
    """The user closed a question instead of answering it."""


def confirm(jobs, flagged, heading, question, answers, ask):
    """Ask once about the flagged jobs. The second answer leaves them out,
    not the rest; closing the question cancels the import.

    flagged: [(job, what is wrong)]. Returns (jobs to go on with, names left
    out).
    """
    if not flagged:
        return jobs, []
    lines = ["%s: %s" % (j.name, why) for j, why in flagged]
    answer = ask("%s\n\n%s\n\n%s" % (heading, "\n".join(lines), question),
                 *answers)
    if answer is None:
        raise Cancelled()
    if answer:
        return jobs, []
    out = [j for j, _ in flagged]
    return [j for j in jobs if j not in out], [j.name for j in out]


def import_tabs(DB, doc, picks, ask, unread=()):
    """Import [(Source, tab)] as one undo; a bad tab never stops the rest.

    ask(text, yes, no) -> True, False, or None when closed. unread: lines
    about workbooks that could not be opened. Returns (names written,
    message, True when something needs attention).
    """
    items = dict((v.Name, (v, link)) for v, link in imported(DB, doc))
    jobs, problems = read_picks(items, picks)
    problems = list(unread) + problems
    try:
        jobs, left_out = confirm(
            jobs, [(j, cell_list(j.data["errors"])) for j in jobs
                   if j.data["errors"]],
            "Formula errors in Excel:",
            "Import these tabs with the errors showing, or leave them out? "
            "The other ticked tabs are imported either way.",
            ("Import With Errors", "Leave Out"), ask)
        moved = []
        for j in jobs:
            link = get_link(j.vs) if j.vs is not None else None
            if link and not same_source(link, j.src.path, j.sheet):
                moved.append((j, "\n  Now linked to: %s (tab: %s)"
                              "\n  You picked: %s (tab: %s)" % (
                                  link["path"], link["sheet"],
                                  j.src.path, j.sheet)))
        jobs, kept = confirm(
            jobs, moved,
            "These schedules come from a different workbook or tab:",
            "Use New Tab replaces their contents and link. Keep Old Link "
            "leaves them unchanged.",
            ("Use New Tab", "Keep Old Link"), ask)
    except Cancelled:
        return [], "Import cancelled. Nothing was changed.", False

    new, updated = [], []

    def write(done):
        for j in jobs:
            try:
                write_schedule(DB, doc, "Import " + j.name, j.vs, j.name,
                               j.src, j.sheet, j.data)
            except Exception as ex:
                problems.append("%s: %s" % (j.name, ex))
                continue
            (updated if j.vs is not None else new).append(j.name)
            done.append(j.name)

    done = as_one_undo(doc, "Import Excel Schedules", write) if jobs else []
    wrote = [j for j in jobs if j.name in done]
    errors = ["%s: %s" % (j.name, cell_list(j.data["errors"]))
              for j in wrote if j.data["errors"]]
    first = "Added %d new schedule(s), updated %d." % (
        len(new), len(updated)) if done else "Nothing was imported."
    if new:
        first += " New ones are under Schedules in the Project Browser, " \
            "ready to place on a sheet."
    return done, report(first, [
        ("NOT imported:", problems),
        ("Left out, formula errors:", left_out),
        ("Left out, still linked to the old file or tab:", kept),
        ("Imported with formula errors, fix in Excel and reload:", errors),
        ("Blank, zero or dash rows left out:",
         ["%s: %d" % (j.name, j.data["skipped"]) for j in wrote
          if j.data["skipped"]])]), bool(problems or errors)


# ---- the windows ----------------------------------------------------------
# RJA theme, the same shell look as the other RJA tools. The list and its
# headings are styled here because the theme file has no ListView styles.
WINDOW_XAML = """
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="Excel Schedules" Width="@@WIDTH@@" Height="@@HEIGHT@@"
        MinWidth="@@MINWIDTH@@" MinHeight="@@MINHEIGHT@@" ShowInTaskbar="False"
        WindowStartupLocation="CenterOwner" ResizeMode="CanResizeWithGrip"
        Background="White" FontFamily="Segoe UI" FontSize="12"
        Foreground="#1F1F1F" UseLayoutRounding="True"
        SnapsToDevicePixels="True">
  @@RESOURCES@@
  <Grid>
    <Grid.Resources>
      <Style TargetType="ListViewItem">
        <Setter Property="Foreground" Value="#1F1F1F"/>
        <Setter Property="FocusVisualStyle">
          <Setter.Value>
            <Style>
              <Setter Property="Control.Template">
                <Setter.Value>
                  <ControlTemplate>
                    <Rectangle Stroke="#005A9C" StrokeThickness="2"
                               Margin="1"/>
                  </ControlTemplate>
                </Setter.Value>
              </Setter>
            </Style>
          </Setter.Value>
        </Setter>
        <Setter Property="Template">
          <Setter.Value>
            <ControlTemplate TargetType="ListViewItem">
              <Border x:Name="bd" Background="White" BorderBrush="#D0D0D0"
                      BorderThickness="0,0,0,1" Padding="0,5,0,5">
                <GridViewRowPresenter VerticalAlignment="Center"/>
              </Border>
              <ControlTemplate.Triggers>
                <Trigger Property="IsMouseOver" Value="True">
                  <Setter TargetName="bd" Property="Background" Value="#F5F7FA"/>
                </Trigger>
                <Trigger Property="IsSelected" Value="True">
                  <Setter TargetName="bd" Property="Background" Value="#E6F1FA"/>
                  <Setter TargetName="bd" Property="BorderBrush" Value="#0070C0"/>
                </Trigger>
              </ControlTemplate.Triggers>
            </ControlTemplate>
          </Setter.Value>
        </Setter>
      </Style>
      <Style TargetType="GridViewColumnHeader">
        <Setter Property="Foreground" Value="#005A9C"/>
        <Setter Property="FontWeight" Value="SemiBold"/>
        <Setter Property="Template">
          <Setter.Value>
            <ControlTemplate TargetType="GridViewColumnHeader">
              <Border Background="#E6F1FA" BorderBrush="#0070C0"
                      BorderThickness="0,0,0,1" Padding="4,5,0,5">
                <Grid>
                  <ContentPresenter VerticalAlignment="Center"/>
                  <Thumb x:Name="PART_HeaderGripper" Width="8"
                         HorizontalAlignment="Right" Cursor="SizeWE">
                    <Thumb.Template>
                      <ControlTemplate TargetType="Thumb">
                        <Border Background="Transparent">
                          <Border Width="1" Background="#D0D0D0"
                                  HorizontalAlignment="Right"/>
                        </Border>
                      </ControlTemplate>
                    </Thumb.Template>
                  </Thumb>
                </Grid>
              </Border>
            </ControlTemplate>
          </Setter.Value>
        </Setter>
      </Style>
    </Grid.Resources>
    <Grid.RowDefinitions>
      <RowDefinition Height="Auto"/>
      <RowDefinition Height="*"/>
      <RowDefinition Height="Auto"/>
    </Grid.RowDefinitions>
    @@HEADER@@
    <DockPanel Grid.Row="1" Margin="16,12,16,12">
      @@BODY@@
    </DockPanel>
    <Border Grid.Row="2" Background="#F5F7FA" BorderBrush="#D0D0D0"
            BorderThickness="0,1,0,0" Padding="16,10,16,10">
      <Grid>
        <Grid.ColumnDefinitions>
          <ColumnDefinition Width="*"/>
          <ColumnDefinition Width="Auto"/>
        </Grid.ColumnDefinitions>
        <ScrollViewer VerticalScrollBarVisibility="Auto" MaxHeight="190"
                      Margin="0,0,12,0">
          <TextBlock x:Name="msg_t" TextWrapping="Wrap"
                     VerticalAlignment="Center"/>
        </ScrollViewer>
        <StackPanel Grid.Column="1" Orientation="Horizontal"
                    VerticalAlignment="Bottom">
          @@FOOTER@@
        </StackPanel>
      </Grid>
    </Border>
  </Grid>
</Window>
"""


def button(name, text, primary=False, more="", margin="0,0,8,6"):
    return ('<Button x:Name="%s" Content="%s" Margin="%s" Height="28" '
            'Style="{DynamicResource Rja%sButton}" %s/>'
            % (name, text, margin, "Primary" if primary else "Secondary",
               more))


FOOT = "0,0,8,0"        # footer buttons; the last one has no margin


MANAGER_BODY = (
    '<WrapPanel DockPanel.Dock="Top" Margin="0,0,0,-2">' +
    button("import_b", "Import New...", True) +
    button("reload_b", "Reload Selected") +
    button("all_b", "Reload All") +
    button("file_b", "Change File...") +
    button("excel_b", "Open Excel") +
    button("open_b", "Open in Revit") +
    button("refresh_b", "Refresh") +
    '</WrapPanel>'
    '<ListView x:Name="list_v" SelectionMode="Extended" Background="White"'
    ' BorderBrush="#D0D0D0" Margin="0,6,0,0"><ListView.View><GridView>'
    '<GridViewColumn Header="Status" Width="125">'
    '<GridViewColumn.CellTemplate><DataTemplate>'
    '<TextBlock Text="{Binding status}"><TextBlock.Style>'
    '<Style TargetType="TextBlock"><Style.Triggers>'
    '<DataTrigger Binding="{Binding status}" Value="Changed in Excel">'
    '<Setter Property="Foreground" Value="#0070C0"/>'
    '<Setter Property="FontWeight" Value="SemiBold"/></DataTrigger>'
    '<DataTrigger Binding="{Binding status}" Value="File not found">'
    '<Setter Property="Foreground" Value="#C62828"/>'
    '<Setter Property="FontWeight" Value="SemiBold"/></DataTrigger>'
    '<DataTrigger Binding="{Binding status}" Value="Server path">'
    '<Setter Property="Foreground" Value="#C62828"/>'
    '<Setter Property="FontWeight" Value="SemiBold"/></DataTrigger>'
    '</Style.Triggers></Style></TextBlock.Style></TextBlock>'
    '</DataTemplate></GridViewColumn.CellTemplate></GridViewColumn>'
    '<GridViewColumn Header="Revit schedule" Width="270"'
    ' DisplayMemberBinding="{Binding name}"/>'
    '<GridViewColumn Header="Excel tab" Width="110"'
    ' DisplayMemberBinding="{Binding sheet}"/>'
    '<GridViewColumn Header="Print area" Width="150"'
    ' DisplayMemberBinding="{Binding area}"/>'
    '<GridViewColumn Header="Excel file" Width="600">'
    '<GridViewColumn.CellTemplate><DataTemplate>'
    '<TextBlock Text="{Binding path}" ToolTip="{Binding path}"/>'
    '</DataTemplate></GridViewColumn.CellTemplate></GridViewColumn>'
    '</GridView></ListView.View></ListView>')

# The check box follows the row's own selection, so clicking anywhere on a
# row ticks it.
TABS_BODY = (
    '<WrapPanel x:Name="all_p" DockPanel.Dock="Top" Margin="0,0,0,-2">' +
    button("tick_b", "Select All") + button("clear_b", "Clear") +
    '</WrapPanel>'
    '<ListView x:Name="list_v" SelectionMode="Multiple" Background="White"'
    ' BorderBrush="#D0D0D0" Margin="0,6,0,0"><ListView.View><GridView>'
    '<GridViewColumn Header="" Width="34">'
    '<GridViewColumn.CellTemplate><DataTemplate>'
    '<CheckBox Focusable="False" Margin="0" IsChecked="{Binding IsSelected,'
    ' RelativeSource={RelativeSource AncestorType=ListViewItem}}"/>'
    '</DataTemplate></GridViewColumn.CellTemplate></GridViewColumn>'
    '<GridViewColumn Header="Workbook" Width="240"'
    ' DisplayMemberBinding="{Binding book}"/>'
    '<GridViewColumn Header="Tab" Width="230"'
    ' DisplayMemberBinding="{Binding sheet}"/>'
    '<GridViewColumn Header="Print area" Width="150"'
    ' DisplayMemberBinding="{Binding area}"/>'
    '<GridViewColumn Header="In this project" Width="130"'
    ' DisplayMemberBinding="{Binding state}"/>'
    '</GridView></ListView.View></ListView>')


QUESTION_BODY = (
    '<ScrollViewer VerticalScrollBarVisibility="Auto">'
    '<Border BorderBrush="#E0A800" BorderThickness="4,0,0,0"'
    ' Padding="10,4,6,4" VerticalAlignment="Top">'
    '<TextBlock x:Name="text_t" TextWrapping="Wrap"/></Border>'
    '</ScrollViewer>')


def window_xaml(heading, purpose, body, footer, size, least, use_theme):
    """size and least: (width, height), as opened and at the smallest."""
    out = WINDOW_XAML
    for key, value in (
            ("WIDTH", str(size[0])), ("HEIGHT", str(size[1])),
            ("MINWIDTH", str(least[0])), ("MINHEIGHT", str(least[1])),
            ("RESOURCES", ui_helpers.rja_window_resources_xaml(use_theme)),
            ("HEADER", ui_helpers.rja_header_xaml(heading, purpose)),
            ("BODY", body), ("FOOTER", footer)):
        out = out.replace("@@%s@@" % key, value)
    return out


def make_window(*args):
    """The themed window, or the same window without the theme file."""
    def build(use_theme):
        win = ui_helpers.rja_wpf_window(window_xaml(*(args + (use_theme,))))
        ui_helpers.rja_apply_logo(win, win.img_logo)
        return win

    def legacy():
        raise RuntimeError("The Excel Schedules window could not be opened. "
                           "See the pyRevit log.")
    return sizer_dialogs.themed_or(build, legacy)


def ask_yes_no(text):
    return ui_helpers.rja_alert(TITLE, text, "warn", yes_no=True)


def question_window(text, yes, no):
    """Returns (window, answer): answer[0] is True, False, or None when the
    window is closed or cancelled."""
    win = make_window(
        "Before Importing", None, QUESTION_BODY,
        button("cancel_b", "Cancel Import", more='IsCancel="True"',
               margin=FOOT) +
        button("no_b", no, margin=FOOT) +
        button("yes_b", yes, True, margin="0"), (680, 400), (520, 280))
    answer = [None]

    def on_yes(sender, args):
        answer[0] = True
        win.Close()

    def on_no(sender, args):
        answer[0] = False
        win.Close()

    win.text_t.Text = text
    win.yes_b.Click += on_yes
    win.no_b.Click += on_no
    return win, answer


def ask_import(text, yes, no):
    win, answer = question_window(text, yes, no)
    win.ShowDialog()
    return answer[0]


def paint(text_block, bad):
    """Red for a message that needs attention, as in the other RJA tools."""
    from System.Windows.Media import BrushConverter
    text_block.Foreground = BrushConverter().ConvertFromString(
        "#C62828" if bad else "#1F1F1F")


class TabRow(object):
    """One tab of one workbook in the tab list.

    links: {schedule name in the project: its link, or None}.
    """
    def __init__(self, src, sheet, area, links):
        self.src = src
        self.sheet = sheet
        self.area = area
        self.book = os.path.basename(src.path)
        name = find_schedule(links, src.path, sheet)
        self.state = "New"
        if name is not None:
            link = links[name]
            if not link or same_source(link, src.path, sheet):
                self.state = "Will be updated"
            elif same_file(link["path"], src.path):
                self.state = "Update, other tab"
            else:
                self.state = "Update, other file"


def tabs_window(rows, many, problems, current=None):
    """The tab list. Returns (window, picked): picked fills on Import.

    current: the tab to start on when picking one.
    """
    win = make_window(
        "Select Excel Tabs" if many else "Select One Excel Tab",
        "Every ticked tab becomes its own schedule. Set the print area in "
        "Excel to control what comes in." if many else
        "The schedule will be reloaded from this tab.",
        TABS_BODY,
        button("cancel_b", "Cancel", more='IsCancel="True"', margin=FOOT) +
        button("ok_b", "Import" if many else "Load This Tab", True,
               'IsDefault="True"', "0"),
        (880, 480), (880 if many else 640, 380))
    picked = []
    start = "\n  ".join(["Not opened, so none of their tabs are listed:"] +
                        list(problems)) if problems else ""

    def on_pick(sender, args):
        n = win.list_v.SelectedItems.Count
        win.ok_b.IsEnabled = n > 0
        if many:
            win.ok_b.Content = "Import %d" % n if n else "Import"
        win.msg_t.Text = start or "%d of %d tab(s) ticked." % (n, len(rows)) \
            if many else ""

    def on_ok(sender, args):
        # in list order, not the order they were clicked
        chosen = list(win.list_v.SelectedItems)
        picked.extend(r for r in rows if r in chosen)
        win.Close()

    def on_all(sender, args):
        win.list_v.SelectAll()

    def on_clear(sender, args):
        win.list_v.UnselectAll()

    if not many:
        from System.Windows import Visibility
        from System.Windows.Controls import SelectionMode
        win.list_v.SelectionMode = SelectionMode.Single
        win.list_v.View.Columns.RemoveAt(4)
        win.list_v.View.Columns.RemoveAt(0)
        win.all_p.Visibility = Visibility.Collapsed
    win.list_v.ItemsSource = rows
    win.list_v.SelectionChanged += on_pick
    win.ok_b.Click += on_ok
    win.tick_b.Click += on_all
    win.clear_b.Click += on_clear
    names = [r.sheet for r in rows]
    if len(rows) == 1:
        win.list_v.SelectedIndex = 0
    elif not many and current in names:
        win.list_v.SelectedIndex = names.index(current)
    paint(win.msg_t, bool(problems))
    on_pick(None, None)
    return win, picked


FILES = "Excel files (*.xlsx;*.xlsm;*.xls)|*.xlsx;*.xlsm;*.xls"


def pick_tabs(forms, links):
    """Ask for workbooks, then their tabs. Returns ([(Source, tab)], lines
    about workbooks that could not be opened). No tabs when cancelled."""
    paths = forms.pick_file(files_filter=FILES, multi_file=True,
                            title="Pick one or more Excel workbooks")
    if not paths:
        return [], []
    rows, problems = [], []
    with waiting():
        for path in list(paths):
            try:
                src = Source(path)
                if not src.tabs:
                    raise ValueError("no tabs with anything on them")
            except Exception as ex:
                problems.append("%s: %s" % (os.path.basename(path), ex))
                continue
            rows.extend(TabRow(src, n, a, links) for n, a in src.tabs)
    if not rows:
        raise ValueError("\n".join(problems))
    win, picked = tabs_window(rows, True, problems)
    win.ShowDialog()
    return [(r.src, r.sheet) for r in picked], problems


def pick_new_file(forms, sheets):
    """Ask for the workbook to link to. Returns (path, tab names) or None.

    sheets: the tab each schedule uses now. One schedule: its tab is asked.
    Several: each keeps its own tab name.
    """
    path = forms.pick_file(files_filter=FILES, title="Pick the workbook")
    if not path:
        return None
    if len(sheets) > 1:
        return path, sheets
    with waiting():
        src = Source(path)
    if not src.tabs:
        raise ValueError("that workbook has no tabs with anything on them")
    win, picked = tabs_window([TabRow(src, n, a, {}) for n, a in src.tabs],
                              False, [], sheets[0])
    win.ShowDialog()
    return (path, [picked[0].sheet]) if picked else None


class waiting(object):
    """Wait cursor while workbooks are read and schedules written."""
    def __enter__(self):
        from System.Windows.Input import Cursors, Mouse
        Mouse.OverrideCursor = Cursors.Wait

    def __exit__(self, *exc):
        from System.Windows.Input import Mouse
        Mouse.OverrideCursor = None


def in_template_folder(path):
    parts = re.split(r"[\\/]+", path.lower())
    return TEMPLATE_FOLDER.lower() in parts


def open_file(path):
    """Open the workbook in whatever program Windows uses for it.

    The path is stored in the model, which may come from another firm, so
    nothing but an Excel file is ever handed to Windows.
    """
    if not link_ok(path):
        raise ValueError("the linked file is not an Excel workbook")
    from System.Diagnostics import Process, ProcessStartInfo
    info = ProcessStartInfo(path)
    info.UseShellExecute = True         # not the default in Revit 2025+
    Process.Start(info)


class Row(object):
    """One line of the list."""
    def __init__(self, vs, link):
        self.vs = vs
        self.link = link
        self.name = vs.Name
        self.status = status(link)
        link = link or {}
        self.sheet = link.get("sheet", "")
        self.area = link.get("area", "shown after reload")
        self.path = link.get("path", "")


class Manager(object):
    """The list window: every imported schedule, its status and the actions."""
    def __init__(self, DB, forms, doc):
        self.DB, self.forms, self.doc = DB, forms, doc
        self.open_view = None
        self.win = win = make_window(
            TITLE,
            "Import Excel schedules and keep them current. Save the workbook "
            "in Excel, then reload it here.",
            MANAGER_BODY,
            button("close_b", "Close", more='IsCancel="True"', margin="0"),
            (1000, 520), (640, 380))
        win.import_b.Click += self.on_import
        win.file_b.Click += self.on_file
        win.excel_b.Click += self.on_excel
        win.list_v.MouseDoubleClick += self.on_double_click
        win.open_b.Click += self.on_open
        win.refresh_b.Click += self.on_refresh
        win.reload_b.Click += self.on_reload
        win.all_b.Click += self.on_all
        win.close_b.Click += self.on_close
        self.refresh("")

    def say(self, msg, bad=False):
        paint(self.win.msg_t, bad)
        self.win.msg_t.Text = msg

    def refresh(self, msg, select=None, bad=False):
        """Rebuild the list. select: names to pick, else keep what was."""
        rows = [Row(v, l) for v, l in imported(self.DB, self.doc)]
        keep = select or [r.name for r in self.picked()]
        self.win.list_v.ItemsSource = rows
        for r in rows:
            if r.name in keep:
                self.win.list_v.SelectedItems.Add(r)
        if not msg:
            n = len([r for r in rows if r.status == "Changed in Excel"])
            msg = "%d schedule(s) in this project, %d changed in Excel." \
                % (len(rows), n) if rows else \
                "No Excel schedules in this project yet. Click Import New."
        self.say(msg, bad)

    def picked(self):
        return list(self.win.list_v.SelectedItems)

    def one(self):
        """The one selected schedule, or None after saying so."""
        rows = self.picked()
        if len(rows) != 1:
            self.say("Select just one schedule in the list first.")
            return None
        return rows[0]

    def attempt(self, action):
        """Run an action and always leave the list current.

        action() returns (message, schedule names to select or None, True
        when something needs attention).
        """
        try:
            msg, select, bad = action()
        except Exception as ex:
            msg, select, bad = "Could not finish: %s" % ex, None, True
        self.refresh(msg, select, bad)

    def reload(self, items):
        with waiting():
            msg, bad = reload_views(self.DB, self.doc, items)
        return msg, None, bad

    def on_import(self, sender, args):
        def ask(*question):
            from System.Windows.Input import Cursors, Mouse
            Mouse.OverrideCursor = None
            try:
                return ask_import(*question)
            finally:
                Mouse.OverrideCursor = Cursors.Wait

        def go():
            links = dict((v.Name, link)
                         for v, link in imported(self.DB, self.doc))
            picks, unread = pick_tabs(self.forms, links)
            if not picks:
                return "", None, False
            with waiting():
                done, msg, bad = import_tabs(self.DB, self.doc, picks, ask,
                                             unread)
            return msg, done, bad
        self.attempt(go)

    def on_reload(self, sender, args):
        rows = self.picked()
        if not rows:
            self.say("Select one or more schedules in the list first.")
            return
        self.attempt(lambda: self.reload([(r.vs, r.link) for r in rows]))

    def on_all(self, sender, args):
        self.attempt(lambda: self.reload(imported(self.DB, self.doc)))

    def on_file(self, sender, args):
        rows = self.picked()
        if not rows:
            self.say("Select one or more schedules in the list first.")
            return
        if len(rows) > 1 and (not rows[0].path or not all(
                same_file(r.path, rows[0].path) for r in rows)):
            self.say("Change File works on one workbook at a time. Select "
                     "schedules with the same Excel file.")
            return

        def go():
            got = pick_new_file(self.forms, [r.sheet for r in rows])
            if got is None:
                return "", None, False
            path, sheets = got
            return self.reload([(r.vs, {"path": path, "sheet": sheet})
                                for r, sheet in zip(rows, sheets)])
        self.attempt(go)

    def on_refresh(self, sender, args):
        self.refresh("")

    def on_double_click(self, sender, args):
        from System.Windows.Controls import ItemsControl
        # only on a schedule, not on the headings or scroll bar
        if ItemsControl.ContainerFromElement(
                self.win.list_v, args.OriginalSource) is not None:
            self.on_excel(sender, args)

    def on_excel(self, sender, args):
        row = self.one()
        if row is None:
            return
        fault = link_fault(row.path)
        if fault:
            self.say("Not opened: %s." % LINK_FAULTS[fault])
            return
        if in_template_folder(row.path) and not ask_yes_no(
                "This is a TEMPLATE file. Changes you save will affect "
                "everyone who uses it:\n\n%s\n\nFor a project, save a "
                "copy in the project folder and use Change File to link "
                "to it.\n\nOpen the template anyway?" % row.path):
            return
        try:
            open_file(row.path)
        except Exception as ex:
            self.say("Could not open the file: %s" % ex)
            return
        self.say("Opening %s (tab: %s). Save it in Excel, then click Reload "
                 "Selected." % (os.path.basename(row.path), row.sheet))

    def on_open(self, sender, args):
        row = self.one()
        if row is not None:
            self.open_view = row.vs
            self.win.Close()

    def on_close(self, sender, args):
        self.win.Close()


def main():
    from pyrevit import DB, forms, revit

    manager = Manager(DB, forms, revit.doc)
    manager.win.ShowDialog()
    if manager.open_view is not None:
        revit.uidoc.ActiveView = manager.open_view


if __name__ == "__main__":
    main()
