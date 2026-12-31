# -*- coding: ascii -*-
# water_perf_run.py
# The Water Performance pipeline. READ ONLY apart from the colored plan copies.
#
#   plan view check -> dialog -> choose RPZ / tee -> pick -> traverse ->
#   split return -> size (in memory, nothing written) -> judge each pipe
#   against the firm table ->
#   copy one plan per floor the piping is on and color it -> print the
#   flagged pipes
#
# Pass/fail is the drawn size against the firm table size. Computed speed is
# shown, and raises a pipe at table size to yellow. See water_performance.py.
#
# IronPython 2.7 / pyRevit

import datetime
import re

from Autodesk.Revit.DB import (
    Color, ElementId, FamilySymbol, FilteredElementCollector,
    OverrideGraphicSettings, SubTransaction, Transaction, ViewDuplicateOption,
    Line, ViewPlan, ViewSheet, XYZ)

import shared_params
import revit_helpers
import water_graph
import water_recirc
import water_sizing_engine
import water_tables
import water_performance
import water_run
import water_drafting
import water_pressure
import water_pump
import water_checks
import water_flagging
import water_system_errors
import hvac_graph
import duct_perf_run
import duct_perf_console
import rja_drafting
import console_report
import ui_helpers

_COLORS = {
    water_performance.GREEN:  Color(0, 200, 0),
    water_performance.YELLOW: Color(255, 215, 0),
    water_performance.RED:    Color(210, 40, 40),
    water_performance.PURPLE: Color(140, 40, 200),
    water_performance.GRAY:   Color(160, 160, 160),
}


def run(doc, uidoc, output, forms):
    """Run the tool. Returns True if it finished."""
    console_report.start_theme(output, ui_helpers.revit_is_dark())
    output.print_md("# Water Performance")

    # Before the dialog and the picks, as Duct Performance does (Colin,
    # 2026-12-30), so a wrong view never costs a filled in dialog.
    view = doc.ActiveView
    if not isinstance(view, ViewPlan) or view.IsTemplate:
        forms.alert("Open a floor plan view first, then run Water "
                    "Performance.", title="Water Performance")
        return False

    settings = ui_helpers.show_water_performance_dialog(
        "Water Performance - 2024 IPC", water_run.project_info(doc, output))
    if settings is None:
        output.print_md("Cancelled. Nothing was changed.")
        return False

    origin, upstream = water_run.pick_origin(
        uidoc, doc, output, forms, title="Water Performance")
    if origin is None:
        return False

    revit_helpers.reset_pipe_diameter_approach()
    graph = water_graph.build_water_network(origin, doc, upstream)
    stop = water_checks.left_out(graph)
    if stop:
        forms.alert(stop, title="Water Performance")
        output.print_md("Stopped. Nothing was changed. " + stop)
        return False

    output.print_md(_start_line(graph))
    if settings.get("pressure_loss") and graph.origin_is_new_pipe:
        output.print_md(
            ":warning: {:.1f} psi is applied at element {}, where the new "
            "piping meets existing. Confirm it is the pressure in the "
            "existing main, not an RPZ outlet pressure.".format(
                float(settings["start_psi"]), graph.origin_id))

    # Same order as Size Water, so the return is out of the supply tree
    # before demand is counted.
    detection = water_graph.detect_return_system_types(graph)
    water_graph.apply_return_system_types(
        graph, detection["detected"] - detection["unconfirmed"])
    return_ids = set(detection["detected"])
    water_run._print_return_detection(output, detection)

    recirc = None
    if return_ids:
        recirc = water_recirc.analyze(
            graph,
            heat_loss_btu_per_100ft=settings["recirc_heat_loss_btu_per_100ft"],
            delta_t_f=settings["recirc_delta_t_f"])

    # In memory only. write_sizes is never called.
    sizing = water_sizing_engine.size_network(
        graph, apply_minimums=True, return_system_type_ids=return_ids,
        recirc=recirc)

    if not sizing["segments"]:
        output.print_md("No pipes were found downstream of the start point. "
                        "Check that the piping is connected to it, then run "
                        "again. Nothing was changed.")
        return False
    if sizing.get("flush_valve_system"):
        output.print_md("The system serves a flush valve fixture: each cold "
                        "water pipe with one downstream uses the flush valve "
                        "column of Table E103.3(3), the others the flush tank "
                        "column.")

    results = {}
    if settings["velocity"]:
        for segment in sizing["segments"]:
            node = graph.nodes.get(segment.element_id)
            if node is None:
                continue
            hot = (segment.is_return or
                   node.system == shared_params.SYSTEM_DOMESTIC_HOT_WATER)
            key = water_tables.SYSTEM_HOT if hot else water_tables.SYSTEM_COLD
            results[segment.element_id] = water_performance.classify(
                segment, key, settings["speed_tolerance"])

    if settings.get("pressure_loss") or settings.get("pump_duty"):
        _read_device_drops(graph)
        _read_levels(doc, graph)
    # Each extra check fails on its own: an error here is printed and the
    # colored view and report the user asked for still get made. It also goes
    # in the System errors, so the sheet never reads as if it had passed.
    failed_checks = []
    pressure = None
    if settings.get("pressure_loss"):
        try:
            pressure = water_pressure.analyze(graph, sizing,
                                              settings["start_psi"])
        except Exception as exc:
            failed_checks.append("Pressure loss failed and is not reported: "
                                 "{}".format(str(exc)))
    pumps = None
    if settings.get("pump_duty") and recirc is not None:
        try:
            pumps = water_pump.duty_points(
                graph, recirc, settings["circuit_setter_psi"],
                settings["pump_safety_factor"])
        except Exception as exc:
            failed_checks.append("The pump duty point failed and is not "
                                 "reported: {}".format(str(exc)))

    # The model checks and the numbered list of problem runs (one row per run,
    # the first pipe of it), then the system errors that can make the
    # results wrong (Colin, 2026-10-26).
    checks = water_checks.check_system(graph, return_ids)
    items = water_flagging.flag_items(graph, results) if results else []
    system_errors = [(water_system_errors.ERROR, text)
                     for text in failed_checks]
    system_errors.extend(water_system_errors.collect(
        graph, sizing, recirc, checks, items, pressure, pumps))

    stamp = datetime.datetime.now().strftime("%Y-%m-%d-%H%M%S")
    # The result first, then the detail, then the views and sheet it made.
    _print_report(output, results, settings["speed_tolerance"], items,
                  system_errors, pressure)
    if pressure is not None:
        _print_pressure(output, pressure, settings["start_psi"])
    if pumps:
        _print_pumps(output, pumps, settings)
    elif settings.get("pump_duty"):
        output.print_md(_no_pump_line(recirc))
    _print_basis(output, results, settings["speed_tolerance"])

    plans = []
    if results:
        fitting_labels = _fitting_labels(graph, results)
        floors, level_of = _floors_or_open_plan(doc, output, view, graph,
                                                results)
        plans = _make_colored_views(doc, output, view, floors, level_of, graph,
                                    results, fitting_labels, stamp, items)
    extra = [t for t in [_pressure_table(pressure, settings["start_psi"])] +
             _pump_tables(pumps, settings) if t]
    wsfu = None
    if settings["wsfu_calcs"]:
        wsfu = (graph, sizing, {
            "date": datetime.date.today().strftime("%Y-%m-%d"),
            "job": settings["job"],
            "job_number": settings["job_number"],
            "by": settings["by"],
        }, recirc)
    _make_sheets(doc, output, view, plans, results, stamp,
                 settings["speed_tolerance"], extra, wsfu, items,
                 system_errors)
    return True


def _start_line(graph):
    """Where the run started and how much it reached, so a wrong pick shows."""
    node = graph.nodes.get(graph.origin_id)
    family = getattr(node, "family_name", "") or "element"
    return ("Start point: **{} {}**. {} fixture(s) and {} water heater(s) "
            "reached. If that is low, the start point is wrong.".format(
                family, graph.origin_id, len(graph.fixture_ids),
                len(graph.heater_ids)))


def _no_pump_line(recirc):
    """Why there is no pump duty point."""
    if recirc is None:
        return ("No hot water return was found, so there is no recirculation "
                "pump duty point.")
    return ("No recirculation pump duty point. See the System errors, or "
            "confirm the hot water return System Type above.")


def _fitting_labels(graph, results):
    """Worst color of the pipes next to each fitting or accessory.

    Walks through other fittings until a pipe is reached, like the duct tool.
    A fitting with no pipe reachable is GRAY.
    """
    adjacency = {}
    for nid, node in graph.nodes.items():
        adjacency.setdefault(nid, set())
        for children in node.children_by_system.values():
            for cid in children:
                adjacency[nid].add(cid)
                adjacency.setdefault(cid, set()).add(nid)

    labels = {}
    for nid, node in graph.nodes.items():
        if node.kind not in (water_graph.KIND_FITTING,
                             water_graph.KIND_ACCESSORY):
            continue
        found = []
        seen = set([nid])
        frontier = [nid]
        while frontier and not found:
            nxt = []
            for cur in frontier:
                for neighbor in adjacency.get(cur, ()):
                    if neighbor in seen:
                        continue
                    seen.add(neighbor)
                    other = graph.nodes.get(neighbor)
                    if other is None:
                        continue
                    if neighbor in results:
                        found.append(results[neighbor].label)
                    elif other.kind in (water_graph.KIND_FITTING,
                                        water_graph.KIND_ACCESSORY):
                        nxt.append(neighbor)
            frontier = nxt
        labels[nid] = (water_performance.worst_label(found)
                       or water_performance.GRAY)
    return labels


def _symbol_names(symbol):
    """(family name, type name) of a FamilySymbol, either one "" when unread.

    Never .Name first: under IronPython it raises on Revit elements (memory
    reference_ironpython_revit_name). BuiltInParameter first, then
    ElementType.FamilyName and the static Element.Name accessor.
    """
    from Autodesk.Revit.DB import BuiltInParameter, Element
    family = ""
    type_name = ""
    try:
        param = symbol.get_Parameter(BuiltInParameter.SYMBOL_FAMILY_NAME_PARAM)
        if param is not None:
            family = param.AsString() or ""
    except Exception:
        family = ""
    if not family:
        try:
            family = symbol.FamilyName or ""
        except Exception:
            family = ""
    try:
        param = symbol.get_Parameter(BuiltInParameter.SYMBOL_NAME_PARAM)
        if param is not None:
            type_name = param.AsString() or ""
    except Exception:
        type_name = ""
    if not type_name:
        try:
            type_name = Element.Name.GetValue(symbol) or ""
        except Exception:
            type_name = ""
    return family, type_name


def _keynote_symbol(doc, output=None):
    """The RJA numbered circle family symbol, or None.

    Every symbol whose names could not be read is counted, and the result is
    printed (Colin, 2026-11-02: no silent failures).
    """
    unread = []
    found = None
    for symbol in FilteredElementCollector(doc).OfClass(
            FamilySymbol).ToElements():
        family, type_name = _symbol_names(symbol)
        if not family:
            unread.append(revit_helpers.eid_int(symbol.Id))
            continue
        if "RJA - Keynote Symbol" in family and (
                "Circle" in family or "Circle" in type_name):
            found = symbol
            break
    if output is not None:
        if unread:
            output.print_md("Keynote symbol search: family name NOT FOUND on "
                            "{} symbol(s), first ids {}.".format(
                                len(unread),
                                ", ".join(str(i) for i in unread[:5])))
        if found is None:
            output.print_md("Keynote symbol 'RJA - Keynote Symbol' (Circle) "
                            "NOT FOUND in the project, so the flagged pipes "
                            "are marked with plain (1) text instead.")
        else:
            output.print_md("Keynote symbol found: element {}.".format(
                revit_helpers.eid_int(found.Id)))
    return found


def _level_plan_text(name, view, sheet):
    """One floor in the console's Plans line."""
    if view is None:
        return "{} (new plan)".format(name or "no level")
    return "{} ({}, {})".format(
        name or "no level", duct_perf_run._view_name(view),
        sheet.SheetNumber if sheet is not None else "not on a sheet")


def _water_plan_key(template_rank, view, system_rect):
    """Sort key for the plumbing plans on one floor. First a plan that shows
    domestic water: RJA has Domestic and Sanitary templates, and a sanitary
    plan would carry circles and no colored pipe. Then the share of the
    floor's piping it covers, so an enlarged restroom plan never beats the
    full floor. Then the domestic template, the open plan's own template, a
    cropped plan, and the oldest view so a tie always falls the same way."""
    dpr = duct_perf_run
    template = view.Document.GetElement(view.ViewTemplateId)
    name = dpr._view_name(template).upper() if template is not None else ""
    domestic = "DOMESTIC" in name or "WATER" in name
    crop = dpr._view_crop_rect(view)
    share = 1.0
    if crop is not None and system_rect is not None:
        area = ((system_rect[2] - system_rect[0]) *
                (system_rect[3] - system_rect[1]))
        if area > 0:
            share = round(dpr._rect_overlap(crop, system_rect) / area, 2)
    return (domestic or template_rank == 2, share, domestic,
            template_rank == 2, crop is not None,
            -revit_helpers.eid_int(view.Id))


def _floor_levels(doc, graph, sheets, active_level):
    """[(int level id, elevation ft, ElementId)] of the levels that count as
    floors: the open plan's, those with a floor plan on a sheet, and those a
    fixture or water heater sits on (a floor whose plan is not on a sheet yet
    is still a floor). Levels at one elevation are one floor, the first kind
    in that order winning."""
    dpr = duct_perf_run
    found = []
    if active_level is not None:
        found.append((0, active_level))
    _levels, sheeted = dpr._plan_levels(sheets)
    found.extend((1, doc.GetElement(lid)) for lid in sheeted.values())
    for node in graph.nodes.values():
        if node.element is None or getattr(node, "kind", None) not in (
                water_graph.KIND_FIXTURE, water_graph.KIND_HEATER):
            continue
        lid = dpr._elem_level_id(node.element)
        level = doc.GetElement(lid) if lid is not None else None
        if level is not None:
            found.append((2, level))
    floors = []
    for _kind, level in sorted(found, key=lambda f: (
            f[0], float(f[1].Elevation), revit_helpers.eid_int(f[1].Id))):
        elevation = float(level.Elevation)
        if all(abs(elevation - other[1]) > dpr.LEVEL_SAME_ELEV_FT
               for other in floors):
            floors.append((revit_helpers.eid_int(level.Id), elevation,
                           level.Id))
    return floors


def _floor_plans(doc, output, active_view, graph, results):
    """One source plan per floor the judged pipes are on (Colin, 2026-12-31).

    A pipe's floor is its Reference Level. A level that is not a floor
    (_floor_levels: a leftover, a ceiling or deck level) counts with the floor
    at its elevation, else the nearest below, and the console says so. The
    open plan covers its own floor; the plan picker shared with Duct
    Performance finds the others.

    Returns (floors, level_of). floors: [(int level id or None, level
    ElementId or None, floor name, source view or None, [pipes on it])],
    lowest first; a None view means a plan has to be made. level_of: pipe id
    -> int level id, None for a pipe whose level could not be read.
    """
    dpr = duct_perf_run
    dpr.bind(doc, output)
    sheets = dpr._sheets_by_view()
    active_level = getattr(active_view, "GenLevel", None)
    active_id = (revit_helpers.eid_int(active_level.Id)
                 if active_level is not None else None)
    known = _floor_levels(doc, graph, sheets, active_level)
    elevations = [(key, elevation) for key, elevation, _lid in known]
    id_of = dict((key, lid) for key, _elevation, lid in known)

    def name_of(lid):
        return dpr._level_name(doc.GetElement(lid))

    level_of = {}
    level_ids = {}
    pipes_on = {}
    drawn_on = {}
    moved = {}
    unread = []
    for eid in results:
        node = graph.nodes.get(eid)
        if node is None or node.element is None:
            continue
        lid = dpr._elem_level_id(node.element)
        if lid is None:
            level_of[eid] = None
            unread.append(eid)
            continue
        key = revit_helpers.eid_int(lid)
        if key not in drawn_on:
            pick = dpr._canon_level_pick(
                float(doc.GetElement(lid).Elevation), elevations)
            drawn_on[key] = key if pick is None else pick
            id_of.setdefault(key, lid)
        pick = drawn_on[key]
        if pick != key:
            moved[key] = moved.get(key, 0) + 1
        level_of[eid] = pick
        level_ids[pick] = id_of[pick]
        pipes_on.setdefault(pick, []).append(node.element)
    for key in sorted(moved):
        output.print_md("{} pipe(s) on level {} are drawn with {}.".format(
            moved[key], name_of(id_of[key]), name_of(id_of[drawn_on[key]])))
    if unread:
        output.print_md(
            ":warning: Reference Level NOT FOUND on {} pipe(s), first ids {}. "
            "They are colored on every plan and marked on the first.".format(
                len(unread), ", ".join(str(i) for i in sorted(unread)[:5])))

    # The whole system on the open plan's floor: that plan only, as before.
    if not level_ids or set(level_ids) == set([active_id]):
        name = dpr._level_name(active_level) if active_level is not None else ""
        return [(active_id, None, name, active_view, [])], level_of

    rects = dict((lid, dpr._crop_box_xy(dpr._elem_box_points(pipes), 0.0))
                 for lid, pipes in pipes_on.items())
    targets, missing = dpr._target_plan_views(
        active_view, level_ids, sheets, rects, "RJA PLUMBING", _water_plan_key)
    found = [(lid, view, sheet) for lid, view, sheet in targets]
    found.extend((lid, None, None) for lid in missing)
    found.sort(key=lambda f: float(doc.GetElement(f[0]).Elevation))
    output.print_md("Plans: **{}**".format(", ".join(
        _level_plan_text(name_of(lid), view, sheet)
        for lid, view, sheet in found)))
    floors = []
    for lid, view, _sheet in found:
        key = revit_helpers.eid_int(lid)
        floors.append((key, lid, name_of(lid), view, pipes_on.get(key, [])))
    return floors, level_of


def _floors_or_open_plan(doc, output, active_view, graph, results):
    """_floor_plans, or the open plan alone when the floors cannot be read, so
    the report, pressure and pump results are never lost to a bad level."""
    try:
        return _floor_plans(doc, output, active_view, graph, results)
    except Exception as exc:
        output.print_md(":warning: The floors could not be read, only the "
                        "open plan is colored: {}".format(str(exc)))
        return [(None, None, "", active_view, [])], {}


def _make_colored_views(doc, output, active_view, floors, level_of, graph,
                        results, fitting_labels, stamp, items=None):
    """Copy each floor's plan and color the whole system in every copy, so a
    riser is colored on each floor that shows it. Numbered circles go on the
    plan of the row's own floor.

    One transaction, one undo. A floor that fails is taken back on its own
    and named, and the others are kept. Returns [(view, floor name)].
    """
    everything = dict((eid, r.label) for eid, r in results.items())
    everything.update(fitting_labels)
    keys = [f[0] for f in floors]
    template = next((f[3] for f in floors if f[3] is not None), active_view)
    made = []

    transaction = Transaction(doc, "RJA Tools - Water Performance")
    transaction.Start()
    try:
        fill_id = hvac_graph.solid_fill_pattern_id(doc)
        symbol = _keynote_symbol(doc, output)
        if symbol is not None and not symbol.IsActive:
            symbol.Activate()
            doc.Regenerate()
        for index, (key, lid, floor, source, pipes) in enumerate(floors):
            # A pipe with no level, or one on a floor with no plan here, is
            # marked on the first plan, so no row loses its circle.
            mine = [i for i in items or []
                    if level_of.get(i.result.element_id) == key or
                    (index == 0 and
                     level_of.get(i.result.element_id) not in keys)]
            name = "Water Performance - {}".format(stamp)
            if len(floors) > 1:
                name = "{} - {}".format(name, floor or key)
            part = SubTransaction(doc)
            part.Start()
            try:
                view = _color_floor(doc, output, source, template, lid, pipes,
                                    name, graph, everything, mine, symbol,
                                    fill_id)
                part.Commit()
                made.append((view, floor))
            except Exception as exc:
                part.RollBack()
                rows = ", ".join(str(i.number) for i in mine)
                output.print_md(
                    ":warning: No colored plan for {}: {}.{}".format(
                        floor or "the open view", str(exc),
                        " Table rows not marked on a plan: {}.".format(rows)
                        if rows else ""))
        if made:
            transaction.Commit()
        else:
            transaction.RollBack()
    except Exception as exc:
        transaction.RollBack()
        output.print_md("Colored plans failed, nothing was added to the "
                        "model: {}".format(str(exc)))
        return []
    return made


def _color_floor(doc, output, source, template, level_id, pipes, name, graph,
                 everything, items, symbol, fill_id):
    """One floor's colored plan. Raises when the plan cannot be made."""
    if source is not None:
        view = doc.GetElement(source.Duplicate(ViewDuplicateOption.Duplicate))
    else:
        view = duct_perf_run._create_level_plan(template, level_id)
        if view is None:
            raise Exception("no plumbing floor plan is on a sheet for this "
                            "floor, and Revit would not make one")
        if not duct_perf_run._crop_to_elements(view, pipes, 5.0):
            output.print_md(":warning: The new plan **{}** could not be "
                            "cropped to its piping. Crop it by hand.".format(
                                name))
    given = rja_drafting._name_view(view, name)
    if given is None:
        given = duct_perf_run._view_name(view)
        output.print_md(":warning: Revit refused the view name {}. The plan "
                        "is **{}**, delete it before the next run.".format(
                            name, given))
    name = given

    colored = 0
    failed = 0
    for eid, label in everything.items():
        node = graph.nodes.get(eid)
        if node is None or node.element is None:
            continue
        color = _COLORS[label]
        ogs = OverrideGraphicSettings()
        ogs.SetProjectionLineColor(color)
        ogs.SetSurfaceForegroundPatternColor(color)
        if fill_id != ElementId.InvalidElementId:
            ogs.SetSurfaceForegroundPatternId(fill_id)
        try:
            view.SetElementOverrides(node.element.Id, ogs)
            colored += 1
        except Exception as exc:
            failed += 1
            output.print_md("Could not color element {}: {}".format(
                eid, str(exc)))

    # Numbered circles on the first pipe of each problem run, so row 3 of the
    # table is circle 3 on its floor's plan. A missing one is always named.
    text_type_id = rja_drafting._text_note_type_id(doc)
    unplaced = []
    as_text = {}
    crop = duct_perf_run._view_crop_rect(view)

    def point_of(element):
        return element.Location.Curve.Evaluate(0.5, True)

    def outside(point):
        return crop is not None and not (
            crop[0] <= point.X <= crop[2] and crop[1] <= point.Y <= crop[3])

    taken = []
    no_leader = []
    crowded = []
    # 0.3 in. on paper between circle centres.
    spacing = MARK_SPACING_IN / 12.0 * float(view.Scale)
    for item in items:
        eid = item.result.element_id
        try:
            curve = graph.nodes[eid].element.Location.Curve
            a, b = curve.GetEndPoint(0), curve.GetEndPoint(1)
            spot = water_flagging.mark_spot((a.X, a.Y), (b.X, b.Y), taken,
                                            spacing, crop)
            if spot is None:
                placed, why = False, "the pipe is outside the plan's crop"
            else:
                (x, y), pipe_point, clear = spot
                placed, why = rja_drafting.place_mark(
                    doc, view, XYZ(x, y, (a.Z + b.Z) / 2.0),
                    str(item.number), symbol, text_type_id)
                if placed:
                    taken.append((x, y))
                    if not clear:
                        crowded.append("{} (pipe {})".format(item.number, eid))
                if placed and pipe_point is not None:
                    trouble = _leader(doc, view, pipe_point, (x, y),
                                      spacing / 2.0)
                    if trouble:
                        no_leader.append("{} (pipe {}): {}".format(
                            item.number, eid, trouble))
        except Exception as exc:
            placed, why = False, str(exc)
        if not placed:
            unplaced.append((str(item.number), eid, why))
        elif why:
            as_text.setdefault(why, []).append(str(item.number))
    if unplaced:
        output.print_md(":warning: " +
                        duct_perf_console.unplaced_text(unplaced, name))
    if no_leader:
        output.print_md("On {} these circles sit beside their pipe without a "
                        "leader line: {}.".format(name, "; ".join(no_leader)))
    if crowded:
        output.print_md("On {} there was no clear spot for these circles, so "
                        "they cover another one: {}.".format(
                            name, ", ".join(crowded)))
    for why, numbers in sorted(as_text.items()):
        output.print_md("Row(s) {} are marked with plain text on {}: {}.".format(
            ", ".join(numbers), name, why))
    hidden = 0
    for pipe in pipes:
        try:
            hidden += 1 if outside(point_of(pipe)) else 0
        except Exception:
            pass      # no curve to test; its color is still set above
    if hidden:
        output.print_md(":warning: {} of {} pipe(s) on this floor are outside "
                        "the crop of {} and do not show on it.".format(
                            hidden, len(pipes), name))
    output.print_md("Created view **{}**. Colored {} element(s), {} "
                    "failed.".format(name, colored, failed))
    return view


MARK_SPACING_IN = 0.3       # closest two circles sit, inches on paper


def _leader(doc, view, pipe_point, center, short):
    """A line from the pipe to a circle moved off it, stopped `short` of the
    circle's centre. Returns None when drawn, else why not. A detail line has
    to lie in the plane of the view: a plan's origin sits on its level (read
    on the bench model's plans, 2026-12-31)."""
    try:
        dx, dy = center[0] - pipe_point[0], center[1] - pipe_point[1]
        length = (dx * dx + dy * dy) ** 0.5
        if length <= short:
            return None
        keep = (length - short) / length
        z = view.Origin.Z
        doc.Create.NewDetailCurve(view, Line.CreateBound(
            XYZ(pipe_point[0], pipe_point[1], z),
            XYZ(pipe_point[0] + dx * keep, pipe_point[1] + dy * keep, z)))
        return None
    except Exception as exc:
        return str(exc) or "Revit refused the line"


def _legend(tolerance):
    """Legend wording, worst first, matching the colors in the plan."""
    return [
        (water_performance.RED,
         "Red - drawn smaller than the firm table size, or load above "
         "the table (size by hand)"),
        (water_performance.YELLOW,
         "Yellow - at table size, computed speed more than {:.0f} percent "
         "over the limit".format(float(tolerance) * 100.0)),
        (water_performance.PURPLE,
         "Purple - drawn larger than the firm table size"),
        (water_performance.GREEN, "Green - at table size"),
        (water_performance.GRAY, "Gray - not judged (see Reason)"),
    ]

def _read_device_drops(graph):
    """Device_Pressure_Drop_PSI from every non-pipe element, instance first,
    then Type, onto node.device_drop_psi for water_pressure."""
    for node in graph.nodes.values():
        if node.kind in (water_graph.KIND_PIPE, water_graph.KIND_FIXTURE,
                         water_graph.KIND_ORIGIN) or node.element is None:
            continue
        value = revit_helpers.get_parameter_value(
            node.element, shared_params.PARAM_DEVICE_PRESSURE_DROP)
        if value is None:
            value = revit_helpers.get_type_parameter_value(
                node.element, shared_params.PARAM_DEVICE_PRESSURE_DROP)
        try:
            node.device_drop_psi = float(value) if value else None
        except (TypeError, ValueError):
            node.device_drop_psi = None


def _read_levels(doc, graph):
    """Level elevation of the start point and every fixture, onto
    node.level_elev_ft, so static head is measured floor to floor."""
    wanted = set(graph.fixture_ids)
    wanted.add(graph.origin_id)
    for nid in wanted:
        node = graph.nodes.get(nid)
        if node is None or node.element is None:
            continue
        try:
            level = doc.GetElement(node.element.LevelId)
            node.level_elev_ft = float(level.Elevation) if level else None
        except Exception:
            node.level_elev_ft = None


def _critical_line(critical):
    return ("Lowest pressure: {} ({} water), {:.1f} psi at the outlet "
            "against a {:.0f} psi minimum.".format(
                critical.fixture_name,
                "hot" if critical.system == water_pressure.HOT else "cold",
                critical.residual_psi, critical.required_psi))


def _print_pressure(output, pressure, start_psi):
    output.print_md("## Pressure at fixture outlets")
    critical = pressure["critical"]
    if critical is not None:
        output.print_md(_critical_line(critical))
    for warning in pressure["warnings"]:
        output.print_md(":warning: " + warning)
    output.print_md(water_pressure.outlet_summary(pressure))
    failing = water_pressure.table_rows(pressure, failing_only=True)
    if failing:
        output.print_table(
            table_data=failing,
            title="Fixture outlets below their minimum, lowest first",
            columns=[c[0] for c in water_pressure.TABLE_COLUMNS])
    notes = sorted(set(n for o in pressure["outlets"] for n in o.notes))
    if notes:
        output.print_md("Not counted or assumed:\n" +
                        "\n".join("- " + n for n in _group_notes(notes)))
    output.print_md(chr(10).join(
        "    " + line for line in water_pressure.basis_lines(start_psi)))


_NOTE_ID = re.compile(r"^(.*?) (\d{5,}): (.*)$")


def _group_notes(notes, show=4):
    """'90 elbow 123: reason' x40 becomes one line: reason, 40 (ids)."""
    groups = {}
    order = []
    plain = []
    for note in notes:
        match = _NOTE_ID.match(note)
        if match is None:
            plain.append(note)
            continue
        key = (match.group(1), match.group(3))
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(match.group(2))
    lines = []
    for key in order:
        ids = groups[key]
        if len(ids) == 1:
            lines.append("{} {}: {}".format(key[0], ids[0], key[1]))
            continue
        text = ", ".join(ids[:show])
        if len(ids) > show:
            text += ", +{} more".format(len(ids) - show)
        lines.append("{} x {}: {} ({})".format(len(ids), key[0], key[1], text))
    return lines + plain


def _pressure_table(pressure, start_psi):
    """The pressure section for the sheet, or None."""
    if pressure is None:
        return None
    notes = list(pressure["warnings"])
    critical = pressure["critical"]
    if critical is not None:
        notes.insert(0, _critical_line(critical))
    notes.insert(0, water_pressure.outlet_summary(pressure))
    notes.extend(_group_notes(sorted(set(
        n for o in pressure["outlets"] if o.required_psi is None
        for n in o.notes))))
    notes.extend(water_pressure.basis_lines(start_psi))
    # Only the outlets that do not pass (Colin, 2026-10-21). With none, the
    # summary line above the basis says so and no table is drawn.
    return ("FIXTURE OUTLETS BELOW MINIMUM PRESSURE - 2024 IPC E103.3, "
            "TABLE 604.3", water_pressure.TABLE_COLUMNS,
            water_pressure.table_rows(pressure, failing_only=True), notes)


PUMP_PRELIMINARY = "PRELIMINARY: verify by hand before selecting a pump."


def _print_pumps(output, pumps, settings):
    output.print_md("## Recirculation pump duty point (preliminary)")
    output.print_md(PUMP_PRELIMINARY)
    output.print_table(
        table_data=water_pump.table_rows(pumps),
        title="Pump duty point",
        columns=[c[0].title() for c in water_pump.TABLE_COLUMNS])
    for p in pumps:
        output.print_md(water_pump.flow_line(p))
        rows, equations = water_pump.head_rows(p)
        if rows:
            output.print_table(
                table_data=rows,
                title="System head, heater {}".format(
                    p.get("heater_id", p["root_id"])),
                columns=[c[0].title() for c in water_pump.HEAD_COLUMNS])
            output.print_md(chr(10).join(
                "    " + line for line in equations))
    notes = sorted(set(n for p in pumps for c in p["circuits"]
                       for n in c["notes"]))
    if notes:
        output.print_md("Not counted:" + chr(10) + chr(10).join(
            "- " + n for n in _group_notes(notes)))


def _pump_tables(pumps, settings):
    """The pump sections for the sheet: the duty point table with its flow
    line, then the system head chart for each heater."""
    if not pumps:
        return []
    notes = [PUMP_PRELIMINARY] + [water_pump.flow_line(p) for p in pumps]
    tables = [("RECIRCULATION PUMP DUTY POINT", water_pump.TABLE_COLUMNS,
               water_pump.table_rows(pumps), notes)]
    for p in pumps:
        rows, equations = water_pump.head_rows(p)
        if rows:
            tables.append(("SYSTEM HEAD, HEATER {}".format(
                p.get("heater_id", p["root_id"])), water_pump.HEAD_COLUMNS,
                rows, equations))
    return tables


def _make_sheets(doc, output, source_view, plans, results, stamp, tolerance,
                 extra_tables, wsfu, items, system_errors):
    """Two sheets per run (Colin, 2026-12-31: the tables cannot fit inside the
    border beside a 1/4 in. plan). "WP-01" carries the colored plans and the
    color legend, "WP-01T" the tables: results, pressure and pump, WSFU
    take-off. Without colored plans only the tables sheet is made; without a
    title block the tables stay in drafting views.

    plans: [(colored view, floor name)], lowest floor first. More than one are
    stacked top to bottom with the floor name above each, as Duct Performance
    does. wsfu: (graph, sizing, header, recirc) or None. source_view: the plan
    the run started from, or None.

    Each sheet fails on its own and says so; the colored plans are already
    committed. Returns [(what, sheet or None, [views on it])] for the parts
    that were made.
    """
    source_sheet = (revit_helpers.sheet_hosting_view(doc, source_view)
                    if source_view is not None else None)
    source = source_sheet.SheetNumber if source_sheet else "no sheet"
    number = water_drafting.next_sheet_number(
        [s.SheetNumber for s in FilteredElementCollector(doc).OfClass(
            ViewSheet)])
    # "12-31 0822", from a stamp like 2026-12-31-082227.
    when = "{} {}".format(stamp[5:10], stamp[11:15])

    def start_sheet(sheet_number, name):
        """(sheet, border), the sheet None when no title block is loaded."""
        sheet = water_drafting.new_sheet(doc, sheet_number, name, source_sheet)
        if sheet is None:
            return None, None
        if sheet.SheetNumber != sheet_number:
            output.print_md("Revit did not take the sheet number {}; the "
                            "sheet is {}.".format(sheet_number,
                                                  sheet.SheetNumber))
        border, read = water_drafting.sheet_border(doc, sheet)
        if not read:
            output.print_md(":warning: The title block of sheet {} could not "
                            "be measured. The layout assumes the RJA 30 x 42 "
                            "block.".format(sheet.SheetNumber))
        err = revit_helpers.file_like_source_sheet(doc, sheet, source_sheet)
        if err:
            output.print_md("Could not file sheet {} in the sheet browser: "
                            "{}".format(sheet.SheetNumber, err))
        return sheet, border

    def plan_sheet():
        sheet, border = start_sheet(
            number, "Water Performance - {} - {}".format(source, when))
        views = [p[0] for p in plans]
        if sheet is None:
            return None, []      # the colored views are named already
        viewports = water_drafting.place_plans(doc, sheet, views)
        if len(viewports) > 1:
            duct_perf_run.bind(doc, output)
            duct_perf_run._layout_level_viewports(
                sheet, [(vp, p[1]) for vp, p in zip(viewports, plans)],
                rja_drafting._text_note_type_id(doc))
        past = water_drafting.past_border(viewports, border)
        if past:
            output.print_md("On sheet {} the plan of {} runs past the border. "
                            "Move it by hand if the sheet is printed.".format(
                                sheet.SheetNumber,
                                ", ".join(plans[i][1] for i in past)))
        legend = water_drafting.build_legend_view(
            doc, "Water Performance Legend - {}".format(stamp),
            [(_COLORS[key], text) for key, text in _legend(tolerance)],
            hvac_graph.solid_fill_pattern_id(doc))
        if legend is None:
            output.print_md(":warning: No drafting view type in the project, "
                            "so sheet {} has no color legend.".format(
                                sheet.SheetNumber))
            return sheet, views
        placed = water_drafting.place_columns(doc, sheet, [legend], border)
        if water_drafting.covers(placed[0], viewports):
            output.print_md("On sheet {} the color legend covers part of a "
                            "plan. Move it by hand.".format(sheet.SheetNumber))
        return sheet, views + [legend]

    def tables_sheet():
        title = ["WATER PERFORMANCE - BASIS 2024 IPC, FIRM WSFU TABLE"]
        flagged = None
        if results:
            title.append(_count_line(results))
            flagged = (water_flagging.COLUMNS,
                       [water_flagging.row_cells(i) for i in items or []],
                       water_flagging.REASON_COLUMN)
        take_off = None
        if wsfu is not None:
            graph, sizing, header, recirc = wsfu
            take_off = (graph, header, sizing, recirc)
        views = water_drafting.build_result_views(
            doc, "Water Performance Tables - {}".format(stamp), title,
            water_system_errors.lines(system_errors or []), flagged,
            extra_tables, take_off)
        if not views:
            raise Exception("no drafting view type in the project")
        sheet, border = start_sheet(
            number + "T",
            "Water Performance Tables - {} - {}".format(source, when))
        if sheet is None:
            return None, views
        viewports = water_drafting.place_columns(doc, sheet, views, border)
        past = water_drafting.past_border(viewports, border)
        if past:
            output.print_md(":warning: {} runs past the border of sheet {}. "
                            "Move or split it by hand.".format(
                                ", ".join(duct_perf_run._view_name(views[i])
                                          for i in past), sheet.SheetNumber))
        return sheet, views

    plans_part, tables_part = "Plan sheet", "Tables sheet"
    jobs = [(plans_part, plan_sheet)] if plans else []
    if results or extra_tables or wsfu is not None or system_errors:
        jobs.append((tables_part, tables_sheet))
    if not jobs:
        output.print_md("Nothing to put on a sheet: the checks ticked gave no "
                        "results. The reasons are above.")
        return []
    lost = ("" if wsfu is None else " The WSFU take-off was not made.")
    made = []
    transaction = Transaction(doc, "RJA Tools - Water Performance Sheets")
    transaction.Start()
    try:
        for what, make in jobs:
            part = SubTransaction(doc)
            part.Start()
            try:
                sheet, views = make()
                if sheet is None and not views:
                    part.RollBack()
                    continue
                part.Commit()
                made.append((what, sheet, views))
            except Exception as exc:
                part.RollBack()
                output.print_md(
                    ":warning: {} failed: {}. The results above still "
                    "stand.{}".format(what, str(exc),
                                      lost if what == tables_part else ""))
        if made:
            transaction.Commit()
        else:
            transaction.RollBack()
    except Exception as exc:
        transaction.RollBack()
        output.print_md(":warning: The sheets failed: {}. The results above "
                        "still stand.{}".format(str(exc), lost))
        return []
    sheets = ["{} **{}**{}".format(
        what, sheet.SheetNumber, " with the WSFU take-off"
        if what == tables_part and wsfu is not None else "")
        for what, sheet, _views in made if sheet is not None]
    if sheets:
        output.print_md("Created: {}.".format(", ".join(sheets)))
    for _what, sheet, views in made:
        if sheet is None:
            output.print_md(
                ":warning: No title block is loaded, so no sheet was made. "
                "The tables are in these drafting views: {}.".format(
                    ", ".join(duct_perf_run._view_name(v) for v in views)))
    if not made and plans:
        output.print_md(":warning: No sheet was made. The colored plans are "
                        "in the Project Browser.")
    return made


def _count_line(results):
    counts = water_performance.summarize(results.values())
    return "Green {}   Yellow {}   Red {}   Purple {}   Gray {}".format(
        counts[water_performance.GREEN], counts[water_performance.YELLOW],
        counts[water_performance.RED], counts[water_performance.PURPLE],
        counts[water_performance.GRAY])


def _print_report(output, results, tolerance, items=None,
                  system_errors=None, pressure=None):
    """The result block: pipe counts and pressure together, so a pressure
    failure is never missed under a clean pipe count, then the system errors
    and the flagged pipes. Prints whichever checks were run."""
    output.print_md("## Result")
    if results:
        _print_counts(output, results)
    if pressure is not None:
        output.print_md("**Pressure:** " +
                        water_pressure.outlet_summary(pressure))
        if pressure["critical"] is not None:
            output.print_md(_critical_line(pressure["critical"]))

    entries = system_errors or []
    output.print_md("## System errors")
    output.print_md(water_system_errors.summary_line(entries))
    if entries:
        output.print_md(chr(10).join(
            "- **{}**: {}".format(sev, text) for sev, text in entries))

    if items:
        output.print_table(
            table_data=[water_flagging.row_cells(i) for i in items],
            title="Pipes needing attention (one row per run of pipe)",
            columns=water_flagging.CONSOLE_COLUMNS)
    elif results:
        output.print_md("Every judged pipe is at table size.")


def _print_basis(output, results, tolerance):
    """The basis of design every water output shall state."""
    lines = (water_performance.basis_lines(tolerance) if results
             else water_tables.basis_of_design_lines())
    output.print_md("## Basis of design")
    output.print_md(chr(10).join("    " + line for line in lines))


def _print_counts(output, results):
    counts = water_performance.summarize(results.values())
    output.print_md(
        "- GREEN (at table size): **{}**\n"
        "- YELLOW (at table size, computed speed over limit): **{}**\n"
        "- RED (drawn smaller than table, or load above it): **{}**\n"
        "- PURPLE (drawn larger than table): **{}**\n"
        "- GRAY (not judged): **{}**".format(
            counts[water_performance.GREEN],
            counts[water_performance.YELLOW],
            counts[water_performance.RED],
            counts[water_performance.PURPLE],
            counts[water_performance.GRAY]))
