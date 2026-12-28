# -*- coding: ascii -*-
"""A pipe picked near the connection to existing is followed to the
connection (tie_in.find_connection, check_water_start; Colin, 2026-12-23).

Plain CPython with the revit_helpers model reads replaced by fakes. Laid out
like water test bench 5: existing main with tee T0, new main, reconnected
existing fixture branches.

Run:  python _test_water_pipe_pick.py
"""

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from _test_prv_zones import _install_revit_stubs   # noqa: E402,F401

import revit_helpers       # noqa: E402
import shared_params       # noqa: E402
import tie_in              # noqa: E402
import water_checks        # noqa: E402
import water_graph         # noqa: E402

NEW, OLD = 2, 1
COLD = shared_params.SYSTEM_DOMESTIC_COLD_WATER
OPEN = None


class _Id(object):
    def __init__(self, v):
        self.Value = v


class _Named(object):
    def __init__(self, name):
        self.Name = name


class _El(object):
    def __init__(self, eid, phase, kind):
        self.Id = _Id(eid)
        self.phase, self.kind, self.conns = phase, kind, []
        self.Category = _Named("Pipe Fittings")


class PipePick(unittest.TestCase):
    NAMES = ("is_pipe", "is_transition", "eid_int", "piping_connectors",
             "get_connectors", "get_element_by_id", "get_created_phase_id",
             "get_last_phase_id", "get_parameter_value",
             "get_element_family_name", "get_element_type_name",
             "get_type_parameter_value",
             "get_element_location", "get_pipe_length_feet",
             "get_pipe_diameter_inches",
             "has_instance_or_type_parameter", "_log_entry")

    def setUp(self):
        rh = revit_helpers
        self._saved = dict((n, getattr(rh, n)) for n in self.NAMES)
        m = self.m = {}
        rh.is_pipe = lambda e: e.kind == "pipe"
        rh.is_transition = lambda e: e.kind == "reducer"
        rh.eid_int = lambda i: i.Value
        rh.get_connectors = lambda e: e.conns
        rh.piping_connectors = lambda conns, nid=None: conns
        rh.get_element_by_id = lambda doc, i: m.get(i)
        rh.get_created_phase_id = lambda e: e.phase
        rh.get_last_phase_id = lambda doc: NEW
        rh.get_parameter_value = lambda e, n: (
            e.kind == "fixture" and n == shared_params.PARAM_IS_WATER_FIXTURE)
        rh.has_instance_or_type_parameter = lambda e, n: False
        rh.get_element_family_name = lambda e: e.kind
        rh.get_element_type_name = lambda e: e.kind
        rh._log_entry = lambda *a: None
        rh.get_type_parameter_value = lambda e, n: None
        rh.get_element_location = lambda e: None
        rh.get_pipe_length_feet = lambda e: 1.0
        rh.get_pipe_diameter_inches = lambda e: 1.0
        wg = water_graph
        self._saved_wg = dict((n, getattr(wg, n)) for n in self.WG_NAMES)
        wg._get_element = lambda doc, i: m.get(i)
        wg._is_pipe = lambda e: e.kind == "pipe"
        wg._get_family_name = lambda e: e.kind
        wg._get_type_name = lambda e: e.kind
        wg._read_pipe_system_type = lambda g, e, n: None

    def tearDown(self):
        for n, f in self._saved.items():
            setattr(revit_helpers, n, f)
        for n, f in self._saved_wg.items():
            setattr(water_graph, n, f)

    WG_NAMES = ("_get_element", "_is_pipe", "_get_family_name",
                "_get_type_name", "_read_pipe_system_type")

    def build(self, parts, joints, system=COLD):
        """parts {id: (phase, kind)}, joints [(a, b or OPEN)]."""
        for eid, (phase, kind) in parts.items():
            self.m[eid] = _El(eid, phase, kind)
        for a, b in joints:
            for x, y in ((a, b), (b, a)):
                if x is not OPEN:
                    conns = self.m[x].conns
                    conns.append({"connector_index": len(conns),
                                  "connector_id": len(conns),
                                  "is_connected": y is not OPEN,
                                  "connected_element_id": y,
                                  "system_type": system, "origin_xyz": None})

    def bench5(self):
        self.build(
            {1: (OLD, "cap"), 2: (OLD, "pipe"), 3: (OLD, "tee"),    # T0 is 3
             4: (OLD, "pipe"), 5: (OLD, "cap"),
             10: (NEW, "pipe"), 11: (OLD, "valve"), 12: (NEW, "pipe"),
             13: (NEW, "tee"), 14: (NEW, "pipe"), 15: (NEW, "fixture"),
             20: (OLD, "pipe"), 21: (OLD, "elbow"), 22: (OLD, "pipe"),
             23: (OLD, "fixture"),
             # an existing restroom on its own existing tee
             30: (OLD, "tee"), 31: (OLD, "pipe"), 32: (OLD, "fixture"),
             33: (OLD, "pipe")},
            [(1, 2), (2, 3), (3, 4), (4, 30), (30, 33), (33, 5), (30, 31),
             (31, 32), (3, 10), (10, 11), (11, 12), (12, 13), (13, 14),
             (14, 15), (13, 20), (20, 21), (21, 22), (22, 23)])

    def start(self, eid):
        r = tie_in.check_water_start(self.m[eid], None)
        return r["element"].Id.Value if r["ok"] else r["message"]

    def run_from(self, eid):
        """(start, fixtures the sizing walk reaches) for a pick, or the
        message that stopped it, as the buttons do."""
        r = tie_in.check_water_start(self.m[eid], None)
        if not r["ok"]:
            return r["message"]
        g = water_graph.build_water_network(r["element"], None, r["upstream"])
        stop = water_checks.left_out(g)
        return stop or (r["element"].Id.Value, sorted(g.fixture_ids))

    def test_every_pipe_on_the_bench_leads_to_the_tee(self):
        self.bench5()
        for eid in (2, 4, 33, 31, 10, 12, 14, 20, 22):
            self.assertEqual(self.start(eid), 3, eid)

    def test_a_pipe_pick_starts_exactly_as_the_tee_pick(self):
        self.bench5()
        tee = tie_in.check_water_start(self.m[3], None)["upstream"]
        pipe = tie_in.check_water_start(self.m[14], None)["upstream"]
        self.assertEqual(pipe.pop("picked_pipe_id"), 14)
        self.assertEqual(pipe, tee)
        self.assertTrue(tee["tee"])

    def test_every_pick_reaches_the_new_and_the_reconnected_fixtures(self):
        self.bench5()
        for eid in (2, 3, 4, 31, 10, 12, 14, 20, 22):
            self.assertEqual(self.run_from(eid), (3, [15, 23]), eid)
        self.assertIsNone(
            tie_in.check_water_start(self.m[3], None)["confirm"])

    def test_new_tee_revit_put_on_the_existing_main(self):
        self.bench5()
        self.m[3].phase = NEW
        for eid in (2, 14, 22):
            self.assertEqual(self.start(eid), 3, eid)

    def test_new_piping_joined_end_to_end(self):
        self.build({1: (OLD, "pipe"), 2: (NEW, "reducer"), 3: (NEW, "pipe"),
                    4: (NEW, "elbow"), 5: (NEW, "pipe"), 6: (OLD, "pipe"),
                    7: (OLD, "fixture")},
                   [(OPEN, 1), (1, 2), (2, 3), (3, 4), (4, 5), (5, 6), (6, 7)])
        for eid in (1, 3, 5, 6):
            self.assertEqual(self.start(eid), 3, eid)

    def test_new_tee_that_only_feeds_existing_fixtures_is_not_it(self):
        self.bench5()
        # 14 now ends at a tee with two reconnected existing fixtures
        self.m[14].conns[1]["connected_element_id"] = 40
        self.build({40: (NEW, "tee"), 41: (OLD, "pipe"), 42: (OLD, "fixture"),
                    43: (OLD, "pipe"), 44: (OLD, "fixture")},
                   [(40, 41), (41, 42), (40, 43), (43, 44)])
        self.m[40].conns.append(dict(self.m[40].conns[0], connector_index=2,
                                     connected_element_id=14))
        self.assertEqual(self.start(14), 3)
        self.assertEqual(self.start(41), 3)

    def test_new_reducer_revit_put_between_existing_piping(self):
        # Bench 5 tee 4229327: the restroom branch is all existing, but its
        # reducer came in as New Construction.
        self.bench5()
        self.m[31].conns[0]["connected_element_id"] = 34
        self.m[30].conns[2]["connected_element_id"] = 34
        self.build({34: (NEW, "reducer")}, [])
        self.m[34].conns = [dict(self.m[31].conns[0], connector_index=i,
                                 connected_element_id=n)
                            for i, n in enumerate((30, 31))]
        for eid in (2, 4, 33, 31, 14):
            self.assertEqual(self.start(eid), 3, eid)

    def test_return_tied_into_a_heater_feed_is_not_it(self):
        # Bench 6 tee 4266228: the one new thing on it is the hot return.
        self.bench5()
        self.m[31].conns[1]["connected_element_id"] = 50
        self.build({50: (OLD, "tee"), 51: (NEW, "pipe"), 52: (OLD, "pipe"),
                    53: (OLD, "cap")}, [(50, 52), (52, 53)])
        for other in (31, 51):
            self.m[50].conns.append(
                dict(self.m[50].conns[0], connector_index=other,
                     connected_element_id=other))
        self.build({}, [(51, OPEN)],
                   system=shared_params.SYSTEM_DOMESTIC_HOT_WATER)
        for eid in (2, 31, 52, 14):
            self.assertEqual(self.start(eid), 3, eid)

    def new_main(self, device):
        # Bench 6C: service stub, RPZ, Revit's new reducer, new main.
        self.build({1: (OLD, "pipe"), 2: (OLD, device), 3: (NEW, "reducer"),
                    4: (NEW, "pipe"), 5: (NEW, "elbow"), 6: (NEW, "pipe"),
                    7: (NEW, "fixture")},
                   [(OPEN, 1), (1, 2), (2, 3), (3, 4), (4, 5), (5, 6), (6, 7)])

    def test_new_main_on_a_modeled_rpz_asks_for_the_rpz(self):
        self.new_main("RPZ 1-INCH")
        for eid in (1, 4, 6):
            self.assertIn("choose RPZ", self.start(eid), eid)

    def test_new_main_on_an_existing_valve_through_a_reducer(self):
        self.new_main("valve")
        for eid in (1, 4, 6):
            self.assertEqual(self.start(eid), 4, eid)

    def test_existing_run_fed_by_the_new_main_is_walked_through(self):
        # Bench 6C: a new branch off an existing run off the new main.
        self.bench5()
        self.m[21].conns.append(dict(self.m[21].conns[0], connector_index=2,
                                     connected_element_id=60))
        self.build({60: (NEW, "pipe"), 61: (NEW, "fixture")},
                   [(21, 60), (60, 61)])
        self.m[21].conns.pop()
        self.assertEqual(self.start(60), 3)
        # The sizing walk does not follow that run: stop, never leave it out.
        for eid in (3, 10, 14, 60):
            self.assertIn("does not follow", self.run_from(eid), eid)

    def two_branches(self):
        self.build({1: (OLD, "pipe"), 2: (OLD, "tee"), 3: (OLD, "pipe"),
                    4: (OLD, "tee"), 5: (OLD, "pipe"), 6: (NEW, "pipe"),
                    7: (NEW, "fixture"), 8: (NEW, "pipe"),
                    9: (NEW, "fixture")},
                   [(OPEN, 1), (1, 2), (2, 3), (3, 4), (4, 5), (5, OPEN),
                    (2, 6), (6, 7), (4, 8), (8, 9)])

    def test_two_new_branches_on_one_main(self):
        self.two_branches()
        self.assertEqual((self.start(6), self.start(8)), (2, 4))
        self.assertIn("2, 4", self.start(3))         # between them: refused

    def test_unmodeled_main_starts_at_the_open_end(self):
        self.build({1: (NEW, "pipe"), 2: (NEW, "elbow"), 3: (NEW, "pipe"),
                    4: (NEW, "fixture")},
                   [(OPEN, 1), (1, 2), (2, 3), (3, 4)])
        self.assertEqual(self.start(1), 1)
        self.assertIn("No connection", self.start(3))

    # -- load left out (review of 18a1127, 2026-12-23) --------------------

    def test_existing_pipe_kept_inside_the_new_run_stops_it(self):
        self.build({1: (OLD, "pipe"), 2: (OLD, "tee"), 3: (OLD, "pipe"),
                    10: (NEW, "pipe"), 11: (NEW, "tee"), 12: (NEW, "pipe"),
                    13: (NEW, "fixture"), 14: (OLD, "pipe"),
                    15: (NEW, "pipe"), 16: (NEW, "fixture")},
                   [(OPEN, 1), (1, 2), (2, 3), (3, OPEN), (2, 10), (10, 11),
                    (11, 12), (12, 13), (11, 14), (14, 15), (15, 16)])
        for eid in (2, 3, 10, 12, 15):
            self.assertIn("14", self.run_from(eid), eid)

    def test_new_reducer_in_a_reconnected_branch_stops_it(self):
        self.build({1: (NEW, "pipe"), 11: (NEW, "tee"), 12: (NEW, "pipe"),
                    13: (NEW, "fixture"), 20: (OLD, "pipe"),
                    21: (NEW, "reducer"), 22: (OLD, "pipe"),
                    23: (OLD, "fixture")},
                   [(OPEN, 1), (1, 11), (11, 12), (12, 13), (11, 20),
                    (20, 21), (21, 22), (22, 23)])
        self.assertIn("20", self.run_from(1))

    def test_existing_nipple_past_the_rpz_does_not_hide_lost_load(self):
        self.build({1: (OLD, "pipe"), 2: (OLD, "RPZ 1-INCH"),
                    3: (OLD, "pipe"), 4: (NEW, "pipe"), 5: (NEW, "tee"),
                    6: (NEW, "pipe"), 7: (NEW, "fixture"), 8: (OLD, "pipe"),
                    9: (OLD, "tee"), 30: (OLD, "pipe"), 31: (OLD, "fixture"),
                    32: (NEW, "pipe"), 33: (NEW, "fixture")},
                   [(OPEN, 1), (1, 2), (2, 3), (3, 4), (4, 5), (5, 6), (6, 7),
                    (5, 8), (8, 9), (9, 30), (30, 31), (9, 32), (32, 33)])
        for eid in (1, 4, 6, 32):
            self.assertIn("Start at the RPZ", self.run_from(eid), eid)

    def test_a_picked_pipe_the_run_misses_stops_it(self):
        g = water_graph.WaterGraph()
        g.origin_is_new_pipe = True
        self.assertIsNone(water_checks.left_out(g))
        g.picked_pipe_id = 5
        self.assertIn("picked pipe 5", water_checks.left_out(g))
        g.nodes[5] = object()
        self.assertIsNone(water_checks.left_out(g))

    # -- a start that would run backward -----------------------------------

    def capped_branch(self, main):
        """A reconnected existing branch whose old feed is a capped stub."""
        self.build({10: (NEW, "pipe"), 11: (NEW, "tee"), 12: (NEW, "pipe"),
                    13: (NEW, "fixture"), 14: (NEW, "pipe"),
                    20: (OLD, "pipe"), 21: (OLD, "tee"), 22: (OLD, "pipe"),
                    23: (OLD, "fixture"), 24: (OLD, "pipe"), 25: (OLD, "cap")},
                   [(10, 11), (11, 12), (12, 13), (11, 14), (14, 20),
                    (20, 21), (21, 22), (22, 23), (21, 24), (24, 25)])
        if main:
            self.build({1: (OLD, "pipe"), 2: (OLD, "tee"), 3: (OLD, "pipe"),
                        4: (OLD, "fixture")},
                       [(OPEN, 1), (1, 2), (2, 3), (3, 4), (2, 10)])

    def test_capped_stub_on_a_reconnected_branch_is_refused(self):
        self.capped_branch(True)
        for eid in (10, 12, 14, 20, 22):
            self.assertIn("more than one place", self.run_from(eid), eid)
        self.assertEqual(self.run_from(2), (2, [13, 23]))
        self.assertIn("14", tie_in.check_water_start(
            self.m[2], None)["confirm"])

    def test_capped_stub_with_the_main_not_modeled_is_refused(self):
        self.capped_branch(False)
        self.build({}, [(10, OPEN)])
        for eid in (10, 12, 14, 22):
            self.assertIn("ids 10", self.run_from(eid), eid)

    def test_capped_stub_tee_joined_straight_to_the_new_pipe(self):
        # The old feed is capped right at the branch tee the new pipe joins.
        for main in ("tee", "open", "cap"):
            self.m.clear()
            self.build({10: (NEW, "pipe"), 11: (NEW, "tee"),
                        12: (NEW, "pipe"), 13: (NEW, "fixture"),
                        14: (NEW, "pipe"), 21: (OLD, "tee"),
                        22: (OLD, "pipe"), 23: (OLD, "fixture"),
                        25: (OLD, "cap"), 1: (OLD, "pipe"), 2: (OLD, "tee"),
                        3: (OLD, "pipe"), 5: (NEW, "cap")},
                       [(10, 11), (11, 12), (12, 13), (11, 14), (14, 21),
                        (21, 22), (22, 23), (21, 25)])
            if main == "tee":
                self.build({}, [(OPEN, 1), (1, 2), (2, 3), (3, OPEN),
                                (2, 10)])
                self.assertEqual(self.run_from(2), (2, [13, 23]))
            else:
                self.build({}, [(10, OPEN if main == "open" else 5)])
            if main == "cap":
                # It cannot be told from a capped future stub: ask.
                for eid in (10, 14, 22):
                    self.assertIn("capped end (element ids 10)",
                                  self.asks(eid), eid)
            else:
                for eid in (10, 14, 22):
                    self.assertIn("existing", str(self.run_from(eid)))
                    self.assertNotIsInstance(self.run_from(eid), tuple)
            self.assertTrue(self.asks(21))

    def asks(self, eid):
        r = tie_in.check_water_start(self.m[eid], None)
        self.assertTrue(r["ok"], r["message"])
        return r["confirm"]

    def test_extension_with_a_capped_future_stub_asks(self):
        self.build({1: (OLD, "pipe"), 2: (OLD, "tee"), 3: (OLD, "pipe"),
                    4: (OLD, "fixture"), 5: (OLD, "pipe"), 10: (NEW, "pipe"),
                    11: (NEW, "tee"), 12: (NEW, "pipe"), 13: (NEW, "fixture"),
                    14: (NEW, "pipe"), 15: (NEW, "cap")},
                   [(OPEN, 1), (1, 2), (2, 3), (3, 4), (2, 5), (5, 10),
                    (10, 11), (11, 12), (12, 13), (11, 14), (14, 15)])
        for eid in (1, 5, 10, 12, 14):
            self.assertIn("feed the new piping at pipe 10", self.asks(eid))
            self.assertEqual(self.run_from(eid), (10, [13]), eid)

    def test_capped_future_stub_with_no_existing_fixture_does_not_ask(self):
        self.build({1: (OLD, "pipe"), 2: (OLD, "tee"), 3: (OLD, "pipe"),
                    10: (NEW, "pipe"), 11: (NEW, "tee"), 12: (NEW, "pipe"),
                    13: (NEW, "fixture"), 14: (NEW, "pipe"), 15: (NEW, "cap")},
                   [(OPEN, 1), (1, 2), (2, 3), (3, OPEN), (2, 10), (10, 11),
                    (11, 12), (12, 13), (11, 14), (14, 15)])
        for eid in (1, 2, 10, 14):
            self.assertIsNone(self.asks(eid), eid)

    def test_hose_bibb_in_any_category_is_a_load(self):
        # A capped new main feeds a reconnected branch with a capped stub.
        for category in ("Pipe Accessories", "Pipe Fittings"):
            self.m.clear()
            self.build({9: (NEW, "cap"), 10: (NEW, "pipe"), 11: (NEW, "tee"),
                        12: (NEW, "pipe"), 13: (NEW, "fixture"),
                        14: (NEW, "pipe"), 20: (OLD, "pipe"),
                        21: (OLD, "tee"), 22: (OLD, "pipe"),
                        23: (OLD, "Hose Bibb"), 24: (OLD, "pipe"),
                        25: (OLD, "cap")},
                       [(9, 10), (10, 11), (11, 12), (12, 13), (11, 14),
                        (14, 20), (20, 21), (21, 22), (22, 23), (21, 24),
                        (24, 25)])
            self.m[23].Category = _Named(category)
            for eid in (10, 14, 20):
                self.assertIn("ids 10", self.asks(eid), (category, eid))

    def test_reconnected_hose_bibb_branch_is_not_a_supply(self):
        self.bench5()
        self.m[23].kind = "Hose Bibb"        # a one connector pipe fitting
        for eid in (2, 14, 22):
            self.assertEqual(self.run_from(eid), (3, [15, 23]), eid)

    def closed_main(self):
        self.build({1: (OLD, "meter"), 2: (OLD, "pipe"), 3: (OLD, "tee"),
                    4: (OLD, "pipe"), 5: (OLD, "fixture"), 10: (NEW, "pipe"),
                    13: (NEW, "fixture")},
                   [(1, 2), (2, 3), (3, 4), (4, 5), (3, 10), (10, 13)])

    def test_main_modeled_back_to_a_meter_asks_on_the_tee(self):
        for category in ("Pipe Accessories", "Mechanical Equipment",
                         "Plumbing Fixtures"):
            self.m.clear()
            self.closed_main()
            self.m[1].Category = _Named(category)
            self.assertIn("cannot tell", self.asks(3), category)
            self.assertEqual(self.run_from(3), (3, [13]))
            self.assertIn("pick the tee", self.start(10))

    def test_capped_new_submain_does_not_block_a_plain_service_stub(self):
        self.build({1: (OLD, "pipe"), 2: (NEW, "pipe"), 3: (NEW, "tee"),
                    4: (NEW, "pipe"), 5: (NEW, "cap"), 6: (NEW, "pipe"),
                    7: (NEW, "fixture")},
                   [(OPEN, 1), (1, 2), (2, 3), (3, 4), (4, 5), (3, 6), (6, 7)])
        for eid in (1, 2, 4, 6):
            self.assertEqual(self.run_from(eid), (2, [7]), eid)

    def test_tee_that_only_feeds_existing_branches_is_refused(self):
        self.bench5()
        self.m[14].conns[1]["connected_element_id"] = 40
        self.build({40: (NEW, "tee"), 41: (OLD, "pipe"), 42: (OLD, "fixture"),
                    43: (OLD, "pipe"), 44: (OLD, "fixture")},
                   [(40, 41), (41, 42), (40, 43), (43, 44)])
        self.m[40].conns.append(dict(self.m[40].conns[0], connector_index=2,
                                     connector_id=2, connected_element_id=14))
        self.assertIn("not on the existing main", self.run_from(40))
        self.assertIn("element ids 3)", self.run_from(40))
        self.assertEqual(self.run_from(3), (3, [23, 42, 44]))

    def valve_at_connection(self, fitting):
        self.build({1: (OLD, "pipe"), 2: (NEW, fitting), 3: (NEW, "pipe"),
                    4: (OLD, "valve"), 5: (NEW, "pipe"), 6: (NEW, "fixture")},
                   [(OPEN, 1), (1, 2), (2, 3), (3, 4), (4, 5), (5, 6)])

    def test_new_fitting_at_the_connection_starts_the_right_way(self):
        for fitting in ("valve", "elbow", "reducer"):
            self.m.clear()
            self.valve_at_connection(fitting)
            for eid in (1, 3, 5):
                self.assertEqual(self.run_from(eid), (3, [6]),
                                 (fitting, eid))

    def test_one_new_pipe_between_two_existing_mains_is_refused(self):
        self.build({1: (OLD, "pipe"), 2: (NEW, "pipe"), 3: (OLD, "pipe")},
                   [(OPEN, 1), (1, 2), (2, 3), (3, OPEN)])
        for eid in (1, 2, 3):
            self.assertNotIsInstance(self.run_from(eid), tuple)

    def test_tee_and_an_end_to_end_extension(self):
        self.build({1: (OLD, "pipe"), 2: (OLD, "tee"), 3: (OLD, "pipe"),
                    10: (NEW, "pipe"), 11: (NEW, "fixture"),
                    20: (NEW, "pipe"), 21: (NEW, "fixture")},
                   [(OPEN, 1), (1, 2), (2, 3), (2, 10), (10, 11), (3, 20),
                    (20, 21)])
        self.assertIn("2, 20", self.run_from(3))
        self.assertEqual(self.run_from(1), (2, [11]))     # the tee touched
        self.assertEqual(self.run_from(20), (20, [21]))

    def test_new_run_between_two_existing_mains_is_refused(self):
        self.build({1: (OLD, "pipe"), 2: (OLD, "tee"), 3: (OLD, "pipe"),
                    10: (NEW, "pipe"), 11: (NEW, "tee"), 12: (NEW, "pipe"),
                    13: (NEW, "fixture"), 14: (NEW, "pipe"),
                    60: (OLD, "tee"), 61: (OLD, "pipe"), 62: (OLD, "pipe"),
                    63: (OLD, "fixture")},
                   [(OPEN, 1), (1, 2), (2, 3), (3, OPEN), (2, 10), (10, 11),
                    (11, 12), (12, 13), (11, 14), (14, 60), (60, 61),
                    (61, OPEN), (60, 62), (62, 63)])
        for eid in (1, 10, 12, 14, 62):
            self.assertIn("2, 60", self.run_from(eid), eid)

    def test_looped_new_main(self):
        self.build({1: (OLD, "pipe"), 2: (OLD, "tee"), 3: (OLD, "pipe"),
                    10: (NEW, "pipe"), 11: (NEW, "tee"), 12: (NEW, "pipe"),
                    13: (NEW, "tee"), 14: (NEW, "pipe"), 15: (NEW, "pipe"),
                    16: (NEW, "fixture")},
                   [(OPEN, 1), (1, 2), (2, 3), (3, OPEN), (2, 10), (10, 11),
                    (11, 12), (12, 13), (13, 14), (14, 11), (13, 15),
                    (15, 16)])
        for eid in (1, 2, 10, 12, 14, 15):
            self.assertEqual(self.run_from(eid), (2, [16]), eid)

    # -- taps, and fittings at the tee ---------------------------------------

    def test_tap_on_the_existing_main(self):
        self.build({1: (OLD, "pipe"), 2: (NEW, "tap"), 3: (NEW, "pipe"),
                    4: (NEW, "fixture")},
                   [(OPEN, 1), (1, OPEN), (1, 2), (2, 3), (3, 4)])
        for eid in (1, 3):
            self.assertEqual(self.run_from(eid), (3, [4]), eid)

    def test_existing_branch_tapped_into_the_first_new_pipe(self):
        self.build({1: (NEW, "pipe"), 2: (OLD, "tap"), 3: (OLD, "pipe"),
                    4: (OLD, "fixture"), 5: (NEW, "elbow"), 6: (NEW, "pipe"),
                    7: (NEW, "fixture")},
                   [(OPEN, 1), (1, 5), (1, 2), (2, 3), (3, 4), (5, 6), (6, 7)])
        self.assertEqual(self.run_from(1), (1, [4, 7]))

    def test_new_elbow_straight_into_a_new_tee(self):
        self.build({1: (OLD, "pipe"), 2: (OLD, "tee"), 3: (OLD, "pipe"),
                    4: (NEW, "elbow"), 5: (NEW, "tee"), 6: (NEW, "pipe"),
                    7: (NEW, "fixture"), 8: (NEW, "pipe"),
                    9: (NEW, "fixture")},
                   [(OPEN, 1), (1, 2), (2, 3), (3, OPEN), (2, 4), (4, 5),
                    (5, 6), (6, 7), (5, 8), (8, 9)])
        for eid in (1, 2, 6, 8):
            self.assertEqual(self.run_from(eid), (2, [7, 9]), eid)

    def test_new_tee_straight_on_the_end_of_existing(self):
        self.build({1: (OLD, "pipe"), 2: (NEW, "tee"), 3: (NEW, "pipe"),
                    4: (NEW, "fixture"), 5: (NEW, "pipe"),
                    6: (NEW, "fixture")},
                   [(OPEN, 1), (1, 2), (2, 3), (3, 4), (2, 5), (5, 6)])
        for eid in (1, 3):
            self.assertIn("Draw a short new pipe", self.run_from(eid), eid)

    def test_all_existing_is_refused(self):
        self.build({1: (OLD, "pipe"), 2: (OLD, "fixture")},
                   [(OPEN, 1), (1, 2)])
        self.assertIn("No connection", self.start(1))

    def test_hot_pipe_is_refused(self):
        self.build({1: (NEW, "pipe")}, [(OPEN, 1), (1, OPEN)],
                   system=shared_params.SYSTEM_DOMESTIC_HOT_WATER)
        self.assertIn("not on Domestic Cold Water", self.start(1))

    def test_other_fittings_are_refused(self):
        self.bench5()
        self.assertIn("not a cold water pipe or tee", self.start(21))


if __name__ == "__main__":
    unittest.main()
