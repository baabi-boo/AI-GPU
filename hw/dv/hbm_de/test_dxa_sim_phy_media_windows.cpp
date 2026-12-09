// SPDX-License-Identifier: Apache-2.0
// Pin-level model scope test. The two windows are decoded from actual commands.
#include "dxa_hbm_phy_media.h"

#include <cstdint>
#include <cstdio>
#include <cstdlib>

namespace media=vortex::dxa::sim;
namespace {
using Model=media::PhyMedia;
using Op=media::PhyOp;
unsigned checks=0;

void require(bool okay,const char* text,int line) {
    ++checks;
    if(!okay) {
        std::fprintf(stderr,"window traffic:%d: %s\n",line,text);
        std::exit(1);
    }
}
#define CHECK(X) require((X),#X,__LINE__)

void tick(Model& m,unsigned count=1) {
    while(count--) CHECK(m.advance());
}

media::MediaConfig layout() {
    media::MediaConfig c{};
    c.lanes=2;c.latency=3;
    c.windows[1]={0x300,0x340,false,true};
    c.windows[2]={0x340,0x380,false,true};
    return c;
}

void open(Model& m) {
    CHECK(m.good());
    CHECK(m.accept(0,{Op::activate,0,0,0,0}));
    CHECK(m.accept(1,{Op::activate,0,0,0,0}));
    tick(m);
}

void reply(const Model& m,unsigned lane,std::uint8_t token,bool error,media::Codeword value={}) {
    const auto r=m.completion(lane);
    CHECK(r && r->token==token && r->media_error==error && r->read_codeword==value);
}

void no_traffic(const media::WindowTraffic& t) {
    CHECK(!t.accepted_reads && !t.accepted_writes && !t.paid_reads &&
          !t.paid_writes && !t.committed_writes && !t.paid_errors);
}

void equal_token_peer_lanes() {
    Model m(layout());
    open(m);
    const auto& a=m.stats().window_traffic[1];
    const auto& b=m.stats().window_traffic[2];
    media::Codeword x{},y{};
    x.fill(0xa4);y.fill(0x27);
    constexpr std::uint8_t token=0x12;
    CHECK(m.accept(0,{Op::write,0,0,6,token,x}));
    CHECK(m.accept(1,{Op::write,0,0,6,token,y}));
    CHECK(a.accepted_writes==1 && b.accepted_writes==1 && !a.paid_writes && !b.paid_writes);
    tick(m,3);
    reply(m,0,token,false);reply(m,1,token,false);
    CHECK(m.pay(1,token));
    CHECK(!a.paid_writes && b.paid_writes==1 && !a.committed_writes && b.committed_writes==1);
    tick(m,4);
    reply(m,0,token,false);
    CHECK(m.accept(1,{Op::read,0,0,6,token}));
    tick(m,3);
    reply(m,1,token,false,y);
    CHECK(m.pay(1,token));
    CHECK(!a.accepted_reads && !a.paid_reads && b.accepted_reads==1 && b.paid_reads==1);
    CHECK(m.pay(0,token) && a.committed_writes==1 && a.paid_writes==1);
    tick(m);
    CHECK(m.accept(0,{Op::read,0,0,6,token}));
    tick(m,3);
    reply(m,0,token,false,x);
    CHECK(m.pay(0,token) && a.paid_reads==1 && a.accepted_reads==1);
    CHECK(m.stats().paid_completions==4 && m.stats().committed_writes==2);
    no_traffic(m.stats().window_traffic[0]);
    no_traffic(m.stats().window_traffic[3]);
}

void rejected_and_unknown_address() {
    auto c=layout();
    c.one_shot_write_error=media::WriteError{0x340};
    Model m(c);
    open(m);
    constexpr std::uint8_t token=0x12;
    const auto& a=m.stats().window_traffic[1];
    const auto& b=m.stats().window_traffic[2];
    CHECK(m.accept(1,{Op::write,0,0,6,token,{}}));
    CHECK(m.accept(0,{Op::read,0,0,7,token}));
    CHECK(b.accepted_writes==1 && !b.paid_writes && !b.paid_errors);
    no_traffic(a);
    tick(m,3);
    reply(m,1,token,true);reply(m,0,token,true);
    CHECK(m.pay(0,token) && m.stats().paid_media_errors==1);
    CHECK(!b.paid_errors && !b.paid_writes);
    no_traffic(a);
    CHECK(m.pay(1,token) && m.stats().paid_media_errors==2);
    CHECK(b.paid_writes==1 && b.paid_errors==1 && !b.committed_writes);
    no_traffic(m.stats().window_traffic[0]);
    no_traffic(m.stats().window_traffic[3]);
}
}

int main() {
    equal_token_peer_lanes();
    rejected_and_unknown_address();
    std::printf("P222_WINDOW_TRAFFIC_PASS checks=%u cases=2\n",checks);
}
