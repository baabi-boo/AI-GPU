#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project passive upload ownership taps from the exact P94 board."""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

SOURCE_SHA256="ba4caa5c7a848668918e89ecbe892c63912de18dad9f3db92eea5145840bb113"
OUTPUT_NAME="tb_hbm3e_axi_banked_guarded_rs_span_u64_fill_top.sv"
OUTPUT_SHA256="4ce3a1ac2df92c999f8649620e6bdceac1ad3cf79a84a5012ec34e115928755a"

# Named exact P95 default-width public contract. Inputs are true external
# handshakes; all other additions below are passive observations only.
PINS=(
 ("input","","fill_arm_valid"), ("output","","fill_arm_ready"),
 ("input","[31:0]","fill_arm_epoch"), ("input","[7:0]","fill_arm_awid"),
 ("input","","fill_bind_valid"), ("output","","fill_bind_ready"),
 ("input","[31:0]","fill_bind_epoch"), ("output","","loan_valid"),
 ("input","","loan_ready"), ("output","[31:0]","loan_epoch"),
 ("output","[31:0]","loan_source_base"), ("output","[31:0]","loan_source_end"),
 ("input","","loan_release_valid"), ("output","","loan_release_ready"),
 ("input","[31:0]","loan_release_epoch"),
 ("output","","fill_source_write_paid"), ("output","","fill_source_b_paid"),
 ("output","","fill_source_prepared"), ("output","[3:0]","fill_status"),
 ("output","","fill_lease_active"), ("output","[31:0]","fill_lease_epoch"),
 ("output","","fill_release_fire"), ("output","","fill_quarantined"),
 ("output","","fill_protocol_fault"), ("output","","span_pool_disjoint"),
 ("output","[1:0]","exchange_filter_protocol_fault"),
)
TAPS={
 "lease_aw_fire":"u_fill.aw_fire",
 "lease_b_fire":"u_fill.b_fire",
 "lease_fill_req_fire":"u_fill.fill_req_fire",
 "lease_fill_rsp_fire":"u_fill.fill_rsp_fire",
 "lease_permit_source_fill":"u_fill.permit_source_fill",
 "bulk_filter_fill_capture":"u_bulk_filter.fill_capture_fire",
 "bulk_filter_deny_capture":"u_bulk_filter.deny_capture_fire",
 "bulk_filter_idle":"u_bulk_filter.filter_idle",
 "scalar_filter_deny_capture":"u_scalar_filter.deny_capture_fire",
 "scalar_filter_idle":"u_scalar_filter.filter_idle",
}


def sha(s: bytes) -> str:
    return hashlib.sha256(s).hexdigest()


def project(source: bytes) -> bytes:
    if sha(source)!=SOURCE_SHA256:
        raise ValueError("expected exact P94 passive board")
    t=source.decode("utf-8",errors="strict")
    def replace(old: str,new: str,n: int=1) -> None:
        nonlocal t
        if t.count(old)!=n:
            raise ValueError(f"P95 passive scope changed at {old.splitlines()[0]!r}")
        t=t.replace(old,new,n)
    replace("// Passive board: separate bulk and scalar AXI ports on one modeled RS1 span fabric.",
            "// Passive board: real mounted bulk upload with protected per-client guard ownership.")
    replace("hbm3e_axi_banked_guarded_rs_span_u64_top",
            "hbm3e_axi_banked_guarded_rs_span_u64_fill_top",2)
    a="    input  wire [3:0]                       foreground_busy_hint,"
    before="".join(f"    {direction} wire {width+' ' if width else ''}{name},\n"
                   for direction,width,name in PINS)
    before+="".join(f"    output wire {tap},\n" for tap in TAPS)
    before+="""    // Pre-filter client tuples: 0 bulk, 1 scalar. Existing bridge_* are post-filter fabric tuples.
    output wire [1:0] exchange_req_valid, exchange_req_ready, exchange_req_fire,
    output wire [1:0] exchange_rsp_valid, exchange_rsp_ready, exchange_rsp_fire,
    output wire [1:0] exchange_req_op [2], exchange_rsp_op [2],
    output wire [25:0] exchange_req_beat [2],
    output wire [7:0] exchange_req_tag [2], exchange_rsp_tag [2],
    output wire [511:0] exchange_req_data [2], exchange_rsp_data [2],
    output wire [63:0] exchange_req_strobe [2],
    output wire [1:0] exchange_rsp_corrected, exchange_rsp_error,
"""
    replace(a,before+"\n"+a)
    a="        .foreground_busy_hint, .span_run_valid, .span_run_ready, .span_run_tag,"
    names=[x[-1] for x in PINS]
    bindings="".join("        "+", ".join("."+p for p in names[i:i+4])+",\n"
                     for i in range(0,len(names),4))
    replace(a,bindings+a)
    a="    assign bridge_req_valid = u_dut.req_valid;"
    observe="".join(f"    assign {tap} = u_dut.{source};\n" for tap,source in TAPS.items())
    fields = ("req_valid","req_ready","rsp_valid","rsp_ready","req_op","rsp_op",
              "req_beat","req_tag","rsp_tag","req_data","rsp_data","req_strobe",
              "rsp_corrected","rsp_error")
    for k, inst in enumerate(("u_bulk_filter", "u_scalar_filter")):
        for field in fields:
            observe+=f"    assign exchange_{field}[{k}] = u_dut.{inst}.client_{field};\n"
    observe+="    assign exchange_req_fire = exchange_req_valid & exchange_req_ready;\n"
    observe+="    assign exchange_rsp_fire = exchange_rsp_valid & exchange_rsp_ready;\n"
    replace(a,observe+"\n"+a)
    return t.encode("utf-8")


def main() -> int:
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("p94_board",type=Path)
    p.add_argument("out_dir",type=Path,nargs="?")
    p.add_argument("--check",action="store_true")
    a=p.parse_args()
    if a.check==(a.out_dir is not None):
        p.error("set exactly one of fresh output directory or --check")
    b=project(a.p94_board.read_bytes())
    if sha(b)!=OUTPUT_SHA256:
        raise ValueError("unexpected P95 passive board bytes")
    if not a.check:
        a.out_dir.mkdir(exist_ok=False)
        with (a.out_dir/OUTPUT_NAME).open("xb") as f:
            f.write(b)
    print(OUTPUT_SHA256,len(b),OUTPUT_NAME)
    return 0


if __name__=="__main__":
    raise SystemExit(main())
