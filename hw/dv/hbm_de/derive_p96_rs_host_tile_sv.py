#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Combine exact P95 RS/host observations and stock P66 board endpoints."""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import re

HOST_SHA="4ce3a1ac2df92c999f8649620e6bdceac1ad3cf79a84a5012ec34e115928755a"
STOCK_SHA="2ac88bbd805b01aaa70ad4016809df214b52ba6ffdd1c75b7c73af8366de08df"
NAME="tb_dxa_v2_rv64_guarded_role_pair_rs_host_tile_top.sv"
SEALED="ced49a5968df02b0780567ec0d61fd12a752b20267d6632fb35b900b36421826"
TOP="VX_dxa_v2_rv64_guarded_role_pair_rs_host_tile"
HOST_TOP="VX_hbm3e_axi_banked_guarded_rs_span_u64_fill_top"
STOCK_TOP="VX_dxa_v2_rv64_guarded_role_pair_tile"
LOAN=(
 "loan_valid", "loan_ready", "loan_epoch", "loan_source_base", "loan_source_end",
 "loan_release_valid", "loan_release_ready", "loan_release_epoch",
)
DIAG=(
 ("","bind_profile_ok"), ("","loan_adapter_active"), ("[31:0] ","loan_adapter_epoch"),
 ("","loan_adapter_quarantined"), ("","loan_adapter_protocol_fault"),
)
GUARD_TAPS={
 "guard_req_valid":"guard_req_valid", "guard_req_ready":"guard_req_ready",
 "guard_rsp_valid":"guard_rsp_valid", "guard_rsp_ready":"guard_rsp_ready",
 "guard_op":"guard_req_op", "guard_rsp_op":"guard_rsp_op",
 "guard_beat":"guard_req_beat", "guard_tag":"guard_req_tag", "guard_rsp_tag":"guard_rsp_tag",
 "guard_strobe":"guard_req_strobe", "guard_data":"guard_req_data", "guard_rsp_data":"guard_rsp_data",
 "guard_rsp_corrected":"guard_rsp_corrected", "guard_rsp_error":"guard_rsp_error",
}
PACKED_SCALARS=frozenset({"guard_req_valid","guard_req_ready","guard_rsp_valid","guard_rsp_ready",
                          "guard_rsp_corrected","guard_rsp_error"})
HOST_MAP={"fill_bind_valid":"submit_valid","fill_bind_ready":"submit_ready","fill_bind_epoch":"submit_epoch"}
STOCK_DROP=frozenset({
 "bind_valid","bind_ready","bind_epoch","bind_desc_addr","bind_desc_window_base","bind_desc_window_end",
 "bind_payload_window_base","bind_payload_window_end",
})|frozenset(GUARD_TAPS.values())


def sha(data:bytes)->str:
    return hashlib.sha256(data).hexdigest()


def swap(s:str,a:str,b:str,n:int=1)->str:
    if s.count(a)!=n:
        raise ValueError(f"unbound board surgery {a.splitlines()[0]!r}, got {s.count(a)}")
    return s.replace(a,b,n)


def connections(s:str)->list[tuple[str,str|None]]:
    chunks=[];depth=0;brace=0;start=0
    for i,ch in enumerate(s):
        if ch=="(": depth+=1
        if ch==")": depth-=1
        if ch=="{": brace+=1
        if ch=="}": brace-=1
        if ch=="," and depth==brace==0:
            chunks.append(s[start:i]);start=i+1
        if depth<0 or brace<0:
            raise ValueError("bad named connection span")
    if depth or brace:
        raise ValueError("unbalanced named association")
    chunks.append(s[start:])
    out=[]
    for v in chunks:
        m=re.fullmatch(r"\s*\.(\w+)(?:\((.*)\))?\s*",v,flags=re.S)
        if not m:
            raise ValueError(f"unsupported named association {v!r}")
        out.append((m.group(1),m.group(2)))
    if len({k for k,v in out})!=len(out):
        raise ValueError("duplicate named association")
    return out


def fields(header:str)->set[str]:
    out=set()
    for l in header.splitlines():
        m=re.match(r"\s*(?:input|output)\s+(?:wire|logic)\s+(?:\[[^\]]+\]\s*)?(.*)$",l)
        if m:
            for p in m.group(1).strip(",").split(","):
                n=re.match(r"\s*([a-zA-Z0-9_]+)",p).group(1)
                if n in out:
                    raise ValueError(f"duplicate board pin {n}")
                out.add(n)
    return out


def project(host:bytes,stock:bytes)->bytes:
    if sha(host)!=HOST_SHA or sha(stock)!=STOCK_SHA:
        raise ValueError("expected exact P95 host and P66 stock passive boards")
    h=host.decode();v=stock.decode()
    _,h=h.split("module tb_hbm3e_axi_banked_guarded_rs_span_u64_fill_top (\n",1)
    hh,hb=h.split("\n);\n",1)
    head="module tb_dxa_v2_rv64_guarded_role_pair_tile_top import VX_gpu_pkg::*; import VX_dxa_pkg::*; (\n"
    _,v=v.split(head,1)
    vh,vb=v.split("\n);\n",1)
    stock_kept=[]
    for line in vh.splitlines():
        if line.strip()=="input wire clk, reset,":
            continue
        f=fields(line)
        if f and (all(x.startswith(("native_req_","native_rsp_","phy_")) for x in f) or f in ({"refresh_overdue"},{"submit_case"})):
            continue
        stock_kept.append(line)
    vh="\n".join(stock_kept)
    if fields(hh)&fields(vh):
        raise ValueError(f"duplicate host and stock public pins: {sorted(fields(hh)&fields(vh))}")
    for name in tuple(HOST_MAP)+LOAN:
        # P95 drives only the stock submit inputs in this combined bench.
        hh,n=re.subn(rf"(?m)^    input wire (\[\d+:\d+\]\s+)?{name},$",
                     lambda m:f"    output wire {m.group(1) or ''}{name},",hh)
        if (name in {"fill_bind_ready","loan_valid","loan_epoch","loan_source_base","loan_source_end","loan_release_ready"})!= (n==0):
            raise ValueError(f"unexpected pre-P96 driver on {name}: {n}")
    hh=swap(hh,"output wire [7:0]           router_protocol_fault","output wire [10:0]          router_protocol_fault")
    hh=swap(hh,"output wire [3:0] bridge_req_valid","output wire [6:0] bridge_req_valid")
    hh=swap(hh,"output wire [3:0] bridge_rsp_error","output wire [6:0] bridge_rsp_error")
    for a,b in (
        ("bridge_req_op [4], bridge_rsp_op [4]","bridge_req_op [7], bridge_rsp_op [7]"),
        ("bridge_req_beat [4]","bridge_req_beat [7]"),
        ("bridge_req_tag [4], bridge_rsp_tag [4]","bridge_req_tag [7], bridge_rsp_tag [7]"),
        ("bridge_req_data [4], bridge_rsp_data [4]","bridge_req_data [7], bridge_rsp_data [7]"),
        ("bridge_req_strobe [4]","bridge_req_strobe [7]"),
        ("output wire [7:0] lane_guard_valid","output wire [10:0] lane_guard_valid"),
        ("lane_guard_op [4][8]","lane_guard_op [4][11]"),
        ("lane_guard_beat [4][8]","lane_guard_beat [4][11]"),
        ("lane_guard_tag [4][8]","lane_guard_tag [4][11]"),
    ):
        hh=swap(hh,a,b)
    extra=",".join(f"\n    output wire {w}{name}" for w,name in DIAG)+","
    header=hh.rstrip()+",\n"+extra+"\n    output wire tile_bind_valid, tile_bind_ready, tile_bind_fire,\n    output wire [1:0] prebind_flush_open, prebind_control_read,\n"+vh

    inst=f"    {HOST_TOP} #(.GUARD_DEPTH(4)) u_dut (\n"
    before,rest=hb.split(inst,1)
    conn,after=rest.split("\n    );\n",1)
    if before.strip():
        raise ValueError("preexisting P95 internal board declarations changed")
    host_map=[(k,HOST_MAP.get(k,v)) for k,v in connections(conn) if k not in LOAN]
    for a,b in (("u_dut.rsp_valid","u_dut.guard_rsp_valid"),("u_dut.rsp_ready","u_dut.guard_rsp_ready"),
                ("c < 4; ++c) begin : g_bridge","c < 7; ++c) begin : g_bridge"),
                ("c < 8; ++c) begin : g_guard","c < 11; ++c) begin : g_guard"),("SCRUB_CLIENT = 4 + l","SCRUB_CLIENT = 7 + l")):
        after=swap(after,a,b,2 if a=="u_dut.rsp_valid" else 1)
    after=swap(after,"endmodule\n","")
    vhead,vraw=vb.split(f"    {STOCK_TOP} #(\n",1)
    _,vraw=vraw.split("    ) u_tile (\n",1)
    raw,vtail=vraw.split("\n    );\nendmodule\n",1)
    if vtail.strip():
        raise ValueError("extra stock postamble")
    stock_map=[(k,v) for k,v in connections(raw) if k not in STOCK_DROP and k not in {"clk","reset"}]
    # Stock payload base is now protected by the exact mounted exchange reservation.
    vhead=swap(vhead,"    wire [31:0] source_base = 32'h534 + 32'(submit_case)*32'h80;",
                     "    wire [31:0] source_base = 32'h3008;")
    vhead=swap(vhead,"    wire [31:0] payload_base = 32'h500 + 32'(submit_case)*32'h80;\n","")
    a=vhead.index("    VX_hbm3e_guarded_top #(")
    b=vhead.index("    wire diag_projector_protocol_fault;")
    if a>=b:
        raise ValueError("unexpected stock memory block")
    vhead=vhead[:a]+vhead[b:]
    vhead=vhead.replace("u_tile.","u_dut.u_tile.")
    combined=[*host_map,*stock_map,*((name,None) for _,name in DIAG)]
    if len(combined)!=len({k for k,v in combined}):
        raise ValueError("duplicate top port map")
    host_extra=[
        "    assign fill_bind_valid = submit_valid;",
        "    assign fill_bind_ready = submit_ready;",
        "    assign fill_bind_epoch = submit_epoch;",
        "    assign tile_bind_valid = u_dut.u_tile.bind_valid;",
        "    assign tile_bind_ready = u_dut.u_tile.bind_ready;",
        "    assign tile_bind_fire = u_dut.u_tile.bind_fire;",
        "    assign prebind_flush_open = u_dut.u_tile.flush_open_q;",
        "    assign prebind_control_read = u_dut.u_tile.control_read_q;",
        "    assign guard_fault = guard_protocol_fault;",
        *(f"    assign {n} = u_dut.{n};" for n in LOAN),
        *(f"    assign {n} = u_dut.u_tile.{g};" for n,g in GUARD_TAPS.items() if n in PACKED_SCALARS),
        "    for (genvar k=0; k<3; ++k) begin : g_stock_guards",
        *(f"        assign {n}[k] = u_dut.u_tile.{g}[k];" for n,g in GUARD_TAPS.items() if n not in PACKED_SCALARS),
        "    end",
    ]
    pin_rows=",\n".join("        ."+k+("("+v+")" if v is not None else "") for k,v in combined)
    import_line="module "+NAME[:-3]+" import VX_gpu_pkg::*; import VX_dxa_pkg::*; (\n"
    pre="// SPDX-License-Identifier: Apache-2.0\n// Actual single mounted memory fabric and two stock processor endpoints.\n"
    dut_params="""    .GUARD_DEPTH(4), .INSTANCE_ID("native-p96-rs-host-tile"),
    .MMIO_BASE({2{MAILBOX}}), .BAR_SLOT(SLOTS), .RESIDENT_WID('0),
    .ADDR_WIDTH(32), .DIM_WIDTH(8), .LMEM_ADDR_WIDTH(`VX_CFG_LMEM_LOG_SIZE),
    .LMEM_ENDPOINT_ROWS(`VX_CFG_LMEM_SIZE/32), .DE_HISTORY_BYTES(512)
"""
    t=(pre+'`include "VX_define.vh"\n'+import_line+header+"\n);\n"+vhead+
       "\n"+TOP+" #(\n"+dut_params+"    ) u_dut (\n"+pin_rows+"\n    );\n"+
       "\n".join(host_extra)+"\n"+after+"\nendmodule\n")
    if "u_guard" in t or not fields(header):
        raise ValueError("separate stock memory remained")
    return t.encode()


def main()->int:
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("p95_board",type=Path);ap.add_argument("p66_board",type=Path)
    ap.add_argument("out",type=Path,nargs="?");ap.add_argument("--check",action="store_true")
    a=ap.parse_args()
    if a.check==(a.out is not None):
        ap.error("set exactly one fresh output directory or --check")
    q=project(a.p95_board.read_bytes(),a.p66_board.read_bytes())
    if sha(q)!=SEALED:
        raise ValueError("unexpected exact P96 passive board bytes")
    if not a.check:
        a.out.mkdir(exist_ok=False)
        with (a.out/NAME).open("xb") as f: f.write(q)
    print(SEALED,len(q),NAME)
    return 0

if __name__=="__main__":
    raise SystemExit(main())
