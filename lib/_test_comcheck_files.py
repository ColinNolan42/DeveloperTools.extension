# -*- coding: ascii -*-
"""COMcheck PDF names and the Energy Compliance folder, without Revit.

Run:  python _test_comcheck_files.py
"""

import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import comcheck_files as cf    # noqa: E402
import comcheck_web            # noqa: E402

ALL = [key for key, _label in comcheck_web.SECTIONS]
DAY = '2026-12-30'


class TestNames(unittest.TestCase):

    def test_every_choice_of_sections_reads_back(self):
        seen = set()
        for pick in range(1, 16):
            sections = [k for i, k in enumerate(ALL) if pick >> i & 1]
            name = cf.report_name(DAY, 'Cafe - Phase 2', sections)
            self.assertEqual(cf.read_report_name('G:\\a b\\' + name),
                             ('Cafe - Phase 2', sections))
            seen.add(name)
        self.assertEqual(len(seen), 15)

    def test_the_usual_ones(self):
        for sections, end in ((ALL, 'COMCHECK'), (['mechanical'],
                              'COMCHECK MECH'), (['intlighting', 'extlighting'],
                              'COMCHECK ELEC'), (['intlighting'],
                              'COMCHECK INT LTG')):
            self.assertEqual(cf.report_name(DAY, '00001 Cafe', sections),
                             '2026-12-30 - 00001 Cafe - %s.pdf' % end)

    def test_other_files_are_not_ours(self):
        for path in (None, '', 'Cafe_12-30-26_INT_LTG.pdf',
                     '2026-12-30 - Cafe - 100%CD MEP.pdf',
                     '2026-12-30 - Cafe - COMCHECK FINAL.pdf'):
            self.assertEqual(cf.read_report_name(path), (None, None))

    def test_match_project_needs_exactly_one(self):
        path = cf.report_name(DAY, 'Cafe', ALL)
        cafe = {'id': 1, 'name': 'Cafe'}
        self.assertEqual(cf.match_project([cafe, {'id': 2, 'name': 'Bar'}],
                                          path), cafe)
        self.assertIsNone(cf.match_project([cafe, dict(cafe, id=3)], path))
        big = {'id': 4, 'name': 'A/B: ' + 'long name ' * 20}
        self.assertEqual(cf.match_project([big], cf.report_name(
            DAY, big['name'], ['envelope', 'intlighting', 'mechanical'])), big)


class TestFolder(unittest.TestCase):

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.folder = os.path.join(self.root, 'Energy Compliance')
        os.makedirs(os.path.join(self.folder, 'working'))

    def tearDown(self):
        shutil.rmtree(self.root)

    def test_only_energy_compliance_is_taken(self):
        self.assertIsNone(cf.folder_fault(self.folder))
        self.assertIsNone(cf.folder_fault(self.folder + os.sep))
        sub = os.path.join(self.folder, 'Building A')
        os.mkdir(sub)
        self.assertIsNone(cf.folder_fault(sub))
        self.assertIn('not found', cf.folder_fault(self.folder + 'x'))
        self.assertIn('Pick', cf.folder_fault(''))
        self.assertIn('superseded', cf.folder_fault(
            os.path.join(self.folder, 'working')))
        self.assertIn('shall be kept', cf.folder_fault(self.root))

    def test_save_undo_and_the_locked_file(self):
        saved = cf.save_report(b'one', self.folder, 'a.pdf')
        again = cf.save_report(b'two', self.folder, 'a.pdf')
        self.assertIsNone(cf.undo_save(again))
        with open(saved['path'], 'rb') as f:
            self.assertEqual(f.read(), b'one')
        self.assertIsNone(cf.undo_save(saved))
        self.assertEqual(os.listdir(self.folder), ['working'])
        self.assertIn('is not', cf.undo_save(saved).replace('are not',
                                                            'is not'))
        os.mkdir(saved['path'])
        self.assertRaises(comcheck_web.ComcheckError, cf.save_report, b'x',
                          self.folder, 'a.pdf')

    def test_only_the_replaced_report_is_deleted(self):
        old = cf.report_name('2026-01-05', 'Cafe', ALL)
        keep = [cf.report_name('2025-06-01', 'Cafe', ALL),
                'COMcheck-Web_report.pdf', 'working']
        for name in [old] + keep[:2]:
            with open(os.path.join(self.folder, name), 'wb') as f:
                f.write(b'x')
        saved = cf.save_report(b'new', self.folder,
                               cf.report_name(DAY, 'Cafe', ALL))
        now = os.path.basename(saved['path'])
        self.assertIsNone(cf.remove_old(saved, None))
        self.assertIsNone(cf.remove_old(saved, 'G:\\x\\' + keep[1]))
        self.assertIsNone(cf.remove_old(saved, saved['path']))
        self.assertIsNone(cf.remove_old(saved, saved['path'].upper()))
        self.assertEqual(cf.remove_old(saved, 'G:\\x\\' + old),
                         'Replaced: ' + old)
        self.assertIsNone(cf.remove_old(saved, 'G:\\x\\' + old))
        self.assertEqual(sorted(os.listdir(self.folder)), sorted(keep + [now]))

    def test_another_jobs_report_is_never_deleted(self):
        # a model copied from an old job still holds that job's pages
        for old, new in (
                (cf.report_name('2026-01-05', 'Old Job', ALL),
                 cf.report_name(DAY, 'New Job', ['mechanical'])),
                (cf.report_name('2026-01-05', 'Cafe', ALL),
                 cf.report_name(DAY, 'Cafe', ['mechanical']))):
            path = os.path.join(self.folder, old)
            with open(path, 'wb') as f:
                f.write(b'x')
            saved = cf.save_report(b'new', self.folder, new)
            self.assertIn('Kept: ' + old, cf.remove_old(saved, path))
            self.assertTrue(os.path.isfile(path))

    def test_more_sections_still_replace_the_older_report(self):
        old = cf.report_name('2026-01-05', 'Cafe', ['mechanical'])
        with open(os.path.join(self.folder, old), 'wb') as f:
            f.write(b'x')
        saved = cf.save_report(b'new', self.folder,
                               cf.report_name(DAY, 'Cafe', ALL))
        self.assertEqual(cf.remove_old(saved, old), 'Replaced: ' + old)

    def test_a_dropped_drive_keeps_the_report_that_was_there(self):
        path = cf.save_report(b'one', self.folder, 'a.pdf')['path']
        real = os.rename, os.remove

        def fail(*_args):
            raise OSError('drive gone')

        for name in ('rename', 'remove'):
            setattr(os, name, fail)
            try:
                self.assertRaises(comcheck_web.ComcheckError, cf.save_report,
                                  b'two', self.folder, 'a.pdf')
            finally:
                os.rename, os.remove = real
            with open(path, 'rb') as f:
                self.assertEqual(f.read(), b'one')
        cf.save_report(b'three', self.folder, 'a.pdf')
        self.assertEqual(sorted(os.listdir(self.folder)), ['a.pdf', 'working'])


class TestWrongSet(unittest.TestCase):

    def test_a_report_never_replaces_another_disciplines(self):
        mech = 'C:\\x\\2026-12-30 - Cafe - COMCHECK ENV MECH.pdf'
        lighting = ['intlighting', 'extlighting']
        self.assertEqual(
            cf.wrong_set(mech, 'M005', lighting),
            'M005 holds the Envelope and Mechanical report. To add Interior '
            'Lighting and Exterior Lighting, choose Place on new sheets.')
        self.assertIsNone(cf.wrong_set(mech, 'M005', ['mechanical']))
        self.assertIsNone(cf.wrong_set(mech, 'M005', None))
        self.assertIsNone(cf.wrong_set('C:\\x\\site.pdf', 'M005', lighting))


if __name__ == '__main__':
    unittest.main()
