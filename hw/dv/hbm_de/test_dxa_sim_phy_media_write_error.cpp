// SPDX-License-Identifier: Apache-2.0
// Checks the software PHY model, not physical memory or an RTL timing claim.
#include "dxa_hbm_phy_media.h"

#include <array>
#include <cstdint>
#include <cstdio>
#include <cstdlib>

namespace media=vortex::dxa::sim;
namespace {
using Op=media::PhyOp;
using Model=media::PhyMedia;
unsigned checks=0;

void require(bool ok,const char* message,int line) {
    ++checks;
    if(!ok) {
        std::fprintf(stderr,"write media test:%d: %s\n",line,message);
        std::exit(1);
    }
}
#define CHECK(x) require((x),#x,__LINE__)

media::Codeword word(std::uint8_t seed) {
    media::Codeword out{};
    for(std::size_t i=0;i<out.size();++i) out[i]=std::uint8_t(seed+13u*i);
    return out;
}

media::MediaConfig config() {
    media::MediaConfig cfg{};
    cfg.lanes=2;
    cfg.latency=3;
    cfg.windows={{{0x180,0x200,false,true},{0x200,0x280,true,false},
                  {0x300,0x340,true,true},{0x380,0x3c0,false,false}}};
    return cfg;
}

void tick(Model& model,unsigned count=1) {
    for(unsigned i=0;i<count;++i) CHECK(model.advance());
}

void open(Model& m) {
    CHECK(m.good() && m.idle());
    for(unsigned lane=0;lane<2;++lane)
        CHECK(m.accept(lane,{Op::activate,0,0,0,0}));
    tick(m);
}

void response(const Model& m,unsigned lane,std::uint8_t token,bool failed,
              const media::Codeword& expected={}) {
    const auto r=m.completion(lane);
    CHECK(r && r->token==token && r->media_error==failed);
    CHECK(r->read_codeword==expected);
}

void rejected_geometry() {
    for(const auto bad : std::array<std::uint32_t,7>{0u,0x181u,0x1ffu,0x200u,0x300u,0x380u,0x3c0u}) {
        auto cfg=config();
        cfg.one_shot_write_error=media::WriteError{bad,0};
        Model m(cfg);
        CHECK(!m.good() && !m.ready(0) && !m.completion(0) && !m.idle());
        CHECK(m.stats().paid_injected_write_errors==0);
    }
}

void held_overwrite_failure() {
    auto cfg=config();
    cfg.one_shot_write_error=media::WriteError{0x1c0,1};
    Model m(cfg);
    open(m);
    constexpr std::uint8_t token=0x2b;
    const auto old=word(0x11), replacement=word(0x9b), peer=word(0x7c);
    // Same numeric CAS coordinates and token map distinctly by lane.
    CHECK(m.accept(1,{Op::write,0,0,3,token,old}));
    tick(m,3);
    response(m,1,token,false);
    CHECK(m.pay(1,token));
    CHECK(m.stats().committed_writes==1);
    tick(m);
    CHECK(m.accept(0,{Op::write,0,0,3,token,peer}));
    CHECK(m.accept(1,{Op::write,0,0,3,token,replacement}));
    tick(m,2);
    CHECK(!m.completion(0) && !m.completion(1));
    tick(m);
    response(m,0,token,false);
    response(m,1,token,true);
    CHECK(m.pay(0,token));
    tick(m,5);
    response(m,1,token,true);
    CHECK(!m.ready(1) && !m.idle());
    CHECK(m.stats().committed_writes==2 && m.stats().paid_injected_write_errors==0);
    CHECK(m.pay(1,token) && m.idle() && !m.ready(1));
    CHECK(m.stats().paid_completions==3 && m.stats().write_commands==3);
    CHECK(m.stats().committed_writes==2 && m.stats().paid_media_errors==1 &&
          m.stats().paid_injected_write_errors==1);
    tick(m);
    CHECK(m.accept(1,{Op::read,0,0,3,token}));
    CHECK(m.accept(0,{Op::read,0,0,3,token}));
    tick(m,3);
    response(m,1,token,false,old);
    response(m,0,token,false,peer);
    CHECK(m.pay(1,token) && m.pay(0,token));
    tick(m);
    CHECK(m.accept(1,{Op::write,0,0,3,token,replacement}));
    tick(m,3);
    response(m,1,token,false);
    CHECK(m.pay(1,token) && m.stats().committed_writes==3);
    tick(m);
    CHECK(m.accept(1,{Op::read,0,0,3,token}));
    tick(m,3);
    response(m,1,token,false,replacement);
    CHECK(m.pay(1,token) && m.stats().paid_injected_write_errors==1 && m.idle());
}

void wrong_token_does_not_pay() {
    auto cfg=config();
    cfg.one_shot_write_error=media::WriteError{0x1c0};
    Model m(cfg);
    open(m);
    CHECK(m.accept(1,{Op::write,0,0,3,5,word(0x38)}));
    CHECK(!m.pay(1,5) && !m.completion(1));
    tick(m,3);
    CHECK(!m.pay(0,5) && !m.pay(1,6));
    CHECK(m.stats().paid_injected_write_errors==0);
    response(m,1,5,true);
    CHECK(m.pay(1,5) && m.idle());
    CHECK(m.stats().committed_writes==0 && m.stats().paid_injected_write_errors==1);
}
}

int main() {
    rejected_geometry();
    held_overwrite_failure();
    wrong_token_does_not_pay();
    std::printf("P220_MODELED_WRITE_ERROR_PASS checks=%u cases=3\n",checks);
}
