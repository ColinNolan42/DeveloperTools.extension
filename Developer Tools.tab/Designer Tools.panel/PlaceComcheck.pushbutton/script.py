# encoding: utf-8
# COMCHECK PDF PLACER - pyRevit Script
# Place COMcheck PDF pages on Revit sheets in a 4x2 grid. The PDF comes from
# COMcheck Web (lib/comcheck_web.py) and is kept in the project's Energy
# Compliance folder (lib/comcheck_files.py), or is a file already there. An
# update swaps the pages already on sheets (lib/comcheck_sheets.py).

import datetime
import os
import re
import clr
clr.AddReference('RevitAPI')
clr.AddReference('RevitAPIUI')

from Autodesk.Revit.DB import *
from Autodesk.Revit.UI import *
from pyrevit import forms, revit, script
import System
from System import Array

import comcheck_files
import comcheck_sheets
import comcheck_web
import revit_helpers
import ui_helpers

TITLE = "Place COMcheck"

doc = revit.doc
uidoc = revit.uidoc

# Check Revit version
app = revit.doc.Application
revit_version = int(app.VersionNumber)

if revit_version < 2021:
    forms.alert(
        "This script requires Revit 2021 or newer.\nYou are running Revit {}.".format(revit_version),
        exitscript=True
    )

ito_type = clr.GetClrType(ImageTypeOptions)

if revit_version >= 2021:
    ctor = ito_type.GetConstructor(
        Array[System.Type]([
            clr.GetClrType(System.String),
            clr.GetClrType(System.Boolean),
            clr.GetClrType(ImageTypeSource)
        ])
    )
else:
    ctor = ito_type.GetConstructor(
        Array[System.Type]([
            clr.GetClrType(System.String)
        ])
    )

def detect_pdf_page_count(pdf_bytes):
    """Best-effort PDF page count from raw bytes (no external libraries).

    Tries the /Type /Pages object's /Count value first (most reliable for the
    root page tree), then falls back to counting /Type /Page object headers.
    Returns None if neither approach finds anything.
    """
    counts = [int(c) for c in re.findall(r'/Type\s*/Pages.*?/Count\s+(\d+)', pdf_bytes, re.DOTALL)]
    if counts:
        return max(counts)

    page_objs = re.findall(r'/Type\s*/Page(?!s)', pdf_bytes)
    if page_objs:
        return len(page_objs)

    return None


def detect_pdf_page_size(pdf_bytes):
    """Best-effort PDF page size (width, height) from the first /MediaBox found.

    Returns None if no MediaBox is found.
    """
    match = re.search(r'/MediaBox\s*\[\s*([\d.\-]+)\s+([\d.\-]+)\s+([\d.\-]+)\s+([\d.\-]+)\s*\]', pdf_bytes)
    if not match:
        return None

    x0, y0, x1, y1 = (float(v) for v in match.groups())
    width, height = abs(x1 - x0), abs(y1 - y0)
    if width <= 0 or height <= 0:
        return None
    return (width, height)


def fit_dimensions(cell_w, cell_h, content_w, content_h):
    """Scale (content_w, content_h) to fit within (cell_w, cell_h), preserving aspect ratio."""
    scale = min(cell_w / content_w, cell_h / content_h)
    return content_w * scale, content_h * scale


# Per-sheet-size layout defaults. Advanced overrides in the form fall back to
# these values when left blank.
LAYOUT_DEFAULTS = {
    '24 x 36': dict(sheet_w=3.0, sheet_h=2.0, margin_left=0.20, margin_top=0.06, margin_right=0.39, margin_bottom=0.20, gap_col=0.05, gap_row=0.06, cols=4, rows=2, image_scale=1.00),
    '30 x 42': dict(sheet_w=3.5, sheet_h=2.5, margin_left=-0.30, margin_top=0.15, margin_right=0.75, margin_bottom=0.25, gap_col=0.01, gap_row=0.04, cols=4, rows=2, image_scale=0.95),
}
DEFAULT_RESOLUTION = 600


# 1. Titleblock collection (needed to populate the form's combobox)
tb_collector = FilteredElementCollector(doc)\
    .OfCategory(BuiltInCategory.OST_TitleBlocks)\
    .WhereElementIsElementType()
tb_types = list(tb_collector)
if not tb_types:
    forms.alert("No titleblock types found in project.", exitscript=True)

tb_dict = {}
for tb in tb_types:
    family_name = tb.Family.Name
    type_name = tb.get_Parameter(BuiltInParameter.SYMBOL_NAME_PARAM).AsString()
    display_name = "{} : {}".format(family_name, type_name)
    tb_dict[display_name] = tb

# 2. Plain form, used only when the RJA themed dialog cannot be built. It
# takes a PDF file, not a COMcheck Web project.
#
# This pyRevit version's pyrevit.forms has no FlexForm/Label/TextBox/etc.
# Build the dialog directly on top of forms.WPFWindow with inline XAML.
COMCHECK_FORM_XAML = """
<Window
    xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
    xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
    Title="Comcheck Sheet Placement"
    Height="600" Width="440"
    WindowStartupLocation="CenterScreen"
    ResizeMode="NoResize"
    ShowInTaskbar="False">
    <ScrollViewer VerticalScrollBarVisibility="Auto" Margin="12">
        <StackPanel>
            <Label Content="Sheet Prefix (e.g. M, E, P)"/>
            <TextBox Name="prefix_box" Text="M" Margin="0,0,0,8"/>

            <Label Content="Sheet Number (e.g. 04, 0.4, 005)"/>
            <TextBox Name="number_box" Text="005" Margin="0,0,0,8"/>

            <Label Content="Titleblock"/>
            <ComboBox Name="titleblock_combo" Margin="0,0,0,8"/>

            <Label Content="Sheet Size"/>
            <ComboBox Name="sheetsize_combo" Margin="0,0,0,8" SelectionChanged="sheetsize_changed"/>

            <Expander Header="Advanced (optional overrides - leave blank to use defaults for the selected sheet size)" Margin="0,4,0,0">
                <StackPanel Margin="12,8,0,0">
                    <Label Content="Margin Left (ft)"/>
                    <TextBox Name="margin_left_box" Margin="0,0,0,6"/>
                    <Label Content="Margin Top (ft)"/>
                    <TextBox Name="margin_top_box" Margin="0,0,0,6"/>
                    <Label Content="Margin Right (ft)"/>
                    <TextBox Name="margin_right_box" Margin="0,0,0,6"/>
                    <Label Content="Margin Bottom (ft)"/>
                    <TextBox Name="margin_bottom_box" Margin="0,0,0,6"/>
                    <Label Content="Gap Col (ft)"/>
                    <TextBox Name="gap_col_box" Margin="0,0,0,6"/>
                    <Label Content="Gap Row (ft)"/>
                    <TextBox Name="gap_row_box" Margin="0,0,0,6"/>
                    <Label Content="Columns"/>
                    <TextBox Name="cols_box" Margin="0,0,0,6"/>
                    <Label Content="Rows"/>
                    <TextBox Name="rows_box" Margin="0,0,0,6"/>
                    <Label Content="Resolution (DPI)"/>
                    <TextBox Name="resolution_box" Margin="0,0,0,6"/>
                    <Label Content="Image Scale (1.0 = fill cell, smaller = smaller PDFs)"/>
                    <TextBox Name="image_scale_box" Margin="0,0,0,6"/>
                    <Label Content="Page Count Override"/>
                    <TextBox Name="page_count_box" Margin="0,0,0,6"/>
                </StackPanel>
            </Expander>

            <StackPanel Orientation="Horizontal" HorizontalAlignment="Right" Margin="0,14,0,0">
                <Button Name="cancel_button" Content="Cancel" Width="80" Margin="0,0,8,0" Click="cancel_click"/>
                <Button Name="place_button" Content="Place Comcheck Sheets" Width="170" Click="place_click"/>
            </StackPanel>
        </StackPanel>
    </ScrollViewer>
</Window>
"""


class ComcheckPlacementForm(forms.WPFWindow):
    def __init__(self, xaml_source, titleblock_names):
        forms.WPFWindow.__init__(self, xaml_source, literal_string=True)
        self.titleblock_combo.ItemsSource = titleblock_names
        if titleblock_names:
            self.titleblock_combo.SelectedIndex = 0
        self.sheetsize_combo.ItemsSource = ['24 x 36', '30 x 42']
        self.sheetsize_combo.SelectedIndex = 0
        self.values = None
        self._populate_advanced_defaults()

    def sheetsize_changed(self, sender, args):
        self._populate_advanced_defaults()

    def _populate_advanced_defaults(self):
        sheet_size = self.sheetsize_combo.SelectedItem
        if not sheet_size:
            return
        defaults = LAYOUT_DEFAULTS[sheet_size]
        self.margin_left_box.Text = str(defaults['margin_left'])
        self.margin_top_box.Text = str(defaults['margin_top'])
        self.margin_right_box.Text = str(defaults['margin_right'])
        self.margin_bottom_box.Text = str(defaults['margin_bottom'])
        self.gap_col_box.Text = str(defaults['gap_col'])
        self.gap_row_box.Text = str(defaults['gap_row'])
        self.cols_box.Text = str(defaults['cols'])
        self.rows_box.Text = str(defaults['rows'])
        self.resolution_box.Text = str(DEFAULT_RESOLUTION)
        self.image_scale_box.Text = str(defaults['image_scale'])

    def place_click(self, sender, args):
        self.values = {
            'sheet_prefix': self.prefix_box.Text,
            'sheet_number': self.number_box.Text,
            'titleblock': self.titleblock_combo.SelectedItem,
            'sheet_size': self.sheetsize_combo.SelectedItem,
            'margin_left': self.margin_left_box.Text,
            'margin_top': self.margin_top_box.Text,
            'margin_right': self.margin_right_box.Text,
            'margin_bottom': self.margin_bottom_box.Text,
            'gap_col': self.gap_col_box.Text,
            'gap_row': self.gap_row_box.Text,
            'cols': self.cols_box.Text,
            'rows': self.rows_box.Text,
            'resolution': self.resolution_box.Text,
            'image_scale': self.image_scale_box.Text,
            'page_count': self.page_count_box.Text,
        }
        self.Close()

    def cancel_click(self, sender, args):
        self.values = None
        self.Close()


def show_plain_form():
    path = forms.pick_file(file_ext='pdf', title='Select Comcheck PDF')
    if not path:
        return None
    form = ComcheckPlacementForm(COMCHECK_FORM_XAML, sorted(tb_dict.keys()))
    form.ShowDialog()
    if form.values:
        form.values['source'] = 'file'
        form.values['pdf_path'] = path
    return form.values


def load_projects(typed_token):
    """(projects, message) for the dialog. projects is None when there is no
    list to show, and the message says why."""
    try:
        if typed_token is not None:
            token = comcheck_web.clean_token(typed_token)
        else:
            token = comcheck_web.read_token()
        if token is None:
            return None, "Enter the RJA COMcheck access token to see the projects."
        projects = comcheck_web.list_projects(token)
        if typed_token is not None:     # only one COMcheck takes is saved
            comcheck_web.save_token(token)
    except comcheck_web.TokenError as ex:
        return None, str(ex)
    except comcheck_web.ComcheckError as ex:
        return [], str(ex)
    if not projects:
        return [], "This COMcheck account has no projects."
    return projects, "{} projects, last updated first.".format(len(projects))


def stop(message):
    ui_helpers.rja_alert(TITLE, message, "error")
    script.exit()


def sheet_size_of(sheet):
    """The LAYOUT_DEFAULTS name nearest the title block width, or None."""
    for block in FilteredElementCollector(doc, sheet.Id)\
            .OfCategory(BuiltInCategory.OST_TitleBlocks)\
            .WhereElementIsNotElementType():
        width = block.get_Parameter(BuiltInParameter.SHEET_WIDTH)
        if width and width.AsDouble() > 0:
            return min(LAYOUT_DEFAULTS, key=lambda name: abs(
                LAYOUT_DEFAULTS[name]['sheet_w'] - width.AsDouble()))
    return None


def placed_pages():
    """Every image on a sheet, as comcheck_sheets.find_sets wants it."""
    rows = []
    for image in FilteredElementCollector(doc).OfClass(ImageInstance):
        sheet = doc.GetElement(image.OwnerViewId)
        image_type = doc.GetElement(image.GetTypeId())
        if not isinstance(sheet, ViewSheet) or image_type is None:
            continue
        rows.append({'path': image_type.Path, 'page': image_type.PageNumber,
                     'sheet': sheet.SheetNumber, 'sheet_name': sheet.Name,
                     'image': image, 'type': image_type, 'view': sheet})
    return rows


all_placed = placed_pages()
placed_sets = comcheck_sheets.find_sets(all_placed)


def view_of(found, number):
    return [row['view'] for row in found['rows'] if row['sheet'] == number][0]


def last_used():
    """(sheet prefix, sections) of this user's last run, so electrical opens
    on E sheets and lighting."""
    try:
        config = script.get_config(CONFIG)
        return (config.get_option('prefix', 'M'),
                list(config.get_option('sections', ALL_SECTIONS)))
    except Exception:
        return 'M', ALL_SECTIONS


def remember(prefix, sections):
    try:
        config = script.get_config(CONFIG)
        config.prefix, config.sections = prefix, sections
        script.save_config()
    except Exception as ex:
        notes.append("Your sheet prefix and sections could not be remembered "
                     "for next time ({}).".format(type(ex).__name__))


CONFIG = 'rja_comcheck'
ALL_SECTIONS = [key for key, _label in comcheck_web.SECTIONS]
notes = []
last_prefix, last_sections = last_used()


# 3. Settings
values = ui_helpers.show_comcheck_dialog(TITLE, {
    'titleblocks': sorted(tb_dict.keys()),
    'sizes': LAYOUT_DEFAULTS,
    'resolution': DEFAULT_RESOLUTION,
    'load': load_projects,
    'shared_token': comcheck_web.has_shared_token(),
    'filter': comcheck_web.filter_projects,
    'label': comcheck_web.project_label,
    'sets': [{'label': comcheck_sheets.set_label(found),
              'size': sheet_size_of(view_of(found, found['sheets'][0])),
              'sections': comcheck_files.read_report_name(found['path'])[1],
              'folder': comcheck_files.folder_of(found['path'])}
             for found in placed_sets],
    'first_set': comcheck_sheets.default_set(placed_sets, last_prefix),
    'prefix': last_prefix,
    'sections': last_sections,
    'folder_fault': comcheck_files.folder_fault,
    'wrong_set': lambda index, sections, pdf: comcheck_files.wrong_set(
        placed_sets[index]['path'], placed_sets[index]['sheets'][0],
        sections or comcheck_files.read_report_name(pdf)[1]),
    'match': lambda projects, index: comcheck_files.match_project(
        projects, placed_sets[index]['path']),
}, show_plain_form)
if not values:
    script.exit()

updating = None     # the set being updated, or None for new sheets
if values.get('update') is not None:
    updating = placed_sets[values['update']]

if updating:
    first_number = comcheck_sheets.next_number(updating['sheets'][-1])
else:
    first_number = (values['sheet_prefix'].strip().upper()
                    + values['sheet_number'].strip())
    if comcheck_sheets.next_number(first_number) is None:
        stop("The sheet number shall end in a number, like 04, 0.4 or 005.")

# Sheet name always defaults to COMCHECK
sheet_name = "COMCHECK"

# Titleblock: an update adds sheets like the ones it has
if updating:
    tb_id = None
    for block in FilteredElementCollector(
            doc, view_of(updating, updating['sheets'][-1]).Id)\
            .OfCategory(BuiltInCategory.OST_TitleBlocks)\
            .WhereElementIsNotElementType():
        tb_id = block.GetTypeId()
else:
    selected_tb_name = values.get('titleblock')
    if not selected_tb_name or selected_tb_name not in tb_dict:
        script.exit()
    tb_id = tb_dict[selected_tb_name].Id

# Sheet size
sheet_size = values.get('sheet_size')
if not sheet_size:
    script.exit()

defaults = LAYOUT_DEFAULTS[sheet_size]

def _override_float(key):
    raw = values.get(key)
    raw = '' if raw is None else str(raw).strip()
    if raw:
        return float(raw)
    return defaults[key]

def _override_int(key, default_value):
    raw = values.get(key)
    raw = '' if raw is None else str(raw).strip()
    if raw:
        return int(float(raw))
    return default_value

sheet_w       = defaults['sheet_w']
sheet_h       = defaults['sheet_h']
MARGIN_LEFT   = _override_float('margin_left')
MARGIN_TOP    = _override_float('margin_top')
MARGIN_RIGHT  = _override_float('margin_right')
MARGIN_BOTTOM = _override_float('margin_bottom')
GAP_COL       = _override_float('gap_col')
GAP_ROW       = _override_float('gap_row')
COLS          = _override_int('cols', defaults['cols'])
ROWS          = _override_int('rows', defaults['rows'])
RESOLUTION    = _override_int('resolution', DEFAULT_RESOLUTION)
IMAGE_SCALE   = _override_float('image_scale')

PAGES_PER_SHEET = COLS * ROWS

all_sheets = dict((s.SheetNumber, s) for s in
                  FilteredElementCollector(doc).OfClass(ViewSheet)
                  if not s.IsPlaceholder)
used_numbers = [s.SheetNumber for s in
                FilteredElementCollector(doc).OfClass(ViewSheet)]

# 4. The PDF. The first sheet number is checked first, so a number already in
# use stops the run before a report is made. Nothing is saved until the plan
# below is known to work.
report = None
if values['source'] == 'web':
    if not updating and first_number.upper() in [n.upper()
                                                 for n in used_numbers]:
        stop("Sheet {} already exists in this project. Nothing was downloaded "
             "or placed. Use a different sheet number.".format(first_number))
    from System.Windows.Input import Cursors, Mouse
    Mouse.OverrideCursor = Cursors.Wait     # the report takes several seconds
    failed = None
    try:
        report = comcheck_web.get_report(
            comcheck_web.read_token(), values['project']['id'],
            values['sections'])
        pdf_text = report['pdf'].decode('latin-1')
    except comcheck_web.ComcheckError as ex:
        failed = str(ex)
    except Exception as ex:
        failed = "Unexpected error: {}.".format(type(ex).__name__)
    finally:
        Mouse.OverrideCursor = None
    if failed:
        stop("\n\n".join([failed, "Nothing was placed."] + notes))
    notes.extend(report['warnings'])
else:
    pdf_path = values['pdf_path']
    with open(pdf_path, 'rb') as f:
        pdf_text = f.read().decode('latin-1')

# Page size used to fit each placed image within its grid cell without distortion
# or overlap into neighboring cells. Falls back to US Letter portrait (COMcheck default).
PAGE_W, PAGE_H = detect_pdf_page_size(pdf_text) or (8.5, 11.0)

# Page count: use override if provided, otherwise auto-detect
page_count = _override_int('page_count', None)
if not page_count:
    page_count = detect_pdf_page_count(pdf_text)
    if not page_count:
        stop("\n\n".join(["The page count could not be read from this PDF. "
                          "Enter it under Advanced layout and run again."]
                         + notes))

# Auto calculate cell sizes
available_w = sheet_w - MARGIN_LEFT - MARGIN_RIGHT - (GAP_COL * (COLS - 1))
available_h = sheet_h - MARGIN_TOP - MARGIN_BOTTOM - (GAP_ROW * (ROWS - 1))

CELL_W = available_w / COLS
CELL_H = available_h / ROWS

SHEET_ORIGIN_X = MARGIN_LEFT
SHEET_ORIGIN_Y = sheet_h - MARGIN_TOP

# 5. What goes where
def in_cells(point):
    """A sheet point as (across, down) in grid cells from the top left."""
    return ((point.X - SHEET_ORIGIN_X) / (CELL_W + GAP_COL),
            (SHEET_ORIGIN_Y - point.Y) / (CELL_H + GAP_ROW))


def slot_of(image):
    """The grid slot an image sits in, or None when it is off the grid."""
    across, down = in_cells(image.GetLocation(BoxPlacement.Center))
    return comcheck_sheets.slot_at(across, down, COLS, ROWS)


def slots_of(image):
    """Every grid slot an image covers."""
    left, top = in_cells(image.GetLocation(BoxPlacement.TopLeft))
    right, bottom = in_cells(image.GetLocation(BoxPlacement.BottomRight))
    return comcheck_sheets.slots_under(left, top, right, bottom, COLS, ROWS)


others = []
if updating:
    for placed in updating['rows']:
        placed['slot'] = slot_of(placed['image'])
    others = comcheck_sheets.others_on(all_placed, updating)
    for placed in others:
        placed['slots'] = slots_of(placed['image'])
plan = comcheck_sheets.plan_update(updating or comcheck_sheets.NO_SET,
                                   page_count, PAGES_PER_SHEET, others)

# New sheets take the next numbers not in use
new_numbers = comcheck_sheets.free_numbers(
    first_number, plan['new_sheets'], used_numbers) if plan['new_sheets'] \
    else []
problem = None
if new_numbers is None:
    problem = ("The report needs another sheet, and {} does not end in a "
               "number to count up from.".format(updating['sheets'][-1]))
elif new_numbers and tb_id is None:
    problem = ("The report needs another sheet, and {} has no title block to "
               "copy.".format(updating['sheets'][-1]))
elif not updating and new_numbers[0] != first_number:
    problem = "Sheet {} already exists in this project.".format(first_number)
if problem:
    stop("\n\n".join([problem + " Nothing was saved, placed or changed."]
                     + notes))

saved = None
if report:
    try:
        saved = comcheck_files.save_report(
            report['pdf'], values['save_folder'], comcheck_files.report_name(
                datetime.date.today().isoformat(), values['project']['name'],
                values['sections']))
    except comcheck_web.ComcheckError as ex:
        stop("\n\n".join([str(ex), "Nothing was placed or changed."] + notes))
    pdf_path = saved['path']


def image_options(page):
    # ImageTypeOptions cannot be reused, so a fresh one is made for each page.
    if revit_version >= 2021:
        args = Array[System.Object]([pdf_path, False, ImageTypeSource.Import])
    else:
        args = Array[System.Object]([pdf_path])
    options = ctor.Invoke(args)
    options.PageNumber = page
    options.Resolution = RESOLUTION
    return options


def size_image(image, box_w, box_h):
    """Size an image to its page inside a box."""
    img_w, img_h = fit_dimensions(box_w, box_h, PAGE_W, PAGE_H)
    image.Width = img_w
    image.Height = img_h


def swap_page(page):
    """Load the new page into the image already on the sheet."""
    # Read every spot first: reloading a type resizes all of its images.
    spots, types = [], {}
    for row in updating['rows']:
        if row['page'] != page:
            continue
        image = row['image']
        spots.append((image, image.GetLocation(BoxPlacement.TopLeft),
                      image.Width, image.Height))
        types[revit_helpers.eid_int(row['type'].Id)] = row['type']
    for image_type in types.values():
        image_type.ReloadFrom(image_options(page))
    for image, corner, box_w, box_h in spots:
        size_image(image, box_w, box_h)
        image.SetLocation(corner, BoxPlacement.TopLeft)


def add_page(page, sheet, slot):
    col = slot % COLS
    row = slot // COLS
    corner = XYZ(SHEET_ORIGIN_X + col * (CELL_W + GAP_COL),
                 SHEET_ORIGIN_Y - row * (CELL_H + GAP_ROW), 0)
    place_opts = ImagePlacementOptions()
    place_opts.PlacementPoint = BoxPlacement.TopLeft
    place_opts.Location = corner
    image_type = ImageType.Create(doc, image_options(page))
    image = ImageInstance.Create(doc, sheet, image_type.Id, place_opts)
    # Not moved after sizing: the sheet margins were set by eye this way.
    size_image(image, CELL_W * IMAGE_SCALE, CELL_H * IMAGE_SCALE)


unfiled = []    # new sheets with nothing to say which browser folder is theirs


def add_sheet(number):
    """A sheet filed in the browser like the last one of the set, or like its
    neighbor, so electrical sheets land with electrical."""
    if updating:
        source = view_of(updating, updating['sheets'][-1])
    else:
        source = all_sheets.get(comcheck_sheets.neighbor(all_sheets, number))
    sheet = ViewSheet.Create(doc, tb_id)
    sheet.SheetNumber = number
    sheet.Name = source.Name if updating else sheet_name
    comments = sheet.get_Parameter(BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
    if source is None:
        folder = comcheck_sheets.discipline(number)
        if comments and folder:
            comments.Set(folder)
        else:
            unfiled.append(number)
        return sheet
    old = source.get_Parameter(BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
    if comments and old:
        comments.Set(old.AsString() or "")
    fault = revit_helpers.file_like_source_sheet(doc, sheet, source)
    if fault:
        notes.append("Sheet {} could not be filed in the sheet browser: "
                     "{}".format(number, fault))
    return sheet


def write_pages():
    sheets = [view_of(updating, n) for n in updating['sheets']] if updating \
        else []
    for page in plan['swap']:
        swap_page(page)
    # The type goes with its image, or Manage Images keeps the old page.
    gone = {}
    for row in (updating['rows'] if updating else []):
        if row['page'] in plan['remove']:
            gone[revit_helpers.eid_int(row['type'].Id)] = row['type'].Id
    for type_id in gone.values():
        doc.Delete(type_id)
    sheets.extend([add_sheet(number) for number in new_numbers])
    for page, index, slot in plan['add']:
        add_page(page, sheets[index], slot)


# 6. Write it, all or nothing, as one undo
from System.Windows.Input import Cursors, Mouse
Mouse.OverrideCursor = Cursors.Wait
try:
    error = revit_helpers.run_in_transaction(
        doc, "Update COMcheck Pages" if updating else "Place COMcheck Pages",
        write_pages)
finally:
    Mouse.OverrideCursor = None
if error is not None:
    left = comcheck_files.undo_save(saved) if saved else None
    if left:
        notes.append(left)
    stop("\n\n".join(["Revit could not {} the pages, so nothing was changed: "
                      "{}".format("update" if updating else "place", error)]
                     + notes))

if unfiled:
    notes.append("Sheet {} may show under ??? in Revit's Project Browser, "
                 "because this model has no similar sheets to match. This does "
                 "not affect the PDF.".format(", ".join(unfiled)))
if saved:
    notes.append("PDF saved: {}".format(saved['path']))
    # A whole report can also be on another discipline's sheets: keep it then.
    if updating and not any(
            found is not updating
            and found['path'].lower() == updating['path'].lower()
            for found in placed_sets):
        replaced = comcheck_files.remove_old(saved, updating['path'])
        if replaced:
            notes.append(replaced)
if not updating:
    remember(values['sheet_prefix'].strip().upper(),
             values.get('sections') or last_sections)

done = []
if updating:
    done.append("{} page(s) updated on {}.".format(
        len(plan['swap']), ", ".join(updating['sheets'])))
    if plan['add']:
        done.append("{} page(s) added.".format(len(plan['add'])))
    if plan['remove']:
        done.append("{} page(s) no longer in the report were removed.".format(
            len(plan['remove'])))
    if plan['emptied']:
        done.append("No COMcheck pages are left on {}. Delete the sheet if it "
                    "is not needed.".format(", ".join(plan['emptied'])))
if new_numbers:
    done.append("{} new sheet(s): {}.".format(
        len(new_numbers), ", ".join(new_numbers)))
if not updating:
    done.append("{} page(s) placed.".format(page_count))
ui_helpers.rja_alert(TITLE, "\n\n".join([" ".join(done)] + notes))
