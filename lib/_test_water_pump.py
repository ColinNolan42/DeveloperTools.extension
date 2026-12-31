# -*- coding: ascii -*-
"""Tests for water_pump: recirculation pump flow and head on the loop and
branch network from _test_water_recirc.

Plain CPython. Proves the circuit walk and the arithmetic, not the traversal
against a real model.

Run:  python _test_water_pump.py
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from _test_water_graph import add_node, HOT  # noqa: E402
from _test_water_recirc import (          # noqa: E402
    build_loop_and_branch, build_split_return, hot_pipe, RETURN_TYPE)

import water_graph      # noqa: E402
import water_recirc     # noqa: E402
import water_performance  # noqa: E402
import water_pressure   # noqa: E402
import water_pump       # noqa: E402
import water_system_errors  # noqa: E402


def network(size_in=0.75):
    g = build_loop_and_branch()
    for node in g.nodes.values():
        if node.kind == water_graph.KIND_PIPE:
            node.diameter_inches = size_in
    water_graph.apply_return_system_types(g, [RETURN_TYPE])
    return g, water_recirc.analyze(g)


class TestDutyPoint(unittest.TestCase):

    def test_flow_is_the_heater_total(self):
        g, recirc = network()
        points = water_pump.duty_points(g, recirc)
        self.assertEqual(len(points), 1)
        self.assertAlmostEqual(points[0]["gpm"], recirc["root_gpm"][1])

    def test_head_includes_setter_and_safety(self):
        g, recirc = network()
        p = water_pump.duty_points(g, recirc, circuit_setter_psi=1.0,
                                   safety_factor=0.10)[0]
        index = [c for c in p["circuits"] if c["number"] == p["index_leg"]][0]
        self.assertAlmostEqual(index["total_psi"],
                               index["supply_psi"] + index["return_psi"] +
                               index["fitting_psi"] + 1.0, places=9)
        self.assertAlmostEqual(p["head_ft"], index["total_psi"] * 2.31 * 1.1,
                               places=9)
        self.assertGreater(index["return_psi"], 0.0)

    def test_index_is_the_worst_circuit(self):
        g, recirc = network()
        p = water_pump.duty_points(g, recirc)[0]
        worst = max(c["total_psi"] for c in p["circuits"])
        self.assertEqual(p["circuits"][0]["total_psi"], worst)
        self.assertEqual(p["circuits"][0]["number"], p["index_leg"])

    def test_return_friction_by_hand(self):
        # The LOOP leg's return: 60 + 90 + 10 ft of 3/4 in at its flows.
        g, recirc = network()
        p = water_pump.duty_points(g, recirc)[0]
        loop = [c for c in p["circuits"] if c["method"] == "LOOP"][0]
        expected = 0.0
        for pid in (20, 22, 24):
            rate = water_pressure.friction_psi_per_100ft(
                recirc["pipe_gpm"][pid], 0.785)
            expected += g.nodes[pid].length_feet * rate / 100.0
        self.assertAlmostEqual(loop["return_psi"], expected, places=9)

    def test_smaller_pipe_more_head(self):
        g1, r1 = network(0.75)
        g2, r2 = network(0.5)
        self.assertGreater(water_pump.duty_points(g2, r2)[0]["head_ft"],
                           water_pump.duty_points(g1, r1)[0]["head_ft"])

    def test_no_return_no_pump(self):
        self.assertEqual(water_pump.duty_points(None, None), [])

    def test_rows_shape(self):
        g, recirc = network()
        rows = water_pump.table_rows(water_pump.duty_points(g, recirc))
        self.assertEqual(len(rows[0]), len(water_pump.TABLE_COLUMNS))


class TestHeadChart(unittest.TestCase):

    def test_chart_rows_add_up_to_the_total(self):
        g, recirc = network()
        point = water_pump.duty_points(g, recirc)[0]
        rows, equations = water_pump.head_rows(point)
        self.assertEqual(rows[0][0], "Supply pipe friction")
        self.assertEqual(rows[-1][0], "PUMP HEAD")
        self.assertEqual(rows[-2][0], "TOTAL")
        parts = sum(float(r[3].split()[0]) for r in rows[:-2])
        self.assertAlmostEqual(parts, float(rows[-2][3].split()[0]), delta=0.02)
        self.assertEqual(rows[-1][3], "{:.1f} ft".format(point["head_ft"]))
        self.assertEqual(len(equations), 8)
        self.assertTrue(equations[0].startswith("1. V"))
        self.assertIn("{:.1f} ft".format(point["head_ft"]), equations[-1])
        self.assertEqual(len(rows[0]), len(water_pump.HEAD_COLUMNS))

    def test_flow_line_uses_the_sigma(self):
        g, recirc = network()
        point = water_pump.duty_points(g, recirc)[0]
        line = water_pump.flow_line(point)
        self.assertIn(water_pump.SIGMA, line)
        self.assertIn("{:.1f} gpm".format(point["gpm"]), line)

    def test_point_names_the_heater(self):
        g, recirc = network()
        point = water_pump.duty_points(g, recirc)[0]
        self.assertIn("heater_id", point)

    def test_heater_found_through_a_long_cold_run(self):
        g, _recirc = network()
        # A chain of cold fittings between the return end and the heater.
        import _test_water_graph as t
        for nid in (901, 902, 903):
            t.add_node(g, nid, water_graph.KIND_FITTING)
        g.nodes[901].connectors = [
            {"system_type": t.COLD, "connected_element_id": 902}]
        g.nodes[902].connectors = [
            {"system_type": t.COLD, "connected_element_id": 901},
            {"system_type": t.COLD, "connected_element_id": 903}]
        g.nodes[903].connectors = [
            {"system_type": t.COLD, "connected_element_id": 902},
            {"system_type": t.COLD, "connected_element_id": 1}]
        self.assertEqual(water_pump._heater_for(g, 901), 1)

    def test_nearest_rate_skips_non_pipes(self):
        rates = {5: 1.5, 9: 3.0}
        path = [4, 6, 7, 5, 8, 9]
        self.assertEqual(water_pump._nearest_rate(path, rates, 4), 1.5)
        self.assertEqual(water_pump._nearest_rate(path, rates, 0), 1.5)
        self.assertEqual(water_pump._nearest_rate([1, 2], {}, 0), 0.0)


class LeftOutTests(unittest.TestCase):
    """What the head counts as 0 psi is named, on the pump alone."""

    def run_with(self, change=None, setter_psi=1.0):
        g, recirc = network()
        g.nodes[1].device_drop_psi = 2.0
        for node in g.nodes.values():
            if node.kind != water_graph.KIND_PIPE:
                node.connectors = [{"diameter_in": 0.75}]
        if change:
            change(g)
        points = water_pump.duty_points(g, recirc, setter_psi, 0.0)
        sizing = {"segments": [], "unsized": [], "warnings": []}
        errors = water_system_errors.collect(
            g, sizing, None, {"findings": []}, pumps=points)
        return points[0], [t for _s, t in errors]

    def test_nothing_left_out_says_nothing(self):
        point, errors = self.run_with()
        self.assertEqual(errors, [])
        self.assertEqual(point["circuits"][0]["left_out"], [])

    def test_a_heater_with_no_drop_is_named(self):
        def change(g):
            g.nodes[1].device_drop_psi = None
        _point, errors = self.run_with(change)
        self.assertEqual(errors, [
            "Water heater 1: no Device_Pressure_Drop_PSI entered, counted as "
            "0 psi."])

    def test_an_unknown_device_is_named(self):
        def change(g):
            g.nodes[21].kind = water_graph.KIND_ACCESSORY
            g.nodes[21].family_name = "Y Strainer"
        _point, errors = self.run_with(change)
        self.assertEqual(errors, [
            "21 'Y Strainer': not priced, no Device_Pressure_Drop_PSI and not "
            "a known valve."])

    def test_sizes_with_no_table_value_are_named(self):
        def change(g):
            g.nodes[20].diameter_inches = 9.0
        point, errors = self.run_with(change)
        self.assertIn(20, point["circuits"][0]["unpriced"])
        self.assertTrue([t for t in errors if t.startswith(
            "The pump head counts") and "20" in t], errors)

    def test_a_circuit_setter_is_charged_once(self):
        plain, _errors = self.run_with()

        def setter(drop):
            def change(g):
                g.nodes[21].kind = water_graph.KIND_ACCESSORY
                g.nodes[21].family_name = "RJA - Circuit Setter - 0.5-2 Inch"
                g.nodes[21].device_drop_psi = drop
            return change
        for drop in (None, 3.0):
            point, errors = self.run_with(setter(drop))
            circuit = water_pump.index_circuit(point)
            self.assertEqual((circuit["setter_psi"], circuit["device_psi"]),
                             (1.0, 2.0), drop)
            self.assertEqual(errors, [])

    def setters(self, drops):
        """Setters with these drops on the return tee (21, shared by both
        legs) and on the supply tee (11)."""
        def change(g):
            for nid, drop in zip((21, 11), drops):
                g.nodes[nid].kind = water_graph.KIND_ACCESSORY
                g.nodes[nid].family_name = "RJA - Circuit Setter"
                g.nodes[nid].device_drop_psi = drop
        return self.run_with(change)

    def test_a_second_circuit_setter_is_a_device(self):
        point, errors = self.setters((3.0, 4.0))
        circuit = water_pump.index_circuit(point)
        self.assertEqual((circuit["setter_psi"], circuit["device_psi"]),
                         (1.0, 6.0))         # heater 2.0, second setter 4.0
        self.assertEqual(errors, [])
        _point, errors = self.setters((3.0, None))
        self.assertEqual(len(errors), 1)
        self.assertIn("11 'RJA - Circuit Setter': not priced", errors[0])

    def equipment(self, drop, name="Air Separator", nid=21,
                  kind=water_graph.KIND_PUMP):
        def change(g):
            g.nodes[23].family_name = "HWCP"
            g.nodes[nid].kind = kind
            g.nodes[nid].family_name = name
            g.nodes[nid].device_drop_psi = drop
        return self.run_with(change)

    def test_equipment_that_looks_like_a_pump_is_counted_or_named(self):
        for kind in (water_graph.KIND_PUMP, water_graph.KIND_EQUIPMENT,
                     water_graph.KIND_UNKNOWN):
            for nid in (21, 11):
                point, errors = self.equipment(1.5, nid=nid, kind=kind)
                self.assertEqual(
                    water_pump.index_circuit(point)["device_psi"], 3.5)
                self.assertEqual(errors, [])
                _point, errors = self.equipment(None, nid=nid, kind=kind)
                self.assertEqual(len(errors), 1, (kind, nid))
                self.assertIn("{} 'Air Separator': not priced".format(nid),
                              errors[0])

    def test_the_right_one_is_taken_as_the_pump(self):
        # 21 comes before 23 on the return. (name and drop of 21, name of 23,
        # what is said, device psi with the heater's 2.0)
        for tank, drop, pump, said, psi in (
                ("Heat Pump Buffer Tank", None, "HWCP", "21 'Heat Pump", 2.0),
                ("Air Separator", 1.5, "ecocircXL", None, 3.5)):
            def change(g):
                g.nodes[21].kind = water_graph.KIND_PUMP
                g.nodes[21].family_name = tank
                g.nodes[21].device_drop_psi = drop
                g.nodes[23].family_name = pump
            point, errors = self.run_with(change)
            self.assertEqual(
                water_pump.index_circuit(point)["device_psi"], psi)
            if said is None:
                self.assertEqual(errors, [])
            else:
                self.assertEqual(len(errors), 1)
                self.assertIn(said, errors[0])

    def test_the_pump_itself_is_never_named(self):
        for name in ("HWCP", "Circulation Pump", "Grundfos UP15"):
            def change(g):
                g.nodes[23].family_name = name
            _point, errors = self.run_with(change)
            self.assertEqual(errors, [], name)

    def test_another_device_keeps_its_own_drop(self):
        def change(g):
            g.nodes[21].kind = water_graph.KIND_ACCESSORY
            g.nodes[21].family_name = "Y Strainer"
            g.nodes[21].device_drop_psi = 3.0
        point, errors = self.run_with(change)
        self.assertEqual(
            water_pump.index_circuit(point)["device_psi"], 5.0)
        self.assertEqual(errors, [])


class SplitReturnTests(unittest.TestCase):
    """The return splits to each heater after the pump: each heater is priced
    as its own circuit, its supply with its own run of the return."""

    def head(self, order=(1, 2), runs=(10.0, 100.0), supply=(30.0, 5.0),
             ends="port", union=None, change=None):
        """psi round the worst circuit. runs and supply: feet to heater 1 and
        heater 2. All pipes 3/4 in. Pipes 24 and 26 are the runs, 10 and 52
        the hot outlets. union: the pipe whose heater port has a union."""
        def lay(g):
            g.nodes[26].length_feet = runs[1]
            g.nodes[52].length_feet = supply[1]
            if union:
                heater = {24: 1, 26: 2}[union]
                g.loop_edges.remove((union, heater, HOT))
                add_node(g, 300, water_graph.KIND_FITTING, system=HOT)
                g.loop_edges += [(union, 300, HOT), (300, heater, HOT)]
            if change:
                change(g)
        g = build_split_return(ends, order, change=lay)
        g.nodes[24].length_feet = runs[0]
        g.nodes[10].length_feet = supply[0]
        for node in g.nodes.values():
            if node.kind == water_graph.KIND_PIPE:
                node.diameter_inches = 0.75
        self.recirc = water_recirc.analyze(g, min_gpm=2.0)
        self.point, = water_pump.duty_points(g, self.recirc, 1.0, 0.0)
        return self.point["head_psi"]

    def feet(self, feet, gpm):
        return feet / 100.0 * water_pressure.friction_psi_per_100ft(
            gpm, water_performance.inside_diameter_in(0.75))

    def test_the_head_does_not_depend_on_which_heater_was_found_first(self):
        for ends in ("port", "feed", "reducer", "stub"):
            for union in (None, 24, 26) if ends == "port" else (None,):
                for runs in ((10.0, 100.0), (100.0, 10.0)):
                    one, two = [self.head(o, runs, ends=ends, union=union)
                                for o in ((1, 2), (2, 1))]
                    self.assertAlmostEqual(one, two, 9, (ends, union, runs))

    def test_a_longer_run_to_the_other_heater_raises_the_head(self):
        # Same supply to both. 90 ft more at half of the 4 gpm total.
        for order in ((1, 2), (2, 1)):
            near = self.head(order, (10.0, 10.0), (30.0, 30.0))
            for runs, worst in (((10.0, 100.0), 2), ((100.0, 10.0), 1)):
                far = self.head(order, runs, (30.0, 30.0))
                self.assertAlmostEqual(far - near, self.feet(90.0, 2.0))
                self.assertEqual(self.point["supply_heater_id"], worst)

    def test_one_heaters_supply_is_not_added_to_the_others_return(self):
        # Heater 1: 130 ft of supply, 10 ft of return. Heater 2 the reverse.
        for order in ((1, 2), (2, 1)):
            both = self.head(order, (10.0, 130.0), (130.0, 10.0))
            short = self.head(order, (10.0, 10.0), (10.0, 10.0))
            self.assertAlmostEqual(
                both - short, max(self.feet(120.0, 4.0),
                                  self.feet(120.0, 2.0)))

    def test_a_device_on_the_port_is_counted_on_its_own_run(self):
        def drop(g):
            g.nodes[300].device_drop_psi = 5.0
        for order in ((1, 2), (2, 1)):
            self.head(order, union=26, change=drop)
            self.assertEqual(self.point["supply_heater_id"], 2)
            circuit = water_pump.index_circuit(self.point)
            self.assertEqual(circuit["device_psi"], 5.0)

    def test_the_paths_themselves(self):
        for order in ((1, 2), (2, 1)):
            g = build_split_return("port", order)
            r = water_recirc.analyze(g)
            loop = [l for l in r["legs"] if l["start_pipe_id"] == 20][0]
            for heater, run in ((1, 24), (2, 26)):
                self.assertEqual(
                    water_recirc.return_paths(g, r, loop, heater),
                    [[20, 21, 22, 23, 25, run, heater]])
            self.assertEqual(
                len(water_recirc.return_paths(g, r, loop, None)), 2)
            self.assertEqual(
                len(water_recirc.return_paths(g, r, loop, 9)), 2)

    def test_heaters_that_share_only_the_return(self):
        # Heater 2 has its own supply to its own fixture, and the long run.
        def own_supply(g):
            g.loop_edges.remove((52, 11, HOT))
            add_node(g, 53, water_graph.KIND_FIXTURE, parent=52, system=HOT,
                     cw=1.5, hw=1.5, total=2.0, fixture_name="L-9")
            hot_pipe(g, 54, 21, 12.0, RETURN_TYPE)
            g.loop_edges.append((54, 53, HOT))
        heads = []
        for order in ((1, 2), (2, 1)):
            heads.append(self.head(order, (10.0, 2000.0), change=own_supply))
            self.assertEqual(self.point["heater_id"], 2, order)
            self.assertIsNone(self.point["supply_heater_id"])
        self.assertAlmostEqual(heads[0], heads[1], 9)

    def test_a_run_with_an_elbow_is_followed_in_flow_order(self):
        def elbow(g):
            g.loop_edges.remove((26, 2, HOT))
            add_node(g, 27, water_graph.KIND_FITTING, system=HOT)
            hot_pipe(g, 28, 27, 5.0, RETURN_TYPE)
            g.loop_edges += [(26, 27, HOT), (28, 2, HOT)]
        for order in ((1, 2), (2, 1)):
            g = build_split_return("port", order, change=elbow)
            r = water_recirc.analyze(g)
            loop = [l for l in r["legs"] if l["start_pipe_id"] == 20][0]
            self.assertEqual(water_recirc.return_paths(g, r, loop, 2),
                             [[20, 21, 22, 23, 25, 26, 27, 28, 2]])

    def test_a_second_line_does_not_take_the_first_ones_runs(self):
        # Pipe 62 is a line of its own into heater 1, which does not split.
        def second_line(g):
            hot_pipe(g, 60, 14, 8.0)
            add_node(g, 61, water_graph.KIND_FIXTURE, parent=60, system=HOT,
                     cw=1.5, hw=1.5, total=2.0, fixture_name="L-3")
            hot_pipe(g, 62, 1, 20.0, RETURN_TYPE)
            g.loop_edges.append((62, 61, HOT))
        g = build_split_return("port", (1, 2), change=second_line)
        r = water_recirc.analyze(g)
        leg = [l for l in r["legs"] if l["start_pipe_id"] == 62][0]
        for heater in (1, 2):
            self.assertEqual(water_recirc.return_paths(g, r, leg, heater),
                             [[62, 1]])

    def test_one_run_is_followed_whichever_heater_supplies(self):
        g = build_loop_and_branch()
        water_graph.apply_return_system_types(g, [RETURN_TYPE])
        r = water_recirc.analyze(g)
        self.assertEqual(r["other_ends"], {})
        loop = [l for l in r["legs"] if l["start_pipe_id"] == 20][0]
        for heater in (1, 2, None):
            self.assertEqual(water_recirc.return_paths(g, r, loop, heater),
                             [[20, 21, 22, 23, 24, 1]])


if __name__ == "__main__":
    unittest.main()
