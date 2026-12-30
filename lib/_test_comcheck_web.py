# -*- coding: ascii -*-
"""COMcheck Web module without the internet, Revit or a real token.

Run:  python _test_comcheck_web.py
"""

import json
import os
import re
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import comcheck_web as cw    # noqa: E402

TOKEN = 'FAKEfakeFAKEfakeFAKEfake1234'
LINK = 'https://files.example.com/report.pdf?sig=1'


class Fake(object):
    """Stands in for the web. Replies by (method, end of address)."""

    def __init__(self, **changes):
        self.calls = []
        self.replies = {
            'GET /projects': (200, {'data': [
                {'_id': 1, 'name': 'Old Cafe', 'status': 'PROJECT_STATUS_DRAFT',
                 'energyCode': 'CEZ_IECC2021',
                 'lastUpdated': '2024-01-02T00:00:00.000Z'},
                {'_id': 2, 'name': ' 00002 New Cafe ',
                 'status': 'PROJECT_STATUS_SUBMITTED',
                 'energyCode': 'CEZ_CO_DENVER_IECC2021',
                 'lastUpdated': '2026-05-06T00:00:00.000Z'},
                {'_id': 3, 'name': None}]}),
            'GET /project/2': (200, {'data': {
                'id': 2, 'control': {'code': 'CEZ_IECC2021',
                                     'complianceMode': 'OTHER'},
                'envelope': {'roof': []}, 'performanceRating': None}}),
            'POST /report': (200, {'url': LINK, 'fileName': 'New Cafe.pdf'}),
            'GET ' + LINK: (200, b'%PDF-1.4 body'),
        }
        self.replies.update(changes.get('replies', {}))

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, dict(headers), body))
        reply = self.replies[method + ' ' + url.replace(cw.BASE_URL, '')]
        if isinstance(reply, Exception):
            raise reply
        status, data = reply
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False).encode('utf-8')
        return status, data


class TestProjects(unittest.TestCase):

    def test_newest_first_with_clean_fields(self):
        rows = cw.list_projects(TOKEN, Fake())
        self.assertEqual([r['id'] for r in rows], [2, 1, 3])
        self.assertEqual(rows[0], {
            'id': 2, 'name': '00002 New Cafe', 'updated': '2026-05-06',
            'status': 'Submitted', 'code': 'CO_DENVER_IECC2021'})
        self.assertEqual(rows[2]['name'], '(no name)')

    def test_label_and_filter(self):
        rows = cw.list_projects(TOKEN, Fake())
        self.assertEqual(cw.project_label(rows[0]),
                         '00002 New Cafe  |  2026-05-06  |  Submitted  |  2')
        self.assertEqual(cw.project_label(rows[2]), '(no name)  |  3')
        self.assertEqual([r['id'] for r in cw.filter_projects(rows, 'CAFE new')],
                         [2])
        self.assertEqual(len(cw.filter_projects(rows, '')), 3)

    def test_an_empty_account_is_an_empty_list(self):
        self.assertEqual(cw.list_projects(
            TOKEN, Fake(replies={'GET /projects': (200, {'data': []})})), [])


class TestReport(unittest.TestCase):

    def test_ticked_sections_are_the_ones_asked_for(self):
        fake = Fake()
        got = cw.get_report(TOKEN, 2, ['mechanical', 'envelope'], fake)
        self.assertEqual(got['pdf'], b'%PDF-1.4 body')
        self.assertEqual(got['file_name'], 'New Cafe.pdf')
        body = json.loads(fake.calls[1][3].decode('utf-8'))
        self.assertEqual(
            [body[k] for k in ('envelope', 'intlighting', 'extlighting',
                               'mechanical')], [True, False, False, True])
        self.assertEqual(body['building']['control']['complianceMode'], 'UA')

    def test_only_reads_from_comcheck(self):
        fake = Fake()
        cw.list_projects(TOKEN, fake)
        cw.get_report(TOKEN, 2, ['mechanical'], fake)
        self.assertEqual([c[0] for c in fake.calls],
                         ['GET', 'GET', 'POST', 'GET'])
        self.assertTrue(fake.calls[2][1].endswith('/report'))

    def test_the_token_never_goes_to_the_download_host(self):
        fake = Fake()
        cw.get_report(TOKEN, 2, ['mechanical'], fake)
        self.assertEqual(fake.calls[-1][1], LINK)
        self.assertEqual(fake.calls[-1][2], {})

    def test_accents_and_symbols_are_sent_as_typed(self):
        title = u'Caf\u00e9 5\u00b0 \u00bd \u2013'
        fake = Fake(replies={'GET /project/2': (200, {'data': {
            'project': {'projectTitle': title}}})})
        cw.get_report(TOKEN, 2, ['mechanical'], fake)
        self.assertIn(title.encode('utf-8'), fake.calls[1][3])

    def test_no_section_ticked(self):
        fake = Fake()
        self.assertRaises(cw.ComcheckError, cw.get_report, TOKEN, 2, [], fake)
        self.assertEqual(fake.calls, [])

    def test_envelope_tbd_warning_only_on_90_1_without_a_rating(self):
        def run(code, rating, sections):
            fake = Fake(replies={'GET /project/2': (200, {'data': {
                'control': {'code': code}, 'envelope': {'roof': []},
                'performanceRating': rating}})})
            return len(cw.get_report(TOKEN, 2, sections, fake)['warnings'])
        self.assertEqual(run('CEZ_90_1_2019', None, ['envelope']), 1)
        self.assertEqual(run('CEZ_90_1_2019', 0, ['envelope']), 0)
        self.assertEqual(run('CEZ_90_1_2019', None, ['mechanical']), 0)
        self.assertEqual(run('CEZ_IECC2021', None, ['envelope']), 0)


class TestRepair(unittest.TestCase):
    """Forms COMcheck returned on real projects and then refused."""

    def test_zero_and_one_become_no_and_yes(self):
        got = cw.repair_project({'isHistoricBuilding': 0, 'isSemiheatedConditioning': 1})
        self.assertIs(got['isHistoricBuilding'], False)
        self.assertIs(got['isSemiheatedConditioning'], True)

    def test_a_number_saved_as_text(self):
        key = 'percentageWaterPipingWithIncreasedInsulation'
        got = cw.repair_project({'efficiencyPackages': [
            {key: '100'}, {key: None}, {key: 12.5}]})
        self.assertEqual([e[key] for e in got['efficiencyPackages']],
                         [100.0, None, 12.5])

    def test_entered_values_are_not_touched(self):
        given = {'id': 7, 'projectType': 'ALTERATION',
                 'location': {'city': 'Denver', 'state': 'Colorado'}}
        self.assertEqual(cw.repair_project(given), given)

    def test_a_change_the_engineer_should_check_is_named(self):
        changed = []
        cw.repair_project({'project': {'projectTitle': None}, 'allElectric': 0,
                           'isHistoricBuilding': 0}, changed=changed)
        self.assertEqual(len(changed), 1)
        self.assertIn('projectTitle was blank', changed[0])
        self.assertIn(changed[0], cw._warnings({}, ['mechanical'], changed)[0])
        self.assertEqual(cw._warnings({}, ['mechanical']), [])

    def test_blank_renewable_section_is_filled(self):
        self.assertEqual(
            cw.repair_project({'renewable': None})['renewable']
            ['numberOfFloors'], 1)


class TestFailures(unittest.TestCase):

    def _message(self, call, replies):
        try:
            call(Fake(replies=replies))
        except cw.ComcheckError as ex:
            self.assertNotIn(TOKEN, str(ex))
            return ex
        self.fail('no error raised')

    def _list(self, fake):
        return cw.list_projects(TOKEN, fake)

    def _report(self, fake):
        return cw.get_report(TOKEN, 2, ['mechanical'], fake)

    def test_refused_token(self):
        for status in (401, 403):
            ex = self._message(self._list, {'GET /projects': (status, {})})
            self.assertIsInstance(ex, cw.TokenError)

    def test_a_project_you_cannot_open_is_not_a_token_problem(self):
        ex = self._message(self._report, {'GET /project/2': (403, {})})
        self.assertNotIsInstance(ex, cw.TokenError)
        self.assertIn('project', str(ex))

    def test_no_internet_hides_the_cause(self):
        ex = self._message(self._list,
                           {'GET /projects': IOError('x-api-key ' + TOKEN)})
        self.assertIn('could not be reached', str(ex))

    def test_server_error_redirect_and_junk(self):
        self.assertIn('Wait a minute', str(self._message(
            self._list, {'GET /projects': (429, {})})))
        for reply in ((500, {}), (302, {}), (200, b'<html>'), (200, [])):
            self._message(self._list, {'GET /projects': reply})

    def test_report_without_a_safe_link(self):
        for url in (None, '', 'http://files.example.com/a.pdf', 'file:///c:/a'):
            self._message(self._report, {'POST /report': (200, {'url': url})})

    def test_download_that_is_not_a_pdf(self):
        for reply in ((403, b''), (200, b'<xml>expired'), IOError('x')):
            ex = self._message(self._report, {'GET ' + LINK: reply})
            self.assertIn('did not download', str(ex))


class TestToken(unittest.TestCase):

    def test_clean(self):
        self.assertEqual(cw.clean_token('  %s\r\n' % TOKEN), TOKEN)
        for bad in ('', None, 'short', TOKEN + ' two words'):
            self.assertRaises(cw.TokenError, cw.clean_token, bad)

    def _source(self):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            'comcheck_web.py')
        with open(path) as f:
            return f.read()

    def test_no_raw_windows_calls(self):
        self.assertNotIn('import ctypes', self._source())   # crashed Revit

    def test_saved_encrypted_and_read_back(self):
        flip = lambda data, protect: bytes(bytearray(
            b ^ 255 for b in bytearray(data)))
        folder, old = tempfile.mkdtemp(), os.environ.get('APPDATA')
        os.environ['APPDATA'] = folder
        try:
            self.assertIsNone(cw.read_token(flip))
            cw.save_token(TOKEN + ' ', flip)
            with open(cw.token_path(), 'rb') as f:
                self.assertNotIn(TOKEN.encode('ascii'), f.read())
            self.assertEqual(cw.read_token(flip), TOKEN)
            # another login, or a damaged file
            self.assertRaises(cw.TokenError, cw.read_token,
                              lambda data, protect: b'\x00\xff')
        finally:
            if old is None:
                del os.environ['APPDATA']
            else:
                os.environ['APPDATA'] = old
            shutil.rmtree(folder)

    def test_the_shared_token_comes_first_and_stays_out_of_the_repo(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(cw.__file__)))
        self.assertEqual(os.path.dirname(cw.shared_token_path()),
                         os.path.dirname(root))
        folder, kept = tempfile.mkdtemp(), cw.shared_token_path
        path = os.path.join(folder, 'comcheck_token.txt')
        cw.shared_token_path = lambda: path
        try:
            self.assertFalse(cw.has_shared_token())
            for text in (TOKEN, '\xef\xbb\xbf' + TOKEN + '\r\n'):
                with open(path, 'wb') as f:
                    f.write(text.encode('latin-1'))
                self.assertEqual(cw.read_token(), TOKEN)
            with open(path, 'wb') as f:
                f.write(b'')
            self.assertRaises(cw.TokenError, cw.read_token)
        finally:
            cw.shared_token_path = kept
            shutil.rmtree(folder)

    def test_no_token_in_this_public_repo(self):
        """Any long run of mixed letters and digits in the tool's files."""
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        found = []
        for folder, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if d not in ('.git', '__pycache__')]
            for name in files:
                if not name.endswith(('.py', '.json', '.yaml', '.xaml',
                                      '.md', '.txt', '.env')):
                    continue
                with open(os.path.join(folder, name), 'rb') as f:
                    text = f.read().decode('utf-8', 'replace')
                for run in re.findall(r'[A-Za-z0-9]{30,200}', text):
                    if (re.search('[a-z]', run) and re.search('[A-Z]', run)
                            and len(re.findall('[0-9]', run)) >= 3):
                        found.append(name)
        self.assertEqual(found, [])


class TestFileName(unittest.TestCase):

    def test_file_name_cannot_leave_the_folder(self):
        self.assertEqual(cw.safe_file_name('../../x/evil.pdf'), 'x evil.pdf')
        self.assertEqual(cw.safe_file_name('C:\\a\\b.PDF'), 'C a b.pdf')
        self.assertEqual(cw.safe_file_name(None), 'COMcheck.pdf')
        self.assertEqual(cw.safe_file_name('...'), 'COMcheck.pdf')


if __name__ == '__main__':
    unittest.main()
