# -*- coding: ascii -*-
"""Diagnose's water branch: the start check Size Water uses, and load left
out reported as an error (2026-12-28). 18a1127 removed a function Diagnose
still called, and no test ran this branch.

Plain CPython. The water branch is read out of the Diagnose source (the
pushbutton in the main copy, diagnose_run.py in the headless copy) and run on
the fake model of _test_water_pipe_pick.

Run:  python _test_diagnose_water.py
"""

import ast
import io
import os
import sys
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import _test_water_pipe_pick as pick   # noqa: E402

# water_run and water_report name more DB types than the shared stub has
sys.modules["Autodesk.Revit.DB"].__getattr__ = (
    lambda name: type(str(name), (object,), {}))
sys.modules.setdefault("ui_helpers", types.ModuleType("ui_helpers"))

import report_generator    # noqa: E402
import revit_helpers       # noqa: E402
import shared_params       # noqa: E402
import tie_in              # noqa: E402
import water_checks        # noqa: E402
import water_graph         # noqa: E402
import water_recirc        # noqa: E402
import water_report        # noqa: E402
import water_run           # noqa: E402

HEADLESS = os.path.join(HERE, "diagnose_run.py")
BUTTON = os.path.join(HERE, "..", "Developer Tools.tab", "Performance.panel",
                      "Diagnose.pushbutton", "script.py")
IS_HEADLESS = os.path.exists(HEADLESS)
WANTED = ("diagnose_water", "_print_errors_warnings", "_divider", "_stopped",
          "_ids")
MODULES = {"report_generator": report_generator, "tie_in": tie_in,
           "revit_helpers": revit_helpers, "shared_params": shared_params,
           "water_checks": water_checks, "water_graph": water_graph,
           "water_recirc": water_recirc, "water_report": water_report,
           "water_run": water_run}

with io.open(HEADLESS if IS_HEADLESS else BUTTON, encoding="utf-8") as f:
    TREE = ast.parse(f.read())


class _Output(object):
    def __init__(self):
        self.lines = []

    def print_md(self, text):
        self.lines.append(text)

    print_html = print_md


class _Forms(object):
    def __init__(self):
        self.alerts = []

    def alert(self, message, title=None):
        self.alerts.append(message)


class _Categories(object):
    OST_PipeFitting = 1


class DiagnoseWater(unittest.TestCase):

    def setUp(self):
        self.p = pick.PipePick("run_from")
        self.p.setUp()
        self.addCleanup(self.p.tearDown)

    def diagnose(self, eid):
        """(printed text, message that stopped it or None)."""
        out, forms = _Output(), _Forms()
        space = dict(MODULES)
        space.update({
            "eid_int": revit_helpers.eid_int, "doc": None, "output": out,
            "forms": forms, "BuiltInCategory": _Categories,
            "_category_id": lambda e: 1 if e.kind in (
                "tee", "elbow", "cap", "reducer") else 2,
            "_print_pre": lambda *a: out.lines.append(a[-1])})
        body = [n for n in TREE.body
                if isinstance(n, ast.FunctionDef) and n.name in WANTED]
        for node in ast.walk(ast.Module(body=body, type_ignores=[])):
            # the headless copy imports BuiltInCategory inside the function
            if isinstance(node, ast.FunctionDef):
                node.body = [n for n in node.body
                             if not isinstance(n, ast.ImportFrom)]
        exec(compile(ast.Module(body=body, type_ignores=[]), "diagnose",
                     "exec"), space)
        element = self.p.m[eid]
        if IS_HEADLESS:
            self.result = space["diagnose_water"](None, element, out)
            stop = self.result.get("stop")
        else:
            space["diagnose_water"](element)
            stop = forms.alerts[0] if forms.alerts else None
        return "\n".join(str(l) for l in out.lines), stop

    def test_every_name_it_uses_exists(self):
        for node in ast.walk(TREE):
            if (isinstance(node, ast.Attribute) and
                    isinstance(node.value, ast.Name) and
                    node.value.id in MODULES):
                self.assertTrue(
                    hasattr(MODULES[node.value.id], node.attr),
                    "{}.{} (line {})".format(node.value.id, node.attr,
                                             node.lineno))

    def test_tee_and_nearby_pipes_give_the_same_start(self):
        self.p.bench5()
        for eid in (2, 3, 10, 14, 22):
            text, stop = self.diagnose(eid)
            self.assertIsNone(stop, eid)
            self.assertIn("Origin (connection to existing): id=3", text, eid)
            self.assertIn("| Fixtures | 2 |", text, eid)
            self.assertNotIn("be left out", text, eid)

    def test_refused_start_says_why(self):
        self.p.new_main("RPZ 1-INCH")
        text, stop = self.diagnose(4)
        self.assertIn("choose RPZ", stop)
        self.assertNotIn("## Summary", text)

    def test_rpz_start_is_unchanged(self):
        self.p.new_main("RPZ 1-INCH")
        text, stop = self.diagnose(2)
        self.assertIsNone(stop)
        self.assertIn("Origin (RPZ): id=2", text)

    def test_load_left_out_is_an_error_and_the_dump_still_prints(self):
        o, n = pick.OLD, pick.NEW
        self.p.build(
            {1: (o, "pipe"), 2: (o, "tee"), 3: (o, "pipe"),
             10: (n, "pipe"), 11: (n, "tee"), 12: (n, "pipe"),
             13: (n, "fixture"), 14: (o, "pipe"), 15: (n, "pipe"),
             16: (n, "fixture")},
            [(None, 1), (1, 2), (2, 3), (3, None), (2, 10), (10, 11),
             (11, 12), (12, 13), (11, 14), (14, 15), (15, 16)])
        text, stop = self.diagnose(10)
        self.assertIsNone(stop)
        self.assertIn("(element ids 14)", " ".join(text.split()))
        self.assertIn("READY FOR SIZING: NO", text)
        self.assertNotIn("Nothing was sized", text)
        self.assertNotIn("No blocking errors", text)
        self.assertIn("DOMESTIC WATER DIAGNOSTIC", text)

    def test_doubtful_tee_is_a_warning_not_a_question(self):
        self.p.bench5()
        real = tie_in.check_water_start

        def doubtful(element, doc):
            return dict(real(element, doc), confirm="Is tee 3\n\nit?")
        tie_in.check_water_start = doubtful
        try:
            text, stop = self.diagnose(3)
        finally:
            tie_in.check_water_start = real
        self.assertIsNone(stop)
        self.assertIn("Is tee 3 it?", text)
        self.assertIn("Warnings", text)


if __name__ == "__main__":
    unittest.main()
