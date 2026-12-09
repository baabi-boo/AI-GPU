#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Instrument the real P162 verifier's opt-in paid window revocation."""
import argparse
from hashlib import sha256
from pathlib import Path

BOARD="d95651db66e43e0d1dfa6bd0495041ad088cd865999c0f232b5f0b6095d85640"
DRIVER="19e53afd6af38d7fde544dacf0ae307c984a5a3196f98dcf0834f4fd1494beb8"


def one(s,old,new):
    if s.count(old)!=1:
        raise ValueError(f"ambiguous P211 projection anchor {old[:64]!r}")
    return s.replace(old,new)


def board(s):
    s=one(s,"    VX_dxa_v2_guarded_kpair_result_verify u_verify (",
          "    VX_dxa_v2_guarded_kpair_result_verify #(.REVOKE_VERIFY_WINDOW(1'b1)) u_verify (")
    s=one(s,"    output wire verify_mon_cfg_valid, verify_mon_cfg_ready, verify_mon_cfg_rsp_valid, verify_mon_cfg_rsp_ready,",
          """    output wire verify_mon_cfg_valid, verify_mon_cfg_ready, verify_mon_cfg_rsp_valid, verify_mon_cfg_rsp_ready,
    output wire p211_cfg_enable, p211_cfg_allow_read, p211_cfg_allow_write, p211_grant_active,
    output wire [7:0] p211_cfg_tag, p211_rsp_tag,
    output wire [1:0] p211_rsp_status,""")
    return one(s,"    assign {verify_mon_cfg_valid, verify_mon_cfg_ready, verify_mon_cfg_rsp_valid, verify_mon_cfg_rsp_ready} =",
               """    assign {p211_cfg_enable,p211_cfg_allow_read,p211_cfg_allow_write,p211_grant_active} =
        {u_verify.cfg_enable,u_verify.cfg_allow_read,u_verify.cfg_allow_write,u_verify.u_window.grant_active_q};
    assign {p211_cfg_tag,p211_rsp_tag,p211_rsp_status} =
        {u_verify.cfg_tag,u_verify.cfg_rsp_tag,u_verify.cfg_rsp_status};
    assign {verify_mon_cfg_valid, verify_mon_cfg_ready, verify_mon_cfg_rsp_valid, verify_mon_cfg_rsp_ready} =""")


def driver(s):
    s=one(s,"    unsigned vcfg_take=0, vcfg_paid=0, vcfg_hold=0;",
          """    unsigned vcfg_take=0, vcfg_paid=0, vcfg_hold=0;
    unsigned revoke_take=0, revoke_paid=0, revoke_hold=0;""")
    s=one(s,'''        if(d.verify_mon_cfg_valid && d.verify_mon_cfg_ready)
            require(verify_take==1 && ++vcfg_take==1,"stock read window wasn't independently authorized");
        if(d.verify_mon_cfg_rsp_valid) {
            require(vcfg_take==1 && !d.verify_mon_guard_valid,"read happened with stock cfg held");
            if(d.verify_mon_cfg_rsp_ready) require(++vcfg_paid==1,"duplicate verify cfg receipt");
            else ++vcfg_hold;
        }''','''        if(d.verify_mon_cfg_valid && d.verify_mon_cfg_ready) {
            if(d.p211_cfg_enable)
                require(verify_take==1 && !d.p211_grant_active && d.p211_cfg_tag==0x9e &&
                        d.p211_cfg_allow_read && !d.p211_cfg_allow_write && ++vcfg_take==1,
                        "stock read window wasn't independently authorized");
            else
                require(verify_client_paid==1 && vcfg_paid==1 && d.p211_grant_active &&
                        !d.verify_rsp_valid && !d.p211_cfg_allow_read && !d.p211_cfg_allow_write &&
                        d.p211_cfg_tag==0x9f && ++revoke_take==1,
                        "real read-window close was not the exact post-read revoke");
        }
        if(d.verify_mon_cfg_rsp_valid) {
            require(vcfg_take==1 && !d.verify_mon_guard_valid,"read happened with stock cfg held");
            if(!revoke_take) {
                require(d.p211_rsp_tag==0x9e && d.p211_rsp_status==0 && !d.p211_grant_active,
                        "first real config response must install on its own payment");
                if(d.verify_mon_cfg_rsp_ready) require(++vcfg_paid==1,"duplicate verify cfg receipt");
                else ++vcfg_hold;
            } else {
                require(d.p211_rsp_tag==0x9f && d.p211_rsp_status==1 && d.p211_grant_active &&
                        !d.verify_rsp_valid && verify_client_paid==1,
                        "unpaid real revoke changed grant or leaked the checked report");
                if(d.verify_mon_cfg_rsp_ready)
                    require(revoke_hold>=hold && ++revoke_paid==1,"duplicate or premature normal revoke receipt");
                else
                    ++revoke_hold;
            }
        }''')
    s=one(s,"""        if(d.verify_rsp_valid) {
            const unsigned status=""",
          """        if(d.verify_rsp_valid) {
            require(revoke_paid==1 && !d.p211_grant_active,
                    "verification report escaped before the actual revoke response paid");
            const unsigned status=""")
    s=one(s,"            d.verify_cfg_allow=vcfg_hold>=hold;",
          "            d.verify_cfg_allow=revoke_take ? revoke_hold>=hold : vcfg_hold>=hold;")
    s=one(s,'''                "wrong final balance for independently checked post-WR read");
        const char* name=''','''                "wrong final balance for independently checked post-WR read");
        require(revoke_take==reader && revoke_paid==reader &&
                (!reader || (revoke_hold>=hold && !d.p211_grant_active)),
                "physical read-window authority outlived the checked result");
        const char* name=''')
    return one(s,"        d.final();",'''        std::printf("P211_VERIFY_WINDOW_REVOKE_PASS takes=%u held=%u pays=%u window_active=%u\\n",
                    revoke_take,revoke_hold,revoke_paid,unsigned(d.p211_grant_active));
        d.final();''')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--role",choices=("board","driver"),required=True)
    p.add_argument("--source",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!=(BOARD if a.role=="board" else DRIVER):
        raise ValueError("expected exact P162-derived mounted source")
    with a.out.open("x") as out:
        out.write((board if a.role=="board" else driver)(raw.decode()))


if __name__=="__main__":
    main()
