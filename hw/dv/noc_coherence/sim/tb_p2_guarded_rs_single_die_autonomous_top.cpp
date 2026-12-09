// SPDX-License-Identifier: Apache-2.0
// Clean coherent reads sharing the mounted banked device with real periodic maintenance.
#include "Vtb_p2_guarded_rs_single_die_autonomous_top.h"
#include "verilated.h"
#include <algorithm>
#include <array>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using Byte = std::uint8_t;
using Addr = std::uint64_t;
using Beat = std::array<Byte,64>;
using Code = std::array<Byte,72>;
#include "p102_rs_codeword_ref.hpp"

constexpr unsigned lanes=4, period=70, epoch=17;
constexpr Addr span_base=0x2440, span_end=0x2500, target=0x2480, peer=0xffffff00;
constexpr unsigned get_s=1, data_s=1, data_e=2, shared=1, exclusive=2;
constexpr unsigned act=0, pre=1, read=2, ref=4, scrub=2;
constexpr bool bit(std::uint64_t x,unsigned i){return (x>>i)&1u;}
constexpr unsigned stripe(Addr a){return unsigned((a>>6)&3u);}
constexpr unsigned local(Addr a){return unsigned(a>>8);}
constexpr unsigned home(Addr a){return unsigned((local(a)^(local(a)>>4)^(local(a)>>9))&1u);}
static_assert(stripe(target)==2 && stripe(peer)==0 && home(target)==0 && home(peer)==1);
constexpr Addr physical(unsigned l,unsigned bank,unsigned row,unsigned col){
    return ((Addr(row)*8+bank)*64+col)*256+64*l;
}

struct Client {
    Addr addr;
    unsigned id,node;
    bool warm;
    bool offered=false,accepted=false,done=false,fill=false,hit=false;
    unsigned native=0,backing=0,read_receipts=0;
};
struct Flight {
    Addr addr;
    unsigned native_tag;
    std::optional<unsigned> token;
    unsigned due=0;
    bool phy_paid=false,maintenance=false;
};
struct Stripe {
    unsigned req=0, rsp=0, native=0;
    unsigned tag=0;
};
struct Round {
    unsigned tag=0, start=0;
    bool paid=false;
    std::array<Stripe,lanes> s{};
};
struct Report {
    unsigned tag, epoch, index, status, target_mask, launch_mask, receipt_mask, attempted, clean, repaired;
    Addr start,end,plan_end;
    std::array<unsigned,lanes> lane_status{}, lane_attempted{}, lane_clean{}, lane_repaired{}, failed_addr{}, next_addr{}, elapsed{};
    unsigned failed_valid=0;
    bool operator==(const Report& o) const {
        return tag==o.tag&&epoch==o.epoch&&index==o.index&&status==o.status&&target_mask==o.target_mask&&
               launch_mask==o.launch_mask&&receipt_mask==o.receipt_mask&&attempted==o.attempted&&
               clean==o.clean&&repaired==o.repaired&&start==o.start&&end==o.end&&plan_end==o.plan_end&&
               lane_status==o.lane_status&&lane_attempted==o.lane_attempted&&lane_clean==o.lane_clean&&
               lane_repaired==o.lane_repaired&&failed_addr==o.failed_addr&&next_addr==o.next_addr&&
               elapsed==o.elapsed&&failed_valid==o.failed_valid;
    }
};

class Bench {
    Vtb_p2_guarded_rs_single_die_autonomous_top d;
    unsigned cycle=0, checks=0, formats=0, armed=0, launches=0, reports=0;
    unsigned phy_reads=0, phy_receipts=0, native_reads=0, native_receipts=0;
    unsigned core_receipts=0, first_report_hold=0, paid_first_at=0, peer_under_patrol=0;
    bool free_first_upper=false;
    std::array<Client,3> clients{{{peer,0x52,0,false},{target,0x52,1,false},{target,0x53,1,true}}};
    std::array<Client*,2> core{};
    std::array<Round,2> rounds{};
    std::array<std::optional<Flight>,lanes> flight{};
    std::array<std::array<std::optional<unsigned>,8>,lanes> rows{};
    std::optional<Report> held;

    void check(bool value,const char* message) {
        ++checks;
        if(!value) throw std::runtime_error("cycle "+std::to_string(cycle)+": "+message);
    }
    Beat image(Addr a) {
        check(a==peer||a==span_base||a==target||a==span_base+128,"unexpected modeled address");
        return pattern(unsigned((a>>6)^(a>>18)^0x91u));
    }
    Report raw_report() const {
        Report r{d.round_span_tag,d.round_epoch,d.round_index,d.round_status,d.round_target_mask,
            d.round_launch_mask,d.round_receipt_mask,d.round_total_attempted,d.round_total_clean,
            d.round_total_repaired,d.round_start_addr,d.round_end_addr,d.round_plan_end_addr};
        r.failed_valid=d.round_lane_failed_valid;
        for(unsigned l=0;l<lanes;++l) {
            r.lane_status[l]=d.round_lane_status[l];r.lane_attempted[l]=d.round_lane_attempted[l];
            r.lane_clean[l]=d.round_lane_clean[l];r.lane_repaired[l]=d.round_lane_repaired[l];
            r.failed_addr[l]=d.round_lane_failed_addr[l];r.next_addr[l]=d.round_lane_next_addr[l];
            r.elapsed[l]=d.round_lane_elapsed_cycles[l];
        }
        return r;
    }
    void drive_phy() {
        d.phy_cmd_ready=15;d.phy_cpl_valid=d.phy_cpl_write=d.phy_cpl_error=0;
        for(unsigned l=0;l<lanes;++l) {
            d.phy_cpl_token[l]=0;pack(d.phy_cpl_rcode[l],Code{});
            const auto& f=flight[l];
            if(!f || !f->token || f->phy_paid || f->due>cycle ||
               (l==2 && f->maintenance && reports==0 && !free_first_upper)) continue;
            d.phy_cpl_valid|=1u<<l;d.phy_cpl_token[l]=*f->token;
            pack(d.phy_cpl_rcode[l],encode(image(f->addr)));
        }
    }
    void observe_round() {
        check(d.round_valid==d.paid_report_valid,"public result is not the original span report");
        if(d.paid_run_valid && d.paid_run_ready) {
            check(armed==1&&launches<2&&launches==reports,"unexpected actual periodic admission");
            auto& r=rounds[launches];
            r.tag=d.paid_run_id;r.start=cycle;
            if(launches)check(r.tag!=rounds[0].tag&&cycle>=paid_first_at+period,
                              "new round reused tag or began before post-report interval");
            ++launches;
        }
        if(d.round_valid) {
            check(launches==reports+1 && reports<2,"round report without matching old admission");
            const auto now=raw_report();auto& r=rounds[reports];
            check(now.tag==r.tag && now.epoch==epoch && now.index==reports+1 && now.status==0 &&
                  now.target_mask==14 && now.launch_mask==14 && now.receipt_mask==14 &&
                  now.attempted==3 && now.clean==3 && now.repaired==0 &&
                  now.start==span_base && now.end==span_end && now.plan_end==span_end &&
                  now.failed_valid==0,"unexpected original round payload");
            for(unsigned l=0;l<lanes;++l) {
                const unsigned selected=l!=0;
                check(r.s[l].req==selected && r.s[l].rsp==selected && r.s[l].native==selected &&
                      now.lane_attempted[l]==selected && now.lane_clean[l]==selected && now.lane_repaired[l]==0,
                      "lane tried, paid, or reported a different amount of clean work");
            }
            if(held)check(now==*held,"held original round payload changed");
            if(d.round_ready) {
                check(d.paid_report_ready,"public result did not pay original stock receipt");
                r.paid=true;held.reset();if(!reports) paid_first_at=cycle;++reports;
            } else {
                check(!d.paid_report_ready,"upstream hold did not protect stock receipt");
                held=now;if(!reports)++first_report_hold;
            }
        } else {
            check(!held,"original report dropped while held");
        }
    }
    void observe_phy() {
        for(unsigned l=0;l<lanes;++l) {
            if(bit(d.phy_cmd_valid & d.phy_cmd_ready,l)) {
                const unsigned op=d.phy_cmd_op[l],bank=d.phy_cmd_bank[l],row=d.phy_cmd_row[l],col=d.phy_cmd_col[l];
                auto& open=rows[l][bank];auto& f=flight[l];
                check(unpack<72>(d.phy_cmd_wcode[l])==Code{},"unexpected modeled write payload");
                if(op==read) {
                    check(f&&!f->token&&open&&*open==row&&physical(l,bank,row,col)==f->addr,
                          "modeled READ lacked matching actual native debt and bank");
                    f->token=d.phy_cmd_token[l];f->due=cycle+4;++phy_reads;
                } else {
                    check(d.phy_cmd_token[l]==0,"row management claimed a data token");
                    if(op==act){check(!open,"ACT on open bank");open=row;}
                    else if(op==pre){check(open.has_value(),"PRE on closed bank");open.reset();}
                    else check(op==ref&&!open,"unexpected PHY write or open-bank REF");
                }
            }
            if(bit(d.phy_cpl_valid & d.phy_cpl_ready,l)) {
                auto& f=flight[l];
                check(f&&f->token&&!f->phy_paid&&d.phy_cpl_token[l]==*f->token,
                      "unowned physical response");
                f->phy_paid=true;++phy_receipts;
            }
        }
    }
    void observe_native() {
        for(unsigned l=0;l<lanes;++l) {
            auto& f=flight[l];
            if(bit(d.native_rsp_valid & d.native_rsp_ready,l)) {
                check(f&&f->phy_paid&&d.native_rsp_tag[l]==f->native_tag&&!bit(d.native_rsp_write,l)&&
                      !bit(d.native_rsp_error|d.native_rsp_corrected,l)&&unpack<64>(d.native_rsp_data[l])==image(f->addr),
                      "native receipt was not the original clean READ data");
                if(f->maintenance)++rounds[reports].s[l].native;
                f.reset();++native_receipts;
            }
            if(bit(d.native_req_valid & d.native_req_ready,l)) {
                check(!f&&!bit(d.native_req_write,l),"unexpected overlapping or written native request");
                const Addr a=Addr(d.native_req_beat[l])*256+64*l;
                const bool patrol=l!=0 && launches==reports+1 && a==span_base+64*(l-1) &&
                    rounds[reports].s[l].req==1 && rounds[reports].s[l].native==0;
                if(!patrol) {
                    const unsigned node=a==peer?0:1;
                    check(core[node] && core[node]->accepted && !core[node]->warm && core[node]->addr==a,
                          "native READ not associated with a real outstanding clean core");
                    auto& c=*core[node];check(c.native++==0,"repeated coherent backing READ");
                }
                f=Flight{a,d.native_req_tag[l],std::nullopt,0,false,patrol};++native_reads;
            }
        }
    }
    void observe_maintenance() {
        for(unsigned l=0;l<lanes;++l) {
            if(d.maintenance_req_valid[l]&&d.maintenance_req_ready[l]) {
                check(l!=0&&launches==reports+1&&reports<2,"unowned maintenance command");
                auto& s=rounds[reports].s[l];const Addr a=span_base+64*(l-1);
                check(s.req++==0 && d.maintenance_req_op[l]==scrub && d.maintenance_req_beat[l]==local(a),
                      "unexpected stripe/local beat in real maintenance path");
                s.tag=d.maintenance_req_tag[l];
            }
            if(d.maintenance_rsp_valid[l]&&d.maintenance_rsp_ready[l]) {
                check(l!=0&&launches==reports+1&&reports<2,"unowned maintenance receipt");
                auto& s=rounds[reports].s[l];
                check(s.req==1&&s.native==1&&s.rsp++==0&&d.maintenance_rsp_tag[l]==s.tag&&
                      d.maintenance_rsp_op[l]==scrub&&!d.maintenance_rsp_error[l],
                      "maintenance receipt differs from the independently observed clean guard work");
            }
        }
    }
    void observe_core() {
        check(!d.write_receipt_valid&&!d.core_snp_valid&&!d.wb_enq_fire,"all-read witness originated a write or snoop");
        for(unsigned h=0;h<2;++h) {
            const unsigned n=1-h;
            if(bit(d.core_req_valid & d.core_req_ready,n)) {
                check(core[n]&&core[n]->offered&&!core[n]->accepted,"orphan core request");
                core[n]->accepted=true;
            }
            if(bit(d.backing_req_valid & d.backing_req_ready,h)) {
                check(core[n] && core[n]->accepted && !core[n]->warm && core[n]->backing++==0 &&
                      d.backing_req_addr[h]==core[n]->addr && d.backing_req_id[h]==core[n]->id &&
                      d.backing_req_partition[h]==(h?6u:1u)&&!bit(d.backing_req_write|d.backing_req_poison,h),
                      "unexpected coherent backing request");
            }
            if(bit(d.owner_read_valid & d.owner_read_ready,h)) {
                check(core[n] && core[n]->native==1 && core[n]->read_receipts++==0 &&
                      d.owner_read_addr[h]==core[n]->addr&&d.owner_read_id[h]==core[n]->id&&
                      !bit(d.owner_read_error|d.owner_read_poison,h)&&
                      unpack<64>(d.owner_read_data[h])==image(core[n]->addr),"unexpected typed read receipt");
            }
            if(bit(d.slc_cmd_valid & d.slc_cmd_ready & d.slc_cmd_fill,h)) {
                check(core[n]&&!core[n]->warm&&!core[n]->fill&&core[n]->read_receipts==1&&
                      d.slc_cmd_addr[h]==core[n]->addr&&d.slc_cmd_id[h]==core[n]->id&&
                      unpack<64>(d.slc_cmd_data[h])==image(core[n]->addr),"refill did not install original demand data");
                core[n]->fill=true;
            }
            if(bit(d.slc_rsp_valid & d.slc_rsp_ready & d.slc_rsp_hit,h)&&core[n]&&core[n]->warm)
                core[n]->hit=true;
            // The public NIU normalizes source to zero; the home is
            // observed at the original slice response before that boundary.
            if(bit(d.slice_rsp_valid & d.slice_rsp_ready,h)) {
                check(core[n] && core[n]->accepted && !core[n]->done &&
                      d.slice_rsp_id[h]==core[n]->id && d.slice_rsp_addr[h]==core[n]->addr &&
                      d.slice_rsp_dst[h]==n && !bit(d.slice_rsp_poison,h),
                      "coherent response did not originate from the expected home slice");
            }
            if(bit(d.core_rsp_valid & d.core_rsp_ready,n)) {
                check(core[n]&&core[n]->accepted&&!core[n]->done,"orphan public coherent response");
                auto& c=*core[n];
                check(d.core_rsp_addr[n]==c.addr&&d.core_rsp_id[n]==c.id&&d.core_rsp_src[n]==0&&
                      d.core_rsp_dst[n]==n&&d.core_rsp_sector[n]==1&&
                      d.core_rsp_op[n]==(c.warm?data_s:data_e)&&d.core_rsp_state[n]==(c.warm?shared:exclusive)&&
                      !bit(d.core_rsp_poison|d.core_rsp_ecc_ce|d.core_rsp_ecc_ue|d.core_rsp_dirty,n)&&
                      unpack<64>(d.core_rsp_data[n])==image(c.addr),"original core received wrong data, state, or ID");
                check(c.warm ? (c.hit&&!c.native&&!c.backing&&!c.read_receipts&&!c.fill)
                             : (c.native==1&&c.backing==1&&c.read_receipts==1&&c.fill),
                      "warm hit and cold refill not independently accounted");
                if(n==0&&flight[2]&&flight[2]->maintenance&&!flight[2]->phy_paid)++peer_under_patrol;
                c.done=true;++core_receipts;
            }
        }
    }
    void tick() {
        check(cycle<4500,"bounded test timed out");
        d.clk=0;drive_phy();d.eval();
        if(!d.reset) {
            check(!d.guard_protocol_fault&&!d.span_protocol_fault&&!d.patrol_owner_protocol_fault&&!d.parked&&
                  !d.media_format_fault&&!d.owner_protocol_fault&&!d.backing_slice_protocol_fault&&
                  !d.lane_guard_protocol_fault&&!d.router_protocol_fault&&!d.patrol_protocol_fault&&
                  !d.phy_protocol_fault&&!d.refresh_overdue&&!d.noc_deadlock_alert&&!d.noc_ecc_ue_alert,
                  "valid clean modeled traffic raised an unexpected fault");
            if(d.media_format_ready&&d.media_format_valid)++formats;
            if(d.arm_valid&&d.arm_ready)++armed;
            observe_round();
            observe_core();
            observe_phy();
            observe_maintenance();
            observe_native();
        }
        d.clk=1;d.eval();++cycle;
        d.clk=0;d.eval();
    }
    template<class Pred> void await(Pred condition) {while(!condition())tick();}
    void request(Client& c) {
        check(core[c.node]==nullptr || core[c.node]->done,"changing an accepted second core offer");
        core[c.node]=&c;c.offered=true;
        d.core_req_id[c.node]=c.id;d.core_req_op[c.node]=get_s;d.core_req_addr[c.node]=c.addr;
        d.core_req_partition[c.node]=home(c.addr)?6:1;d.core_req_sector[c.node]=1;d.core_req_qos[c.node]=1;
        d.core_req_valid|=1u<<c.node;
        await([&]{return c.accepted;});
        d.core_req_valid&=~(1u<<c.node);
        await([&]{return c.done;});
    }
public:
    void run() {
        d.clk=0;d.reset=1;d.media_format_valid=0;d.media_format=0;
        d.arm_valid=0;d.arm_epoch=epoch;d.arm_period_cycles=period;d.arm_rounds=2;
        d.disable_valid=0;d.disable_epoch=0;d.round_ready=0;
        d.core_req_valid=0;d.core_rsp_ready=3;d.core_snp_ready=3;
        d.core_snp_rsp_valid=0;d.core_snp_rsp_dirty=0;d.write_receipt_ready=0;
        d.qos_cfg=(Addr(1)<<21)|(Addr(2)<<25)|(Addr(4)<<29)|(Addr(8)<<33)|(Addr(16)<<13)|(Addr(128)<<1)|1;
        for(unsigned n=0;n<2;++n) {
            d.core_req_id[n]=0;d.core_req_op[n]=0;d.core_req_addr[n]=0;
            d.core_req_sector[n]=0;d.core_req_partition[n]=0;d.core_req_qos[n]=0;
            pack(d.core_req_data[n],Beat{});
            d.core_snp_rsp_id[n]=0;d.core_snp_rsp_dst[n]=0;d.core_snp_rsp_op[n]=0;
            d.core_snp_rsp_state[n]=0;d.core_snp_rsp_addr[n]=0;d.core_snp_rsp_sector[n]=0;
            pack(d.core_snp_rsp_data[n],Beat{});
        }
        for(unsigned n=0;n<6;++n)tick();
        d.reset=0;tick();d.media_format=1;d.media_format_valid=1;
        await([&]{return formats==1;});d.media_format_valid=0;
        await([&]{return d.media_open&&d.configuration_ok&&d.backing_windows_ok;});
        d.arm_valid=1;await([&]{return armed==1;});d.arm_valid=0;
        await([&]{return flight[2]&&flight[2]->maintenance&&flight[2]->token;});
        request(clients[0]);
        check(peer_under_patrol==1,"healthy peer did not retire while original patrol READ was still owed");
        free_first_upper=true;
        await([&]{return held.has_value();});
        request(clients[1]);request(clients[2]);
        check(reports==0&&first_report_hold>12&&launches==1,"foreground was not independent of real held maintenance report");
        d.round_ready=1;
        await([&]{return reports==2;});
        for(unsigned n=0;n<period+12;++n)tick();
        check(!d.active&&!d.span_busy&&!d.round_valid&&!d.paid_run_valid&&launches==2&&
              phy_reads==8&&phy_receipts==8&&native_reads==8&&native_receipts==8&&core_receipts==3&&
              std::none_of(flight.begin(),flight.end(),[](const auto& f){return f.has_value();}),
              "terminal dispatch totals did not close exactly");
        d.final();
        std::cout << "PASS p2_guarded_rs_single_die_autonomous_mounted checks="<<checks<<" cycles="<<cycle
                  <<" rounds="<<reports<<" native_reads="<<native_reads<<" phy_reads="<<phy_reads
                  <<" core_responses="<<core_receipts<<" peer_while_patrol="<<peer_under_patrol
                  <<" report_hold="<<first_report_hold<<" second_interval="<<rounds[1].start-paid_first_at<<'\n';
    }
};
}

int main(int argc,char** argv) {
    Verilated::commandArgs(argc,argv);
    if(argc!=1){std::cerr<<"Unexpected option to mounted clean-workload fixture\n";return 2;}
    try {Bench b;b.run();}
    catch(const std::exception& e){std::cerr<<"P152 model failed: "<<e.what()<<'\n';return 1;}
}
