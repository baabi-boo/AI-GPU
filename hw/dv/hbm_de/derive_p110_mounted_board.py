#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Observe one real foreground client of exact mounted P91 RS1."""
from hashlib import sha256
from pathlib import Path
import argparse,json,re
if not __debug__:raise RuntimeError("exact projections require assertions")
MC="VX_hbm3e_banked_guarded_rs_span_service"
LEAF="VX_dxa_v2_guarded_frame_pair_reader"
TOP="tb_dxa_v2_guarded_frame_pair_reader_mounted_rs_top"
M="374f1286db5e3ad4781e1307fbaa042c05be9ea11012ea7f44b73a8c30c88095"
L="16a9416c5f4b43beceb609540691eee8505367df1a1cdad693bf7581e0968852"
PIN=re.compile(r"\s*(input|output)\s+(?:wire|logic)\s+((?:\[[^\]\n]+\]\s*)*)(\w+)\s*((?:\[[^\]\n]+\]\s*)*),?")
def pins(text):
    a=text.index(") (\n")+4;b=text.index("\n);",a);body=text[a:b];pins={}
    for row in body.splitlines():
        if not row.strip() or row.lstrip().startswith("//"):continue
        m=PIN.fullmatch(row)
        if m is None:raise ValueError(row)
        direction,packed,n,unpacked=m.groups()
        assert n not in pins
        pins[n]=(direction,"".join(packed.split()),"".join(unpacked.split()))
    return pins
def one(s,path,sha):
    raw=path.read_bytes()
    if sha256(raw).hexdigest()!=sha:raise ValueError("exact "+s+" changed")
    return raw.decode()
def pin(d,width,n,unpacked):
    return f"    {d} wire "+(width+" " if width else "")+n+(" "+unpacked if unpacked else "")
def project(mem,leaf):
    m=pins(mem);l=pins(leaf)
    assert set(m)&set(l)=={"clk","reset","media_open"}
    assert sum(n.startswith("fg_") for n in m)==14
    assert sum(n.startswith("guard_") for n in l)==14
    lines=[];given=set();wire=[]
    for n,(d,w,a) in m.items():
        assert not n.startswith(("fg_","span_")) or "p110_" not in n
        if n.startswith("span_"):
            if d=="output":
                # Keep the real dormant service observable instead of monkeypatching its internals.
                lines.append(pin(d,w,n,a));given.add(n)
            continue
        if n.startswith("fg_"):
            # These signals are visible only as passive wires of the connected real P91.
            d="output"
        lines.append(pin(d,w,n,a));given.add(n)
    for n,(d,w,a) in l.items():
        if n in given:continue
        if n.startswith("guard_"):d="output"
        lines.append(pin(d,w,n,a));given.add(n)
    for n,(w,a) in {
        "lane_guard_fire":("[3:0][6:0]",""),"lane_guard_op":("[1:0]","[4][7]"),
        "lane_guard_beat":("[23:0]","[4][7]"),"lane_guard_tag":("[7:0]","[4][7]"),
        "lane_native_req_fire":("[3:0]",""),"lane_native_req_write":("[3:0]",""),
        "lane_native_req_beat":("[23:0]","[4]"),"lane_native_req_tag":("[7:0]","[4]"),
        "lane_native_rsp_fire":("[3:0]",""),"lane_native_rsp_write":("[3:0]",""),
        "lane_native_rsp_tag":("[7:0]","[4]"),"lane_native_rsp_corrected":("[3:0]",""),
        "lane_native_rsp_error":("[3:0]",""),
    }.items():
        assert n not in given;lines.append(pin("output",w,n,a));given.add(n)
    pinsm=[]
    for n,(d,w,a) in m.items():
        if n.startswith("span_") and d=="input":
            value="1'b1" if n=="span_rsp_ready" else "'0"
            pinsm.append(f"        .{n}({value})")
        else:
            assert n in given
            pinsm.append(f"        .{n}")
    assert all(n in given for n in l)
    lpins=["        ."+n for n in l]
    assert "media_open" in m and m["media_open"][0]=="output" and l["media_open"][0]=="input"
    body=f"""    {MC} #(.FOREGROUND_CLIENTS(FOREGROUND_CLIENTS), .GUARD_DEPTH(4)) u_memory (
{",\n".join(pinsm)}
    );
    {LEAF} #(.GUARD_TAG_WIDTH(GUARD_TAG_WIDTH)) u_frame (
{",\n".join(lpins)}
    );
    assign fg_req_valid = guard_req_valid ? 7'b1000000 : '0;
    assign fg_req_write = guard_req_valid && guard_req_op[0] ? 7'b1000000 : '0;
    assign fg_rsp_ready = guard_rsp_ready ? 7'b1000000 : '0;
    assign guard_req_ready = fg_req_ready[6];
    assign guard_rsp_valid = fg_rsp_valid[6];
    assign guard_rsp_op = {{1'b0, fg_rsp_write[6]}};
    assign guard_rsp_tag = fg_rsp_tag[6];
    assign guard_rsp_data = fg_rsp_data[6];
    assign guard_rsp_corrected = fg_rsp_corrected[6];
    assign guard_rsp_error = fg_rsp_error[6];

    for (genvar c = 0; c < FOREGROUND_CLIENTS; ++c) begin : g_host
        assign fg_req_beat[c] = c == 6 ? guard_req_beat : '0;
        assign fg_req_tag[c] = c == 6 ? guard_req_tag : '0;
        assign fg_req_data[c] = c == 6 ? guard_req_data : '0;
        assign fg_req_strobe[c] = c == 6 ? guard_req_strobe : '0;
    end
    for (genvar l = 0; l < 4; ++l) begin : g_probe
        for (genvar c = 0; c < FOREGROUND_CLIENTS; ++c) begin : g_guard
            assign lane_guard_fire[l][c] =
                u_memory.u_patrol_service.u_banked.lane_req_valid[l][c]
              & u_memory.u_patrol_service.u_banked.lane_req_ready[l][c];
            assign lane_guard_op[l][c] = u_memory.u_patrol_service.u_banked.lane_req_op[l][c];
            assign lane_guard_beat[l][c] = u_memory.u_patrol_service.u_banked.lane_req_beat[l][c];
            assign lane_guard_tag[l][c] = u_memory.u_patrol_service.u_banked.lane_req_tag[l][c];
        end
        assign lane_native_req_fire[l] =
            u_memory.u_patrol_service.u_banked.g_lane[l].native_req_valid
          & u_memory.u_patrol_service.u_banked.g_lane[l].native_req_ready;
        assign lane_native_req_write[l] = u_memory.u_patrol_service.u_banked.g_lane[l].native_req_write;
        assign lane_native_req_beat[l] = u_memory.u_patrol_service.u_banked.g_lane[l].native_req_beat;
        assign lane_native_req_tag[l] = u_memory.u_patrol_service.u_banked.g_lane[l].native_req_tag;
        assign lane_native_rsp_fire[l] =
            u_memory.u_patrol_service.u_banked.g_lane[l].native_rsp_valid
          & u_memory.u_patrol_service.u_banked.g_lane[l].native_rsp_ready;
        assign lane_native_rsp_write[l] = u_memory.u_patrol_service.u_banked.g_lane[l].native_rsp_write;
        assign lane_native_rsp_tag[l] = u_memory.u_patrol_service.u_banked.g_lane[l].native_rsp_tag;
        assign lane_native_rsp_corrected[l] = u_memory.u_patrol_service.u_banked.g_lane[l].native_rsp_corrected;
        assign lane_native_rsp_error[l] = u_memory.u_patrol_service.u_banked.g_lane[l].native_rsp_error;
    end

    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid |-> guard_req_op == 2'd0 && guard_req_data == 0 && guard_req_strobe == 0);
endmodule
"""
    text=("// SPDX-License-Identifier: Apache-2.0\n"
          "// Bond actual frozen P91 foreground client 6 to the optional whole-frame leaf; "
          "other clients and patrol cannot pay demand.\n"
          f"module {TOP} #(\n    localparam integer FOREGROUND_CLIENTS = 7,\n"
          "    localparam integer ALL_CLIENTS = FOREGROUND_CLIENTS + 4,\n"
          "    localparam integer GUARD_TAG_WIDTH = 8\n) (\n"+",\n".join(lines)+"\n);\n"+body)
    assert set(pins(text))==given
    return text,{"span_service_sha256":M,"reader_sha256":L,"board_sha256":sha256(text.encode()).hexdigest(),
                 "public_and_observation_ports":len(given),"memory_named_pins":len(pinsm),"reader_named_pins":len(lpins)}
if __name__=="__main__":
    ap=argparse.ArgumentParser(allow_abbrev=False)
    ap.add_argument("p91",type=Path);ap.add_argument("leaf",type=Path);ap.add_argument("output",type=Path)
    ap.add_argument("--check",action="store_true");args=ap.parse_args()
    s,m=project(one("P91",args.p91,M),one("reader",args.leaf,L))
    if args.check:
        if args.output.read_bytes()!=s.encode():raise ValueError("exact board drift")
    else:
        with args.output.open("xb") as f:f.write(s.encode())
    print(json.dumps(m,sort_keys=True))
