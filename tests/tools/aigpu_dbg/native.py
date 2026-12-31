# SPDX-License-Identifier: Apache-2.0
"""Cross-check a successful debug-level-three RV64 tile dxa_copy -d1 capture."""

from argparse import ArgumentParser
from pathlib import Path
import gzip
import json
import subprocess
import sys
import tempfile

from tools.aigpu_dbg import Bank, Session, Symbols, Trace, compare, inspect_trace
from tools.aigpu_dbg.binary import require
from tools.aigpu_dbg.commands import execute
from tools.aigpu_dbg.symbols import hotspots
from tools.aigpu_dbg.selection import Selection


def main():
    parser = ArgumentParser()
    parser.add_argument("log", type=Path)
    parser.add_argument("image", type=Path)
    args = parser.parse_args()
    trace = Trace.open(args.log, strict=True)
    symbols = Symbols.open(args.image)
    checked, issues = trace.validate_image(symbols.image, strict=True)
    require(checked and not issues and trace.passed, "fetch mismatch or failed run")
    require(trace.summary.completed == trace.summary.count, "incomplete instruction stream")
    perf, = (result for result in trace.results if result.status == "perf")
    require(perf.instructions == trace.summary.count, "retirement count mismatch")
    require(sum(len(item.commits) for item in trace.instructions) > trace.summary.count,
            "expected a split commit")
    require(len(trace.launches) == 16 and len(trace.transfers) == 16, "wrong tile size")
    for owner in trace.warps:
        bank = Bank(trace, *owner)
        require(len(bank.snapshot(["sp"])[0]["values"]) == 8, "unexpected register width")
    gather = list(Selection(operation="WGATHER").select(trace))
    require(len(gather) == 8 and all(i.committed_mask == 0xee for i in gather),
            "inactive source lanes must be zero and four")
    require(sum(site["instructions"] for site in hotspots(trace, symbols, group="function"))
            == perf.instructions, "symbol grouping mismatch")
    report = inspect_trace(trace)
    require(report.coverage["accesses"] == 960, "unexpected LSU coverage")
    cursor = Session(trace, symbols)
    execute(cursor, "break operation=DXA.ISSUE")
    execute(cursor, "continue")
    require(cursor.item.mnemonic == "DXA.ISSUE", "wrong breakpoint hit")
    require(execute(cursor, "slice 0 4"), "no dependence information")
    require(execute(cursor, "warp-registers x31")[0]["values"][0]["value"], "missing x31")
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
        zipped = Path(temp) / "trace.gz"
        with gzip.open(zipped, "wb") as out:
            out.write(args.log.read_bytes())
        require(compare(trace, Trace.open(zipped)).same, "gzip changed comparison")
        cli = [sys.executable, "-m", "tools.aigpu_dbg", "--compact"]
        data = subprocess.check_output([*cli, "summary", zipped, "--image", args.image, "--strict"])
        require(json.loads(data)["summary"]["completed"] == perf.instructions, "CLI summary mismatch")
        data = subprocess.check_output([*cli, "debug", args.log, "-c", "until operation=DXA.ISSUE",
                                        "-c", "slice", "-c", "warp-registers x31"])
        require(len(json.loads(data)) == 3, "CLI commands incomplete")
    print(f"Matched {checked} fetch words, {perf.instructions} instructions and 960 lane accesses")


if __name__ == "__main__":
    main()
