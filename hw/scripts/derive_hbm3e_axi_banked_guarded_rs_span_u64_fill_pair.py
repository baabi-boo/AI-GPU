#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Compose the two-source paid host owner on the exact P102 mounted array."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

OLD="VX_hbm3e_axi_banked_guarded_rs_span_u64_fill_burst_top"
TOP="VX_hbm3e_axi_banked_guarded_rs_span_u64_fill_pair_top"
OWNER="VX_dxa_v2_guarded_host_fill_pair"
FILTER="VX_hbm3e_guarded_exchange_burst_write_filter"
INPUTS={
 OLD+".sv":"f4b7291be214cb20f39907d1d0bbf8c50079ad35ac102d08c2fbad3404184454",
 OWNER+".sv":"14bf14d78e0644e331792cc665f5ad47a70ac7b4dc2c6b0dd5de8dc5375631b6",
 FILTER+".sv":"c1e2282a37c82aac17e626a4139b63f0b74f918bea49ffa9279adec276d31432",
}
OUTPUT_SHA256="81944bdecaca2aeeaad3c461fa7acc82011a308795c13f6be6907e5f73b6c24d"

_HEADER=b"""// One mounted RS domain with two protected, independently resident source windows.
// The serial old AXI writer and scalar/read/maintenance paths remain genuine.
// Each lease needs two matching writes and the original accepted B for that slot.
// No stock execution, concurrent AXI writes, rollback, or physical qualification.
"""
_BOUNDS=b"""    localparam logic [1:0][25:0] SOURCE_BEAT =
        {SOURCE_BASE[1][31:6], SOURCE_BASE[0][31:6]};
    localparam logic [1:0][25:0] META_BEAT =
        {METADATA_BASE[1][31:6], METADATA_BASE[0][31:6]};

"""
_PORTS=(
 ("input","","fill_arm_valid"),("output","","fill_arm_ready"),
 ("input","[31:0]","fill_arm_epoch"),("input","[AXI_ID_BITS-1:0]","fill_arm_awid"),
 ("input","","fill_bind_valid"),("output","","fill_bind_ready"),
 ("input","[31:0]","fill_bind_epoch"),
 ("output","","loan_valid"),("input","","loan_ready"),
 ("output","[31:0]","loan_epoch"),("output","[31:0]","loan_source_base"),
 ("output","[31:0]","loan_source_end"),
 ("input","","loan_release_valid"),("output","","loan_release_ready"),
 ("input","[31:0]","loan_release_epoch"),
 ("output","","fill_source_write_paid"),("output","[1:0]","fill_source_write_paid_mask"),
 ("output","[7:0]","fill_source_paid_prefix_bytes"),
 ("output","","fill_source_b_paid"),("output","","fill_source_prepared"),
 ("output","[3:0]","fill_status"),("output","","fill_lease_active"),
 ("output","[31:0]","fill_lease_epoch"),("output","","fill_release_fire"),
 ("output","","fill_quarantined"),("output","","fill_protocol_fault"),
)
_FIELDS=(
 ("req_valid","","down"),("req_ready","","up"),
 ("req_op","[1:0]","down"),("req_beat","[25:0]","down"),
 ("req_tag","[GUARD_TAG_BITS-1:0]","down"),("req_data","[511:0]","down"),
 ("req_strobe","[63:0]","down"),("rsp_valid","","up"),("rsp_ready","","down"),
 ("rsp_op","[1:0]","up"),("rsp_tag","[GUARD_TAG_BITS-1:0]","up"),
 ("rsp_data","[511:0]","up"),("rsp_corrected","","up"),("rsp_error","","up"),
)


def unique(raw: bytes, marker: bytes) -> int:
    if raw.count(marker)!=1:
        raise ValueError(f"expected one exact projection anchor: {marker[:55]!r}")
    return raw.index(marker)


def between(raw: bytes, start: bytes, stop: bytes) -> bytes:
    a,b=unique(raw,start),unique(raw,stop)
    if b<=a:
        raise ValueError("unexpected projection order")
    return raw[a:b]


def wired_port(name: str, client: int) -> str:
    if name=="rsp_corrected" and client==0:
        return "unused_bulk_rsp_corrected"
    return ("bulk_" if client==0 else "scalar_")+name


def filters() -> bytes:
    # Each interstage record has its own wire. An array shared by both
    # stages makes single-signal frontend dependency analysis see a cycle,
    # despite uses of distinct elements. Passive arrays are only observers.
    lines = ["    // Two typed escrows; only the final stage owns actual c0/c3 guard debt."]
    for name,width,_direction in _FIELDS:
        prefix=width+" " if width else ""
        lines.append(f"    wire {prefix}exchange_{name} [2][3];")
        lines.append(f"    wire {prefix}bulk_stage_{name}, scalar_stage_{name};")
    lines.extend(("", "    wire [1:0] permit_source_fill;", "    wire [1:0][25:0] permit_source_beat;"))
    for c,prefix,index in ((0,"bulk","WRITE_CLIENT"),(1,"scalar","SCALAR_CLIENT")):
        for name,_width,_direction in _FIELDS:
            lines.extend((f"    assign exchange_{name}[{c}][0] = {wired_port(name,c)};",
                          f"    assign exchange_{name}[{c}][1] = {prefix}_stage_{name};",
                          f"    assign exchange_{name}[{c}][2] = {name}[{index}];"))
        for slot in range(2):
            permit=f"permit_source_fill[{slot}]" if c==0 else "1'b0"
            key=f"permit_source_beat[{slot}]" if c==0 else "26'b0"
            lines.extend((
                "    VX_hbm3e_guarded_exchange_burst_write_filter #(",
                f"        .GUARD_TAG_BITS(GUARD_TAG_BITS), .SOURCE_BEAT(SOURCE_BEAT[{slot}]),",
                f"        .METADATA_BEAT(META_BEAT[{slot}])",
                f"    ) u_{prefix}_filter_{slot} (",
                f"        .clk, .reset, .permit_source_fill({permit}), .permit_source_beat({key}),",
            ))
            for name,_width,_direction in _FIELDS:
                mid=f"{prefix}_stage_{name}"
                before=wired_port(name,c) if slot==0 else mid
                after=mid if slot==0 else f"{name}[{index}]"
                lines.append(f"        .client_{name}({before}), .guard_{name}({after}),")
            lines.extend((
                f"        .fill_capture_fire(exchange_fill_capture[{c}][{slot}]),",
                f"        .deny_capture_fire(exchange_deny_capture[{c}][{slot}]),",
                f"        .filter_idle(exchange_filter_idle[{c}][{slot}]),",
                f"        .protocol_fault(exchange_filter_protocol_fault[{c}][{slot}])",
                "    );",
                "",
            ))
    return "\n".join(lines).encode()+b"\n"


_OWNER_BODY=b"""    wire [1:0] source_transport_fault;
    for (genvar slot = 0; slot < 2; ++slot) begin : g_source_health
        localparam logic [1:0] LO = SOURCE_BEAT[slot][1:0];
        localparam logic [1:0] HI = LO + 2'd1;
        assign source_transport_fault[slot] = lane_guard_protocol_fault[LO] || lane_guard_protocol_fault[HI]
            || phy_protocol_fault[LO] || phy_protocol_fault[HI] || refresh_overdue[LO] || refresh_overdue[HI];
    end
    wire common_transport_fault = axi_write_protocol_fault || (|exchange_filter_protocol_fault)
                                 || router_protocol_fault[WRITE_CLIENT] || router_protocol_fault[SCALAR_CLIENT];
    VX_dxa_v2_guarded_host_fill_pair #(
        .AXI_ADDR_BITS(AXI_ADDR_BITS), .AXI_ID_BITS(AXI_ID_BITS), .GUARD_TAG_BITS(GUARD_TAG_BITS),
        .SOURCE_BASE(SOURCE_BASE), .METADATA_BASE(METADATA_BASE)
    ) u_fill_pair (
        .clk, .reset, .media_open, .common_transport_fault, .source_transport_fault,
        .arm_valid(fill_arm_valid), .arm_ready(fill_arm_ready),
        .arm_epoch(fill_arm_epoch), .arm_awid(fill_arm_awid),
        .aw_fire(s_awvalid && s_awready), .aw_addr(s_awaddr), .aw_id(s_awid),
        .aw_len(s_awlen), .aw_size(s_awsize), .aw_burst(s_awburst), .aw_lock(s_awlock),
        .w_fire(s_wvalid && s_wready), .w_strobe(s_wstrb), .w_last(s_wlast),
        .b_fire(s_bvalid && s_bready), .b_id(s_bid), .b_status(s_bresp),
        .permit_source_fill, .permit_source_beat, .fill_capture_fire(exchange_fill_capture[0]),
        .fill_capture_beat({bulk_stage_req_beat, bulk_req_beat}),
        .fill_capture_tag({bulk_stage_req_tag, bulk_req_tag}),
        .fill_req_fire(req_valid[WRITE_CLIENT] && req_ready[WRITE_CLIENT]),
        .fill_req_op(req_op[WRITE_CLIENT]), .fill_req_beat(req_beat[WRITE_CLIENT]),
        .fill_req_tag(req_tag[WRITE_CLIENT]), .fill_req_strobe(req_strobe[WRITE_CLIENT]),
        .fill_rsp_fire(rsp_valid[WRITE_CLIENT] && rsp_ready[WRITE_CLIENT]),
        .fill_rsp_op(rsp_op[WRITE_CLIENT]), .fill_rsp_tag(rsp_tag[WRITE_CLIENT]),
        .fill_rsp_data(rsp_data[WRITE_CLIENT]), .fill_rsp_corrected(rsp_corrected[WRITE_CLIENT]),
        .fill_rsp_error(rsp_error[WRITE_CLIENT]),
        .bind_valid(fill_bind_valid), .bind_ready(fill_bind_ready), .bind_epoch(fill_bind_epoch),
        .loan_valid, .loan_ready, .loan_epoch, .loan_source_base, .loan_source_end,
        .loan_release_valid, .loan_release_ready, .loan_release_epoch,
        .source_write_paid(fill_source_write_paid), .source_b_paid(fill_source_b_paid),
        .source_write_paid_mask(fill_source_write_paid_mask),
        .source_paid_prefix_bytes(fill_source_paid_prefix_bytes),
        .source_prepared(fill_source_prepared), .fill_status,
        .lease_active(fill_lease_active), .lease_epoch(fill_lease_epoch),
        .release_fire(fill_release_fire), .quarantined(fill_quarantined),
        .protocol_fault(fill_protocol_fault), .span_run_start_addr, .span_run_end_addr,
        .span_pool_disjoint, .configuration_ok(fill_pair_configuration_ok),
        .bulk_aw_active, .bulk_aw_window, .common_protocol_fault(fill_common_protocol_fault)
    );

    // Compare the complete offered span before letting P91 observe its offer.
    wire span_backend_ready;
    assign span_run_ready = span_pool_disjoint && span_backend_ready;

"""


def edits(raw: bytes) -> tuple[tuple[bytes,bytes],...]:
    header=between(raw,b"// One mounted RS domain",b"module "+OLD.encode())
    pool=between(raw,b"    localparam logic [32:0] SOURCE_END",b"    wire bulk_req_valid")
    old_owner=between(raw,b"    wire permit_source_fill, bulk_fill_capture;",b"    VX_hbm3e_banked_guarded_rs_span_service #(")
    old_ports=between(raw,b"    input  wire                    fill_arm_valid,",
                      b"    // One trusted span; no competing lane-local RUN or control.")
    new_ports="".join(f"    {direction:<6} wire [1:0]{width} {label},\n" for direction,width,label in _PORTS)
    new_ports+="""    output wire span_pool_disjoint,
    output wire fill_pair_configuration_ok,
    output wire fill_common_protocol_fault,
    output wire bulk_aw_active,
    output wire [1:0] bulk_aw_window,
    output wire [1:0][1:0] exchange_filter_protocol_fault,
    output wire [1:0][1:0] exchange_filter_idle,
    output wire [1:0][1:0] exchange_fill_capture,
    output wire [1:0][1:0] exchange_deny_capture,

"""
    return (
      (header,_HEADER),
      (b"module "+OLD.encode(),b"module "+TOP.encode()),
      (OLD.encode()+b": unsupported AXI geometry",TOP.encode()+b": unsupported AXI geometry"),
      (b"""    parameter logic [31:0] SOURCE_BASE = 32'h0000_3000,
    parameter logic [31:0] METADATA_BASE = 32'h0000_3180,""",
       b"""    parameter logic [1:0][31:0] SOURCE_BASE = {32'h0000_3080, 32'h0000_3000},
    parameter logic [1:0][31:0] METADATA_BASE = {32'h0000_3200, 32'h0000_3180},"""),
      (pool,_BOUNDS),
      (old_ports,new_ports.encode()),
      (old_owner,filters()+_OWNER_BODY),
    )


def apply(raw: bytes, recipe, reverse=False) -> bytes:
    for a,b in reversed(recipe) if reverse else recipe:
        x,y=(b,a) if reverse else (a,b)
        unique(raw,x)
        raw=raw.replace(x,y,1)
    return raw


def exact(path: Path) -> bytes:
    if path.name not in INPUTS or path.is_symlink() or not path.is_file():
        raise ValueError("expected exact regular named source input")
    raw=path.read_bytes()
    if sha256(raw).hexdigest()!=INPUTS[path.name]:
        raise ValueError("source digest does not match: "+path.name)
    return raw


def main() -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source",required=True,type=Path)
    parser.add_argument("--pair-owner",required=True,type=Path)
    parser.add_argument("--burst-filter",required=True,type=Path)
    parser.add_argument("--manifest",action="store_true")
    args=parser.parse_args()
    try:
        if {args.source.name,args.pair_owner.name,args.burst_filter.name} != set(INPUTS):
            raise ValueError("expected one of each exact source by original basename")
        raw=exact(args.source)
        exact(args.pair_owner);exact(args.burst_filter)
        recipe=edits(raw)
        output=apply(raw,recipe)
        if sha256(output).hexdigest()!=OUTPUT_SHA256 or apply(output,recipe,True)!=raw:
            raise ValueError("projected pair product or inverse mismatch")
    except (OSError,ValueError) as e:
        print(f"P104 mounted fill pair projection: {e}",file=sys.stderr)
        return 2
    if args.manifest:
        obj={"format_version":1,"recipe":"mounted-axi-rs-span-host-fill-pair-v1",
             "source_sha256":INPUTS,"artifact":{"filename":TOP+".sv","sha256":OUTPUT_SHA256},
             "inverse_verified":True}
        output=(json.dumps(obj,indent=2,sort_keys=True)+"\n").encode("ascii")
    sys.stdout.buffer.write(output)
    return 0

if __name__=="__main__":
    raise SystemExit(main())
