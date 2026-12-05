# SPDX-License-Identifier: Apache-2.0
"""Synthetic native stdout for runner unit tests. Not a hardware proof receipt."""


def synthetic_native(mode, depth):
    if mode not in ("yosys_sat", "yosys_sat_seq"):
        raise ValueError(mode)
    base = mode == "yosys_sat"
    solve = "Solving problem with 7 variables and 8 clauses.."
    lines = ["4. Executing SAT pass (solving SAT problems in the circuit)."]
    for i in range(1, depth + 1):
        if base:
            lines.append(f"** Trying induction with length {i} **")
        lines += [
            f"Setting up time step {i}:",
            "Imported 4 cells to SAT database.",
            r"Import constraint from assume cell: \premise when \enable.",
            r"Import proof for assert: \property when \enable.",
        ]
        if base:
            lines.extend((f"[base case {i}] {solve}", f"Base case for induction length {i} proven."))
    if base:
        lines.append(f"Reached maximum number of time steps -> proved base case for {depth} steps: SUCCESS!")
    else:
        lines.extend((solve, "SAT proof finished - no model found: SUCCESS!"))
    lines += [
        "End of script. Logfile hash: abcdef0123, time: 0.01s, user: 0.01s, system: 0.00s, MEM: 14.52 MB peak",
        "Yosys 0.69 (git sha1 9f75ca1f9, Release, GNU /usr/bin/c++ 11.4.0)",
        "Time spent: 99% 1x sat (0 sec), 0% 1x check (0 sec), ...",
    ]
    return "\n".join(lines) + "\n"
