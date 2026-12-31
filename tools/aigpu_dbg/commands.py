# SPDX-License-Identifier: Apache-2.0
"""Read-only debugger commands shared by the terminal and batch interfaces."""

from __future__ import annotations

from dataclasses import asdict
from itertools import islice
import shlex

from .access import transactions
from .binary import DebugError, require
from .selection import Selection, Test
from .session import describe
from .simx import STAGES, integer
from .symbols import hotspots, stage_costs


def count(text, *, maximum=10000):
    result = integer(text, "count")
    require(0 < result <= maximum, f"count must be between 1 and {maximum}")
    return result


def _location(symbols, text):
    if symbols:
        return symbols.breakpoints(text)
    return (integer(text, "address"),)


def select(arguments, symbols):
    kwargs = {}
    tests = []
    for argument in arguments:
        if argument in ("partial", "pending"):
            require(argument not in kwargs, f"duplicate {argument}")
            kwargs[argument] = True
            continue
        name, delimiter, value = argument.partition("=")
        require(delimiter and value, f"expected key=value, got {argument!r}")
        require(name not in kwargs, f"duplicate selector {name}")
        if name in ("core", "warp", "lane", "cta", "start", "stop", "minimum_latency"):
            kwargs[name] = integer(value, name)
        elif name == "pc":
            kwargs[name] = frozenset(_location(symbols, value))
        elif name in ("unit", "operation", "reads", "writes"):
            kwargs[name] = value
        elif name == "if":
            tests.append(Test.parse(value))
        else:
            raise DebugError(f"unknown selector {name!r}")
    return Selection(**kwargs), tuple(tests)


def overview(trace):
    return {"summary": asdict(trace.summary), "issues": [asdict(issue) for issue in trace.issues[:64]],
            "issue_count": len(trace.issues), "warps": len(trace.warps), "passed": trace.passed,
            "operations": dict(trace.counts), "results": [asdict(result) for result in trace.results],
            "transfers": len(trace.transfers), "launches": len(trace.launches),
            "incomplete": [item.summary() for item in trace.stalled()]}


def _conditional(record, tests):
    return all(test.matches(record) for test in tests)


def query(session, args, *, limit=32):
    selection, tests = select(args, session.symbols)
    matches = (item for item in selection.select(session.trace) if _conditional(item, tests))
    return [describe(item, session.symbols) for item in islice(matches, limit)]


def _step(args):
    require(len(args) <= 2, "expected [count] [stage]")
    steps = count(args[0], maximum=1000000) if args else 1
    stage = args[1] if len(args) == 2 else "schedule"
    require(stage in STAGES, "unknown stage")
    return steps, stage


def _arity(args, minimum, maximum=None):
    if maximum is None:
        maximum = minimum
    require(minimum <= len(args) <= maximum, "invalid argument count")


def _stop(session, stop):
    return {"stop": asdict(stop), "instruction": describe(session.item, session.symbols)}


def _breakpoints(session):
    for point in session.breakpoints.values():
        selector = {k: v for k, v in asdict(point.selection).items()
                    if v is not None and v is not False}
        if "pc" in selector:
            selector["pc"] = sorted(selector["pc"])
        yield {"id": point.number, "enabled": point.number not in session.disabled,
               "temporary": point.temporary, "ignore": point.ignore, "hits": session.hits[point.number],
               "selection": selector, "conditions": [asdict(t) for t in point.conditions]}


COMMANDS = {
    "summary": "Show capture coverage and outstanding instructions",
    "where": "Inspect the selected instruction and its packets",
    "list": "[radius] List instructions around the cursor",
    "warp": "core warp [lane] Focus the closest schedule time in another warp",
    "select": "core/warp/index [stage] Go to an instruction",
    "uuid": "uuid [stage] Locate an unambiguous native instruction UUID",
    "cycle": "cycle [stage] Select the first event on or after a cycle",
    "step": "[count] [stage] Advance in the selected warp",
    "back": "[count] [stage] Step backward in the selected warp",
    "global": "[count] [stage] Advance across all warps",
    "lane": "[count] [stage] Advance over instructions active on the selected lane",
    "line": "Advance to a new mapped source line",
    "previous": "Return to the preceding mapped line",
    "next": "Advance to a new source line within the current symbol",
    "find": "[selectors] Find up to 32 matching instructions",
    "break": "location or selectors Set a persistent breakpoint",
    "until": "location or selectors Set a temporary breakpoint and resume",
    "breaks": "Show all breakpoints and hit counts",
    "disable": "id Disable a breakpoint",
    "enable": "id Enable a breakpoint",
    "delete": "id Remove a breakpoint",
    "continue": "Continue in schedule order to the next matching instruction",
    "reverse": "Reverse to the preceding matching instruction",
    "bookmark": "name Save cursor, lane and stage",
    "restore": "name Return to a bookmark",
    "registers": "[names] Show last observed writes for the current lane",
    "warp-registers": "[names] Show values for the whole warp",
    "history": "register [lane] Show changes to a register",
    "slice": "[lane] [depth] Trace source dependencies of this instruction",
    "memory": "start size Find requests with starting addresses in a range",
    "lines": "[line-bytes] Group this instruction's memory requests by cache line",
    "hot": "[pc|line|function] [count] Rank sites by summed instruction latency",
    "stages": "Show latency samples between adjacent observed stages",
    "help": "Show this list",
}


def execute(session, command):
    """Execute one debugger command. No expressions or shell snippets are evaluated."""
    try:
        parts = shlex.split(command)
    except ValueError as exc:
        raise DebugError(f"invalid quoting: {exc}") from exc
    require(parts, "empty command")
    name, args = parts[0], parts[1:]
    require(name in COMMANDS, f"unknown command {name!r}")
    trace = session.trace
    if name == "help":
        _arity(args, 0)
        return COMMANDS
    if name == "summary":
        _arity(args, 0)
        return overview(trace)
    if name == "where":
        _arity(args, 0)
        return session.inspect()
    if name == "list":
        _arity(args, 0, 1)
        return list(session.context(count(args[0], maximum=128) if args else 3))
    if name == "warp":
        _arity(args, 2, 3)
        owner = [integer(x) for x in args]
        return _stop(session, session.focus(*owner[:2], lane=owner[2] if len(args) == 3 else 0))
    if name in ("select", "uuid", "cycle"):
        _arity(args, 1, 2)
        stage = args[1] if len(args) == 2 else "schedule"
        if name == "cycle":
            return _stop(session, session.at_cycle(integer(args[0]), stage=stage))
        key = trace.unique(integer(args[0])).key if name == "uuid" else args[0]
        return _stop(session, session.seek(key, stage=stage))
    if name in ("step", "back", "global", "lane"):
        steps, stage = _step(args)
        return _stop(session, session.step(-steps if name == "back" else steps,
                                           all_warps=name == "global", lane_only=name == "lane",
                                           stage=stage))
    if name in ("line", "previous", "next"):
        _arity(args, 0)
        return _stop(session, session.step_source(reverse=name == "previous", over=name == "next"))
    if name == "find":
        return query(session, args)
    if name in ("break", "until"):
        _arity(args, 1, 64)
        if len(args) == 1 and "=" not in args[0] and args[0] not in ("partial", "pending"):
            args = ["pc=" + args[0]]
        selection, tests = select(args, session.symbols)
        number = session.add(selection, conditions=tests, temporary=name == "until")
        if name == "until":
            previous = set(session.disabled)
            session.disabled.update(set(session.breakpoints) - {number})
            try:
                return _stop(session, session.resume())
            finally:
                if number in session.breakpoints:
                    session.remove(number)
                session.disabled = previous
        return {"breakpoint": number}
    if name == "breaks":
        _arity(args, 0)
        return list(_breakpoints(session))
    if name in ("disable", "enable", "delete"):
        _arity(args, 1)
        number = integer(args[0])
        if name == "delete":
            session.remove(number)
        else:
            session.enable(number, name == "enable")
        return list(_breakpoints(session))
    if name in ("continue", "reverse"):
        _arity(args, 0)
        return _stop(session, session.resume(reverse=name == "reverse"))
    if name in ("bookmark", "restore"):
        _arity(args, 1)
        if name == "bookmark":
            session.bookmark(args[0])
            return {"bookmarks": sorted(session.bookmarks)}
        return _stop(session, session.restore(args[0]))
    if name in ("registers", "warp-registers"):
        return session.registers(args or None, all_lanes=name == "warp-registers")
    if name == "history":
        _arity(args, 1, 2)
        lane = integer(args[1]) if len(args) == 2 else session.lane
        return [asdict(sample) for sample in islice(session.bank.history(args[0], lane).changes(), 512)]
    if name == "slice":
        _arity(args, 0, 2)
        lane = integer(args[0]) if args else session.lane
        depth = count(args[1], maximum=64) if len(args) == 2 else 8
        return list(session.bank.dependencies(session.item, lane, max_depth=depth))
    if name == "memory":
        _arity(args, 2)
        start = integer(args[0])
        stop = start + count(args[1], maximum=1 << 40)
        require(stop <= 1 << 64, "wrapping address range")
        return [{"instruction": describe(item, session.symbols), "lanes": hits, "request": asdict(event)}
                for item, event, hits in islice(trace.memory(start, stop), 512)]
    if name == "lines":
        _arity(args, 0, 1)
        size = count(args[0], maximum=65536) if args else 64
        require(session.item.requests, "selected instruction has no memory packets")
        return list(transactions(session.item, line_bytes=size))
    if name == "hot":
        _arity(args, 0, 2)
        mode = args[0] if args else "pc"
        limit = count(args[1]) if len(args) == 2 else 10
        return hotspots(trace, session.symbols, group=mode)[:limit]
    if name == "stages":
        _arity(args, 0)
        return list(stage_costs(trace))
    raise DebugError("command is not implemented")
