# -*- coding: ascii -*-
"""The two sheets of a Water Performance run (Colin, 2026-12-31): plans and
legend on WP-01, tables in three columns on WP-01T, all inside the border.

Plain CPython. Drawing is recorded, viewports and sheets are fakes whose
outline is the real extent of what was drawn.

Run:  python _test_water_sheets.py
"""

import os
import sys
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import _test_water_perf_start as start    # noqa: E402  installs the fakes
import rja_drafting as rd                 # noqa: E402
import water_drafting as wd               # noqa: E402
import water_flagging as wf               # noqa: E402
import water_perf_run as wpr              # noqa: E402
import water_performance as wp            # noqa: E402
import water_pressure                     # noqa: E402
import _test_water_report as report       # noqa: E402

PT = types.SimpleNamespace
BOX = (-0.50, 0.0, 3.13, 2.50)
LONG = ("Undersized, and 12 more pipe(s) downstream (check each). Required "
        "size becomes 3/4 in at pipe 4224442; 1 in at pipe 4224443; 1/2 in at "
        "pipe 4224444; +3 more")


RECIRC = {"heat_loss_btu_per_100ft": 5000.0, "delta_t_f": 20.0, "min_gpm": 0.5,
          "total_gpm": 1.0, "return_length_ft": 180.0, "legs": [
              {"number": n, "method": "BRANCH", "start_element_id": 4187367,
               "effective_length_ft": 112.3, "heat_loss_btuh": 5614.0,
               "calc_gpm": 0.56, "gpm": 0.56, "actual_delta_t_f": 20.0}
              for n in (1, 2)]}


class XYZ(object):
    def __init__(self, x, y, z=0):
        self.X, self.Y, self.Z = x, y, z


class View(object):
    def __init__(self, name):
        self.Id, self.name = self, name
        self.texts, self.fills, self.lines = [], [], []

    def size(self):
        drawn = self.fills + self.lines
        xs = [x for f in drawn for x in (f[0], f[2])]
        ys = [y for f in drawn for y in (f[1], f[3])]
        return max(xs) - min(xs), max(ys) - min(ys)


class Viewport(object):
    made = []
    plan_size = (2.86, 1.44)

    def __init__(self, sheet, view):
        self.sheet, self.view, self.center = sheet, view, XYZ(0, 0)
        Viewport.made.append(self)

    @staticmethod
    def Create(_doc, sheet_id, view_id, _point):
        return Viewport(sheet_id, view_id)

    def SetBoxCenter(self, point):
        self.center = point

    def GetBoxOutline(self):
        w, h = (self.view.size() if isinstance(self.view, View)
                else Viewport.plan_size)
        x, y = self.center.X, self.center.Y
        return PT(MinimumPoint=XYZ(x - w / 2, y - h / 2),
                  MaximumPoint=XYZ(x + w / 2, y + h / 2))

    def rect(self):
        o = self.GetBoxOutline()
        return (o.MinimumPoint.X, o.MinimumPoint.Y,
                o.MaximumPoint.X, o.MaximumPoint.Y)


class Block(object):
    """A title block on a sheet: no size until the model regenerates."""

    def __init__(self, doc, type_id, box=BOX):
        self.doc, self.type_id, self.box = doc, type_id, box

    def GetTypeId(self):
        return self.type_id

    def get_BoundingBox(self, _sheet):
        if self.box is None or not self.doc.regenerated:
            return None
        b = self.box
        return PT(Min=XYZ(b[0], b[1]), Max=XYZ(b[2], b[3]))


class Doc(object):
    def __init__(self):
        self.regenerated = 0

    def Regenerate(self):
        self.regenerated += 1


class Sheet(object):
    """Takes any number but the refused ones, as Revit does."""
    refused = ()

    def __init__(self, type_id):
        self.type_id, self.Name, self._number = type_id, "", "A999"

    @property
    def Id(self):
        return self._number

    @property
    def SheetNumber(self):
        return self._number

    @SheetNumber.setter
    def SheetNumber(self, value):
        if value in Sheet.refused:
            raise ValueError("in use")
        self._number = value


class SheetTests(unittest.TestCase):

    def setUp(self):
        Viewport.made, Viewport.plan_size = [], (2.86, 1.44)
        Sheet.refused = ()
        self.doc = Doc()
        self.source = PT(SheetNumber="P201", Id="P201")
        self.block_types, self.new_box = ["first"], BOX
        self.views, self.sheets, self.lines = [], [], []
        self.saved = [(m, n, getattr(m, n)) for m, n in (
            (rd, "_t"), (rd, "_fill"), (rd, "_line"), (wd, "_t"), (wd, "XYZ"),
            (wd, "Viewport"), (wd, "_Style"), (wd, "_new_drafting_view"),
            (wd, "_hide_viewport_title"), (wd, "_title_block_type_id"),
            (wd, "FilteredElementCollector"), (wd, "ViewSheet"),
            (wd, "BuiltInCategory"), (wpr, "Transaction"), (wpr, "SubTransaction"),
            (wpr, "FilteredElementCollector"), (wpr, "duct_perf_run"),
            (wpr, "revit_helpers"))]

        def text(_st, view, x, y, value, kind="text", align="left"):
            if value:
                view.texts.append((x, y, str(value), kind, align))

        rd._t = wd._t = text
        rd._fill = lambda _s, v, *f: v.fills.append(f)
        rd._line = lambda _s, v, *f: v.lines.append(f)
        wd.XYZ, wd.Viewport = XYZ, Viewport
        wd._Style = lambda _doc: PT(region_type_id=None, scale=1.0)
        wd._hide_viewport_title = lambda *_a: True
        wd._title_block_type_id = lambda _d: (self.block_types or [None])[0]
        wd.BuiltInCategory = PT(OST_TitleBlocks=1)

        def on_sheet(_doc, sheet_id):
            blocks = [] if not self.block_types else [
                Block(self.doc, "P201 block" if sheet_id == "P201" else "new",
                      self.new_box)]
            return PT(OfCategory=lambda _c: PT(
                WhereElementIsNotElementType=lambda: blocks))
        wd.FilteredElementCollector = on_sheet

        def view(_doc, name):
            self.views.append(View(name))
            return self.views[-1]
        wd._new_drafting_view = view

        def sheet(_doc, type_id):
            self.sheets.append(Sheet(type_id))
            return self.sheets[-1]
        wd.ViewSheet = PT(Create=sheet)

        class Tx(object):
            log = []

            def __init__(self, _doc, _name=None):
                pass
            Start = lambda self: None
            Commit = lambda self: Tx.log.append("commit")
            RollBack = lambda self: Tx.log.append("rollback")
        self.tx = Tx
        wpr.Transaction = wpr.SubTransaction = Tx
        self.existing = []
        wpr.FilteredElementCollector = lambda _d: PT(
            OfClass=lambda _c: [PT(SheetNumber=n) for n in self.existing])
        self.stacked = []
        wpr.duct_perf_run = PT(
            bind=lambda *_a: None, _view_name=lambda v: v.name,
            _layout_level_viewports=lambda _s, vps, _t: self.stacked.extend(vps))
        wpr.revit_helpers = PT(
            sheet_hosting_view=lambda _d, v: self.source if v.Id else None,
            file_like_source_sheet=lambda *_a: None)

    def tearDown(self):
        for module, name, value in self.saved:
            setattr(module, name, value)

    def item(self, number, label=wp.RED):
        result = wp.PipeResult(number)
        result.label, result.system = label, "cold"
        result.drawn_in, result.required_nominal = 0.75, "1"
        result.gpm, result.fps, result.reason = 13.3, 8.8, ""
        return wf.Item(number, result, list(range(12)), [
            (4224442, "3/4"), (4224443, "1"), (4224444, "1/2"), (1, "1"),
            (2, "1"), (3, "1")])

    def make(self, rows=9, plans=(("plan", "FIRST FLOOR"),), wsfu=True,
             failing=2, results=True, recirc=None, view=PT(Id="view"),
             fixture="Water Closet, Flushometer Valve", errors=True):
        plans = [(PT(Id=name), floor) for name, floor in plans]
        items = [self.item(n) for n in range(1, rows + 1)] if results else []
        pressure = [("FIXTURE OUTLETS BELOW MINIMUM PRESSURE - 2024 IPC E103.3, "
                     "TABLE 604.3", water_pressure.TABLE_COLUMNS,
                     [[fixture, "Cold", "34.1", "35.0",
                       "NO", "Water closet, siphonic, flushometer valve"]] *
                     failing, ["a note"])] if failing else []
        graph = report.TestFlushValveColumnPipeByPipe("build").build()
        for node in graph.nodes.values():
            node.type_name, node.is_public = "Lavatory", True
        take_off = (graph, None, {"job": "J", "job_number": "1", "by": "c",
                                  "date": "d"}, recirc) if wsfu else None
        self.out = start._Output()
        self.printed = []
        self.out.print_md = self.printed.append
        self.made = wpr._make_sheets(
            self.doc, self.out, view, list(plans),
            dict((i.number, i.result) for i in items),
            "2026-12-31-082227", 0.1, pressure, take_off, items,
            [("WARNING", "w")] if errors else [])
        return "\n".join(self.printed)

    def on(self, number):
        return [v for v in Viewport.made if v.sheet == number]

    def test_two_sheets_short_numbers_and_the_time_in_the_name(self):
        text = self.make()
        self.assertEqual([s.SheetNumber for s in self.sheets],
                         ["WP-01", "WP-01T"])
        self.assertEqual(self.sheets[0].Name,
                         "Water Performance - P201 - 12-31 0822")
        self.assertIn("Plan sheet **WP-01**, Tables sheet **WP-01T**", text)
        self.assertIn("**WP-01T** with the WSFU take-off", text)
        self.assertEqual([(w, sh.SheetNumber, len(v)) for w, sh, v in self.made],
                         [("Plan sheet", "WP-01", 2), ("Tables sheet", "WP-01T", 3)])

    def test_the_title_block_is_the_one_on_the_source_sheet(self):
        self.make()
        self.assertEqual([sh.type_id for sh in self.sheets], ["P201 block"] * 2)
        self.sheets = []
        self.source = None
        self.make()
        self.assertEqual([sh.type_id for sh in self.sheets], ["first"] * 2)

    def test_a_run_with_no_source_view_still_makes_its_sheet(self):
        self.make(plans=[], results=False, view=None)
        self.assertEqual(self.sheets[0].Name,
                         "Water Performance Tables - no sheet - 12-31 0822")

    def test_a_refused_number_is_said(self):
        Sheet.refused = ("WP-01T",)
        self.assertIn("did not take the sheet number WP-01T; the sheet is A999",
                      self.make())

    def test_a_block_that_cannot_be_measured_is_said(self):
        self.new_box = None
        self.assertIn("title block of sheet WP-01T could not be measured",
                      self.make())

    def test_a_smaller_title_block_is_measured_not_assumed(self):
        self.new_box = (-0.5, 0.0, 2.4, 1.9)
        text = self.make()
        self.assertNotIn("could not be measured", text)
        self.assertIn("runs past the border of sheet WP-01T", text)
        self.assertAlmostEqual(self.on("WP-01T")[0].rect()[3], 1.9 - 0.08)

    def test_no_title_block_keeps_the_tables_in_drafting_views(self):
        self.block_types = []
        text = self.make()
        self.assertIn("No title block is loaded", text)
        self.assertIn("WSFU Take-Off", text)
        self.assertNotIn("Created:", text)
        self.assertEqual([(w, sh, len(v)) for w, sh, v in self.made],
                         [("Tables sheet", None, 3)])
        self.assertEqual(self.tx.log, ["rollback", "commit", "commit"])

    def test_no_results_makes_no_sheet(self):
        text = self.make(plans=[], results=False, wsfu=False, failing=0,
                         errors=False)
        self.assertEqual((self.sheets, self.made), ([], []))
        self.assertIn("Nothing to put on a sheet", text)

    def test_the_next_free_number_skips_a_pair_in_use(self):
        self.existing = ["WP-01", "WP-01T", "wp-02t", "WP-TB-01-2026"]
        self.make()
        self.assertEqual([s.SheetNumber for s in self.sheets],
                         ["WP-03", "WP-03T"])

    def test_everything_sits_inside_the_border_without_overlap(self):
        text = self.make(recirc=RECIRC)
        self.assertNotIn("runs past", text)
        self.assertNotIn("covers part", text)
        self.assertIn("HOT WATER RECIRCULATION SIZING",
                      [t[2] for v in self.views for t in v.texts])
        for number, count in (("WP-01", 2), ("WP-01T", 3)):
            rects = [v.rect() for v in self.on(number)]
            self.assertEqual(len(rects), count)
            for r in rects:
                self.assertGreaterEqual(r[0], BOX[0] + 0.13)
                self.assertGreaterEqual(r[1], BOX[1] + 0.04)
                self.assertLessEqual(r[2], 2.72)     # left of the logo column
                self.assertLessEqual(r[3], BOX[3] - 0.07)
            for i, a in enumerate(rects):
                for b in rects[i + 1:]:
                    self.assertTrue(a[2] <= b[0] or b[2] <= a[0] or
                                    a[3] <= b[1] or b[3] <= a[1], (a, b))

    def test_a_long_list_that_leaves_the_sheet_is_named(self):
        self.assertIn("runs past the border of sheet WP-01T",
                      self.make(rows=80))

    def test_a_table_over_the_title_column_is_named(self):
        # Ends inside the title block's outer edge but on its title column.
        text = self.make(fixture="X" * 75)
        ends = self.on("WP-01T")[-1].rect()[2]
        self.assertTrue(2.72 < ends < BOX[2], ends)
        self.assertIn("runs past the border of sheet WP-01T", text)

    def test_a_floor_past_the_border_is_named(self):
        def stack(_sheet, vps, _type):
            vps[1][0].SetBoxCenter(XYZ(1.2, -0.36))
        wpr.duct_perf_run._layout_level_viewports = stack
        text = self.make(plans=[("a", "FIRST FLOOR"), ("b", "SECOND FLOOR")])
        self.assertIn("the plan of SECOND FLOOR runs past the border", text)

    def test_a_plan_under_the_legend_is_said(self):
        Viewport.plan_size = (2.9, 2.3)
        self.assertIn("legend covers part of a plan", self.make())

    def test_a_missing_legend_is_said(self):
        saved, wd.build_legend_view = wd.build_legend_view, lambda *_a: None
        try:
            text = self.make()
        finally:
            wd.build_legend_view = saved
        self.assertIn("sheet WP-01 has no color legend", text)
        self.assertIn("Plan sheet **WP-01**", text)

    def test_no_cell_text_is_wider_than_its_column(self):
        self.make()
        for view in self.views:
            for x, y, value, kind, align in view.texts:
                if align != "left" or kind not in ("text", "bold"):
                    continue
                right = min([f[2] for f in view.fills
                             if f[0] - 1e-6 <= x < f[2] - 1e-6 and
                             f[3] - 1e-6 <= y <= f[1] + 1e-6] or [9.9])
                self.assertLessEqual(x + len(value) * rd.CHAR_W, right + 0.01,
                                     value)

    def test_the_reason_wraps_and_its_row_grows(self):
        self.make(rows=1)
        texts = [t[2] for t in self.views[1].texts]
        reason = wf.row_cells(self.item(1))[2]
        self.assertEqual(reason, LONG)
        pieces = [t for t in texts if t and t in LONG and len(t) > 12]
        self.assertGreater(len(pieces), 1)
        self.assertEqual(" ".join(pieces), LONG)
        ys = [t[1] for t in self.views[1].texts if t[2] in pieces]
        self.assertAlmostEqual(ys[0] - ys[1], rd.TEXT_H)

    def test_number_columns_are_centred_and_the_reason_reads_left(self):
        self.make(rows=1)
        align = dict((t[2], t[4]) for t in self.views[1].texts)
        self.assertEqual(align["FPS"], "center")
        self.assertEqual(align["8.8"], "center")
        self.assertEqual(align["REASON"], "left")

    def test_the_band_is_as_wide_as_the_table_under_it(self):
        self.make()
        view = self.views[2]                     # pressure and pump
        band = view.fills[0]
        self.assertAlmostEqual(band[2], max(f[2] for f in view.fills))

    def test_floors_are_stacked_with_their_names(self):
        self.make(plans=[("a", "FIRST FLOOR"), ("b", "SECOND FLOOR")])
        self.assertEqual([(v.view, name) for v, name in self.stacked],
                         [("a", "FIRST FLOOR"), ("b", "SECOND FLOOR")])
        self.stacked = []
        wpr.duct_perf_run._layout_level_viewports = (
            lambda _s, vps, _t: self.stacked.extend(vps))
        self.make()
        self.assertEqual(self.stacked, [])       # one floor keeps its centre

    def test_without_colored_plans_only_the_tables_sheet(self):
        text = self.make(plans=[], results=False)
        self.assertEqual([s.SheetNumber for s in self.sheets], ["WP-01T"])
        self.assertNotIn("PIPES NEEDING ATTENTION",
                         [t[2] for v in self.views for t in v.texts])
        self.assertIn("SYSTEM ERRORS",
                      [t[2] for v in self.views for t in v.texts])
        self.assertIn("Tables sheet **WP-01T**", text)

    def test_a_failed_tables_sheet_keeps_the_plan_sheet(self):
        def fail(*_a):
            raise ValueError("boom")
        saved, wd.build_result_views = wd.build_result_views, fail
        try:
            text = self.make()
        finally:
            wd.build_result_views = saved
        self.assertIn("Tables sheet failed: boom", text)
        self.assertIn("The WSFU take-off was not made", text)
        self.assertIn("Created: Plan sheet **WP-01**.", text)
        self.assertEqual(self.tx.log[-3:], ["commit", "rollback", "commit"])


class LeaderTests(unittest.TestCase):

    def setUp(self):
        self.saved = [(n, getattr(wpr, n)) for n in ("Line", "XYZ")]
        wpr.XYZ = XYZ
        wpr.Line = PT(CreateBound=lambda a, b: (a, b))
        self.drawn = []

    def tearDown(self):
        for name, value in self.saved:
            setattr(wpr, name, value)

    def leader(self, center, draw=None):
        doc = PT(Create=PT(NewDetailCurve=draw or (
            lambda _v, line: self.drawn.append(line))))
        return wpr._leader(doc, PT(Origin=XYZ(0, 0, 14.0)), (0.0, 0.0),
                           center, 0.6)

    def test_from_the_pipe_to_the_edge_of_the_circle_on_the_level(self):
        self.assertIsNone(self.leader((0.0, 2.4)))
        a, b = self.drawn[0]
        self.assertEqual((a.X, a.Y, a.Z), (0.0, 0.0, 14.0))
        self.assertAlmostEqual(b.Y, 1.8)
        self.assertEqual((b.X, b.Z), (0.0, 14.0))

    def test_a_refused_line_gives_the_reason(self):
        def refuse(*_a):
            raise ValueError("not in the plane")
        self.assertEqual(self.leader((0.0, 2.4), refuse), "not in the plane")


class MarkSpotTests(unittest.TestCase):

    def test_the_middle_when_it_is_free(self):
        self.assertEqual(wf.mark_spot((0, 0), (10, 0), [], 1.2),
                         ((5, 0), None, True))

    def test_along_the_pipe_when_the_middle_is_taken(self):
        self.assertEqual(wf.mark_spot((0, 0), (10, 0), [(5, 0.5)], 1.2),
                         ((3.0, 0.0), None, True))

    def test_off_a_riser_with_a_leader(self):
        spot, pipe, clear = wf.mark_spot((3, 3), (3, 3), [(3, 3)], 1.2)
        self.assertEqual(pipe, (3, 3))
        self.assertEqual(spot, (3.0, 4.2))
        self.assertTrue(clear)

    def test_sideways_when_the_crop_leaves_no_room_square_to_it(self):
        spot, pipe, clear = wf.mark_spot((3, 3), (3, 3), [(3, 3)], 1.2,
                                         (-9, 2.5, 9, 3.5))
        self.assertEqual((spot, pipe, clear), ((4.2, 3.0), (3, 3), True))

    def test_no_clear_spot_is_flagged(self):
        self.assertEqual(wf.mark_spot((3, 3), (3, 3), [(3, 3)], 1.2,
                                      (2.9, 2.9, 3.1, 3.1)),
                         ((3.0, 3.0), None, False))

    def test_another_part_of_the_pipe_when_the_middle_is_cropped(self):
        self.assertEqual(
            wf.mark_spot((0, 0), (10, 0), [], 1.2, (0, -1, 4, 1)),
            ((3.0, 0.0), None, True))

    def test_none_when_the_pipe_is_outside_the_crop(self):
        self.assertIsNone(wf.mark_spot((0, 0), (10, 0), [], 1.2,
                                       (20, 20, 30, 30)))


if __name__ == "__main__":
    unittest.main()
