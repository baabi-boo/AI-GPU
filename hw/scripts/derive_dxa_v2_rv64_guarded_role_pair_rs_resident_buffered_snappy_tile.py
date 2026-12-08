#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Private opt-in c6 adaptation: recover exact P105 source on inversion."""
from hashlib import sha256
from pathlib import Path
import argparse
import json
import sys

if not __debug__:
    raise RuntimeError("source projection checks require assertions")

OLD="VX_dxa_v2_rv64_guarded_role_pair_rs_resident_snappy_tile"
NEW="VX_dxa_v2_rv64_guarded_role_pair_rs_resident_buffered_snappy_tile"
SOURCE_SHA="024a555c30d153de71839f8e584247f1d14bdc346906001c6a8833ed1644d094"
LEAF_SHA="001b68ed4cf746e6c07d33c4906acc805fd486cd428928f5bd5b2c53f17f3ce2"

def bind_projection(raw):
    ports="""    output wire snapshot_scope_active, snapshot_idle, snapshot_media_error, snapshot_protocol_fault,
    output wire [1:0] snapshot_valid_mask,
    output wire snapshot_demand_fire, snapshot_hit_fire, snapshot_miss_fire,
    output wire snapshot_guard_pay_fire, snapshot_fill_fire,

"""
    a="    // A bad new tuple has no downstream acceptance or fake result."
    assert raw.count(a)==1
    lower=raw.index("        assign req_valid[CLIENT] = dxa_req_valid[d] && bound_scope;")
    upper=raw.index("    end\n\n    // These are the actual private stock/guard scope faults,")
    old=raw[lower:upper]
    assert old.count("assign dxa_req_write[d]")==1
    old=old.replace("        assign rsp_op[CLIENT] = {1'b0, fg_rsp_write[CLIENT]};\n","")
    original=raw[lower:upper]
    common="""        assign rsp_op[CLIENT] = {1'b0, fg_rsp_write[CLIENT]};
        if (d == 2) begin : g_snapshot
            wire buffer_ready;
            assign dxa_req_ready[d] = bound_scope && buffer_ready;
            assign dxa_req_write[d] = 1'b0;
            VX_dxa_v2_guarded_source_read_buffer #(
                .GUARD_TAG_WIDTH(GUARD_TAG_BITS)
            ) u_source_buffer (
                .clk, .reset,
                .scope_open_fire(route_joint_fire), .scope_close_fire(scope_clear_fire),
                .scope_lease_active((|(fill_lease_active & route_mask))
                    && fill_lease_epoch[selected_slot] == selected_source_epoch),
                .scope_transport_fault(dxa_underlying_scope_fault),
                .scope_slot(selected_slot), .scope_source_epoch(selected_source_epoch),
                .scope_group_epoch(selected_group_epoch), .scope_source_base(selected_source_base),
                .scope_source_end(selected_source_end),
                .client_req_valid(dxa_req_valid[d] && bound_scope), .client_req_ready(buffer_ready),
                .client_req_op(dxa_req_op[d]), .client_req_beat(dxa_req_beat[d]),
                .client_req_tag(dxa_req_tag[d]), .client_req_data(dxa_req_data[d]),
                .client_req_strobe(dxa_req_strobe[d]),
                .client_rsp_valid(dxa_rsp_valid[d]), .client_rsp_ready(dxa_rsp_ready[d]),
                .client_rsp_op(dxa_rsp_op[d]), .client_rsp_tag(dxa_rsp_tag[d]),
                .client_rsp_data(dxa_rsp_data[d]), .client_rsp_corrected(dxa_rsp_corrected[d]),
                .client_rsp_error(dxa_rsp_error[d]),
                .guard_req_valid(req_valid[CLIENT]), .guard_req_ready(req_ready[CLIENT]),
                .guard_req_op(req_op[CLIENT]), .guard_req_beat(req_beat[CLIENT]),
                .guard_req_tag(req_tag[CLIENT]), .guard_req_data(req_data[CLIENT]),
                .guard_req_strobe(req_strobe[CLIENT]),
                .guard_rsp_valid(guard_rsp_valid[CLIENT]), .guard_rsp_ready(guard_rsp_ready[CLIENT]),
                .guard_rsp_op(rsp_op[CLIENT]), .guard_rsp_tag(rsp_tag[CLIENT]),
                .guard_rsp_data(rsp_data[CLIENT]), .guard_rsp_corrected(rsp_corrected[CLIENT]),
                .guard_rsp_error(rsp_error[CLIENT]),
                .scope_active(snapshot_scope_active), .idle(snapshot_idle),
                .scope_read_error(snapshot_media_error), .protocol_fault(snapshot_protocol_fault),
                .snapshot_valid_mask, .demand_fire(snapshot_demand_fire), .hit_fire(snapshot_hit_fire),
                .miss_fire(snapshot_miss_fire), .guard_pay_fire(snapshot_guard_pay_fire),
                .snapshot_fill_fire
            );
        end else begin : g_metadata_direct
"""
    unchanged="".join(("    "+line if line.strip() else line) for line in old.splitlines(keepends=True))
    end="                         || (|router_protocol_fault[6:4]);\n"
    return (
        ("module "+OLD+" import","module "+NEW+" import"),
        ("    output wire scope_reserve_fire, route_joint_fire, scope_clear_fire,\n\n",
         "    output wire scope_reserve_fire, route_joint_fire, scope_clear_fire,\n\n"+ports),
        ("    wire [2:0] dxa_rsp_corrected, dxa_rsp_error, dxa_route_fault, dxa_req_write;\n",
         "    wire [2:0] dxa_rsp_corrected, dxa_rsp_error, dxa_route_fault, dxa_req_write;\n"
         "    wire dxa_underlying_scope_fault;\n"),
        (original,common+unchanged+"        end\n"),
        ("    wire dxa_scope_fault = tile_protocol_fault","    assign dxa_underlying_scope_fault = tile_protocol_fault"),
        (end,end+"    wire dxa_scope_fault = dxa_underlying_scope_fault || snapshot_protocol_fault;\n"),
    )

def apply(raw, edits, inverse=False):
    for old,new in reversed(edits) if inverse else edits:
        a,b=(new,old) if inverse else (old,new)
        if raw.count(a)!=1: raise ValueError(f"projection missing unique anchor {a[:80]!r}")
        raw=raw.replace(a,b,1)
    return raw

def main():
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    p.add_argument("--source",type=Path,required=True)
    p.add_argument("--buffer",type=Path,required=True)
    p.add_argument("--emit",choices=("top","manifest"),required=True)
    args=p.parse_args()
    before=args.source.read_bytes()
    if sha256(before).hexdigest()!=SOURCE_SHA or sha256(args.buffer.read_bytes()).hexdigest()!=LEAF_SHA:
        raise ValueError("P105/P106 dependency pin changed")
    raw=before.decode()
    edits=bind_projection(raw)
    generated=apply(raw,edits)
    if apply(generated,edits,True)!=raw:
        raise ValueError("inverse did not restore the exact predecessor")
    data=generated.encode()
    if args.emit=="manifest":
        data=(json.dumps({"source_sha256":SOURCE_SHA,"buffer_sha256":LEAF_SHA,
                          "projected_sha256":sha256(data).hexdigest(),
                          "inverse_verified":True,"edit_count":len(edits),
                          "artifact":NEW+".sv"},sort_keys=True,separators=(",",":"))+"\n").encode()
    sys.stdout.buffer.write(data)
    return 0

if __name__=="__main__":
    raise SystemExit(main())
