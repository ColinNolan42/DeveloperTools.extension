# -*- coding: ascii -*-
# water_drafting.py
# Places the WSFU take-off and the Water Performance tables into Revit
# drafting views, and onto sheets. The drawing itself (bands, styled tables,
# legend swatches) is lib/rja_drafting.py, shared with Duct Performance.
#
# The columns, headers and cell values come from water_report.WSFU_COLUMNS and
# water_report.wsfu_data(). Nothing about the table is defined twice - the
# console table and this schedule cannot disagree.
#
# This is the only water module that imports the Revit API, so the rest stay
# testable in plain CPython.
#
# IronPython 2.7

from Autodesk.Revit.DB import (
    XYZ, BuiltInCategory, FilteredElementCollector, ViewSheet, Viewport)

# The RJA table look lives in rja_drafting, shared with Duct Performance.
from rja_drafting import (
    PAD, ROW_H, TEXT_H, GAP, BAND_H, SUB_BAND_H, CHAR_W, column_needs,
    _Style, _t, _band, _info_grid, _note_panel, _outline, _styled_table,
    _legend_swatch, _wrap, _new_drafting_view, _title_block_type_id,
    _hide_viewport_title)
import water_report
import water_tables


CHART_WIDTHS = (0.090, 0.160, 0.150, 0.120)   # firm pipe sizing chart

# Drafting view versions of the take-off headers, two rows like the firm
# WFUTO template: a group row over the per fixture and extended columns.
_WSFU_GROUPS = [("", 2), ("PER FIXTURE (WSFU)", 3), ("EXTENDED (WSFU)", 3)]
_WSFU_HEADERS = {"fixture": "FIXTURE TYPE**", "qty": "QUANTITY",
                 "cold_ea": "COLD", "hot_ea": "HOT", "total_ea": "TOTAL",
                 "cold_ext": "COLD", "hot_ext": "HOT", "total_ext": "TOTAL"}

# Footnotes from the firm template (Template_WSFU CALCS.xlsx, WFUTO C60:C61).
WSFU_FOOTNOTES = [
    "* For fixtures not listed, loads should be assumed by comparing the "
    "fixture to one listed using similar quantities of water and similar "
    "rates. The assigned loads for fixtures with both hot and cold water "
    "supplies are given for separate hot and cold water loads and for total "
    "load, the separate hot and cold water loads being three-fourths of the "
    "total load for the fixture in each case.",
    "** PUBLIC = COMMERCIAL BUILDINGS.  PRIVATE = RESIDENTIAL BUILDINGS.",
]


def _draw_wsfu(st, view, ox, y, graph, header, sizing_result, recirc):
    """Draw the WSFU take-off into `view` from (ox, y) downward.

    The firm WFUTO layout: sizing chart, design loads, title band, job block,
    the two row header take-off table with totals and footnotes and, when the
    system has a return, the recirculation sizing. Returns (y after, width).
    """
    columns = water_report.WSFU_COLUMNS
    width = sum([c[2] for c in columns], 0.0)
    data = water_report.wsfu_data(graph)

    # --- Firm pipe sizing chart --------------------------------------------
    # The same rows the sizing looked each pipe up in. Above the take-off
    # (Colin, 2026-10-26), with the design load under it.
    chart = water_tables.sizing_chart()
    chart_w = sum(CHART_WIDTHS, 0.0)
    y = _band(st, view, ox, y, chart_w, "FIRM PIPE SIZING CHART", None,
              SUB_BAND_H)
    y = _styled_table(st, view, ox, y,
                      list(zip(chart["headers"], CHART_WIDTHS)),
                      chart["rows"])

    # --- Design loads ------------------------------------------------------
    y -= GAP
    load_lines = list(water_report.wsfu_load_lines(data))
    if sizing_result is not None:
        totals = sizing_result["totals"]
        load_lines.append("Pipes sized: {} of {}. Total length {:.1f} ft."
                          .format(totals["sized_count"], totals["pipe_count"],
                                  float(totals["total_length_ft"])))
        if totals["unsized_count"]:
            load_lines.append("{} pipe(s) not sized. The pyRevit window gives "
                              "the reason for each.".format(
                                  totals["unsized_count"]))
    if load_lines:
        y = _band(st, view, ox, y, width, "DESIGN LOAD", None, SUB_BAND_H)
        y = _note_panel(st, view, ox, y, width, load_lines)
    y -= GAP

    # --- Title band and job block ------------------------------------------
    y = _band(st, view, ox, y, width, "WATER FIXTURE UNIT (WFU) TAKE OFF",
              "2024 INTERNATIONAL PLUMBING CODE", BAND_H)
    label_w = 0.090
    value_w = (width - 2.0 * label_w) / 2.0
    y = _info_grid(st, view, ox, y, [label_w, value_w, label_w, value_w], [
        ["DATE", header.get("date", ""), "JOB NO.", header.get("job_number", "")],
        ["JOB", header.get("job", ""), "BY", header.get("by", "")],
    ])
    y -= GAP

    # --- The take-off ------------------------------------------------------
    y = _band(st, view, ox, y, width, "WATER SUPPLY FIXTURE UNITS*",
              "BASIS 2024 IPC TABLE E103.3(2)", SUB_BAND_H)
    rows = [[row.get(c[0], "") for c in columns] for row in data["rows"]]
    if rows:
        totals = [data["totals"].get(c[0], "") for c in columns]
        y = _styled_table(st, view, ox, y,
                          [(_WSFU_HEADERS[c[0]], c[2]) for c in columns],
                          rows + [totals], groups=_WSFU_GROUPS,
                          totals_row=True)
    else:
        y = _styled_table(st, view, ox, y,
                          [(_WSFU_HEADERS[c[0]], c[2]) for c in columns],
                          [["No water fixtures found on the traversed "
                            "network."] + [""] * (len(columns) - 1)],
                          groups=_WSFU_GROUPS)
    y -= PAD
    for note in WSFU_FOOTNOTES:
        for wrapped in _wrap(note, 125):
            _t(st, view, ox, y, wrapped, "loose")
            y -= TEXT_H

    # --- Hot water recirculation sizing ------------------------------------
    if recirc is not None and recirc["legs"]:
        rdata = water_report.recirc_data(recirc)
        rcols = water_report.RECIRC_COLUMNS
        rwidth = sum([c[2] for c in rcols], 0.0)
        width = max(width, rwidth)
        y -= GAP
        y = _band(st, view, ox, y, rwidth, water_report.RECIRC_TITLE, None,
                  SUB_BAND_H)
        y = _note_panel(st, view, ox, y, rwidth, rdata["basis"])
        y = _styled_table(st, view, ox, y, [(c[1], c[2]) for c in rcols],
                          [[row[c[0]] for c in rcols] for row in rdata["rows"]])
        y -= PAD
        for line in rdata["summary"]:
            _t(st, view, ox, y, line, "loose_bold")
            y -= TEXT_H

    return y, max(width, chart_w)


# Clear of the title block border, measured in from its outer edge (sheet feet,
# read off the RJA 30 x 42 block).
MARGIN_LEFT = 0.17
MARGIN_TOP = 0.08
MARGIN_BOTTOM = 0.04
MARGIN_RIGHT = 0.41        # the title column
COLUMN_GAP = 0.035
RJA_TITLE_BLOCK = (-0.50, 0.0, 3.13, 2.50)   # used when it cannot be read


def next_sheet_number(taken):
    """The first free "WP-01", "WP-02"... whose tables sheet ("WP-01T") is
    free too. taken: the sheet numbers already in the project."""
    taken = set(str(n).strip().upper() for n in taken)
    number = 1
    while True:
        text = "WP-{:02d}".format(number)
        if text not in taken and text + "T" not in taken:
            return text
        number += 1


def _fitted(columns, rows):
    """columns widened to hold their longest text, so the band drawn above a
    table is always as wide as the table."""
    needs, _band_need = column_needs([c[0] for c in columns], rows)
    return [(c[0], max(c[1], need)) for c, need in zip(columns, needs)]


def _wrapped(columns, rows, index):
    """rows with the cells of one column wrapped to its width."""
    chars = int((columns[index][1] - 2.0 * PAD) / CHAR_W)
    out = []
    for row in rows:
        row = list(row)
        row[index] = "\n".join(_wrap(row[index], chars))
        out.append(row)
    return out


def build_result_views(doc, name, summary_lines, system_errors, flagged,
                       extra_tables, wsfu):
    """The tables of one run, one drafting view per sheet column:
    results (counts, system errors, flagged pipes), then pressure and pump,
    then the sizing chart, design load, WSFU take-off and recirculation.

    Args:
        doc: the Revit Document. Must already be inside a Transaction.
        name: base name of the views.
        summary_lines: the title, then the count lines.
        system_errors: lines for the SYSTEM ERRORS panel.
        flagged: (columns, rows, index of the column that wraps), or None
            when the size and velocity check was not run.
        extra_tables: [(title, columns, rows, note_lines)], may be empty.
        wsfu: (graph, header, sizing, recirc), or None.

    Returns:
        [ViewDrafting], left to right. Empty when no view can be made.
    """
    views = []
    view = _new_drafting_view(doc, "{} - Results".format(name))
    if view is None:
        return []
    st = _Style(doc)
    if flagged is not None:
        columns, rows, wraps = flagged
        rows = _wrapped(columns, rows, wraps)
        columns = _fitted(columns, rows)
        width = sum([c[1] for c in columns], 0.0)
    else:
        width = 0.9
    y = _band(st, view, 0.0, 0.0, width, summary_lines[0], None, BAND_H)
    if len(summary_lines) > 1:
        y = _note_panel(st, view, 0.0, y, width, summary_lines[1:])
    # The system errors, right under the result counts: places where the model
    # is incomplete or wrong and can make the results wrong.
    if system_errors:
        y = _band(st, view, 0.0, y - GAP, width, "SYSTEM ERRORS", None,
                  SUB_BAND_H)
        y = _note_panel(st, view, 0.0, y, width, system_errors)
    if flagged is not None:
        y = _band(st, view, 0.0, y - GAP, width, "PIPES NEEDING ATTENTION",
                  None, SUB_BAND_H)
        if rows:
            _styled_table(st, view, 0.0, y, columns, rows,
                          left_cols=(0, wraps))
        else:
            _note_panel(st, view, 0.0, y, width,
                        ["Every judged pipe is at table size."])
    views.append(view)

    if extra_tables:
        view = _new_drafting_view(doc, "{} - Pressure and Pump".format(name))
        y = GAP
        for title, columns, rows, notes in extra_tables:
            columns = _fitted(columns, rows)
            width = sum([c[1] for c in columns], 0.0)
            y = _band(st, view, 0.0, y - GAP, width, title, None, SUB_BAND_H)
            if rows:
                y = _styled_table(st, view, 0.0, y, columns, rows)
            if notes:
                y = _note_panel(st, view, 0.0, y, width, notes)
        views.append(view)

    if wsfu is not None:
        graph, header, sizing, recirc = wsfu
        view = _new_drafting_view(doc, "{} - WSFU Take-Off".format(name))
        _draw_wsfu(st, view, 0.0, 0.0, graph, header, sizing, recirc)
        views.append(view)
    return views


def build_legend_view(doc, name, legend, fill_id):
    """The color legend in its own drafting view, so it sits beside the plans
    it explains. legend: [(Revit Color, text)]. None when it cannot be made."""
    view = _new_drafting_view(doc, "{} - Color Legend".format(name))
    if view is None:
        return None
    st = _Style(doc)
    width = 0.62
    y = _band(st, view, 0.0, 0.0, width, "COLOR LEGEND", None, SUB_BAND_H)
    top = y
    swatch = 0.014
    for color, meaning in legend:
        if st.region_type_id is not None:
            _legend_swatch(doc, view, st.region_type_id, PAD * 2.0,
                           y - swatch - (ROW_H - swatch) / 2.0, swatch,
                           color, fill_id)
        _t(st, view, swatch + PAD * 3.0, y, meaning, "loose")
        y -= ROW_H
    _outline(st, view, 0.0, top, width, y)
    return view


def new_sheet(doc, number, name, like=None):
    """A sheet on the title block of the sheet `like`, else the project's
    first one. None when the project has none. A number or name Revit refuses
    leaves the one Revit gave, which the caller compares and prints."""
    title_block_id = None
    if like is not None:
        block = _title_block_on(doc, like)
        title_block_id = block.GetTypeId() if block is not None else None
    if title_block_id is None:
        title_block_id = _title_block_type_id(doc)
    if title_block_id is None:
        return None
    sheet = ViewSheet.Create(doc, title_block_id)
    for attribute, value in (("SheetNumber", number), ("Name", name)):
        try:
            setattr(sheet, attribute, value)
        except Exception:
            pass
    return sheet


def _title_block_on(doc, sheet):
    """The title block placed on a sheet, or None."""
    try:
        for block in (FilteredElementCollector(doc, sheet.Id)
                      .OfCategory(BuiltInCategory.OST_TitleBlocks)
                      .WhereElementIsNotElementType()):
            return block
    except Exception:
        pass
    return None


def sheet_border(doc, sheet):
    """((left, bottom, right, top) of the space for views, read): inside the
    title block's margins and clear of its title column. read is False when
    the block could not be measured and the RJA 30 x 42 size was used."""
    # A new sheet's title block has no size until the model regenerates.
    doc.Regenerate()
    box, read = RJA_TITLE_BLOCK, False
    block = _title_block_on(doc, sheet)
    try:
        b = block.get_BoundingBox(sheet) if block is not None else None
        if b is not None:
            box, read = (b.Min.X, b.Min.Y, b.Max.X, b.Max.Y), True
    except Exception:
        pass
    return (box[0] + MARGIN_LEFT, box[1] + MARGIN_BOTTOM,
            box[2] - MARGIN_RIGHT, box[3] - MARGIN_TOP), read


def place_plans(doc, sheet, plan_views):
    """The colored plans, all centred where the Duct Performance sheets put
    theirs; the caller stacks more than one. Returns the viewports."""
    viewports = []
    for view in plan_views:
        viewports.append(Viewport.Create(doc, sheet.Id, view.Id,
                                         XYZ(0, 0, 0)))
    # Regenerate before SetBoxCenter: a box centre set before the new
    # viewport's crop has settled lands offset (found on Duct Performance).
    doc.Regenerate()
    for viewport in viewports:
        viewport.SetBoxCenter(XYZ(1.201, 1.212, 0))
        _hide_viewport_title(doc, viewport)
    return viewports


def place_columns(doc, sheet, views, border):
    """Views side by side from the top left corner of the border
    (sheet_border), each placed by its measured outline. Returns the
    viewports, in the order of the views."""
    viewports = []
    for view in views:
        viewport = Viewport.Create(doc, sheet.Id, view.Id, XYZ(0, 0, 0))
        _hide_viewport_title(doc, viewport)
        viewports.append(viewport)
    doc.Regenerate()
    x, y = border[0], border[3]
    for viewport in viewports:
        left, bottom, right, top = _outline_of(viewport)
        viewport.SetBoxCenter(XYZ(x + (right - left) / 2.0,
                                  y - (top - bottom) / 2.0, 0))
        x += right - left + COLUMN_GAP
    return viewports


def _outline_of(viewport):
    o = viewport.GetBoxOutline()
    return (o.MinimumPoint.X, o.MinimumPoint.Y,
            o.MaximumPoint.X, o.MaximumPoint.Y)


def past_border(viewports, border):
    """The positions in `viewports` that run past the border."""
    slack = 1e-4
    past = []
    for i, viewport in enumerate(viewports):
        left, bottom, right, top = _outline_of(viewport)
        if (left < border[0] - slack or bottom < border[1] - slack or
                right > border[2] + slack or top > border[3] + slack):
            past.append(i)
    return past


def covers(viewport, others):
    """True when a viewport's box overlaps any of the others."""
    a = _outline_of(viewport)
    for other in others:
        b = _outline_of(other)
        if a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]:
            return True
    return False
