#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exercise reusable scoped pause/resume through the unchanged coherent data path."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN = "f8f46b86025ab6b2f4812c56869aeb231d86300d3333a6779cb2b875a97d7210"
OLD = "tb_p2_guarded_rs_single_die_partitioned_top"
NEW = "tb_p2_guarded_rs_single_die_paused_top"


def derive(raw):
    if sha256(raw).hexdigest() != PIN:
        raise ValueError("unexpected frozen coherent witness")
    s = raw.decode("ascii")

    def one(a, b):
        nonlocal s
        if s.count(a) != 1:
            raise ValueError(f"unbound pause witness anchor: {a[:70]!r}")
        s = s.replace(a, b, 1)

    def region(a, b, body):
        if s.count(a) != 1 or s.count(b) != 1 or s.index(a) >= s.index(b):
            raise ValueError("ambiguous witness region")
        one(s[s.index(a):s.index(b)], body)

    one('#include "V'+OLD+'.h"', '#include "V'+NEW+'.h"')
    one("    V"+OLD+" d;", "    V"+NEW+" d;")
    one("constexpr std::array<Window,2> windows{{{span_base,target,2,1},{target,span_end,12,2}}};",
        "constexpr std::array<Window,2> windows{{{target,target+64,4,1},{target,target+64,4,1}}};")
    one("    unsigned core_receipts=0, paid_first_at=0, second_arm_at=0, peer_under_patrol=0;",
        """    unsigned core_receipts=0, resume_at=0, peer_while_paused=0;
    unsigned pause_count=0, resume_count=0, disable_count=0;
    std::array<unsigned,2> report_paid_at{}, pause_at{};""")
    one("    bool free_first_upper=false, denied_offer=false;", "    bool closing=false;")
    one("""            if(!f || !f->token || f->phy_paid || f->due>cycle ||
               (l==2 && f->maintenance && reports==1 && !free_first_upper)) continue;""",
        """            if(!f || !f->token || f->phy_paid || f->due>cycle) continue;""")
    one("""            check(armed==launches+1&&launches<2&&launches==reports,"unexpected actual periodic admission");""",
        """            check(armed==1&&launches<2&&launches==reports&&!d.paused&&!closing,
                  "unexpected actual periodic admission");""")
    one("""            if(launches)check(r.tag!=rounds[0].tag&&second_arm_at>paid_first_at&&cycle>=second_arm_at+period,
                              "successor RUN reused tag, skipped new ownership or bypassed its timer");""",
        """            if(launches)check(r.tag!=rounds[0].tag&&resume_at>pause_at[0]&&cycle==resume_at+period+1,
                              "resumed RUN did not wait the full restored interval");""")
    one("        if(d.paid_run_valid && d.paid_run_ready) {",
        "        if(d.paid_run_valid&&launches==1)\n"
        "            check(resume_at&&cycle>=resume_at+period+1,\"RUN was even offered before the full resumed interval\");\n"
        "        if(d.paid_run_valid && d.paid_run_ready) {")
    one("now.epoch==epoch+reports && now.index==1","now.epoch==epoch && now.index==reports+1")
    one("""                check(d.paid_report_ready&&!d.arm_ready,"public result payment did not retain the old epoch through its edge");
                r.paid=true;held.reset();if(!reports) paid_first_at=cycle;++reports;""",
        """                check(d.paid_report_ready&&!d.arm_ready&&!d.pause_ready,
                      "genuine old report payment edge also exposed next pause/ARM");
                r.paid=true;held.reset();report_paid_at[reports]=cycle;++reports;""")
    one("                if(n==0&&flight[2]&&flight[2]->maintenance&&!flight[2]->phy_paid)++peer_under_patrol;",
        """                if(n==0&&d.paused)++peer_while_paused;""")
    region("            check(d.scope_aperture_mask", "            observe_round();", """            check(d.scope_aperture_mask==(d.active?2u:0u),"upper aperture lease not held consistently");
            if(d.paused) {
                check(d.active&&d.paused_epoch==epoch&&!d.paid_run_valid&&!d.round_valid&&!d.arm_ready,
                      "a scoped pause lost lease ownership or allowed a new RUN/report");
            } else check(d.paused_epoch==0,"idle pause payload carried a stale epoch");
            if(d.media_format_ready&&d.media_format_valid)++formats;
            if(d.arm_valid&&d.arm_ready) {
                check(!armed&&!reports&&d.arm_epoch==epoch&&d.arm_rounds==3&&
                      d.arm_start_addr==windows[0].start&&d.arm_end_addr==windows[0].end,
                      "only the true original three-round command may arm");
                ++armed;
            }
            if(d.pause_valid&&d.pause_ready) {
                check(reports==pause_count+1&&pause_count<2&&launches==reports&&!d.paused&&
                      !d.paid_run_valid&&!d.round_valid&&d.pause_epoch==epoch,
                      "pause took before the paid old result or beside a real RUN");
                if(!pause_count)check(cycle==report_paid_at[0]+period,"first pause missed the last countdown edge");
                pause_at[pause_count++]=cycle;
            }
            if(d.resume_valid&&d.resume_ready) {
                check(pause_count==1&&!resume_count&&reports==1&&d.paused&&d.resume_epoch==epoch,
                      "resume did not consume exact held original epoch");
                resume_at=cycle;++resume_count;
            }
            if(d.disable_valid&&d.disable_ready) {
                check(closing&&pause_count==2&&reports==2&&!disable_count&&d.paused&&d.disable_epoch==epoch,
                      "disable did not retire the paused owned session");
                ++disable_count;
            }
""")
    one("d.arm_valid=0;d.arm_epoch=epoch;d.arm_period_cycles=period;d.arm_rounds=1;",
        "d.arm_valid=0;d.arm_epoch=epoch;d.arm_period_cycles=period;d.arm_rounds=3;")
    one("d.disable_valid=0;d.disable_epoch=0;d.round_ready=0;",
        """d.disable_valid=0;d.disable_epoch=epoch;d.round_ready=0;
        d.pause_valid=d.resume_valid=0;d.pause_epoch=d.resume_epoch=epoch;""")
    region("public:\n    void run() {", "};\n}\n\nint main", """public:
    void run() {
        initialize();
        d.arm_valid=1;await([&]{return armed==1;});d.arm_valid=0;
        await([&]{return held.has_value();});
        for(unsigned i=0;i<period+7;++i) {
            check(!d.pause_ready&&!d.resume_ready&&!d.paused,"held old round enabled an early pause");
            tick();
        }
        d.round_ready=1;await([&]{return reports==1;});d.round_ready=0;
        await([&]{return cycle==report_paid_at[0]+period;});
        d.pause_valid=1;await([&]{return pause_count==1;});d.pause_valid=0;
        check(d.paused&&d.paused_epoch==epoch,"maturing cadence did not hold after exact pause take");
        request(clients[0]);request(clients[1]);request(clients[2]);
        for(unsigned i=0;i<period*2;++i)tick();
        check(d.paused&&peer_while_paused==1&&launches==1&&reports==1&&core_receipts==3,
              "independent normal coherence did not progress while the cadence was paused");
        d.resume_valid=1;await([&]{return resume_count==1;});d.resume_valid=0;
        await([&]{return held.has_value();});
        d.pause_valid=1;
        for(unsigned i=0;i<11;++i) {
            check(d.pause_valid&&d.pause_epoch==epoch&&!d.pause_ready&&!d.paused,
                  "second held report admitted or changed the actually offered pause");
            tick();
        }
        d.round_ready=1;await([&]{return reports==2;});d.round_ready=0;
        await([&]{return pause_count==2;});d.pause_valid=0;
        closing=true;d.disable_valid=1;await([&]{return disable_count==1;});d.disable_valid=0;
        check(!d.active&&!d.paused&&!d.paused_epoch&&!d.scope_aperture_mask&&!d.paid_run_valid&&!d.round_valid,
              "actual disable failed to retire the scoped pause and lease on its edge");
        for(unsigned i=0;i<period*2+1;++i)tick();
        check(!d.paused&&!d.active&&!d.span_busy&&!d.round_valid&&!d.paid_run_valid&&
              launches==2&&reports==2&&pause_count==2&&resume_count==1&&disable_count==1&&
              phy_reads==4&&phy_receipts==4&&native_reads==4&&native_receipts==4&&core_receipts==3&&
              std::none_of(flight.begin(),flight.end(),[](const auto& f){return f.has_value();}),
              "terminal paid park/no-third-round ledger did not reconcile");
        d.final();
        std::cout<<"PASS p2_guarded_rs_single_die_paused checks="<<checks<<" cycles="<<cycle
                 <<" rounds="<<reports<<" native_reads="<<native_reads<<" phy_reads="<<phy_reads
                 <<" core_responses="<<core_receipts<<" peer_while_paused="<<peer_while_paused
                 <<" pauses="<<pause_count<<" resumes="<<resume_count<<" disables="<<disable_count
                 <<" resumed_interval="<<rounds[1].start-resume_at<<'\\n';
    }
""")
    entry = "    const bool denial="
    if s.count(entry)!=1 or not s.endswith("\n}\n"):
        raise ValueError("unexpected witness entry")
    one(s[s.index(entry):s.rfind("\n}")], """    if(argc!=1){std::cerr<<"Unexpected pause witness option\\n";return 2;}
    try {Bench b;b.run();}
    catch(const std::exception& e){std::cerr<<"P157 model failed: "<<e.what()<<'\\n';return 1;}""")
    return s.encode("ascii")


def main():
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    p.add_argument("--source",type=Path,required=True)
    p.add_argument("--out-dir",type=Path,required=True)
    a=p.parse_args()
    data=derive(a.source.read_bytes())
    a.out_dir.mkdir(exist_ok=False)
    target=a.out_dir/(NEW+".cpp")
    target.write_bytes(data)
    print(sha256(data).hexdigest(),target.name)


if __name__=="__main__":
    main()
