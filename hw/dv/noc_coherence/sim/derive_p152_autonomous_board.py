#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Reversibly add a passive cadence observation layer to the existing P114 board."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

OLD = "tb_p2_guarded_rs_single_die_top"
NEW = "tb_p2_guarded_rs_single_die_autonomous_top"
OLD_RTL = "VX_p2_guarded_rs_single_die_top"
NEW_RTL = "VX_p2_guarded_rs_single_die_autonomous_top"
SOURCE = "7ad8b5b8f00e8b1d0c8a3ac8709fb11b0dc72df86665b6068c36dc0523a2721a"


def need(cond, detail):
    if not cond:
        raise ValueError(detail)


def interface(product):
    block = product[:product.index("\n);")]
    desired = {"arm_valid", "arm_ready", "arm_epoch", "arm_period_cycles", "arm_rounds", "disable_valid",
               "disable_ready", "disable_epoch", "active", "stopping", "parked", "patrol_owner_protocol_fault",
               "round_valid", "round_ready", "round_epoch", "round_index", "span_busy", "round_span_tag",
               "round_status", "round_start_addr", "round_end_addr", "round_plan_end_addr", "round_target_mask",
               "round_launch_mask", "round_receipt_mask", "round_total_attempted", "round_total_clean",
               "round_total_repaired", "round_lane_status", "round_lane_next_addr", "round_lane_attempted",
               "round_lane_clean", "round_lane_repaired", "round_lane_failed_valid", "round_lane_failed_addr",
               "round_lane_port_status", "round_lane_elapsed_cycles"}
    ports = {}
    for line in block.splitlines():
        match = re.fullmatch(r"\s*(input|output)\s+wire\s+(\[\d+:\d+\]\s+)?(\w+)(\s*\[4\])?,?", line)
        if match is not None and match[3] in desired:
            name = match[3]
            need(name not in ports, f"duplicate cadence port {name}")
            ports[name] = f"    {match[1]} wire {match[2] or ''}{name}{match[4] or ''},"
    need(ports.keys() == desired, "missing or foreign controller cadence shape")
    return ports


def transform(raw, product_raw):
    need(sha256(raw).hexdigest() == SOURCE, "P114 board differs from frozen reference")
    product = product_raw.decode("ascii")
    need(f"module {NEW_RTL}" in product, "not the new opaque product")
    text = raw.decode("ascii")
    ports = interface(product)
    taps = {"paid_run_valid": ("", "stock_span_run_valid"),
            "paid_run_ready": ("", "stock_span_run_ready"),
            "paid_run_id": ("[7:0] ", "stock_span_run_tag"),
            "paid_report_valid": ("", "stock_span_rsp_valid"),
            "paid_report_ready": ("", "stock_span_rsp_ready")}
    lane_taps = {"maintenance_req_valid": ("", "lane_req_valid"),
                 "maintenance_req_ready": ("", "lane_req_ready"),
                 "maintenance_req_beat": ("[23:0] ", "lane_req_beat"),
                 "maintenance_req_tag": ("[7:0] ", "lane_req_tag"),
                 "maintenance_req_op": ("[1:0] ", "lane_req_op"),
                 "maintenance_rsp_valid": ("", "lane_rsp_valid"),
                 "maintenance_rsp_ready": ("", "lane_rsp_ready"),
                 "maintenance_rsp_tag": ("[7:0] ", "lane_rsp_tag"),
                 "maintenance_rsp_op": ("[1:0] ", "lane_rsp_op"),
                 "maintenance_rsp_error": ("", "lane_rsp_error")}
    # The original per-lane client map assigns two coherent clients, followed
    # by one maintenance client per lane. Use the original registered pins.
    tap_ports = [f"    output wire {shape}{name}," for name, (shape, _) in taps.items()]
    tap_ports += [f"    output wire {shape}{name} [4]," for name, (shape, _) in lane_taps.items()]
    p_anchor = "    input  wire clk,\n"
    b_anchor = "        .clk, .reset, .qos_cfg,\n"
    e_anchor = "    for (genvar l = 0; l < 4; ++l) begin : g_stripe\n"
    port_lines = "\n".join([*ports.values(), *tap_ports])+"\n\n"
    instance = "\n".join(f"        .{name}," for name in ports)+"\n"
    passive = "\n".join(f"    assign {name} = u_dut.{wire};" for name,(_,wire) in taps.items())
    for_lanes = "\n".join(f"        assign {name}[l] = u_dut.u_backing.u_span.u_patrol_service.u_banked.{wire}[l][2+l];"
                         for name,(_,wire) in lane_taps.items())
    edits = [("module "+OLD,"module "+NEW),("    "+OLD_RTL+" u_dut (","    "+NEW_RTL+" u_dut ("),
             (p_anchor, port_lines+p_anchor),(b_anchor,instance+b_anchor),
             (e_anchor,passive+"\n\n"+e_anchor+for_lanes+"\n")]
    for old,new in edits:
        need(text.count(old) == 1, "changed original board anchor")
        text=text.replace(old,new,1)
    inverse=text
    for old,new in reversed(edits):
        need(inverse.count(new) == 1, "ambiguous board inverse")
        inverse=inverse.replace(new,old,1)
    need(inverse.encode("ascii")==raw, "exact inverse failed")
    result=text.encode("ascii")
    return result, {"artifact": NEW+".sv", "source_sha256": SOURCE, "product_sha256":sha256(product_raw).hexdigest(),
                    "board_sha256":sha256(result).hexdigest(), "inverse":True,
                    "edit_sites":len(edits), "public_cadence_ports":len(ports), "passive_taps":len(taps)+len(lane_taps)}


def main():
    cli=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    cli.add_argument("--source",type=Path,required=True)
    cli.add_argument("--product",type=Path,required=True)
    group=cli.add_mutually_exclusive_group(required=True)
    group.add_argument("--out-dir",type=Path)
    group.add_argument("--check",action="store_true")
    a=cli.parse_args()
    result,info=transform(a.source.read_bytes(),a.product.read_bytes())
    if a.out_dir is not None:
        a.out_dir.mkdir(exist_ok=False)
        with (a.out_dir/info["artifact"]).open("xb") as output:
            output.write(result)
    print(json.dumps(info,sort_keys=True))


if __name__=="__main__":
    main()
