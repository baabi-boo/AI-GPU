#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project the exact P152 native driver onto two clean programmed P2 epochs."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

OLD="p2_guarded_rs_single_die_autonomous_top"
NEW="p2_guarded_rs_single_die_programmable_top"
PIN="714c2acd9973eab64f423bf4bbad8993739e5993d546888d61cd65d493968e48"

def derive(data):
    if sha256(data).hexdigest()!=PIN: raise ValueError("frozen P152 driver changed")
    text=data.decode("ascii")
    edits=[]
    def replace(a,b):
        nonlocal text
        if text.count(a)!=1: raise ValueError(f"unbound exact driver anchor {a[:70]!r}")
        edits.append((a,b))
        text=text.replace(a,b,1)
    replace(f'#include "Vtb_{OLD}.h"',f'#include "Vtb_{NEW}.h"')
    replace(f"    Vtb_{OLD} d;",f"    Vtb_{NEW} d;")
    replace("constexpr unsigned lanes=4, period=70, epoch=17;",
            "constexpr unsigned lanes=4, period=70, epoch=17;\n"
            "struct Window { Addr start,end;unsigned mask,count; };")
    replace("constexpr Addr span_base=0x2440, span_end=0x2500, target=0x2480, peer=0xffffff00;",
            """constexpr Addr span_base=0x2440, span_end=0x2500, target=0x2480, peer=0xffffff00;
constexpr std::array<Window,2> windows{{{span_base,target,2,1},{target,span_end,12,2}}};""")
    replace("unsigned core_receipts=0, first_report_hold=0, paid_first_at=0, peer_under_patrol=0;",
            "unsigned core_receipts=0, paid_first_at=0, second_arm_at=0, peer_under_patrol=0;\n"
            "    std::array<unsigned,2> report_hold{};")
    replace("(l==2 && f->maintenance && reports==0 && !free_first_upper))",
            "(l==2 && f->maintenance && reports==1 && !free_first_upper))")
    replace("""            check(armed==1&&launches<2&&launches==reports,"unexpected actual periodic admission");
            auto& r=rounds[launches];
            r.tag=d.paid_run_id;r.start=cycle;
            if(launches)check(r.tag!=rounds[0].tag&&cycle>=paid_first_at+period,
                              "new round reused tag or began before post-report interval");""",
         """            check(armed==launches+1&&launches<2&&launches==reports,"unexpected actual periodic admission");
            const auto& w=windows[launches];
            check(d.paid_run_start_addr==w.start&&d.paid_run_end_addr==w.end&&d.paid_run_max_attempts==w.count,
                  "actual stock RUN did not retain leased geometry");
            auto& r=rounds[launches];
            r.tag=d.paid_run_id;r.start=cycle;
            if(launches)check(r.tag!=rounds[0].tag&&second_arm_at>paid_first_at&&cycle>=second_arm_at+period,
                              "successor RUN reused tag, skipped new ownership or bypassed its timer");""")
    replace("""            check(now.tag==r.tag && now.epoch==epoch && now.index==reports+1 && now.status==0 &&
                  now.target_mask==14 && now.launch_mask==14 && now.receipt_mask==14 &&
                  now.attempted==3 && now.clean==3 && now.repaired==0 &&
                  now.start==span_base && now.end==span_end && now.plan_end==span_end &&
                  now.failed_valid==0,"unexpected original round payload");
            for(unsigned l=0;l<lanes;++l) {
                const unsigned selected=l!=0;""",
         """            const auto& w=windows[reports];
            check(now.tag==r.tag && now.epoch==epoch+reports && now.index==1 && now.status==0 &&
                  now.target_mask==w.mask && now.launch_mask==w.mask && now.receipt_mask==w.mask &&
                  now.attempted==w.count && now.clean==w.count && now.repaired==0 &&
                  now.start==w.start && now.end==w.end && now.plan_end==w.end &&
                  now.failed_valid==0,"unexpected original round payload");
            for(unsigned l=0;l<lanes;++l) {
                const unsigned selected=bit(w.mask,l);""")
    replace('                check(d.paid_report_ready,"public result did not pay original stock receipt");',
            '                check(d.paid_report_ready&&!d.arm_ready,"public result payment did not retain the old epoch through its edge");')
    replace('held=now;if(!reports)++first_report_hold;','held=now;++report_hold[reports];')
    replace("            if(d.arm_valid&&d.arm_ready)++armed;",
            """            if(d.arm_valid&&d.arm_ready) {
                check(armed==reports&&armed<2&&d.arm_epoch==epoch+armed&&d.arm_rounds==1&&
                      d.arm_start_addr==windows[armed].start&&d.arm_end_addr==windows[armed].end,
                      "actual arm did not accept distinct exact programmed geometry after old payment");
                if (armed) second_arm_at=cycle;
                ++armed;
            }""")
    replace("        d.arm_valid=0;d.arm_epoch=epoch;d.arm_period_cycles=period;d.arm_rounds=2;",
            "        d.arm_valid=0;d.arm_epoch=epoch;d.arm_period_cycles=period;d.arm_rounds=1;\n"
            "        d.arm_start_addr=windows[0].start;d.arm_end_addr=windows[0].end;")
    replace("""        d.arm_valid=1;await([&]{return armed==1;});d.arm_valid=0;
        await([&]{return flight[2]&&flight[2]->maintenance&&flight[2]->token;});""",
         """        d.arm_valid=1;await([&]{return armed==1;});d.arm_valid=0;
        await([&]{return held.has_value();});
        d.arm_epoch=epoch+1;d.arm_start_addr=windows[1].start;d.arm_end_addr=windows[1].end;
        d.arm_valid=1;
        for(unsigned n=0;n<11;++n) {
            tick();
            check(!d.arm_ready&&armed==1&&launches==1&&reports==0,
                  "offered successor bypassed old held report");
        }
        d.round_ready=1;
        await([&]{return reports==1;});
        d.round_ready=0;
        await([&]{return armed==2;});
        d.arm_valid=0;
        await([&]{return flight[2]&&flight[2]->maintenance&&flight[2]->token;});""")
    replace('        check(reports==0&&first_report_hold>12&&launches==1,"foreground was not independent of real held maintenance report");',
            '        check(reports==1&&report_hold[0]>=11&&report_hold[1]>12&&launches==2,\n'
            '              "foreground was not independent of real held maintenance report");')
    replace('              phy_reads==8&&phy_receipts==8&&native_reads==8&&native_receipts==8&&core_receipts==3&&',
            '              phy_reads==5&&phy_receipts==5&&native_reads==5&&native_receipts==5&&core_receipts==3&&')
    replace('PASS p2_guarded_rs_single_die_autonomous_mounted','PASS p2_guarded_rs_single_die_programmable_mounted')
    replace('<<" report_hold="<<first_report_hold<<" second_interval="<<rounds[1].start-paid_first_at',
            '<<" first_report_hold="<<report_hold[0]<<" second_report_hold="<<report_hold[1]\n'
            '                  <<" second_interval="<<rounds[1].start-second_arm_at')
    replace('P152 model failed:','P154 model failed:')
    back=text
    for a,b in reversed(edits):
        if back.count(b)!=1: raise ValueError("inverse anchor is not unique")
        back=back.replace(b,a,1)
    if back.encode("ascii")!=data: raise ValueError("source inverse mismatch")
    return text.encode("ascii"),len(edits)

def main():
    cli=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    cli.add_argument("--source",type=Path,required=True)
    cli.add_argument("--out-dir",type=Path,required=True)
    a=cli.parse_args()
    raw,sites=derive(a.source.read_bytes())
    a.out_dir.mkdir(exist_ok=False)
    name="tb_"+NEW+".cpp"
    (a.out_dir/name).write_bytes(raw)
    print(json.dumps({"artifact":name,"source_sha256":PIN,"derived_sha256":sha256(raw).hexdigest(),
                      "inverse_verified":True,"edit_sites":sites},sort_keys=True))

if __name__=="__main__": main()
