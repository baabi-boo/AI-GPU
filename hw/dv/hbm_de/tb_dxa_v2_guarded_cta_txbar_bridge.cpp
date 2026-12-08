// SPDX-License-Identifier: Apache-2.0
// Independent board model for the P59 opt-in direct WCTL/guarded-service fixture.
// All progress predicates below refer to physical ready/valids or stock state
// writes. There is no synthetic CTA terminal, aggregate or TXBAR-ready driver.
#include "Vtb_dxa_v2_guarded_cta_txbar_bridge_top.h"
#include <verilated.h>
#include <array>
#include <cstdint>
#include <deque>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using Byte = std::uint8_t;
using Word = std::uint32_t;
using WideRow = std::array<Byte,32>;
using Beat = std::array<Byte,64>;
using Code = std::array<Byte,72>;
constexpr unsigned hold=8, warp=2, warp_mask=1u<<warp;
constexpr unsigned owned_handle=(3u<<8)|1u, other_handle=(3u<<8)|2u;
constexpr unsigned never=~0u;
constexpr std::array<Word,4> epochs{{0x00010001,0x00020001,0x00030001,0x00040001}};
constexpr std::array<Word,4> starts{{0x23c,0x27c,0x2bc,0x2fc}};

template<std::size_t N, class Wide>
std::array<Byte,N> bytes(const Wide& x) {
    std::array<Byte,N> b{};
    for (unsigned i=0;i<N;++i) b[i]=Byte(x[i/4]>>(8*(i%4)));
    return b;
}
template<std::size_t N, class Wide>
void pack(Wide& out, const std::array<Byte,N>& in) {
    static_assert(N%4==0);
    for (unsigned w=0;w<N/4;++w) {
        Word data=0;
        for(unsigned k=0;k<4;++k) data|=Word(in[4*w+k])<<(8*k);
        out[w]=data;
    }
}
Byte payload_byte(unsigned a) { return Byte((113*a)^(a>>3)^(a>>8)^0x5a); }
Word payload_word(unsigned a) {
    Word v=0;
    for(unsigned i=0;i<4;++i) v|=Word(payload_byte(a+i))<<(8*i);
    return v;
}
// Separate mathematical SECDED encoder for each HBM lane's eight 64-bit words.
Code encode(const Beat& b) {
    Code out{};
    for(unsigned word=0;word<8;++word) {
        std::array<unsigned,73> bit{};
        unsigned data_bit=0;
        for(unsigned p=1;p<=71;++p) if (p&(p-1)) {
            bit[p]=(b[8*word+data_bit/8]>>(data_bit%8))&1u;
            ++data_bit;
        }
        for(unsigned parity=1;parity<=64;parity*=2)
            for(unsigned p=1;p<=71;++p) if ((p&parity)&&p!=parity) bit[parity]^=bit[p];
        for(unsigned p=1;p<=71;++p) bit[72]^=bit[p];
        for(unsigned k=0;k<72;++k) out[9*word+k/8]|=Byte(bit[k+1]<<(k%8));
    }
    return out;
}
// Canonical LE128 byte positions, independently specified rather than read from DUT.
Beat desc_half(unsigned source,unsigned half) {
    std::array<Byte,128> v{};
    v[0]=0x44; v[1]=0x58; v[2]=0x41; v[3]=0x32; v[4]=1; v[5]=1; v[6]=2;
    for(unsigned k=0;k<4;++k) v[8+k]=Byte(source>>(8*k));
    v[16]=2; v[26]=2; v[56]=4; v[94]=8;
    Beat b{};
    for(unsigned i=0;i<64;++i) b[i]=v[64*half+i];
    return b;
}
struct Flight {
    unsigned port, beat, token=0, lane=0, due=never;
    bool write, error, sent=false, returned=false;
    Code code{};
};
struct Job {
    unsigned index=0, phase=0, expect=0, arrive=0, wait=0, tx=0, unlock=0, warp_wakes=0;
    unsigned pub=0, child=0, cta=0, agg=0, terminal=0, result=0;
    unsigned guard=0, reads=0, returns=0, banks=0, commits=0, phy=0, guard_returns=0;
    unsigned held_transport=0, held_result=0, held_wait=0, held_tx=0, held_drain=0, held_quarantine=0;
    bool suspended_read=false;
    bool failure() const {return index==2;}
    unsigned count() const {return failure()?4u:8u;}
    unsigned status() const {return failure()?3u:0u;}
    Word epoch() const {return epochs.at(index);}
    Word source() const {return starts.at(index);}
};
class Bench {
    Vtb_dxa_v2_guarded_cta_txbar_bridge_top d;
    unsigned cycles=0, checks=0, total_phy=0, phy_fail=0, stock_expect=0, stock_arrive=0,
             stock_wait=0, stock_done=0, blocked_tx=0, notifications=0, terminal_count=0,
             guard_ops=0, source_requests=0, physical_writes=0, readbacks=0, releases=0, rejected_probes=0,
             returned_wctl=0, matched_wake=0, typed_failures=0, held_media=0, held_prearrive=0,
             held_typed=0, held_waiter=0, held_owner=0, held_quarantined=0;
    bool diagnosed=false;
    std::optional<Job> job;
    std::optional<Flight> flight;
    std::array<Code,16> backing{};
    WideRow expected_row{};
    std::deque<bool> wctl_results;
    void need(bool v,const char* what) {
        ++checks;
        if (!v) throw std::runtime_error("cycle="+std::to_string(cycles)+" job="+
            (job?std::to_string(job->index):"-")+" "+what);
    }
    template<class F> void until(F done,const char* why) {
        for(unsigned n=0;n<3500&&!done();++n) tick();
        need(done(),why);
    }
    void step(unsigned n) {while(n--) tick();}
    void drive_phy() {
        d.phy_cmd_ready=3;
        d.phy_cpl_valid=0; d.phy_cpl_error=0;
        for(unsigned lane=0;lane<2;++lane) {
            d.phy_cpl_token[lane]=0;
            Code value{};
            if(flight && flight->sent && !flight->returned && flight->lane==lane && cycles>=flight->due) {
                d.phy_cpl_valid|=1u<<lane; d.phy_cpl_token[lane]=flight->token;
                d.phy_cpl_error|=unsigned(flight->error)<<lane;
                if(!flight->write) value=backing.at(flight->beat);
            }
            pack(d.phy_cpl_rcode[lane],value);
        }
    }
    void settle() {d.clk=0; drive_phy(); d.eval();}
    void media(Job& j) {
        for(unsigned port=0;port<3;++port) if(d.guard_fire&(1u<<port)) {
            need(!flight && j.guard<6,"multiple or spurious guarded requests");
            const unsigned index=j.guard++, p=index<2?0:index<4?1:2;
            const unsigned a=index<4?6+index%2:(j.source()/64+index-4);
            const bool wr=p==0, error=j.failure()&&index==5;
            need(port==p&&d.guard_op[p]==unsigned(wr)&&d.guard_beat[p]==a,
                 "guard client/address/direction differs from actual two writes, two rereads, two payload beats");
            flight=Flight{p,a,0,0,never,wr,error};
            ++guard_ops;
        }
        for(unsigned lane=0;lane<2;++lane) {
            const unsigned op=d.phy_cmd_op[lane];
            if (!(d.phy_cmd_valid&(1u<<lane))||!(d.phy_cmd_ready&(1u<<lane))||(op!=2&&op!=3)) continue;
            need(flight && !flight->sent && !flight->returned,"orphan physical read/write");
            auto& f=*flight;
            const unsigned a=((unsigned(d.phy_cmd_row[lane])*8+d.phy_cmd_bank[lane])*64
                             +d.phy_cmd_col[lane])*2+lane;
            need(a==f.beat && (op==3)==f.write,"wrong physical command address/direction for guarded debt");
            f.sent=true; f.token=d.phy_cmd_token[lane]; f.lane=lane;
            if(f.write) {
                f.code=bytes<72>(d.phy_cmd_wcode[lane]);
                need(f.code==encode(desc_half(j.source(),a-6)),"physical WRITE not the real canonical encoded descriptor");
            } else if(f.port==1) {
                need(backing[a]==encode(desc_half(j.source(),a-6)),"metadata READ reached stale or uncaptured bytes");
            }
            // Hold an actual accepted final READ in the model until the
            // test observes its consequences. Never produce a stray token.
            f.due=(j.guard==6)?never:cycles+3;
            if(f.due==never) j.suspended_read=true;
            ++j.phy; ++total_phy;
        }
        if(flight && flight->sent && !flight->returned && flight->due==never) {
            need(!d.cta_fire&&!d.agg_fire&&!d.terminal_fire&&!d.result_valid&&!d.tx_valid
                 &&j.banks==1&&j.commits==1,"unpaid real last READ lost prefix or produced early terminal");
            ++j.held_transport;
        }
        for(unsigned lane=0;lane<2;++lane) if((d.phy_cpl_valid&d.phy_cpl_ready)&(1u<<lane)) {
            need(flight && flight->sent && !flight->returned && flight->lane==lane
                 && flight->token==d.phy_cpl_token[lane],"physical response is not paired to actual accepted token");
            auto& f=*flight;
            if(f.write) backing[f.beat]=f.code;
            if(f.error) ++phy_fail;
            f.returned=true;
        }
        for(unsigned p=0;p<3;++p) if(d.guard_rsp_fire&(1u<<p)) {
            need(flight && flight->returned && flight->port==p &&
                 bool(d.guard_error&(1u<<p))==flight->error,"guard retire before proper scheduled media or wrong error");
            flight.reset(); ++j.guard_returns;
        }
    }
    void transfer(Job& j) {
        if(d.publish_fire) {
            need(d.publish_allow&&d.expect_applied&&j.expect==1&&!j.pub
                 &&d.publish_tag==j.epoch(),"publication passed before genuine expected barrier event");
            ++j.pub;
        }
        if(d.grant_valid)
            need(d.grant_epoch==j.epoch()&&d.grant_lmem_shape&&d.grant_desc==0x180
                 &&d.grant_base==(j.source()&~63u)&&d.grant_end==(j.source()&~63u)+128,
                 "P41 retained grant not identical to this independently bound single-CTA job");
        if(d.child_fire) {
            need(j.pub==1&&!j.child&&j.guard_returns==4&&d.grant_valid,
                 "actual P9 command must follow two successful real publisher writes and rereads");
            ++j.child;
        }
        if(d.src_fire) {
            need(j.child==1&&d.grant_child&&j.reads<2&&j.returns==j.reads
                 &&d.src_addr==j.source()+4*j.reads,"P9 requested wrong/overlapping source element");
            ++j.reads; ++source_requests;
        }
        if(d.src_rsp_fire) {
            need(j.reads==j.returns+1&&j.returns<2,"no owning source debt");
            const bool failed=j.failure()&&j.returns==1;
            need(bool(d.src_error)==failed&&d.src_value==(failed?0:payload_word(j.source()+4*j.returns)),
                 "actual guarded bytes/errors disagree with independent physical model");
            ++j.returns;
        }
        if(d.bank_fire) {
            const unsigned k=j.banks, offs=4*k;
            need(k<j.count()/4 && j.returns==k+1 && d.bank_row==0 && d.bank_mask==1
                 && d.bank_strobe==(0xfu<<offs),"stock DMA bank write exceeds physically returned committed prefix");
            auto actual=bytes<32>(d.bank_data);
            for(unsigned m=0;m<4;++m) {
                const auto value=payload_byte(j.source()+offs+m);
                need(actual[offs+m]==value,"stock SRAM write data differs from accepted payload");
                expected_row[offs+m]=value;
            }
            ++j.banks; ++physical_writes;
        } else need(!d.bank_mask,"bank wrote outside a genuine DMA fire");
        if(d.commit_fire) {
            need(!d.commit_error&&j.banks==j.commits+1,"P9 row commit did not follow selected stock DMA bank");
            ++j.commits;
        }
        if(d.cta_fire) {
            need(!j.cta && j.commits==j.count()/4 && j.returns==2 && j.guard_returns==6
                && d.cta_tag==j.epoch() && d.cta_outcome==(j.failure()?2:0) && d.cta_bytes==j.count(),
                "P9 event incorrect, premature, or came from a different epoch");
            ++j.cta; ++notifications;
        }
        if(d.agg_fire) {need(j.cta==1&&!j.agg,"P41 aggregate overtook per-CTA notification"); ++j.agg;}
        if(d.terminal_fire) {
            need(j.agg==1&&!j.terminal&&d.terminal_tag==j.epoch()&&d.terminal_publish_status==0
                &&d.terminal_publish_committed_bytes==128&&d.terminal_fetch_valid&&!d.terminal_fetch_status
                &&d.terminal_fetch_meta_beats==2&&d.terminal_child_valid
                &&d.terminal_agg_cta_mask&&d.terminal_agg_notified_mask
                &&d.terminal_agg_outcome==(j.failure()?2:0)&&d.terminal_agg_status==j.status()
                &&d.terminal_agg_bytes==j.count(),"joined P41 terminal wrong, incomplete, or synthetic");
            ++j.terminal; ++terminal_count;
        }
    }
    void stock(Job& j) {
        if(d.shared_valid&&d.shared_ready) {
            need(d.op_valid && d.op_ready && d.lsu_fence_clear && bool(d.shared_need_rsp)==bool(d.op_arrive),
                 "architectural request not accepted by real WCTL instruction/fence/response kind");
            if(d.shared_slot==d.owned_slot) {
                need(d.lease_active && d.op_wid==warp && d.op_rs1==owned_handle,
                     "nonowner issued on reserved physical slot");
                if(d.op_arrive)
                    need(d.shared_size_m1==0&&d.shared_phase&&d.shared_rsp_valid&&d.shared_rsp_phase==j.phase,
                         "stock EXPECT/ARRIVE phase response did not name old generation");
                else
                    need(!d.shared_event&&!d.shared_arrive&&!d.shared_need_rsp&&!d.shared_rsp_valid
                         &&d.shared_phase==j.phase&&j.result==1&&!j.failure(),
                         "stock WAIT entered without accepted success or chose wrong phase");
                if(d.shared_event) need(d.op_rs2==0x80000001u&&!d.shared_arrive,"not exactly EXPECT(1)");
                if(d.shared_arrive) need(d.op_rs2==1&&!d.shared_event,"not exactly normal ARRIVE(1)");
            } else {
                need(d.shared_slot==d.neighbor_slot&&d.op_rs1==other_handle&&!d.shared_need_rsp,
                     "other-group BAR did not remain disjoint");
            }
        }
        if(d.bar_write&&d.bar_write_slot==d.owned_slot) {
            need(d.lease_active&&d.bar_old_phase==(j.tx?1-j.phase:j.phase),
                 "stock slot phase was not the expected generation before its real write");
            if(d.bar_event&&d.bar_direction) {
                need(!j.expect&&!j.arrive&&!j.tx&&d.bar_old_events==0&&d.bar_new_events==1
                     &&d.bar_new_phase==d.bar_old_phase&&!d.bar_new_mask,
                     "genuine EXPECT must add precisely one event without warp arrival, wake or flip");
                ++j.expect; ++stock_expect;
            } else if(d.bar_arrive) {
                need(j.expect==1&&!j.arrive&&!j.tx&&d.bar_old_events==1&&d.bar_new_events==1
                     &&d.bar_new_phase==d.bar_old_phase&&!d.bar_new_mask,
                     "genuine ARRIVE(1) lost the one event or woke an early waiter");
                ++j.arrive; ++stock_arrive;
            } else if(d.bar_event) {
                need(j.expect==1&&j.arrive==1&&j.terminal==1&&j.result==1&&!j.tx&&!j.failure()
                     &&d.bar_old_events==1&&d.bar_new_events==0&&d.bar_new_phase!=d.bar_old_phase
                     &&d.bar_old_mask==(j.wait?warp_mask:0)&&!d.bar_new_mask,
                     "stock TXBAR did not perform exactly one protected event decrement/phase write");
                ++j.tx; ++stock_done;
            } else {
                need(!j.wait&&!j.failure()&&j.result==1&&bool(d.bar_new_phase)==bool(d.bar_old_phase)
                     &&d.bar_new_events==d.bar_old_events,
                     "failed/duplicate WAIT unexpectedly wrote reserved state");
                need(j.tx?(d.bar_old_events==0&&!d.bar_old_mask&&!d.bar_new_mask)
                         :(d.bar_old_events==1&&!d.bar_old_mask&&d.bar_new_mask==warp_mask),
                     "actual stock WAIT did not either install waiter or immediately release late old-phase warp");
                ++j.wait; ++stock_wait;
            }
        }
        if(d.bar_unlock) {
            need(!j.failure()&&j.tx==1&&(d.bar_unlock_mask==0||d.bar_unlock_mask==warp_mask),
                 "unrelated/spurious stock wake before successful arrival/event");
            ++j.unlock;
            if(d.bar_unlock_mask==warp_mask) {++j.warp_wakes; ++matched_wake;}
        }
        if(d.result_valid) {
            need(j.terminal==1&&d.result_transport_valid&&d.result_epoch==j.epoch()
                 &&d.result_status==j.status()&&d.result_bytes==j.count()
                 &&(j.failure()||j.arrive==1),"typed result is not current retained real transport or wrong prefix");
            if(d.result_ready) {
                need(!j.result,"duplicate accepted typed result");
                ++j.result;
                if(j.failure()) ++typed_failures;
            } else ++j.held_result;
        }
        if(d.tx_valid) {
            need(!j.failure()&&j.result==1&&j.arrive==1&&j.terminal==1&&!j.tx
                 &&d.tx_slot==d.owned_slot&&d.tx_done,"offered stock notification lacks causal paid transport");
            if(!d.tx_ready) {
                need(d.shared_valid&&d.shared_ready&&d.shared_slot==d.neighbor_slot,
                     "held TXBAR was not blocked by a real different-group architectural BAR");
                ++j.held_tx; ++blocked_tx;
            }
        }
    }
    void tick() {
        need(cycles<12000,"fixture exceeded bounded simulated cycles");
        settle();
        if(!d.reset) {
            need(!d.service_fault&&!d.phy_fault&&!d.unexpected_wctl,"service, PHY, global or unrelated WCTL diagnostic");
            need(bool(d.protocol_fault)==diagnosed,"unexpected/missing sticky bad-binding diagnosis");
            if(d.op_valid&&d.op_ready)
                wctl_results.push_back(d.op_arrive&&d.shared_rsp_valid&&d.shared_rsp_phase);
            if(d.op_result_valid) {
                need(!wctl_results.empty()&&bool(d.op_result_phase)==wctl_results.front(),
                     "actual stock WCTL instruction return phase/order differs from shared acceptance");
                wctl_results.pop_front(); ++returned_wctl;
            }
            if(job) {media(*job); transfer(*job); stock(*job);}
            else need(!d.publish_fire&&!d.cta_fire&&!d.terminal_fire&&!d.result_valid&&!d.tx_valid
                      &&!d.bar_write&&!d.bar_unlock&&!d.bank_fire,"activity escaped a bound fixture owner");
        }
        d.clk=1; d.eval(); ++cycles; settle();
    }
    void issue(bool arrive,unsigned handle,Word rs2) {
        d.op_valid=1; d.op_arrive=arrive; d.op_rs1=handle; d.op_rs2=rs2; d.op_wid=warp;
        settle();
        until([&]{return d.op_ready;}, "stock WCTL request did not reach real acceptance");
        need(d.shared_valid&&d.shared_ready,"stock WCTL execute did not coincide with direct accepted shared request");
        tick(); d.op_valid=0; settle();
    }
    void lsu(bool write) {
        d.lsu_valid=1; d.lsu_write=write; d.lsu_tag=write?0x57:0x5a; d.lsu_row=0;
        pack(d.lsu_wdata,expected_row); d.lsu_rsp_ready=0;
        settle();
        until([&]{return d.lsu_ready;},"independent stock LSU request not accepted");
        tick(); d.lsu_valid=0; settle();
        if(!write) {
            until([&]{return d.lsu_rsp_valid;},"actual independent stock LSU read never returned");
            for(unsigned i=0;i<3;++i) {
                need(d.lsu_rsp_valid&&d.lsu_rsp_tag==0x5a&&d.lsu_rsp_mask==15&&bytes<32>(d.lsu_rsp_data)==expected_row,
                     "whole-row stock LSU readback exposed wrong committed prefix or changed neighbor bytes");
                tick();
            }
            d.lsu_rsp_ready=1; tick(); d.lsu_rsp_ready=0; ++readbacks;
        }
    }
    void reset() {
        need(!flight&&wctl_results.empty(),"coordinated reset cannot erase unreturned transport or WCTL work");
        d.reset=1; d.bind_valid=0; d.op_valid=0; d.submit_valid=0; d.result_ready=0;
        d.txbar_allow=0; d.owner_drained=0; d.lsu_valid=0; d.lsu_rsp_ready=0; d.lsu_fence_clear=1;
        step(5);
        job.reset(); diagnosed=false; d.reset=0; tick();
        need(!d.lease_active&&!d.quarantined&&!d.tx_valid&&!d.bar_unlock,"coordinated reset retained stale owner or completion");
        for(unsigned i=0;i<32;++i) expected_row[i]=Byte(0x93+31*i);
        lsu(true); step(3); lsu(false);
    }
    void probe(Word epoch,unsigned phase,unsigned slot,bool submit) {
        d.bind_epoch=epoch; d.bind_phase=phase; d.bind_bar_addr=slot; d.bind_wid=warp; d.bind_expected_bytes=8;
        d.bind_valid=submit; settle();
        need(!d.bind_ready&&!d.lease_active&&!d.quarantined&&!d.tx_valid,"invalid/full-slot/old-epoch bind unexpectedly accepted");
        if(submit) {tick(); diagnosed=true; d.bind_valid=0; settle(); need(d.protocol_fault,"real invalid offer not diagnosed");}
        ++rejected_probes;
    }
    void run(unsigned id) {
        const unsigned phase=id==1?1:0;
        const bool fail=id==2, late_wait=id==1;
        job.emplace(); auto& j=*job; j.index=id; j.phase=phase;
        d.bind_epoch=j.epoch(); d.bind_phase=phase; d.bind_bar_addr=d.owned_slot; d.bind_wid=warp; d.bind_expected_bytes=8;
        d.source_base=j.source(); d.payload_base=j.source()&~63u; d.payload_end=d.payload_base+128;
        d.bind_valid=1; d.submit_valid=1; d.owner_drained=0; d.txbar_allow=0; d.result_ready=0;
        d.op_sync=0; d.op_wid=warp; settle();
        need(d.bind_ready&&!d.publish_allow,"fresh matched full slot/epoch not admitted exclusively");
        tick(); d.bind_valid=0; settle();
        need(d.lease_active&&d.lease_epoch==j.epoch()&&d.lease_phase==phase&&!d.bind_ready,
             "new owner/phase not retained");
        // WCTL's own architectural LSU drain gate must block the registration;
        // a host offer alone never requests or publishes a transfer.
        d.lsu_fence_clear=0; d.op_valid=1; d.op_arrive=1; d.op_rs1=owned_handle; d.op_rs2=0x80000001u;
        settle();
        for(unsigned i=0;i<hold;++i) {
            need(!d.op_ready&&!d.shared_valid&&!d.publish_allow&&!d.publish_fire&&!d.tx_valid,"LSU fence or unregistered event bypass");
            tick();
        }
        d.lsu_fence_clear=1; issue(true,owned_handle,0x80000001u);
        until([&]{return j.pub==1;},"real P41 publisher did not accept one registered job");
        d.submit_valid=0; settle();
        need(j.expect==1&&d.expect_applied&&!d.arrive_applied,"publication did not follow physical EXPECT application");
        until([&]{return j.suspended_read;},"last protected READ did not reach modeled PHY");
        step(hold);
        need(flight&&flight->sent&&flight->due==never&&j.held_transport>=hold&&!j.cta&&!j.terminal&&!j.result,
             "missing physically outstanding last-read hold");
        held_media+=j.held_transport; flight->due=cycles+1;
        until([&]{return j.terminal==1;},"actual P41 terminal did not settle after scheduled media returned");
        if(!fail) {
            d.txbar_allow=1; d.result_ready=1; settle();
            for(unsigned i=0;i<hold;++i) {
                need(!d.result_valid&&!d.tx_valid&&!d.arrive_applied&&!d.bar_unlock&&!j.tx&&!j.unlock,
                     "early completed transport reached typed success or architectural barrier before ARRIVE");
                tick(); ++held_prearrive;
            }
            d.result_ready=0; d.txbar_allow=0;
        } else {
            need(d.result_valid&&d.quarantined&&!d.arrive_applied,"late real physical fault must expose typed prefix without claiming ARRIVE");
            d.txbar_allow=1; step(hold);
            need(!j.tx&&!j.unlock&&!d.tx_valid&&d.result_valid,"error paid event debt or lost held typed receipt");
        }
        issue(true,owned_handle,1);
        until([&]{return d.arrive_applied;},"real matching ARRIVE(1) did not apply to old generation");
        until([&]{return d.result_valid;},"accepted P41 terminal missing typed sink");
        need(j.arrive==1&&d.result_epoch==j.epoch()&&d.result_bytes==j.count()&&d.result_status==j.status(),
             "typed result wrong epoch/status/prefix after arrival");
        if(!late_wait&&!fail) {
            d.op_valid=1; d.op_arrive=0; d.op_rs1=owned_handle; d.op_rs2=phase;
        }
        settle();
        for(unsigned i=0;i<hold;++i) {
            need(d.result_valid&&!d.tx_valid&&!d.bar_unlock&&!j.wait&&!j.tx
                 &&(!(d.op_valid)||(!d.op_ready&&!d.shared_valid)),"unpaid typed result admitted own WAIT/TXBAR");
            tick();
        }
        held_typed+=j.held_result;
        d.result_ready=1; tick(); d.result_ready=0;
        need(j.result==1&&!d.result_valid,"typed sink did not take exactly one retained result");
        if(fail) {
            d.op_valid=1; d.op_arrive=0; d.op_rs1=owned_handle; d.op_rs2=phase; d.owner_drained=1;
            d.bind_valid=1; d.bind_epoch=0x90001u; d.bind_phase=phase;
            settle();
            for(unsigned i=0;i<hold*2;++i) {
                need(d.lease_active&&d.lease_epoch==j.epoch()&&d.quarantined&&!d.bind_ready
                    &&!d.publish_allow&&!d.op_ready&&!d.shared_valid&&!d.tx_valid&&!d.txbar_applied&&!d.bar_unlock,
                    "failed armed owner released, accepted WAIT, signaled success, or reused debt");
                tick(); ++j.held_quarantine;
            }
            d.bind_valid=0; d.op_valid=0; d.owner_drained=0; settle();
            need(!j.wait&&!j.tx&&!j.unlock,"failed attempt woke stock warp");
            held_quarantined+=j.held_quarantine;
        } else {
            if(!late_wait) {
                issue(false,owned_handle,phase);
                until([&]{return d.wait_applied;},"true pre-completion stock WAIT was not applied");
                for(unsigned i=0;i<hold;++i) {
                    need(j.wait==1&&!j.tx&&!j.unlock&&!d.tx_valid&&!d.bar_unlock,"registered waiter woke with TXBAR not offered");
                    tick(); ++held_waiter;
                }
            }
            // One or more distinct accepted other-slot stock BARs crowd the
            // physical port. Taking permit away after VALID rises may not
            // retract or retarget the offer; READY is exclusively stock.
            d.op_valid=1; d.op_arrive=0; d.op_rs1=other_handle; d.op_rs2=0; d.txbar_allow=1; settle();
            until([&]{return d.tx_valid;},"paid success never offered stock TXBAR");
            d.txbar_allow=0;
            for(unsigned i=0;i<hold;++i) {
                need(d.op_ready&&d.shared_valid&&d.shared_slot==d.neighbor_slot
                    &&d.tx_valid&&!d.tx_ready&&d.tx_slot==d.owned_slot&&d.tx_done&&!j.tx,
                    "irrevocable adjacent-slot arbitration stall failed");
                tick();
            }
            d.op_valid=0; settle();
            need(d.tx_valid&&d.tx_ready,"stock TXBAR did not take free local barrier port");
            tick();
            until([&]{return d.txbar_applied;},"actual stock TXBAR was accepted without matching apply cycle");
            need(j.tx==1,"missing physical decrement on applied edge");
            if(late_wait) {
                step(3);
                need(j.unlock==1&&!j.warp_wakes&&!j.wait,"no-waiter completion must flip without waking any warp");
                issue(false,owned_handle,phase);
                until([&]{return d.wait_applied;},"late old-phase WAIT did not pass after success");
            }
            until([&]{return j.warp_wakes==1;},"true successful local WAIT did not wake its sole warp");
            for(unsigned i=0;i<hold;++i) {
                need(d.lease_active&&!d.bind_ready&&!d.tx_valid&&!d.quarantined&&j.tx==1&&j.warp_wakes==1,
                     "slot reused or duplicate TXBAR offered before trusted owner drain");
                tick(); ++held_owner;
            }
            d.owner_drained=1; tick(); d.owner_drained=0; settle();
            need(!d.lease_active&&!d.quarantined,"success did not release after actual apply and owner drain");
            ++releases;
        }
        need(j.guard==6&&j.guard_returns==6&&j.phy==6&&j.banks==j.count()/4&&j.commits==j.banks
            &&j.reads==2&&j.returns==2&&j.pub==1&&j.child==1&&j.cta==1&&j.agg==1&&j.terminal==1&&j.result==1,
            "per-lease public event/media/DMA ledger is incomplete");
        lsu(false); step(3);
        need(!flight&&wctl_results.empty(),"typed receipt or final drain left stale WCTL/media work");
        if(!fail) job.reset();
    }
public:
    void run_all() {
        for(unsigned i=0;i<backing.size();++i) {
            Beat value{};
            for(unsigned k=0;k<64;++k) value[k]=payload_byte(64*i+k);
            backing[i]=encode(value);
        }
        need(backing[6]!=encode(desc_half(starts[0],0))&&backing[7]!=encode(desc_half(starts[0],1)),
             "metadata was seeded with a usable descriptor instead of overwritten by actual writes");
        reset();
        need(d.owned_slot!=d.neighbor_slot,"chosen slots are not distinct");
        probe(epochs[0],0,d.neighbor_slot,false);
        probe(epochs[0],1,d.owned_slot,false);
        probe(0,0,d.owned_slot,false);
        run(0);
        probe(epochs[0],1,d.owned_slot,false);
        run(1);
        // ABA: old phase 0 and low 16 tag bits are again identical, but the
        // generation is stale. These are actual rejected bind VALID offers.
        probe(epochs[0],0,d.owned_slot,true);
        probe(epochs[2],0,d.neighbor_slot,true);
        run(2);
        reset();
        run(3);
        need(physical_writes==7&&source_requests==8&&notifications==4&&terminal_count==4
             &&stock_expect==4&&stock_arrive==4&&stock_wait==3&&stock_done==3&&matched_wake==3
             &&total_phy==24&&guard_ops==24&&phy_fail==1&&typed_failures==1&&releases==3
             &&readbacks==6&&rejected_probes==6&&blocked_tx==3*hold&&held_quarantined==2*hold,
             "final conservation totals do not reconcile");
        std::cout<<"PASS dxa_v2_guarded_cta_txbar_bridge checks="<<checks<<" cycles="<<cycles<<" epochs=4"
                 <<" guard="<<guard_ops<<" phy="<<total_phy<<" media_failures="<<phy_fail
                 <<" source="<<source_requests<<" bank_writes="<<physical_writes<<" readbacks="<<readbacks
                 <<" cta="<<notifications<<" terminals="<<terminal_count<<" typed_errors="<<typed_failures
                 <<" expect="<<stock_expect<<" arrive="<<stock_arrive<<" waits="<<stock_wait<<" txbar="<<stock_done
                 <<" warp_wakes="<<matched_wake<<" releases="<<releases<<" reject_probes="<<rejected_probes
                 <<" wctl_returns="<<returned_wctl<<" held_media="<<held_media<<" prearrive="<<held_prearrive
                 <<" held_typed="<<held_typed<<" held_waiter="<<held_waiter<<" held_txbar="<<blocked_tx
                 <<" held_owner="<<held_owner<<" quarantine="<<held_quarantined<<"\n";
        d.final();
    }
};
}
int main(int argc,char** argv) {
    Verilated::commandArgs(argc,argv);
    try {Bench b; b.run_all(); return 0;}
    catch(const std::exception& e) {std::cerr<<"P59_FAIL "<<e.what()<<"\n"; return 1;}
}
