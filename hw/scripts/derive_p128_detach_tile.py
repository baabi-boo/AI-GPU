#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Carry exact current P66 scope to the real optional pair collector."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

OLD = "VX_dxa_v2_rv64_guarded_role_pair_tile_failure_discard_abort_tombstone"
NEW = "VX_dxa_rv64_guarded_tile_detach_receipts"
PAIR_OLD = "VX_dxa_v2_rv64_guarded_role_pair_service_abort_tombstone"
PAIR_NEW = "VX_dxa_rv64_guarded_pair_detach_receipts"
PIN = "09d1286977c80ca03c63c848957b25720e3656eabab8272c08633f32c4e43749"
IDENTITY = {
    "epoch": "[TAG_WIDTH-1:0]", "seq": "[1:0][31:0]", "role_mask": "[2:0]",
    "source_base": "[31:0]", "source_end": "[31:0]",
    "metadata_base": "[31:0]", "metadata_end": "[31:0]",
}
PORTS = (
    ("input", "", "current_safe"), ("input", "", "hard_fault"),
    ("input", "", "apply"), ("input", "", "permit"),
    ("output", "", "ready"), ("output", "", "take"),
    *(("input", width, name) for name, width in IDENTITY.items()),
    ("output", "[2:0]", "capture_mask"), ("output", "", "detached"),
    ("output", "", "source_collected"), ("output", "", "raw_withdrawn"),
    ("output", "", "integrity_fault"), ("output", "", "host_paid"),
    ("output", "", "pair_rsp_pending"), ("output", "", "physical_scope_safe"),
    ("output", "", "ack_valid"), ("input", "", "ack_ready"),
    *(("output", width, "ack_" + name) for name, width in IDENTITY.items()),
    ("output", "[2:0]", "ack_before_mask"), ("output", "[2:0]", "ack_after_mask"),
    ("output", "[1:0]", "ack_status"),
)
PAIR_PORTS = {
    **{name: "detach_exec_" + name for _, _, name in PORTS
       if name not in ("host_paid", "pair_rsp_pending", "physical_scope_safe")},
    "host_paid": "host_paid_q",
    "current_safe": "detach_exec_current_safe && detach_exec_physical_scope_safe",
    "hard_fault": "detach_exec_hard_fault || tile_protocol_fault || hard_fault_now",
}

def exact(s, old, new):
    if s.count(old) != 1:
        raise ValueError(f"nonunique P128 tile anchor: {old!r}")
    return s.replace(old, new, 1)

def project(raw):
    if sha256(raw).hexdigest() != PIN:
        raise ValueError("not the exact mounted P121 tile source")
    decl = "    input wire abort_exec_valid,\n"
    link = "        .abort_pair_execution_quiesced(abort_exec_quiesced),\n"
    actual = "    assign abort_exec_ready = abort_exec_current_scope_ok && abort_pair_ready;\n"
    old = raw.decode("utf-8")
    plan = [
        ("module " + OLD + " ", "module " + NEW + " "),
        (decl, "".join(f"    {d} wire {w+' ' if w else ''}detach_exec_{n},\n"
                      for d,w,n in PORTS) + decl),
        (actual, actual + """    assign detach_exec_host_paid = !reset && host_paid_q;
    assign detach_exec_pair_rsp_pending = !reset && pair_rsp_valid;
    assign detach_exec_physical_scope_safe = abort_exec_current_scope_ok && !pair_rsp_valid;
`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        detach_exec_take |-> detach_exec_physical_scope_safe && detach_exec_host_paid
            && !detach_exec_pair_rsp_pending && !group_retire_fire && group_quarantined
            && (&abort_exec_quiesced) && detach_exec_capture_mask == 3'b111);
    assert property (@(posedge clk) disable iff (reset)
        detach_exec_take |=> detach_exec_detached && detach_exec_capture_mask == 0
            && group_quarantined && lease_active && (&abort_exec_quiesced)
            && $stable({lease_epoch, lease_member_seq}));
`endif
"""),
        ("    " + PAIR_OLD + " #(", "    " + PAIR_NEW + " #("),
        (link, link + "".join(f"        .detach_pair_{p}({q}),\n" for p,q in PAIR_PORTS.items())),
    ]
    new = old
    for a,b in plan:
        new = exact(new,a,b)
    rewind = new
    for a,b in reversed(plan):
        rewind = exact(rewind,b,a)
    if rewind != old:
        raise ValueError("the tile cannot reconstruct the exact ancestor")
    return new.encode("utf-8"), len(plan)

def main():
    p = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    p.add_argument("source",type=Path)
    p.add_argument("output",type=Path)
    a = p.parse_args()
    if a.source.name != OLD + ".sv" or a.output.name != NEW + ".sv":
        raise ValueError("incorrect fixed tile role")
    data, sites = project(a.source.read_bytes())
    with a.output.open("xb") as out:
        out.write(data)
    print(json.dumps({"input":PIN,"output":sha256(data).hexdigest(),"edits":sites,"ports":len(PORTS),"inverse":True}))
if __name__ == "__main__":
    main()
