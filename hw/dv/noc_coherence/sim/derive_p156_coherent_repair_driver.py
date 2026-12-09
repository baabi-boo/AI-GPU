#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Build a separately named same-beat repair witness over the frozen coherent mount."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN = "f8f46b86025ab6b2f4812c56869aeb231d86300d3333a6779cb2b875a97d7210"
OLD = "tb_p2_guarded_rs_single_die_partitioned_top"
TOP = "tb_p2_guarded_rs_single_die_partitioned_repair_top"


def derive(raw):
    if sha256(raw).hexdigest() != PIN:
        raise ValueError("not the exact structural ancestor")
    s = raw.decode("ascii")
    # Keep the maintained request/report ABI, real core scoreboard and bring-up.
    # Replace only scenario-specific observers and test entrypoints.
    def one(a, b):
        nonlocal s
        if s.count(a) != 1:
            raise ValueError(f"unbound repair witness anchor: {a[:90]!r}")
        s = s.replace(a, b, 1)

    def region(a, b, text):
        if s.count(a) != 1 or s.count(b) != 1:
            raise ValueError("unbound repair witness body region")
        start, end = s.index(a), s.index(b)
        if not start < end:
            raise ValueError("reordered body anchors")
        one(s[start:end], text)

    one('#include "V'+OLD+'.h"', '#include "V'+TOP+'.h"')
    one("    V"+OLD+" d;", "    V"+TOP+" d;")
    one("constexpr Addr span_base=0x2440, span_end=0x2500, target=0x2480, peer=0xffffff00;",
        "constexpr Addr target=0x2480, peer=0xffffff00;")
    one("constexpr std::array<Window,2> windows{{{span_base,target,2,1},{target,span_end,12,2}}};",
        "constexpr Window window{target,target+64,4,1};")
    one("read=2, ref=4", "read=2, write=3, ref=4")
    one("    bool phy_paid=false,maintenance=false;",
        "    bool phy_paid=false,maintenance=false,repair=false;\n    Code staged{};")
    region("    unsigned phy_reads=", "    std::array<Client,3>",
           """    unsigned phy_reads=0, phy_writes=0, phy_receipts=0, native_reads=0, native_writes=0, native_receipts=0;
    unsigned core_receipts=0, report_hold=0, scrub_read_paid=0, repair_phy_paid=0, repair_native_paid=0;
    unsigned target_guard_at=0, target_native_at=0, peer_under_repair=0;
    std::optional<unsigned> target_foreground_tag, scrub_native_tag;
    bool allow_repair=false;
    Code storage{};
""")
    one("    std::array<Round,2> rounds{};", "    Round round{};")
    one("        check(a==peer||a==span_base||a==target||a==span_base+128,\"unexpected modeled address\");",
        "        check(a==peer||a==target,\"unexpected modeled address\");")
    one("    unsigned failed_valid=0;", "    std::array<unsigned,lanes> port_status{};\n    unsigned failed_valid=0;")
    one("               elapsed==o.elapsed&&failed_valid==o.failed_valid;",
        "               elapsed==o.elapsed&&port_status==o.port_status&&failed_valid==o.failed_valid;")
    one("            r.elapsed[l]=d.round_lane_elapsed_cycles[l];",
        "            r.elapsed[l]=d.round_lane_elapsed_cycles[l];r.port_status[l]=d.round_lane_port_status[l];")
    region("    void drive_phy() {", "    void observe_core()", """    bool physical_repair_owed() const {
        return flight[2] && flight[2]->repair && flight[2]->token && !flight[2]->phy_paid;
    }

    void drive_phy() {
        d.phy_cmd_ready=15;d.phy_cpl_valid=d.phy_cpl_write=d.phy_cpl_error=0;
        for(unsigned l=0;l<lanes;++l) {
            d.phy_cpl_token[l]=0;pack(d.phy_cpl_rcode[l],Code{});
            const auto& f=flight[l];
            if(!f || !f->token || f->phy_paid || f->due>cycle ||
               (f->repair && !allow_repair)) continue;
            d.phy_cpl_valid|=1u<<l;d.phy_cpl_token[l]=*f->token;
            if(f->repair) d.phy_cpl_write|=1u<<l;
            else pack(d.phy_cpl_rcode[l],f->staged);
        }
    }
    void observe_round() {
        check(d.round_valid==d.paid_report_valid,"public result is not the original span report");
        if(d.paid_run_valid&&d.paid_run_ready) {
            check(armed==1&&!launches&&!reports&&d.paid_run_start_addr==window.start&&
                  d.paid_run_end_addr==window.end&&d.paid_run_max_attempts==1,
                  "unexpected actual one-beat maintenance admission");
            round.tag=d.paid_run_id;round.start=cycle;++launches;
        }
        if(d.round_valid) {
            const auto now=raw_report();
            check(launches==1&&!reports&&repair_native_paid&&round.s[2].rsp==1&&
                  now.tag==round.tag&&now.epoch==epoch&&now.index==1&&now.status==0&&
                  now.target_mask==4&&now.launch_mask==4&&now.receipt_mask==4&&now.attempted==1&&
                  now.clean==0&&now.repaired==1&&now.start==window.start&&now.end==window.end&&
                  now.plan_end==window.end&&now.failed_valid==0,"wrong original repaired report or early publication");
            for(unsigned l=0;l<lanes;++l) {
                const unsigned selected=l==2;
                check(round.s[l].req==selected&&round.s[l].rsp==selected&&
                      round.s[l].native==2*selected&&now.lane_attempted[l]==selected&&
                      now.lane_clean[l]==0&&now.lane_repaired[l]==selected&&now.lane_status[l]==0&&
                      now.next_addr[l]==(selected?0x940u:0u)&&now.port_status[l]==0,
                      "unexpected lane work in the original repaired report");
            }
            if(held) check(now==*held,"held repair report changed");
            if(d.round_ready) {
                check(d.paid_report_ready&&!d.arm_ready,"old report escaped its payable edge");
                held.reset();++reports;
            } else {
                check(!d.paid_report_ready,"old report was paid before ready");held=now;++report_hold;
            }
        } else check(!held,"held repair report disappeared");
    }

    void observe_phy() {
        for(unsigned l=0;l<lanes;++l) {
            if(bit(d.phy_cmd_valid&d.phy_cmd_ready,l)) {
                const unsigned op=d.phy_cmd_op[l],bank=d.phy_cmd_bank[l],row=d.phy_cmd_row[l],col=d.phy_cmd_col[l];
                check(bank<8,"invalid modeled bank");
                auto& open=rows[l][bank];auto& f=flight[l];
                const auto code=unpack<72>(d.phy_cmd_wcode[l]);
                if(op==read||op==write) {
                    const bool writing=op==write;
                    check(f&&!f->token&&open&&*open==row&&physical(l,bank,row,col)==f->addr&&
                          writing==f->repair,"modeled CAS has no exact original native owner");
                    f->token=d.phy_cmd_token[l];f->due=cycle+4;
                    if(writing) {
                        check(!phy_writes&&l==2&&scrub_read_paid&&code==encode(image(target))&&
                              storage!=code&&repair_phy_paid==0,"repair CAS did not supply independent RS code");
                        f->staged=code;++phy_writes;
                    } else {
                        check(code==Code{},"READ carried a write payload");
                        f->staged=f->addr==target?storage:encode(image(f->addr));++phy_reads;
                    }
                } else {
                    check(d.phy_cmd_token[l]==0&&code==Code{},"bank command carried data or token");
                    if(op==act){check(!open,"ACT on open bank");open=row;}
                    else if(op==pre){check(open.has_value(),"PRE on closed bank");open.reset();}
                    else check(op==ref&&!open,"unexpected bank command or open-bank REF");
                }
            }
            if(bit(d.phy_cpl_valid&d.phy_cpl_ready,l)) {
                auto& f=flight[l];
                check(f&&f->token&&!f->phy_paid&&d.phy_cpl_token[l]==*f->token&&
                      bit(d.phy_cpl_write,l)==f->repair&&!bit(d.phy_cpl_error,l),
                      "unowned physical completion");
                if(f->repair) {
                    check(allow_repair&&storage!=f->staged&&!repair_phy_paid&&clients[0].done&&target_guard_at,
                          "repair storage changed or completion paid before required overlap");
                    storage=f->staged;repair_phy_paid=cycle;
                }
                f->phy_paid=true;++phy_receipts;
            }
        }
    }

    void observe_guard() {
        if(bit(d.fg_req_valid&d.fg_req_ready,0)) {
            check(clients[1].accepted&&clients[1].backing==1&&!target_foreground_tag&&
                  d.fg_req_beat[0]==(target>>6)&&!bit(d.fg_req_write,0)&&d.fg_req_tag[0]==clients[1].id,
                  "typed target did not reach the original foreground router");
            target_foreground_tag=d.fg_req_tag[0];
        }
        if((d.lane_req_valid[2]&d.lane_req_ready[2])&1) {
            check(clients[1].accepted&&clients[1].backing==1&&!target_guard_at&&
                  target_foreground_tag&&d.lane_req_tag[2][0]==*target_foreground_tag&&
                  d.lane_req_op[2][0]==0&&d.lane_req_beat[2][0]==local(target)&&
                  physical_repair_owed()&&!allow_repair,"target did not enqueue in the real held lane guard");
            target_guard_at=cycle;
        }
        if(physical_repair_owed()&&!allow_repair) {
            check(!d.round_valid&&!d.paid_report_valid&&!d.maintenance_rsp_valid[2]&&
                  !bit(d.backing_rsp_valid,0)&&!bit(d.owner_read_valid,0)&&
                  !bit(d.slc_cmd_valid&d.slc_cmd_fill,0)&&
                  !bit(d.core_rsp_valid,1)&&clients[1].read_receipts==0&&!clients[1].fill,
                  "repair was reported or target advanced before physical payment");
            if(bit(d.native_req_valid,2)) {
                check(bit(d.native_req_write,2),"young target even offered native READ during unpaid corrective WRITE");
            }
        }
    }

    void observe_native() {
        for(unsigned l=0;l<lanes;++l) {
            auto& f=flight[l];
            if(bit(d.native_rsp_valid&d.native_rsp_ready,l)) {
                check(f&&f->phy_paid&&d.native_rsp_tag[l]==f->native_tag&&
                      bit(d.native_rsp_write,l)==f->repair&&!bit(d.native_rsp_error,l)&&
                      bit(d.native_rsp_corrected,l)==(f->maintenance&&!f->repair)&&
                      unpack<64>(d.native_rsp_data[l])==(f->repair?Beat{}:image(f->addr)),
                      "native completion does not match exact original operation and corrected payload");
                if(f->maintenance) {
                    ++round.s[l].native;
                    if(f->repair) {
                        check(repair_phy_paid&&repair_phy_paid<cycle&&!repair_native_paid&&storage==encode(image(target)),
                              "repair native receipt did not follow exact PHY receipt");
                        repair_native_paid=cycle;
                    } else {
                        check(!scrub_read_paid&&l==2,"unexpected corrected native read");
                        scrub_read_paid=cycle;
                    }
                }
                f.reset();++native_receipts;
            }
            if(bit(d.native_req_valid,l)) {
                const bool writing=bit(d.native_req_write,l);
                const Addr a=Addr(d.native_req_beat[l])*256+64*l;
                const bool scrub_read=!writing&&l==2&&round.s[2].req&&round.s[2].native==0&&launches==1;
                check(!f,"duplicate native operation on modeled lane");
                if(writing) {
                    check(l==2&&a==target&&scrub_read_paid&&scrub_native_tag&&!native_writes&&
                          d.native_req_tag[l]==(*scrub_native_tag^4u)&&round.s[2].native==1&&
                          unpack<64>(d.native_req_data[l])==image(target),"wrong real corrective native WRITE");
                } else if(!scrub_read) {
                    const unsigned node=a==peer?0:1;
                    check(core[node]&&core[node]->accepted&&!core[node]->warm&&core[node]->addr==a&&
                          (a!=target||(target_guard_at&&repair_native_paid&&repair_native_paid<cycle&&
                                      storage==encode(image(target)))),"young native READ escaped true repair ownership");
                } else check(a==target,"scrub reached the wrong modeled address");
                if (!bit(d.native_req_ready,l)) continue;
                if(writing) ++native_writes;
                else {
                    ++native_reads;
                    if(scrub_read) {
                        check(!scrub_native_tag&&(d.native_req_tag[l]&4u)==0,"old native read carried the wrong guard direction");
                        scrub_native_tag=d.native_req_tag[l];
                    } else check(core[a==peer?0:1]->native++==0,"repeated coherent backing READ");
                    if(a==target&&!scrub_read) target_native_at=cycle;
                }
                f=Flight{a,d.native_req_tag[l],std::nullopt,0,false,scrub_read||writing,writing,{}};
            }
        }
    }

    void observe_maintenance() {
        for(unsigned l=0;l<lanes;++l) {
            if(d.maintenance_req_valid[l]&&d.maintenance_req_ready[l]) {
                auto& s=round.s[l];
                check(l==2&&launches==1&&!reports&&s.req++==0&&d.maintenance_req_op[l]==scrub&&
                      d.maintenance_req_beat[l]==local(target),"not the original lane-two SCRUB take");
                s.tag=d.maintenance_req_tag[l];
            }
            if(d.maintenance_rsp_valid[l]) {
                auto& s=round.s[l];
                check(l==2&&repair_native_paid&&s.req==1&&s.native==2&&
                      d.maintenance_rsp_tag[l]==s.tag&&d.maintenance_rsp_op[l]==scrub&&
                      !d.maintenance_rsp_error[l]&&d.maintenance_rsp_corrected[l],
                      "original corrected SCRUB result appeared early or changed");
                if(d.maintenance_rsp_ready[l]) check(s.rsp++==0,"duplicate original SCRUB receipt");
            }
        }
    }
""")
    one("                c.done=true;++core_receipts;",
        "                if(n==1)check(d.round_valid&&!d.round_ready,\"target public result did not overlap the genuine held report\");\n                c.done=true;++core_receipts;")
    one("                if(n==0&&flight[2]&&flight[2]->maintenance&&!flight[2]->phy_paid)++peer_under_patrol;",
        "                if(n==0&&physical_repair_owed()&&!allow_repair&&target_guard_at)++peer_under_repair;")
    region("            check(d.scope_aperture_mask", "            observe_round();", """            check(d.scope_aperture_mask==(d.active?2u:0u),"repair lease did not stay in the selected upper aperture");
            if(d.media_format_ready&&d.media_format_valid)++formats;
            if(d.arm_valid&&d.arm_ready) {
                check(!armed&&d.arm_epoch==epoch&&d.arm_rounds==1&&d.arm_start_addr==window.start&&
                      d.arm_end_addr==window.end,"repair ARM accepted unexpected geometry");
                ++armed;
            }
            observe_guard();
""")
    one("            observe_maintenance();\n            observe_native();",
        "            observe_native();\n            observe_maintenance();")
    one("    void request(Client& c) {", "    void offer(Client& c) {")
    one("        d.core_req_valid&=~(1u<<c.node);\n        await([&]{return c.done;});",
        "        d.core_req_valid&=~(1u<<c.node);\n    }\n    void request(Client& c) {\n        offer(c);\n        await([&]{return c.done;});")
    one("        d.arm_start_addr=windows[0].start;d.arm_end_addr=windows[0].end;",
        "        d.arm_start_addr=window.start;d.arm_end_addr=window.end;")
    region("public:\n    void run() {", "};\n}\n\nint main", """public:
    void run() {
        storage=encode(image(target));
        storage[0]^=0xa1;storage[1]^=0x13;
        initialize();
        d.arm_valid=1;await([&]{return armed==1;});d.arm_valid=0;
        await([&]{return physical_repair_owed();});
        offer(clients[1]);
        await([&]{return target_guard_at!=0;});
        request(clients[0]);
        check(peer_under_repair==1&&physical_repair_owed()&&!clients[1].done&&!clients[1].native&&
              !repair_native_paid&&!d.round_valid,"unrelated read did not retire with real repair and target debt");
        for(unsigned i=0;i<9;++i)tick();
        allow_repair=true;
        await([&]{return clients[1].done;});
        await([&]{return held.has_value();});
        request(clients[2]);
        check(reports==0&&report_hold>12&&clients[2].hit&&!clients[2].native&&
              target_guard_at<repair_phy_paid&&repair_phy_paid<repair_native_paid&&
              repair_native_paid<target_native_at&&storage==encode(image(target)),
              "target/refill/warm result did not follow paid original repair, or report did not hold");
        d.round_ready=1;await([&]{return reports==1;});
        for(unsigned n=0;n<period+12;++n)tick();
        check(!d.active&&!d.span_busy&&!d.round_valid&&!d.paid_run_valid&&launches==1&&
              phy_reads==3&&phy_writes==1&&phy_receipts==4&&native_reads==3&&native_writes==1&&
              native_receipts==4&&core_receipts==3&&
              std::none_of(flight.begin(),flight.end(),[](const auto& f){return f.has_value();}),
              "terminal exact read/write/receipt totals did not reconcile");
        d.final();
        std::cout<<"PASS p2_guarded_rs_single_die_partitioned_repair checks="<<checks<<" cycles="<<cycle
                 <<" phy_reads="<<phy_reads<<" phy_repairs="<<phy_writes
                 <<" native_reads="<<native_reads<<" native_writes="<<native_writes
                 <<" core_responses="<<core_receipts<<" peer_while_repair="<<peer_under_repair
                 <<" target_wait="<<target_native_at-target_guard_at<<" report_hold="<<report_hold<<'\\n';
    }
""")
    entry = "    const bool denial="
    if s.count(entry) != 1 or not s.endswith("\n}\n"):
        raise ValueError("unexpected final main witness")
    one(s[s.index(entry):s.rfind("\n}")], """    if(argc!=1){std::cerr<<"Unexpected repair witness option\\n";return 2;}
    try {Bench b;b.run();}
    catch(const std::exception& e){std::cerr<<"P156 model failed: "<<e.what()<<'\\n';return 1;}""")
    return s.encode("ascii")


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--out-dir", type=Path, required=True)
    a = p.parse_args()
    raw = derive(a.source.read_bytes())
    a.out_dir.mkdir(exist_ok=False)
    f = a.out_dir/(TOP+".cpp")
    f.write_bytes(raw)
    print(sha256(raw).hexdigest(),f.name)


if __name__ == "__main__":
    main()
