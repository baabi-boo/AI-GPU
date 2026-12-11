// SPDX-License-Identifier: Apache-2.0
#include "../../../sim/common/dxa_guarded/dxa_hbm_phy_media.h"

#include <cstdio>
#include <cstdlib>
#include <cstdint>

namespace {
using namespace vortex::dxa::sim;
unsigned checks=0;

void ck(bool good,const char* why) {
    if(!good) {
        std::fprintf(stderr,"P242 media %u: %s\n",checks,why);
        std::exit(1);
    }
    ++checks;
}

MediaConfig config() {
    MediaConfig cfg;
    cfg.lanes=2; cfg.latency=3;
    cfg.windows[0]={0x300,0x340,false,true};
    cfg.windows[1]={0x340,0x380,false,true};
    cfg.windows[2]={0x280,0x2c0,true,false};
    return cfg;
}

void mature(PhyMedia& media,std::uint8_t lane,std::uint8_t token,
            bool error,const Codeword& code) {
    ck(!media.ready(lane),"accepted transfer owns this lane until matched payment");
    for(int i=0;i<3;++i) {
        ck(!media.completion(lane),"response not advanced early");
        ck(media.advance(),"the original due tick advances");
    }
    const auto sampled=media.completion(lane);
    const auto again=media.completion(lane);
    ck(sampled && again && sampled->token==token && sampled->media_error==error
       && sampled->read_codeword==code && again->read_codeword==code,"matched error/data and stable raw token");
    ck(media.pay(lane,token) && media.good() && media.idle(),"real matching response pays once");
    ck(!media.ready(lane) && media.advance(),"same-edge pay never creates fresh admission capacity");
}
} // namespace

int main() {
    auto cfg=config();
    const auto rejects=[](const MediaConfig& bad) { return !PhyMedia(bad).good(); };
    cfg.one_shot_read_error=0x340;
    ck(rejects(cfg),"legacy read-fault knob still rejects writable memory");
    cfg=config();cfg.one_shot_read_error_after_commit=0x280;
    ck(rejects(cfg),"after-commit knob rejects a read-only preload window");
    cfg=config();cfg.one_shot_read_error_after_commit=0x341;
    ck(rejects(cfg),"after-commit knob rejects unaligned alias");
    cfg.one_shot_read_error_after_commit=0x380;
    ck(rejects(cfg),"after-commit knob rejects an out-of-window address");
    cfg.one_shot_read_error_after_commit=0x340;
    cfg.one_shot_write_error=WriteError{0x340};
    ck(rejects(cfg),"read injection cannot combine with a write failure scenario");
    cfg.one_shot_write_error.reset();cfg.one_shot_read_error=0x280;
    ck(rejects(cfg),"preload and after-commit read failures are distinct");
    cfg.one_shot_read_error.reset();cfg.one_shot_codeword_upset=CodewordUpset{0x280,1};
    ck(rejects(cfg),"after-commit media failure cannot overlap codeword upset");
    auto normal=config();ck(PhyMedia(normal).good(),"default backing semantics unchanged");
    cfg.one_shot_codeword_upset.reset();

    PhyMedia media(cfg);
    ck(media.good() && media.idle(),"fresh writable result slot accepts vanilla simulation");
    Codeword first{},second{};
    for(unsigned i=0;i<first.size();++i) {
        first[i]=std::uint8_t(73u*i+12u);second[i]=std::uint8_t(99u*i+61u);
    }
    ck(!media.preload(0x340,second),"the fault path cannot preload a second result");
    ck(media.accept(0,{PhyOp::activate,0,0,0,3}) && media.accept(1,{PhyOp::activate,0,0,0,17}),
       "real bank activation in both physical lanes");
    ck(media.advance(),"activate ring");
    ck(media.accept(1,{PhyOp::read,0,0,6,18}),"fully matched cold read at the fixed second slot");
    mature(media,1,18,true,{});
    ck(media.stats().paid_injected_read_errors==0,"cold unpopulated response cannot consume the after-commit arm");

    ck(media.accept(0,{PhyOp::write,0,0,6,8,first}),"distinct primary WRITE");
    mature(media,0,8,false,{});
    ck(media.accept(0,{PhyOp::read,0,0,6,9}),"distinct original result READ");
    mature(media,0,9,false,first);
    ck(media.stats().paid_injected_read_errors==0,"primary range never consumes second-slot fault");

    ck(media.accept(1,{PhyOp::write,0,0,6,38,second}),"actual aligned second WRITE before injection");
    ck(media.stats().window_traffic[1].committed_writes==0,"acceptance alone does not create storage");
    mature(media,1,38,false,{});
    ck(media.stats().window_traffic[1].committed_writes==1 && media.stats().paid_injected_write_errors==0,
       "second committed data and write result are genuine");

    ck(media.accept(1,{PhyOp::read,0,0,6,43}),"the targeted fresh READ uses its own native token");
    ck(media.stats().paid_injected_read_errors==0,"injection accounting waits for paid native return");
    mature(media,1,43,true,{});
    ck(media.accept(1,{PhyOp::read,0,0,6,49}),"subsequent clean read exercises stored committed bytes");
    mature(media,1,49,false,second);
    const auto& stats=media.stats();
    const auto& window=stats.window_traffic[1];
    ck(window.accepted_reads==3 && window.paid_reads==3 && window.paid_errors==2 && window.committed_writes==1
       && stats.paid_injected_read_errors==1 && stats.paid_injected_write_errors==0,
       "exact error provenance; failure did not modify or roll back storage");
    std::printf("P242_SECOND_VERIFY_MODEL_MEDIA_PASS checks=%u\n",checks);
}
