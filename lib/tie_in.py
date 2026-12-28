# -*- coding: ascii -*-
# tie_in.py
# Starting a sizing run at the first NEW pipe on an existing building, instead
# of at a gas meter or an RPZ. Shared by the gas and domestic water tools.
#
# Colin, 2026-10-13: on an existing building the meter or the RPZ is often
# existing and not modeled, so there is nothing to pick. The designer picks
# the new construction pipe that connects to existing. Check both sides of
# that pipe: the side that goes to existing is upstream, the side that goes
# to new construction is downstream. The existing piping is usually not
# modeled at all, so an open or capped end counts as the existing side too.
#
# pick_upstream_end() is pure and tested in CPython. The model read around it
# (phases, caps) needs a live Revit run to prove.
#
# IronPython 2.7

import shared_params
import revit_helpers


# What the far side of one connector on the picked pipe turned out to be.
END_OPEN     = "open"        # nothing connected: existing piping not modeled
END_EXISTING = "existing"    # connected to an element from another phase
END_CAP      = "cap"         # connected to a one-connector fitting
END_NEW      = "new"         # connected to new construction
END_TEE_ON_EXISTING = "tee_on_existing"   # a new phase tee Revit placed on a
                                          # modeled existing main (n=27)
END_REDUCER_ON_EXISTING = "reducer_on_existing"  # a new phase reducer Revit
                                          # placed against existing pipe when
                                          # the first new pipe was resized
                                          # (Colin, 2026-12-07, G17-B rerun)


def pick_upstream_end(ends):
    """Decide which end of a picked new pipe faces the existing piping.

    Args:
        ends: list of dicts with "connector_index" and "kind" (one of the
            END_ constants), one per connector considered on the pipe.

    Returns:
        dict with "status" ("ok", "no_upstream" or "ambiguous"),
        "connector_index" (when ok) and "reason", a clause for the user.
    """
    upstream = [e for e in ends if e["kind"] != END_NEW]
    if len(upstream) == 1:
        kind = upstream[0]["kind"]
        if kind == END_EXISTING:
            reason = "it connects to existing phase piping"
        elif kind == END_CAP:
            reason = "it is capped, the existing piping is not modeled"
        elif kind == END_TEE_ON_EXISTING:
            reason = ("it joins a new tee on the existing main (every other "
                      "connection of that tee is existing phase or open)")
        elif kind == END_REDUCER_ON_EXISTING:
            reason = ("it joins a new reducer whose other side is existing "
                      "phase piping")
        else:
            reason = "it is open, the existing piping is not modeled"
        return {"status": "ok",
                "connector_index": upstream[0]["connector_index"],
                "connector_id": upstream[0].get("connector_id"),
                "reason": reason}
    if not upstream:
        return {"status": "no_upstream",
                "reason": "every end of this pipe connects to new "
                          "construction, so neither is the existing side"}
    return {"status": "ambiguous",
            "reason": "more than one end of this pipe is open, capped or "
                      "connected to existing piping, so the upstream side "
                      "cannot be told from the downstream side"}


def resolve_new_pipe_upstream(pipe, doc, system=None):
    """Read a picked pipe's ends from the model and pick the upstream one.

    Args:
        pipe: the picked Revit Pipe.
        doc: the active Revit Document.
        system: a Connector.PipeSystemType name to restrict the connectors
            to (water passes Domestic Cold Water). None considers every
            connector, which is what gas needs.

    Returns:
        what pick_upstream_end() returns, plus:
          "ends"                     the classified connectors
          "upstream_xyz"             [x, y, z] of the upstream connector
          "upstream_neighbour_id"    element on the existing side, or None
          "downstream_neighbour_ids" elements on the new construction side
    """
    pipe_phase = revit_helpers.get_created_phase_id(pipe)

    ends = []
    for c in revit_helpers.get_connectors(pipe):
        if system is not None and c.get("system_type") != system:
            continue
        kind = END_NEW
        neighbour_id = c.get("connected_element_id")
        if not c.get("is_connected") or neighbour_id is None:
            kind = END_OPEN
            neighbour_id = None
        else:
            neighbour = revit_helpers.get_element_by_id(doc, neighbour_id)
            if neighbour is None:
                kind = END_OPEN
                neighbour_id = None
            else:
                phase = revit_helpers.get_created_phase_id(neighbour)
                if (pipe_phase is not None and phase is not None and
                        phase != pipe_phase):
                    kind = END_EXISTING
                elif _is_cap(neighbour):
                    kind = END_CAP
                elif _is_tee_on_existing(neighbour, pipe, pipe_phase, doc):
                    kind = END_TEE_ON_EXISTING
                elif _is_reducer_on_existing(neighbour, pipe, pipe_phase,
                                             doc):
                    kind = END_REDUCER_ON_EXISTING
        ends.append({"connector_index": c.get("connector_index"),
                     "connector_id": c.get("connector_id"),
                     "kind": kind,
                     "neighbour_id": neighbour_id,
                     "origin_xyz": c.get("origin_xyz")})

    result = pick_upstream_end(ends)
    result["ends"] = ends
    result["upstream_xyz"] = None
    result["upstream_neighbour_id"] = None
    result["downstream_neighbour_ids"] = []
    if result["status"] == "ok":
        for end in ends:
            if end["connector_index"] == result["connector_index"]:
                result["upstream_xyz"] = end["origin_xyz"]
                result["upstream_neighbour_id"] = end["neighbour_id"]
            elif end["neighbour_id"] is not None:
                result["downstream_neighbour_ids"].append(end["neighbour_id"])
    return result


GAS_START_HINT = ("Pick the gas meter, or the first new gas pipe at the "
                  "connection to existing.")


def check_gas_start(element, doc, pipe_only=False):
    """The one check of a gas start pick, for Size Gas, One-Line and
    Diagnose (Colin, 2026-11-20). A pipe is checked as the first new pipe at
    an existing building (pipe_graph.check_gas_pipe, then
    resolve_new_pipe_upstream); anything else as the gas meter
    (revit_helpers.validate_selected_element).

    Args:
        element: the picked element.
        doc: the active Document.
        pipe_only: True with Connect into Existing: only a pipe is taken.

    Returns:
        dict with "ok" (bool), "kind" ("meter" or "tie_in", None when the
        pick is refused before it is read), "upstream" (for a pipe, what
        resolve_new_pipe_upstream returned; pass it to build_network),
        "gas_check" (for a pipe, what check_gas_pipe returned) and
        "message": why not, or what passed. The caller adds its own
        "Nothing was changed" line.
    """
    import pipe_graph     # pipe_graph imports tie_in: imported here
    is_pipe = revit_helpers.is_pipe(element)
    eid = revit_helpers._safe_eid(element)
    if pipe_only and not is_pipe:
        message = ("Connect into Existing was chosen, so the pick shall be "
                   "the first new gas pipe at the connection to existing, "
                   "not the gas meter or other equipment. Pick that pipe, or "
                   "choose New Construction to start at the meter.")
        revit_helpers._log_entry("WARNING", "check_gas_start", eid, message)
        return {"ok": False, "kind": None, "upstream": None,
                "gas_check": None, "message": message}
    if is_pipe:
        gas_check = pipe_graph.check_gas_pipe(element)
        if not gas_check.get("ok"):
            message = "This is not a gas pipe: {}.\n\n{}".format(
                gas_check.get("reason", "unknown"), GAS_START_HINT)
            revit_helpers._log_entry("WARNING", "check_gas_start", eid,
                                     message)
            return {"ok": False, "kind": "tie_in", "upstream": None,
                    "gas_check": gas_check, "message": message}
        upstream = resolve_new_pipe_upstream(element, doc)
        if upstream.get("status") != "ok":
            message = ("Could not tell which end of the picked pipe connects "
                       "to the existing gas piping: {}.\n\nPick the first new "
                       "gas pipe, the one with one end at the existing "
                       "connection (open, capped, or joined to existing "
                       "phase piping) and the other end on new "
                       "construction.".format(
                           upstream.get("reason", "unknown")))
            revit_helpers._log_entry("WARNING", "check_gas_start", eid,
                                     message)
            return {"ok": False, "kind": "tie_in", "upstream": upstream,
                    "gas_check": gas_check, "message": message}
        message = ("New gas piping connection. Upstream end found because "
                   "{}.".format(upstream.get("reason", "")))
        revit_helpers._log_entry("INFO", "check_gas_start", eid, message)
        return {"ok": True, "kind": "tie_in", "upstream": upstream,
                "gas_check": gas_check, "message": message}
    validation = revit_helpers.validate_selected_element(element)
    if not validation.get("is_valid"):
        message = "{}\n\n{}".format(GAS_START_HINT,
                                    validation.get("reason", ""))
        revit_helpers._log_entry("WARNING", "check_gas_start", eid, message)
        return {"ok": False, "kind": "meter", "upstream": None,
                "gas_check": None, "message": message}
    revit_helpers._log_entry("INFO", "check_gas_start", eid,
                             "Meter validation passed.")
    return {"ok": True, "kind": "meter", "upstream": None,
            "gas_check": None, "message": "Meter validation passed."}


def pick_tee_branch(ends):
    """Decide which connector of a picked tee leads to new construction.

    Colin, 2026-10-13: on an existing building the designer picks the TEE on
    the existing main. It shows both sides: the existing main runs through it
    and the new branch leaves it. Exactly one connector shall lead to new
    construction; every other one faces the existing piping.

    Args:
        ends: list of dicts with "connector_index" and "kind" (END_ constants).

    Returns:
        dict with "status" ("ok", "no_new" or "ambiguous"), "reason", and
        when ok "branch_connector" and "upstream_connectors" (a list).
    """
    new = [e for e in ends if e["kind"] == END_NEW]
    if len(new) == 1:
        return {"status": "ok",
                "branch_connector": new[0]["connector_index"],
                "upstream_connectors": [e["connector_index"] for e in ends
                                        if e is not new[0]],
                "upstream_connector_ids": [e.get("connector_id") for e in ends
                                           if e is not new[0]],
                "reason": "the tee's branch is the only connection to new "
                          "construction, the rest of the tee is on the "
                          "existing main"}
    if not new:
        return {"status": "no_new",
                "reason": "no connector of this tee leads to new "
                          "construction piping, so there is nothing new to "
                          "size from it"}
    return {"status": "ambiguous",
            "reason": "{} connectors of this tee lead to new construction, "
                      "so the existing main cannot be told from the new "
                      "branch".format(len(new))}


def resolve_tee_branch(tee, doc, system=None, need_pipe=False):
    """Read a picked tee's connectors from the model and find its new branch.

    A connector leads to new construction when the element on it was created
    in the project's LAST phase (New Construction). Anything earlier, open or
    capped is the existing side. need_pipe (water, 2026-12-23): it shall also
    lead to a new pipe (_has_new_pipe), else it is the existing side.

    Returns:
        what pick_tee_branch() returns, plus "ends" and "new_phase_id".
    """
    new_phase_id = revit_helpers.get_last_phase_id(doc)
    ends = []
    for c in revit_helpers.get_connectors(tee):
        if system is not None and c.get("system_type") != system:
            continue
        kind = END_OPEN
        neighbour_id = c.get("connected_element_id")
        if c.get("is_connected") and neighbour_id is not None:
            neighbour = revit_helpers.get_element_by_id(doc, neighbour_id)
            if neighbour is not None:
                phase = revit_helpers.get_created_phase_id(neighbour)
                if _is_cap(neighbour):
                    kind = END_CAP
                elif (new_phase_id is not None and phase == new_phase_id and
                      (not need_pipe or _has_new_pipe(
                          neighbour, revit_helpers.eid_int(tee.Id), doc,
                          system, new_phase_id))):
                    kind = END_NEW
                else:
                    kind = END_EXISTING
        ends.append({"connector_index": c.get("connector_index"),
                     "connector_id": c.get("connector_id"),
                     "kind": kind, "neighbour_id": neighbour_id})
    result = pick_tee_branch(ends)
    result["ends"] = ends
    result["new_phase_id"] = new_phase_id
    return result


# ---------------------------------------------------------------------------
# Water: any pipe picked near the connection to existing (Colin, 2026-12-23)
# ---------------------------------------------------------------------------
# The designer picks the tee on the existing main, or any cold water pipe, new
# or existing. A pipe is followed back to the connection and the run starts
# there, so a pipe pick gives the same result as picking the tee.
#
# The connection is where the EXISTING SIDE RUNS BACK TO A SUPPLY: it reaches
# an open end or a cap, which is how an existing main continues past what is
# modeled. An existing branch that only ends at fixtures is a reconnected
# branch fed by the new piping, never the connection.

def _near(element, doc, system):
    """[(connector, neighbour or None)] on this system only."""
    near = []
    for c in revit_helpers.get_connectors(element):
        if system is not None and c.get("system_type") != system:
            continue
        other = None
        if c.get("is_connected") and c.get("connected_element_id") is not None:
            other = revit_helpers.get_element_by_id(
                doc, c.get("connected_element_id"))
        near.append((c, other))
    return near


def _all_new(near, new_phase):
    """True when every neighbour in near is new construction."""
    for _c, other in near:
        if other is None or (
                revit_helpers.get_created_phase_id(other) != new_phase):
            return False
    return True


def _has_new_pipe(start, from_id, doc, system, new_phase):
    """True when the new construction from start, away from from_id, has a
    new pipe on this system before the next tee that touches existing.

    A fitting alone is not new piping. Revit adds a reducer between existing
    pipes as New Construction (water bench 5, tee 4229327), and the hot water
    return tied into a heater's cold feed is new but is no cold water branch
    (water bench 6, tee 4266228).
    """
    seen = set([from_id, revit_helpers.eid_int(start.Id)])
    queue = [start]
    while queue:
        element = queue.pop(0)
        if revit_helpers.get_created_phase_id(element) != new_phase:
            continue
        near = _near(element, doc, system)
        if revit_helpers.is_pipe(element):
            if near:
                return True
            continue
        if len(near) > 2 and element is not start and not _all_new(
                near, new_phase):
            continue
        for _c, other in near:
            if other is None:
                continue
            oid = revit_helpers.eid_int(other.Id)
            if oid not in seen:
                seen.add(oid)
                queue.append(other)
    return False


def _is_hose_bibb(element):
    """A hose bibb by name, in any category, as the sizing walk counts it."""
    if revit_helpers.is_pipe(element):
        return False
    return shared_params.is_hose_bibb(
        revit_helpers.get_element_family_name(element),
        revit_helpers.get_element_type_name(element))


def _ends_piping(element):
    """A pipe cap that is not a hose bibb made as a one connector fitting."""
    return _is_cap(element) and not _is_hose_bibb(element)


def _is_load(element):
    """A fixture or equipment, whether or not it is an RJA water fixture."""
    if revit_helpers.get_parameter_value(
            element, shared_params.PARAM_IS_WATER_FIXTURE):
        return True
    if _is_hose_bibb(element):
        return True
    return revit_helpers.get_category_name(element) in (
        "Plumbing Fixtures", "Plumbing Equipment", "Mechanical Equipment")


def _walk_existing(start, from_id, doc, system, new_phase, stop_at_supply):
    """(reaches a supply, feeds a load, ids walked) for the existing piping
    from start. Only existing piping is walked, never back through from_id.
    A supply is an open end or a cap. stop_at_supply returns at the first
    one, before the loads are known."""
    supply = load = False
    seen = set([from_id, revit_helpers.eid_int(start.Id)])
    queue = [start]
    while queue:
        element = queue.pop(0)
        if _ends_piping(element):
            supply = True
            if stop_at_supply:
                break
            continue
        if _is_load(element):
            load = True
            if revit_helpers.get_parameter_value(
                    element, shared_params.PARAM_IS_WATER_FIXTURE):
                continue
        # The open stub of a plumbing fixture is not a main.
        fixture = (revit_helpers.get_category_name(element) ==
                   "Plumbing Fixtures" or _is_hose_bibb(element))
        for c, other in _near(element, doc, system):
            if not c.get("is_connected"):
                supply = supply or not fixture
                continue
            if other is None:
                continue
            oid = revit_helpers.eid_int(other.Id)
            if oid in seen or _has_new_pipe(other, None, doc, system,
                                            new_phase):
                continue
            seen.add(oid)
            queue.append(other)
        if supply and stop_at_supply:
            break
    return supply, load, seen


def _reaches_supply(start, from_id, doc, system, new_phase):
    """(True when the existing piping from start runs to an open end or a
    cap, the ids walked)."""
    supply, _load, seen = _walk_existing(start, from_id, doc, system,
                                         new_phase, True)
    return supply, seen


def _feeds_existing_load(tee, ends, doc, system, new_phase):
    """True when an existing side of a resolved tee leads to a fixture or
    equipment."""
    eid = revit_helpers.eid_int(tee.Id)
    for end in ends:
        if end["kind"] != END_EXISTING:
            continue
        side = revit_helpers.get_element_by_id(doc, end["neighbour_id"])
        if side is not None and _walk_existing(side, eid, doc, system,
                                               new_phase, False)[1]:
            return True
    return False


def _on_existing_main(tee, ends, doc, system, new_phase):
    """True when one side of a resolved tee is the existing main: an open or
    capped side, or existing piping that runs to one. False for a tee whose
    existing sides are only branches fed by the new piping."""
    eid = revit_helpers.eid_int(tee.Id)
    for end in ends:
        if end["kind"] in (END_OPEN, END_CAP):
            return True
    for end in ends:
        if end["kind"] != END_EXISTING:
            continue
        side = revit_helpers.get_element_by_id(doc, end["neighbour_id"])
        if side is not None and _reaches_supply(side, eid, doc, system,
                                                new_phase)[0]:
            return True
    return False


def _tee_connection(element, near, doc, system, new_phase):
    """resolve_tee_branch()'s result when element is the tee at a connection
    to existing, else None. A pipe with a tap on it is not a tee: the first
    new pipe past the tap is the start."""
    if len(near) < 3 or revit_helpers.is_pipe(element):
        return None
    found = resolve_tee_branch(element, doc, system, need_pipe=True)
    if found["status"] != "ok":
        return None
    kinds = [e["kind"] for e in found["ends"]]
    if (END_EXISTING not in kinds and
            revit_helpers.get_created_phase_id(element) == new_phase):
        return None               # a new tee with two loose ends
    if _on_existing_main(element, found["ends"], doc, system, new_phase):
        return found
    return None


def _new_pipe_at(element, toward_id, came_from, doc, system, new_phase):
    """(the new pipe at an end to end connection, the id of the element on
    its existing side), or (None, None) when it cannot be told.

    element met the existing piping at toward_id. The pipe is element itself,
    or the nearest one back along the walk through couplings, elbows, taps,
    reducers and valves (came_from: element id -> the element before it).
    When the walk began on such a fitting, the one new pipe on it."""
    facing = toward_id
    while element is not None:
        first = element
        if (revit_helpers.is_pipe(element) and
                revit_helpers.get_created_phase_id(element) == new_phase):
            return element, facing
        if len(_near(element, doc, system)) != 2:
            return None, None
        facing = revit_helpers.eid_int(element.Id)
        element = came_from.get(facing)
    pipes = [o for _c, o in _near(first, doc, system) if o is not None and
             revit_helpers.is_pipe(o) and
             revit_helpers.get_created_phase_id(o) == new_phase]
    if len(pipes) != 1:
        return None, None
    return pipes[0], facing


def _backflow_before(element, came_from):
    """The backflow preventer the walk passed on its way to element, or
    element itself. None when there is none."""
    while element is not None:
        if not revit_helpers.is_pipe(element) and shared_params.is_backflow(
                revit_helpers.get_element_family_name(element)):
            return element
        element = came_from.get(revit_helpers.eid_int(element.Id))
    return None


def _survey(starts, doc, system, new_phase, existing_only=False):
    """Walk outward from starts to every connection to existing.

    Returns a dict:
        "tees"     id -> (tee, resolve_tee_branch's result)
        "pipes"    id -> (first new pipe, id on its existing side, the
                   existing element met, the id it was met from)
        "unclear"  ids where new meets existing and no first pipe can be told
        "rpz"      ids of backflow preventers passed on the way to existing
        "open"     new piping with an open end, "capped" with a cap
        "met"      with existing_only: the new elements the existing piping
                   leads to. They are not walked.
    """
    out = {"tees": {}, "pipes": {}, "unclear": [], "rpz": [], "open": [],
           "capped": [], "met": []}
    fed = set()       # existing piping known not to reach a supply: it is
                      # fed by the new piping, so it is walked through
    came_from = {}
    seen = set(revit_helpers.eid_int(e.Id) for e in starts)
    queue = list(starts)

    def is_new(element):
        return _has_new_pipe(element, None, doc, system, new_phase)

    while queue:
        element = queue.pop(0)
        eid = revit_helpers.eid_int(element.Id)
        near = _near(element, doc, system)
        found = _tee_connection(element, near, doc, system, new_phase)
        if found is not None:
            out["tees"][eid] = (element, found)
            continue
        # A fixture's unused stub is open by design: piping only.
        piping = (revit_helpers.get_created_phase_id(element) == new_phase and
                  not _is_load(element))
        for c, other in near:
            if other is None:
                if piping and not c.get("is_connected"):
                    out["open"].append(eid)
                continue
            oid = revit_helpers.eid_int(other.Id)
            if _ends_piping(other):
                if piping:
                    out["capped"].append(eid)
                continue
            if oid in seen:
                continue
            if existing_only:
                if is_new(other):
                    out["met"].append(other)
                    continue
            elif oid not in fed and not is_new(other) and (
                    revit_helpers.is_pipe(other) or not is_new(element)):
                # The existing side, end to end. An existing valve or
                # fitting is entered first, as the sizing walk does.
                supply, walked = _reaches_supply(other, eid, doc, system,
                                                 new_phase)
                if supply:
                    preventer = _backflow_before(element, came_from)
                    if preventer is not None:
                        out["rpz"].append(revit_helpers.eid_int(preventer.Id))
                    first, facing = _new_pipe_at(element, oid, came_from, doc,
                                                 system, new_phase)
                    fid = (revit_helpers.eid_int(first.Id)
                           if first is not None else eid)
                    known = out["pipes"].get(fid)
                    if first is None or (known and known[1] != facing):
                        # No first pipe, or existing on both ends of it.
                        out["unclear"].append(fid)
                    else:
                        out["pipes"][fid] = (first, facing, other, eid)
                    continue
                fed.update(walked)
            seen.add(oid)
            came_from[oid] = element
            queue.append(other)
    return out


def _connection_ids(survey):
    return set(list(survey["tees"]) + list(survey["pipes"]) +
               survey["unclear"])


def _upstream_at(pipe, facing, doc, system):
    """resolve_new_pipe_upstream()'s result with the upstream end set to the
    connector that leads to facing (an element id). The connection was found
    by walking to it, so the end is known even where the pipe's own two ends
    do not tell: a new valve at the connection, or existing piping at both
    ends. "status" is "ambiguous" when no one connector leads there."""
    result = resolve_new_pipe_upstream(pipe, doc, system)
    ends = [e for e in result["ends"] if e["neighbour_id"] == facing]
    if len(ends) != 1:
        result["status"] = "ambiguous"
        return result
    return _set_upstream(result, ends[0])


def _set_upstream(result, end):
    """resolve_new_pipe_upstream()'s result, turned to face end (one of its
    "ends")."""
    if (result["status"] != "ok" or
            result.get("connector_index") != end["connector_index"]):
        if end["kind"] == END_NEW:
            result["reason"] = (
                "it leads to existing phase piping through new fitting or "
                "valve {}, which keeps its drawn size".format(
                    end["neighbour_id"]))
        else:
            result["reason"] = pick_upstream_end([end])["reason"]
    result.update(status="ok", connector_index=end["connector_index"],
                  connector_id=end["connector_id"],
                  upstream_xyz=end["origin_xyz"],
                  upstream_neighbour_id=end["neighbour_id"],
                  downstream_neighbour_ids=[
                      e["neighbour_id"] for e in result["ends"]
                      if e is not end and e["neighbour_id"] is not None])
    return result


def _start_at_loose_end(pipe, found, doc, system):
    """(status, ids, upstream) when no existing piping is modeled: the open
    or capped end of the picked new pipe is the existing side (Colin,
    2026-10-13). A capped end is not taken over an open one elsewhere: a
    capped submain or future stub looks the same."""
    result = resolve_new_pipe_upstream(pipe, doc, system)
    ends = [e for e in result["ends"] if e["kind"] in (END_OPEN, END_CAP)]
    if len(ends) != 1:
        return "none", [], None
    if ends[0]["kind"] == END_CAP and found["open"]:
        return "loose", sorted(set(found["open"])), None
    return "ok", [], _set_upstream(result, ends[0])


def find_connection(pipe, doc, system):
    """Follow a picked pipe to where the new piping connects to existing.

    One start is returned only when nothing else on the same new piping could
    be the supply. A capped stub on a reconnected existing branch looks
    exactly like the end of a main, and starting there runs backward.

    Args:
        pipe: the picked pipe, new or existing.
        doc: the active Document.
        system: the Connector.PipeSystemType name to stay on.

    Returns:
        dict with "status", "ids" and, when ok, "element" (the tee, or the
        first new pipe when it joins existing end to end) and "upstream" (what
        water_graph.build_water_network takes; "tee" is True for a tee).
        "doubt": capped ends of the new piping to ask about before an ok
        start is used (_capped_problem).
        Status: "ok", "none", "ambiguous" (ids: the connections), "unclear"
        (ids: where new meets existing with no pipe between), "loose" (ids:
        new piping with an open end that may be the connection) or
        "rpz" (ids: the RPZ).
    """
    new_phase = revit_helpers.get_last_phase_id(doc)
    pick_id = revit_helpers.eid_int(pipe.Id)
    pick_is_new = _has_new_pipe(pipe, None, doc, system, new_phase)

    def answer(status, ids, element=None, upstream=None, doubt=()):
        if upstream is not None and pick_is_new:
            # The sizing walk shall reach it (water_checks.left_out).
            upstream["picked_pipe_id"] = pick_id
        ids = sorted(set(ids))
        revit_helpers._log_entry(
            "INFO", "find_connection", pick_id,
            "{}: {}.".format(status, ids or "no ids"))
        return {"status": status, "ids": ids, "element": element,
                "upstream": upstream, "doubt": sorted(set(doubt))}

    found = _survey([pipe], doc, system, new_phase, not pick_is_new)
    if found["met"]:
        # Existing piping that leads to new piping: a branch it feeds, or a
        # main the new piping extends.
        more = _survey(found["met"], doc, system, new_phase)
        for key in ("tees", "pipes"):
            found[key].update(more[key])
        for key in ("unclear", "rpz", "open", "capped"):
            found[key].extend(more[key])
    ids = _connection_ids(found)

    if found["rpz"] and not found["tees"]:
        # The RPZ is modeled and the new main starts at it. A start at the
        # new pipe assumes the existing piping is adequate and leaves out the
        # existing load the new main feeds (water bench 6C: 46 of 205 pipes).
        return answer("rpz", found["rpz"])
    if len(ids) > 1 and not pick_is_new:
        # An existing main with several new branches: the tee touched. Every
        # connection found from a NEW pipe is on that pipe's own run, so
        # there the touch says nothing about which one is the supply.
        touching = set([pick_id] + [revit_helpers.eid_int(o.Id) for _c, o in
                                    _near(pipe, doc, system) if o is not None])
        at_pick = ids & touching
        if len(at_pick) == 1 and list(at_pick)[0] in found["tees"]:
            ids = at_pick
    if len(ids) > 1:
        return answer("ambiguous", ids)
    if not ids:
        if not pick_is_new:
            return answer("none", [])
        status, loose, upstream = _start_at_loose_end(pipe, found, doc, system)
        return answer(status, loose, pipe if status == "ok" else None,
                      upstream)
    start_id = list(ids)[0]
    if start_id in found["unclear"]:
        return answer("unclear", ids)

    if start_id in found["tees"]:
        element, upstream = found["tees"][start_id]
        upstream["tee"] = True
        first = _branch_element(upstream, doc)
        existing = None
    else:
        element, facing, existing, met_from = found["pipes"][start_id]
        upstream = _upstream_at(element, facing, doc, system)
        if upstream["status"] != "ok":
            return answer("unclear", ids)
        first = element
    if not pick_is_new:
        found = _survey([first], doc, system, new_phase)
        ids = ids | _connection_ids(found)
        if len(ids) > 1:
            return answer("ambiguous", ids)
    if found["open"]:
        return answer("loose", found["open"])
    # Existing fixtures past the connection: it may be a reconnected branch
    # with a capped stub, and the capped new end the main. A capped future
    # stub on a plain extension looks the same, so it is asked.
    doubt = []
    if found["capped"]:
        if existing is None:
            feeds = _feeds_existing_load(element, upstream["ends"], doc,
                                         system, new_phase)
        else:
            feeds = _walk_existing(existing, met_from, doc, system,
                                   new_phase, False)[1]
        if feeds:
            doubt = found["capped"]
    return answer("ok", ids, element, upstream, doubt)


def _branch_element(upstream, doc):
    """The element on the new branch of a resolved tee."""
    for end in upstream["ends"]:
        if end["connector_index"] == upstream["branch_connector"]:
            return revit_helpers.get_element_by_id(doc, end["neighbour_id"])
    return None


def _capped_problem(ids):
    return ("The new piping has a capped end (element ids {}) and existing "
            "fixtures are fed past this start. A capped future stub is fine, "
            "but the capped end may also be where the new piping leaves a "
            "main that is not modeled.".format(_id_text(ids)))


def _start_question(problems, start_id, is_tee):
    """The yes/no question for a start that may not be the supply."""
    name = "{} {}".format("tee" if is_tee else "pipe", start_id)
    return (" ".join(problems) +
            "\n\nThe run would start at {}. If the main feeds the new piping "
            "from somewhere else, the run goes backward and the sizes are "
            "wrong.\n\nDoes the existing main feed the new piping at "
            "{}?".format(name, name))


def _id_text(ids):
    return ", ".join(str(i) for i in ids)


_NOT_FOUND = {
    "rpz": (
        "The new piping starts at an RPZ / backflow preventer that is in the "
        "model (element id {}). Run again, choose RPZ and pick it, so the "
        "whole load is counted."),
    "ambiguous": (
        "The new piping meets existing piping that could be its supply at "
        "more than one place (element ids {}).\n\nPick the tee on the "
        "existing main. With no tee there, start at the RPZ. A capped or open "
        "stub on a reconnected existing branch looks like a main: remove the "
        "stub if that is what one of these is."),
    "unclear": (
        "The new piping meets existing at element {}, but there is no single "
        "new pipe there to start from.\n\nDraw a short new pipe between that "
        "element and the existing piping, or start at the RPZ."),
    "loose": (
        "A connection to existing was found, but the new piping also has an "
        "open end (element ids {}) that could be the connection to a main "
        "that is not modeled.\n\nPick the tee on the existing main, or "
        "connect or remove that end. If that end is the connection to the "
        "main, remove the capped or open stub on the existing branch."),
    "none": (
        "No connection between new and existing cold water piping was found "
        "from the picked pipe.\n\n"
        "The connection is told by phase: the new piping shall be in the "
        "project's last phase (New Construction) and the existing main in an "
        "earlier phase, open or capped where it leaves the model. If the main "
        "is not modeled, pick the first new pipe, the one with the open end. "
        "If it is modeled back to a meter or service, pick the tee where the "
        "new piping leaves it, or start at the RPZ."),
}


def check_water_start(element, doc):
    """The one check of a water start pick on an existing building, for Size
    Water and Water Performance: the tee on the existing cold water main, or
    any cold water pipe near it (Colin, 2026-12-23).

    Returns:
        dict with "ok", "element" (where the run starts), "upstream" (pass it
        to build_water_network), "message": why not, or a line for the
        report, and "confirm": None, or a yes/no question to ask before the
        run goes on, when something else could be the supply.
    """
    system = shared_params.SYSTEM_DOMESTIC_COLD_WATER
    eid = revit_helpers.eid_int(element.Id)

    def refuse(message):
        revit_helpers._log_entry("WARNING", "check_water_start", eid, message)
        return {"ok": False, "element": None, "upstream": None,
                "message": message, "confirm": None}

    cold = [c for c in revit_helpers.get_connectors(element)
            if c.get("system_type") == system]
    assumed = ("The existing cold water main is assumed adequate for the "
               "added load and is not checked.")
    confirm = None

    if revit_helpers.is_pipe(element):
        if not cold:
            return refuse("The pipe picked is not on Domestic Cold Water. "
                          "Pick a cold water pipe or the tee where the new "
                          "piping connects to existing.")
        found = find_connection(element, doc, system)
        if found["status"] != "ok":
            return refuse(_NOT_FOUND[found["status"]].format(
                _id_text(found["ids"])))
        start = found["element"]
        upstream = found["upstream"]
        start_id = revit_helpers.eid_int(start.Id)
        if found["doubt"]:
            confirm = _start_question([_capped_problem(found["doubt"])],
                                      start_id, bool(upstream.get("tee")))
        if upstream.get("tee"):
            message = ("Followed the picked pipe to tee **{}** on the "
                       "existing main. ".format(start_id))
        elif start_id == eid:
            message = "Starting at the picked pipe. "
        else:
            message = ("Followed the picked pipe to new pipe **{}** at the "
                       "connection to existing. ".format(start_id))
    else:
        if len(cold) < 3:
            return refuse(
                "The element picked is not a cold water pipe or tee (it has "
                "{} cold water connector(s), a tee has 3). Pick the tee on "
                "the existing cold water main, or a cold water pipe near "
                "it.".format(len(cold)))
        start = element
        upstream = resolve_tee_branch(element, doc, system, need_pipe=True)
        upstream["tee"] = True
        if upstream["status"] != "ok":
            return refuse(
                "Could not find the new branch of the picked tee: {}.\n\n"
                "The new branch is told from the existing main by phase: the "
                "pipe or fitting on the branch shall be in the project's last "
                "phase (New Construction), and the main on either side in an "
                "earlier phase, open or capped.".format(upstream["reason"]))
        new_phase = upstream["new_phase_id"]
        other = _survey([_branch_element(upstream, doc)], doc, system,
                        new_phase)
        others = sorted((_connection_ids(other) | set(other["open"])) -
                        set([eid]))
        problems = []
        if not _on_existing_main(element, upstream["ends"], doc, system,
                                 new_phase):
            if others:
                return refuse(
                    "The tee picked is not on the existing main: its existing "
                    "sides only feed fixtures or lead back to new piping, and "
                    "the new piping has another possible supply (element ids "
                    "{}).\n\nPick the tee where the new piping leaves the "
                    "existing main, or start at the RPZ.".format(
                        _id_text(others)))
            # A main modeled all the way back to a meter or service ends in
            # equipment, like a branch does (Colin, 2026-12-28).
            problems.append(
                "No open end or cap was found on the existing sides of the "
                "picked tee, only fixtures or equipment, so the tool cannot "
                "tell that it is on the main.")
        elif others:
            problems.append(
                "The new piping from the picked tee also has an open end or "
                "meets existing piping that could be its supply (element ids "
                "{}).".format(_id_text(others)))
        if other["capped"] and _feeds_existing_load(
                element, upstream["ends"], doc, system, new_phase):
            problems.append(_capped_problem(other["capped"]))
        if problems:
            confirm = _start_question(problems, eid, True)
        message = "Starting at the **tee** on the existing main. "
    message += "Only new construction from there is sized, because {}. ".format(
        upstream["reason"]) + assumed
    revit_helpers._log_entry("INFO", "check_water_start", eid, message)
    return {"ok": True, "element": start, "upstream": upstream,
            "message": message, "confirm": confirm}


def _is_tee_on_existing(neighbour, pipe, pipe_phase, doc):
    """True when neighbour is a NEW phase fitting with 3 or more connectors
    whose every other connection (all but the one to the picked pipe) is
    existing phase or open, and at least one is existing phase.

    Review n=27: when the existing main is modeled and the designer draws
    the new branch into it, Revit splits the existing pipe and places a tee
    in the NEW phase. The first new pipe then had both ends on new
    construction and the start was refused as no_upstream. That tee is on
    the existing main, so it is the existing side.
    """
    if pipe_phase is None or revit_helpers.is_pipe(neighbour):
        return False
    pipe_id = revit_helpers.eid_int(pipe.Id)
    nid = revit_helpers.eid_int(neighbour.Id)
    connectors = revit_helpers.piping_connectors(
        revit_helpers.get_connectors(neighbour), nid)
    if len(connectors) < 3:
        return False
    existing = 0
    for c in connectors:
        other_id = c.get("connected_element_id")
        if other_id == pipe_id:
            continue
        if not c.get("is_connected") or other_id is None:
            continue                      # open: the main not modeled on
                                          # that side
        other = revit_helpers.get_element_by_id(doc, other_id)
        phase = (revit_helpers.get_created_phase_id(other)
                 if other is not None else None)
        if phase is None or phase == pipe_phase:
            revit_helpers._log_entry(
                "INFO", "_is_tee_on_existing", nid,
                "Connection to {} is new construction or unreadable: not a "
                "tee on the existing main.".format(other_id))
            return False
        existing += 1
    revit_helpers._log_entry(
        "INFO", "_is_tee_on_existing", nid,
        "{} existing phase connection(s): {}.".format(
            existing, "tee on the existing main" if existing else
            "NOT a tee on the existing main"))
    return existing > 0


def _is_reducer_on_existing(neighbour, pipe, pipe_phase, doc):
    """True when neighbour is a NEW phase reducer (revit_helpers.is_transition)
    with two piping connectors whose other connection (not the picked pipe)
    is existing phase.

    Colin, 2026-12-07 (G17-B rerun): the first run sized the first new pipe
    from 1 in. down to 3/4 in. and Revit swapped the Existing coupling at the
    existing stub for a New Construction transition. The rerun then found new
    construction on both ends of the pick and refused it, so a tie in could
    never be resized. The reducer sits on the existing pipe, so it is the
    existing side, as a new tee on the existing main is (n=27). A reducer
    whose other side is open or new construction is not.
    """
    if pipe_phase is None or revit_helpers.is_pipe(neighbour):
        return False
    if not revit_helpers.is_transition(neighbour):
        return False
    pipe_id = revit_helpers.eid_int(pipe.Id)
    nid = revit_helpers.eid_int(neighbour.Id)
    connectors = revit_helpers.piping_connectors(
        revit_helpers.get_connectors(neighbour), nid)
    if len(connectors) != 2:
        return False
    for c in connectors:
        other_id = c.get("connected_element_id")
        if other_id == pipe_id:
            continue
        if not c.get("is_connected") or other_id is None:
            revit_helpers._log_entry(
                "INFO", "_is_reducer_on_existing", nid,
                "Other side open: NOT a reducer on existing piping.")
            return False
        other = revit_helpers.get_element_by_id(doc, other_id)
        phase = (revit_helpers.get_created_phase_id(other)
                 if other is not None else None)
        on_existing = phase is not None and phase != pipe_phase
        revit_helpers._log_entry(
            "INFO", "_is_reducer_on_existing", nid,
            "Other side {} is {}: {}.".format(
                other_id, "existing phase" if on_existing else
                "new construction or unreadable",
                "reducer on existing piping" if on_existing else
                "NOT a reducer on existing piping"))
        return on_existing
    return False


def _is_cap(element):
    """A pipe cap: a one-connector pipe fitting that is not a load.

    Gas appliance and water fixture families can be one-connector families
    too, so anything flagged as a fixture is never a cap.
    """
    if revit_helpers.is_pipe(element):
        return False
    try:
        category = element.Category.Name
    except Exception as e:
        revit_helpers._log_entry(
            "INFO", "_is_cap", None,
            "Category of the connected element could not be read ({}), so "
            "it is not treated as a cap.".format(str(e)))
        return False
    if not category or "Fitting" not in category:
        return False
    # A one connector element carrying GAS_LOAD_MBH, blank or not, is a gas
    # fixture (pipe_graph.has_gas_load_param, the rule since 2026-12-02); a
    # water fixture carries IS_WATER_FIXTURE.
    if revit_helpers.has_instance_or_type_parameter(
            element, shared_params.PARAM_GAS_LOAD_MBH):
        return False
    if revit_helpers.get_parameter_value(
            element, shared_params.PARAM_IS_WATER_FIXTURE):
        return False
    # Piping connectors only (n=30): an electrical connector never makes a
    # one-connector cap look like a two-connector fitting.
    return len(revit_helpers.piping_connectors(
        revit_helpers.get_connectors(element))) == 1


# ---------------------------------------------------------------------------
# Existing conditions, remembered between Size Gas and One-Line
# ---------------------------------------------------------------------------
# The designer types the existing pipe size, length and load into Size Gas and
# would otherwise type them again into One-Line. Kept per picked pipe for as
# long as this module stays loaded. If pyRevit reloads it the box just opens
# empty, so nothing depends on this.
# 2026-11-20: no button calls remember_existing or recall_existing any more.
# The existing conditions are entered in the gas dialog's Scope before the
# pick, empty every run (Colin). Kept for its test until Colin decides.
_EXISTING_BY_PIPE_ID = {}


def remember_existing(pipe_id, existing):
    _EXISTING_BY_PIPE_ID[pipe_id] = dict(existing)


def recall_existing(pipe_id):
    found = _EXISTING_BY_PIPE_ID.get(pipe_id)
    return dict(found) if found is not None else None


def existing_from_scope(scope_existing):
    """The existing dict the gas tools carry after a PIPE pick, from the
    dialog's Scope (Colin, 2026-11-20).

    scope_existing: the dialog's "existing" value, None for New Construction
    or a dict with "size_nominal", "length_ft" and "load_mbh" for Connect
    into Existing. Returns {"new_construction": True} for New Construction,
    else a copy of the entered values with "new_construction": False.
    """
    if not scope_existing:
        return {"new_construction": True}
    existing = dict(scope_existing)
    existing["new_construction"] = False
    return existing


NEW_CONSTRUCTION_TEXT = ("New construction. The system starts at the picked "
                         "pipe, with no existing piping upstream.")


def is_new_construction(existing):
    """True when the existing dict says New Construction (a pipe pick with
    the New Construction scope, tie_in.existing_from_scope)."""
    return bool(existing) and bool(existing.get("new_construction"))


def existing_for_sizing(existing):
    """The existing dict to apply to the graph, or None for new construction
    (nothing to apply, nothing to check)."""
    if existing is None or is_new_construction(existing):
        return None
    return existing


def existing_inputs_text(existing):
    """One line for the inputs table: the entered existing piping, or the
    new construction statement."""
    if is_new_construction(existing):
        return NEW_CONSTRUCTION_TEXT
    return ("{0}\" pipe, {1:.1f} ft from the meter to the new connection, "
            "{2:.1f} MBH existing load.".format(
                existing["size_nominal"], float(existing["length_ft"]),
                float(existing["load_mbh"])))
