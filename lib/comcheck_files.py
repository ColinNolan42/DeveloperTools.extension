# -*- coding: ascii -*-
# comcheck_files.py
# The COMcheck PDF in the project's Energy Compliance folder: its name, and
# what happens to the one it replaces.
#
# An update writes over the report it replaces: the new date is saved, then the
# old one is deleted (Colin, 2026-12-30: no copy in the working folder).
#
# IronPython 2.7 / pyRevit, no Revit imports.

import os
import re

import comcheck_web

FOLDER = 'Energy Compliance'
ARCHIVE = 'working'

_NAME_LIMIT = 75    # of the project name, so the date and sections always fit

# Mechanical and electrical file in the same folder from the same project, so
# the name says which sections it holds. All four sections need no tag.
_ELEC = ['intlighting', 'extlighting']
_TAGS = [('ENV', ['envelope']), ('ELEC', _ELEC), ('INT LTG', _ELEC[:1]),
         ('EXT LTG', _ELEC[1:]), ('MECH', ['mechanical'])]


def _keys():
    return [key for key, _label in comcheck_web.SECTIONS]


def section_tag(sections):
    """'MECH', 'ELEC', 'ENV MECH', 'INT LTG', or '' for the whole report."""
    if set(sections) == set(_keys()):
        return ''
    left, words = set(sections), []
    for word, keys in _TAGS:
        if left.issuperset(keys):
            words.append(word)
            left -= set(keys)
    return ' '.join(words)


def short_name(project_name):
    return comcheck_web.safe_file_name(project_name)[:-4][:_NAME_LIMIT].strip()


def report_name(date, project_name, sections):
    """'2026-12-30 - Sample Cafe - COMCHECK MECH.pdf' (date as text)."""
    return '%s - %s - %s.pdf' % (
        date, short_name(project_name),
        ('COMCHECK ' + section_tag(sections)).strip())


def read_report_name(path):
    """(project name, [section keys]) from report_name, or (None, None).

    The name stays with the pages in the model, so an update finds the project
    and the sections again."""
    name = re.split(r'[\\/]', path or '')[-1]
    found = re.match(r'\d{4}-\d\d-\d\d - (.+) - COMCHECK(?: ([A-Z ]+))?\.pdf$',
                     name)
    if not found:
        return None, None
    tag, sections = found.group(2) or '', []
    if not tag:
        return found.group(1), _keys()
    for word, keys in _TAGS:
        if re.search(r'\b%s\b' % word, tag):
            sections.extend(keys)
            tag = re.sub(r'\b%s\b' % word, '', tag)
    if tag.strip():
        return None, None
    return found.group(1), [key for key in _keys() if key in sections]


def wrong_set(placed_path, sheet, sections):
    """Why these sections cannot replace the placed report, or None.

    Lighting never goes over a mechanical report. Unknown sections (a PDF with
    another name) are let through."""
    _project, held = read_report_name(placed_path)
    if not held or not sections or set(held) & set(sections):
        return None
    labels = dict(comcheck_web.SECTIONS)
    return '%s holds the %s report. To add %s, choose Place on new sheets.' % (
        sheet, ' and '.join(labels[key] for key in held),
        ' and '.join(labels[key] for key in sections))


def match_project(projects, path):
    """The one project whose name is on the placed pages, or None."""
    name, _sections = read_report_name(path)
    hits = [p for p in projects if name and short_name(p['name']) == name]
    return hits[0] if len(hits) == 1 else None


def folder_fault(folder):
    """Why the PDF cannot be kept in this folder, or None when it can."""
    if not folder:
        return 'Pick the project\'s Energy Compliance folder.'
    if not os.path.isdir(folder):
        return 'That folder was not found.'
    parts = [p.lower() for p in re.split(r'[\\/]+', folder) if p]
    if not any(FOLDER.lower() in part for part in parts):
        return 'The PDF shall be kept in the project\'s Energy Compliance ' \
               'folder.'
    if parts[-1] == ARCHIVE:
        return 'The working folder holds superseded files. Pick the Energy ' \
               'Compliance folder itself.'
    return None


def folder_of(path):
    """The folder of a placed report when it can still be used, or ''."""
    folder = os.path.dirname(path or '')
    return '' if folder_fault(folder) else folder


def save_report(pdf, folder, name):
    """Write the PDF, over one of the same name (same day, same report).

    Returns {'path', 'before'}: 'before' is the PDF that was there, so
    undo_save can put it back when Revit does not take the pages."""
    fault = folder_fault(folder)
    if fault:
        raise comcheck_web.ComcheckError(fault)
    path = os.path.join(folder, name)
    # Written beside it first, so a dropped connection to the shared drive
    # never leaves a half written report in place of a good one.
    part = path + '.part'
    before, removed = None, False
    try:
        if os.path.exists(path):
            with open(path, 'rb') as f:
                before = f.read()
        with open(part, 'wb') as f:
            f.write(pdf)
        if before is not None:
            os.remove(path)
            removed = True
        os.rename(part, path)
    except (IOError, OSError):
        try:
            if removed:
                with open(path, 'wb') as f:
                    f.write(before)
            if os.path.exists(part):
                os.remove(part)
        except (IOError, OSError):
            pass    # the drive is gone; the message below names the file
        raise comcheck_web.ComcheckError(
            '%s could not be saved. If it is open in Bluebeam or another '
            'program, close it and run again.' % path)
    return {'path': path, 'before': before}


def undo_save(saved):
    """Put the folder back as it was. Returns None, or what is left behind."""
    try:
        if saved['before'] is None:
            os.remove(saved['path'])
        else:
            with open(saved['path'], 'wb') as f:
                f.write(saved['before'])
    except (IOError, OSError):
        return '%s was saved but its pages are not on the sheets.' % (
            saved['path'])
    return None


def remove_old(saved, old_path):
    """Delete the PDF the updated pages came from, now that the new date is
    saved and on the sheets. Returns None, or a note for the user.

    Only a file this tool named, for the same project, whose sections are all
    in the new report. A model copied from an old job still holds that job's
    pages, and its filed report shall never be deleted by the new job."""
    folder, current = os.path.split(saved['path'])
    old = re.split(r'[\\/]', old_path or '')[-1]
    path = os.path.join(folder, old)
    project, sections = read_report_name(old)
    if (old.lower() == current.lower() or project is None
            or not os.path.isfile(path)):
        return None
    new_project, new_sections = read_report_name(current)
    if project != new_project or not set(sections) <= set(new_sections or []):
        return ('Kept: %s. It has another project name or more sections than '
                'the new report. Delete it by hand if it is not needed.' % old)
    try:
        os.remove(path)
    except (IOError, OSError):
        return ('The replaced PDF %s could not be deleted. If it is open, '
                'close it and delete it by hand.' % old)
    return 'Replaced: %s' % old
