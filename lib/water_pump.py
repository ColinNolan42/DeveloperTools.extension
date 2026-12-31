# -*- coding: ascii -*-
# water_pump.py
# Hot water recirculation pump duty point: flow and head.
#
#   Flow  the circuit setter flows added up at each water heater, exactly as
#         water_recirc.analyze works them out (the firm circ size calc).
#   Head  the friction round the worst circuit (the index circuit): out of the
#         heater along the hot supply to where the return leg starts, then
#         back along the return to the same heater, on its own run where the
#         return splits to several. Each pipe is priced at the
#         circulation flow it carries with no fixture drawing: a supply pipe
#         carries the flow of every leg beyond it, a return pipe its
#         accumulated return flow. Fittings and valves by Table E103.3(6),
#         the circuit setter as a design pressure drop, devices by
#         Device_Pressure_Drop_PSI. Friction and fittings use the same
#         Darcy-Weisbach basis as the pressure loss check (water_pressure).
#   Then a safety factor on the head.
#
# A duty point, not a pump selection: the model is picked from a pump curve.
#
# Pure logic, no Revit. IronPython 2.7

import shared_params
import water_graph
import water_performance
import water_pressure
import water_recirc

HOT = shared_params.SYSTEM_DOMESTIC_HOT_WATER
FT_PER_PSI = 2.31

# Firm defaults (Colin, 2026-10-20). Both are dialog inputs and are printed
# in the basis.
DEFAULT_CIRCUIT_SETTER_PSI = 1.0
DEFAULT_SAFETY_FACTOR = 0.10


def duty_points(graph, recirc, circuit_setter_psi=DEFAULT_CIRCUIT_SETTER_PSI,
                safety_factor=DEFAULT_SAFETY_FACTOR):
    """Pump flow and head at each water heater with a return.

    Args:
        graph: WaterGraph after apply_return_system_types.
        recirc: what water_recirc.analyze returned.
        circuit_setter_psi: design drop across one circuit setter.
        safety_factor: fraction added to the index circuit head.

    Returns:
        list of dicts, one per return end (heater): root_id, gpm, head_ft,
        head_psi (before the safety factor), index_leg (number), circuits
        (list of per leg dicts: number, method, supply_psi, return_psi,
        fitting_psi, setter_psi, device_psi, total_psi, notes, left_out
        (the notes for what counts as 0 psi) and unpriced (ids of pipes and
        fittings with no table value)).
    """
    if recirc is None or not recirc.get("legs"):
        return []

    legs = recirc["legs"]
    # A leg can run through any water heater in parallel. Every one is tried
    # as its own circuit, its supply with all the legs on it and its own run
    # of the return, and the worst is kept, so the head does not depend on
    # which heater the walk found first.
    paths = {}               # heater -> {leg number: path}
    for leg in legs:
        start = leg["start_element_id"]
        for heater in water_graph.supplying_heaters(graph, start) or [None]:
            paths.setdefault(heater, {})[leg["number"]] = (
                None if heater is None else
                water_graph.hot_path(graph, start, heater))

    circuits = {}
    # leg number -> what was found on every circuit tried
    notes, left_out, unpriced = {}, {}, {}
    for heater in sorted(paths, key=lambda h: h or 0):
        # No-draw flow in each supply pipe: every leg whose path uses it.
        supply_gpm = {}
        for leg in legs:
            for nid in paths[heater].get(leg["number"]) or []:
                node = graph.nodes.get(nid)
                if node is not None and node.kind == water_graph.KIND_PIPE:
                    supply_gpm[nid] = supply_gpm.get(nid, 0.0) + leg["gpm"]
        for leg in legs:
            number = leg["number"]
            if number not in paths[heater]:
                continue
            for ret_path in water_recirc.return_paths(graph, recirc, leg,
                                                      heater):
                circuit = _circuit(graph, leg, paths[heater][number],
                                   supply_gpm, ret_path, recirc["pipe_gpm"],
                                   circuit_setter_psi)
                circuit["heater_id"] = heater
                circuit["parallel"] = len(
                    [h for h in paths if number in paths[h]]) > 1
                for key, found in (("notes", notes), ("left_out", left_out),
                                   ("unpriced", unpriced)):
                    known = found.setdefault(number, [])
                    known.extend(n for n in circuit[key] if n not in known)
                    circuit[key] = known
                best = circuits.get(number)
                if best is None or (circuit["total_psi"] >
                                    best["total_psi"] + 1e-9):
                    circuits[number] = circuit

    for leg in legs:
        for heater in water_graph.untraced_heaters(graph,
                                                   leg["start_element_id"]):
            text = ("Pump head: the hot piping of parallel water heater {} "
                    "could not be followed, not checked".format(heater))
            for found in (notes, left_out):
                if text not in found[leg["number"]]:
                    found[leg["number"]].append(text)

    points = []
    one_return = len(recirc["root_gpm"]) == 1
    for root_id, gpm in sorted(recirc["root_gpm"].items()):
        mine = [circuits[l["number"]] for l in legs if l["root_id"] == root_id]
        if not mine:
            continue
        index = max(mine, key=lambda c: c["total_psi"])
        head_psi = index["total_psi"]
        points.append({
            "root_id": root_id,
            # With several returns a row is named for the heater its return
            # ends at; governing_line says which heater set the head.
            "heater_id": (index["heater_id"]
                          if one_return and index["heater_id"] is not None and
                          (index["parallel"] or recirc.get("other_ends"))
                          else _heater_for(graph, root_id)),
            "supply_heater_id": (index["heater_id"] if index["parallel"]
                                 else None),
            "safety_factor": float(safety_factor),
            "gpm": float(gpm),
            "head_psi": head_psi,
            "head_ft": head_psi * FT_PER_PSI * (1.0 + float(safety_factor)),
            "index_leg": index["number"],
            "circuits": sorted(mine, key=lambda c: -c["total_psi"]),
        })
    return points


def _circuit(graph, leg, supply_path, supply_gpm, ret_path, return_gpm,
             circuit_setter_psi):
    out = {"number": leg["number"], "method": leg["method"],
           "supply_psi": 0.0, "return_psi": 0.0, "fitting_psi": 0.0,
           "setter_psi": float(circuit_setter_psi), "device_psi": 0.0,
           "total_psi": 0.0, "length_ft": 0.0, "notes": [],
           "supply_ft": 0.0, "return_ft": 0.0, "device_qty": 0,
           "fittings": {}, "left_out": [], "unpriced": []}

    def leave_out(text):
        for key in ("notes", "left_out"):
            if text not in out[key]:
                out[key].append(text)

    if supply_path is None:
        out["notes"].append("supply path to the heater not found, supply "
                            "side not counted")
        supply_path = []

    # The leg's own circuit setter, the one nearest its start, is setter_psi.
    # Any other on the way is a device like the rest. So is any equipment that
    # looks like a pump, but for the pump itself.
    around = [graph.nodes[nid] for nid in
              list(ret_path) + list(supply_path)[::-1] if nid in graph.nodes]
    own_setter = ([n for n in around
                   if water_pressure.is_circuit_setter(n)] + [None])[0]
    pumps = [n for n in around if n.kind == water_graph.KIND_PUMP]
    pumps.sort(key=lambda n: 1 if getattr(n, "device_drop_psi", None) else 0)
    pump = ([n for n in pumps if water_pressure.is_named_pump(n)] + pumps +
            [None])[0]

    for path, flows, key in ((supply_path, supply_gpm, "supply_psi"),
                             (ret_path, return_gpm, "return_psi")):
        rates = {}
        for nid in path:
            node = graph.nodes.get(nid)
            if node is None or node.kind != water_graph.KIND_PIPE:
                continue
            rate = water_pressure.friction_psi_per_100ft(
                flows.get(nid, 0.0),
                water_performance.inside_diameter_in(node.diameter_inches))
            if rate is None:
                out["notes"].append("pipe {} size not tabulated, not "
                                    "priced".format(nid))
                out["unpriced"].append(nid)
                rate = 0.0
            rates[nid] = rate
            out[key] += node.length_feet * rate / 100.0
            out["length_ft"] += node.length_feet
            out[key.replace("_psi", "_ft")] += node.length_feet

        for i, nid in enumerate(path):
            node = graph.nodes.get(nid)
            if (node is None or node is own_setter or
                    node.kind == water_graph.KIND_PIPE):
                continue
            if node.kind == water_graph.KIND_HEATER and key != "supply_psi":
                continue        # where the return ends, charged on the supply
            prev_id = path[i - 1] if i > 0 else None
            next_id = path[i + 1] if i + 1 < len(path) else None
            drop = getattr(node, "device_drop_psi", None)
            if drop:
                out["device_psi"] += float(drop)
                out["device_qty"] += 1
                continue
            if node is pump:
                continue
            note = ""
            if node.kind == water_graph.KIND_FITTING:
                kind, size, note = water_pressure.classify_fitting(
                    node, prev_id, next_id)
            elif node.kind == water_graph.KIND_ACCESSORY:
                kind = water_pressure.valve_kind(node)
                size = water_pressure._first_size(node)
                if kind is None:
                    leave_out(water_pressure.no_drop_note(node))
                    continue
            elif node.kind == water_graph.KIND_FIXTURE:
                kind, size = "tee_run", water_pressure._first_size(node)
            else:
                leave_out(water_pressure.no_drop_note(node))
                continue
            rate = rates.get(next_id, rates.get(prev_id))
            if rate is None:
                # Beside the pump or a valve rather than a pipe: price it at
                # the nearest pipe's friction rate along the path.
                rate = _nearest_rate(path, rates, i)
            length, why = water_pressure.equivalent_length_ft(kind, size)
            for text in (note, why):
                if text:
                    out["notes"].append("{} {}: {}".format(
                        water_pressure.FITTING_LABELS.get(kind, kind), nid,
                        text))
            if why:
                out["unpriced"].append(nid)
            out["fitting_psi"] += length * rate / 100.0
            out["length_ft"] += length
            entry = out["fittings"].setdefault(
                kind, {"qty": 0, "length_ft": 0.0, "psi": 0.0})
            entry["qty"] += 1
            entry["length_ft"] += length
            entry["psi"] += length * rate / 100.0

    out["total_psi"] = (out["supply_psi"] + out["return_psi"] +
                        out["fitting_psi"] + out["setter_psi"] +
                        out["device_psi"])
    return out


def _nearest_rate(path, rates, index):
    """Friction rate of the pipe nearest to path[index], or 0."""
    for step in range(1, len(path)):
        for j in (index - step, index + step):
            if 0 <= j < len(path) and path[j] in rates:
                return rates[path[j]]
    return 0.0


def _heater_for(graph, root_id):
    """The water heater a return line ends at.

    The end of the return tree is usually the transition or fitting on the
    heater's cold inlet, not the heater itself, so look a few joints out.
    """
    if graph.nodes.get(root_id) is None:
        return root_id
    cold = shared_params.SYSTEM_DOMESTIC_COLD_WATER
    # The return ties into the heater's cold supply, so follow the cold water
    # joints (often a tee and several pipes and elbows) to the nearest heater.
    # A fixture is never crossed, it would lead to the hot side.
    seen = set([root_id])
    frontier = [root_id]
    while frontier:
        following = []
        for nid in frontier:
            current = graph.nodes.get(nid)
            if current is None:
                continue
            if current.kind == water_graph.KIND_HEATER:
                return nid
            if current.kind == water_graph.KIND_FIXTURE:
                continue
            for c in current.connectors or []:
                if c.get("system_type") not in (cold, None):
                    continue
                other = c.get("connected_element_id")
                if other is not None and other not in seen:
                    seen.add(other)
                    following.append(other)
        frontier = following
    return root_id


TABLE_COLUMNS = [("HEATER", 0.090), ("PUMP GPM", 0.075),
                 ("HEAD FT", 0.070), ("INDEX LEG", 0.080)]

# The system head chart: every item the pump has to overcome.
HEAD_COLUMNS = [("SYSTEM HEAD ITEM", 0.200), ("QTY", 0.050),
                ("EQ. LENGTH FT", 0.110), ("VALUE", 0.080)]

SIGMA = u"\u03a3"

_FITTING_ORDER = ("elbow_90", "elbow_45", "tee_run", "tee_branch",
                  "coupling")
_FITTING_NAMES = {
    "elbow_90": "90 degree elbows", "elbow_45": "45 degree elbows",
    "tee_run": "Tees, run", "tee_branch": "Tees, branch",
    "coupling": "Transitions and couplings",
}


def table_rows(points):
    rows = []
    for p in points:
        rows.append([str(p.get("heater_id", p["root_id"])),
                     "{:.1f}".format(p["gpm"]),
                     "{:.1f}".format(p["head_ft"]), str(p["index_leg"])])
    return rows


def index_circuit(point):
    """The circuit that sets the head."""
    for circuit in point["circuits"]:
        if circuit["number"] == point["index_leg"]:
            return circuit
    return point["circuits"][0] if point["circuits"] else None


def head_rows(point):
    """The system head chart for one heater.

    Returns (rows, equation). Rows follow HEAD_COLUMNS; the equation is the
    line printed under the chart.
    """
    circuit = index_circuit(point)
    if circuit is None:
        return [], ""
    rows = [
        ["Supply pipe friction", "", "{:.1f}".format(circuit["supply_ft"]),
         "{:.2f} psi".format(circuit["supply_psi"])],
        ["Return pipe friction", "", "{:.1f}".format(circuit["return_ft"]),
         "{:.2f} psi".format(circuit["return_psi"])],
    ]
    kinds = list(_FITTING_ORDER) + sorted(
        k for k in circuit["fittings"] if k not in _FITTING_ORDER)
    for kind in kinds:
        entry = circuit["fittings"].get(kind)
        if not entry:
            continue
        name = _FITTING_NAMES.get(
            kind, water_pressure.FITTING_LABELS.get(kind, kind).capitalize())
        rows.append([name, str(entry["qty"]),
                     "{:.1f}".format(entry["length_ft"]),
                     "{:.2f} psi".format(entry["psi"])])
    rows.append(["Circuit setter", "1", "",
                 "{:.2f} psi".format(circuit["setter_psi"])])
    if circuit["device_psi"]:
        rows.append(["Devices", str(circuit["device_qty"]), "",
                     "{:.2f} psi".format(circuit["device_psi"])])
    rows.append(["TOTAL", "", "",
                 "{:.2f} psi".format(circuit["total_psi"])])
    factor = 1.0 + float(point.get("safety_factor", 0.0))
    rows.append(["PUMP HEAD", "", "",
                 "{:.1f} ft".format(point["head_ft"])])
    return rows, head_equations(point)


def head_equations(point):
    """The equations behind the chart, in the order they are used."""
    circuit = index_circuit(point)
    total = circuit["total_psi"] if circuit else 0.0
    factor = 1.0 + float(point.get("safety_factor", 0.0))
    return [
        "1. V (fps) = gpm / ({:.4f} x ID^2), ID in inches".format(
            water_performance.GPM_PER_FPS_IN2),
        "2. Re = V x D / nu, nu = {:.3e} ft2/s (water at {:.0f} F)".format(
            water_pressure.KINEMATIC_VISCOSITY_FT2_S,
            water_pressure.WATER_TEMP_F),
        "3. f = 0.25 / [log10(e / (3.7 D) + 5.74 / Re^0.9)]^2, "
        "e = {} ft".format(water_pressure.ROUGHNESS_FT),
        "4. psi/100 ft = f / D x V^2 / (2 g) x 100 x {:.3f}".format(
            water_pressure.PSI_PER_FT_HEAD),
        "5. Pipe psi = length ft x psi/100 ft / 100",
        "6. Fitting psi = equivalent length ft (Table E103.3(6)) x psi/100 ft "
        "/ 100",
        "7. Total psi = pipe friction + fittings + circuit setter + devices",
        "8. Head ft = {:.2f} ft/psi x total psi x (1 + safety factor) = "
        "{:.2f} x {:.3f} x {:.2f} = {:.1f} ft".format(
            FT_PER_PSI, FT_PER_PSI, total, factor, point["head_ft"]),
    ]


DUTY_POINT_NOTE = ("Duty point, not a pump selection. Choose the pump from "
                   "its curve.")


def flow_line(point):
    """The pump flow as the sum of its circuit setter flows."""
    return (u"Pump duty point: flow = " + SIGMA + u" circuit setter flow = "
            u"{:.1f} gpm".format(float(point["gpm"])))


def governing_line(point):
    """Which of several parallel heaters set the head, or None."""
    if point.get("supply_heater_id") is None:
        return None
    return ("Water heaters are in parallel. The head is taken through the "
            "worst one, {}.".format(point["supply_heater_id"]))


def basis_lines(circuit_setter_psi, safety_factor):
    return [
        u"Flow = " + SIGMA + u" circuit setter flow at the heater.",
        "Head = {:.2f} ft/psi x (pipe friction + fittings + {:.2f} psi "
        "circuit setter + devices) x (1 + {:.2f}).".format(
            FT_PER_PSI, float(circuit_setter_psi), float(safety_factor)),
        DUTY_POINT_NOTE,
    ]
