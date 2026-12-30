# -*- coding: ascii -*-
"""Runs the PlaceComcheck button script against a fake Revit model.

It proves the flow (which sheets and pages are made, swapped, removed, and
that a failure changes nothing), not how Revit itself draws an image.

Run:  python _test_comcheck_button.py
"""

import collections
import datetime
import io
import os
import shutil
import sys
import tempfile
import types
import unittest

LIB = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, LIB)
SCRIPT = os.path.join(LIB, '..', 'Developer Tools.tab', 'Designer Tools.panel',
                      'PlaceComcheck.pushbutton', 'script.py')


class Exit(Exception):
    pass


Point = collections.namedtuple('Point', 'X Y Z')


class Id(object):
    def __init__(self, n):
        self.n = n


class Element(object):
    def __init__(self, doc):
        doc.count += 1
        self.Id, self.doc = Id(doc.count), doc
        doc.items[self.Id.n] = self


class Value(object):
    def __init__(self, value=None):
        self.value = value

    def AsDouble(self):
        return self.value

    def AsString(self):
        return self.value

    def Set(self, value):
        self.value = value


class TitleBlockType(Element):
    Family = types.SimpleNamespace(Name='RJA')

    def get_Parameter(self, _which):
        return Value('Permit')


class TitleBlock(Element):
    def __init__(self, doc, sheet, type_id):
        Element.__init__(self, doc)
        self.sheet, self.type_id = sheet, type_id

    def get_Parameter(self, _which):
        return Value(3.5)

    def GetTypeId(self):
        return self.type_id


class ViewSheet(Element):
    IsPlaceholder = False
    SheetNumber = Name = ''
    filed_like = None

    def __init__(self, doc):
        Element.__init__(self, doc)
        self.comments = Value()

    @staticmethod
    def Create(doc, type_id):
        sheet = ViewSheet(doc)
        TitleBlock(doc, sheet, type_id)
        return sheet

    def get_Parameter(self, _which):
        return self.comments


class Options(object):
    PageNumber, Resolution = 1, 72

    def __init__(self, path):
        self.path = path


class ImageType(Element):
    @staticmethod
    def Create(doc, options):
        made = ImageType(doc)
        made.ReloadFrom(options)
        return made

    def ReloadFrom(self, options):
        if self.doc.fail_page == options.PageNumber:
            raise ValueError(self.doc.fail_text)
        assert os.path.isfile(options.path)
        self.Path, self.PageNumber = options.path, options.PageNumber
        self.loads = getattr(self, 'loads', 0) + 1
        # Revit keeps each image's scale, not its size, so a page of another
        # size resizes every image of the type.
        for image in self.doc.of(ImageInstance):
            if image.type_id is self.Id:
                image.Width = image.Height = 1.0


class ImageInstance(Element):
    Width = Height = 1.0

    @staticmethod
    def Create(doc, sheet, type_id, options):
        made = ImageInstance(doc)
        made.OwnerViewId, made.type_id = sheet.Id, type_id
        made.corner = options.Location
        return made

    def GetTypeId(self):
        return self.type_id

    def GetLocation(self, point):
        if point == 'Center':
            return Point(self.corner.X + self.Width / 2,
                         self.corner.Y - self.Height / 2, 0)
        if point == 'BottomRight':
            return Point(self.corner.X + self.Width,
                         self.corner.Y - self.Height, 0)
        return self.corner

    def SetLocation(self, corner, _point):
        self.corner = corner


class Doc(object):
    Application = types.SimpleNamespace(VersionNumber='2026')

    def __init__(self):
        self.items, self.count, self.fail_page = {}, 0, None
        self.fail_text = 'page could not be read'

    def GetElement(self, element_id):
        return self.items[element_id.n]

    def Delete(self, element_id):
        for n, item in list(self.items.items()):
            if n == element_id.n or getattr(item, 'type_id', None) is element_id:
                del self.items[n]

    def of(self, kind):
        return [i for i in self.items.values() if type(i) is kind]


class Collector(object):
    def __init__(self, doc, view_id=None):
        self.found = list(doc.items.values())
        if view_id is not None:
            self.found = [i for i in self.found if getattr(
                i, 'sheet', None) is doc.items[view_id.n]]

    def __iter__(self):
        return iter(self.found)

    def OfClass(self, kind):
        self.found = [i for i in self.found if type(i) is kind]
        return self

    def OfCategory(self, _title_blocks):
        self.found = [i for i in self.found
                      if type(i) in (TitleBlock, TitleBlockType)]
        return self

    def WhereElementIsElementType(self):
        return [i for i in self.found if type(i) is TitleBlockType]

    def WhereElementIsNotElementType(self):
        return [i for i in self.found if type(i) is TitleBlock]


def file_like_source_sheet(_doc, new_sheet, source_sheet):
    new_sheet.filed_like = source_sheet
    return 'browser fault'


TODAY = datetime.date.today().isoformat()


class Anything(object):
    def __getattr__(self, name):
        return name


class Config(object):
    def get_option(self, name, default):
        return getattr(self, name, default)


CONFIG = Config()


def run_in_transaction(doc, _name, action):
    before = (dict(doc.items), [(i, dict(i.__dict__))
                                for i in doc.items.values()])
    try:
        action()
    except Exception as ex:
        doc.items = before[0]
        for item, state in before[1]:
            item.__dict__.clear()
            item.__dict__.update(state)
        return str(ex)


def run_button(doc, answers, pages, folder):
    """Press the button. Returns (message shown, data given to the dialog)."""
    seen = {'message': None}
    pdf = (b'%PDF-1.4 /Type /Pages /Count ' + str(pages).encode('ascii')
           + b' /MediaBox [0 0 595 842]')
    if answers.get('source') == 'file':
        with open(answers['pdf_path'], 'wb') as f:
            f.write(pdf)

    def show(_title, data, _legacy):
        seen['data'] = data
        return dict({'sheet_size': '30 x 42', 'titleblock': 'RJA : Permit',
                     'sheet_prefix': 'M', 'sheet_number': '005',
                     'sections': ['mechanical'], 'save_folder': folder,
                     'project': {'id': 1, 'name': 'Cafe'}, 'source': 'web',
                     'update': None}, **answers)

    def exit_():
        raise Exit()

    import comcheck_web
    modules = {
        'clr': types.SimpleNamespace(
            AddReference=lambda name: None,
            GetClrType=lambda kind: types.SimpleNamespace(
                GetConstructor=lambda args: types.SimpleNamespace(
                    Invoke=lambda given: Options(given[0])))),
        'System': types.SimpleNamespace(
            Type=0, String=0, Boolean=0, Object=0,
            Array=type('Array', (), {'__class_getitem__':
                                     classmethod(lambda c, _t: list)})),
        'Autodesk': types.ModuleType('Autodesk'),
        'Autodesk.Revit': types.ModuleType('Autodesk.Revit'),
        'Autodesk.Revit.DB': types.ModuleType('Autodesk.Revit.DB'),
        'Autodesk.Revit.UI': types.ModuleType('Autodesk.Revit.UI'),
        'pyrevit': types.SimpleNamespace(
            forms=types.SimpleNamespace(WPFWindow=object),
            revit=types.SimpleNamespace(doc=doc, uidoc=None),
            script=types.SimpleNamespace(
                exit=exit_, save_config=lambda: None,
                get_config=lambda _name: CONFIG)),
        'System.Windows': types.ModuleType('System.Windows'),
        'System.Windows.Input': types.SimpleNamespace(
            Cursors=Anything(), Mouse=types.SimpleNamespace()),
        'revit_helpers': types.SimpleNamespace(
            eid_int=lambda i: i.n, run_in_transaction=run_in_transaction,
            file_like_source_sheet=file_like_source_sheet),
        'ui_helpers': types.SimpleNamespace(
            show_comcheck_dialog=show,
            rja_alert=lambda t, text, kind='info': seen.update(message=text)),
    }
    modules['Autodesk.Revit.DB'].__dict__.update(
        FilteredElementCollector=Collector, ViewSheet=ViewSheet,
        ImageType=ImageType, ImageInstance=ImageInstance,
        ImageTypeOptions=Options, ImageTypeSource=Anything(),
        BoxPlacement=Anything(), BuiltInCategory=Anything(),
        BuiltInParameter=Anything(), XYZ=Point,
        ImagePlacementOptions=types.SimpleNamespace)
    old = dict((k, sys.modules.get(k)) for k in modules)
    kept = (comcheck_web.read_token, comcheck_web.get_report,
            comcheck_web.TOKEN_HELP)
    comcheck_web.read_token = lambda: 'x'
    comcheck_web.get_report = lambda *a: {'pdf': pdf, 'warnings': []}
    sys.modules.update(modules)
    try:
        with io.open(SCRIPT, encoding='utf-8') as f:
            code = compile(f.read().replace('# encoding: utf-8', '#'),
                           SCRIPT, 'exec')
        exec(code, {'__name__': '__main__'})
    except Exit:
        pass
    finally:
        (comcheck_web.read_token, comcheck_web.get_report,
         comcheck_web.TOKEN_HELP) = kept
        for name, module in old.items():
            if module is None:
                del sys.modules[name]
            else:
                sys.modules[name] = module
    return seen['message'], seen['data']


class TestButton(unittest.TestCase):

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.folder = os.path.join(self.root, 'Energy Compliance')
        os.mkdir(self.folder)
        CONFIG.__dict__.clear()
        self.doc = Doc()
        TitleBlockType(self.doc)

    def tearDown(self):
        shutil.rmtree(self.root)

    def press(self, pages, **answers):
        return run_button(self.doc, answers, pages, self.folder)

    def files(self):
        return sorted(os.listdir(self.folder))

    def put(self, name, text=b'old'):
        with open(os.path.join(self.folder, name), 'wb') as f:
            f.write(text)

    def pages_on(self):
        out = {}
        for image in self.doc.of(ImageInstance):
            sheet = self.doc.GetElement(image.OwnerViewId).SheetNumber
            out.setdefault(sheet, []).append(
                self.doc.GetElement(image.type_id).PageNumber)
        return dict((k, sorted(v)) for k, v in out.items())

    def test_new_sheets_and_the_pdf_is_filed(self):
        message, data = self.press(10)
        self.assertEqual(data['sets'], [])
        self.assertEqual(self.pages_on(), {'M005': list(range(1, 9)),
                                           'M006': [9, 10]})
        self.assertIn('10 page(s) placed', message)
        self.assertEqual(self.files(), [TODAY + ' - Cafe - COMCHECK MECH.pdf'])

    def test_an_update_replaces_the_older_pdf(self):
        old = '2026-01-05 - Cafe - COMCHECK MECH.pdf'
        keep = ['2026-01-05 - Cafe - COMCHECK ELEC.pdf',
                '2026-01-05 - Other - COMCHECK MECH.pdf',
                'DEC checklist.pdf']
        self.press(2)
        for image_type in self.doc.of(ImageType):
            image_type.Path = os.path.join(self.folder, old)
        os.remove(os.path.join(self.folder, self.files()[0]))
        for name in keep + [old]:
            self.put(name)
        message, data = self.press(2, update=0)
        self.assertEqual(data['sets'][0]['folder'], self.folder)
        self.assertEqual(self.files(), sorted(
            keep + [TODAY + ' - Cafe - COMCHECK MECH.pdf']))
        self.assertIn('Replaced: ' + old, message)

    def test_a_failed_update_keeps_the_older_pdf(self):
        old = '2026-01-05 - Cafe - COMCHECK MECH.pdf'
        self.press(1)
        for image_type in self.doc.of(ImageType):
            image_type.Path = os.path.join(self.folder, old)
        os.rename(os.path.join(self.folder, self.files()[0]),
                  os.path.join(self.folder, old))
        self.doc.fail_page = 1
        self.press(1, update=0)
        self.assertEqual(self.files(), [old])

    def test_a_pdf_still_on_other_sheets_is_kept(self):
        whole = ['envelope', 'intlighting', 'extlighting', 'mechanical']
        self.press(1, sections=whole)
        self.press(1, sections=whole, sheet_prefix='E')
        name = self.files()[0]
        self.press(1, update=1, sections=['mechanical'])
        self.assertEqual(self.files(), [
            TODAY + ' - Cafe - COMCHECK MECH.pdf', name])

    def test_another_project_never_deletes_the_older_pdf(self):
        # the same whether the project was renamed or the model was copied
        self.press(1)
        message, _data = self.press(
            1, update=0, project={'id': 1, 'name': 'Cafe Phase 2'},
            sections=['envelope', 'mechanical'])
        self.assertEqual(self.files(), [
            TODAY + ' - Cafe - COMCHECK MECH.pdf',
            TODAY + ' - Cafe Phase 2 - COMCHECK ENV MECH.pdf'])
        self.assertIn('Kept: ', message)

    def test_a_token_comcheck_refuses_is_not_saved(self):
        import comcheck_web
        _message, data = self.press(1)
        saved = []
        kept = comcheck_web.list_projects, comcheck_web.save_token
        comcheck_web.save_token = saved.append

        def refuse(_token):
            raise comcheck_web.TokenError('refused')

        try:
            comcheck_web.list_projects = refuse
            self.assertEqual(data['load']('x' * 40), (None, 'refused'))
            self.assertEqual(saved, [])
            comcheck_web.list_projects = lambda _token: [{'name': 'Cafe'}]
            self.assertEqual(data['load'](' ' + 'x' * 40)[0], [{'name': 'Cafe'}])
            self.assertEqual(saved, ['x' * 40])
        finally:
            comcheck_web.list_projects, comcheck_web.save_token = kept

    def test_same_day_update_writes_over_the_pdf(self):
        self.press(1)
        self.press(2, update=0)
        self.assertEqual(self.files(), [TODAY + ' - Cafe - COMCHECK MECH.pdf'])
        self.assertEqual(self.pages_on(), {'M005': [1, 2]})

    def test_mechanical_and_electrical_do_not_touch_each_other(self):
        neighbors = {}
        for number, comment in (('M004', 'MECH'), ('E004', 'ELEC')):
            neighbors[number] = ViewSheet(self.doc)
            neighbors[number].SheetNumber = number
            neighbors[number].comments.Set(comment)
        self.press(9)
        CONFIG.prefix = 'E'
        lighting = ['intlighting', 'extlighting']
        _message, data = self.press(9, sheet_prefix='E', sections=lighting)
        # only mechanical is placed, so electrical is not offered an update
        self.assertEqual((len(data['sets']), data['first_set']), (1, None))
        self.assertIn('M005 holds the Mechanical report',
                      data['wrong_set'](0, lighting, ''))
        self.assertIsNone(data['wrong_set'](0, ['mechanical'], ''))
        self.assertIsNone(data['wrong_set'](0, None, 'C:\\x\\site.pdf'))
        self.assertEqual(sorted(self.pages_on()),
                         ['E005', 'E006', 'M005', 'M006'])
        self.assertEqual(self.files(), [
            TODAY + ' - Cafe - COMCHECK ELEC.pdf',
            TODAY + ' - Cafe - COMCHECK MECH.pdf'])
        sheets = dict((s.SheetNumber, s) for s in self.doc.of(ViewSheet))
        self.assertIs(sheets['E005'].filed_like, neighbors['E004'])
        self.assertEqual(sheets['E005'].comments.value, 'ELEC')
        self.assertEqual(sheets['M005'].comments.value, 'MECH')
        # the electrical user's next run opens on electrical
        message, data = self.press(8, update=0, sections=['intlighting',
                                                          'extlighting'])
        self.assertEqual((data['prefix'], data['sections'], data['first_set']),
                         ('E', ['intlighting', 'extlighting'], 0))
        self.assertIn('updated on E005, E006', message)
        self.assertIn('left on E006', message)
        self.assertEqual(self.pages_on()['M006'], [9])

    def test_a_pdf_that_cannot_be_written_stops_before_revit(self):
        self.press(1)
        os.remove(os.path.join(self.folder, self.files()[0]))
        os.mkdir(os.path.join(self.folder,
                              TODAY + ' - Cafe - COMCHECK MECH.pdf'))
        message, _data = self.press(3, update=0)
        self.assertIn('close it and run again', message)
        self.assertEqual(self.pages_on(), {'M005': [1]})

    def test_update_keeps_sheets_and_moved_pages(self):
        self.press(3)
        sheets = [s.Id.n for s in self.doc.of(ViewSheet)]
        image = self.doc.of(ImageInstance)[0]
        image.corner = Point(9, 9, 0)
        image.Width, image.Height = 0.5, 0.7
        message, data = self.press(3, update=0)
        self.assertEqual(data['sets'][0]['sections'], ['mechanical'])
        self.assertEqual(data['sets'][0]['size'], '30 x 42')
        self.assertEqual(data['match']([{'name': 'Cafe'}], 0)['name'], 'Cafe')
        self.assertEqual([s.Id.n for s in self.doc.of(ViewSheet)], sheets)
        self.assertEqual(self.pages_on(), {'M005': [1, 2, 3]})
        self.assertEqual([t.loads for t in self.doc.of(ImageType)], [2, 2, 2])
        self.assertEqual(image.corner, (9, 9, 0))
        self.assertAlmostEqual(image.Width, 0.7 * 595 / 842)
        self.assertIn('3 page(s) updated on M005', message)

    def test_update_with_more_and_then_fewer_pages(self):
        self.press(7)
        message, _data = self.press(9, update=0)
        self.assertEqual(self.pages_on(), {'M005': list(range(1, 9)),
                                           'M006': [9]})
        self.assertIn('1 new sheet(s): M006', message)
        message, _data = self.press(5, update=0)
        self.assertEqual(self.pages_on(), {'M005': [1, 2, 3, 4, 5]})
        self.assertEqual(len(self.doc.of(ImageType)), 5)
        self.assertEqual(len(self.doc.of(ViewSheet)), 2)
        self.assertIn('No COMcheck pages are left on M006', message)

    def test_an_added_sheet_is_filed_like_the_last_one(self):
        self.press(8)
        source = self.doc.of(ViewSheet)[0]
        self.assertEqual(source.comments.value, 'MECHANICAL')
        self.assertIsNone(source.filed_like)
        source.comments.Set('ELECTRICAL')
        message, _data = self.press(9, update=0)
        added = self.doc.of(ViewSheet)[1]
        self.assertIs(added.filed_like, source)
        self.assertEqual(added.comments.value, 'ELECTRICAL')
        self.assertIn('browser fault', message)

    def test_a_sheet_with_no_folder_to_copy_is_named(self):
        message, _data = self.press(1)
        self.assertNotIn('Project Browser', message)        # Comments says MECHANICAL
        message, _data = self.press(9, sheet_prefix='G')
        self.assertIn('Sheet G005, G006 may show under ???', message)
        self.assertIn('not affect the PDF', message)

    def test_an_error_without_text_is_still_an_error(self):
        self.press(1)
        self.doc.fail_page, self.doc.fail_text = 1, ''
        message, _data = self.press(1, update=0)
        self.assertIn('nothing was changed', message)

    def test_a_page_placed_twice_keeps_both_sizes(self):
        self.press(1)
        first = self.doc.of(ImageInstance)[0]
        second = ImageInstance(self.doc)
        second.OwnerViewId, second.type_id = first.OwnerViewId, first.type_id
        second.corner = Point(2, 1, 0)
        second.Width, second.Height = 0.25, 0.25 * 842 / 595
        self.press(1, update=0)
        self.assertAlmostEqual(second.Width, 0.25)
        self.assertAlmostEqual(second.Height, 0.25 * 842 / 595)
        self.assertEqual(second.corner, (2, 1, 0))

    def test_an_added_page_never_lands_on_a_moved_one(self):
        self.press(3)
        images = self.doc.of(ImageInstance)
        spots = [i.corner for i in images]
        pitch = spots[1].X - spots[0].X
        images[0].corner = Point(spots[2].X + pitch, spots[0].Y, 0)
        self.press(4, update=0)
        self.assertEqual(self.pages_on(), {'M005': [1, 2, 3], 'M006': [4]})

    def test_an_added_page_stays_off_another_report_on_the_sheet(self):
        self.press(4)
        spots = [i.corner for i in self.doc.of(ImageInstance)]
        self.press(1, sheet_number='020', project={'id': 2, 'name': 'Bar'})
        other = self.doc.of(ImageInstance)[-1]
        other.OwnerViewId = self.doc.of(ViewSheet)[0].Id
        other.corner = Point(spots[0].X, spots[0].Y - 1.07, 0)
        self.press(5, update=0)
        added = [i for i in self.doc.of(ImageInstance)
                 if self.doc.GetElement(i.type_id).PageNumber == 5]
        self.assertEqual(self.doc.GetElement(
            added[0].OwnerViewId).SheetNumber, 'M006')

    def test_a_full_sheet_goes_to_the_next_free_number(self):
        self.press(8)
        for number in ('M006', 'M007'):
            ViewSheet(self.doc).SheetNumber = number
        message, _data = self.press(17, update=0)
        self.assertEqual(self.pages_on(), {
            'M005': list(range(1, 9)), 'M008': list(range(9, 17)),
            'M009': [17]})
        self.assertIn('2 new sheet(s): M008, M009', message)

    def test_a_first_number_in_use_saves_nothing(self):
        ViewSheet(self.doc).SheetNumber = 'M005'
        message, _data = self.press(1)
        self.assertIn('Sheet M005 already exists', message)
        self.assertEqual(self.files(), [])

    def test_a_failed_page_changes_nothing(self):
        self.press(3)
        name = self.files()[0]
        self.put(name, b'yesterday')
        self.doc.fail_page = 3
        message, _data = self.press(3, update=0)
        self.assertIn('nothing was changed: page could not be read', message)
        self.assertEqual([t.loads for t in self.doc.of(ImageType)], [1] * 3)
        self.assertEqual(self.files(), [name])
        with open(os.path.join(self.folder, name), 'rb') as f:
            self.assertEqual(f.read(), b'yesterday')

    def test_downloaded_file_is_never_deleted(self):
        path = os.path.join(self.folder, 'report.pdf')
        self.press(2, source='file', pdf_path=path)
        self.press(2, source='file', pdf_path=path, update=0)
        self.assertTrue(os.path.isfile(path))
        self.assertEqual(self.pages_on(), {'M005': [1, 2]})


if __name__ == '__main__':
    unittest.main()
