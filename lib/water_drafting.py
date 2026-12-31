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
    XYZ, BuiltInCategory, BuiltInParameter, FilteredElementCollector,
    ViewSheet, Viewport)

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
    keys = [c[0] for c in water_report.WSFU_COLUMNS]
    columns = [(_WSFU_HEADERS[c[0]], c[2]) for c in water_report.WSFU_COLUMNS]
    data = water_report.wsfu_data(graph)
    rows = [[row.get(k, "") for k in keys] for row in data["rows"]]
    totals_cells = [data["totals"].get(k, "") for k in keys]
    if rows:
        # A long fixture name widens its column, never runs into the next.
        columns = _fitted(columns, rows + [totals_cells], True)
    width = sum([c[1] for c in columns], 0.0)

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
    if rows:
        y = _styled_table(st, view, ox, y, columns, rows + [totals_cells],
                          groups=_WSFU_GROUPS, totals_row=True)
    else:
        y = _styled_table(st, view, ox, y, columns,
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


RJA_TITLE_BLOCK = (-0.50, 0.0, 3.13, 2.50)   # used when it cannot be read
PLAN_CENTRE = (1.701, 1.212)  # from the block's lower left corner, as on the
                              # Duct Performance sheets (RJA 30 x 42)
TABLES_GAP = 0.20          # tables to the title block or plan beside them
MARGIN_LEFT = 0.17         # inside the title block's border
MARGIN_TOP = 0.08


def next_sheet_number(taken):
    """The first free "WP-01", "WP-02"... taken: the sheet numbers already in
    the project."""
    taken = set(str(n).strip().upper() for n in taken)
    number = 1
    while "WP-{:02d}".format(number) in taken:
        number += 1
    return "WP-{:02d}".format(number)


def _fitted(columns, rows, totals_row=False):
    """columns widened to hold their longest text, so the band drawn above a
    table is always as wide as the table."""
    needs, _band_need = column_needs([c[0] for c in columns], rows,
                                     totals_row)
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


def build_tables_view(doc, name, summary_lines, system_errors, flagged,
                      extra_tables, wsfu, legend, fill_id):
    """Every table of one run in one drafting view, top to bottom: results
    (counts, system errors, flagged pipes), pressure and pump, sizing chart,
    design load, WSFU take-off and recirculation, then the color legend. One
    view, so it moves in one drag (Colin, 2026-10-26).

    Args:
        doc: the Revit Document. Must already be inside a Transaction.
        name: name of the view, suffixed if taken.
        summary_lines: the title, then the count lines.
        system_errors: lines for the SYSTEM ERRORS panel.
        flagged: (columns, rows, index of the column that wraps), or None
            when the size and velocity check was not run.
        extra_tables: [(title, columns, rows, note_lines)], may be empty.
        wsfu: (graph, header, sizing, recirc), or None.
        legend: [(Revit Color, text)], empty without colored plans.
        fill_id: solid fill pattern id, so the swatches match the plan.

    Returns:
        ViewDrafting, or None when no view can be made.
    """
    view = _new_drafting_view(doc, name)
    if view is None:
        return None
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
            y = _styled_table(st, view, 0.0, y, columns, rows,
                              left_cols=(0, wraps))
        else:
            y = _note_panel(st, view, 0.0, y, width,
                            ["Every judged pipe is at table size."])

    for title, columns, rows, notes in extra_tables or []:
        columns = _fitted(columns, rows)
        width = sum([c[1] for c in columns], 0.0)
        y = _band(st, view, 0.0, y - GAP, width, title, None, SUB_BAND_H)
        if rows:
            y = _styled_table(st, view, 0.0, y, columns, rows)
        if notes:
            y = _note_panel(st, view, 0.0, y, width, notes)

    if wsfu is not None:
        graph, header, sizing, recirc = wsfu
        y, _width = _draw_wsfu(st, view, 0.0, y - GAP, graph, header, sizing,
                               recirc)
    if legend:
        _draw_legend(doc, st, view, y - GAP, legend, fill_id)
    return view


def _draw_legend(doc, st, view, y, legend, fill_id):
    """A swatch in the plan color, then its meaning, in an outlined box."""
    width = 0.62
    y = _band(st, view, 0.0, y, width, "COLOR LEGEND", None, SUB_BAND_H)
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


def keep_off_sheet_list(sheet):
    """Turn off Appears In Sheet List, so a check sheet stays out of the
    project's sheet index. True when it is off."""
    try:
        param = sheet.get_Parameter(BuiltInParameter.SHEET_SCHEDULED)
        param.Set(0)
        return param.AsInteger() == 0
    except Exception:
        return False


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


def title_block_box(doc, sheet):
    """((left, bottom, right, top) of the title block, read). read is False
    when it could not be measured and the RJA 30 x 42 size was used."""
    # A new sheet's title block has no size until the model regenerates.
    doc.Regenerate()
    block = _title_block_on(doc, sheet)
    try:
        b = block.get_BoundingBox(sheet) if block is not None else None
        if b is not None:
            return (b.Min.X, b.Min.Y, b.Max.X, b.Max.Y), True
    except Exception:
        pass
    return RJA_TITLE_BLOCK, False


def place_plans(doc, sheet, plan_views, box):
    """The colored plans, all centred on the same point of the title block
    (box: title_block_box); the caller stacks more than one. Returns the
    viewports."""
    viewports = []
    for view in plan_views:
        viewports.append(Viewport.Create(doc, sheet.Id, view.Id,
                                         XYZ(0, 0, 0)))
    # Regenerate before SetBoxCenter: a box centre set before the new
    # viewport's crop has settled lands offset (found on Duct Performance).
    doc.Regenerate()
    for viewport in viewports:
        viewport.SetBoxCenter(XYZ(box[0] + PLAN_CENTRE[0],
                                  box[1] + PLAN_CENTRE[1], 0))
        _hide_viewport_title(doc, viewport)
    return viewports


def place_tables(doc, sheet, view, box, plan_viewports):
    """The tables beside the plans, off the left of the title block, tops
    level (Colin, 2026-12-31: one sheet, the tables can sit off it). With no
    plans they go inside the border. box: title_block_box. Returns the
    viewport."""
    viewport = Viewport.Create(doc, sheet.Id, view.Id, XYZ(0, 0, 0))
    _hide_viewport_title(doc, viewport)
    doc.Regenerate()
    left, bottom, right, top = _outline_of(viewport)
    width, height = right - left, top - bottom
    if plan_viewports:
        # A plan wider than the sheet pushes the tables further out.
        edge = min([box[0]] + [_outline_of(p)[0] for p in plan_viewports])
        x, y = edge - TABLES_GAP - width, box[3]
    else:
        x, y = box[0] + MARGIN_LEFT, box[3] - MARGIN_TOP
    viewport.SetBoxCenter(XYZ(x + width / 2.0, y - height / 2.0, 0))
    return viewport


def _outline_of(viewport):
    o = viewport.GetBoxOutline()
    return (o.MinimumPoint.X, o.MinimumPoint.Y,
            o.MaximumPoint.X, o.MaximumPoint.Y)
