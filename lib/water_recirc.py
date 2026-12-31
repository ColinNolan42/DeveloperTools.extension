# -*- coding: ascii -*-
# water_recirc.py
# Hot water recirculation: circuit setter flows and the flow in every return
# pipe.
#
# METHOD (Colin, 2026-10-12, from the firm calc "Template - Circ Size
# Calc.xlsx", tab HOT WATER RECIRC HEAD LOSS):
#
#   BTU/h = effective length / 100 x heat loss per 100 ft
#   gpm   = BTU/h / (500 x temperature drop)      never below 0.5 gpm
#
# Two methods, which can both appear on one system:
#   LOOP    the return that starts after the last hot water fixture.
#   BRANCH  a return picked up at one fixture.
#
# The effective length of either one is its whole return, from the fixture
# all the way back to the water heater, the shared return main included
# (Colin, 2026-12-30). The hot supply is not counted.
#
# A second long recirculation wing counts as its own LOOP, and its flow then
# combines with the others where it joins (Colin, 2026-10-13).
#
# A loop picks up one or more fixtures, a branch only ever one, and several
# loops can run together (Colin, 2026-12-30). So a return behind fixtures piped
# in series, the hot main running through each one, is always a LOOP.
#
# One circuit setter is assumed per return leg (a leg is each place a return
# line starts). Walking back from the farthest leg toward the water heater the
# flows add at every junction, the same way fixture units add on the supply.
# The pipe sizes themselves are chosen in water_sizing_engine.
#
# Pure logic over a WaterGraph that has been through
# water_graph.apply_return_system_types(). No Revit imports.
#
# IronPython 2.7

import shared_params
import water_graph


METHOD_LOOP = "LOOP"
METHOD_BRANCH = "BRANCH"

# BTU/h = 500 x gpm x temperature drop, for water. Taken from the firm tab
# ("BTU=500*GPM*deltaT"), not derived here.
BTUH_PER_GPM_PER_DEGF = 500.0


def heat_loss_gpm(length_ft, heat_loss_btu_per_100ft, delta_t_f):
    """Circulation flow that makes up the heat loss of a length of pipe."""
    btuh = (float(length_ft) / 100.0) * float(heat_loss_btu_per_100ft)
    return btuh / (BTUH_PER_GPM_PER_DEGF * float(delta_t_f))


def analyze(graph,
            heat_loss_btu_per_100ft=shared_params.DEFAULT_RECIRC_HEAT_LOSS_BTU_PER_100FT,
            delta_t_f=shared_params.DEFAULT_RECIRC_DELTA_T_F,
            min_gpm=shared_params.MIN_CIRCUIT_SETTER_GPM):
    """Work out every circuit setter flow and the flow in every return pipe.

    Args:
        graph: a WaterGraph after water_graph.apply_return_system_types().
        heat_loss_btu_per_100ft: pipe heat loss, BTU/h per 100 ft.
        delta_t_f: temperature drop round the loop, degrees F.
        min_gpm: the lowest flow a circuit setter is set to.

    Returns:
        dict with:
          "legs"        list of dicts, one per circuit setter, farthest first:
                        number, method, start_pipe_id, start_element_id,
                        root_id, effective_length_ft, calc_gpm, gpm
          "pipe_gpm"    return pipe id -> accumulated gpm
          "root_gpm"    return line end (heater) id -> total gpm, the pump flow
          "total_gpm"   sum over every return line
          "other_ends"  the runs of a return that splits to several heaters,
                        but for the one it was laid out from: last pipe id ->
                        {heater id: ids from that pipe to the heater, or to
                        the fitting on its cold feed}
          "unrooted_pipe_ids"  return pipes whose end was not found
          "heat_loss_btu_per_100ft", "delta_t_f", "min_gpm"  as used
    """
    if float(heat_loss_btu_per_100ft) <= 0 or float(delta_t_f) <= 0:
        raise ValueError(
            "Heat loss and temperature drop shall both be greater than zero "
            "(got {} and {}).".format(heat_loss_btu_per_100ft, delta_t_f))

    result = {
        "legs": [],
        "pipe_gpm": {},
        "root_gpm": {},
        "total_gpm": 0.0,
        "other_ends": {},
        "return_length_ft": 0.0,
        "unrooted_pipe_ids": list(graph.return_unrooted),
        "heat_loss_btu_per_100ft": float(heat_loss_btu_per_100ft),
        "delta_t_f": float(delta_t_f),
        "min_gpm": float(min_gpm),
    }

    tree = water_graph.TREE_RETURN
    pipes = [node for node in graph.nodes.values()
             if water_graph.is_return_pipe(graph, node) and
             tree in node.parent_by_system]
    if not pipes:
        return result

    # --- where each return line starts -------------------------------------
    upstream = {}       # pipe id -> the return pipes that drain through it
    for pipe in pipes:
        upstream[pipe.element_id] = [
            nid for nid in graph.descendants(pipe.element_id, tree)
            if water_graph.is_return_pipe(graph, graph.nodes[nid])]

    starts = sorted(pid for pid, above in upstream.items() if not above)
    adjacency = graph.hot_joints
    ends = _other_ends(graph, adjacency, starts)
    starts = [pid for pid in starts if pid not in ends]
    result["other_ends"] = dict(
        (pid, _heaters_at(graph, adjacency, pid)) for pid in ends)

    # --- one leg per start --------------------------------------------------
    legs = []
    for start_id in starts:
        run_ft, last_pipe_id, root_id = _run_to_end(graph, start_id)
        # A return that splits to several heaters is measured to the farthest
        # one, whichever it was laid out from.
        line = _line_of(graph, start_id)
        for end_id, end_line in ends.items():
            if end_line == line:
                run_ft = max(run_ft, _run_between(graph, start_id, end_id))
        legs.append({
            "start_pipe_id": start_id,
            "start_element_id": _start_element(graph, adjacency, start_id),
            "root_id": root_id,
            "return_run_ft": run_ft,
            "own_return_run_ft": _own_run(graph, start_id, upstream, starts),
            "last_pipe_id": last_pipe_id,
        })

    # The main LOOP is the longest return run on each line into the heater:
    # the one that starts after the last fixture. Every other leg joins it on
    # the way back. One whose own return run needs more than the circuit
    # setter minimum is a second wing and is a LOOP in its own right. So is
    # one that starts behind fixtures piped in series, however short it is.
    # The rest are BRANCHES, one fixture each. The length is the same for all:
    # the whole return, back to the heater.
    longest = {}
    for leg in legs:
        best = longest.get(leg["last_pipe_id"])
        if best is None or leg["return_run_ft"] > best["return_run_ft"]:
            longest[leg["last_pipe_id"]] = leg

    for leg in legs:
        if longest[leg["last_pipe_id"]] is leg:
            leg["method"] = METHOD_LOOP
        elif (heat_loss_gpm(leg["own_return_run_ft"], heat_loss_btu_per_100ft,
                            delta_t_f) > float(min_gpm) or
              _fixtures_in_series(graph, leg["start_element_id"])):
            leg["method"] = METHOD_LOOP
        else:
            leg["method"] = METHOD_BRANCH
        leg["effective_length_ft"] = leg["return_run_ft"]
        leg["calc_gpm"] = heat_loss_gpm(
            leg["effective_length_ft"], heat_loss_btu_per_100ft, delta_t_f)
        leg["gpm"] = max(float(min_gpm), leg["calc_gpm"])
        # The drop the water really sees at the flow the setter is set to.
        # Equal to the design drop when the calculation governs, smaller when
        # the minimum flow governs.
        leg["heat_loss_btuh"] = (float(leg["effective_length_ft"]) / 100.0 *
                                 float(heat_loss_btu_per_100ft))
        leg["actual_delta_t_f"] = (
            leg["heat_loss_btuh"] / (BTUH_PER_GPM_PER_DEGF * leg["gpm"])
            if leg["gpm"] > 0 else 0.0)

    legs.sort(key=lambda l: (l["method"] != METHOD_LOOP,
                             -l["return_run_ft"], l["start_pipe_id"]))
    for number, leg in enumerate(legs):
        leg["number"] = number + 1

    # --- add the flows up toward the heater ---------------------------------
    gpm_by_start = dict((leg["start_pipe_id"], leg["gpm"]) for leg in legs)
    for pipe in pipes:
        pid = pipe.element_id
        flow = gpm_by_start.get(pid, 0.0)
        for nid in upstream[pid]:
            flow += gpm_by_start.get(nid, 0.0)
        result["pipe_gpm"][pid] = flow

    for leg in legs:
        result["root_gpm"][leg["root_id"]] = (
            result["root_gpm"].get(leg["root_id"], 0.0) + leg["gpm"])

    # --- a return that splits to several heaters after the pump -------------
    # Each heater takes an equal share, the rule for heaters in parallel. A
    # pipe carries the legs that drain into it less the shares that leave
    # past it, whichever way the water runs.
    for line in sorted(set(ends.values())):
        mine = [pid for pid in ends if ends[pid] == line]
        share = (sum(leg["gpm"] for leg in legs
                     if _line_of(graph, leg["start_pipe_id"]) == line) /
                 float(len(mine) + 1))
        for pid in result["pipe_gpm"]:
            past = len([e for e in mine if e == pid or e in upstream[pid]])
            if past:
                result["pipe_gpm"][pid] = max(
                    float(min_gpm),
                    abs(result["pipe_gpm"][pid] - share * past))
    result["total_gpm"] = sum(result["root_gpm"].values())
    result["return_length_ft"] = sum(
        float(pipe.length_feet or 0.0) for pipe in pipes)
    result["legs"] = legs
    return result


def return_paths(graph, recirc, leg, heater_id):
    """The return piping of a leg to one water heater, in flow order: a list
    of id lists, one per run that lands on that heater.

    Every run of the return when none does, or when heater_id is None, so
    nothing hangs on which one it was laid out from.
    """
    start_id = leg["start_pipe_id"]
    to_root = _to_root(graph, start_id)
    runs = [(_heaters_fed(graph, to_root[-1]), to_root)]
    line = _line_of(graph, start_id)
    for end_id, landings in sorted((recirc.get("other_ends") or {}).items()):
        if _line_of(graph, end_id) != line:
            continue
        from_end = _to_root(graph, end_id)
        split = [nid for nid in to_root if nid in set(from_end)][0]
        path = (to_root[:to_root.index(split) + 1] +
                from_end[:from_end.index(split)][::-1])
        for heater, beyond in sorted(landings.items()):
            runs.append((set([heater]), path + beyond))
    return ([path for heaters, path in runs if heater_id in heaters] or
            [path for _heaters, path in runs])


def _other_ends(graph, adjacency, starts):
    """Return pipes that look like the start of a leg but run to another
    water heater: start pipe id -> its return line (_line_of).

    The return is laid out from one end. Where it splits after the pump, the
    runs to the other heaters come out as pipes with nothing upstream. One
    counts only when it reaches a heater, or the cold feed of a heater, and
    shares none with the line's own end. A mixing valve, a cold branch, a
    second tie to the same heater or a tie on the cold main that feeds them
    all is not another heater, and stays a leg at its full flow. So does the
    last one left when nothing else returns on the line.
    """
    ends, real = {}, set()
    for pid in starts:
        _length, _last, root_id = _run_to_end(graph, pid)
        line = _line_of(graph, pid)
        there = set(_heaters_at(graph, adjacency, pid))
        if there and not there & _heaters_fed(graph, root_id):
            ends[pid] = line
        else:
            real.add(line)
    return dict((pid, line) for pid, line in ends.items() if line in real)


def _heaters_at(graph, adjacency, start_pipe_id):
    """The water heaters the far end of a return pipe lands on, through any
    union, valve or pump: heater id -> the ids from the pipe to the heater, or
    to the fitting on its cold feed. Empty when it meets a supply pipe or a
    fixture: that is where a leg starts. A drain or a capped stub is passed
    by."""
    back = graph.nodes[start_pipe_id].parent_by_system.get(
        water_graph.TREE_RETURN)
    heaters, seen, queue = {}, set([start_pipe_id, back]), [start_pipe_id]
    beyond = {start_pipe_id: []}
    while queue:
        current_id = queue.pop(0)
        for nid in adjacency.get(current_id, []):
            if nid in seen or nid not in graph.nodes:
                continue
            seen.add(nid)
            node = graph.nodes[nid]
            if water_graph.is_return_pipe(graph, node):
                continue
            if node.kind == water_graph.KIND_FIXTURE:
                return {}
            if node.kind == water_graph.KIND_PIPE:
                if water_graph.is_supply_pipe(graph, adjacency, nid,
                                              current_id):
                    return {}
                continue
            beyond[nid] = beyond[current_id] + [nid]
            for heater_id in _heaters_fed(graph, nid):
                heaters.setdefault(heater_id, beyond[nid])
            if node.kind != water_graph.KIND_HEATER:
                queue.append(nid)
    return heaters


def _heaters_fed(graph, element_id):
    """The water heaters an element is, or feeds with cold water."""
    cold = shared_params.SYSTEM_DOMESTIC_COLD_WATER
    return set(nid for nid in
               [element_id] + list(graph.descendants(element_id, cold))
               if nid in graph.nodes and
               graph.nodes[nid].kind == water_graph.KIND_HEATER)


def _to_root(graph, start_pipe_id):
    """Ids from a return pipe to the end its line was laid out from."""
    ids = []
    current_id = start_pipe_id
    while current_id is not None and current_id not in ids:
        ids.append(current_id)
        current_id = graph.nodes[current_id].parent_by_system.get(
            water_graph.TREE_RETURN)
    return ids


def _line_of(graph, start_pipe_id):
    """The return line a pipe is on. Two lines landing on the same heater are
    told apart by the element each one lands with."""
    ids = _to_root(graph, start_pipe_id)
    if (len(ids) > 1 and
            graph.nodes[ids[-1]].kind == water_graph.KIND_HEATER):
        return ids[-2]
    return ids[-1]


def _run_between(graph, pipe_id, other_id):
    """Return pipe length from one return pipe to another, both included."""
    one, two = _to_root(graph, pipe_id), _to_root(graph, other_id)
    shared = set(one) & set(two)
    ids = ([nid for nid in one if nid not in shared] +
           [nid for nid in two if nid not in shared])
    return sum(float(graph.nodes[nid].length_feet or 0.0) for nid in ids
               if water_graph.is_return_pipe(graph, graph.nodes[nid]))


def _own_run(graph, start_pipe_id, upstream, starts):
    """Return pipe length that belongs to one leg alone.

    From the leg's start toward the heater, up to the first pipe that another
    leg also drains through. That is where the leg joins the rest.
    """
    tree = water_graph.TREE_RETURN
    start_set = set(starts)
    length = 0.0
    current_id = start_pipe_id
    seen = set()
    while current_id is not None and current_id not in seen:
        seen.add(current_id)
        node = graph.nodes[current_id]
        if water_graph.is_return_pipe(graph, node):
            through = [s for s in upstream.get(current_id, [])
                       if s in start_set]
            if current_id in start_set:
                through.append(current_id)
            if len(through) > 1:
                break
            length += float(node.length_feet or 0.0)
        current_id = node.parent_by_system.get(tree)
    return length


def _run_to_end(graph, start_pipe_id):
    """Return pipe length from a leg's start to where the return ends.

    Returns (length in feet, the last return pipe before the end, end id).
    """
    tree = water_graph.TREE_RETURN
    length = 0.0
    last_pipe_id = start_pipe_id
    current_id = start_pipe_id
    seen = set()
    while current_id is not None and current_id not in seen:
        seen.add(current_id)
        node = graph.nodes[current_id]
        if water_graph.is_return_pipe(graph, node):
            length += float(node.length_feet or 0.0)
            last_pipe_id = current_id
        parent_id = node.parent_by_system.get(tree)
        if parent_id is None:
            return length, last_pipe_id, current_id
        current_id = parent_id
    return length, last_pipe_id, current_id


def _start_element(graph, adjacency, start_pipe_id):
    """The supply-side element a return leg is picked up from.

    Either the fixture the return connects to, or the fitting at the end of
    the hot main. Found by stepping from the start pipe, through any valve or
    fitting on it, to the first element that sits on the hot supply tree.
    """
    hot = shared_params.SYSTEM_DOMESTIC_HOT_WATER
    tree = water_graph.TREE_RETURN

    candidates = [start_pipe_id]
    for nid in graph.descendants(start_pipe_id, tree):
        if graph.nodes[nid].kind != water_graph.KIND_PIPE:
            candidates.append(nid)

    for candidate_id in candidates:
        if (candidate_id != start_pipe_id and
                hot in graph.nodes[candidate_id].parent_by_system):
            return candidate_id
        toward_heater = graph.nodes[candidate_id].parent_by_system.get(tree)
        for neighbour_id in adjacency.get(candidate_id, []):
            if neighbour_id in candidates or neighbour_id == toward_heater:
                continue
            neighbour = graph.nodes[neighbour_id]
            if water_graph.is_return_pipe(graph, neighbour):
                continue
            if hot in neighbour.parent_by_system:
                return neighbour_id
    return None


def _fixtures_in_series(graph, start_element_id):
    """True when the hot supply runs through another fixture on its way to the
    one this return starts at."""
    if start_element_id is None:
        return False
    hot = shared_params.SYSTEM_DOMESTIC_HOT_WATER
    seen = set([start_element_id])
    current_id = graph.nodes[start_element_id].parent_by_system.get(hot)
    while current_id in graph.nodes and current_id not in seen:
        seen.add(current_id)
        node = graph.nodes[current_id]
        if node.kind == water_graph.KIND_FIXTURE:
            return True
        if node.kind == water_graph.KIND_HEATER:
            return False
        current_id = node.parent_by_system.get(hot)
    return False


