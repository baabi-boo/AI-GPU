// SPDX-License-Identifier: Apache-2.0
// Fixed-format four-lane witness. Only observed handshakes spend debt;
// neither a scheduled CAS nor a client receipt edits the modeled media.
#include "Vtb_hbm3e_banked_guarded_rs_codeword_top.h"
#include <verilated.h>

#include <algorithm>
#include <array>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using Byte = std::uint8_t;
using Data = std::array<Byte, 64>;
using Code = std::array<Byte, 72>;
constexpr unsigned clients = 6, lanes = 4, local0 = 0xc10234;
enum Image { A, B, P, Q, U, C, Images };
constexpr std::array<unsigned, Images> physical{
    (local0 << 2), ((local0+7) << 2), (local0 << 2)+1, (local0 << 2)+2,
    (local0 << 2)+3, ((local0+0x112) << 2)};
constexpr unsigned read_op = 0, write_op = 1, scrub_op = 2;
enum Job { Recover, Waiting, PeerRead, PeerWrite, Bad, CheckWrite, Fence, Follower, Jobs };
struct Request {unsigned client, tag, op; Image image; bool corrected, error;};
constexpr std::array<Request, Jobs> job{{
    {0,0xa3,scrub_op,A,true,false}, {1,0x27,read_op,B,false,false},
    {2,0x56,read_op,P,true,false}, {3,0xcd,write_op,Q,false,false},
    {4,0xed,scrub_op,U,false,true}, {3,0x27,read_op,Q,false,false},
    {5,0x9a,scrub_op,C,true,false}, {0,0x9a,read_op,C,false,false}
}};
enum Event { OldA, WriteA, ReadB, ReadP, WriteQ, BadU, ReadQ, OldC, WriteC, ReadC, Events };
struct Transfer {Job owner; bool write, corrected, error;};
constexpr std::array<Transfer, Events> wire{{
    {Recover,false,true,false},{Recover,true,false,false},{Waiting,false,false,false},
    {PeerRead,false,true,false},{PeerWrite,true,false,false},{Bad,false,false,true},
    {CheckWrite,false,false,false},{Fence,false,true,false},{Fence,true,false,false},
    {Follower,false,false,false}
}};
constexpr std::array<Event, Jobs> terminal{WriteA,ReadB,ReadP,WriteQ,BadU,ReadQ,WriteC,ReadC};
constexpr std::array<std::array<Event,6>, lanes> order{{
    {OldA,WriteA,ReadB,OldC,WriteC,ReadC},{ReadP},{WriteQ,ReadQ},{BadU}
}};
constexpr std::array<unsigned,lanes> lengths{6,1,2,1};
constexpr bool bit(unsigned mask,unsigned i) {return (mask & (1u<<i)) != 0;}

template <std::size_t N, class T> std::array<Byte,N> unpack(const T& p) {
    std::array<Byte,N> out{};
    for (unsigned i=0;i<N;++i) out[i]=Byte(p[i/4] >> (8*(i%4)));
    return out;
}
template <class T, std::size_t N> void pack(T& p,const std::array<Byte,N>& bytes) {
    static_assert(N%4==0);
    for (unsigned w=0;w<N/4;++w) {
        std::uint32_t v=0;
        for(unsigned b=0;b<4;++b) v|=std::uint32_t(bytes[4*w+b]) << (8*b);
        p[w]=v;
    }
}

// Independent parity oracle: solve four zero-syndrome equations in GF(256)
// separately for the alternating bytes. This is not the RTL's generator
// shift register, and the expected encoding is never copied from DUT output.
Byte gf_mul(Byte a,Byte b) {
    unsigned x=a, y=b, v=0;
    while(y) { if (y&1) v^=x; y>>=1; x<<=1; if(x&0x100) x^=0x11d; }
    return Byte(v);
}
Byte power(Byte a,unsigned e) {
    Byte v=1;
    while(e) { if(e&1) v=gf_mul(v,a); a=gf_mul(a,a); e>>=1; }
    return v;
}
Code encode(const Data& data) {
    Code code{};
    std::copy(data.begin(),data.end(),code.begin());
    for(unsigned lane=0;lane<2;++lane) {
        std::array<std::array<Byte,5>,4> m{};
        for(unsigned r=0;r<4;++r) {
            const Byte root=power(2,r+1);
            for(unsigned s=0;s<32;++s) m[r][4]^=gf_mul(data[2*s+lane],power(root,35-s));
            for(unsigned k=0;k<4;++k) m[r][k]=power(root,3-k);
        }
        for(unsigned col=0;col<4;++col) {
            unsigned pivot=col;
            while(pivot<4 && !m[pivot][col]) ++pivot;
            if(pivot==4) throw std::logic_error("singular parity oracle");
            std::swap(m[col],m[pivot]);
            const Byte inv=power(m[col][col],254);
            for(unsigned k=0;k<5;++k) m[col][k]=gf_mul(m[col][k],inv);
            for(unsigned r=0;r<4;++r) if(r!=col) {
                const Byte scale=m[r][col];
                for(unsigned k=0;k<5;++k) m[r][k]^=gf_mul(scale,m[col][k]);
            }
        }
        for(unsigned k=0;k<4;++k) code[64+2*k+lane]=m[k][4];
    }
    return code;
}

Data pattern(unsigned seed) {
    Data out{};
    std::uint32_t x=0xb197d32du ^ seed;
    for(auto& b:out) {x^=x<<13; x^=x>>17; x^=x<<5; b=Byte(x>>11);}
    return out;
}
struct Debt {Event event; unsigned tag;};
struct Echo {Event event; unsigned token, earliest; Code code;};
struct State {
    std::optional<Job> offer, live;
    bool held=false;
};
class Bench {
    Vtb_hbm3e_banked_guarded_rs_codeword_top d;
    std::array<Data,Images> data{};
    std::array<Code,Images> good{}, disk{}, initial{};
    Data replacement=pattern(93);
    Code newcode=encode(replacement);
    std::array<State,clients> host{};
    std::array<std::optional<Debt>,lanes> native{};
    std::array<std::optional<Echo>,lanes> pending{};
    std::array<bool,Jobs> accepted{}, guarded{}, retired{};
    std::array<bool,Events> cas{}, ack{}, done{};
    std::array<unsigned,lanes> next{}, refresh_closed{}, refresh_under_stall{};
    unsigned now=0, checks=0, accepts=0, admissions=0, retires=0, mount_count=0;
    unsigned cas_reads=0,cas_writes=0,raw_acks=0,native_ends=0,repairs=0,peer_retired=0;
    unsigned blocked_distinct=0, fence_read_hold=0, fence_write_hold=0, held_host=0;
    bool pay_a=false, pay_c_read=false, pay_c_write=false, bad_epoch=false;
    const char* phase="initialization";

    void need(bool pred,const char* reason) {
        ++checks;
        if(!pred) throw std::runtime_error(std::string(phase)+": "+reason+" at cycle "+std::to_string(now));
    }
    template<class Pred> void wait(Pred p,const char* why) {
        for(unsigned t=0;t<1800 && !p();++t) tick();
        need(p(),why);
    }
    void reset() {
        for(unsigned l=0;l<lanes;++l) need(!native[l]&&!pending[l],"reset would erase modeled debt");
        d.clk=0; d.reset=1; d.req_valid=d.rsp_ready=0; d.media_format=d.media_format_valid=0;
        d.phy_cmd_ready=15; d.phy_cpl_valid=d.phy_cpl_write=d.phy_cpl_error=0;
        for(unsigned c=0;c<clients;++c) {
            d.req_op[c]=d.req_beat[c]=d.req_tag[c]=0; d.req_strobe[c]=0; pack(d.req_data[c],Data{});
        }
        for(unsigned l=0;l<lanes;++l) {d.phy_cpl_token[l]=0; pack(d.phy_cpl_rcode[l],Code{});}
        for(unsigned n=0;n<3;++n) {d.eval(); d.clk=1; d.eval(); d.clk=0;}
        d.reset=0; d.eval();
        need(d.storage_format==1 && d.media_format_ready && !d.media_open && !d.media_format_fault &&
             !d.req_ready && !d.rsp_valid && !d.native_req_valid,"unbound fixed-RS mount exposed work");
    }
    bool visible(Job j) const {
        unsigned c=job[j].client;
        return host[c].live==j && bit(d.rsp_valid,c);
    }
    void offer(Job j) {
        const auto &r=job[j]; auto &h=host[r.client];
        need(!h.offer&&!h.live&&!accepted[j]&&!retired[j],"reused live host identity");
        h.offer=j; d.req_op[r.client]=r.op; d.req_beat[r.client]=physical[r.image]; d.req_tag[r.client]=r.tag;
        d.req_strobe[r.client]=r.op==write_op ? ~std::uint64_t(0) : 0;
        pack(d.req_data[r.client],r.op==write_op?replacement:Data{});
        d.req_valid|=1u<<r.client;
    }
    void take(Job j) {
        need(visible(j),"no owned host receipt for retirement");
        d.rsp_ready=1u<<job[j].client; tick(); d.rsp_ready=0; d.eval();
        need(retired[j],"HOST READY did not retire exact owned result");
    }
    bool under_stall() const {
        return pending[0] && pending[0]->event==WriteA && !pay_a && !ack[WriteA] &&
            bit(d.native_req_valid,0) && !bit(d.native_req_ready,0) &&
            !bit(d.native_req_write,0) && d.native_req_beat[0]==(physical[B]>>2);
    }
    bool owing(unsigned lane,Event x) const {return pending[lane] && pending[lane]->event==x;}
    bool allowed(Event x) const {
        return (x!=WriteA||pay_a) && (x!=OldC||pay_c_read) && (x!=WriteC||pay_c_write);
    }
    const Data& payload(Event x) const {
        if(x==WriteQ||x==ReadQ) return replacement;
        return data[job[wire[x].owner].image];
    }
    const Code& code_for_write(Event x) const {
        return x==WriteQ?newcode:good[job[wire[x].owner].image];
    }
    void drive_phy() {
        d.phy_cmd_ready=15; d.phy_cpl_valid=d.phy_cpl_write=d.phy_cpl_error=0;
        for(unsigned l=0;l<lanes;++l) {
            if(!pending[l] || !allowed(pending[l]->event) || now<pending[l]->earliest) continue;
            const auto& e=*pending[l];
            d.phy_cpl_valid|=1u<<l; if(wire[e.event].write) d.phy_cpl_write|=1u<<l;
            d.phy_cpl_token[l]=e.token; pack(d.phy_cpl_rcode[l],wire[e.event].write?Code{}:e.code);
        }
    }
    void public_pins() {
        for(unsigned c=0;c<clients;++c) {
            auto &h=host[c]; const bool valid=bit(d.rsp_valid,c);
            if(h.held) need(valid,"withdrew a backpressured host result");
            h.held=valid && !bit(d.rsp_ready,c);
            if(!valid) continue;
            need(h.live.has_value(),"unowned host response");
            const auto j=*h.live; const auto &r=job[j];
            need(done[terminal[j]] && !retired[j] && d.rsp_tag[c]==r.tag && d.rsp_op[c]==r.op &&
                 bit(d.rsp_corrected,c)==r.corrected && bit(d.rsp_error,c)==r.error,
                 "host status, tag, op or native terminal debt is wrong");
            need(unpack<64>(d.rsp_data[c])==(r.op==read_op&&!r.error?payload(terminal[j]):Data{}),
                 "host read data differs or unsuccessful/write/scrub response leaked data");
            if(h.held) ++held_host;
            if(bit(d.rsp_ready,c)) {
                if(j==PeerRead||j==PeerWrite||j==Bad||j==CheckWrite) {
                    need(under_stall(),"peer receipt did not retire during actual stalled lane0 native offering and owed repair");
                    ++peer_retired;
                }
                retired[j]=true; h.live.reset(); ++retires;
            }
        }
    }
    void guard_pins() {
        for(unsigned l=0;l<lanes;++l) {
            const auto mask=d.guard_fire[l];
            need(!(mask&(mask-1)),"one lane guard admitted multiple owners");
            for(unsigned c=0;c<clients;++c) if(bit(mask,c)) {
                need(host[c].live.has_value(),"route to guard has no accepted owner");
                const auto j=*host[c].live; const auto &r=job[j];
                need(!guarded[j] && (physical[r.image]&3)==l && d.guard_beat[l][c]==(physical[r.image]>>2)
                      && d.guard_tag[l][c]==r.tag && d.guard_op[l][c]==r.op,
                      "guard did not accept exact lane, offset, tag and original opcode");
                guarded[j]=true; ++admissions;
            }
        }
    }
    void native_pins() {
        for(unsigned l=0;l<lanes;++l) {
            if(bit(d.native_req_valid,l)) {
                need(next[l]<lengths[l],"unexpected native work or implicit plain-read rewrite");
                const auto x=order[l][next[l]]; const auto &t=wire[x]; const auto &r=job[t.owner];
                need(guarded[t.owner] && bit(d.native_req_write,l)==t.write && d.native_req_beat[l]==(physical[r.image]>>2) &&
                     unpack<64>(d.native_req_data[l])==(t.write?payload(x):Data{}),
                     "genuine native offer is not the next guard-owned direction, local address or write payload");
                if(x==ReadC) need(done[WriteC],"same-address younger READ offered before actual old native WRITE terminal");
                if(x==WriteA||x==WriteC) need(done[x==WriteA?OldA:OldC],"repair offer preceded genuine corrected READ terminal");
                if(bit(d.native_req_ready,l)) {
                    need(!native[l],"serialized codeword lane overbooked an unpaid native operation");
                    native[l]=Debt{x,d.native_req_tag[l]}; ++next[l];
                }
            }
            if(bit(d.native_rsp_valid,l)) {
                need(bit(d.native_rsp_ready,l) && native[l].has_value(),"native return without matching accepted lane operation");
                const auto n=*native[l]; const auto x=n.event; const auto &t=wire[x];
                need(ack[x]&&!done[x]&&d.native_rsp_tag[l]==n.tag && bit(d.native_rsp_write,l)==t.write &&
                     bit(d.native_rsp_corrected,l)==t.corrected && bit(d.native_rsp_error,l)==t.error,
                     "raw lane terminal did not echo the genuine paid native operation or codec status");
                need(unpack<64>(d.native_rsp_data[l])==(!t.write&&!t.error?payload(x):Data{}),
                     "native RS decoded the wrong data or failed to zero a failed/write return");
                done[x]=true; native[l].reset(); ++native_ends;
            }
        }
    }
    void phy_pins() {
        for(unsigned l=0;l<lanes;++l) {
            if(bit(d.phy_cmd_valid&d.phy_cmd_ready,l)) {
                const unsigned op=d.phy_cmd_op[l];
                need(op<=4,"unrecognized command from lane scheduler");
                if(op==4) {
                    if(bad_epoch) ++refresh_closed[l];
                    if(l!=0 && under_stall()) ++refresh_under_stall[l];
                }
                if(op==2||op==3) {
                    need(d.media_open && native[l].has_value() && !pending[l],
                         "data CAS while unmounted, without accepted native owner, or with unpaid earlier CAS");
                    const auto x=native[l]->event; const auto &t=wire[x]; const Image i=job[t.owner].image;
                    const unsigned local=physical[i]>>2;
                    need(!cas[x] && (op==3)==t.write && d.phy_cmd_row[l]==(local>>9) &&
                         d.phy_cmd_bank[l]==((local>>6)&7) && d.phy_cmd_col[l]==(local&63),
                         "actual bank/row/column/direction did not target its exact physical image");
                    const auto issued=unpack<72>(d.phy_cmd_wcode[l]);
                    if(t.write) need(issued==code_for_write(x),"issued full 72-byte RS WRITE differs from independent parity oracle");
                    else need(issued==Code{},"non-WRITE CAS exposed a write codeword");
                    if(x==WriteA||x==WriteC) need(disk[i]==initial[i] && disk[i]!=issued,
                                                   "repair bytes already changed before a matched physical WRITE return");
                    if(x==ReadQ) need(ack[WriteQ] && disk[Q]==newcode,"readback was not backed by a paid peer WRITE");
                    if(x==ReadC) need(done[WriteC] && disk[C]==good[C],"same-beat read missed the actual paid repair");
                    if(x==ReadP||x==WriteQ||x==BadU||x==ReadQ)
                        need(under_stall(),"peer data CAS did not overlap the real independent blocked lane");
                    cas[x]=true; if(t.write) ++cas_writes; else ++cas_reads;
                    pending[l]=Echo{x,d.phy_cmd_token[l],now+3,t.write?issued:disk[i]};
                }
            }
            if(bit(d.phy_cpl_valid,l)) {
                need(bit(d.phy_cpl_ready,l) && pending[l].has_value(),"observed modeled PHY return without ownership");
                const auto p=*pending[l]; const auto x=p.event; const Image i=job[wire[x].owner].image;
                need(cas[x]&&!ack[x]&&allowed(x)&&d.phy_cpl_token[l]==p.token &&
                     bit(d.phy_cpl_write,l)==wire[x].write && !bit(d.phy_cpl_error,l) &&
                     unpack<72>(d.phy_cpl_rcode[l])==(wire[x].write?Code{}:disk[i]),
                     "wrong direction/token/data attempted to pay a physical CAS");
                if(wire[x].write) {
                    need(p.code==code_for_write(x),"accepted physical write lost its issued complete codeword");
                    disk[i]=p.code; if(x==WriteA||x==WriteC) ++repairs;
                }
                ack[x]=true; ++raw_acks; pending[l].reset();
            }
        }
    }
    void tick() {
        need(now<8500,"bounded fixture timeout");
        d.clk=0; drive_phy(); d.eval();
        need(d.storage_format==1 && !d.refresh_overdue && !d.phy_protocol_fault &&
             !d.guard_protocol_fault && !d.lane_guard_protocol_fault && !d.router_protocol_fault,
             "storage format changed or a healthy native path faulted");
        if(!d.media_open)
            need(!d.req_ready&&!d.rsp_valid&&!d.native_req_valid, "unmounted path leaked new ingress or native traffic");
        if(bad_epoch) need(d.media_format_fault&&!d.media_open&&!d.media_format_ready,
                           "bad trusted declaration did not remain rejected until coordinated reset");
        if(d.media_format_valid&&d.media_format_ready) ++mount_count;
        const unsigned take_req=d.req_valid & d.req_ready;
        if(under_stall()) {
            need(guarded[Waiting] && !done[WriteA] && !cas[ReadB] && disk[A]==initial[A] && !visible(Recover),
                 "younger independent lane0 request or old repair completed without genuine matching WR acknowledgement");
            ++blocked_distinct;
        }
        if(guarded[Follower] && owing(0,OldC) && !pay_c_read) {
            need(!d.native_req_valid && !visible(Follower),"same-beat-only waiter offered before old corrected read paid");
            ++fence_read_hold;
        }
        if(guarded[Follower] && owing(0,WriteC) && !pay_c_write) {
            need(!bit(d.native_req_valid,0) && !visible(Fence) && !visible(Follower) && disk[C]==initial[C],
                 "same-beat-only waiter offered while its sole older repair WRITE still unpaid");
            ++fence_write_hold;
        }
        public_pins(); guard_pins(); native_pins(); phy_pins();
        d.clk=1; d.eval(); ++now; d.clk=0;
        for(unsigned c=0;c<clients;++c) if(bit(take_req,c)) {
            auto &h=host[c];
            need(h.offer&&!h.live&&!accepted[*h.offer],"host acceptance lacks distinct offered owner");
            accepted[*h.offer]=true; h.live=h.offer; h.offer.reset(); d.req_valid&=~(1u<<c); ++accepts;
        }
        d.eval();
    }
    void seed() {
        Data known{};
        for(unsigned i=0;i<64;++i) known[i]=Byte(i);
        // Independently published golden for wire data 00..3f. This pins
        // symbol orientation, parity placement, and both interleaves.
        const std::array<Byte,8> parity{0xa9,0xdc,0x83,0xc2,0x20,0x87,0x5d,0x8b};
        const auto anchored=encode(known);
        need(std::equal(parity.begin(),parity.end(),anchored.begin()+64),"independent RS oracle disagrees with known codeword");
        for(unsigned i=0;i<Images;++i) {
            data[i]=pattern(5+i); good[i]=encode(data[i]); disk[i]=good[i];
            for(unsigned j=0;j<i;++j) need(good[i]!=good[j]&&physical[i]!=physical[j],"non-distinct modeled backing");
        }
        // A, C: one bad symbol in each alternating logical interleave.
        // P: one bad data symbol, its ordinary READ must never rewrite.
        // U: two bad data symbols in the even interleave, model must reject.
        disk[A][0]^=0xa1; disk[A][1]^=0x13; disk[C][10]^=0x14; disk[C][65]^=0x61;
        disk[P][17]^=0x7e; disk[U][0]^=4; disk[U][10]^=1;
        initial=disk;
    }
    void format_cases() {
        reset();
        phase="closed rejected-format epoch";
        d.req_valid=1u<<4;
        d.req_op[4]=read_op; d.req_beat[4]=physical[U]; d.req_tag[4]=0xae;
        for(unsigned i=0;i<4;++i) tick();
        d.media_format=0; d.media_format_valid=1; tick(); bad_epoch=true;
        d.media_format=1; // An unaccepted second declaration must not remount.
        wait([&]{return *std::min_element(refresh_closed.begin(),refresh_closed.end())>0;},
             "a healthy lane failed to refresh while data was closed on format mismatch");
        need(mount_count==1&&!accepts&&!cas_reads&&!cas_writes&&disk==initial,
             "sticky format rejection consumed a host request or disturbed stored bytes");
        bad_epoch=false; reset();
        phase="accepted fixed-RS format";
        d.media_format_valid=1; d.media_format=1; tick();
        d.media_format=0; // A later rejected update does not change this OPEN.
        for(unsigned n=0;n<4;++n) {
            need(d.media_open && !d.media_format_fault && !d.media_format_ready,"OPEN must be a registered one-shot format result");
            tick();
        }
        d.media_format_valid=0; need(mount_count==2,"format handshake repeated after OPEN or REJECTED");
    }
    void independent_lanes() {
        phase="old lane0 repair with a distinct queued native offer";
        offer(Recover);
        wait([&]{return owing(0,WriteA);},"first corrected SCRUB did not generate an actual repair WRITE CAS");
        offer(Waiting);
        wait([&]{return under_stall();},"distinct lane0 request did not reach a genuinely occupied native channel");
        phase="peer data, receipts and accepted refresh during lane0 WR debt";
        offer(PeerRead); offer(PeerWrite); offer(Bad);
        wait([&]{return visible(PeerRead)&&visible(PeerWrite)&&visible(Bad);},
             "peer corrected READ, full WRITE or typed uncorrectable result failed to progress");
        take(PeerRead); take(PeerWrite); take(Bad);
        offer(CheckWrite); wait([&]{return visible(CheckWrite);},"independent stored WRITE readback did not complete");
        take(CheckWrite);
        wait([&]{return refresh_under_stall[1]&&refresh_under_stall[2]&&refresh_under_stall[3];},
             "accepted peer refresh missing while lane0's actual native offer was held");
        need(peer_retired==4 && blocked_distinct>=6 && disk[P]==initial[P] && disk[U]==initial[U] &&
             !visible(Waiting) && native[0] && native[0]->event==WriteA,
             "healthy peer work did not overlap ownership or plain correction and UE changed storage");
        pay_a=true;
        wait([&]{return visible(Recover)&&visible(Waiting);},"releasing true ACK failed to drain both distinct lane0 owners");
        take(Waiting); take(Recover);
    }
    void same_beat() {
        phase="isolated same-address guard reservation";
        offer(Fence);
        wait([&]{return owing(0,OldC);},"second SCRUB did not issue real old media READ");
        offer(Follower);
        wait([&]{return guarded[Follower];},"same-address younger reader did not actually pass the lane guard admission");
        for(unsigned n=0;n<12;++n) tick();
        pay_c_read=true;
        wait([&]{return owing(0,WriteC);},"second correction failed to issue its actual full repair WRITE");
        for(unsigned n=0;n<12;++n) tick();
        need(fence_read_hold>=12 && fence_write_hold>=12 && !cas[ReadC] && !done[WriteC],
             "same-beat-only writer and queued reader lacks independent pre-terminal hold samples");
        pay_c_write=true;
        wait([&]{return visible(Fence)&&visible(Follower);},
             "matching old WRITE terminal failed to enable actual clean readback while old host receipt held");
        for(unsigned n=0;n<7;++n) tick();
        take(Follower); take(Fence);
    }
public:
    void run() {
        seed(); format_cases(); independent_lanes(); same_beat();
        for(unsigned n=0;n<8;++n) tick();
        need(next==lengths && accepts==Jobs && admissions==Jobs && retires==Jobs && raw_acks==Events &&
             native_ends==Events && cas_reads==7 && cas_writes==3 && repairs==2 && !d.rsp_valid,
             "host, real guard, native, or media count did not close exactly");
        for(unsigned x=0;x<Events;++x) need(cas[x]&&ack[x]&&done[x],"unpaid physical/native event at end");
        for(unsigned j=0;j<Jobs;++j) need(accepted[j]&&guarded[j]&&retired[j],"unretired host request at end");
        for(unsigned l=0;l<lanes;++l) need(!native[l]&&!pending[l],"native/PHY debt after final drain");
        for(unsigned i=0;i<Images;++i)
            need(disk[i]==(i==A||i==C?good[i]:(i==Q?newcode:initial[i])),
                 "final mutable 72-byte store differs from independently specified result");
        std::cout<<"PASS hbm3e_banked_guarded_rs_codeword_top checks="<<checks<<" cycles="<<now
            <<" mounts="<<mount_count<<" accepted="<<accepts<<" guard_admitted="<<admissions<<" retired="<<retires
            <<" native_returns="<<native_ends<<" phy_reads="<<cas_reads<<" phy_writes="<<cas_writes
            <<" phy_returns="<<raw_acks<<" repair_acks="<<repairs<<" peer_retired_stalled="<<peer_retired
            <<" blocked_distinct="<<blocked_distinct<<" fence_read_hold="<<fence_read_hold
            <<" fence_write_hold="<<fence_write_hold<<" held_responses="<<held_host
            <<" closed_refs="<<refresh_closed[0]+refresh_closed[1]+refresh_closed[2]+refresh_closed[3]
            <<" peer1_refs_stalled="<<refresh_under_stall[1]<<" peer2_refs_stalled="<<refresh_under_stall[2]
            <<" peer3_refs_stalled="<<refresh_under_stall[3]<<" corrected_plain="<<unsigned(done[ReadP]&&retired[PeerRead])
            <<" typed_ue="<<unsigned(done[BadU]&&retired[Bad])<<'\n';
        d.final();
    }
};
} // namespace
int main(int argc,char** argv) {
    Verilated::commandArgs(argc,argv);
    try { Bench b; b.run(); return 0; }
    catch(const std::exception& ex) {
        std::cerr<<"FAIL hbm3e_banked_guarded_rs_codeword_top "<<ex.what()<<'\n'; return 1;
    }
}
