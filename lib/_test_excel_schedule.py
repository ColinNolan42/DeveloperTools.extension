# -*- coding: ascii -*-
"""Checks on the Excel Schedules button that can be made without Revit.

Covers the multi workbook import (what is read, refused and asked) on real
small .xlsx files, which project schedule a tab belongs to, the link stored on
a schedule and its status, and that the windows are well formed XAML holding
every element the code uses. It does NOT show a window or write a schedule.

Run:  python _test_excel_schedule.py    (needs xlrd and openpyxl)
"""

import ast
import importlib.util
import os
import re
import shutil
import sys
import tempfile
import unittest
import zipfile
import xml.etree.ElementTree as ET
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True

import _test_sizer_dialogs   # noqa: E402,F401  (installs the Revit and WPF stubs)
from openpyxl import Workbook   # noqa: E402

SCRIPT = os.path.join(HERE, "..", "Developer Tools.tab",
                      "Designer Tools.panel",
                      "Import Excel Schedule.pushbutton", "script.py")
spec = importlib.util.spec_from_file_location("xl_button", SCRIPT)
xl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(xl)



def copy_to_temp(path):
    """The real one shares the file with Excel through System.IO."""
    handle, tmp = tempfile.mkstemp()
    os.close(handle)
    return shutil.copy(path, tmp)


xl.copy_to_temp = copy_to_temp

X_NAME = "{http://schemas.microsoft.com/winfx/2006/xaml}Name"


def link(path, sheet="FANS"):
    return {"path": path, "sheet": sheet, "stamp": "1-1"}


class ImportCase(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)

    def book(self, name, **tabs):
        path = os.path.join(self.dir, *name.split("/"))
        if not os.path.isdir(os.path.dirname(path)):
            os.makedirs(os.path.dirname(path))
        wb = Workbook()
        wb.remove(wb.active)
        for title in sorted(tabs):
            ws = wb.create_sheet(title)
            for i, row in enumerate(tabs[title]):
                for j, value in enumerate(
                        row if isinstance(row, tuple) else (row,)):
                    cell = ws.cell(i + 1, j + 1, value)
                    if value == "#DIV/0!":
                        cell.data_type = "e"
        wb.save(path)
        return xl.Source(path)


class TestReadPicks(ImportCase):

    def test_tabs_from_several_workbooks(self):
        a = self.book("Mech.xlsx", FANS=["EF-1"], RTU=["RTU-1", "RTU-2"])
        b = self.book("Plumb.xlsx", WH=["WH-1"])
        jobs, problems = xl.read_picks(
            {"XL - Mech - RTU": ("view", None)},
            [(a, "FANS"), (a, "RTU"), (b, "WH")])
        self.assertEqual(problems, [])
        self.assertEqual([j.name for j in jobs], [
            "XL - Mech - FANS", "XL - Mech - RTU", "XL - Plumb - WH"])
        self.assertEqual([j.data["rows"] for j in jobs], [1, 2, 1])
        self.assertEqual([j.vs for j in jobs], [None, "view", None])

    def test_same_schedule_name_is_refused_not_overwritten(self):
        a = self.book("Mech.xlsx", FANS=["first"])
        b = self.book("other/Mech.xlsx", FANS=["second"])
        jobs, problems = xl.read_picks({}, [(a, "FANS"), (b, "FANS")])
        self.assertEqual([j.src for j in jobs], [a])
        self.assertEqual(len(problems), 1)
        self.assertIn(b.path, problems[0])

    def test_a_bad_tab_does_not_stop_the_rest(self):
        a = self.book("Mech.xlsx", FANS=["EF-1"], ZERO=["-"])
        jobs, problems = xl.read_picks(
            {}, [(a, "ZERO"), (a, "GONE"), (a, "FANS")])
        self.assertEqual([j.name for j in jobs], ["XL - Mech - FANS"])
        self.assertEqual(len(problems), 2)

    def test_an_error_only_row_is_unused(self):
        a = self.book("Mech.xlsx", FANS=["EF-1", "#DIV/0!", "x"])
        jobs, _ = xl.read_picks({}, [(a, "FANS")])
        self.assertEqual(jobs[0].data["errors"], [])
        self.assertEqual(jobs[0].data["skipped"], 1)

    def test_an_error_beside_a_value_is_reported(self):
        a = self.book("Mech.xlsx", FANS=[("EF-1", "#DIV/0!")])
        jobs, _ = xl.read_picks({}, [(a, "FANS")])
        self.assertEqual(jobs[0].data["errors"], ["B1"])

    def test_a_file_that_is_not_excel_is_said_in_plain_words(self):
        for name, content in (("a.xlsx", b"PK not a zip"),
                              ("b.xls", b"plain text")):
            path = os.path.join(self.dir, name)
            with open(path, "wb") as f:
                f.write(content)
            with self.assertRaises(ValueError) as caught:
                xl.Source(path)
            self.assertIn("not a real Excel file", str(caught.exception))

    def test_one_stray_far_cell_is_refused_quickly(self):
        path = os.path.join(self.dir, "Far.xlsx")
        wb = Workbook()
        wb.active["A1"] = "x"
        wb.active["XFD1048576"] = "y"
        wb.save(path)
        jobs, problems = xl.read_picks({}, [(xl.Source(path), "Sheet")])
        self.assertEqual(jobs, [])
        self.assertIn("set a print area", problems[0])

    def test_a_doctype_is_refused(self):
        self.book("Mech.xlsx", FANS=["EF-1"])
        path = os.path.join(self.dir, "Mech.xlsx")
        bad = os.path.join(self.dir, "Bad.xlsx")
        with zipfile.ZipFile(path) as a, zipfile.ZipFile(bad, "w") as b:
            for name in a.namelist():
                data = a.read(name)
                if name == "xl/workbook.xml":
                    data = b"<!DOCTYPE x>" + data
                b.writestr(name, data)
        with self.assertRaises(ValueError):
            xl.Source(bad)


class TestFileTypes(ImportCase):

    def setUp(self):
        ImportCase.setUp(self)
        self.path = os.path.join(self.dir, "Mech.xltx")
        wb = Workbook()
        wb.template = True
        wb.active.title = "FANS"
        wb.active["A1"] = "EF-1"
        wb.save(self.path)

    def test_a_template_imports_and_its_link_is_good(self):
        src = xl.Source(self.path)
        self.assertEqual(src.read("FANS")["rows"], 1)
        self.assertTrue(xl.link_ok(src.path))
        self.assertEqual(xl.status(
            {"path": src.path, "sheet": "FANS", "stamp": src.stamp}),
            "Up to date")

    def test_every_type_that_imports_can_be_reloaded(self):
        for ext in (".xlsx", ".xlsm", ".xls", ".xltx", ".xltm", ".xlt",
                    ".XLTX"):
            path = shutil.copy(self.path, os.path.join(self.dir, "a" + ext))
            self.assertTrue(xl.link_ok(xl.Source(path).path), ext)

    def test_any_other_type_is_refused_whatever_is_inside(self):
        for ext in (".txt", ".zip", ".xlsx.txt", ""):
            path = shutil.copy(self.path, os.path.join(self.dir, "b" + ext))
            with self.assertRaises(ValueError) as caught:
                xl.Source(path)
            self.assertIn("not an Excel file type", str(caught.exception))
            self.assertFalse(xl.link_ok(path), ext)


class TestWhichSchedule(ImportCase):
    """Importing a tab again shall update its schedule, not add a second."""

    OLD, NEW = "G:\\x\\Old.xlsx", "G:\\x\\New.xlsx"

    def find(self, links, sheet="FANS"):
        return xl.find_schedule(links, self.NEW, sheet)

    def state(self, links):
        return xl.TabRow(xl.Bag(path=self.NEW), "FANS", "", links).state

    def test_a_schedule_relinked_by_change_file_is_found(self):
        links = {"XL - Old - FANS": link(self.NEW)}
        self.assertEqual(self.find(links), "XL - Old - FANS")
        self.assertEqual(self.state(links), "Will be updated")

    def test_a_schedule_renamed_in_revit_is_found(self):
        links = {"FAN SCHEDULE": link(self.NEW)}
        self.assertEqual(self.find(links), "FAN SCHEDULE")
        self.assertEqual(self.state(links), "Will be updated")

    def test_an_unlinked_schedule_is_found_by_name(self):
        links = {"XL - New - FANS": None, "XL - New - RTU": None}
        self.assertEqual(self.find(links), "XL - New - FANS")
        self.assertEqual(self.state(links), "Will be updated")

    def test_a_new_tab_belongs_to_no_schedule(self):
        links = {"XL - New - RTU": link(self.NEW, "RTU"),
                 "XL - Old - FANS": link(self.OLD), "XL - Old - WH": None}
        self.assertIsNone(self.find(links))
        self.assertEqual(self.state(links), "New")

    def test_the_generated_name_wins_when_two_link_to_the_tab(self):
        both = {"A COPY": link(self.NEW), "XL - New - FANS": link(self.NEW)}
        self.assertEqual(self.find(both), "XL - New - FANS")

    def test_the_link_wins_over_a_name_now_used_by_another_file(self):
        links = {"XL - New - FANS": link(self.OLD),
                 "FAN SCHEDULE": link(self.NEW)}
        self.assertEqual(self.find(links), "FAN SCHEDULE")
        self.assertEqual(self.state(links), "Will be updated")

    def test_the_import_writes_to_the_schedule_that_was_found(self):
        src = self.book("New.xlsx", FANS=["EF-1"], RTU=["RTU-1"], WH=["WH-1"])
        jobs, problems = xl.read_picks(
            {"XL - Old - FANS": ("relinked", link(src.path)),
             "ROOFTOP UNITS": ("renamed", link(src.path, "RTU"))},
            [(src, "FANS"), (src, "RTU"), (src, "WH")])
        self.assertEqual(problems, [])
        self.assertEqual([(j.name, j.vs) for j in jobs], [
            ("XL - Old - FANS", "relinked"), ("ROOFTOP UNITS", "renamed"),
            ("XL - New - WH", None)])

    def test_two_tabs_for_one_schedule_keeps_only_the_first(self):
        old = self.book("Old.xlsx", FANS=["old"])
        new = self.book("New.xlsx", FANS=["new"])
        items = {"XL - Old - FANS": ("view", link(new.path))}
        for first, second in ((old, new), (new, old)):
            jobs, problems = xl.read_picks(
                items, [(first, "FANS"), (second, "FANS")])
            self.assertEqual([(j.src, j.vs) for j in jobs], [(first, "view")])
            self.assertEqual(len(problems), 1)
            self.assertIn(second.path, problems[0])


class TestReplaceQuestion(ImportCase):
    """A schedule linked to something else is never replaced unasked."""

    def run_import(self, linked_to, answer):
        """Import FANS over "XL - Mech - FANS". Returns (names written,
        message, questions asked)."""
        src = self.book("Mech.xlsx", FANS=["EF-1"], RTU=["RTU-1"])
        path, sheet = linked_to(src.path)
        view = mock.Mock()
        view.Name = "XL - Mech - FANS"
        asked, wrote = [], []

        def ask(text, yes, no):
            asked.append(text)
            return answer

        def undo(doc, title, write):
            done = []
            write(done)
            return done

        with mock.patch.object(xl, "imported", return_value=[
                (view, link(path, sheet))]), \
                mock.patch.object(xl, "get_link",
                                  return_value=link(path, sheet)), \
                mock.patch.object(xl, "as_one_undo", undo), \
                mock.patch.object(xl, "write_schedule",
                                  lambda *a: wrote.append(a[4])):
            done, message, _ = xl.import_tabs(None, None, [(src, "FANS")],
                                              ask)
        self.assertEqual(done, wrote)
        return done, message, asked

    def test_another_tab_of_the_same_workbook_is_asked_about(self):
        done, message, asked = self.run_import(lambda p: (p, "RTU"), False)
        self.assertEqual(done, [])
        self.assertEqual(len(asked), 1)
        self.assertIn("(tab: RTU)", asked[0])
        self.assertIn("(tab: FANS)", asked[0])
        self.assertIn("XL - Mech - FANS", message)

    def test_closing_the_question_changes_nothing(self):
        done, message, _ = self.run_import(lambda p: (p, "RTU"), None)
        self.assertEqual(done, [])
        self.assertIn("Nothing was changed", message)

    def test_yes_replaces_it(self):
        done, _, asked = self.run_import(lambda p: (p, "RTU"), True)
        self.assertEqual((done, len(asked)), (["XL - Mech - FANS"], 1))

    def test_another_workbook_is_still_asked_about(self):
        done, _, asked = self.run_import(
            lambda p: ("G:\\x\\Mech.xlsx", "FANS"), False)
        self.assertEqual((done, len(asked)), ([], 1))

    def test_its_own_tab_updates_without_a_question(self):
        done, _, asked = self.run_import(lambda p: (p, "FANS"), False)
        self.assertEqual((done, asked), (["XL - Mech - FANS"], []))


class TestStoredLink(unittest.TestCase):

    NAMES = (u"Caf\u00e9", u"40\u00b0F Cooler", u"\u00d8 Duct",
             u"Caf\u00e9 \u2013 RTU")

    def check(self, text, name):
        """IronPython 2.7 raises where CPython escapes, so an escape here is
        an import that fails in Revit."""
        self.assertIn(name, text)
        self.assertNotIn("\\u", text)
        got = xl.read_link(text)
        self.assertEqual((got["path"], got["sheet"]),
                         (u"G:\\x\\%s.xlsx" % name, name))

    def test_accents_and_symbols_are_stored_as_they_are(self):
        for name in self.NAMES:
            self.check(xl.link_text(u"G:\\x\\%s.xlsx" % name, name, "1-1",
                                    "A1:B2"), name)

    def test_what_is_written_on_the_schedule_is_that_text(self):
        for name in self.NAMES:
            revit = mock.MagicMock()
            fakes = dict((n, revit) for n in (
                "System", "Autodesk", "Autodesk.Revit", "Autodesk.Revit.DB"))
            with mock.patch.dict(sys.modules, fakes):
                xl.set_link(revit.view, u"G:\\x\\%s.xlsx" % name, name,
                            "1-1", "A1:B2")
            entity = revit.view.SetEntity.call_args[0][0]
            field, text = entity.Set.__getitem__.return_value.call_args[0]
            self.assertEqual(field, "Link")
            self.check(text, name)


class TestLinkStatus(ImportCase):

    SERVER = ("\\\\server\\x\\a.xlsx", "//server/x/a.xlsx",
              "\\/server/x/a.xlsx")

    def test_a_server_path_is_named_without_touching_the_disk(self):
        for path in self.SERVER:
            with mock.patch.object(os.path, "isfile") as isfile, \
                    mock.patch.object(os, "stat") as stat:
                said = xl.status(link(path))
                fault = xl.link_fault(path)
            self.assertEqual((said, fault), ("Server path", "Server path"))
            self.assertFalse(isfile.called or stat.called, path)

    def test_a_missing_file_is_not_called_a_server_path(self):
        path = os.path.join(self.dir, "Gone.xlsx")
        self.assertEqual(xl.status(link(path)), "File not found")
        self.assertEqual(xl.link_fault(path), "File not found")

    def test_a_good_file_has_no_fault(self):
        src = self.book("Mech.xlsx", FANS=["EF-1"])
        self.assertIsNone(xl.link_fault(src.path))
        self.assertEqual(xl.status(link(src.path)), "Changed in Excel")
        self.assertEqual(xl.status(dict(link(src.path), stamp=src.stamp)),
                         "Up to date")

    def test_a_drive_lost_after_the_check_reads_as_not_found(self):
        src = self.book("Mech.xlsx", FANS=["EF-1"])
        for error in (OSError, IOError):
            with mock.patch.object(xl, "file_stamp", side_effect=error):
                self.assertEqual(xl.status(link(src.path)), "File not found")

    def test_every_fault_has_a_message_and_shows_red(self):
        with open(SCRIPT) as f:
            code = ast.parse(f.read())
        body = [n for n in code.body if getattr(n, "name", "") == "link_fault"]
        faults = set(
            leaf.value for n in ast.walk(body[0]) if isinstance(n, ast.Return)
            for leaf in ast.walk(n) if isinstance(leaf, ast.Constant) and
            isinstance(leaf.value, str))
        self.assertIn("Server path", faults)
        self.assertEqual(faults, set(xl.LINK_FAULTS))
        self.assertTrue(all(xl.LINK_FAULTS.values()))
        red = set()
        xaml = xl.window_xaml("T", "P", xl.MANAGER_BODY, "", (1, 1), (1, 1),
                              False)
        for e in ET.fromstring(xaml.strip()).iter():
            if xl.tag(e) == "DataTrigger" and \
                    e.get("Binding") == "{Binding status}" and \
                    "#C62828" in [k.get("Value") for k in e]:
                red.add(e.get("Value"))
        self.assertEqual(red, faults)


class TestConfirm(unittest.TestCase):

    def setUp(self):
        self.jobs = [xl.Bag(name=n) for n in "abc"]
        self.asked = []

    def confirm(self, flagged, answer):
        def ask(text, yes, no):
            self.asked.append((text, yes, no))
            return answer
        return xl.confirm(self.jobs, flagged, "Heading", "?",
                          ("Go", "Leave"), ask)

    def test_nothing_flagged_asks_nothing(self):
        self.assertEqual(self.confirm([], False), (self.jobs, []))
        self.assertEqual(self.asked, [])

    def test_yes_keeps_all_and_asks_once(self):
        self.assertEqual(self.confirm([(j, "B4") for j in self.jobs], True),
                         (self.jobs, []))
        self.assertEqual(len(self.asked), 1)

    def test_no_leaves_out_only_the_flagged(self):
        jobs, out = self.confirm([(self.jobs[1], "B4")], False)
        self.assertEqual([j.name for j in jobs], ["a", "c"])
        self.assertEqual(out, ["b"])

    def test_closing_the_question_cancels(self):
        with self.assertRaises(xl.Cancelled):
            self.confirm([(self.jobs[1], "B4")], None)


class TestSmallRules(unittest.TestCase):

    def test_only_a_workbook_is_ever_opened(self):
        for path in ("C:/x/run.exe", "C:/x/a.xlsx.lnk", "C:/x/a.bat", ""):
            with self.assertRaises(ValueError):
                xl.open_file(path)

    def test_a_stored_path_is_checked_before_the_disk_is_touched(self):
        touched = []
        real, xl.os.path.isfile = xl.os.path.isfile, \
            lambda path: touched.append(path) or True
        try:
            for path in ("C:/x/run.exe", "C:/x/a.xlsx.lnk", "a.xlsx", "",
                         "\\\\server\\x\\a.xlsx", "//server/x/a.xlsx"):
                self.assertFalse(xl.link_ok(path), path)
            self.assertEqual(touched, [])
            self.assertTrue(xl.link_ok("G:\\x\\a.XLSX"))
        finally:
            xl.os.path.isfile = real

    def test_a_damaged_link_reads_as_not_linked(self):
        for text in ("", "{", "[]", "null", '{"path": "G:/a.xlsx"}',
                     '{"path": 1, "sheet": "a", "stamp": "b"}'):
            self.assertIsNone(xl.read_link(text), text)
        good = {"path": "G:/a.xlsx", "sheet": "a", "stamp": "b"}
        self.assertEqual(xl.read_link(xl.json.dumps(good)), good)

    def test_tab_state(self):
        src = xl.Bag(path=os.path.join("new", "Mech.xlsx"))
        name = "XL - Mech - FANS"
        old = os.path.join("old", "Mech.xlsx")
        for links, state in (({}, "New"), ({name: None}, "Will be updated"),
                             ({name: link(src.path)}, "Will be updated"),
                             ({name: link(src.path, "RTU")},
                              "Update, other tab"),
                             ({name: link(old)}, "Update, other file")):
            self.assertEqual(xl.TabRow(src, "FANS", "", links).state, state)

    def test_report_leaves_out_empty_sections(self):
        self.assertEqual(xl.report("Done.", [("Bad:", []), ("Rows:", ["a"])]),
                         "Done.\nRows:\n  a")

    def test_cell_list_says_how_many_more(self):
        self.assertEqual(xl.cell_list(list("abc"), 2), "a, b and 1 more")


class TestWindows(unittest.TestCase):

    def names(self, body, footer):
        xaml = xl.window_xaml("Title & co", "Purpose", body, footer,
                              (800, 400), (640, 380), False)
        self.assertNotIn("@@", xaml)
        return set(e.get(X_NAME) for e in ET.fromstring(xaml.strip()).iter())

    def used(self, start, end):
        with open(SCRIPT) as f:
            src = f.read()
        part = src[src.index(start):src.index(end)]
        return set(re.findall(r"\bwin\.([a-z]+_[a-z]+)\b", part)) - \
            set(["rja_apply"])

    def test_manager_window(self):
        have = self.names(xl.MANAGER_BODY, xl.button("close_b", "Close"))
        self.assertEqual(self.used("class Manager(", "def main(") - have,
                         set())

    def test_tabs_window(self):
        have = self.names(xl.TABS_BODY, xl.button("cancel_b", "Cancel") +
                          xl.button("ok_b", "Import"))
        self.assertEqual(self.used("def tabs_window(", "def pick_tabs(") -
                         have, set())

    def test_question_window(self):
        have = self.names(xl.QUESTION_BODY, xl.button("cancel_b", "Cancel") +
                          xl.button("no_b", "No") + xl.button("yes_b", "Yes"))
        self.assertEqual(self.used("def question_window(", "def ask_import(")
                         - have, set())


class TestRibbon(unittest.TestCase):

    def test_button_is_in_the_panel_layout(self):
        """pyRevit does not create a button its panel layout leaves out."""
        panel = os.path.dirname(os.path.dirname(SCRIPT))
        with open(os.path.join(panel, "bundle.yaml")) as f:
            layout = f.read()
        for name in os.listdir(panel):
            if name.endswith(".pushbutton"):
                self.assertIn("- " + name[:-len(".pushbutton")], layout)


if __name__ == "__main__":
    unittest.main()
