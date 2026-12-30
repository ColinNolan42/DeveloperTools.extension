# -*- coding: ascii -*-
# comcheck_sheets.py
# Which COMcheck pages are already on sheets, and what an update does to them.
#
# Plain data in and out, no Revit imports, so the rules are tested in CPython.
# The PlaceComcheck button reads the model and carries the plan out.
#
# IronPython 2.7 / pyRevit

import math
import re

def sheet_order(number):
    """Sort key that puts M9 before M10."""
    return [(1, int(part), '') if part.isdigit() else (0, 0, part)
            for part in re.split(r'(\d+)', number or '') if part]


def next_number(number, step=1):
    """'M0.4' to 'M0.5', 'M009' to 'M010'. None when it ends in no digit."""
    found = re.search(r'\d+$', number or '')
    if not found:
        return None
    digits = found.group(0)
    return number[:found.start()] + str(int(digits) + step).zfill(len(digits))


def free_numbers(first, count, taken):
    """The next `count` sheet numbers from `first`, stepping over any in use:
    M005, then M007 when M006 is a schedule. None when it cannot count up."""
    if first is None or next_number(first) is None:
        return None
    used = set(number.upper() for number in taken)
    out, step = [], 0
    while len(out) < count:
        number = next_number(first, step)
        if number.upper() not in used:
            out.append(number)
        step += 1
    return out


def _letters(number):
    return re.match(r'[^0-9]*', number or '').group(0).upper()


def neighbor(numbers, new_number):
    """The sheet a new one is filed like: the closest before it with the same
    letters (E004 for E005), else the first after it. None when there is none."""
    same = sorted((n for n in numbers if _letters(n) == _letters(new_number)),
                  key=sheet_order)
    before = [n for n in same if sheet_order(n) < sheet_order(new_number)]
    return before[-1] if before else (same[0] if same else None)


def discipline(number):
    """'ELECTRICAL' for E005. '' when the letters say nothing."""
    return {'M': 'MECHANICAL', 'E': 'ELECTRICAL',
            'P': 'PLUMBING'}.get(_letters(number)[:1], '')


def find_sets(rows):
    """COMcheck sets on the sheets, one per PDF they came from.

    rows: [{'path', 'page', 'sheet', 'sheet_name', ...}] for every image placed
    on a sheet. A set counts when 'comcheck' is in the PDF name or the sheet
    name. Mechanical and electrical stay two sets, by their PDFs and by their
    sheet letters. Returns [{'path', 'rows', 'sheets': [number], 'pages': n}].
    """
    by_path = {}
    for row in rows:
        path = row['path'] or ''
        if not path.lower().endswith('.pdf'):
            continue
        by_path.setdefault((path.lower(), _letters(row['sheet'])),
                           []).append(row)
    out = []
    for group in by_path.values():
        path = group[0]['path']
        text = re.split(r'[\\/]', path)[-1] + ' '.join(
            row['sheet_name'] or '' for row in group)
        if 'comcheck' not in text.lower():
            continue
        out.append({'path': path, 'rows': group,
                    'sheets': sorted(set(row['sheet'] for row in group),
                                     key=sheet_order),
                    'pages': len(set(row['page'] for row in group))})
    out.sort(key=lambda s: sheet_order(s['sheets'][0]))
    return out


def default_set(sets, prefix):
    """The set to offer first: the only one on this user's sheets. -1 when it
    is a real choice, None when every set is another discipline's, so an
    electrical user is not offered the mechanical sheets to write over."""
    mine = [i for i, found in enumerate(sets)
            if _letters(found['sheets'][0]) == (prefix or '').upper()]
    if not mine:
        return None
    return mine[0] if len(mine) == 1 else -1


def set_label(found):
    """'M005 to M006, 12 pages, 2026-12-30 - Sample Cafe - COMCHECK.pdf'."""
    sheets = found['sheets']
    where = sheets[0] if len(sheets) == 1 else '%s to %s' % (sheets[0],
                                                             sheets[-1])
    return '%s, %d page%s, %s' % (
        where, found['pages'], '' if found['pages'] == 1 else 's',
        re.split(r'[\\/]', found['path'])[-1])


NO_SET = {'sheets': [], 'rows': []}     # plan_update of a first placement

_SPILL = 0.2    # of a cell: a page this far into the next slot is not in it


def grid_spot(page, per_sheet):
    """(sheet index, slot) where a page belongs on the grid."""
    return (page - 1) // per_sheet, (page - 1) % per_sheet


def others_on(rows, found):
    """The images on the set's sheets that are not part of the set."""
    return [row for row in rows if row['sheet'] in found['sheets']
            and not any(row is own for own in found['rows'])]


def slot_at(across, down, cols, rows):
    """Grid slot of a point given in cells from the top left corner, or None
    when it is off the grid."""
    if not (0 <= across < cols and 0 <= down < rows):
        return None
    return int(down) * cols + int(across)


def slots_under(left, top, right, bottom, cols, rows):
    """Every grid slot an image covers, its edges given in cells from the top
    left corner. A small spill into the next slot is not counted."""
    in_x = min(_SPILL, (right - left) / 2.0)
    in_y = min(_SPILL, (bottom - top) / 2.0)
    return set(
        row * cols + col
        for row in range(max(0, int(math.floor(top + in_y))),
                         min(rows, int(math.floor(bottom - in_y)) + 1))
        for col in range(max(0, int(math.floor(left + in_x))),
                         min(cols, int(math.floor(right - in_x)) + 1)))


def plan_update(found, page_count, per_sheet, others=()):
    """What to do with each page.

    {'swap': [page], 'remove': [page], 'add': [(page, sheet index, slot)],
     'new_sheets': n, 'emptied': [sheet number]}
    Each row of the set also carries 'slot', where it sits now (slot_at).
    A sheet index past the set's own sheets is a new sheet. A missing page goes
    in its own spot on the grid when the set still follows the grid; when it
    was rearranged by hand, or another image holds a spot that is needed, added
    pages go on new sheets so none lands on top of another.
    others: others_on rows, each with 'slots' (slots_under).
    """
    sheets = found['sheets']
    placed = {}
    for row in found['rows']:
        placed.setdefault(row['page'], []).append(
            (sheets.index(row['sheet']), row['slot']))
    on_grid = all(spots == [grid_spot(page, per_sheet)]
                  for page, spots in placed.items())
    missing = [p for p in range(1, page_count + 1) if p not in placed]
    held = set((sheets.index(row['sheet']), slot)
               for row in others for slot in row['slots'])
    add = [(p,) + grid_spot(p, per_sheet) for p in missing]
    if not on_grid or any((index, slot) in held for _p, index, slot in add):
        add = [(p, len(sheets) + i // per_sheet, i % per_sheet)
               for i, p in enumerate(missing)]
    last = max([len(sheets) - 1] + [index for _p, index, _slot in add])
    used = set(index for page, spots in placed.items() if page <= page_count
               for index, _slot in spots)
    used.update(index for _p, index, _slot in add)
    used.update(sheets.index(row['sheet']) for row in others)
    return {'swap': sorted(p for p in placed if p <= page_count),
            'remove': sorted(p for p in placed if p > page_count),
            'add': add,
            'new_sheets': last + 1 - len(sheets),
            'emptied': [number for i, number in enumerate(sheets)
                        if i not in used]}
