# -*- coding: ascii -*-
"""Water heaters in parallel: pressure and pump head are taken through the
worst heater, whichever one the walk happened to find first.

Found on bench TB-07, 2026-12-31: the hot tree hangs from the first heater
found, that order changes from run to run, and a bad riser at the other
heater was never priced (bench TB-03: 53 of 53 outlets or 46 of 53).

Plain CPython.  Run:  python _test_water_parallel_heaters.py
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _test_water_perf_start                              # noqa: E402,F401
from _test_water_pressure import (                         # noqa: E402
    COLD, HOT, Seg, add_node, make_graph, pipe)
import water_graph                                         # noqa: E402
import water_perf_run                                      # noqa: E402
import water_pressure                                      # noqa: E402
import water_pump                                          # noqa: E402

A, B, TEE, LAV = 4, 5, 30, 3


def build(first=A, riser_b=0.5, grouped=True):
    """RPZ(1) -> main(2) -> feed(10) -> heater A(4) -> riser(20) -> tee(30)
                      \\-> feed(11) -> heater B(5) -> riser(21) -> tee(30)
       tee(30) -> hot main(31) -> lavatory(3), hot only.
    first: the heater the hot tree hangs from."""
    g = make_graph()
    origin = add_node(g, 1, water_graph.KIND_ORIGIN)
    origin.location_xyz = [0.0, 0.0, 0.0]
    g.origin_id = 1
    pipe(g, 2, 1, COLD, 50.0, 2.0)
    for feed, heater in ((10, A), (11, B)):
        pipe(g, feed, 2, COLD, 10.0, 1.0)
        add_node(g, heater, water_graph.KIND_HEATER, parent=feed, system=COLD)
        g.heater_ids.append(heater)
    pipe(g, 20, None, HOT, 10.0, 1.0)
    pipe(g, 21, None, HOT, 10.0, riser_b)
    add_node(g, TEE, water_graph.KIND_FITTING)
    g.nodes[TEE].connectors = [{"diameter_in": 1.0}] * 3
    pipe(g, 31, None, HOT, 40.0, 1.0)
    lav = add_node(g, LAV, water_graph.KIND_FIXTURE, hw=1.5, total=1.5,
                   fixture_name="L-1")
    lav.type_name = "Lavatory"
    lav.location_xyz = [0.0, 0.0, 0.0]
    second = B if first == A else A
    riser = {A: 20, B: 21}
    chain = [first, riser[first], TEE, riser[second], second]
    for parent, child in list(zip(chain, chain[1:])) + [(TEE, 31), (31, LAV)]:
        g.nodes[child].parent_by_system[HOT] = parent
        g.nodes[parent].children_by_system.setdefault(HOT, []).append(child)
    g.heater_groups = ({A: (A, B), B: (A, B)} if grouped
                       else {A: (A,), B: (B,)})
    flows = {2: 20.0, 10: 10.0, 11: 10.0, 20: 10.0, 21: 10.0, 31: 20.0}
    return g, {"segments": [Seg(k, v) for k, v in sorted(flows.items())]}


def insert(g, nid, before, after, system, family):
    """Put an accessory between two elements of one tree."""
    node = add_node(g, nid, water_graph.KIND_ACCESSORY)
    node.family_name = family
    g.nodes[before].children_by_system[system].remove(after)
    g.nodes[before].children_by_system[system].append(nid)
    node.parent_by_system[system] = before
    node.children_by_system[system] = [after]
    g.nodes[after].parent_by_system[system] = nid


def hot_outlet(g, segs, start_psi=60.0):
    result = water_pressure.analyze(g, segs, start_psi=start_psi)
    return result, [o for o in result["outlets"] if o.system == HOT][0]


class PathTests(unittest.TestCase):

    def test_a_path_through_either_heater_from_either_tree(self):
        for first in (A, B):
            g, _s = build(first)
            self.assertEqual(water_graph.hot_path(g, LAV, A),
                             [A, 20, TEE, 31, LAV])
            self.assertEqual(water_graph.hot_path(g, LAV, B),
                             [B, 21, TEE, 31, LAV])
            self.assertEqual(water_graph.supplying_heaters(g, LAV), [A, B])
            self.assertEqual(
                water_pressure.path_to_fixture(g, LAV, HOT, B),
                [1, 2, 11, B, 21, TEE, 31, LAV])

    def test_a_heater_that_does_not_feed_it_has_no_path(self):
        g, _s = build()
        add_node(g, 6, water_graph.KIND_HEATER, parent=2, system=COLD)
        self.assertIsNone(water_graph.hot_path(g, LAV, 6))
        self.assertEqual(water_graph.supplying_heaters(g, LAV), [A, B])

    def test_heaters_not_in_parallel_stay_separate(self):
        g, _s = build(grouped=False)
        self.assertEqual(water_graph.supplying_heaters(g, LAV), [A])

    def test_a_heater_is_its_own_start(self):
        # A return port on the heater: no supply piping to reach it.
        for first in (A, B):
            g, _s = build(first)
            for heater in (A, B):
                self.assertEqual(water_graph.hot_path(g, heater, heater),
                                 [heater])
                self.assertEqual(water_graph.supplying_heaters(g, heater),
                                 [heater])
            self.assertIsNone(water_graph.hot_path(g, A, B))

    def test_a_path_through_a_heater_is_refused_and_named(self):
        # B is reached only through A's own second port.
        g, segs = build()
        g.nodes[21].parent_by_system[HOT] = A
        self.assertIsNone(water_graph.hot_path(g, LAV, B))
        self.assertEqual(water_graph.untraced_heaters(g, LAV), [B])
        result, outlet = hot_outlet(g, segs)
        self.assertEqual(outlet.heaters, (A,))
        self.assertTrue(any("Water heater(s) 5 in parallel" in w
                            for w in result["warnings"]))

    def test_the_groups_are_worked_out_when_missing(self):
        g, _s = build()
        g.heater_groups = {}
        saved = water_graph.heater_groups
        water_graph.heater_groups = lambda _g: {A: (A, B), B: (A, B)}
        try:
            self.assertEqual(water_graph.supplying_heaters(g, LAV), [A, B])
        finally:
            water_graph.heater_groups = saved

    def test_no_hot_water_no_heaters(self):
        g, _s = build()
        self.assertEqual(water_graph.supplying_heaters(g, None), [])
        self.assertIsNone(water_graph.hot_path(g, 2))


class PressureTests(unittest.TestCase):

    def test_the_worst_heater_governs_whichever_was_found_first(self):
        seen = []
        for first in (A, B):
            result, outlet = hot_outlet(*build(first))
            self.assertEqual(outlet.heater_id, B)
            seen.append((outlet.residual_psi, outlet.passes,
                         result["heater_notes"]))
        self.assertEqual(seen[0], seen[1])
        self.assertIs(seen[0][1], True)
        self.assertIn("4, 5 are in parallel", seen[0][2][0])
        self.assertTrue(seen[0][2][0].endswith("least pressure: 5."))

    def test_the_friction_by_hand(self):
        _r, outlet = hot_outlet(*build())

        def loss(feet, gpm, inside):
            return feet / 100.0 * water_pressure.friction_psi_per_100ft(
                gpm, inside)
        # 2 in main, 1 in feed, the 1/2 in riser, 1 in hot main.
        self.assertAlmostEqual(
            outlet.pipe_psi, loss(50, 20, 1.985) + loss(10, 10, 1.025) +
            loss(10, 10, 0.545) + loss(40, 20, 1.025), places=9)

    def test_equal_heaters_always_name_the_lowest_id(self):
        for first in (A, B):
            _r, outlet = hot_outlet(*build(first, riser_b=1.0))
            self.assertEqual(outlet.heater_id, A)

    def no_flow(self, first, pipe_id, **kw):
        g, segs = build(first, **kw)
        segs["segments"] = [x for x in segs["segments"]
                            if x.element_id != pipe_id]
        return g, segs

    def test_an_unpriced_heater_is_not_hidden_by_a_good_one(self):
        for first in (A, B):
            _r, outlet = hot_outlet(*self.no_flow(first, 21, riser_b=1.0))
            self.assertEqual((outlet.heater_id, outlet.passes), (B, None))

    def test_a_failure_is_not_hidden_by_an_unpriced_heater(self):
        for first in (A, B):
            g, segs = self.no_flow(first, 20)
            _r, outlet = hot_outlet(g, segs, start_psi=10.0)
            self.assertEqual((outlet.heater_id, outlet.passes), (B, False))

    def test_a_regulator_at_one_heater(self):
        valve = "Watts LF25AUB Pressure Reducing Valve"
        for first in (A, B):
            # A pass through B is not a pass while A cannot be judged ...
            g, segs = build(first)
            insert(g, 50, 10, A, COLD, valve)
            result, outlet = hot_outlet(g, segs)
            self.assertEqual((outlet.heater_id, outlet.passes), (A, None))
            # ... but B still feeds it unreduced, so its static counts ...
            self.assertEqual(result["max_static_psi"], 60.0)
            # ... and a failure through B still shows.
            _r, outlet = hot_outlet(g, segs, start_psi=10.0)
            self.assertEqual((outlet.heater_id, outlet.passes), (B, False))

    def test_a_drop_assumed_at_the_other_heater_is_still_named(self):
        for first in (A, B):
            g, segs = build(first)
            insert(g, 50, 10, A, COLD, "Y Strainer")
            _r, outlet = hot_outlet(g, segs)
            self.assertEqual(outlet.heater_id, B)
            self.assertTrue(any("50 'Y Strainer'" in n for n in outlet.notes))

    def test_the_report_and_the_sheet_name_the_heater(self):
        result, _outlet = hot_outlet(*build())
        line = result["heater_notes"][0]
        self.assertIn(line, water_perf_run._pressure_table(result, 60.0)[3])
        said = []

        class Output(object):
            print_md = staticmethod(said.append)

            @staticmethod
            def print_table(**_kw):
                pass
        water_perf_run._print_pressure(Output, result, 60.0)
        self.assertIn(line, said)

    def test_a_missing_drop_is_named_at_every_heater(self):
        _r, outlet = hot_outlet(*build())
        text = " ".join(outlet.notes)
        self.assertIn("Water heater 4:", text)
        self.assertIn("Water heater 5:", text)

    def test_the_heater_drop_counts_toward_the_worst(self):
        g, segs = build(riser_b=1.0)
        g.nodes[A].device_drop_psi = 5.0
        self.assertEqual(hot_outlet(g, segs)[1].heater_id, A)
        g.nodes[A].device_drop_psi, g.nodes[B].device_drop_psi = None, 5.0
        self.assertEqual(hot_outlet(g, segs)[1].heater_id, B)

    def test_one_heater_says_nothing_about_parallel(self):
        result, outlet = hot_outlet(*build(grouped=False))
        self.assertEqual(outlet.heater_id, A)
        self.assertEqual(result["heater_notes"], [])
        self.assertNotIn("through water heater",
                         water_perf_run._critical_line(outlet))

    def test_the_lowest_pressure_line_names_the_heater(self):
        _r, outlet = hot_outlet(*build())
        self.assertIn("(hot water through water heater 5)",
                      water_perf_run._critical_line(outlet))

    def test_an_outlet_with_no_path_is_named(self):
        g, segs = build()
        g.nodes[LAV].parent_by_system.pop(HOT)
        _r, outlet = hot_outlet(g, segs)
        self.assertIn("L-1 3: no hot water path to the start point, not "
                      "judged", outlet.notes)
        g.nodes[LAV].fixture_name = ""
        _r, outlet = hot_outlet(g, segs)
        self.assertIn("Lavatory 3: no hot water path to the start point, not "
                      "judged", outlet.notes)


def leg(number, start, gpm, root, pipe_id):
    return {"number": number, "method": "LOOP", "gpm": gpm, "root_id": root,
            "start_element_id": start, "start_pipe_id": pipe_id}


class PumpTests(unittest.TestCase):

    def network(self, first, riser_b=0.5):
        g, _s = build(first, riser_b)
        for nid in (40, 41):
            pipe(g, nid, None, HOT, 30.0, 0.5)
        return g

    def points(self, first, riser_b=0.5, legs=None, roots=None, change=None):
        g = self.network(first, riser_b)
        if change:
            change(g)
        legs = legs or [leg(1, LAV, 2.0, 40, 40)]
        recirc = {"legs": legs, "root_gpm": roots or {40: 2.0},
                  "pipe_gpm": {40: 2.0, 41: 2.0}}
        return water_pump.duty_points(g, recirc, 1.0, 0.0)

    def test_a_return_port_on_a_heater_adds_no_supply_piping(self):
        for first in (A, B):
            point = self.points(first, legs=[
                leg(1, LAV, 2.0, 40, 40), leg(2, B, 2.0, 40, 41)],
                roots={40: 4.0})[0]
            port = [c for c in point["circuits"] if c["number"] == 2][0]
            self.assertEqual((port["supply_ft"], port["supply_psi"]), (0, 0))
            self.assertEqual(point["index_leg"], 1)
            # Its flow is not added to a riser either.
            alone = self.points(first)[0]
            self.assertEqual(point["head_ft"], alone["head_ft"])

    def test_legs_on_one_riser_add_their_flow(self):
        point = self.points(A, legs=[leg(1, LAV, 2.0, 40, 40),
                                     leg(2, LAV, 2.0, 40, 41)],
                            roots={40: 4.0})[0]
        self.assertAlmostEqual(
            point["circuits"][0]["supply_psi"],
            0.10 * water_pressure.friction_psi_per_100ft(4.0, 0.545) +
            0.40 * water_pressure.friction_psi_per_100ft(4.0, 1.025),
            places=9)

    def test_an_unpriced_pipe_at_the_other_heater_is_still_named(self):
        def odd(g):
            g.nodes[20].diameter_inches = 9.9
        for first in (A, B):
            circuit = self.points(first, change=odd)[0]["circuits"][0]
            self.assertEqual(circuit["heater_id"], B)
            self.assertIn("pipe 20 size not tabulated, not priced",
                          circuit["notes"])

    def test_a_heater_that_cannot_be_followed_is_named(self):
        def through(g):
            g.nodes[21].parent_by_system[HOT] = A
        circuit = self.points(A, change=through)[0]["circuits"][0]
        self.assertIn("Pump head: the hot piping of parallel water heater 5 "
                      "could not be followed, not checked", circuit["notes"])

    def test_two_returns_keep_their_own_heater(self):
        def ends(g):
            for nid, heater in ((40, A), (41, B)):
                g.nodes[nid].connectors = [
                    {"system_type": COLD, "connected_element_id": heater}]
        points = self.points(A, legs=[leg(1, LAV, 2.0, 40, 40),
                                      leg(2, LAV, 2.0, 41, 41)],
                             roots={40: 2.0, 41: 2.0}, change=ends)
        self.assertEqual([p["heater_id"] for p in points], [A, B])
        self.assertEqual([p["supply_heater_id"] for p in points], [B, B])

    def test_the_sheet_says_which_heater_set_the_head(self):
        notes = water_perf_run._pump_tables(self.points(A), {})[0][3]
        self.assertIn("Water heaters are in parallel. The head is taken "
                      "through the worst one, 5.", notes)
        self.assertIsNone(water_pump.governing_line({"heater_id": 4}))

    def test_the_head_is_the_same_whichever_was_found_first(self):
        one, two = self.points(A)[0], self.points(B)[0]
        self.assertEqual(one["head_ft"], two["head_ft"])
        self.assertEqual((one["heater_id"], two["heater_id"]), (B, B))
        self.assertEqual(one["gpm"], 2.0)

    def test_the_supply_side_is_the_worst_riser(self):
        circuit = self.points(A)[0]["circuits"][0]

        def loss(feet, inside):
            return feet / 100.0 * water_pressure.friction_psi_per_100ft(
                2.0, inside)
        self.assertAlmostEqual(circuit["supply_psi"],
                               loss(10, 0.545) + loss(40, 1.025), places=9)

    def test_equal_heaters_name_the_lowest_id(self):
        for first in (A, B):
            self.assertEqual(self.points(first, 1.0)[0]["heater_id"], A)


if __name__ == "__main__":
    unittest.main()
