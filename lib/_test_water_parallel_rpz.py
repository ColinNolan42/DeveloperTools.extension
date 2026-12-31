# -*- coding: ascii -*-
"""Two RPZs in parallel read the same whatever order Revit lists the
connectors in (bench 4C, 2026-12-30).

The two fronts of the walk (down the main, and back through the service) can
reach the same fitting on the other RPZ's outlet leg in the same number of
steps. Revit's connector order, which changes from read to read, then decides
where the loop joint falls: at the other RPZ, at the main, or in the middle of
its leg. Every case is walked here with the real build_water_network.

Plain CPython, with the fake model of _test_water_pipe_pick.

Run:  python _test_water_parallel_rpz.py
"""

import os
import random
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import _test_water_pipe_pick as fake_model   # noqa: E402

import water_graph           # noqa: E402
import water_sizing_engine   # noqa: E402

NEW, OPEN = fake_model.NEW, fake_model.OPEN
A, B = 1, 2                     # the two RPZs
SHUFFLES = 40
FULL = 10.0                     # two hose bibbs, 5 cold WSFU each


class ParallelRpz(unittest.TestCase):

    def setUp(self):
        self.model = fake_model.PipePick("bench5")
        self.model.setUp()

    def tearDown(self):
        self.model.tearDown()

    def layout(self, leg_a, leg_b, service_b, reducers=True, second=True):
        """Service stub -> tee -> RPZ A and RPZ B -> main tee -> two hose
        bibbs. leg_a, leg_b, service_b count the pipes of each RPZ's outlet
        leg and of RPZ B's inlet run, with an elbow between two pipes.

        Returns the ids of the outlet leg pipes, the service pipes and the
        main pipes."""
        parts = {A: (NEW, "RPZ 1-INCH"),
                 B: (NEW, "RPZ 1-INCH" if second else "BALL VALVE"),
                 3: (NEW, "tee"), 4: (NEW, "tee"), 5: (NEW, "pipe"),
                 6: (NEW, "pipe"), 7: (NEW, "tee"), 8: (NEW, "pipe"),
                 9: (NEW, "pipe"), 10: (NEW, "HOSE BIBB"),
                 11: (NEW, "HOSE BIBB"), 12: (NEW, "pipe")}
        # 3 service tee, 4 main tee, 5 stub, 12 inlet of A, 6 to 9 the main
        joints = [(5, OPEN), (5, 3), (3, 12), (12, A), (4, 6), (6, 7),
                  (7, 8), (8, 10), (7, 9), (9, 11)]
        ids = [100]

        def run(start, end, pipes, reducer):
            made, last = [], start
            for n in range(pipes):
                if n or reducer:
                    ids[0] += 1
                    parts[ids[0]] = (NEW, "elbow" if n else "reducer")
                    joints.append((last, ids[0]))
                    last = ids[0]
                ids[0] += 1
                parts[ids[0]] = (NEW, "pipe")
                joints.append((last, ids[0]))
                made.append(ids[0])
                last = ids[0]
            joints.append((last, end))
            return made

        legs = run(A, 4, leg_a, reducers) + run(B, 4, leg_b, reducers)
        service = [5, 12] + run(3, B, service_b, False)
        self.model.m.clear()
        self.model.build(parts, joints)
        for eid, (_phase, kind) in parts.items():
            if eid in (A, B):
                self.model.m[eid].Category = fake_model._Named(
                    "Pipe Accessories")
        return legs, service, [6, 8, 9]

    def walk(self, pick, seed):
        """Shuffle every element's connectors, then walk from the pick."""
        rng = random.Random(seed)
        for eid in sorted(self.model.m):
            rng.shuffle(self.model.m[eid].conns)
        return water_graph.build_water_network(self.model.m[pick], None)

    def layouts(self):
        for leg_a in (1, 2, 3):
            for leg_b in (1, 2, 3):
                for service_b in (1, 2, 3, 4):
                    for reducers in (True, False):
                        yield leg_a, leg_b, service_b, reducers

    def test_both_outlet_legs_carry_the_full_load(self):
        bad = []
        for shape in self.layouts():
            legs, _service, main = self.layout(*shape)
            for pick in (A, B):
                for seed in range(SHUFFLES):
                    g = self.walk(pick, seed)
                    got = dict((i, g.nodes[i].demand_wsfu)
                               for i in legs + main[:1])
                    if any(abs(v - FULL) > 1e-6 for v in got.values()):
                        bad.append((shape, pick, seed, got))
        self.assertEqual(bad[:3], [], "{} runs lost a leg".format(len(bad)))

    def test_service_piping_is_never_sized(self):
        bad = []
        for shape in self.layouts():
            _legs, service, _main = self.layout(*shape)
            for pick in (A, B):
                for seed in range(SHUFFLES):
                    g = self.walk(pick, seed)
                    left = [i for i in service if i not in g.upstream_ids]
                    if left:
                        bad.append((shape, pick, seed, left))
        self.assertEqual(bad[:3], [], "{} runs sized service piping".format(
            len(bad)))

    def test_the_result_does_not_depend_on_the_order(self):
        # Bench 4C: reducers at both outlets, a two pipe leg on A, one on B.
        self.layout(2, 1, 2)
        for pick, other in ((A, B), (B, A)):
            seen = set()
            for seed in range(200):
                g = self.walk(pick, seed)
                sized = water_sizing_engine.size_network(g)["segments"]
                seen.add((tuple(g.parallel_backflow), tuple(sorted(
                    (s.element_id, s.nominal_size) for s in sized))))
            self.assertEqual(len(seen), 1)
            self.assertEqual(list(seen)[0][0], (other,))

    def test_both_outlet_legs_take_the_same_flush_valve_answer(self):
        # Colin, 2026-12-31: the column goes pipe by pipe. The dead end leg
        # has no fixture below it, so it takes the picked RPZ's outlet's.
        for shape in ((1, 1, 1, True), (2, 1, 2, True), (3, 2, 4, False)):
            legs, _service, main = self.layout(*shape)
            for pick in (A, B):
                for seed in range(SHUFFLES):
                    g = self.walk(pick, seed)
                    for flush in (True, False):
                        g.nodes[10].is_flush_valve = flush
                        water_graph._assign_demand(g)
                        got = [g.nodes[i].serves_flush_valve
                               for i in legs + main[:1]]
                        self.assertEqual(got, [flush] * len(got))
                        self.assertFalse(g.nodes[9].serves_flush_valve)

    def test_a_valve_in_place_of_the_second_rpz_is_left_alone(self):
        self.layout(2, 1, 2, second=False)
        for seed in range(SHUFFLES):
            self.assertEqual(self.walk(A, seed).parallel_backflow, [])


if __name__ == "__main__":
    unittest.main()
