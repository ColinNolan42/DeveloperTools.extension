# -*- coding: ascii -*-
"""What Water Performance prints and puts on its sheet, run end to end on a
small system with Revit replaced (Colin, 2026-12-31, fixes found while writing
the walkthrough and in the release review).

Run:  python _test_water_perf_report.py
"""

import os
import sys
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import _test_water_perf_start as start      # noqa: E402  installs the fakes
import water_perf_run as wpr                # noqa: E402
import water_run as real_water_run          # noqa: E402
import _test_water_report as report         # noqa: E402  the test system


class Output(object):
    def __init__(self):
        self.lines = []

    def print_md(self, text):
        self.lines.append(text)

    def print_table(self, table_data, title="", columns=None):
        self.lines.append(title + "\n" + "\n".join(
            " | ".join(row) for row in table_data))

    def text(self):
        return "\n".join(self.lines)


class Forms(object):
    @staticmethod
    def alert(*_a, **_k):
        raise AssertionError("no popup expected")


BASE = {"velocity": True, "pressure_loss": True, "pump_duty": True,
        "wsfu_calcs": False, "start_psi": 55.0, "speed_tolerance": 0.10,
        "circuit_setter_psi": 1.0, "pump_safety_factor": 0.10,
        "recirc_heat_loss_btu_per_100ft": 5000.0, "recirc_delta_t_f": 20.0,
        "job": "", "job_number": "", "by": ""}


class ReportTests(unittest.TestCase):

    def setUp(self):
        self.saved = dict((n, getattr(wpr, n)) for n in (
            "ui_helpers", "water_run", "console_report", "_floors_or_open_plan",
            "_make_colored_views", "_make_sheets",
            "_read_levels", "_read_device_drops"))
        self.build = wpr.water_graph.build_water_network
        self.analyze = wpr.water_pressure.analyze
        self.out = Output()
        self.sheet = {}
        self.graph = report.TestFlushValveColumnPipeByPipe("build").build()
        for node in self.graph.nodes.values():
            node.device_drop_psi = None
            node.diameter_inches = 1.5
            node.type_name = "stub type"
            node.is_public = True
            node.level_elev_ft = 0.0
            if node.kind == "fitting":
                node.connectors = [{"diameter_in": 1.5}]
        for nid, name in ((5, "Water Closet, Flushometer Valve"),
                          (30, "Lavatory"), (31, "Lavatory"),
                          (32, "Lavatory"), (33, "Service Sink")):
            self.graph.nodes[nid].type_name = name
        self.graph.heater_ids = [9]

    def tearDown(self):
        for name, value in self.saved.items():
            setattr(wpr, name, value)
        wpr.water_graph.build_water_network = self.build
        wpr.water_pressure.analyze = self.analyze

    def run_tool(self, **changes):
        settings = dict(BASE, **changes)
        wpr.ui_helpers = types.SimpleNamespace(
            revit_is_dark=lambda: False,
            show_water_performance_dialog=lambda *_a: settings)
        wpr.water_run = types.SimpleNamespace(
            project_info=lambda *_a: {},
            pick_origin=lambda *_a, **_k: ("origin", None),
            _print_return_detection=real_water_run._print_return_detection)
        wpr.console_report = types.SimpleNamespace(start_theme=lambda *_a: None)
        wpr.water_graph.build_water_network = lambda *_a: self.graph
        wpr.water_graph._assign_demand(self.graph)
        wpr._read_levels = wpr._read_device_drops = lambda *_a: None
        wpr._floors_or_open_plan = lambda *_a: ([], {})

        def views(_doc, output, *_a):
            output.print_md("VIEWS MADE")
            return [("plan", "FIRST FLOOR")]
        wpr._make_colored_views = views

        def sheets(_doc, _out, _view, plans, _results, _stamp, _tol, extra,
                   _wsfu, _items, errors):
            self.sheet.update(tables=extra, errors=errors, plans=plans)
        wpr._make_sheets = sheets
        done = wpr.run(start._Doc(start._Plan()), None, self.out, Forms)
        self.assertTrue(done)
        return self.out.text()

    def order(self, text, *parts):
        places = [text.index(p) for p in parts]
        self.assertEqual(places, sorted(places), parts)

    def test_the_result_comes_first_with_the_pressure_beside_it(self):
        text = self.run_tool()
        self.order(text, "Start point:", "## Result", "GREEN", "**Pressure:**",
                   "Lowest pressure:", "## System errors",
                   "Pipes needing attention", "## Basis of design",
                   "VIEWS MADE")

    def test_the_start_point_says_what_it_reached(self):
        self.assertIn("Start point: **stub 1**. 5 fixture(s) and 1 water "
                      "heater(s) reached.", self.run_tool())

    def test_a_basis_of_design_is_printed_whatever_is_ticked(self):
        text = self.run_tool()
        self.assertIn("Velocity limits: 8 fps", text)
        self.assertNotIn("flush valve system", text.lower())
        self.out = Output()
        text = self.run_tool(velocity=False)
        self.assertIn("2024 International Plumbing Code", text)
        self.assertNotIn("Velocity limits: 8 fps", text)

    def test_system_errors_show_without_the_velocity_check(self):
        text = self.run_tool(velocity=False)
        self.assertIn("## System errors", text)
        self.assertIn("**Pressure:**", text)
        self.assertNotIn("GREEN", text)
        self.assertNotIn("Every judged pipe", text)
        self.assertTrue(self.sheet["errors"])

    def test_a_failed_pressure_check_is_an_error_on_the_sheet(self):
        def fail(*_a, **_k):
            raise ValueError("boom")
        wpr.water_pressure.analyze = fail
        for velocity in (True, False):
            self.out = Output()
            text = self.run_tool(velocity=velocity)
            self.assertIn("Pressure loss failed and is not reported: boom", text)
            self.assertEqual(self.sheet["errors"][0], (
                "ERROR", "Pressure loss failed and is not reported: boom"))

    def test_no_return_is_said_only_when_there_is_none(self):
        self.assertIn("No hot water return was found", self.run_tool())
        self.assertNotIn("No hot water return", wpr._no_pump_line({"legs": []}))

    def test_a_connection_start_says_where_the_pressure_applies(self):
        self.assertNotIn("Confirm it is the pressure", self.run_tool())
        self.out = Output()
        self.graph.origin_is_new_pipe = True
        self.assertIn("55.0 psi is applied at element 1", self.run_tool())
        self.out = Output()
        self.assertNotIn("Confirm it is the pressure",
                         self.run_tool(pressure_loss=False))

    def test_a_fixture_with_no_minimum_says_why(self):
        self.graph.nodes[30].type_name = "Washer Box"
        text = self.run_tool()
        note = ("Washer Box 30: Table 604.3 gives no minimum for this fixture, "
                "so its pressure is not checked")
        self.assertIn(note, text)
        self.assertIn(note, " ".join(self.sheet["tables"][0][3]))

    def test_the_pump_result_says_it_is_a_duty_point(self):
        point = {"gpm": 2.1, "head_ft": 6.8, "root_id": 9, "circuits": []}
        saved = (wpr.water_pump.table_rows, wpr.water_pump.head_rows)
        wpr.water_pump.table_rows = lambda _p: [["9", "2.1", "6.8", "1"]]
        wpr.water_pump.head_rows = lambda _p: ([], [])
        try:
            wpr._print_pumps(self.out, [point], {})
            notes = wpr._pump_tables([point], {})[0][3]
        finally:
            wpr.water_pump.table_rows, wpr.water_pump.head_rows = saved
        note = "Duty point, not a pump selection. Choose the pump from its curve."
        self.assertIn(note, self.out.text())
        self.assertIn(note, notes)
        # The calc is approved (Colin, 2026-12-31).
        self.assertNotIn("preliminary",
                         (self.out.text() + " ".join(notes)).lower())


if __name__ == "__main__":
    unittest.main()
