# -*- coding: ascii -*-
"""The sheet of a Water Performance run (Colin, 2026-12-31: one sheet, the
tables can sit off it): plans on the title block, every table in one drafting
view off its left side.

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
        self.listed = 1

    def get_Parameter(self, _which):
        if self.listed is None:
            return None

        class Param(object):
            Set = staticmethod(lambda v: setattr(self, "listed", v))
            AsInteger = staticmethod(lambda: self.listed)
        return Param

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
            (wd, "BuiltInCategory"), (wd, "BuiltInParameter"),
            (wpr, "Transaction"), (wpr, "TransactionStatus"),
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

            keeps, breaks = "Committed", False

            def __init__(self, _doc, _name=None):
                self.open = False
            HasStarted = lambda self: True
            HasEnded = lambda self: not self.open

            def Start(self):
                self.open = True

            def end(self, how):
                if not self.open:
                    raise ValueError("already ended")
                self.open = False
                Tx.log.append(how)

            def Commit(self):
                self.end("commit")
                if Tx.breaks:
                    raise ValueError("commit broke")
                return Tx.keeps

            def RollBack(self):
                self.end("rollback")
        self.tx = Tx
        wpr.Transaction = Tx
        wpr.TransactionStatus = PT(Committed="Committed")
        wd.BuiltInParameter = PT(SHEET_SCHEDULED="listed")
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
             fixture="Water Closet, Flushometer Valve", errors=True, type_name="Lavatory"):
        plans = [(PT(Id=name), floor) for name, floor in plans]
        items = [self.item(n) for n in range(1, rows + 1)] if results else []
        pressure = [("FIXTURE OUTLETS BELOW MINIMUM PRESSURE - 2024 IPC E103.3, "
                     "TABLE 604.3", water_pressure.TABLE_COLUMNS,
                     [[fixture, "Cold", "34.1", "35.0",
                       "NO", "Water closet, siphonic, flushometer valve"]] *
                     failing, ["a note"])] if failing else []
        graph = report.TestFlushValveColumnPipeByPipe("build").build()
        for node in graph.nodes.values():
            node.type_name, node.is_public = type_name, True
        take_off = (graph, None, {"job": "J", "job_number": "1", "by": "c",
                                  "date": "d"}, recirc) if wsfu else None
        self.out = start._Output()
        self.printed = []
        self.out.print_md = self.printed.append
        self.made = wpr._make_sheet(
            self.doc, self.out, view, list(plans),
            dict((i.number, i.result) for i in items),
            "2026-12-31-082227", 0.1, pressure, take_off, items,
            [("WARNING", "w")] if errors else [])
        return "\n".join(self.printed)

    def tables(self):
        return [v for v in Viewport.made if isinstance(v.view, View)][0]

    def plans(self):
        return [v for v in Viewport.made if not isinstance(v.view, View)]

    def drawn(self):
        return [t[2] for v in self.views for t in v.texts]

    def test_one_sheet_a_short_number_and_the_time_in_the_name(self):
        text = self.make()
        self.assertEqual([(sh.SheetNumber, sh.Name) for sh in self.sheets],
                         [("WP-01", "Water Performance - P201 - 12-31 0822")])
        self.assertIn("Created sheet **WP-01** with the WSFU take-off.", text)
        self.assertNotIn("could not be measured", text)
        self.assertEqual(self.made, (self.sheets[0], self.views[0]))
        self.assertEqual(self.tx.log, ["commit"])

    def test_every_table_is_in_one_view_top_to_bottom(self):
        self.make(recirc=RECIRC)
        self.assertEqual(len(self.views), 1)
        order = ["SYSTEM ERRORS", "PIPES NEEDING ATTENTION",
                 "FIXTURE OUTLETS BELOW MINIMUM PRESSURE - 2024 IPC E103.3, "
                 "TABLE 604.3", "FIRM PIPE SIZING CHART", "DESIGN LOAD",
                 "WATER SUPPLY FIXTURE UNITS*",
                 "HOT WATER RECIRCULATION SIZING", "COLOR LEGEND"]
        tops = [[t[1] for t in self.views[0].texts if t[2] == title][0]
                for title in order]
        self.assertEqual(tops, sorted(tops, reverse=True))

    def test_the_next_free_number(self):
        self.existing = ["WP-01", "wp-02", "WP-TB-01-2026", "WP-03T"]
        self.make()
        self.assertEqual(self.sheets[0].SheetNumber, "WP-03")

    def test_the_tables_sit_left_of_the_title_block_tops_level(self):
        self.make(recirc=RECIRC)
        left, bottom, right, top = self.tables().rect()
        self.assertAlmostEqual(right, BOX[0] - 0.20)
        self.assertAlmostEqual(top, BOX[3])

    def test_they_follow_a_title_block_drawn_from_its_corner(self):
        # The GEM Studio block on bench TB-02C starts at 0, not -0.5.
        self.make()
        rja = self.plans()[0].center
        self.assertAlmostEqual(rja.X, 1.201)     # where Duct Performance puts it
        self.assertAlmostEqual(rja.Y, 1.212)
        Viewport.made, self.views = [], []
        self.new_box = (0.0, 0.0, 3.5, 2.5)
        self.make()
        self.assertAlmostEqual(self.tables().rect()[2], -0.20)
        self.assertAlmostEqual(self.plans()[0].center.X, 1.701)

    def test_a_plan_wider_than_the_sheet_pushes_them_out(self):
        Viewport.plan_size = (5.0, 1.44)
        self.make()
        plan = self.plans()[0].rect()
        self.assertLess(plan[0], BOX[0])
        self.assertAlmostEqual(self.tables().rect()[2], plan[0] - 0.20)

    def test_without_colored_plans_the_tables_go_on_the_sheet(self):
        self.make(plans=[], results=False)
        self.assertNotIn("PIPES NEEDING ATTENTION", self.drawn())
        self.assertNotIn("COLOR LEGEND", self.drawn())
        self.assertIn("SYSTEM ERRORS", self.drawn())
        left, _b, right, top = self.tables().rect()
        self.assertAlmostEqual(left, BOX[0] + 0.17)
        self.assertAlmostEqual(top, BOX[3] - 0.08)

    def test_the_title_block_is_the_one_on_the_source_sheet(self):
        self.make()
        self.assertEqual(self.sheets[0].type_id, "P201 block")
        self.sheets, self.source = [], None
        self.make()
        self.assertEqual(self.sheets[0].type_id, "first")

    def test_a_run_with_no_source_view_still_makes_its_sheet(self):
        self.make(plans=[], results=False, view=None)
        self.assertEqual(self.sheets[0].Name,
                         "Water Performance - no sheet - 12-31 0822")

    def test_a_refused_number_is_said(self):
        Sheet.refused = ("WP-01",)
        self.assertIn("did not take the sheet number WP-01; the sheet is A999",
                      self.make())

    def test_a_block_that_cannot_be_measured_is_said(self):
        self.new_box = None
        self.assertIn("title block of sheet WP-01 could not be measured",
                      self.make())

    def test_no_title_block_keeps_the_tables_in_their_view(self):
        self.block_types = []
        text = self.make()
        self.assertIn("No title block is loaded", text)
        self.assertIn("drafting view Water Performance Tables - ", text)
        self.assertNotIn("Created", text)
        self.assertEqual(self.made, (None, self.views[0]))
        self.assertEqual(self.tx.log, ["commit"])

    def test_the_sheet_stays_out_of_the_sheet_list(self):
        text = self.make()
        self.assertEqual(self.sheets[0].listed, 0)
        self.assertNotIn("Appears In Sheet List", text)

    def test_filing_the_sheet_does_not_put_it_back_on_the_list(self):
        def file_it(_doc, sheet, _like):
            sheet.listed = 1
        wpr.revit_helpers.file_like_source_sheet = file_it
        self.make()
        self.assertEqual(self.sheets[0].listed, 0)

    def test_a_commit_that_breaks_is_said(self):
        self.tx.breaks = True
        text = self.make()
        self.assertIn("The sheet failed: commit broke", text)
        self.assertNotIn("Created", text)

    def test_a_sheet_that_cannot_be_taken_off_the_list_is_said(self):
        start = Sheet.__init__

        def unlisted(sheet, type_id):
            start(sheet, type_id)
            sheet.listed = None
        Sheet.__init__ = unlisted
        try:
            text = self.make()
        finally:
            Sheet.__init__ = start
        self.assertIn("Created sheet **WP-01**", text)
        self.assertIn("Turn off Appears In Sheet List", text)

    def test_a_sheet_revit_did_not_keep_is_not_claimed(self):
        self.tx.keeps = "RolledBack"
        text = self.make()
        self.assertNotIn("Created", text)
        self.assertIn("Revit did not keep the sheet", text)
        self.assertIsNone(self.made)

    def test_no_results_makes_no_sheet(self):
        text = self.make(plans=[], results=False, wsfu=False, failing=0,
                         errors=False)
        self.assertEqual((self.sheets, self.made), ([], None))
        self.assertIn("Nothing to put on a sheet", text)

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

    def test_a_long_fixture_name_widens_the_take_off(self):
        # Bench 4: "... ZERO WSFU TEST, PUBLIC" ran into QUANTITY.
        name = "Drinking Fountain - ZERO WSFU TEST AND LONGER STILL"
        self.make(type_name=name)
        view = self.views[0]
        x, _y, text = [t[:3] for t in view.texts if t[2].startswith(name)][0]
        quantity = [t[0] for t in view.texts if t[2] == "QUANTITY"][0]
        half = len("QUANTITY") * rd.BOLD_CHAR_W / 2.0
        self.assertLessEqual(x + len(text) * rd.CHAR_W, quantity - half)
        band = [f for f in view.fills if f[4] == rd.RJA_BLUE]
        self.assertGreater(max(f[2] for f in band), 0.95)

    def test_the_reason_wraps_and_its_row_grows(self):
        self.make(rows=1)
        texts = [t[2] for t in self.views[0].texts]
        reason = wf.row_cells(self.item(1))[2]
        self.assertEqual(reason, LONG)
        pieces = [t for t in texts if t and t in LONG and len(t) > 12]
        self.assertGreater(len(pieces), 1)
        self.assertEqual(" ".join(pieces), LONG)
        ys = [t[1] for t in self.views[0].texts if t[2] in pieces]
        self.assertAlmostEqual(ys[0] - ys[1], rd.TEXT_H)

    def test_number_columns_are_centred_and_the_reason_reads_left(self):
        self.make(rows=1)
        align = dict((t[2], t[4]) for t in self.views[0].texts)
        self.assertEqual(align["FPS"], "center")
        self.assertEqual(align["8.8"], "center")
        self.assertEqual(align["REASON"], "left")

    def test_the_band_is_as_wide_as_the_table_under_it(self):
        self.make(fixture="X" * 75, wsfu=False, results=False)
        fills = self.views[0].fills
        band = [f for f in fills if f[4] == rd.RJA_BLUE][-2]    # pressure
        self.assertAlmostEqual(band[2], max(f[2] for f in fills))

    def test_floors_are_stacked_with_their_names(self):
        self.make(plans=[("a", "FIRST FLOOR"), ("b", "SECOND FLOOR")])
        self.assertEqual([(v.view, name) for v, name in self.stacked],
                         [("a", "FIRST FLOOR"), ("b", "SECOND FLOOR")])
        self.stacked = []
        wpr.duct_perf_run._layout_level_viewports = (
            lambda _s, vps, _t: self.stacked.extend(vps))
        self.make()
        self.assertEqual(self.stacked, [])       # one floor keeps its centre

    def test_a_failed_sheet_says_what_was_lost(self):
        def fail(*_a):
            raise ValueError("boom")
        saved, wd.build_tables_view = wd.build_tables_view, fail
        try:
            text = self.make()
        finally:
            wd.build_tables_view = saved
        self.assertIn("The sheet failed: boom", text)
        self.assertIn("the colored plans are kept", text)
        self.assertIn("The WSFU take-off was not made", text)
        self.assertNotIn("Created", text)
        self.assertEqual((self.tx.log, self.made), (["rollback"], None))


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
