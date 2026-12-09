#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project the optional P155 cadence onto an explicit between-round pause owner."""
import argparse
from hashlib import sha256
from pathlib import Path

STOCK = "887df3e5ffd65c00faaad4d80cfdfe8da351f43e85ca721a32638d1a50bdb66b"
OLD = "VX_hbm3e_rs_background_partitioned_span_owner"
NEW = "VX_hbm3e_rs_background_paused_span_owner"
PORT = "    input  wire [31:0]    disable_epoch,\n"
PORTS = """    input  wire           pause_valid,
    output wire           pause_ready,
    input  wire [31:0]    pause_epoch,
    input  wire           resume_valid,
    output wire           resume_ready,
    input  wire [31:0]    resume_epoch,
    output wire           paused,
    output wire [31:0]    paused_epoch,
"""
MOUNT = """    wire pause_block, restart_full_period;
    wire between_round_delay = state_q == DELAY && round_q > 8'd1 && round_q <= rounds_q;
    wire pause_scope_exit = scope_finished || (state_q == DELAY && fault_active);
    VX_hbm3e_rs_patrol_pause_owner u_pause (
        .clk, .reset, .scope_live, .scope_epoch(epoch_q),
        .between_round_delay, .disable_inhibit(disable_q || disable_take),
        .fault_active, .scope_exit(pause_scope_exit),
        .pause_valid, .pause_ready, .pause_epoch, .resume_valid, .resume_ready, .resume_epoch,
        .paused, .paused_epoch, .pause_block, .restart_full_period
    );
"""
OLD_DELAY = """                    end else if (delay_q == 32'd1) begin
                        delay_q <= '0;
                        state_q <= OFFER;
                    end else begin
                        delay_q <= delay_q - 32'd1;
                    end"""
NEW_DELAY = """                    end else if (restart_full_period) begin
                        delay_q <= period_q;
                    end else if (!pause_block) begin
                        if (delay_q == 32'd1) begin
                            delay_q <= '0;
                            state_q <= OFFER;
                        end else begin
                            delay_q <= delay_q - 32'd1;
                        end
                    end"""


def project(raw):
    if sha256(raw).hexdigest() != STOCK:
        raise ValueError("not the exact partitioned cadence")
    insert = "    assign active = live && active_state;\n"
    plan = (
        ("module " + OLD + " #(", "module " + NEW + " #("),
        (PORT, PORT + PORTS),
        (insert, MOUNT + insert),
        (OLD_DELAY, NEW_DELAY),
    )
    text = raw.decode("ascii")
    for a, b in plan:
        if text.count(a) != 1:
            raise ValueError("cadence anchor drifted")
        text = text.replace(a, b, 1)
    inverse = text
    for a, b in reversed(plan):
        if inverse.count(b) != 1:
            raise ValueError("ambiguous inverse cadence projection")
        inverse = inverse.replace(b, a, 1)
    if inverse.encode("ascii") != raw:
        raise ValueError("causal cadence proof changed stock assembly")
    return text.encode("ascii")


def main():
    parser=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    parser.add_argument("--stock-cadence",type=Path,required=True)
    parser.add_argument("--pause-owner",type=Path,required=True)
    parser.add_argument("--out-dir",type=Path,required=True)
    args=parser.parse_args()
    if sha256(args.pause_owner.read_bytes()).hexdigest()!="2ded87a3a52fce7323c3910504dd1c9ece0989f040d6b167b7a0d65b0a678bba":
        raise ValueError("unexpected pause owner")
    raw=project(args.stock_cadence.read_bytes())
    args.out_dir.mkdir(exist_ok=False)
    file=args.out_dir/(NEW+".sv")
    file.write_bytes(raw)
    print(sha256(raw).hexdigest(),file.name)


if __name__=="__main__":
    main()
