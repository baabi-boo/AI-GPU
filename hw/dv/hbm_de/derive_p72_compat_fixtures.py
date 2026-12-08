# SPDX-License-Identifier: Apache-2.0
"""Preserve both published P70 trajectories after one shared fabric facade."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

MODES = {
    "five": (
        "tb_dxa_v2_rv64_guarded_role_pair_hbm_tile", "u_tile_hbm",
        "d27c9166a923a0156342ea9198813340cf4403989fa7cf3531d4a98c47432d13",
        "446c87f94f86f0b30f77a67fe44a30cf8ed8f1ecd2b6a22c5abc6ed1f4969dbc",
        "b0a51f1f9efeb007fdd599fb3d42110fa1203fa9ccab8432dabead78010cabfb",
    ),
    "six": (
        "tb_dxa_v2_rv64_guarded_role_pair_boot_tile", "u_boot_tile",
        "b2d632b8d187a6307d4d8a209ff31f77648b8317cdb5331ad040e5d64e1226f1",
        "6a2c3c3d998150215a5fc2065d42a1e4fdcbff782e5f2c4ac4d70620baef948b",
        "f47971ef095aafcaa792ac7f8ba910b6799aa269ac54b190e417b66103d5df82",
    ),
}
INVENTORY = {"u_tile": 197, "u_hbm": 13, "ordinary_if": 12,
             **{f"guard_req_{name}": 1 for name in ("beat","data","op","ready","strobe","tag","valid")},
             **{f"guard_rsp_{name}": 1 for name in ("corrected","data","error","op","ready","tag","valid")}}

def digest(data):
    return sha256(data).hexdigest()

def derive(mode, old, dest):
    stem, instance, sv_before, cpp_expected, sv_after = MODES[mode]
    sv, cpp = stem + "_top.sv", stem + ".cpp"
    if old == dest or dest.exists():
        raise ValueError("compatibility output must be a fresh directory")
    source = (old / sv).read_bytes()
    bench = (old / cpp).read_bytes()
    if digest(source) != sv_before or digest(bench) != cpp_expected:
        raise ValueError("source-bound published mode fixtures changed")
    prefix = (instance + ".u_fabric.").encode()
    expr = rb"\b" + re.escape(prefix) + rb"([A-Za-z_][A-Za-z_0-9]*)"
    actual = Counter(x.decode("ascii") for x in re.findall(expr, source))
    if actual != Counter(INVENTORY) or source.count(prefix) != 236:
        raise ValueError("passive hierarchy boundary changed")
    new_prefix = prefix + b"u_core."
    edited, count = re.subn(rb"\b" + re.escape(prefix), new_prefix, source)
    if count != 236 or edited.replace(new_prefix, prefix) != source or digest(edited) != sv_after:
        raise ValueError("compatibility transform did not preserve all other text")
    dest.mkdir(parents=False)
    (dest / sv).write_bytes(edited)
    (dest / cpp).write_bytes(bench)
    return {"mode": mode, "passive_rewrites": count, "source_sha256": {sv: sv_before, cpp: cpp_expected},
            "output_sha256": {sv: sv_after, cpp: cpp_expected}}

if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] not in MODES:
        raise SystemExit("usage: derive_p72_compat_fixtures.py <five|six> <pinned-input-dir> <fresh-output-dir>")
    print(json.dumps(derive(sys.argv[1], Path(sys.argv[2]).resolve(), Path(sys.argv[3]).resolve()), sort_keys=True))
