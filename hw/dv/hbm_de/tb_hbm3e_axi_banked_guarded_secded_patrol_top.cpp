// SPDX-License-Identifier: Apache-2.0
// This harness samples accepted pins on the rising edge. PHY returns spend
// real CAS debt, guard returns spend real native debt, and only AXI R
// transfers release read credits. Those are deliberately separate ledgers.
#include "Vtb_hbm3e_axi_banked_guarded_secded_patrol_top.h"
#include <verilated.h>

#include <array>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using Addr=std::uint64_t;
using Byte=std::uint8_t;
using Beat=std::array<Byte,64>;
using Code=std::array<Byte,72>;
constexpr unsigned lanes=4, reader=1, writer=0, patrol=2;
constexpr Addr aperture=Addr{1}<<32;
constexpr Addr base=0x80004000ULL, y_addr=0xa21364c0ULL, last_addr=aperture-64;
constexpr unsigned local_start=(base>>8)<<6, local_end=local_start+64, patrol_tag=0xa6;
constexpr std::uint64_t patch_mask=0x8140002080030201ULL;
constexpr unsigned okay=0, slverr=2, decerr=3, read=0, write=1, scrub=2;
enum Image { X, P, Q, R, Y, Top, Images };
constexpr std::array<Addr,Images> address{base,base+64,base+128,base+192,y_addr,last_addr};
constexpr unsigned lane(Image i) {return (address[i]>>6)&3;}
constexpr unsigned local(Image i) {return address[i]>>8;}
constexpr bool bit(std::uint64_t m,unsigned i) {return (m>>i)&1;}
static_assert(lane(X)==0 && lane(P)==1 && lane(Q)==2 && lane(R)==3 && lane(Y)==3 && lane(Top)==3);
static_assert(local(Top)==0xffffff && local_start==0x20001000 && patch_mask && patch_mask!=~std::uint64_t(0));
enum RDJob { Burst, PostB, Upper, CrossR, OutsideR, PageR, Reads };
enum WRJob { Patch, UpperPut, CrossW, OutsideW, PageW, Writes };
struct Tx {Addr addr; unsigned id, count, status;};
constexpr std::array<Tx,Reads> rtx{{
    {base,0x93,4,okay},{y_addr,0x47,1,okay},{last_addr,0xfe,1,okay},
    {last_addr,0x11,2,decerr},{aperture,0x29,1,decerr},{0x80004fc0,0xb2,2,slverr}
}};
constexpr std::array<Tx,Writes> wtx{{
    {y_addr,0x35,1,okay},{last_addr,0xe8,1,okay},
    {last_addr,0x54,2,decerr},{aperture,0x73,1,decerr},{0x80004fc0,0xf1,2,slverr}
}};
enum Event { ScrubRD, RepairWR, XRead, PRead, QRead, RRead, YOld, YWR, YRead, TopWR, TopRead, Events };
struct Media {Image image; bool wr, corrected;};
constexpr std::array<Media,Events> media{{
    {X,false,true},{X,true,false},{X,false,false},{P,false,false},{Q,false,false},
    {R,false,false},{Y,false,false},{Y,true,false},{Y,false,false},{Top,true,false},{Top,false,false}
}};
constexpr std::array<Event,6> read_cas{XRead,PRead,QRead,RRead,YRead,TopRead};
constexpr std::array<std::array<Event,6>,lanes> lane_order{{
    {ScrubRD,RepairWR,XRead},{PRead},{QRead},{YOld,YWR,RRead,YRead,TopWR,TopRead}
}};
constexpr std::array<unsigned,lanes> lane_len{3,1,1,6};
enum Command : unsigned { Act, Pre, Rd, Wr, Ref };

template<class Wide,std::size_t N>
void pack(Wide& out,const std::array<Byte,N>& data) {
    static_assert(N%4==0);
    for(unsigned i=0;i<N;i+=4)
        out[i/4]=std::uint32_t(data[i]) | (std::uint32_t(data[i+1])<<8)
                | (std::uint32_t(data[i+2])<<16) | (std::uint32_t(data[i+3])<<24);
}
template<std::size_t N,class Wide>
std::array<Byte,N> unpack(const Wide& in) {
    std::array<Byte,N> data{};
    for(unsigned i=0;i<N;++i) data[i]=Byte(in[i/4]>>(8*(i%4)));
    return data;
}
Beat pattern(unsigned seed) {
    Beat d{};
    for(unsigned i=0;i<d.size();++i) d[i]=Byte((seed+0x57*i)^(i*i+3*(i>>2)));
    return d;
}
// Independent extended Hamming reference: data in non-power-of-two
// positions, seven even check rows, and even parity over all 72 bits.
Code encode(const Beat& data) {
    Code out{};
    for(unsigned w=0;w<8;++w) {
        std::array<unsigned,73> b{};
        unsigned from=0;
        for(unsigned i=1;i<=71;++i) if(i&(i-1)) {
            b[i]=bit(data[8*w+from/8],from%8); ++from;
        }
        for(unsigned p=1;p<=64;p<<=1)
            for(unsigned i=1;i<=71;++i) if(i!=p&&(i&p)) b[p]^=b[i];
        for(unsigned i=1;i<=71;++i) b[72]^=b[i];
        for(unsigned i=0;i<72;++i) out[9*w+i/8]|=Byte(b[i+1]<<(i%8));
    }
    return out;
}

struct Ticket {
    std::optional<unsigned> tag;
    bool guard=false, paid=false;
};
struct ReadState {
    bool opened=false;
    std::array<Ticket,4> ticket{};
    unsigned issued=0, returned=0;
};
struct WriteState {
    bool opened=false, b_paid=false;
    unsigned w_paid=0;
    Ticket ticket;
};
struct Flight {
    Event kind;
    unsigned tag;
    std::optional<unsigned> token;
    unsigned due=0;
    bool phy_paid=false;
    Code bytes{};
};

class Bench {
    Vtb_hbm3e_axi_banked_guarded_secded_patrol_top d;
    std::array<Beat,Images> payload{};
    std::array<Code,Images> clean{}, backing{}, initial{};
    Beat patch{}, merged{}, top_data=pattern(0xeb);
    Code merged_code{}, top_code=encode(top_data);
    std::array<ReadState,Reads> rs{};
    std::array<WriteState,Writes> ws{};
    std::optional<RDJob> ar_offer, active_r;
    std::optional<WRJob> aw_offer, active_w;
    std::array<std::optional<Flight>,lanes> live{};
    std::array<std::array<std::optional<unsigned>,8>,lanes> rows{};
    std::array<unsigned,lanes> cursor{}, peer_refs{};
    std::array<bool,Events> cas{}, phy_paid{}, terminal{};
    std::optional<std::array<unsigned,10>> held_patrol;
    std::optional<unsigned> scrub_tag;
    bool patrol_opened=false, patrol_raw_paid=false, patrol_retired=false;
    bool release_repair=false, release_y=false, held_r=false, held_b=false;
    unsigned cycle=0,checks=0,ar_total=0,r_total=0,aw_total=0,w_total=0,b_total=0;
    unsigned lower_r=0, lower_w=0, guard_admits=0, native_terms=0, rd=0, wr=0, phy_terms=0;
    unsigned younger_before_repair=0, b_before_repair=0, queued_x=0, full_credit=0;
    unsigned held_head=0, held_ar=0, held_pat=0, held_y=0, rejected_r=0, rejected_b=0;
    const char* phase="reset";

    void need(bool ok,const char* why) {
        ++checks;
        if(!ok) throw std::runtime_error(std::string(phase)+": "+why+" at cycle "+std::to_string(cycle));
    }
    template<class P> void until(P done,const char* why) {
        for(unsigned n=0;n<900&&!done();++n) tick();
        need(done(),why);
    }
    bool owed(Event x) const {
        const auto &f=live[lane(media[x].image)];
        return f && f->kind==x && f->token && !f->phy_paid;
    }
    bool repair_held() const {return owed(RepairWR) && !release_repair;}
    const Beat& value(Event x) const {
        if(x==YWR||x==YRead) return merged;
        if(x==TopWR||x==TopRead) return top_data;
        return payload[media[x].image];
    }
    const Code& write_code(Event x) const {
        return x==YWR?merged_code:(x==TopWR?top_code:clean[X]);
    }
    const Beat& wdata(WRJob j) const {return j==UpperPut?top_data:patch;}
    static std::uint64_t strobe(WRJob j) {return j==Patch?patch_mask:~std::uint64_t(0);}
    static Event read_event(RDJob j,unsigned i) {
        return j==Burst?read_cas[i]:(j==PostB?YRead:TopRead);
    }
    static Event write_event(WRJob j) {return j==Patch?YWR:TopWR;}

    void seed() {
        for(unsigned i=0;i<Images;++i) {
            payload[i]=pattern(0x17+19*i); clean[i]=encode(payload[i]); backing[i]=clean[i];
            for(unsigned j=0;j<i;++j) need(clean[i]!=clean[j],"test reused backing data across physical stripes");
        }
        // Flip one actual stored data-position bit, not a return-side bypass.
        backing[X][19]^=0x08; initial=backing;
        for(unsigned i=0;i<64;++i) {
            patch[i]=payload[Y][i]^Byte(1+(19*i)%255);
            merged[i]=bit(patch_mask,i)?patch[i]:payload[Y][i];
            need((merged[i]!=payload[Y][i])==bit(patch_mask,i),"weak masked-write evidence");
        }
        merged_code=encode(merged);
        need(backing[X]!=clean[X]&&backing[Y]!=merged_code&&backing[Top]!=top_code,"degenerate physical fixtures");
    }
    void reset() {
        d.clk=0; d.reset=1;
        d.s_awvalid=d.s_wvalid=d.s_bready=d.s_arvalid=d.s_rready=0;
        d.s_awaddr=d.s_araddr=0; d.s_awid=d.s_arid=0; d.s_awlen=d.s_arlen=0;
        d.s_awsize=d.s_arsize=6; d.s_awburst=d.s_arburst=1; d.s_awlock=d.s_arlock=0;
        d.s_wstrb=0; d.s_wlast=0; pack(d.s_wdata,Beat{});
        d.foreground_busy_hint=d.patrol_run_valid=d.patrol_ctrl_valid=d.patrol_rsp_ready=0;
        d.phy_cmd_ready=0; d.phy_cpl_valid=d.phy_cpl_error=0;
        for(unsigned l=0;l<lanes;++l) {
            d.patrol_run_tag[l]=d.patrol_ctrl_tag[l]=d.patrol_ctrl_op[l]=0;
            d.patrol_run_start_addr[l]=d.patrol_run_end_addr[l]=0;
            d.patrol_run_max_attempts[l]=d.patrol_run_max_cycles[l]=d.patrol_run_gap_cycles[l]=0;
            d.phy_cpl_token[l]=0; pack(d.phy_cpl_rcode[l],Code{});
        }
        for(unsigned n=0;n<3;++n) {d.eval(); d.clk=1; d.eval(); d.clk=0;}
        d.reset=0; d.eval();
        need(d.axi_read_drained&&d.s_arready&&d.s_awready&&!d.s_rvalid&&!d.s_bvalid,"independent directions did not reset empty");
    }
    void launch(RDJob j) {
        need(!ar_offer&&!rs[j].opened,"reused AR offer or identity");
        const auto &v=rtx[j];
        ar_offer=j; d.s_arvalid=1; d.s_araddr=v.addr; d.s_arid=v.id; d.s_arlen=v.count-1;
    }
    void launch(WRJob j) {
        need(!aw_offer&&!active_w&&!ws[j].opened,"reused AW offer or identity");
        const auto &v=wtx[j];
        aw_offer=j; d.s_awvalid=1; d.s_awaddr=v.addr; d.s_awid=v.id; d.s_awlen=v.count-1;
        until([&]{return active_w==j;},"AW did not enter the real writer");
        for(unsigned i=0;i<v.count;++i) {
            d.s_wvalid=1; d.s_wlast=i+1==v.count; d.s_wstrb=strobe(j); pack(d.s_wdata,wdata(j));
            until([&]{return ws[j].w_paid>i;},"declared W beat did not drain");
            d.s_wvalid=0;
        }
    }
    void take_R(RDJob j) {
        need(active_r==j,"test lost AXI read ownership before draining");
        for(unsigned i=0;i<rtx[j].count;++i) {
            until([&]{return d.s_rvalid;},"missing ordered R beat");
            d.s_rready=1; tick(); d.s_rready=0;
            need(rs[j].returned==i+1,"R READY failed to retire exactly one beat");
        }
        need(!active_r&&d.axi_read_drained,"read drain asserted late or retained a consumed credit");
    }
    void take_B(WRJob j) {
        until([&]{return d.s_bvalid;},"B not published after exact write payment/drain");
        d.s_bready=1; tick(); d.s_bready=0;
        need(ws[j].b_paid,"BREADY did not take the held response");
    }

    void check_public_results() {
        if(held_r) need(d.s_rvalid,"backpressured RVALID was withdrawn");
        if(held_b) need(d.s_bvalid,"backpressured BVALID was withdrawn");
        held_r=d.s_rvalid&&!d.s_rready; held_b=d.s_bvalid&&!d.s_bready;
        if(d.s_rvalid) {
            need(active_r.has_value(),"unowned AXI R offer");
            const auto j=*active_r; auto &s=rs[j]; const auto &t=rtx[j];
            need(s.returned<t.count,"too many AXI R results");
            const auto i=s.returned; const bool legal=t.status==okay;
            need(d.s_rid==t.id&&bool(d.s_rlast)==(i+1==t.count)&&d.s_rresp==t.status&&
                 unpack<64>(d.s_rdata)==(legal?value(read_event(j,i)):Beat{}),
                 "R order, payload, ID, RLAST or local error shape changed");
            if(legal)
                need(s.ticket[i].paid&&terminal[read_event(j,i)],"R was published before its real ordered guard/native terminal");
            if(j==Burst&&i==0&&held_r) {
                need(s.issued==2&&s.ticket[1].paid,"head backpressure did not retain both occupied read credits");
                ++held_head;
            }
            if(d.s_rready) {
                ++s.returned; ++r_total;
                if(!legal) ++rejected_r;
                if(s.returned==t.count) active_r.reset();
            }
        }
        if(d.s_bvalid) {
            need(active_w.has_value(),"unowned AXI B offer");
            const auto j=*active_w; auto &s=ws[j]; const auto &t=wtx[j];
            need(d.s_bid==t.id&&d.s_bresp==t.status&&s.w_paid==t.count&&!s.b_paid,
                 "B ID/status/declared W drain or ownership changed");
            if(t.status==okay)
                need(s.ticket.paid&&terminal[write_event(j)],"successful B was published before exact native WRITE terminal");
            if(d.s_bready) {
                if(j==Patch) {need(repair_held(),"independent B drained after the repair, not during real debt"); ++b_before_repair;}
                if(t.status!=okay) ++rejected_b;
                ++b_total; s.b_paid=true; active_w.reset();
            }
        }
    }

    void check_adapter() {
        if(bit(d.bridge_req_valid,reader)) {
            need(active_r&&rtx[*active_r].status==okay,"rejected AR emitted a native demand offer");
            auto &s=rs[*active_r]; const auto &t=rtx[*active_r];
            need(s.issued<t.count&&s.issued-s.returned<2,"third live adapter read before actual ordered host R handshake");
            need(d.bridge_req_op[reader]==read && d.bridge_req_beat[reader]==(t.addr>>6)+s.issued &&
                 d.bridge_req_strobe[reader]==0 && unpack<64>(d.bridge_req_data[reader])==Beat{},
                 "reader offered the wrong beat, opcode or nonzero write fields");
            if(bit(d.bridge_req_fire,reader)) {
                auto &q=s.ticket[s.issued];
                q.tag=unsigned(d.bridge_req_tag[reader]);
                for(unsigned i=s.returned;i<s.issued;++i)
                    need(q.tag!=s.ticket[i].tag,"adapter aliased two live read tags");
                ++s.issued; ++lower_r;
            }
        }
        if(bit(d.bridge_req_valid,writer)) {
            need(active_w&&wtx[*active_w].status==okay,"rejected AW/W emitted a native demand offer");
            auto &s=ws[*active_w];
            need(s.w_paid==1&&!s.ticket.tag&&d.bridge_req_op[writer]==write &&
                 d.bridge_req_beat[writer]==(wtx[*active_w].addr>>6) && d.bridge_req_strobe[writer]==strobe(*active_w) &&
                 unpack<64>(d.bridge_req_data[writer])==wdata(*active_w),"write offer lost captured WSTRB, WDATA or address");
            if(bit(d.bridge_req_fire,writer)) {s.ticket.tag=unsigned(d.bridge_req_tag[writer]); ++lower_w;}
        }
        if(bit(d.bridge_rsp_fire,reader)) {
            need(active_r.has_value(),"unowned real guard result at reader");
            const auto j=*active_r; auto &s=rs[j];
            unsigned i=s.returned;
            while(i<s.issued&&s.ticket[i].tag!=unsigned(d.bridge_rsp_tag[reader])) ++i;
            need(i<s.issued&&s.ticket[i].guard&&!s.ticket[i].paid&&terminal[read_event(j,i)] &&
                 d.bridge_rsp_op[reader]==read && !bit(d.bridge_rsp_error|d.bridge_rsp_corrected,reader) &&
                 unpack<64>(d.bridge_rsp_data[reader])==value(read_event(j,i)),
                 "read adapter got a foreign, premature, incorrect or still-corrupt guard result");
            if(j==Burst&&i==1) {
                need(repair_held()&&!terminal[XRead]&&!d.s_rvalid&&s.issued==2,
                     "younger physical result did not return while older beat remained owed");
                ++younger_before_repair;
            }
            s.ticket[i].paid=true;
        }
        if(bit(d.bridge_rsp_fire,writer)) {
            need(active_w.has_value(),"unowned guard result at writer");
            const auto j=*active_w; auto &s=ws[j];
            need(s.ticket.tag==unsigned(d.bridge_rsp_tag[writer])&&s.ticket.guard&&!s.ticket.paid&&terminal[write_event(j)] &&
                 d.bridge_rsp_op[writer]==write && !bit(d.bridge_rsp_error|d.bridge_rsp_corrected,writer) &&
                 unpack<64>(d.bridge_rsp_data[writer])==Beat{},"incorrect guarded native result to sole writer");
            s.ticket.paid=true;
        }
    }
    void check_admissions() {
        for(unsigned l=0;l<lanes;++l) {
            const unsigned mask=d.lane_guard_fire[l];
            need(!(mask&(mask-1)),"multiple admissions on one actual lane guard edge");
            for(unsigned c=0;c<6;++c) if(bit(mask,c)) {
                const unsigned b=d.lane_guard_beat[l][c], op=d.lane_guard_op[l][c], tag=d.lane_guard_tag[l][c];
                if(c==reader) {
                    need(active_r.has_value(),"lane accepted an unowned read");
                    const auto j=*active_r; auto &s=rs[j];
                    unsigned i=s.returned;
                    while(i<s.issued&&s.ticket[i].tag!=tag) ++i;
                    need(i<s.issued&&!s.ticket[i].guard&&op==read,"lane read did not match one owed adapter tag");
                    const auto x=read_event(j,i);
                    need(l==lane(media[x].image)&&b==local(media[x].image),"lane guard lost the decoded read stripe or local word");
                    if(x==XRead) need(repair_held()&&!terminal[RepairWR],"same-beat AR did not really admit during old repair");
                    s.ticket[i].guard=true;
                } else if(c==writer) {
                    need(active_w.has_value(),"lane accepted an unowned write");
                    const auto j=*active_w; auto &s=ws[j]; const auto i=media[write_event(j)].image;
                    need(s.ticket.tag==tag&&!s.ticket.guard&&op==write&&l==lane(i)&&b==local(i),
                         "lane guard lost the captured write owner or decoded byte address");
                    s.ticket.guard=true;
                } else {
                    need(c==patrol&&l==0&&patrol_opened&&!scrub_tag&&op==scrub&&b==local(X),
                         "unsolicited patrol ingress or wrong normalized stripe");
                    scrub_tag=tag;
                }
                ++guard_admits;
            }
        }
    }
    bool guard_owns(Event x) const {
        switch(x) {
            case ScrubRD: return scrub_tag.has_value();
            case RepairWR: return scrub_tag && terminal[ScrubRD];
            case XRead: return rs[Burst].ticket[0].guard && terminal[RepairWR];
            case PRead: return rs[Burst].ticket[1].guard;
            case QRead: return rs[Burst].ticket[2].guard && rs[Burst].returned>=1;
            case RRead: return rs[Burst].ticket[3].guard && rs[Burst].returned>=2;
            case YOld: return ws[Patch].ticket.guard;
            case YWR: return ws[Patch].ticket.guard && terminal[YOld];
            case YRead: return rs[PostB].ticket[0].guard && ws[Patch].b_paid && rs[Burst].returned==4;
            case TopWR: return ws[UpperPut].ticket.guard;
            case TopRead: return rs[Upper].ticket[0].guard && ws[UpperPut].b_paid;
            default: return false;
        }
    }
    void check_native() {
        for(unsigned l=0;l<lanes;++l) {
            if(bit(d.lane_native_req_valid,l)) {
                need(cursor[l]<lane_len[l],"unsolicited or duplicated native offer");
                const auto x=lane_order[l][cursor[l]]; const auto &m=media[x];
                need(guard_owns(x),"native offer lacked exact owned guard admission or preceded old matching repair terminal");
                need(d.lane_native_req_beat[l]==local(m.image) && bit(d.lane_native_req_write,l)==m.wr &&
                     unpack<64>(d.lane_native_req_data[l])==(m.wr?value(x):Beat{}),
                     "native offer address, direction or repaired/merged bytes differed");
                if(bit(d.lane_native_req_ready,l)) {
                    need(!live[l],"one-slot PHY lane accepted two live native owners");
                    live[l]=Flight{x,unsigned(d.lane_native_req_tag[l]),std::nullopt,0,false,{}};
                    ++cursor[l];
                }
            }
            if(bit(d.lane_native_rsp_valid,l)) {
                need(live[l]&&live[l]->phy_paid&&bit(d.lane_native_rsp_ready,l),"native response without paid matching CAS");
                const auto f=*live[l]; const auto x=f.kind; const auto &m=media[x];
                need(!terminal[x]&&d.lane_native_rsp_tag[l]==f.tag&&bit(d.lane_native_rsp_write,l)==m.wr&&
                     bit(d.lane_native_rsp_corrected,l)==m.corrected&&!bit(d.lane_native_rsp_error,l)&&
                     unpack<64>(d.lane_native_rsp_data[l])==(m.wr?Beat{}:value(x)),
                     "native terminal did not echo paid tag, correction, direction and exact bytes");
                if(m.wr) need(backing[m.image]==write_code(x),"native WRITE terminal did not follow a committed physical result");
                terminal[x]=true; ++native_terms; live[l].reset();
            }
        }
    }
    void drive_phy() {
        d.phy_cmd_ready=15; d.phy_cpl_valid=d.phy_cpl_error=0;
        for(unsigned l=0;l<lanes;++l) {
            if(!live[l]||!live[l]->token||live[l]->phy_paid||cycle<live[l]->due) continue;
            const auto &f=*live[l]; const auto x=f.kind;
            if((x==RepairWR&&!release_repair)||(x==YWR&&!release_y)) continue;
            d.phy_cpl_valid|=1u<<l; d.phy_cpl_token[l]=*f.token;
            pack(d.phy_cpl_rcode[l],media[x].wr?Code{}:f.bytes);
        }
    }
    void check_phy() {
        for(unsigned l=0;l<lanes;++l) {
            if(bit(d.phy_cmd_valid&d.phy_cmd_ready,l)) {
                const unsigned op=d.phy_cmd_op[l], b=d.phy_cmd_bank[l], r=d.phy_cmd_row[l], c=d.phy_cmd_col[l];
                const auto code=unpack<72>(d.phy_cmd_wcode[l]);
                need(op<=Ref&&b<8,"unknown physical command identity");
                auto &row=rows[l][b];
                if(op==Rd||op==Wr) {
                    need(live[l]&&!live[l]->token&&row&&*row==r,"physical data CAS lacked a genuine native holder and open row");
                    auto &f=*live[l]; const auto x=f.kind; const auto &m=media[x];
                    need(!cas[x]&&op==(m.wr?Wr:Rd)&&lane(m.image)==l&&local(m.image)==(r*8+b)*64+c&&
                         code==(m.wr?write_code(x):Code{}),
                         "physical data command lost real row/column/stripe, direction or SECDED codeword");
                    if(x==PRead||x==YOld||x==YWR) need(repair_held(),"lane peer progress did not physically overlap the held repair");
                    if(x==RepairWR||x==YWR) need(backing[m.image]==initial[m.image],"WRITE changed stored bytes before matching ACK");
                    f.token=unsigned(d.phy_cmd_token[l]); f.due=cycle+4;
                    f.bytes=m.wr?code:backing[m.image];
                    cas[x]=true; if(m.wr) ++wr; else ++rd;
                } else {
                    need(!d.phy_cmd_token[l]&&code==Code{},"non-data command carried a data token or codeword");
                    if(op==Act) {need(!row,"ACT into an open bank"); row=r;}
                    else if(op==Pre) {need(row.has_value(),"PRE without an open bank"); row.reset();}
                    else {need(!row,"accepted REF with open bank"); if(l!=0&&repair_held()) ++peer_refs[l];}
                }
            }
            if(bit(d.phy_cpl_valid,l)) {
                need(live[l]&&live[l]->token&&bit(d.phy_cpl_ready,l),"return without real accepted PHY slot");
                auto &f=*live[l]; const auto x=f.kind; const auto &m=media[x];
                need(cas[x]&&!phy_paid[x]&&cycle>=f.due&&d.phy_cpl_token[l]==*f.token&&!bit(d.phy_cpl_error,l)&&
                     unpack<72>(d.phy_cpl_rcode[l])==(m.wr?Code{}:backing[m.image]),
                     "completion did not pay its own pending lane token or stored bytes");
                if(m.wr) {
                    need(backing[m.image]==initial[m.image]&&f.bytes==write_code(x),"premature or partial physical store commit");
                    backing[m.image]=f.bytes;
                }
                phy_paid[x]=f.phy_paid=true; ++phy_terms;
            }
        }
    }
    void check_patrol() {
        if(d.patrol_guard_return) {
            need(scrub_tag==unsigned(d.patrol_guard_tag)&&d.patrol_guard_op==scrub&&d.patrol_guard_zero&&
                 d.patrol_guard_corrected&&!d.patrol_guard_error&&!patrol_raw_paid&&terminal[RepairWR],
                 "scrub terminal published before real repaired WRITE or lacks exact tag");
            patrol_raw_paid=true;
        }
        if(held_patrol) need(d.patrol_rsp_valid==1,"backpressured typed patrol receipt was withdrawn");
        if(d.patrol_rsp_valid) {
            const std::array<unsigned,10> receipt{
                d.patrol_rsp_tag[0],d.patrol_rsp_status[0],d.patrol_rsp_next_addr[0],
                d.patrol_rsp_attempted[0],d.patrol_rsp_clean[0],d.patrol_rsp_repaired[0],
                d.patrol_rsp_failed_valid,d.patrol_rsp_failed_addr[0],d.patrol_rsp_port_status[0],
                d.patrol_rsp_elapsed_cycles[0]};
            need(d.patrol_rsp_valid==1&&patrol_raw_paid&&!patrol_retired&&
                 receipt==std::array<unsigned,10>{patrol_tag,0,local_end,1,0,1,0,0,0,receipt[9]}&&
                 receipt[9]>0&&receipt[9]<1200,"wrong run identity, local cursor, counts, or repair timing");
            if(held_patrol) need(receipt==*held_patrol,"held patrol receipt changed value");
            if(d.patrol_rsp_ready&1) {patrol_retired=true; held_patrol.reset();}
            else {++held_pat; held_patrol=receipt;}
        }
    }
    void check_host_requests() {
        if(d.s_arvalid) {
            need(ar_offer.has_value(),"unowned AR offer");
            const auto j=*ar_offer; const auto &t=rtx[j];
            need(d.s_araddr==t.addr&&d.s_arid==t.id&&unsigned(d.s_arlen)+1==t.count,"outstanding AR changed fixture identity");
            if(d.s_arready) {
                need(!active_r&&!rs[j].opened&&d.axi_read_drained,"second AR took a still-occupied read engine");
                rs[j].opened=true; active_r=j; ar_offer.reset(); ++ar_total;
            } else if(j==PostB) ++held_ar;
        }
        if(d.s_awvalid&&d.s_awready) {
            need(aw_offer&&!active_w,"AW bought a nonexistent or already occupied write slot");
            const auto j=*aw_offer; const auto &t=wtx[j];
            need(d.s_awaddr==t.addr&&d.s_awid==t.id&&unsigned(d.s_awlen)+1==t.count,
                 "AW geometry/identity changed on acceptance");
            ws[j].opened=true; active_w=j; aw_offer.reset(); ++aw_total;
        }
        if(d.s_wvalid&&d.s_wready) {
            need(active_w.has_value(),"W beat accepted with no AW owner");
            const auto j=*active_w; auto &s=ws[j]; const auto &t=wtx[j];
            need(s.w_paid<t.count&&bool(d.s_wlast)==(s.w_paid+1==t.count)&&d.s_wstrb==strobe(j)&&
                 unpack<64>(d.s_wdata)==wdata(j),"accepted W changed data, WSTRB or last/length consistency");
            ++s.w_paid; ++w_total;
        }
        if(d.patrol_run_valid&d.patrol_run_ready) {
            need((d.patrol_run_valid&d.patrol_run_ready)==1&&!patrol_opened,"wrong trusted run acceptance");
            patrol_opened=true;
        }
    }
    void tick() {
        need(cycle<5000,"bounded witness exhausted");
        d.clk=0; drive_phy(); d.eval();
        need(!d.refresh_overdue&&!d.phy_protocol_fault&&!d.guard_protocol_fault&&!d.lane_guard_protocol_fault&&
             !d.router_protocol_fault&&!d.patrol_control_fault&&!d.patrol_protocol_fault&&
             !d.axi_write_protocol_fault&&!d.axi_read_protocol_fault&&!d.axi_read_corrected_pulse,
             "healthy path faulted or patrol repair correction leaked into clean AXI reads");
        if(active_r) need(!d.s_arready&&!d.axi_read_drained,"read engine drained before all ordered host R");
        if(repair_held()&&rs[Burst].ticket[0].guard) {
            need(!bit(d.lane_native_req_valid,0)&&!d.s_rvalid&&!d.patrol_rsp_valid&&backing[X]==initial[X],
                 "same-beat READ offered or published before the matching old repair WRITE terminal");
            ++queued_x;
        }
        if(repair_held()&&rs[Burst].ticket[1].paid) {
            need(rs[Burst].issued==2&&rs[Burst].returned==0&&!bit(d.bridge_req_valid,reader),
                 "held younger actual return released a third adapter credit");
            ++full_credit;
        }
        if(owed(YWR)&&!release_y) {
            need(!d.s_bvalid&&backing[Y]==initial[Y]&&repair_held(),"B/store advanced while real masked WRITE and old repair were owed");
            ++held_y;
        }
        check_adapter(); check_public_results(); check_admissions(); check_native(); check_phy(); check_patrol();
        const bool clear_ar=d.s_arvalid&&d.s_arready, clear_aw=d.s_awvalid&&d.s_awready;
        const unsigned clear_pat=d.patrol_run_valid&d.patrol_run_ready;
        check_host_requests();
        d.clk=1; d.eval(); ++cycle;
        d.clk=0;
        if(clear_ar) d.s_arvalid=0;
        if(clear_aw) d.s_awvalid=0;
        d.patrol_run_valid&=~clear_pat;
        d.eval();
    }

    void overlap() {
        phase="lane0 patrol correction and real repair WRITE debt";
        d.patrol_run_tag[0]=patrol_tag; d.patrol_run_start_addr[0]=local_start; d.patrol_run_end_addr[0]=local_end;
        d.patrol_run_max_attempts[0]=1; d.patrol_run_max_cycles[0]=1200; d.patrol_run_gap_cycles[0]=1;
        d.patrol_run_valid=1;
        until([&]{return repair_held();},"actual SECDED repair WRITE did not become owed");
        phase="independent lane1 READ, lane3 byte merge, accepted peer refresh; old lane0 still owed";
        launch(Burst); launch(Patch);
        until([&]{return rs[Burst].ticket[1].paid&&owed(YWR);},"peer returned READ and held masked WRITE did not both materialize");
        for(unsigned n=0;n<9;++n) tick();
        release_y=true;
        until([&]{return d.s_bvalid;},"actual masked WRITE ACK did not expose B");
        for(unsigned n=0;n<7;++n) tick();
        take_B(Patch);
        until([&]{return peer_refs[1]&&peer_refs[2]&&peer_refs[3];},"healthy peer REF progress did not overlap the held repair");
        need(younger_before_repair==1&&b_before_repair==1&&full_credit>=9&&queued_x>=9&&held_y>=9&&
             rs[Burst].issued==2&&rs[Burst].ticket[0].guard&&backing[Y]==merged_code,
             "test did not expose the independent peer and two-credit/same-beat causal hold");
        launch(PostB);
        phase="acknowledge repair, hold first clean R, then drain ordered credits";
        release_repair=true;
        until([&]{return d.s_rvalid&&d.patrol_rsp_valid;},"matching repair ACK did not release typed result and ordered head");
        for(unsigned n=0;n<11;++n) tick();
        need(ar_offer==PostB&&!rs[PostB].opened&&held_head>=11,"next AR or third live read advanced while ordered head was backpressured");
        take_R(Burst);
        until([&]{return active_r==PostB;},"fresh post-B AR was not accepted after the first burst drained");
        take_R(PostB);
        need(held_pat>=11&&d.patrol_rsp_valid==1&&backing[X]==clean[X],"real repaired code or held typed receipt did not survive public drain");
        d.patrol_rsp_ready=1; tick(); d.patrol_rsp_ready=0;
        need(patrol_retired,"trusted patrol receipt failed to transfer");
    }
    void geometry() {
        phase="real last legal 4GiB-aperture beat and no alias";
        launch(UpperPut); take_B(UpperPut);
        launch(Upper); until([&]{return active_r==Upper;},"last legal AR not accepted"); take_R(Upper);
        need(terminal[TopWR]&&terminal[TopRead]&&backing[Top]==top_code,"highest legal write/read did not reach its own physical final word");
        phase="crossing, above-aperture and inside-aperture page rejection drains";
        constexpr std::array<RDJob,3> bad_r{CrossR,OutsideR,PageR};
        constexpr std::array<WRJob,3> bad_w{CrossW,OutsideW,PageW};
        for(unsigned i=0;i<bad_r.size();++i) {
            const auto before=backing;
            const auto edges=lower_r+lower_w+guard_admits+rd+wr+phy_terms+native_terms;
            launch(bad_r[i]); launch(bad_w[i]);
            until([&]{return d.s_bvalid&&d.s_rvalid;},"rejected simultaneous AR/AW lost directional typed local errors");
            for(unsigned n=0;n<6;++n) tick();
            take_B(bad_w[i]); take_R(bad_r[i]);
            need(backing==before&&edges==lower_r+lower_w+guard_admits+rd+wr+phy_terms+native_terms,
                 "malformed geometry entered demand path or changed modeled storage");
        }
    }
public:
    void run() {
        seed(); reset(); overlap(); geometry();
        phase="complete receipt and mutable-media conservation";
        for(unsigned n=0;n<8;++n) tick();
        need(cursor==lane_len&&ar_total==Reads&&r_total==11&&aw_total==Writes&&w_total==7&&b_total==Writes&&
             lower_r==6&&lower_w==2&&guard_admits==9&&rd==8&&wr==3&&native_terms==Events&&phy_terms==Events&&
             rejected_r==5&&rejected_b==3&&d.axi_read_drained&&!d.s_rvalid&&!d.s_bvalid&&!d.patrol_rsp_valid,
             "AXI, guard, native or modeled PHY counts did not close exactly");
        for(unsigned x=0;x<Events;++x) need(cas[x]&&phy_paid[x]&&terminal[x],"unpaid native/media event");
        for(unsigned l=0;l<lanes;++l) need(!live[l],"stranded native/physical debt");
        for(unsigned i=0;i<Images;++i)
            need(backing[i]==(i==Y?merged_code:(i==Top?top_code:clean[i])),
                 "unauthorized alias or omitted byte update at final memory readback");
        std::cout<<"PASS hbm3e_axi_banked_guarded_secded_patrol_top checks="<<checks<<" cycles="<<cycle
                 <<" ar="<<ar_total<<" r="<<r_total<<" aw="<<aw_total<<" w="<<w_total<<" b="<<b_total
                 <<" read_guard="<<lower_r<<" write_guard="<<lower_w<<" lane_admits="<<guard_admits
                 <<" native_returns="<<native_terms<<" phy_reads="<<rd<<" phy_writes="<<wr<<" phy_returns="<<phy_terms
                 <<" younger_before_repair="<<younger_before_repair<<" b_before_repair="<<b_before_repair
                 <<" same_beat_wait="<<queued_x<<" two_credit_hold="<<full_credit<<" head_r_hold="<<held_head
                 <<" next_ar_hold="<<held_ar<<" masked_wr_hold="<<held_y<<" patrol_hold="<<held_pat
                 <<" peer1_ref="<<peer_refs[1]<<" peer2_ref="<<peer_refs[2]<<" peer3_ref="<<peer_refs[3]
                 <<" geometry_r="<<rejected_r<<" geometry_b="<<rejected_b
                 <<" top_local="<<local(Top)<<" top_lane="<<lane(Top)<<'\n';
        d.final();
    }
};
} // namespace

int main(int argc,char** argv) {
    Verilated::commandArgs(argc,argv);
    try { Bench b; b.run(); return 0; }
    catch(const std::exception& e) {
        std::cerr<<"FAIL hbm3e_axi_banked_guarded_secded_patrol_top "<<e.what()<<'\n'; return 1;
    }
}
