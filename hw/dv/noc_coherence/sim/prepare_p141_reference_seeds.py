#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Regenerate only the already verified P137/P133 passive board and driver seeds."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
from types import ModuleType

P137 = "hw/dv/noc_coherence/sim/run_p2_clean_paired_buffer_guarded_rs_soc.py"
P137_SHA = "60e3fb7eb38f922300130058398fe0cb529bf92cca2c751991dba9a5a8746397"
BOARD_SHA = "497fd543dac389b9f68cda7f04b1ad6667214407bb7932b25a65efa45bd02d71"
P133_CPP_SHA = "dff85df6ab6bc5dcc3e4403866cf30a56a56f6a4e4ff8915cfbde0e622679aae"
SAFE = re.compile(r"[a-z0-9-]+")


def need(ok, text):
    if not ok:
        raise ValueError(text)


class SeedGate:
    def __init__(self, out, pinned, exact_names):
        self.out, self.steps, self.exact_names = out, {}, tuple(exact_names)
        self.pinned = {str(key): digest for key, digest in pinned.items()}

    def step(self, name, args, *, timeout):
        argv = list(map(str, args))
        options = ("-B",) if name in self.exact_names[:8] else ("-I", "-S", "-B")
        program_at = 1 + len(options)
        need(SAFE.fullmatch(name) and len(self.steps) < len(self.exact_names)
             and name == self.exact_names[len(self.steps)] and name not in self.steps
             and argv[:program_at] == [sys.executable, *options] and argv[program_at] in self.pinned,
             f"unexpected or repeated reference-only step: {name}")
        program = argv[program_at]
        need(sha256(Path(program).read_bytes()).hexdigest() == self.pinned[program],
             f"changed exact ancestor projector: {program}")
        result = subprocess.run(argv, capture_output=True, text=True,
                                timeout=timeout, check=True, cwd=self.out, env={"PATH":"/usr/bin:/bin","LC_ALL":"C","XLEN":"64","PYTHONDONTWRITEBYTECODE":"1"})
        need(not result.stderr, f"ancestor projector {name} returned a diagnostic")
        self.steps[name] = {"argv": argv, "stdout_sha256": sha256(result.stdout.encode()).hexdigest()}
        return result.stdout


def run(args):
    source, output = args.source_root, args.out_dir
    need(source.is_absolute() and source.resolve(strict=True) == source
         and output.is_absolute() and output.resolve() == output and not output.is_relative_to(source),
         "require canonical source and fresh out-of-tree output")
    parent = source / P137
    raw = parent.read_bytes()
    need(parent.resolve(strict=True) == parent and sha256(raw).hexdigest() == P137_SHA,
         "incorrect sealed P137 recipe source")
    older = ModuleType("_p141_pinned_p137")
    older.__file__ = str(parent)
    exec(compile(raw, str(parent), "exec"), vars(older))
    need(older.ROOT == source and older.RUNNER == parent, "wrong exact P137 rooted source")
    context = older.load_context()
    evidence = older.seal(context)
    paths, pins = older.source_roles(context, evidence)
    output.mkdir()
    gate = SeedGate(output, {path: pins[role] for role, path in paths.items()}, context[11][5:])
    generated, receipts = older.project(context, gate, output, sys.executable, paths)
    need(len(gate.steps) == 33 and tuple(gate.steps) == tuple(context[11][5:]) and set(receipts) <= set(gate.steps)
         and all(receipts[key] == gate.steps[key]["stdout_sha256"] for key in receipts),
         "unexpected ancestor projection-only step count or receipt")
    board = generated[older.BOARD]
    drivers = [path for key, path in generated.items() if key.endswith("/tb_p2_clean_paired_permission_guarded_rs_soc_top.cpp")]
    need(len(drivers) == 1, "missing exact P133 mounted driver seed")
    driver = drivers[0]
    need(sha256(board.read_bytes()).hexdigest() == BOARD_SHA
         and sha256(driver.read_bytes()).hexdigest() == P133_CPP_SHA,
         "bad source-bound passive board or P133 driver seed")
    view = {"schema_version": 1, "source_role": P137, "source_sha256": P137_SHA,
            "board": str(board), "driver": str(driver), "steps": gate.steps}
    (output / "reference-seeds.json").write_text(json.dumps(view, sort_keys=True, indent=2) + "\n")
    print(json.dumps({"board": str(board), "driver": str(driver), "derivation_steps": len(gate.steps)}, sort_keys=True))


def main():
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--source-root", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()
    try:
        run(args)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        parser.exit(1, f"P141 reference seeds: {error}\n")


if __name__ == "__main__":
    main()
