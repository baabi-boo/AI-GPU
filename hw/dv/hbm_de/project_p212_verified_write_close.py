#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bind the earlier stock write-window close to the actual paid readback."""
import argparse
from hashlib import sha256
from pathlib import Path

BOARD="778ca2c4e3298b3d702dc801e97fbfe7f972f0308157623a4a109e17a8cc631b"
DRIVER="5f009cec60293f3e6debeadcbc04ec5910e4ee93cbe58837013be2375f22d472"


def one(s,a,b):
    if s.count(a)!=1:
        raise ValueError(f"ambiguous P212 boundary anchor: {a[:70]!r}")
    return s.replace(a,b)


def board(s):
    s=one(s,"    output wire [1:0] p211_rsp_status,","""    output wire [1:0] p211_rsp_status,
    input wire p212_close_cfg_terminal_allow,
    output wire p212_c2_active, p212_c2_cfg_enable, p212_close_complete,
    output wire p212_write_close_seen, p212_close_cfg_pay, p212_close_cfg_busy,
    output wire p212_close_identity_fault,
    output wire [7:0] p212_c2_cfg_tag, p212_c2_rsp_tag,
    output wire [1:0] p212_c2_rsp_status,""")
    old="    VX_dxa_v2_guarded_gzip128_tmem_i8_kpair_native_export u_dut ("
    s=one(s,old,"""    wire p212_close_valid, p212_close_ready, p212_source_booked;
    wire [31:0] p212_close_epoch, p212_close_paid_epoch, p212_source_epoch, p212_dest_epoch;
    wire [63:0] p212_close_source_base, p212_close_source_end, p212_close_dest_base, p212_close_dest_end;
    wire [63:0] p212_source_base, p212_source_end, p212_dest_base, p212_dest_end;
    wire [63:0] p212_close_paid_dest_base, p212_close_paid_dest_end;

    VX_dxa_v2_guarded_gzip128_tmem_i8_kpair_native_export_core #(
        .ENABLE_WRITE_WINDOW_CLOSE(1'b1)
    ) u_dut (""")
    s=one(s,"""        .export_rsp_write_error, .export_rsp_write_corrected, .export_busy, .export_parked, .export_protocol_fault
    );""","""        .export_rsp_write_error, .export_rsp_write_corrected, .export_busy, .export_parked, .export_protocol_fault,
        .close_valid(p212_close_valid), .close_ready(p212_close_ready), .close_epoch(p212_close_epoch),
        .close_source_base(p212_close_source_base), .close_source_end(p212_close_source_end),
        .close_dest_base(p212_close_dest_base), .close_dest_end(p212_close_dest_end),
        .close_cfg_terminal_allow(p212_close_cfg_terminal_allow), .close_busy(p212_close_cfg_busy),
        .close_cfg_pay(p212_close_cfg_pay), .close_complete(p212_close_complete),
        .close_paid_epoch(p212_close_paid_epoch), .close_paid_dest_base(p212_close_paid_dest_base),
        .close_paid_dest_end(p212_close_paid_dest_end),
        .p212_source_booked, .p212_source_epoch, .p212_source_base, .p212_source_end,
        .p212_dest_epoch, .p212_dest_base, .p212_dest_end
    );

    VX_dxa_v2_verified_export_close_bind u_close_provenance (
        .clk,.reset,.independent_fault(model_fault || grant_protocol_fault ||
                 import_protocol_fault || compute_protocol_fault || retirement_protocol_fault || export_protocol_fault),
        .write_grant_live(dest_grant_live), .write_grant_epoch(p212_dest_epoch),
        .write_grant_base(p212_dest_base), .write_grant_end(p212_dest_end),
        .source_booked(p212_source_booked), .source_epoch(p212_source_epoch),
        .source_base(p212_source_base), .source_end(p212_source_end),
        .export_valid(export_cmd_valid), .export_ready(export_cmd_ready),
        .export_epoch(export_cmd_epoch), .export_desc(export_cmd_desc_id),
        .export_tag(export_cmd_tag), .export_dst(export_cmd_dst),
        .export_rsp_valid, .export_rsp_ready, .export_rsp_epoch, .export_rsp_desc(export_rsp_desc_id),
        .export_rsp_tag, .export_rsp_dst, .export_rsp_status, .export_rsp_verified_bytes,
        .export_rsp_write_paid, .export_rsp_write_status, .export_rsp_write_error, .export_rsp_write_corrected,
        .verify_valid(verify_cmd_valid), .verify_ready(verify_cmd_ready),
        .verify_epoch(verify_cmd_epoch), .verify_desc(verify_cmd_desc_id),
        .verify_export_tag(verify_cmd_export_tag), .verify_tag(verify_cmd_tag), .verify_dst(verify_cmd_dst),
        .verify_rsp_valid, .verify_rsp_ready, .verify_rsp_epoch, .verify_rsp_desc(verify_rsp_desc_id),
        .verify_rsp_export_tag, .verify_rsp_tag, .verify_rsp_dst, .verify_rsp_status, .verify_rsp_verified_bytes,
        .verify_rsp_cfg_paid, .verify_rsp_read_paid, .verify_rsp_cfg_status, .verify_rsp_read_status,
        .verify_rsp_read_error, .verify_rsp_read_corrected, .verify_protocol_fault(verify_fault),
        .close_valid(p212_close_valid), .close_ready(p212_close_ready),
        .close_epoch(p212_close_epoch), .close_source_base(p212_close_source_base),
        .close_source_end(p212_close_source_end), .close_dest_base(p212_close_dest_base),
        .close_dest_end(p212_close_dest_end), .identity_fault(p212_close_identity_fault)
    );

    assign {p212_c2_active,p212_c2_cfg_enable,p212_c2_cfg_tag,p212_c2_rsp_tag,p212_c2_rsp_status} =
        {u_dut.u_window.grant_active_q,u_dut.cfg_enable,u_dut.cfg_tag,u_dut.cfg_rsp_tag,u_dut.cfg_rsp_status};""")
    s=one(s,"    VX_dxa_v2_guarded_kpair_result_verify #(.REVOKE_VERIFY_WINDOW(1'b1)) u_verify (",
          """    VX_dxa_v2_guarded_kpair_result_verify_core #(
        .REVOKE_VERIFY_WINDOW(1'b1), .TRACK_VERIFIED_WRITE_CLOSE(1'b1)
    ) u_verify (""")
    s=one(s,"        .p161_dest_grant_live(dest_grant_live),","""        .p161_dest_grant_live(dest_grant_live),
        .actual_write_close_cfg_pay(p212_close_cfg_pay), .actual_write_close_epoch(p212_close_paid_epoch),
        .actual_write_close_base(p212_close_paid_dest_base), .actual_write_close_end(p212_close_paid_dest_end),
        .write_close_seen(p212_write_close_seen),""")
    return s


def driver(s):
    s=one(s,"    unsigned revoke_take=0, revoke_paid=0, revoke_hold=0;",
          """    unsigned revoke_take=0, revoke_paid=0, revoke_hold=0;
    unsigned c2_take=0, c2_paid=0, c2_hold=0;""")
    s=one(s,"""        if(d.watch_cfg_valid && d.watch_cfg_ready)
            require(auth_take==1 && ++cfg_take==1,"unexpected actual window config request");
        if(d.watch_cfg_rsp_valid) {
            require(cfg_take==1 && !d.dest_grant_live && !d.export_cmd_ready,"held stock cfg authorized output");
            if(d.watch_cfg_rsp_ready) require(++cfg_paid==1,"duplicate cfg payment");
            else ++cfg_hold;
        }""","""        if(d.watch_cfg_valid && d.watch_cfg_ready) {
            if(d.p212_c2_cfg_enable)
                require(auth_take==1 && ++cfg_take==1,"unexpected actual window config request");
            else
                require(verify_paid==1 && revoke_paid==1 && !d.p211_grant_active &&
                        d.p212_c2_active && d.dest_grant_live && d.p212_c2_cfg_tag==0xa0 &&
                        ++c2_take==1,"write revoke escaped before the actual matched host report paid");
        }
        if(d.watch_cfg_rsp_valid) {
            if(!c2_take) {
                require(cfg_take==1 && !d.dest_grant_live && !d.export_cmd_ready,"held stock cfg authorized output");
                if(d.watch_cfg_rsp_ready) require(++cfg_paid==1,"duplicate cfg payment");
                else ++cfg_hold;
            } else {
                require(verify_paid==1 && d.p212_c2_active && d.dest_grant_live && d.p212_close_cfg_busy &&
                        d.p212_c2_rsp_tag==0xa0 && d.p212_c2_rsp_status==1 &&
                        !d.p212_close_complete && !d.p212_write_close_seen,
                        "unpaid original write revoke changed grant or public evidence");
                if(d.watch_cfg_rsp_ready)
                    require(c2_hold>=hold && d.p212_close_cfg_pay && ++c2_paid==1,
                            "premature or remapped actual write-close payment");
                else
                    ++c2_hold;
            }
        }""")
    s=one(s,"        require(!d.verify_fault,\"unexpected passive-authority or dedicated-read protocol fault\");",
          "        require(!d.verify_fault && !d.p212_close_identity_fault,\"unexpected passive-authority or dedicated-read protocol fault\");")
    s=one(s,"            if(d.verify_rsp_ready) require(++verify_paid==1,\"duplicate post-write verification report\");",
          """            require(d.p212_c2_active && d.dest_grant_live && c2_take==0 && c2_paid==0,
                    "real write grant must remain through the original visible verification report");
            if(d.verify_rsp_ready) require(++verify_paid==1,"duplicate post-write verification report");""")
    s=one(s,"        d.auth_valid=0; d.auth_rsp_ready=0; d.cfg_terminal_allow=0;",
          "        d.auth_valid=0; d.auth_rsp_ready=0; d.cfg_terminal_allow=0; d.p212_close_cfg_terminal_allow=0;")
    s=one(s,"        while(bad_crc ? result==0 : (verify_eligible() ? verify_paid==0 : export_paid==0)) {",
          """        const bool must_close_write=verify_eligible() && verify_mode==Mode::Match;
        while(bad_crc ? result==0 : (verify_eligible() ?
              (verify_paid==0 || (must_close_write && c2_paid==0)) : export_paid==0)) {""")
    s=one(s,"            d.cfg_terminal_allow=cfg_hold>=hold;",
          "            d.cfg_terminal_allow=cfg_hold>=hold; d.p212_close_cfg_terminal_allow=c2_hold>=hold;")
    s=one(s,"                \"physical read-window authority outlived the checked result\");",
          """                "physical read-window authority outlived the checked result");
        require(c2_take==unsigned(must_close_write) && c2_paid==unsigned(must_close_write) &&
                (must_close_write ? (c2_hold>=hold && !d.p212_c2_active && !d.dest_grant_live &&
                                    d.p212_close_complete && d.p212_write_close_seen && !d.verify_fault) :
                                    (!d.p212_close_complete && !d.p212_write_close_seen)),
                "earlier actual write capability did not follow exact matched close ownership");""")
    return one(s,"        d.final();",'''        std::printf("P212_WRITE_WINDOW_CLOSE_PASS takes=%u held=%u pays=%u write_active=%u witness_closed=%u\\n",
                    c2_take,c2_hold,c2_paid,unsigned(d.p212_c2_active),unsigned(d.p212_write_close_seen));
        d.final();''')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--role",choices=("board","driver"),required=True)
    p.add_argument("--source",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!=(BOARD if a.role=="board" else DRIVER):
        raise ValueError("expected exact P211-derived mounted source")
    with a.out.open("x") as out:
        out.write((board if a.role=="board" else driver)(raw.decode()))


if __name__=="__main__":
    main()
