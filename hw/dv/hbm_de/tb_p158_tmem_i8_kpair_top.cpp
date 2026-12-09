// SPDX-License-Identifier: Apache-2.0
// No check supplies a register, SRAM or array result to the DUT.
#include "Vtb_p158_tmem_i8_kpair_top.h"
#include "verilated.h"
#include "p158_kpair_reference.hpp"
#include <array>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
constexpr unsigned epoch=0x92476419u, desc=0x9du, region=1, warp=2;
constexpr unsigned healthy=0, ecc_ue=6, terminal_ok=0, terminal_load_fail=1;
constexpr std::array<unsigned,2> st_tag{0xa6,0x7b};
constexpr std::array<unsigned,2> ld_tag{desc,desc^0x80u};

struct LoadHead {
    unsigned tag, warp_id, status, lanes;
    bool last, ce, ue;
    p158::Row data;
    bool operator==(const LoadHead& h) const {
        return tag==h.tag&&warp_id==h.warp_id&&status==h.status&&lanes==h.lanes&&
               last==h.last&&ce==h.ce&&ue==h.ue&&data==h.data;
    }
};

class Bench {
    Vtb_p158_tmem_i8_kpair_top d;
    const bool upper_ue;
    unsigned cycle=0,checks=0,alloc_take=0,alloc_paid=0;
    unsigned stores=0,st_paid=0,cmd_paid=0,ld_taken=0,ld_paid=0;
    unsigned issues=0,acc_wb=0,array_paid=0,public_paid=0;
    unsigned held_ld=0,held_array=0,held_public=0;
    std::array<unsigned,2> commits{};
    std::optional<LoadHead> held_load;

    void check(bool ok,const char* reason) {
        ++checks;
        if(!ok) throw std::runtime_error("cycle "+std::to_string(cycle)+": "+reason);
    }
    LoadHead load_head() const {
        LoadHead h{d.ld_rsp_tag,d.ld_rsp_warp_id,d.ld_rsp_status,d.ld_rsp_lane_mask,
                   bool(d.ld_rsp_last),bool(d.ld_rsp_ecc_ce),bool(d.ld_rsp_ecc_ue),{}};
        for(unsigned lane=0;lane<p158::lanes;++lane)h.data[lane]=d.ld_data[lane];
        return h;
    }
    void memory_io() {
        if(d.alloc_valid&&d.alloc_ready) {
            check(!alloc_take&&!alloc_paid&&!stores,"duplicate original allocation take");
            ++alloc_take;
        }
        if(d.alloc_rsp_valid) {
            check(alloc_take==1&&!alloc_paid&&d.alloc_rsp_status==healthy&&
                  d.alloc_rsp_region==region&&d.alloc_rsp_col==0&&d.alloc_rsp_cols==64&&d.alloc_rsp_buf_b_col==0,
                  "actual fixed resident allocation did not pay exactly once");
            ++alloc_paid;
        }
        if(d.st_req_valid&&d.st_req_ready) {
            check(alloc_paid==1&&stores==st_paid&&stores<p158::rows&&
                  d.st_req_tag==st_tag[stores]&&d.st_req_row==p158::address_rows[stores]&&!d.published,
                  "original full row store lacked an exclusive owner or precise address");
            ++stores;
        }
        if(d.commit_valid) {
            check(stores==st_paid+1&&st_paid<p158::rows&&!(d.commit_valid&~0xffu),
                  "write commit escaped current original eight-bank store");
            const unsigned row=st_paid;
            for(unsigned lane=0;lane<p158::lanes;++lane)if(d.commit_valid&(1u<<lane)) {
                check(!(commits[row]&(1u<<lane))&&d.commit_addr[lane]==p158::bank_word[row]&&
                      d.commit_data[lane]==p158::operands[row][lane],
                      "physical row store changed word, lane, contents or paid twice");
                commits[row]|=1u<<lane;
            }
        }
        if(d.st_ack_valid&&d.st_ack_ready) {
            check(stores==st_paid+1&&st_paid<p158::rows&&commits[st_paid]==0xff&&
                  d.st_ack_tag==st_tag[st_paid]&&d.st_ack_warp_id==warp&&d.st_ack_status==healthy,
                  "stock store acknowledgment lacks the complete matched bank commits");
            ++st_paid;
        }
        if(d.cmd_valid&&d.cmd_ready) {
            check(st_paid==2&&d.published&&d.published_epoch==epoch&&d.cmd_epoch==epoch&&
                  d.cmd_desc_id==desc&&!cmd_paid,"consumer issued without the actual exclusive resident offer");
            ++cmd_paid;
        }
        if(d.ld_valid) {
            check(cmd_paid==1&&ld_taken<p158::rows&&ld_taken==ld_paid&&!issues&&
                  d.ld_tag==ld_tag[ld_taken]&&d.ld_row==p158::address_rows[ld_taken]&&d.ld_col==0,
                  "original load offered before lower debt paid or exposed the wrong resident address/tag");
            if(d.ld_ready)++ld_taken;
        }
        if(d.ld_rsp_valid) {
            check(ld_taken==ld_paid+1&&ld_paid<p158::rows,"unsolicited or duplicate stock read response");
            const auto h=load_head();
            const bool bad=upper_ue&&ld_paid==1;
            check(h.tag==ld_tag[ld_paid]&&h.warp_id==warp&&h.status==(bad?ecc_ue:healthy)&&
                  h.lanes==0xff&&h.last&&h.ue==bad&&!h.ce,"wrong actual typed stock load terminal");
            if(!bad) check(h.data==p158::operands[ld_paid],"clean stock read returned wrong original 64B");
            if(held_load)check(h==*held_load,"real held stock LD terminal was not stable");
            if(d.ld_rsp_ready) {
                check(d.ld_terminal_allow,"original terminal paid despite closed consumer capacity");
                ++ld_paid;held_load.reset();
            } else {
                check(ld_paid==1&&!d.ld_terminal_allow,"unexpected held load terminal before upper slot");
                held_load=h;++held_ld;
            }
        } else check(!held_load,"held original load result vanished");
    }
    void array_io() {
        if(d.uop_valid) {
            check(!upper_ue&&ld_paid==2&&issues<2&&d.uop_desc==desc&&d.uop_step==issues&&d.uop_exact_mode&&
                  bool(d.uop_first)==(issues==0)&&bool(d.uop_last)==(issues==1),
                  "native INT8 step lost original order or offered before both good paid loads");
            for(unsigned l=0;l<p158::m;++l)
                for(unsigned k=0;k<p158::k;++k) {
                    const auto a=std::uint32_t((p158::operands[issues][l]>>(k*8u))&0xffu);
                    const auto b=std::uint32_t((p158::operands[issues][p158::m+l]>>(k*8u))&0xffu);
                    check(d.uop_a[l][k]==a&&d.uop_b[l][k]==b,"array original operands were not both stock-loaded rows");
                }
            if(d.uop_ready)++issues;
        }
        if(d.wb_valid&&d.wb_ready) {
            check(!upper_ue&&acc_wb<issues&&acc_wb<2&&d.wb_desc==desc&&d.wb_step==acc_wb,
                  "stock array writeback did not belong to the accepted original K step");
            ++acc_wb;
        }
        if(d.out_valid) {
            check(!upper_ue&&issues==2&&acc_wb==2&&!array_paid&&d.out_desc_id==desc,
                  "partial/foreign stock array result appeared");
            if(d.out_ready) {
                check(d.array_terminal_allow,"stock final result paid despite closed consumer capacity");
                ++array_paid;
            } else {
                check(!d.array_terminal_allow&&!d.rsp_valid,"public result reached around the actual held stock result");
                ++held_array;
            }
        }
    }
    void public_io() {
        if(!d.rsp_valid)return;
        check(!public_paid&&d.rsp_desc_id==desc&&d.rsp_epoch==epoch&&ld_paid==2&&d.rsp_ld_paid==3&&
              d.rsp_status==(upper_ue?terminal_load_fail:terminal_ok)&&
              d.rsp_ld_status==(upper_ue?(ecc_ue<<3):healthy)&&
              d.rsp_ld_ecc_ue==(upper_ue?2u:0u)&&!d.rsp_ld_ecc_ce&&!d.rsp_flags,
              "public receipt lost held descriptor/status or original load observations");
        check(d.rsp_uop_paid==(upper_ue?0u:3u)&&bool(d.rsp_array_paid)==!upper_ue&&
              array_paid==unsigned(!upper_ue),"public receipt manufactured unpaid array work");
        for(unsigned i=0;i<p158::m;++i)
            for(unsigned j=0;j<p158::n;++j)
                check(d.rsp_d_tile[i][j]==(upper_ue?0u:static_cast<std::uint32_t>(p158::expected[i][j])),
                      "final stock tile differs from independent signed K16 sum or LD_FAIL did not zero");
        if(d.rsp_ready)++public_paid;
        else ++held_public;
    }
    void tick() {
        check(cycle<2600,"bounded Kpair witness timed out");
        d.clk=0;d.eval();
        if(!d.reset) {
            check(!d.protocol_fault&&!d.tmem_deadlock&&!d.tmem_bounds,
                  "canonical resident request raised an unexpected stock or consumer fault");
            if(upper_ue)check(!d.uop_valid&&!d.wb_valid&&!d.out_valid,
                              "upper physical ECC_UE must not contaminate accumulator");
            memory_io();array_io();public_io();
        }
        d.clk=1;d.eval();++cycle;d.clk=0;d.eval();
    }
    template<class Pred> void await(Pred c) {while(!c())tick();}
    void store(unsigned row) {
        d.st_req_tag=st_tag[row];d.st_req_row=p158::address_rows[row];
        for(unsigned i=0;i<p158::lanes;++i)d.st_data[i]=p158::operands[row][i];
        d.st_req_valid=1;await([&]{return stores==row+1;});d.st_req_valid=0;
        await([&]{return st_paid==row+1;});
    }

public:
    explicit Bench(bool bad):upper_ue(bad){}
    void run() {
        d.reset=1;d.clk=0;d.alloc_valid=d.st_req_valid=0;d.st_req_tag=d.st_req_row=0;d.st_ack_ready=1;
        d.published=d.source_protocol_fault=0;d.published_epoch=epoch;
        d.cmd_valid=0;d.cmd_epoch=epoch;d.cmd_desc_id=desc;d.ld_terminal_allow=1;
        d.array_terminal_allow=0;d.rsp_ready=0;
        for(unsigned l=0;l<p158::lanes;++l)d.st_data[l]=0;
        for(unsigned n=0;n<9;++n)tick();
        d.reset=0;tick();
        d.alloc_valid=1;await([&]{return alloc_take==1;});d.alloc_valid=0;
        await([&]{return alloc_paid==1;});
        store(0);store(1);
        d.published=1;d.cmd_valid=1;await([&]{return cmd_paid==1;});d.cmd_valid=0;
        await([&]{return ld_paid==1;});
        d.ld_terminal_allow=0;
        await([&]{return held_load.has_value();});
        for(unsigned n=0;n<19;++n)tick();
        check(ld_taken==2&&ld_paid==1&&!issues&&!acc_wb&&!d.rsp_valid,"first K was committed during held upper load");
        d.ld_terminal_allow=1;await([&]{return ld_paid==2;});
        if(!upper_ue) {
            await([&]{return held_array>0;});
            for(unsigned n=0;n<19;++n)tick();
            check(issues==2&&acc_wb==2&&!array_paid&&!d.rsp_valid,"stock chain did not finish only at its genuine terminal");
            d.array_terminal_allow=1;await([&]{return array_paid==1;});
        }
        await([&]{return held_public>0;});
        for(unsigned n=0;n<19;++n)tick();
        d.rsp_ready=1;await([&]{return public_paid==1;});
        for(unsigned n=0;n<19;++n)tick();
        check(public_paid==1&&stores==2&&st_paid==2&&ld_taken==2&&ld_paid==2&&held_ld>=19&&held_public>=19&&
              issues==(upper_ue?0u:2u)&&acc_wb==issues&&array_paid==unsigned(!upper_ue)&&!d.rsp_valid&&!d.cmd_ready,
              "terminal resident/two-K accounting did not reconcile");
        d.final();
        std::cout<<"PASS p158_tmem_i8_kpair_"<<(upper_ue?"upper_ue":"healthy")<<" checks="<<checks
                 <<" cycles="<<cycle<<" stores="<<st_paid<<" ld="<<ld_paid<<" steps="<<issues<<" acc_wb="<<acc_wb
                 <<" array="<<array_paid<<" public="<<public_paid<<" held_ld="<<held_ld
                 <<" held_array="<<held_array<<" held_public="<<held_public<<'\n';
    }
};
}
int main(int argc,char** argv) {
    Verilated::commandArgs(argc,argv);
    const bool bad=argc==2&&std::string(argv[1])=="upper-ue";
    if(argc!=1&&!bad){std::cerr<<"unexpected fixture option\n";return 2;}
    try {Bench b(bad);b.run();}
    catch(const std::exception& e){std::cerr<<"P158 model failed: "<<e.what()<<'\n';return 1;}
}
