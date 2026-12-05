# SPDX-License-Identifier: Apache-2.0
"""Classify a single native Yosys SAT assertion-pass stdout, without running Yosys."""
from collections import Counter
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class Receipt:
    passed: bool
    reason: str
    frames_seen: tuple
    assertions: tuple
    assumptions: tuple
    base_proven: tuple
    steps_checked: int  # accepted steps, not merely configured or attempted


PASS_HEADER = re.compile(r"[0-9]+(?:\.[0-9]+)*\. Executing SAT pass \(solving SAT problems in the circuit\)\.")
PROBLEM = r"Solving problem with [1-9][0-9]* variables and [1-9][0-9]* clauses\.\."
END = re.compile(r"End of script\. Logfile hash: [a-f0-9]{10}, time: [0-9]+(?:\.[0-9]+)?s, user: [0-9]+(?:\.[0-9]+)?s, system: [0-9]+(?:\.[0-9]+)?s, MEM: [0-9]+(?:\.[0-9]+)? MB peak")
VERSION = re.compile(r"Yosys [0-9]+(?:\.[0-9]+)+[^\r\n]* \(git sha1 [0-9a-f]+, [^\r\n]+\)")
TIMING_ITEM = r"[0-9]{1,3}% [1-9][0-9]*x [A-Za-z0-9_.$+-]+ \([0-9]+ sec\)"
TIMING = re.compile(r"Time spent: " + TIMING_ITEM + "(?:, " + TIMING_ITEM + r")*(?:, \.\.\.)?")
BANNER = re.compile(r"[ $/|_\\]+")
SEQ_SUCCESS = "SAT proof finished - no model found: SUCCESS!"


def parse_native(stdout, *, mode, depth, returncode, timed_out,
                 expected_assertions=None, expected_assumptions=None):
    """Validate bounded native assertion evidence; optional expected counts are per frame."""
    frames, ass, asm, proven, cells = [], [], [], [], []
    baseline = None
    state = "ready"
    terminal = (f"Reached maximum number of time steps -> proved base case for {depth} steps: SUCCESS!"
                if mode == "yosys_sat" else SEQ_SUCCESS)

    def result(reason, ok=False):
        return Receipt(ok, reason, tuple(frames), tuple(sum(c.values()) for c in ass),
                       tuple(sum(c.values()) for c in asm), tuple(proven),
                       len(frames) if ok else 0)

    def check_frame():
        nonlocal baseline
        if not frames or not cells[-1] or not ass[-1]:
            return False
        x, y = sum(ass[-1].values()), sum(asm[-1].values())
        if expected_assertions is not None and x != expected_assertions:
            return False
        if expected_assumptions is not None and y != expected_assumptions:
            return False
        inventory = (ass[-1], asm[-1])
        if baseline is None:
            baseline = inventory
        return baseline == inventory

    if mode not in ("yosys_sat", "yosys_sat_seq") or type(depth) is not int or depth < 1:
        return result("invalid mode/depth")
    if any(n is not None and (type(n) is not int or n < 0)
           for n in (expected_assertions, expected_assumptions)):
        return result("invalid expected per-frame count")
    if timed_out is not False or type(returncode) is not int or returncode != 0:
        return result("timeout or missing/nonzero exit status")
    if not isinstance(stdout, str) or not stdout.endswith("\n"):
        return result("missing stdout or unterminated final line")
    lines = stdout.splitlines()
    heads = [i for i, line in enumerate(lines) if PASS_HEADER.fullmatch(line)]
    if len(heads) != 1:
        return result("expected exactly one native SAT pass")
    if any(line.startswith(("ERROR:", "End of script.", "SAT proof finished ",
                            "SAT solving finished ", "Reached maximum number of time steps"))
           for line in lines[:heads[0]]):
        return result("error or earlier terminal before SAT pass")
    for line in lines[heads[0]+1:]:
        if state == "end":
            if not VERSION.fullmatch(line):
                return result("missing native Yosys version footer")
            state = "version"
        elif state == "version":
            if not TIMING.fullmatch(line):
                return result("missing native timing footer")
            state = "eof"
        elif state == "eof":
            if line.strip():
                return result("trailing output after native footer")
        elif state == "terminal":
            if END.fullmatch(line):
                state = "end"
            elif line and not BANNER.fullmatch(line):
                return result("unexpected content after terminal")
        elif not line:
            continue
        elif line.startswith("Using SAT solver ") and state == "ready":
            continue
        elif (m := re.fullmatch(r"\*\* Trying induction with length ([1-9][0-9]*) \*\*", line)):
            if mode != "yosys_sat" or state not in ("ready", "proven") or int(m[1]) != len(frames)+1:
                return result("unexpected induction frame")
            state = "trying"
        elif (m := re.fullmatch(r"Setting up time step ([1-9][0-9]*):", line)):
            n = int(m[1])
            if mode == "yosys_sat_seq":
                if state not in ("ready", "frame") or (frames and not check_frame()):
                    return result("incomplete preceding sequential frame")
            elif state != "trying":
                return result("incomplete preceding base frame")
            if n != len(frames)+1 or n > depth:
                return result("missing, duplicate, extra or out-of-order frame")
            frames.append(n); ass.append(Counter()); asm.append(Counter()); cells.append(0)
            state = "frame"
        elif state == "frame" and (m := re.fullmatch(r"Imported ([1-9][0-9]*) cells to SAT database\.", line)):
            if cells[-1]:
                return result("duplicate frame cell import")
            cells[-1] = int(m[1])
        elif state == "frame" and (m := re.fullmatch(r"Import (proof for assert|constraint from assume cell): (.+) when (.+)\.", line)):
            (ass if m[1] == "proof for assert" else asm)[-1][m[2], m[3]] += 1
        elif state == "frame" and line.startswith(("Final constraint equation: ", "Import set-constraint from init attribute: ", "Final init constraint equation: ")):
            continue
        elif (m := re.fullmatch(r"\[base case ([1-9][0-9]*)\] " + PROBLEM, line)):
            if mode != "yosys_sat" or state != "frame" or int(m[1]) != frames[-1] or not check_frame():
                return result("invalid base solve or frame inventory")
            state = "solving"
        elif (m := re.fullmatch(r"Base case for induction length ([1-9][0-9]*) proven\.", line)):
            if mode != "yosys_sat" or state != "solving" or int(m[1]) != frames[-1]:
                return result("base proof without matching solve")
            proven.append(frames[-1]); state = "proven"
        elif re.fullmatch(PROBLEM, line):
            if mode != "yosys_sat_seq" or state != "frame" or len(frames) != depth or not check_frame():
                return result("invalid sequential solve or frame inventory")
            state = "solving"
        elif line == terminal:
            expected = "proven" if mode == "yosys_sat" else "solving"
            if state != expected or len(frames) != depth:
                return result("premature terminal")
            state = "terminal"
        else:
            return result("unexpected native SAT output")
    return result("validated native bounded proof", True) if state == "eof" else result("missing terminal or truncated native footer")
