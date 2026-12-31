# -*- coding: ascii -*-
"""Water Performance: one run, one colored plan per floor (Colin, 2026-12-31,
bench TB-02: 168 of 449 pipes sat on the second floor, never colored, and
table rows 8 and 9 had no circle and no message).

Plain CPython. The real plan picker (duct_perf_run) runs on a fake model.

Run:  python _test_water_floor_plans.py
"""

import os
import sys
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


class _Any(object):
    def __init__(self, *args, **kwargs):
        self.args = args


class _RevitModule(types.ModuleType):
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        value = type(name, (_Any,), {})
        setattr(self, name, value)
        return value


for _name in ("clr", "pyrevit", "Autodesk", "Autodesk.Revit", "Autodesk.Revit.DB",
              "Autodesk.Revit.DB.Plumbing", "Autodesk.Revit.DB.Mechanical",
              "Autodesk.Revit.UI", "Autodesk.Revit.UI.Selection",
              "Autodesk.Revit.Exceptions", "System",
              "System.Collections.Generic"):
    sys.modules[_name] = _RevitModule(_name)
DB = sys.modules["Autodesk.Revit.DB"]
sys.modules["pyrevit"].HOST_APP = types.SimpleNamespace(version="2027")


class Id(object):
    def __init__(self, value):
        self.Value = self.IntegerValue = value

    def __eq__(self, other):
        return isinstance(other, Id) and other.Value == self.Value

    def __ne__(self, other):
        return not self == other

    def __hash__(self):
        return hash(self.Value)


class ElementIdFake(Id):
    InvalidElementId = Id(-1)


DB.ElementId = ElementIdFake
DB.BuiltInParameter = types.SimpleNamespace(
    VIEW_NAME="VIEW_NAME", DATUM_TEXT="DATUM_TEXT",
    VIEWER_VOLUME_OF_INTEREST_CROP="SCOPE", SHEET_NUMBER=1, SHEET_NAME=2)
DB.ViewType = types.SimpleNamespace(FloorPlan="FloorPlan",
                                    CeilingPlan="CeilingPlan")
DB.ViewDuplicateOption = types.SimpleNamespace(Duplicate="Duplicate")



class Overrides(object):
    def SetProjectionLineColor(self, _color):
        pass

    SetSurfaceForegroundPatternColor = SetProjectionLineColor
    SetSurfaceForegroundPatternId = SetProjectionLineColor


DB.OverrideGraphicSettings = Overrides

LOG = []


class _Log(object):
    def __getattr__(self, _name):
        return lambda *a, **k: LOG.append(a)


sys.modules["ui_helpers"] = _RevitModule("ui_helpers")
_hvac = _RevitModule("hvac_graph")
_hvac.log = _Log()
_hvac.solid_fill_pattern_id = lambda _doc: ElementIdFake.InvalidElementId
sys.modules["hvac_graph"] = _hvac

import duct_perf_run     # noqa: E402
import water_perf_run    # noqa: E402
import water_performance  # noqa: E402

PT = types.SimpleNamespace
REAL_NAME_VIEW = water_perf_run.rja_drafting._name_view


class XYZFake(object):
    def __init__(self, x, y, z):
        self.X, self.Y, self.Z = x, y, z


duct_perf_run.XYZ = XYZFake


class Param(object):
    def __init__(self, value):
        self.value = value

    def AsString(self):
        return self.value


class Named(object):
    """A level, template or view whose name is read by built in parameter."""
    def __init__(self, eid, name):
        self.Id = Id(eid)
        self._name = name

    def get_Parameter(self, which):
        return Param(self._name) if which in ("VIEW_NAME", "DATUM_TEXT") else None


class Level(Named):
    def __init__(self, eid, name, elevation):
        Named.__init__(self, eid, name)
        self.Elevation = elevation


class _Same(object):
    """An identity crop transform."""
    @staticmethod
    def OfPoint(p):
        return p


def box(x0, y0, x1, y1, z=0.0):
    return PT(Min=XYZFake(x0, y0, z), Max=XYZFake(x1, y1, z), Transform=_Same)


PLUMBING = Named(900, "RJA Plumbing - 1/4 Domestic")
MECHANICAL = Named(901, "RJA Mechanical - 1/4")


class Plan(Named):
    IsTemplate = False
    ViewType = "FloorPlan"
    CropBoxActive = True
    Scale = 48
    Origin = None

    def __init__(self, doc, eid, name, level, crop, template=PLUMBING,
                 bad_names=()):
        Named.__init__(self, eid, name)
        self.doc = doc
        self.GenLevel = level
        self.CropBox = box(*crop)
        self.ViewTemplateId = template.Id if template else Id(-1)
        self.overrides = {}
        self.source = None
        self.bad_names = bad_names
        self.Document = doc
        doc.add(self)

    @property
    def Name(self):
        return self._name

    @Name.setter
    def Name(self, value):
        if any(b in value for b in self.bad_names):
            raise Exception("bad name")
        self._name = value

    def GetPrimaryViewId(self):
        return Id(-1)

    def CanViewBeDuplicated(self, _option):
        return True

    def Duplicate(self, _option):
        if getattr(self, "refuses", False):
            raise Exception("Revit refused the copy")
        crop = self.CropBox
        copy = Plan(self.doc, self.doc.new_id(), self._name + " Copy",
                    self.GenLevel, (crop.Min.X, crop.Min.Y, crop.Max.X, crop.Max.Y))
        copy.source = self
        self.doc.copies.append(copy)
        return copy.Id

    def SetElementOverrides(self, eid, _ogs):
        self.overrides[eid.Value] = True


class Doc(object):
    def __init__(self):
        self.elements = {}
        self.copies = []
        self.sheets = []
        self.next = 5000
        self.ActiveView = None

    def add(self, e):
        self.elements[e.Id.Value] = e

    def new_id(self):
        self.next += 1
        return self.next

    def GetElement(self, eid):
        return self.elements.get(eid.Value)

    def Regenerate(self):
        pass

    def on_sheet(self, number, *views):
        vps = []
        for v in views:
            vp = PT(Id=Id(self.new_id()), ViewId=v.Id)
            self.add(vp)
            vps.append(vp.Id)
        self.sheets.append(PT(SheetNumber=number, GetAllViewports=lambda: vps))


class Collector(object):
    def __init__(self, doc):
        self.doc = doc

    def OfClass(self, cls):
        if cls is duct_perf_run.ViewSheet:
            return list(self.doc.sheets)
        return [e for e in list(self.doc.elements.values()) if isinstance(e, Plan)]


class Tx(object):
    """Ends once, as Revit's does: a second end raises."""
    log = []
    keeps = "Committed"
    breaks = ()              # names whose Commit ends it, then raises

    def __init__(self, _doc, name="part"):
        self.name = name
        self.open = False

    def HasStarted(self):
        return True

    def HasEnded(self):
        return not self.open

    def end(self):
        if not self.open:
            raise ValueError("already ended")
        self.open = False

    def Start(self):
        self.open = True
        Tx.log.append((self.name, "start"))

    def Commit(self):
        self.end()
        Tx.log.append((self.name, "commit"))
        if self.name in Tx.breaks:
            raise ValueError("commit broke")
        return Tx.keeps

    def RollBack(self):
        self.end()
        Tx.log.append((self.name, "rollback"))


class Output(object):
    def __init__(self):
        self.lines = []

    def print_md(self, text):
        self.lines.append(text)

    def text(self):
        return "\n".join(self.lines)


class Pipe(object):
    def __init__(self, eid, level, x=5.0, y=5.0):
        self.Id = Id(eid)
        self.ReferenceLevel = level
        self.Location = PT(Curve=PT(
            Evaluate=lambda _t, _n: XYZFake(x, y, 0.0),
            GetEndPoint=lambda i: XYZFake(x - 1 + 2 * i, y, 0.0)))
        self.xy = (x, y)

    def get_BoundingBox(self, _view):
        x, y = self.xy
        return box(x - 1, y - 1, x + 1, y + 1)


G, R = water_performance.GREEN, water_performance.RED


class FloorPlans(unittest.TestCase):

    def setUp(self):
        Tx.log = []
        Tx.keeps, Tx.breaks = "Committed", ()
        self.marks = []
        wpr, dpr = water_perf_run, duct_perf_run
        dpr.FilteredElementCollector = Collector
        dpr.ViewPlan = Plan
        wpr.Transaction = wpr.SubTransaction = Tx
        wpr.TransactionStatus = PT(Committed="Committed")
        wpr.XYZ = XYZFake
        wpr._keynote_symbol = lambda _d, _o=None: PT(IsActive=True)
        wpr.rja_drafting = PT(
            place_mark=self.place_mark, _text_note_type_id=lambda _d: Id(1),
            _name_view=REAL_NAME_VIEW)
        self.refuse = set()
        self.spots = []
        self.as_text = set()
        self.doc = Doc()
        self.out = Output()
        self.l1 = Level(1, "FIRST FLOOR", 0.0)
        self.l2 = Level(2, "SECOND FLOOR", 14.0)
        self.deck = Level(3, "FIRST FLOOR B.O.S", 12.67)
        for e in (self.l1, self.l2, self.deck, PLUMBING, MECHANICAL):
            self.doc.add(e)
        self.p1 = Plan(self.doc, 101, "BENCH 2 - FIRST", self.l1, (0, 0, 70, 65))

    def second(self, eid=102, crop=(0, 0, 70, 65), name="BENCH 2 - SECOND",
               template=PLUMBING, **kw):
        return Plan(self.doc, eid, name, self.l2, crop, template, **kw)

    def place_mark(self, _doc, view, point, text, _symbol, _tt):
        self.spots.append((round(point.X, 2), round(point.Y, 2)))
        if text in self.refuse:
            return False, "refused"
        self.marks.append((view.source.Id.Value if view.source else "made", text))
        return True, "its Label is read only" if text in self.as_text else None

    def run_plans(self, pipes, flagged=(), active=None, fixtures=()):
        """pipes: [Pipe]; flagged: pipe ids, numbered 1, 2, 3 in order;
        fixtures: levels a fixture sits on."""
        graph = PT(nodes=dict((p.Id.Value, PT(element=p, kind="pipe"))
                              for p in pipes))
        for n, level in enumerate(fixtures, 7001):
            graph.nodes[n] = PT(element=Pipe(n, level), kind="fixture")
        results = dict((p.Id.Value, PT(label=R if p.Id.Value in flagged else G,
                                       element_id=p.Id.Value)) for p in pipes)
        items = [PT(number=n, result=results[eid])
                 for n, eid in enumerate(flagged, 1)]
        active = active or self.p1
        self.doc.ActiveView = active
        floors, level_of = water_perf_run._floors_or_open_plan(
            self.doc, self.out, active, graph, results)
        return water_perf_run._make_colored_views(
            self.doc, self.out, active, floors, level_of, graph, results, {},
            "STAMP", items)

    def test_one_floor_is_the_open_plan_only(self):
        made = self.run_plans([Pipe(11, self.l1), Pipe(12, self.deck)], [11])
        self.assertEqual([v.source.Id.Value for v, _n in made], [101])
        self.assertEqual(made[0][0].Name, "Water Performance - STAMP")
        self.assertNotIn("Plans:", self.out.text())

    def test_two_floors_two_plans_lowest_first(self):
        p2 = self.second()
        self.doc.on_sheet("TB-02", self.p1, p2)
        made = self.run_plans([Pipe(21, self.l2), Pipe(11, self.l1)])
        self.assertEqual([(v.source.Id.Value, n) for v, n in made],
                         [(101, "FIRST FLOOR"), (102, "SECOND FLOOR")])
        self.assertEqual(made[1][0].Name,
                         "Water Performance - STAMP - SECOND FLOOR")
        self.assertIn("FIRST FLOOR (BENCH 2 - FIRST, TB-02), "
                      "SECOND FLOOR (BENCH 2 - SECOND, TB-02)", self.out.text())

    def test_same_plans_when_started_on_the_second_floor(self):
        p2 = self.second()
        self.doc.on_sheet("TB-02", self.p1, p2)
        made = self.run_plans([Pipe(21, self.l2), Pipe(11, self.l1)], active=p2)
        self.assertEqual([v.source.Id.Value for v, _n in made], [101, 102])

    def test_each_row_is_marked_on_its_own_floor(self):
        self.doc.on_sheet("TB-02", self.p1, self.second())
        self.run_plans([Pipe(11, self.l1), Pipe(21, self.l2), Pipe(22, self.l2)],
                       [11, 21, 22])
        self.assertEqual(self.marks, [(101, "1"), (102, "2"), (102, "3")])

    def test_every_plan_colors_the_whole_system(self):
        self.doc.on_sheet("TB-02", self.p1, self.second())
        made = self.run_plans([Pipe(11, self.l1), Pipe(21, self.l2)])
        for view, _name in made:
            self.assertEqual(set(view.overrides), set([11, 21]))

    def test_another_bench_and_old_copies_are_never_picked(self):
        p2 = self.second()
        control = self.second(103, (0, 100, 70, 165), "BENCH 2C - SECOND")
        old = self.second(104, (-99, -99, 200, 200),
                          "Water Performance - 2026-12-30 - SECOND FLOOR")
        demo = self.second(105, (-99, -99, 200, 200), "SECOND DEMO PLAN")
        self.doc.on_sheet("X", self.p1, p2, control, old, demo)
        made = self.run_plans([Pipe(11, self.l1), Pipe(21, self.l2)])
        self.assertEqual([v.source.Id.Value for v, _n in made], [101, 102])

    def with_new_plans(self, crop_ok, *args, **kw):
        """run_plans with ViewPlan.Create working and the crop as told."""
        def create(_doc, _type_id, lid):
            return Plan(self.doc, self.doc.new_id(), "new",
                        self.doc.GetElement(lid), (-99, -99, 99, 99))
        self.p1.GetTypeId = lambda: Id(55)
        saved = duct_perf_run._crop_to_elements
        duct_perf_run._crop_to_elements = lambda *_a: crop_ok
        Plan.Create = staticmethod(create)
        try:
            return self.run_plans(*args, **kw)
        finally:
            duct_perf_run._crop_to_elements = saved
            del Plan.Create

    def test_a_mechanical_plan_is_not_a_plumbing_plan(self):
        self.doc.on_sheet("M102", self.second(template=MECHANICAL))
        made = self.with_new_plans(True, [Pipe(11, self.l1), Pipe(21, self.l2)],
                                   [21])
        self.assertEqual(made[1][0].GenLevel, self.l2)
        self.assertEqual(made[1][0].ViewTemplateId, PLUMBING.Id)
        self.assertEqual(self.marks, [("made", "1")])
        self.assertIn("SECOND FLOOR (new plan)", self.out.text())
        self.assertNotIn("could not be cropped", self.out.text())

    def test_a_new_plan_that_will_not_crop_is_named(self):
        self.with_new_plans(False, [Pipe(11, self.l1), Pipe(21, self.l2)],
                            fixtures=[self.l2])
        self.assertIn("could not be cropped", self.out.text())

    def test_a_floor_revit_will_not_draw_is_named(self):
        # ViewPlan.Create is missing on the fake, so it fails as Revit would.
        self.p1.GetTypeId = lambda: Id(55)
        made = self.run_plans([Pipe(11, self.l1), Pipe(21, self.l2)], [21],
                              fixtures=[self.l2])
        self.assertEqual([n for _v, n in made], ["FIRST FLOOR"])
        self.assertIn("Table rows not marked on a plan: 1.", self.out.text())

    def test_a_floor_with_fixtures_is_never_merged_down(self):
        # Its plan is not on a sheet: a new one is made, from either floor.
        self.second()
        made = self.with_new_plans(True, [Pipe(11, self.l1), Pipe(21, self.l2)],
                                   [21], fixtures=[self.l2])
        self.assertEqual([n for _v, n in made], ["FIRST FLOOR", "SECOND FLOOR"])

    def test_a_deck_level_is_merged_down_and_said(self):
        self.run_plans([Pipe(11, self.l1), Pipe(12, self.deck)])
        self.assertIn("1 pipe(s) on level FIRST FLOOR B.O.S are drawn with "
                      "FIRST FLOOR.", self.out.text())

    def test_an_old_copy_does_not_make_a_deck_level_a_floor(self):
        old = Plan(self.doc, 106, "Water Performance - 2026-12-30", self.deck,
                   (0, 0, 70, 65))
        self.doc.on_sheet("WP-1", self.p1, old)
        made = self.run_plans([Pipe(11, self.l1), Pipe(12, self.deck)])
        self.assertEqual([v.source.Id.Value for v, _n in made], [101])

    def test_two_levels_at_one_elevation_are_one_floor(self):
        twin = Level(4, "LEVEL 1 PLUMBING", 0.0)
        self.doc.add(twin)
        other = Plan(self.doc, 107, "OTHER FIRST", twin, (0, 0, 70, 65))
        self.doc.on_sheet("P101", self.p1, other)
        for pipes in ([Pipe(11, twin)], [Pipe(11, twin), Pipe(12, self.l1)]):
            made = self.run_plans(pipes, fixtures=[twin])
            self.assertEqual([v.source.Id.Value for v, _n in made], [101])

    def test_the_full_floor_beats_an_enlarged_plan(self):
        full = self.second()
        full.CropBoxActive = False
        enlarged = self.second(108, (0, 0, 10, 10), "ENLARGED RESTROOM")
        self.doc.on_sheet("P102", self.p1, enlarged, full)
        made = self.run_plans([Pipe(11, self.l1), Pipe(21, self.l2, 5, 5),
                               Pipe(22, self.l2, 60, 60)])
        self.assertEqual(made[1][0].source.Id.Value, 102)

    def test_a_domestic_plan_beats_a_sanitary_plan(self):
        sanitary = Named(902, "RJA Plumbing - 1/8 Sanitary")
        domestic = Named(903, "RJA Plumbing - 1/8 Domestic & Gas")
        self.doc.add(sanitary)
        self.doc.add(domestic)
        self.doc.on_sheet(
            "P102", self.p1, self.second(98, name="SAN", template=sanitary),
            self.second(109, name="DOM", template=domestic))
        made = self.run_plans([Pipe(11, self.l1), Pipe(21, self.l2)])
        self.assertEqual(made[1][0].source.Id.Value, 109)
        # Even when the open plan is itself a sanitary one.
        self.p1.ViewTemplateId = sanitary.Id
        made = self.run_plans([Pipe(11, self.l1), Pipe(21, self.l2)])
        self.assertEqual(made[1][0].source.Id.Value, 109)

    def test_a_row_outside_the_crop_is_named_not_marked(self):
        self.doc.on_sheet("P102", self.p1, self.second(crop=(0, 0, 30, 65)))
        self.run_plans([Pipe(11, self.l1), Pipe(21, self.l2, 5, 5),
                        Pipe(22, self.l2, 60, 60)], [21, 22])
        self.assertEqual(self.marks, [(102, "1")])
        self.assertIn("2 on element 22 (the pipe is outside the plan's crop)",
                      self.out.text())
        self.assertIn("1 of 2 pipe(s) on this floor are outside the crop",
                      self.out.text())

    def test_a_level_that_cannot_be_read_keeps_the_open_plan(self):
        broken = Level(7, "BROKEN", None)
        made = self.run_plans([Pipe(11, self.l1), Pipe(71, broken)], [71])
        self.assertEqual([v.source.Id.Value for v, _n in made], [101])
        self.assertEqual(self.marks, [(101, "1")])
        self.assertIn("The floors could not be read", self.out.text())

    def test_circles_on_side_by_side_mains_do_not_overlap(self):
        # Mains 6 in. apart (TB-02): circles 2, 3 and 5 covered each other.
        self.run_plans([Pipe(11, self.l1, 30, 31.5), Pipe(12, self.l1, 30, 31.0),
                        Pipe(13, self.l1, 30, 30.5)], [11, 12, 13])
        self.assertEqual(len(self.marks), 3)
        for i, a in enumerate(self.spots):
            for b in self.spots[i + 1:]:
                apart = ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5
                self.assertGreaterEqual(apart, 1.19)
        # The fake refuses detail lines, so a moved circle is named.
        self.assertIn("without a leader line", self.out.text())

    def test_circles_keep_their_paper_spacing_at_any_plan_scale(self):
        saved, Plan.Scale = Plan.Scale, 96
        try:
            self.run_plans([Pipe(11, self.l1, 30, 31.5),
                            Pipe(12, self.l1, 30, 31.0)], [11, 12])
        finally:
            Plan.Scale = saved
        a, b = self.spots
        apart = ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5
        self.assertGreaterEqual(apart, 2.39)     # 0.3 in. at 1/8 in. scale

    def test_a_text_mark_says_why(self):
        self.as_text = set(["1"])
        self.run_plans([Pipe(11, self.l1)], [11])
        self.assertIn("Row(s) 1 are marked with plain text", self.out.text())
        self.assertIn("its Label is read only", self.out.text())

    def test_open_plan_on_a_floor_the_piping_does_not_reach(self):
        l3 = Level(6, "THIRD FLOOR", 28.0)
        self.doc.add(l3)
        p3 = Plan(self.doc, 110, "THIRD", l3, (0, 0, 70, 65))
        self.doc.on_sheet("P102", self.p1, self.second(), p3)
        made = self.run_plans([Pipe(11, self.l1), Pipe(21, self.l2)], active=p3)
        self.assertEqual([v.source.Id.Value for v, _n in made], [101, 102])

    def test_a_failed_floor_is_named_and_the_other_kept(self):
        p2 = self.second()
        p2.refuses = True
        self.doc.on_sheet("TB-02", self.p1, p2)
        made = self.run_plans([Pipe(11, self.l1), Pipe(21, self.l2)], [11, 21])
        self.assertEqual([n for _v, n in made], ["FIRST FLOOR"])
        self.assertIn("No colored plan for SECOND FLOOR", self.out.text())
        self.assertIn("Table rows not marked on a plan: 2.", self.out.text())
        self.assertEqual(Tx.log[-2:], [("part", "rollback"),
                                       ("RJA Tools - Water Performance", "commit")])

    def test_plans_revit_did_not_keep_are_not_claimed(self):
        Tx.keeps = "RolledBack"
        self.assertEqual(self.run_plans([Pipe(11, self.l1)]), [])
        self.assertNotIn("Created view", self.out.text())
        self.assertIn("Revit did not keep the colored plans", self.out.text())

    def test_a_commit_that_breaks_does_not_break_the_run(self):
        for name, said in (
                ("RJA Tools - Water Performance", "Colored plans failed"),
                ("part", "No colored plan for")):
            Tx.breaks = (name,)
            self.assertEqual(self.run_plans([Pipe(11, self.l1)]), [])
            self.assertIn(said, self.out.text())
            self.assertNotIn("Created view", self.out.text())

    def test_a_kept_plan_is_named_after_the_commit(self):
        self.run_plans([Pipe(11, self.l1)])
        self.assertIn("Created view **Water Performance - STAMP**. Colored 1 "
                      "element(s), 0 failed.", self.out.text())

    def test_nothing_made_rolls_everything_back(self):
        self.p1.refuses = True
        self.assertEqual(self.run_plans([Pipe(11, self.l1)]), [])
        self.assertEqual(Tx.log[-1], ("RJA Tools - Water Performance", "rollback"))

    def test_a_mark_that_cannot_be_placed_is_named(self):
        self.refuse = set(["1"])
        self.run_plans([Pipe(11, self.l1)], [11])
        self.assertIn("1 mark(s) could not be placed", self.out.text())
        self.assertIn("1 on element 11 (refused)", self.out.text())

    def test_a_pipe_with_no_level_is_named_and_marked_on_the_first_plan(self):
        self.doc.on_sheet("TB-02", self.p1, self.second())
        self.run_plans([Pipe(11, self.l1), Pipe(21, self.l2), Pipe(31, None)],
                       [31])
        self.assertEqual(self.marks, [(101, "1")])
        self.assertIn("Reference Level NOT FOUND on 1 pipe(s), first ids 31",
                      self.out.text())


if __name__ == "__main__":
    unittest.main()
