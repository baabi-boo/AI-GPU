#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Move only the qualified P68 test's passive taps through the P70 fabric."""

import argparse
from collections import Counter
import hashlib
from pathlib import Path
import re

BASENAME = "tb_dxa_v2_rv64_guarded_role_pair_hbm_tile"
SV_FILE = BASENAME + "_top.sv"
CPP_FILE = BASENAME + ".cpp"
P68_SV_SHA256 = "1de8026957bccd130a6d29fd72ecc28a943ad3cdcdb085921504f35c48cad415"
P68_CPP_SHA256 = "446c87f94f86f0b30f77a67fe44a30cf8ed8f1ecd2b6a22c5abc6ed1f4969dbc"
REBIND_SV_SHA256 = "d27c9166a923a0156342ea9198813340cf4403989fa7cf3531d4a98c47432d13"

ROOT = b"u_tile_hbm."
REBIND = ROOT + b"u_fabric."
ACCESS = re.compile(rb"(?<![A-Za-z0-9_$])u_tile_hbm\.([A-Za-z_][A-Za-z0-9_$]*)")
ALLOWED_ACCESS = {
    b"u_tile": 197,
    b"u_hbm": 13,
    b"ordinary_if": 12,
    b"guard_req_valid": 1,
    b"guard_req_ready": 1,
    b"guard_req_op": 1,
    b"guard_req_beat": 1,
    b"guard_req_tag": 1,
    b"guard_req_data": 1,
    b"guard_req_strobe": 1,
    b"guard_rsp_valid": 1,
    b"guard_rsp_ready": 1,
    b"guard_rsp_op": 1,
    b"guard_rsp_tag": 1,
    b"guard_rsp_data": 1,
    b"guard_rsp_corrected": 1,
    b"guard_rsp_error": 1,
}
EXPECTED_CHANGES = 236


def require_digest(data, expected, label):
    actual = hashlib.sha256(data).hexdigest()
    if actual != expected:
        raise ValueError(f"{label}: SHA256 {actual} != {expected}")


def adapt(sv, cpp):
    require_digest(sv, P68_SV_SHA256, SV_FILE)
    require_digest(cpp, P68_CPP_SHA256, CPP_FILE)
    access = Counter(ACCESS.findall(sv))
    if access != ALLOWED_ACCESS:
        raise ValueError(f"unexpected P68 passive member inventory: {access}")
    rebound, changes = ACCESS.subn(lambda match: REBIND + match[1], sv)
    if changes != EXPECTED_CHANGES or rebound.replace(REBIND, ROOT) != sv:
        raise ValueError("P70 rebinding changed bytes beyond the 236 allowed passive scopes")
    require_digest(rebound, REBIND_SV_SHA256, "P70 legacy fixture")
    return rebound, cpp


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("p68_generated", type=Path, help="exact generated P68 fixture directory")
    parser.add_argument("output", type=Path, help="new output directory")
    args = parser.parse_args()
    sv, cpp = adapt((args.p68_generated / SV_FILE).read_bytes(),
                    (args.p68_generated / CPP_FILE).read_bytes())
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / SV_FILE).write_bytes(sv)
    (args.output / CPP_FILE).write_bytes(cpp)
    print(f"PASS p70_legacy_p68_fixture rewritten={EXPECTED_CHANGES} "
          f"sv_sha256={REBIND_SV_SHA256} cpp_sha256={P68_CPP_SHA256}")


if __name__ == "__main__":
    main()
