# -*- coding: ascii -*-
"""Water Performance checks for an open floor plan before its dialog and picks,
as Duct Performance does (Colin, 2026-12-30).

Plain CPython, Revit and the dialog replaced by fakes.

Run:  python _test_water_perf_start.py
"""

import os
import sys
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


class _Any(object):
    """Stands in for any Revit class the module imports by name."""
    def __init__(self, *args, **kwargs):
        pass


class _Plan(_Any):
    IsTemplate = False


class _Sheet(object):
    IsTemplate = False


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
sys.modules["Autodesk.Revit.DB"].ViewPlan = _Plan
sys.modules["pyrevit"].HOST_APP = types.SimpleNamespace(version="2027")

# Not under test, and they need WPF or real Revit enums to load.
for _name in ("ui_helpers", "hvac_graph"):
    sys.modules[_name] = _RevitModule(_name)

import water_perf_run   # noqa: E402


class _Doc(object):
    def __init__(self, view):
        self.ActiveView = view


class _Forms(object):
    def __init__(self, calls):
        self.calls = calls

    def alert(self, message, title=None, **_kw):
        self.calls.append(("alert", title, message))


class _Output(object):
    def print_md(self, text):
        pass

    def __getattr__(self, name):
        return lambda *a, **k: None


class PlanViewFirst(unittest.TestCase):

    def setUp(self):
        self.calls = calls = []
        wpr = water_perf_run
        self.saved = (wpr.ui_helpers, wpr.water_run, wpr.console_report)

        class Ui(object):
            @staticmethod
            def revit_is_dark():
                return False

            @staticmethod
            def show_water_performance_dialog(*_a):
                calls.append(("dialog",))
                return {"velocity": True}

        class Run(object):
            @staticmethod
            def project_info(*_a):
                return {}

            @staticmethod
            def pick_origin(*_a, **_k):
                calls.append(("pick",))
                return None, None

        class Report(object):
            @staticmethod
            def start_theme(*_a):
                pass

        wpr.ui_helpers, wpr.water_run, wpr.console_report = Ui, Run, Report

    def tearDown(self):
        wpr = water_perf_run
        wpr.ui_helpers, wpr.water_run, wpr.console_report = self.saved

    def run_on(self, view):
        return water_perf_run.run(_Doc(view), None, _Output(),
                                  _Forms(self.calls))

    def test_a_sheet_stops_before_the_dialog(self):
        self.assertFalse(self.run_on(_Sheet()))
        self.assertEqual([c[0] for c in self.calls], ["alert"])
        self.assertEqual(self.calls[0][1], "Water Performance")

    def test_a_plan_template_stops_before_the_dialog(self):
        view = _Plan()
        view.IsTemplate = True
        self.assertFalse(self.run_on(view))
        self.assertEqual([c[0] for c in self.calls], ["alert"])

    def test_a_floor_plan_goes_on_to_the_dialog_then_the_pick(self):
        self.run_on(_Plan())
        self.assertEqual([c[0] for c in self.calls], ["dialog", "pick"])


if __name__ == "__main__":
    unittest.main()
