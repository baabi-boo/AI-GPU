#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project the passive P95 mount board onto the separately bound burst owner."""
from __future__ import annotations

import argparse
from hashlib import sha256
from pathlib import Path

BASE = "hbm3e_axi_banked_guarded_rs_span_u64_fill_top"
NEW = "hbm3e_axi_banked_guarded_rs_span_u64_fill_burst_top"
INPUT_SHA256 = "4ce3a1ac2df92c999f8649620e6bdceac1ad3cf79a84a5012ec34e115928755a"
OUTPUT_SHA256 = "c8c97f330073ecaddb8ea945f41af57733ed68e592b385f778c6a44aead83ee6"
EDITS = (
    (BASE.encode(), NEW.encode(), 2),
    (b"    output wire fill_source_write_paid,\n",
     b"    output wire fill_source_write_paid,\n"
     b"    output wire [1:0] fill_source_write_paid_mask,\n"
     b"    output wire [7:0] fill_source_paid_prefix_bytes,\n", 1),
    (b"    output wire lease_aw_fire,\n",
     b"    output wire lease_aw_fire,\n"
     b"    output wire lease_w_fire,\n"
     b"    output wire [25:0] lease_permit_source_beat,\n", 1),
    (b"        .fill_source_b_paid, .fill_source_prepared, .fill_status, .fill_lease_active,",
     b"        .fill_source_write_paid_mask, .fill_source_paid_prefix_bytes,\n"
     b"        .fill_source_b_paid, .fill_source_prepared, .fill_status, .fill_lease_active,", 1),
    (b"    assign lease_aw_fire = u_dut.u_fill.aw_fire;\n",
     b"    assign lease_aw_fire = u_dut.u_fill.aw_fire;\n"
     b"    assign lease_w_fire = u_dut.u_fill.w_fire;\n"
     b"    assign lease_permit_source_beat = u_dut.u_fill.permit_source_beat;\n", 1),
)

def apply(raw: bytes, reverse: bool = False) -> bytes:
    for a, b, n in (reversed(EDITS) if reverse else EDITS):
        old, new = (b, a) if reverse else (a, b)
        if raw.count(old) != n:
            raise ValueError(f"passive board context mismatch for {old[:60]!r}")
        raw = raw.replace(old, new)
    return raw

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("source", type=Path)
    ap.add_argument("out", type=Path)
    a = ap.parse_args()
    if not a.source.is_file() or a.source.is_symlink() or a.source.name != "tb_" + BASE + ".sv":
        raise ValueError("expected exact regular passive P95 board")
    raw = a.source.read_bytes()
    if sha256(raw).hexdigest() != INPUT_SHA256:
        raise ValueError("incorrect original P95 board")
    output = apply(raw)
    if sha256(output).hexdigest() != OUTPUT_SHA256 or apply(output, reverse=True) != raw:
        raise ValueError("burst board digest or inverse mismatch")
    a.out.mkdir()
    target = a.out / ("tb_" + NEW + ".sv")
    with target.open("xb") as f:
        f.write(output)
    print(OUTPUT_SHA256, target.name)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
