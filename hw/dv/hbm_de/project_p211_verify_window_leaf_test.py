#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Extend the immutable P162 owner fixture with opt-in revoke causality."""
import argparse
from hashlib import sha256
from pathlib import Path

ADDED=r'''
    task automatic revoke_offer_check;
        no_terminal("verification escaped before a paid revoke");
        check(cfg_valid && !cfg_enable && !cfg_allow_read && !cfg_allow_write &&
              cfg_window_base=='0 && cfg_window_end=='0 && cfg_tag==(CFG^8'h01) &&
              !client_req_valid && busy, "not the exact distinct held revoke offer");
    endtask

    task automatic close_case(input string name, input logic[63:0] address, input logic fault_after_offer,
                              input logic [1:0] bad_control);
        init_case(name,address);
        start_verify();
        accept_config(address[31:0],address[31:0]+32'd64);
        pay_config(2'd0);
        cfg_terminal_allow=0;
        accept_read(address[30:6]);
        client_rsp_valid=1;
        client_rsp_status=3'd0;
        client_rsp_data=ORIGINAL;
        read_terminal_allow=1;
        #1;
        check(client_rsp_ready && !verify_rsp_valid,"owned real read is not independently drainable");
        step();client_rsp_valid=0;
        cfg_ready=0;
        #1;revoke_offer_check();
        step();
        if(fault_after_offer) begin
            independent_fault=1;
            #1;
            check(protocol_fault,"late independent fault missing during owed close");
        end
        repeat(4) begin
            revoke_offer_check();
            check(configurations==1 && config_replies==1,"held revoke accrued fake debt");
            step();
        end
        cfg_ready=1;step();cfg_ready=0;
        check(configurations==2 && config_replies==1 && !cfg_valid,"revoke was not accepted once");
        cfg_rsp_valid=1;
        cfg_rsp_status=bad_control==2 ? 2'd0 : 2'd1;
        cfg_rsp_tag=bad_control==1 ? CFG : (CFG^8'h01);
        repeat(3) begin
            #1;
            check(!cfg_rsp_ready && config_replies==1,"held raw config response paid without READY");
            no_terminal("raw intended revoke result leaked to host");
            step();
        end
        cfg_terminal_allow=1;#1;
        if(bad_control!=0) begin
            check(protocol_fault && !cfg_rsp_ready,"wrong close response tag/status could pay");
            step();
            cfg_rsp_tag=CFG^8'h01;cfg_rsp_status=2'd1;#1;
            check(!cfg_rsp_ready && config_replies==1,"replacement requalified refused close debt");
            no_terminal("refused close authorized a verification report");
            step();
        end else begin
            check(cfg_rsp_ready && !verify_rsp_valid,"exact late close response not drainable");
            step();cfg_rsp_valid=0;#1;
            check_report(address,fault_after_offer?3'd5:3'd0,fault_after_offer?7'd0:7'd64,2'd0,1'b1);
            check(config_replies==2 && reports==0,"close overwrote the original install/read evidence");
            step();
            check_report(address,fault_after_offer?3'd5:3'd0,fault_after_offer?7'd0:7'd64,2'd0,1'b1);
            verify_rsp_ready=1;step();
            check(reports==1 && !verify_rsp_valid && !cfg_valid && !client_req_valid,
                  "scoped close or verification was repeated after payment");
        end
    endtask

    initial begin
        close_case("good held revoke",DST,1'b0,0);
        close_case("held revoke drains under later independent fault",END_BEAT,1'b1,0);
        close_case("old install tag cannot close newly owed revoke",DST,1'b0,1);
        close_case("install status cannot pay newly owed revoke",DST,1'b0,2);
        $display("P211_VERIFY_REVOKE_OWNER_PASS checks=%0d cases=%0d",checks,scenarios);
        $finish;
    end
endmodule
'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source",type=Path,required=True)
    parser.add_argument("--out",type=Path,required=True)
    a=parser.parse_args()
    raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!="34651e05f4b9495f409b9bd02a561d579b068fdd61272f27cbec57f6a3cad9e2":
        raise ValueError("expected exact P162 owner test fixture")
    s=raw.decode()
    previous="    VX_dxa_v2_guarded_kpair_result_verify_owner u_dut (.*);"
    assert s.count(previous)==1
    s=s.replace(previous,"    VX_dxa_v2_guarded_kpair_result_verify_owner #(.REVOKE_VERIFY_WINDOW(1'b1)) u_dut (.*);")
    start=s.index('    initial begin\n        read_case("cold_match_held_late_fault"')
    with a.out.open("x") as out:
        out.write(s[:start]+ADDED)


if __name__=="__main__":
    main()
