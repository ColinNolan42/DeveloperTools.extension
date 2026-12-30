# -*- coding: ascii -*-
"""Finding COMcheck pages on sheets and planning an update, without Revit.

Run:  python _test_comcheck_sheets.py
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import comcheck_sheets as cs    # noqa: E402

PDF = 'C:\\x\\COMcheck - Cafe (Mechanical).pdf'


def rows(count, per_sheet=8, path=PDF, first=5, name='COMCHECK'):
    return [{'path': path, 'page': p, 'sheet_name': name,
             'sheet': 'M%03d' % (first + (p - 1) // per_sheet),
             'slot': (p - 1) % per_sheet}
            for p in range(1, count + 1)]


def one_set(placed):
    found = cs.find_sets(placed)
    assert len(found) == 1
    return found[0]


class TestNames(unittest.TestCase):

    def test_round_trip(self):
        name = cs.report_name('00001 Cafe (Phase 2)', ['mechanical',
                                                       'envelope'])
        self.assertEqual(
            name, 'COMcheck - 00001 Cafe (Phase 2) (Envelope, Mechanical).pdf')
        for path in (name, 'C:\\a b\\' + name, name[:-4] + ' (2).pdf'):
            self.assertEqual(cs.read_report_name(path),
                             ('00001 Cafe (Phase 2)',
                              ['envelope', 'mechanical']))

    def test_other_pdfs_have_no_project(self):
        for path in (None, '', 'COMcheck-Web_report_2026.PDF',
                     'COMcheck - Cafe (Phase).pdf'):
            self.assertEqual(cs.read_report_name(path), (None, None))

    def test_match_project_needs_exactly_one(self):
        cafe = {'id': 1, 'name': 'Cafe'}
        self.assertEqual(cs.match_project([cafe, {'id': 2, 'name': 'Bar'}],
                                          PDF), cafe)
        self.assertIsNone(cs.match_project([cafe, dict(cafe, id=3)], PDF))
        long = {'id': 4, 'name': 'A/B ' + 'long name ' * 20}
        path = cs.report_name(long['name'], ['envelope', 'intlighting',
                                             'extlighting', 'mechanical'])
        self.assertEqual(cs.match_project([long], path), long)

    def test_next_number(self):
        self.assertEqual(cs.next_number('M009'), 'M010')
        self.assertEqual(cs.next_number('M0.4', 2), 'M0.6')
        self.assertIsNone(cs.next_number('M005A'))


class TestFindSets(unittest.TestCase):

    def test_mechanical_and_lighting_stay_apart(self):
        other = 'C:\\x\\COMcheck - Cafe (Interior Lighting).pdf'
        got = cs.find_sets(rows(10, first=9) + rows(3, path=other, first=2))
        self.assertEqual([s['sheets'] for s in got],
                         [['M002'], ['M009', 'M010']])
        self.assertEqual(cs.set_label(got[1]), 'M009 to M010, 10 pages, '
                         'COMcheck - Cafe (Mechanical).pdf')

    def test_other_images_are_left_alone(self):
        self.assertEqual(cs.find_sets(
            rows(1, path='C:\\stamp.png') + rows(1, path='')
            + rows(2, path='C:\\cutsheet.pdf', name='DETAILS')), [])

    def test_a_website_pdf_on_a_comcheck_sheet_counts(self):
        self.assertEqual(len(cs.find_sets(rows(2, path='C:\\report.pdf'))), 1)


class TestPlan(unittest.TestCase):

    def test_same_page_count_only_swaps(self):
        self.assertEqual(cs.plan_update(one_set(rows(3)), 3, 8),
                         {'swap': [1, 2, 3], 'remove': [], 'add': [],
                          'new_sheets': 0, 'emptied': []})

    def test_more_pages_fill_the_sheet_then_a_new_one(self):
        plan = cs.plan_update(one_set(rows(7)), 10, 8)
        self.assertEqual(plan['add'], [(8, 0, 7), (9, 1, 0), (10, 1, 1)])
        self.assertEqual(plan['new_sheets'], 1)

    def test_fewer_pages_name_the_emptied_sheet(self):
        plan = cs.plan_update(one_set(rows(10)), 8, 8)
        self.assertEqual((plan['remove'], plan['emptied']), ([9, 10],
                                                             ['M006']))
        self.assertEqual(plan['new_sheets'], 0)

    def test_a_page_taken_off_by_hand_goes_back_in_its_spot(self):
        plan = cs.plan_update(one_set([r for r in rows(5) if r['page'] != 2]),
                              5, 8)
        self.assertEqual(plan['add'], [(2, 0, 1)])

    def test_rearranged_pages_get_no_page_on_top(self):
        placed = rows(4)
        placed[3]['sheet'] = 'M006'
        plan = cs.plan_update(one_set(placed), 6, 8)
        self.assertEqual(plan['add'], [(5, 2, 0), (6, 2, 1)])
        self.assertEqual(plan['new_sheets'], 1)

    def test_slot_at(self):
        self.assertEqual([cs.slot_at(0.5, 0.5, 4, 2), cs.slot_at(3.9, 0, 4, 2),
                          cs.slot_at(1.2, 1.5, 4, 2)], [0, 3, 5])
        for across, down in ((-0.1, 0.5), (4, 0.5), (0.5, 2)):
            self.assertIsNone(cs.slot_at(across, down, 4, 2))

    def test_slots_under_ignores_a_small_spill(self):
        self.assertEqual(cs.slots_under(0.0, 0.0, 1.15, 1.02, 4, 2), set([0]))
        self.assertEqual(cs.slots_under(1.5, 0.0, 2.4, 0.9, 4, 2),
                         set([1, 2]))
        self.assertEqual(cs.slots_under(2.4, 1.4, 2.5, 1.5, 4, 2), set([6]))
        self.assertEqual(cs.slots_under(4.2, 0.0, 5.0, 0.9, 4, 2), set())

    def test_an_added_page_stays_off_another_report(self):
        found = one_set(rows(3))
        other = [{'sheet': 'M005', 'slots': set([4])}]
        self.assertEqual(cs.plan_update(found, 4, 8, other)['add'],
                         [(4, 0, 3)])
        plan = cs.plan_update(found, 5, 8, other)
        self.assertEqual(plan['add'], [(4, 1, 0), (5, 1, 1)])
        self.assertEqual(plan['new_sheets'], 1)

    def test_a_sheet_holding_another_report_is_not_emptied(self):
        other = [{'sheet': 'M006', 'slots': set([5])}]
        plan = cs.plan_update(one_set(rows(10)), 8, 8, other)
        self.assertEqual((plan['remove'], plan['emptied']), ([9, 10], []))

    def test_no_set_yet_is_a_plain_placement(self):
        self.assertEqual(
            cs.plan_update(cs.NO_SET, 9, 8),
            {'swap': [], 'remove': [], 'emptied': [], 'new_sheets': 2,
             'add': [(p, (p - 1) // 8, (p - 1) % 8) for p in range(1, 10)]})

    def test_others_on_the_same_sheets(self):
        own = rows(3)
        stamp = {'path': 'C:\\stamp.png', 'page': 1, 'sheet': 'M005',
                 'sheet_name': 'COMCHECK'}
        away = dict(stamp, sheet='M009')
        placed = own + [stamp, away]
        found = one_set(placed)
        self.assertEqual(cs.others_on(placed, found), [stamp])

    def test_a_page_moved_on_its_own_sheet_counts_as_rearranged(self):
        placed = rows(4)
        placed[0]['slot'] = 4
        plan = cs.plan_update(one_set(placed), 5, 8)
        self.assertEqual(plan['add'], [(5, 1, 0)])

    def test_a_page_placed_twice_is_swapped_once(self):
        placed = rows(2) + [dict(rows(1)[0], sheet='M009')]
        plan = cs.plan_update(one_set(placed), 2, 8)
        self.assertEqual((plan['swap'], plan['add']), ([1, 2], []))


if __name__ == '__main__':
    unittest.main()
