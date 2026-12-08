#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bind frozen P66 stock-board and P95 RS transport verification to P96."""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

P66_SHA = "a118fe2989a4ea64c7cf3c8969c0b615d162fc44a70f5bf0e6243052845a720d"
P95_SHA = "69c682cefa9f932396964f608e3abb1f0fd6afba01e367b83a3604b67adba477"
OUTPUT_SHA = "f8b9a8d9ea31e8802e34e63112eb7fcdeb5a1d5cd223513e11e6825e27339125"
OUTPUT_NAME = "tb_dxa_v2_rv64_guarded_role_pair_rs_host_tile.cpp"


def section(t: str, first: str, last: str) -> str:
    if t.count(first) != 1 or t.count(last) != 1:
        raise ValueError(f"unexpected frozen source section {first!r} .. {last!r}")
    begin, end = t.index(first), t.index(last)
    if begin >= end:
        raise ValueError(f"reversed frozen source section {first!r} .. {last!r}")
    return t[begin:end]


def swap(t: str, old: str, new: str, count: int = 1) -> str:
    if t.count(old) != count:
        raise ValueError(f"unexpected frozen splice: {old.splitlines()[0]!r}")
    return t.replace(old, new)


def exact(b: bytes, digest: str, name: str) -> str:
    if hashlib.sha256(b).hexdigest() != digest:
        raise ValueError(f"expected exact actual generated {name} driver")
    return b.decode("utf-8", errors="strict")


GEOM = """enum Mode { Good, FirstMedia, Wrong };
constexpr unsigned lanes=4, readers=2, first_reader=1, writer=0, scalar=3, first_stock=4, first_patrol=7;
constexpr unsigned okay=0, read=0, write=1, rs_format=1, fill_id=0x5a, peer_id=0xb1, audit_id=0x7a;
constexpr Quad fill_addr=0x3000, fill_end=0x3040, desc_addr=0x3180, desc_end=0x3200, peer_addr=0x3140;
constexpr Quad audit_addr=0x3188;
constexpr Word witness_epoch=0x0101005a;
constexpr unsigned pre_role=1;
static_assert(addr(0)==fill_addr+8 && addr(0)+30==0x3026 && addr(0)+30<=fill_end &&
              desc_addr+128==desc_end && ((audit_addr>>3)&7)==1);
enum Image { Src, Meta0, Meta1, Peer, Images };
constexpr std::array<Quad,Images> physical{fill_addr,desc_addr,desc_addr+64,peer_addr};
constexpr unsigned stripe(Image i) {return unsigned((physical[i]>>6)&3);}
constexpr unsigned local(Image i) {return unsigned(physical[i]>>8);}
static_assert(stripe(Src)==0&&local(Src)==0x30&&stripe(Meta0)==2&&stripe(Meta1)==3&&
              stripe(Peer)==1&&local(Meta0)==0x31&&local(Meta1)==0x31);
enum Event { FillWR, M0WR, M1WR, M0RD, M1RD, P0RD, P1RD, P2RD, P3RD, P4RD, AuditRD, PeerRD, Events };
struct Media {Image image; unsigned client; bool wr;};
constexpr std::array<Media,Events> event{{
    {Src,writer,true},{Meta0,4,true},{Meta1,4,true},{Meta0,5,false},{Meta1,5,false},
    {Src,6,false},{Src,6,false},{Src,6,false},{Src,6,false},{Src,6,false},
    {Meta0,scalar,false},{Peer,0,false}
}};
constexpr std::array<std::array<Event,6>,lanes> lane_order{{
    {FillWR,P0RD,P1RD,P2RD,P3RD,P4RD},{PeerRD,Events,Events,Events,Events,Events},
    {M0WR,M0RD,AuditRD,Events,Events,Events},{M1WR,M1RD,Events,Events,Events,Events}
}};
constexpr std::array<unsigned,lanes> good_limit{6,1,3,2}, error_limit{2,0,2,2}, wrong_limit{};
enum Command : unsigned {Act,Pre,Rd,Wr,Ref};
struct Flight {
    Event kind;
    unsigned native_tag;
    std::optional<unsigned> token;
    unsigned due=0;
    bool phy_paid=false;
    Code snapshot{};
};
struct Debt {
    std::optional<unsigned> tag;
    bool forwarded=false, guard=false, native=false, phy=false, returned=false, upstream=false;
};
struct BHead {
    unsigned id,status;
    bool operator==(const BHead& y) const {return id==y.id&&status==y.status;}
};
struct RHead {
    unsigned id,status;
    bool last;
    Beat bytes;
    bool operator==(const RHead& y) const {return id==y.id&&status==y.status&&last==y.last&&bytes==y.bytes;}
};
struct LoanHead {
    Word id,start,end;
    bool operator==(const LoanHead& y) const {return id==y.id&&start==y.start&&end==y.end;}
};

"""

MODEL_STATE = """    Vtb_dxa_v2_rv64_guarded_role_pair_rs_host_tile_top d;
    const Mode mode;
    Job job{0};
    Job* active=nullptr;
    std::array<Beat,Images> initial_data{};
    std::array<Code,Images> backing{},initial_code{};
    Beat fill_data{},audit_data{};
    std::array<Debt,Events> debt{};
    std::array<std::optional<Flight>,lanes> live{};
    std::array<std::array<std::optional<unsigned>,8>,lanes> rows{};
    std::array<unsigned,lanes> lane_cursor{},refs_closed{};
    std::array<unsigned,3> guard_transfers{},guard_returns{};
    unsigned cycles=0,checks=0,phy_reads=0,phy_writes=0,phy_errors=0,native_retire=0,guard_admits=0;
    unsigned blocked_fresh=0,retained_board_post=0,refused_old_certificate=0,paid_backing_stores=0;
    unsigned i_req=0,i_ret=0,d_req=0,d_ret=0;
    unsigned format_count=0,arm_count=0,fill_aw=0,fill_w=0,fill_b=0,fill_req=0,fill_rsp=0,fill_capture=0;
    unsigned fill_wr_hold=0,fill_b_hold=0,loan_count=0,loan_hold=0,release_req=0,release_checks=0;
    unsigned first_read_hold=0,audit_r=0,peer_r=0,old_cold_w=0;
    unsigned pre_dcr_write=0,pre_dcr_read=0,pre_i=0,pre_i_paid=0,pre_d=0,pre_d_paid=0,pre_dcr_paid=0,pre_hold=0;
    unsigned native_retire_cycle=0,loan_release_cycle=0;
    bool release_fill=false,release_payload0=false,fill_guard_w=false,fill_guard_done=false;
    bool fill_credit=false,loan_live=false,pre_running=false,pinned_job=false;
    bool arm_offer=false,fail_arm_offer=false,peer_offer=false,audit_offer=false,audit_live=false;
    std::optional<unsigned> peer_slot;
    std::optional<BHead> held_b;
    std::optional<RHead> held_audit,held_peer;
    std::optional<LoanHead> held_loan;
    const char* phase="reset";
"""

MODEL = """    bool has_phy(Event x) const {
        const auto& f=live[stripe(event[x].image)];
        return f&&f->kind==x&&f->token&&!f->phy_paid;
    }
    bool fill_owed() const {return has_phy(FillWR)&&!release_fill;}
    bool payload_owed() const {return has_phy(P0RD)&&!release_payload0;}
    bool media_failed(Event x) const {return mode==FirstMedia&&x==P0RD;}
    unsigned client(Event x) const {
        if(x!=PeerRD)return event[x].client;
        if(!peer_slot)throw std::logic_error("peer has no actual read slot");
        return first_reader+*peer_slot;
    }
    Beat event_data(Event x) const {
        switch(event[x].image) {
            case Src:return fill_data;
            case Meta0:return descriptor(0,0);
            case Meta1:return descriptor(0,1);
            case Peer:return initial_data[Peer];
            default:throw std::logic_error("invalid native event image");
        }
    }
    unsigned expect_count(unsigned l) const {
        return (mode==Good?good_limit:mode==FirstMedia?error_limit:wrong_limit)[l];
    }
    void seed() {
        Beat canonical{};
        for(unsigned i=0;i<canonical.size();++i)canonical[i]=Byte(i);
        const std::array<Byte,8> parity{0xa9,0xdc,0x83,0xc2,0x20,0x87,0x5d,0x8b};
        const auto anchor=encode(canonical);
        need(std::equal(parity.begin(),parity.end(),anchor.begin()+64),"independent RS1 parity orientation changed");
        for(unsigned i=0;i<Images;++i) {
            initial_data[i]=pattern(0x23+17*i);
            initial_code[i]=encode(initial_data[i]);backing[i]=initial_code[i];
            for(unsigned j=0;j<i;++j)need(initial_code[i]!=initial_code[j],"distinct physical backings aliased");
        }
        fill_data=pattern(0xc7);
        for(unsigned i=0;i<30;++i)fill_data[8+i]=frame(0,i);
        auto m0=descriptor(0,0);
        for(unsigned i=0;i<8;++i)audit_data[8+i]=m0[8+i];
        need(encode(fill_data)!=initial_code[Src]&&encode(m0)!=initial_code[Meta0]&&
             encode(descriptor(0,1))!=initial_code[Meta1]&&le(audit_data,8,8)==0x3008,
             "source/metadata sentinels or exact scalar lane audit weak");
    }
    void drive_phy() {
        d.phy_cmd_ready=15;d.phy_cpl_valid=d.phy_cpl_error=d.phy_cpl_write=0;
        for(unsigned l=0;l<lanes;++l) {
            if(!live[l]||!live[l]->token||live[l]->phy_paid||cycles<live[l]->due)continue;
            const auto &f=*live[l];const auto x=f.kind;
            if((x==FillWR&&!release_fill)||(x==P0RD&&!release_payload0))continue;
            d.phy_cpl_valid|=1u<<l;d.phy_cpl_token[l]=*f.token;
            if(event[x].wr)d.phy_cpl_write|=1u<<l;
            if(media_failed(x))d.phy_cpl_error|=1u<<l;
            pack(d.phy_cpl_rcode[l],event[x].wr||media_failed(x)?Code{}:f.snapshot);
        }
    }
    void physical_edges() {
        for(unsigned l=0;l<lanes;++l) {
            if(bit(d.phy_cmd_valid&d.phy_cmd_ready,l)) {
                const unsigned op=d.phy_cmd_op[l], b=d.phy_cmd_bank[l], row=d.phy_cmd_row[l], col=d.phy_cmd_col[l];
                const auto data=unpack<72>(d.phy_cmd_wcode[l]);
                need(op<=Ref&&b<8,"unknown physical operation/bank");
                auto &open=rows[l][b];
                if(op==Rd||op==Wr) {
                    need(live[l]&&!live[l]->token&&open&&*open==row,"physical data CAS did not follow real native request and ACT");
                    auto &f=*live[l];const auto x=f.kind;const auto &m=event[x];
                    need(stripe(m.image)==l&&local(m.image)==(row*8+b)*64+col&&op==(m.wr?Wr:Rd)&&
                         data==(m.wr?encode(event_data(x)):Code{}),"physical data CAS mismatched address, direction or independent RS word");
                    if(x==AuditRD||x==PeerRD)need(payload_owed(),"audit/peer actual CAS did not overlap the physically withheld payload");
                    if(!m.wr)need(backing[m.image]==encode(event_data(x)),"actual media read was not supplied by expected paid storage");
                    else need(backing[m.image]==initial_code[m.image],"modeled WRITE committed before exact ACK");
                    f.token=unsigned(d.phy_cmd_token[l]);f.due=cycles+4;
                    f.snapshot=m.wr?data:backing[m.image];
                    if(m.wr)++phy_writes;else ++phy_reads;
                } else {
                    need(!d.phy_cmd_token[l]&&data==Code{},"non-data physical command had a token/codeword");
                    if(op==Act){need(!open,"ACT into live row");open=row;}
                    else if(op==Pre){need(open.has_value(),"PRE without open row");open.reset();}
                    else {need(!open,"REF with open row");if(mode==Wrong&&d.media_format_fault)++refs_closed[l];}
                }
            }
            if(bit(d.phy_cpl_valid,l)) {
                need(live[l]&&live[l]->token&&bit(d.phy_cpl_ready,l),"physical ACK without queued real native token/debt");
                auto &f=*live[l];const auto x=f.kind;const auto &m=event[x];
                need(cycles>=f.due&&!f.phy_paid&&!debt[x].phy&&d.phy_cpl_token[l]==*f.token&&
                     bit(d.phy_cpl_write,l)==m.wr&&bit(d.phy_cpl_error,l)==media_failed(x)&&
                     unpack<72>(d.phy_cpl_rcode[l])==(m.wr||media_failed(x)?Code{}:f.snapshot),
                     "physical return did not pay its own actual exact lane, token, direction and data");
                if(m.wr){need(backing[m.image]==initial_code[m.image],"premature physical WRITE modification");backing[m.image]=f.snapshot;}
                if(media_failed(x)){
                    need(active&&active->media_error()&&!active->decoded_bytes&&!active->bytes_fed&&!active->commits&&!d.bank_fire,
                         "first real payload error had already created a useful decoded/committed prefix");
                    ++phy_errors;
                }
                f.phy_paid=true;debt[x].phy=true;
            }
        }
    }
"""

MEDIA = """    Event stock_event(unsigned i) const {
        need_media_index(i);
        if(i<4)return static_cast<Event>(i+1);
        return static_cast<Event>(P0RD+i-4);
    }
    static void need_media_index(unsigned i) {
        if(i>=9)throw std::logic_error("unowned frozen stock guard operation index");
    }
    void sample_stock_req(Job *j) {
        for(unsigned p=0;p<3;++p)if(bit(d.guard_req_valid,p)) {
            need(j&&j->host==1&&j->launches==1&&j->guard<j->n_guard(),"unowned stock guard request");
            const auto x=stock_event(j->guard);const auto &m=event[x];
            const unsigned tag=j->guard<4?j->guard%2:0xd0;
            need(m.client==first_stock+p&&d.guard_beat[p]==(physical[m.image]>>6)&&
                 d.guard_tag[p]==tag&&d.guard_op[p]==(m.wr?write:read)&&d.guard_strobe[p]==(m.wr?~Quad(0):0)&&
                 unpack<64>(d.guard_data[p])==(m.wr?event_data(x):Beat{})&&
                 (p!=2||j->child==1)&&!debt[x].tag,
                 "real stock publisher/fetch/payload guard offered foreign low-pool beat/tag or data");
            if(bit(d.guard_req_ready,p)){debt[x].tag=tag;++j->guard;++guard_transfers[p];}
        }
    }
    void sample_stock_rsp(Job *j) {
        for(unsigned p=0;p<3;++p)if(bit(d.guard_rsp_valid,p)) {
            need(j&&j->guard_done<j->guard&&j->guard_done<j->n_guard(),"unsolicited stock guard return");
            const auto x=stock_event(j->guard_done);const auto &m=event[x];
            need(m.client==first_stock+p&&debt[x].tag==unsigned(d.guard_rsp_tag[p])&&
                 d.guard_rsp_op[p]==(m.wr?write:read)&&!bit(d.guard_rsp_corrected,p)&&
                 bit(d.guard_rsp_error,p)==media_failed(x)&&
                 unpack<64>(d.guard_rsp_data[p])==(m.wr||media_failed(x)?Beat{}:event_data(x))&&
                 debt[x].returned&&!debt[x].upstream,"stock guard return did not spend matching existing physical P66 debt");
            if(bit(d.guard_rsp_ready,p)){debt[x].upstream=true;++j->guard_done;++guard_returns[p];}
        }
    }
    Event route_for(unsigned c,bool request) {
        Event found=Events;
        for(unsigned n=0;n<Events;++n) {
            const auto x=static_cast<Event>(n);
            const auto &v=debt[x];
            if(!v.tag||v.returned||(request&&v.forwarded)||(!request&&!v.forwarded))continue;
            if(client(x)!=c)continue;
            need(found==Events,"multiple outstanding candidates on one exact fixture client");
            found=x;
        }
        return found;
    }
    void bridge_edges() {
        for(unsigned c=0;c<first_patrol;++c) {
            if(bit(d.bridge_req_valid,c)) {
                // P74 peer's own actual request is its upstream edge.
                if(c>=first_reader&&c<scalar) {
                    need(peer_offer==false&&peer_slot&&c==client(PeerRD)&&!debt[PeerRD].forwarded&&payload_owed(),
                         "unowned actual bulk peer offer or lost real first payload flight");
                    if(!debt[PeerRD].tag)debt[PeerRD].tag=unsigned(d.bridge_req_tag[c]);
                }
                const auto x=route_for(c,true);
                // A stock offer is allowed to be held; its entry only
                // becomes a lower owed debt on the same actual acceptance.
                if(x==Events&&c>=first_stock&&!bit(d.bridge_req_fire,c))continue;
                need(x!=Events,"actual forwarded guard request had no genuine upstream owner");
                const auto &m=event[x];
                need(debt[x].tag==unsigned(d.bridge_req_tag[c])&&d.bridge_req_beat[c]==(physical[m.image]>>6)&&
                     d.bridge_req_op[c]==(m.wr?write:read)&&d.bridge_req_strobe[c]==(m.wr?~Quad(0):0)&&
                     unpack<64>(d.bridge_req_data[c])==(m.wr?event_data(x):Beat{}),
                     "shared guard lost low-half beat, opcode, opaque tag or exact write/read data");
                if(bit(d.bridge_req_fire,c))debt[x].forwarded=true;
            }
            if(bit(d.bridge_rsp_fire,c)) {
                const auto x=route_for(c,false);
                need(x!=Events&&debt[x].guard&&debt[x].native&&debt[x].phy,"actual bridge accepted unowned or premature response");
                const auto &m=event[x];
                need(debt[x].tag==unsigned(d.bridge_rsp_tag[c])&&d.bridge_rsp_op[c]==(m.wr?write:read)&&
                     !bit(d.bridge_rsp_corrected,c)&&bit(d.bridge_rsp_error,c)==media_failed(x)&&
                     unpack<64>(d.bridge_rsp_data[c])==(m.wr||media_failed(x)?Beat{}:event_data(x)),
                     "actual bridge terminal lost existing typed low-half native debt");
                debt[x].returned=true;
                if(x==FillWR){need(d.lease_fill_rsp_fire,"actual selected clean fill returned but observer missing");++fill_rsp;}
            }
        }
    }
    void lane_edges() {
        for(unsigned l=0;l<lanes;++l) {
            const unsigned mask=d.lane_guard_fire[l];
            need((mask&(mask-1))==0,"multiple physical guard admissions on one stripe");
            for(unsigned c=0;c<11;++c)if(bit(mask,c)) {
                const auto x=route_for(c,false);
                need(c<first_patrol&&x!=Events&&!debt[x].guard&&debt[x].forwarded&&
                     stripe(event[x].image)==l&&d.lane_guard_beat[l][c]==local(event[x].image)&&
                     d.lane_guard_op[l][c]==(event[x].wr?write:read)&&d.lane_guard_tag[l][c]==*debt[x].tag,
                     "actual lane guard lost true client/op/tag/low-half stripe provenance");
                debt[x].guard=true;++guard_admits;
            }
            if(bit(d.lane_native_req_valid,l)){
                need(lane_cursor[l]<expect_count(l),"unexpected native offer on one stripe");
                const auto x=lane_order[l][lane_cursor[l]];const auto &m=event[x];
                need(debt[x].guard&&!debt[x].native&&d.lane_native_req_beat[l]==local(m.image)&&
                     bit(d.lane_native_req_write,l)==m.wr&&unpack<64>(d.lane_native_req_data[l])==(m.wr?event_data(x):Beat{}),
                     "native offer did not follow owned guard intake or exact full write data");
                if(bit(d.lane_native_req_ready,l)){
                    need(!live[l],"second physical flight within one stripe");
                    live[l]=Flight{x,unsigned(d.lane_native_req_tag[l]),std::nullopt,0,false,{}};
                    ++lane_cursor[l];
                }
            }
            if(bit(d.lane_native_rsp_valid&d.lane_native_rsp_ready,l)) {
                need(live[l]&&live[l]->phy_paid,"native result without actual physical pay");
                const auto f=*live[l];const auto x=f.kind;const auto &m=event[x];
                need(!debt[x].native&&f.native_tag==d.lane_native_rsp_tag[l]&&bit(d.lane_native_rsp_write,l)==m.wr&&
                     !bit(d.lane_native_rsp_corrected,l)&&bit(d.lane_native_rsp_error,l)==media_failed(x)&&
                     unpack<64>(d.lane_native_rsp_data[l])==(m.wr||media_failed(x)?Beat{}:event_data(x)),
                     "matched native physical return lost true tag, direction or status");
                debt[x].native=true;live[l].reset();++native_retire;
            }
        }
    }
"""

HOST = """    void host_edges() {
        need(bool(d.writer_aw_offer)==bool(d.media_open&&d.s_awvalid)&&
             bool(d.writer_w_offer)==bool(d.media_open&&d.s_wvalid)&&
             bool(d.writer_aw_take)==bool(d.s_awvalid&&d.s_awready)&&
             bool(d.writer_w_take)==bool(d.s_wvalid&&d.s_wready)&&
             bool(d.lease_aw_fire)==bool(d.writer_aw_take)&&bool(d.lease_b_fire)==bool(d.s_bvalid&&d.s_bready)&&
             bool(d.scalar_w_offer)==bool(d.media_open&&d.s64_wvalid)&&
             bool(d.scalar_ar_offer)==bool(d.media_open&&d.s64_arvalid)&&
             bool(d.scalar_ar_take)==bool(d.s64_arvalid&&d.s64_arready)&&
             bool(d.pair_ar_offer)==bool(d.media_open&&d.s_arvalid)&&
             bool(d.pair_ar_take)==bool(d.s_arvalid&&d.s_arready),
             "actual original bulk/scalar leaf/lease edges differ from the public qualified host");
        if(!d.fill_source_write_paid)need(!d.fill_source_prepared||fill_b,"unqualified mounted source unexpectedly prepared");
        if(!fill_b)need(!d.fill_source_b_paid&&!d.fill_source_prepared&&!d.loan_valid,
                         "prepared source or loan preceded original actual host B");
        if(d.fill_arm_valid) {
            need((arm_offer&&!arm_count&&d.fill_arm_epoch==witness_epoch)||(fail_arm_offer&&d.fill_arm_epoch==witness_epoch+1),
                 "held authentic fill arm epoch changed");
            if(d.fill_arm_ready){need(mode!=Wrong&&!fail_arm_offer,"cold/failed source accepted a new arm");++arm_count;arm_offer=false;}
        }
        if(d.writer_aw_take) {
            need(arm_count==1&&!fill_aw&&d.s_awaddr==fill_addr&&d.s_awid==fill_id&&d.s_awlen==0&&
                 d.s_awsize==6&&d.s_awburst==1&&!d.s_awlock,"actual source fill AW lost exact accepted auth/geometry");
            ++fill_aw;
        }
        if(d.writer_w_take) {
            need(fill_aw==1&&!fill_w&&d.s_wlast&&d.s_wstrb==~Quad(0)&&unpack<64>(d.s_wdata)==fill_data,
                 "actual full-strobe host payload changed pre-existing AW owner");
            ++fill_w;
        }
        if(bit(d.exchange_req_valid,0)) {
            need(fill_w==1&&!fill_guard_w&&d.exchange_req_beat[0]==(fill_addr>>6)&&d.exchange_req_op[0]==write&&
                 d.exchange_req_strobe[0]==~Quad(0)&&unpack<64>(d.exchange_req_data[0])==fill_data,
                 "actual approved upstream fill was not a fresh full source WRITE");
            if(bit(d.exchange_req_fire,0)) {
                need(d.bulk_filter_fill_capture&&d.lease_permit_source_fill,"real initial source fill not allowed/credited by filter");
                debt[FillWR].tag=unsigned(d.exchange_req_tag[0]);fill_guard_w=true;++fill_capture;
            }
        }
        if(bit(d.exchange_req_valid,1)) {
            need(audit_live&&!debt[AuditRD].tag&&d.exchange_req_beat[1]==(audit_addr>>6)&&
                 d.exchange_req_op[1]==read&&!d.exchange_req_strobe[1]&&unpack<64>(d.exchange_req_data[1])==Beat{},
                 "descriptor audit is not the real clean read through scalar filter");
            if(bit(d.exchange_req_fire,1))debt[AuditRD].tag=unsigned(d.exchange_req_tag[1]);
        }
        if(held_b)need(d.s_bvalid,"held original source BVALID was withdrawn");
        if(d.s_bvalid) {
            const BHead h{d.s_bid,d.s_bresp};
            need(fill_w==1&&!fill_b&&fill_guard_done&&debt[FillWR].phy&&h==BHead{fill_id,okay}&&
                 (!held_b||*held_b==h)&&!d.fill_source_b_paid,
                 "original source B lacked actual matching native/PHY and typed lower receipt");
            if(d.s_bready){++fill_b;held_b.reset();}
            else {held_b=h;++fill_b_hold;}
        }
        if(d.pair_ar_take) {
            const unsigned slot=d.reader_ar_sel;
            need(mode==Good&&peer_offer&&!peer_slot&&slot<readers&&d.reader_ar_take==(1u<<slot)&&
                 !bit(d.reader_owned,slot)&&d.s_araddr==peer_addr&&d.s_arid==peer_id&&d.s_arlen==0&&
                 d.s_arsize==6&&d.s_arburst==1&&!d.s_arlock&&payload_owed(),
                 "independent read did not take its actual P74 owner and held-payload interval");
            peer_slot=slot;peer_offer=false;
        }
        if(held_peer)need(d.s_rvalid,"held actual bulk peer result withdrew");
        if(d.s_rvalid) {
            const RHead h{d.s_rid,d.s_rresp,bool(d.s_rlast),unpack<64>(d.s_rdata)};
            need(peer_slot&&d.reader_r_sel==*peer_slot&&debt[PeerRD].returned&&
                 h==RHead{peer_id,okay,true,initial_data[Peer]}&&(!held_peer||*held_peer==h)&&payload_owed(),
                 "actual peer R did not originate from its physical beat while P66 READ was held");
            if(d.s_rready){
                need(d.reader_r_take==(1u<<*peer_slot)&&!peer_r,"independent host R did not retire exact actual reader");
                debt[PeerRD].upstream=true;held_peer.reset();++peer_r;
            } else held_peer=h;
        }
        if(d.scalar_ar_take) {
            need(mode==Good&&audit_offer&&!audit_live&&d.s64_araddr==audit_addr&&d.s64_arid==audit_id&&
                 d.s64_arlen==0&&d.s64_arsize==3&&d.s64_arburst==1&&!d.s64_arlock&&payload_owed(),
                 "descriptor scalar audit did not accept exact active lane1 tuple during first payload hold");
            audit_offer=false;audit_live=true;
        }
        if(held_audit)need(d.s64_rvalid,"held scalar descriptor R withdrew");
        if(d.s64_rvalid) {
            const RHead h{d.s64_rid,d.s64_rresp,bool(d.s64_rlast),unpack<64>(d.s64_rdata)};
            need(audit_live&&debt[AuditRD].upstream&&!audit_r&&h==RHead{audit_id,okay,true,audit_data}&&
                 (!held_audit||*held_audit==h)&&payload_owed(),
                 "actual descriptor audit gave wrong lane/no zeros or lacked real paid metadata read and held c6");
            if(d.s64_rready){++audit_r;audit_live=false;held_audit.reset();}
            else held_audit=h;
        }
        need(!d.s64_bvalid&&!d.scalar_aw_take&&!d.scalar_w_take,"unexpected actual scalar WRITE admission or B");
    }
    void frontend_terminals() {
        for(unsigned q=0;q<2;++q)if(bit(d.exchange_rsp_valid,q)){
            const auto x=q==0?FillWR:AuditRD;const auto &m=event[x];
            need(debt[x].returned&&!debt[x].upstream&&debt[x].tag==unsigned(d.exchange_rsp_tag[q])&&
                 d.exchange_rsp_op[q]==(m.wr?write:read)&&!bit(d.exchange_rsp_corrected,q)&&
                 !bit(d.exchange_rsp_error,q)&&unpack<64>(d.exchange_rsp_data[q])==(m.wr?Beat{}:event_data(x)),
                 "actual filtered host terminal did not pay exact previously forwarded real write/audit");
            if(bit(d.exchange_rsp_fire,q)){debt[x].upstream=true;if(q==0)fill_guard_done=true;}
        }
        if(d.lease_fill_req_fire){need(debt[FillWR].forwarded&&!fill_req,"new lease fill request did not observe actual c0 guard");++fill_req;}
    }

    void observe_composition() {
        const bool fire=d.loan_valid&&d.loan_ready;
        need(bool(d.host_bind_fire)==bool(d.submit_valid&&d.submit_ready)&&
             bool(d.tile_bind_fire)==bool(d.tile_bind_valid&&d.tile_bind_ready)&&
             fire==bool(d.host_bind_fire)&&fire==bool(d.tile_bind_fire),
             "actual external job, P95 loan and genuine P66 tile bind do not share one sampled acceptance");
        if(d.submit_valid) {
            need(pinned_job&&d.submit_epoch==witness_epoch&&d.submit_seq[0]==seq_for(0,0)&&
                 d.submit_seq[1]==seq_for(0,1)&&!d.submit_phase[0]&&!d.submit_phase[1],
                 "immutable live P66 job tuple changed under pre-bind backpressure");
        }
        if(held_loan)need(d.loan_valid,"private loan offer withdrew during genuine old stock DCR transport stall");
        if(d.loan_valid) {
            const LoanHead h{d.loan_epoch,d.loan_source_base,d.loan_source_end};
            need(mode!=Wrong&&fill_b==1&&d.fill_source_prepared&&d.fill_source_write_paid&&d.fill_source_b_paid&&
                 h==LoanHead{witness_epoch,fill_addr,fill_end}&&(!held_loan||*held_loan==h),
                 "actual loan lost armed original B/WRITE identity or fixed low payload range");
            if(fire) {
                need(active&&pinned_job&&!loan_live&&!loan_count&&
                     (mode!=Good||(pre_i_paid==1&&pre_d_paid==1&&pre_dcr_paid==1&&!pre_running)),
                     "joint true stock bind came before old genuine DCR/I/D closed");
                ++loan_count;loan_live=true;pinned_job=false;held_loan.reset();
            } else {held_loan=h;++loan_hold;}
        }
        if(d.group_retire_fire) {
            need(mode==Good&&active&&active->raw==1&&active->member[0].owner_drains==1&&
                 active->member[1].owner_drains==1&&d.lease_active&&loan_live&&!native_retire_cycle,
                 "group retired before original real response, both exact drains or actual owned source");
            native_retire_cycle=cycles;
        }
        if(d.loan_release_valid) {
            need(mode==Good&&active&&native_retire_cycle&&cycles>native_retire_cycle&&!d.lease_active&&
                 d.loan_release_epoch==witness_epoch&&loan_live,"source release offered before true retire and observed later P66 idle");
            if(d.loan_release_ready){
                need(!release_req&&!d.fill_release_fire,"source release lost unique separate checked edge");
                loan_release_cycle=cycles;++release_req;
            }
        }
        if(d.fill_release_fire) {
            need(mode==Good&&release_req==1&&!release_checks&&cycles>loan_release_cycle&&
                 d.fill_lease_active&&!d.lease_active,"fill release checked before actual trusted release was separately accepted");
            ++release_checks;loan_live=false;
        }
    }
"""

PREBIND = """    void prebind_edges() {
        const unsigned r=pre_role,q=1-r;
        need(!job.host&&!d.host_bind_fire&&!d.tile_bind_fire&&!d.boot_write&&!d.boot_start&&
             !d.kmu_busy[0]&&!d.kmu_busy[1]&&!d.core_launch_fire[0]&&!d.core_launch_fire[1]&&
             !d.guard_req_valid&&!d.guard_rsp_valid&&!d.i_req_valid[q]&&!d.d_req_valid[q]&&
             !d.dcr_rsp_valid[q]&&!d.raw_valid,"pre-bind genuine old board flush admitted stock or crossed the other world");
        if(d.control_take[r]) {
            need(d.dcr_valid[r]&&d.dcr_addr[r]==0,"pre-bind exact DCR request identity changed");
            if(d.dcr_write[r]) {
                need(d.dcr_data[r]==0x10000&&!pre_dcr_write&&!pre_dcr_read,"not exactly one legitimate L1-only write");
                ++pre_dcr_write;
            } else {
                need(pre_dcr_write==1&&!pre_dcr_read&&!d.dcr_data[r],"old DCR read did not follow true L1-only write");
                ++pre_dcr_read;
            }
        }
        need(bool(d.i_debt[r])==bool(ip[r])&&bool(d.d_debt[r])==bool(dp[r]),
             "pre-bind actual board I/D physical debt differs from tracked queue");
        if(d.i_req_valid[r]){
            need(pre_dcr_write==1&&!d.i_req_write[r]&&d.i_req_attr[r]==1&&d.i_req_strb[r]==1&&
                 !d.i_req_addr[r]&&d.i_req_tag[r]==1,"pre-bind I token is not actual selected L1-only flush");
            if(d.i_req_fire[r]){need(!ip[r]&&!pre_i,"duplicate pre-bind I flush");ip[r]=IRead{0,1,cycles+3,true};++pre_i;}
        }
        if(d.i_rsp_fire[r]){
            need(ip[r]&&ip[r]->flush&&d.i_rsp_tag[r]==ip[r]->tag&&!d.i_rsp_data[r]&&!pre_i_paid,
                 "pre-bind I return does not spend original actual queued tag");
            ip[r].reset();++pre_i_paid;
        }
        if(d.d_req_valid[r]){
            need(pre_dcr_write==1&&!d.d_req_write[r]&&!d.d_is_mailbox[r]&&d.d_req_attr[r]==1&&
                 d.d_req_strb[r]==1&&!d.d_req_addr[r]&&d.d_req_tag[r]==1,
                 "pre-bind D token is not actual selected stock L1-only flush");
            if(d.d_req_fire[r]){
                need(!dp[r]&&!pre_d&&d.d_core_req_fire[r],"duplicate pre-bind D flush or no actual native port");
                const auto port=d_port(d.d_core_req_fire[r],r);
                const auto tag=d.d_core_req_tag[r][port];
                need(tag==1,"pre-bind D tap lost full real native tag");
                dp[r]=DRead{d.d_req_tag[r],tag,0,port,DFLUSH,cycles+4};++pre_d;
            }
        }
        if(d.d_rsp_fire[r]) {
            need(dp[r]&&dp[r]->kind==DFLUSH&&allow_flush_d[r]&&!pre_d_paid&&
                 d.d_rsp_tag[r]==dp[r]->tag&&d_port(d.d_core_rsp_fire[r],r)==dp[r]->port&&
                 d.d_core_rsp_tag[r][dp[r]->port]==dp[r]->native_tag&&unpack<32>(d.d_rsp_data[r])==Row{},
                 "pre-bind D flush reply did not spend same actual retained board port/tag");
            dp[r].reset();++pre_d_paid;
        }
        if(d.dcr_rsp_valid[r]){
            need(pre_dcr_read==1&&pre_i_paid==1&&pre_d_paid==1&&!dp[r]&&!ip[r]&&!pre_dcr_paid&&
                 !d.dcr_rsp_data[r]&&bit(d.prebind_control_read,r)&&bit(d.prebind_flush_open,r),
                 "actual no-READY DCR response did not follow both faithful old board flushes");
            ++pre_dcr_paid;
        }
        if(d.submit_valid&&!allow_flush_d[r]&&pre_i_paid==1&&dp[r]) {
            need(bit(d.prebind_flush_open,r)&&bit(d.prebind_control_read,r)&&pre_dcr_read==1&&
                 !d.dcr_rsp_valid[r]&&!d.tile_bind_ready&&!d.host_bind_fire&&!d.loan_ready&&
                 !d.board_d_reply_valid[r]&&!bit(d.tile_transport_drained,r),
                 "real old accepted board D flush no longer gated the exact already held joint stock bind");
            ++pre_hold;
        }
    }
"""

TICK = """    void close_cold() {
        need(!d.s_awready&&!d.s_wready&&!d.s_arready&&!d.s_bvalid&&!d.s_rvalid&&
             !d.s64_awready&&!d.s64_wready&&!d.s64_arready&&!d.s64_bvalid&&!d.s64_rvalid&&
             !d.writer_aw_take&&!d.writer_w_take&&!d.scalar_w_take&&!d.scalar_w_buffer_valid&&!d.scalar_ar_take&&
             !d.reader_ar_take&&!d.fill_arm_ready&&!d.fill_lease_active&&!d.fill_source_prepared&&
             !d.submit_ready&&!d.host_bind_fire&&!d.loan_valid&&!d.loan_ready&&!d.tile_bind_valid&&!d.tile_bind_fire&&
             !d.boot_start&&!d.boot_write&&!d.guard_req_valid&&!d.guard_rsp_valid&&!d.raw_valid&&
             !d.bridge_req_valid&&!d.bridge_rsp_valid&&!d.lane_native_req_valid&&!d.lane_native_rsp_valid&&
             !d.exchange_req_valid&&!d.exchange_rsp_valid&&!d.loan_adapter_active,
             "cold format leaked hidden host, stock bind, actual loan/KMU or native demand");
        if(d.s64_wvalid&&!d.s64_awvalid)++old_cold_w;
    }
    void stock_start_edge(Job *j) {
        if(d.publish_fire) {
            need(j&&j->host==1&&!j->launches&&loan_live&&j->member[0].claimed==1&&j->member[1].claimed==1&&
                 j->member[0].expect_write==1&&j->member[1].expect_write==1,
                 "true P41 publication before actual joint bind, real firmware CLAIM or real stock EXPECT");
            ++j->launches;
        }
    }
    void tick() {
        need(cycles<18000,"bounded exact mounted stock gate exceeded its cycle witness");
        settle();
        if(!d.reset) {
            need(!d.protocol_fault&&!d.tile_faults&&!d.service_fault&&!d.guard_fault&&!d.phy_protocol_fault&&
                 !d.refresh_overdue&&!d.native_slot1_active&&!d.lane_guard_protocol_fault&&!d.router_protocol_fault&&
                 !d.span_protocol_fault&&!d.patrol_protocol_fault&&!d.axi_write_protocol_fault&&!d.axi_read_protocol_fault&&
                 !d.scalar_protocol_fault&&!d.fill_protocol_fault&&!d.exchange_filter_protocol_fault&&
                 !d.loan_adapter_protocol_fault,
                 "unexpected protocol diagnostic or absent-role native activity");
            need(d.storage_format==rs_format&&bool(d.media_open)==(format_count==1&&mode!=Wrong)&&
                 bool(d.media_format_fault)==(format_count==1&&mode==Wrong)&&bool(d.media_format_ready)==!format_count&&
                 bool(d.format_take)==bool(d.media_format_valid&&d.media_format_ready),
                 "registered media declaration changed pre-edge truth");
            if(!d.media_open)close_cold();
            if(d.format_take){need(d.media_format==(mode==Wrong?0u:rs_format)&&!d.host_bind_fire,"invalid one-shot declaration");++format_count;}
            need(!d.span_take&&!d.span_busy&&!d.span_rsp_valid&&!d.child_run_fire&&!d.scrub_req_valid,
                 "unrequested maintenance generated hidden actual guard work");
            if(fill_owed()){
                need(!d.s_bvalid&&!d.fill_source_prepared&&!d.loan_valid&&backing[Src]==initial_code[Src],
                     "unpaid genuine source WRITE freed B, credit, or changed modeled bytes");
                ++fill_wr_hold;
            }
            if(payload_owed()){
                need(active&&active->requests==1&&!active->returned&&!active->read_bytes&&!active->bytes_fed&&
                     !active->decoded_bytes&&!active->n_banks&&!active->commits&&!active->engine&&!d.bank_fire&&
                     !d.txbar_offer[0]&&!d.txbar_offer[1]&&!active->member[0].waiter&&!active->member[1].waiter,
                     "unpaid first actually accepted c6 read allowed decoded or awaited-stock progress");
                ++first_read_hold;
            }
            host_edges();observe_composition();
            auto* j=active;
            if(pre_running)prebind_edges();
            else {
                for(unsigned r=0;r<2;++r){barrier(j?&j->member[r]:nullptr,r);instructions(j?&j->member[r]:nullptr,r);}
            }
            stock_start_edge(j);
            sample_stock_req(j);bridge_edges();lane_edges();physical_edges();sample_stock_rsp(j);frontend_terminals();
            if(!pre_running) {
                if(j) {
                    if(j->launches&&!d.publish_fire&&!j->terminal)
                        need(d.source_lease_valid&&d.source_lease_tag==j->epoch()&&bool(d.source_child_admitted)==bool(j->child),
                             "source identity changed while actual guarded stock child was active");
                    banks(*j);transfer(*j);projection(*j);
                } else need(!d.publish_fire&&!d.bank_fire&&!d.source_event_valid&&!d.terminal_valid&&!d.raw_valid,
                            "stock produced work before a trusted job can own it");
                for(unsigned r=0;r<2;++r)data(j?&j->member[r]:nullptr,r);
                observe_owners(j);
            }
        }
        const bool clear_f=d.format_take,clear_arm=d.fill_arm_valid&&d.fill_arm_ready,clear_job=d.host_bind_fire;
        const bool clear_aw=d.writer_aw_take,clear_w=d.writer_w_take,clear_ar=d.pair_ar_take,clear_sa=d.scalar_ar_take;
        d.clk=1;d.eval();++cycles;
        if(clear_f)d.media_format_valid=0;
        if(clear_arm)d.fill_arm_valid=0;
        if(clear_job)d.submit_valid=0;
        if(clear_aw)d.s_awvalid=0;
        if(clear_w)d.s_wvalid=0;
        if(clear_ar)d.s_arvalid=0;
        if(clear_sa)d.s64_arvalid=0;
        settle();
    }
"""

CASE = """    void init() {
        d.clk=0;d.reset=1;d.submit_valid=0;d.submit_epoch=0;d.raw_ready=0;
        d.media_format_valid=d.media_format=0;
        d.fill_arm_valid=0;d.fill_arm_awid=0;d.fill_arm_epoch=0;
        d.s_awvalid=d.s_wvalid=d.s_bready=d.s_arvalid=d.s_rready=0;
        d.s_awaddr=d.s_araddr=0;d.s_awid=d.s_arid=d.s_awlen=d.s_arlen=0;
        d.s_awsize=d.s_arsize=6;d.s_awburst=d.s_arburst=1;d.s_awlock=d.s_arlock=0;
        d.s_wlast=0;d.s_wstrb=0;pack(d.s_wdata,Beat{});
        d.s64_awvalid=d.s64_wvalid=d.s64_bready=d.s64_arvalid=d.s64_rready=0;
        d.s64_awaddr=d.s64_araddr=0;d.s64_awid=d.s64_arid=d.s64_awlen=d.s64_arlen=0;
        d.s64_awsize=d.s64_arsize=3;d.s64_awburst=d.s64_arburst=1;d.s64_awlock=d.s64_arlock=0;
        d.s64_wlast=0;d.s64_wstrb=0;pack(d.s64_wdata,Beat{});
        d.foreground_busy_hint=d.span_run_valid=d.span_rsp_ready=0;
        d.span_run_tag=d.span_run_start_addr=d.span_run_end_addr=d.span_run_max_attempts=0;
        d.span_run_max_lane_cycles=d.span_run_gap_cycles=0;
        for(unsigned r=0;r<2;++r) {
            d.dcr_valid[r]=d.dcr_write[r]=d.dcr_addr[r]=d.dcr_data[r]=0;
            d.submit_seq[r]=d.submit_phase[r]=d.txbar_allow[r]=d.program_ack_allow[r]=0;
            d.owner_drain_allow[r]=d.drain_epoch[r]=d.drain_seq[r]=d.sink_ready[r]=0;d.board_attest[r]=31;
        }
        seed();step(6);d.reset=0;tick();
        need(d.media_format_ready&&!d.fill_lease_active&&!d.lease_active,"cold reset was not actually empty");
    }
    void arm(Word id) {
        d.fill_arm_valid=1;d.fill_arm_awid=fill_id;d.fill_arm_epoch=id;
        if(id==witness_epoch)arm_offer=true;else fail_arm_offer=true;
    }
    void stock_offer() {
        d.submit_valid=1;d.submit_epoch=witness_epoch;pinned_job=true;
        for(unsigned r=0;r<2;++r){d.submit_seq[r]=seq_for(0,r);d.submit_phase[r]=0;}
    }
    void full_aw() {
        d.s_awvalid=1;d.s_awaddr=fill_addr;d.s_awid=fill_id;d.s_awlen=0;
    }
    void full_w() {
        d.s_wvalid=1;d.s_wlast=1;d.s_wstrb=~Quad(0);pack(d.s_wdata,fill_data);
    }
    void fill() {
        phase="registered medium and a real original permitted full source write";
        d.media_format=rs_format;d.media_format_valid=1;
        until([&]{return d.media_open;},"actual RS format did not register");
        arm(witness_epoch);until([&]{return arm_count==1;},"trusted fill arm never genuinely paid");
        full_aw();until([&]{return fill_aw==1;},"qualified actual source AW did not accept");
        full_w();until([&]{return fill_owed();},"qualified c0 full source write did not book real physical WR");
        step(9);release_fill=true;
        until([&]{return d.s_bvalid;},"clean actual physical/native fill did not yield original B");
        step(8);
        need(fill_guard_done&&d.fill_source_write_paid&&!d.fill_source_b_paid&&!d.loan_valid&&
             fill_capture==1&&fill_req==1&&fill_rsp==1&&backing[Src]==encode(fill_data),
             "real c0 lower pay/physical bytes were not observed before original held B");
        d.s_bready=1;tick();d.s_bready=0;
        until([&]{return d.fill_source_prepared;},"genuine original paid B never yielded P95 prepare");
    }
    void prebind(Job& j) {
        phase="actual old L1-only DCR selected board I/D flush keeps genuine joint bind blocked";
        pre_running=true;allow_flush_d[pre_role]=false;
        dcr(pre_role,true,0x10000);dcr(pre_role,false,0);
        until([&]{return pre_i_paid==1&&pre_d==1&&dp[pre_role]&&pre_dcr_read==1;},
              "genuine selected old I return and independently held native D flush were not observed");
        active=&j;stock_offer();
        step(10);
        need(pre_hold>=10&&!d.host_bind_fire&&!j.host&&!d.loan_ready&&d.fill_source_prepared&&
             pre_i_paid==1&&pre_d_paid==0&&pre_dcr_paid==0,"genuine old DCR did not exclude actual loan/tile joint edge");
        allow_flush_d[pre_role]=true;
        until([&]{return pre_dcr_paid==1;},"selected matching old native D response did not settle real DCR read");
        pre_running=false;allow_flush_d[pre_role]=false;
        need(pre_d_paid==1&&!dp[pre_role]&&!ip[pre_role]&&!j.host,"P66 accepted join before prior physical I/D/DCR debt was paid");
    }
    void start_job() {
        for(unsigned r=0;r<2;++r) {
            job.member[r].group=0;job.member[r].role=r;job.member[r].index=0;job.member[r].failed=job.media_error();
            d.sink_ready[r]=0;d.txbar_allow[r]=job.media_error();d.board_attest[r]=31;
            d.program_ack_allow[r]=0;d.owner_drain_allow[r]=0;
            d.drain_epoch[r]=job.epoch();d.drain_seq[r]=job.member[r].seq();
        }
        if(mode==Good)prebind(job);
        else {active=&job;stock_offer();}
        until([&]{return job.host==1;},"actual loan and old stock tile never jointly bound exact prepared source");
        need(loan_count==1&&d.fill_lease_active&&d.lease_active&&!d.submit_valid&&loan_live,
             "joint accepted job did not retain both true P66 and P95 leases");
        for(unsigned r=0;r<2;++r) {
            d.board_attest[r]=16;
            d.submit_seq[r]^=0x01000000u;d.submit_phase[r]^=1;
        }
        d.submit_epoch^=0x80000000u; // inactive inputs: true accepted packet must not be re-sampled.
        if(mode==Good)hold_wait_fetch[1]=true;
        until([&]{return payload_owed();},"first genuine c6 READ did not actually become owed on low half source lane0");
        need(job.child==1&&job.guard_done==4&&guard_transfers[0]==2&&guard_transfers[1]==2&&
             debt[M0WR].phy&&debt[M1WR].phy&&debt[M0RD].phy&&debt[M1RD].phy&&job.requests==1,
             "first true payload READ came before genuine canonical metadata publication and fetch");
    }
    void audit_during_payload() {
        phase="actual c6 first read held, genuine separate scalar canonical metadata and bulk peer read";
        d.s64_araddr=audit_addr;d.s64_arid=audit_id;d.s64_arvalid=1;audit_offer=true;
        d.s_araddr=peer_addr;d.s_arid=peer_id;d.s_arvalid=1;peer_offer=true;
        until([&]{return d.s64_rvalid&&d.s_rvalid;},"actual scalar audit and separate peer bulk did not independently complete");
        step(8);
        d.s64_rready=1;tick();d.s64_rready=0;
        d.s_rready=1;tick();d.s_rready=0;
        need(audit_r==1&&peer_r==1&&payload_owed()&&first_read_hold>=8&&!job.bytes_fed&&!job.commits,
             "ordinary audits did not physically pay separately while actual stock payload remained owed");
    }
    void verify_members() {
        for(unsigned r=0;r<2;++r) {
            const auto &m=job.member[r];
            need(m.admitted==1&&m.claimed==1&&m.posted==1&&m.expect_write==1&&m.arrival_write==1&&
                 m.version==1&&m.empty_polls>0&&m.seq_read==1&&m.status_read==1&&m.firmware_out==1&&
                 m.ack_accepted==1&&m.exit_returns==1&&m.owner_drains==1&&m.mailbox_releases==1&&m.member_done==1&&
                 m.ordinary_loads==1&&m.ordinary_returns==1&&m.backing_writes==1&&m.flush_i==1&&m.flush_d==1&&
                 m.flush_i_return==1&&m.flush_d_return==1&&m.dcr_receipts==1&&m.held_flush==hold&&
                 recovered_output[0][r]==m.output()&&!ordinary_posted[r]&&!ip[r]&&!dp[r]&&!local_tag[r]&&
                 (job.media_error()?(!m.waiter&&!m.wait_write&&!m.wakes&&!m.tx_write&&!m.local_returns&&m.pc_hits[fail_i]==1):
                     (m.wait_write==1&&m.tx_write==1&&m.wakes==1&&m.local_returns==1&&m.stalled==hold)),
                 "real firmware/board/I/D/LMEM/ACK/drain role obligations were not exactly reconciled");
        }
    }
    void verify_media_close() {
        const auto want=mode==Good?good_limit:error_limit;
        for(unsigned l=0;l<lanes;++l)need(!live[l]&&lane_cursor[l]==want[l],"unpaid or missing real striped native packet");
        for(unsigned i=0;i<Events;++i) {
            const auto x=static_cast<Event>(i);
            const bool wanted=mode==Good||x<=P0RD;
            need(debt[x].tag.has_value()==wanted&&debt[x].phy==wanted&&debt[x].native==wanted&&
                 debt[x].returned==wanted&&debt[x].upstream==wanted,
                 "exact selected live media debts did not match admitted source/metadata/payload scope");
        }
        need(job.boot_words==20&&job.boot_starts==1&&job.host==1&&job.launches==1&&
             job.child==1&&job.engine==1&&job.aggregate==1&&job.physical_events==5&&job.relays==3&&
             job.results==3&&job.raw==1&&job.raw_hold>=hold&&
             job.guard==job.n_guard()&&job.guard_done==job.guard&&job.commits==job.bank_total()&&
             guard_transfers==guard_returns&&fill_b==1&&fill_capture==1&&fill_req==1&&fill_rsp==1&&
             fill_wr_hold>=9&&fill_b_hold>=8&&loan_count==1&&!d.span_busy&&
             backing[Src]==encode(fill_data)&&backing[Meta0]==encode(descriptor(0,0))&&
             backing[Meta1]==encode(descriptor(0,1))&&backing[Peer]==initial_code[Peer],
             "exact original source/metadata/stock or authentic model codeword final accounting changed");
    }
    void mounted() {
        fill();start_job();
        if(mode==Good)audit_during_payload();
        else step(12);
        phase=mode==Good?"true decoded writes, two distinct real RV64 stock WAIT and retire":
                         "genuine first payload READ failure on real physical token";
        release_payload0=true;
        if(mode==FirstMedia) {
            until([&]{return d.feed_error&&job.returned==1;},"matching failed first payload did not settle real narrow feed error");
            finish_member(job,0);finish_member(job,1);
        } else {
            until([&]{return ip[1]&&ip[1]->address==wait_pc&&!ip[1]->flush&&job.member[1].status_read==1;},
                  "authentic peer WAIT instruction request missing");
            own_success(job,0);finish_member(job,0);
            for(unsigned n=0;n<hold;++n) {
                need(job.member[0].member_done==1&&job.member[0].wakes==1&&!job.member[1].waiter&&
                     !job.member[1].member_done&&ip[1]&&ip[1]->address==wait_pc&&!d.i_rsp_valid[1]&&
                     !bit(d.tile_ipath_idle,1)&&bit(d.tile_sealed,0)&&!bit(d.tile_sealed,1)&&
                     !d.raw_valid&&!d.submit_ready&&d.member_lease[0]&&d.member_lease[1]&&!d.loan_release_valid,
                     "one real stock home did not finish independently of the actual held peer WAIT");
                ++job.member[0].peer_held;tick();
            }
            hold_wait_fetch[1]=false;own_success(job,1);finish_member(job,1);
        }
        until([&]{return d.raw_valid;},"both real original stock members never yielded genuine outward receipt");
        for(unsigned n=0;n<hold;++n){
            need(d.raw_valid&&!d.submit_ready&&!d.group_retire_fire&&!d.loan_release_valid&&d.fill_lease_active&&
                 d.member_lease[0]&&d.member_lease[1],"held original group response authorized early source release/reuse");
            tick();
        }
        d.raw_ready=1;until([&]{return job.raw==1;},"original actual group receipt did not pay");d.raw_ready=0;
        if(mode==Good) {
            until([&]{return release_checks==1&&!d.fill_lease_active&&!d.lease_active&&!d.loan_adapter_active;},
                  "matching real group retire/loan release chain did not close");
            step(8);
            need(pre_hold>=10&&pre_i_paid==1&&pre_d_paid==1&&pre_dcr_paid==1&&
                 release_req==1&&release_checks==1&&job.group_retires==1&&!loan_live&&loan_hold>=10&&
                 job.member[0].peer_held==hold&&audit_r==1&&peer_r==1&&first_read_hold>=8&&
                 job.bytes_fed==30&&job.decoded_bytes==48&&job.codec_done==1&&job.banks[0]==6&&job.banks[2]==6&&
                 phy_reads==9&&phy_writes==3&&!phy_errors&&native_retire==12&&guard_admits==12,
                 "mounted exact low loan, both stock closes, count or independent physical witnesses did not reconcile");
        } else {
            arm(witness_epoch+1);
            for(unsigned n=0;n<hold;++n)tick();
            need(!pre_hold&&!audit_r&&!peer_r&&first_read_hold>=12&&
                 !job.bytes_fed&&!job.decoded_bytes&&!job.codec_done&&!job.commits&&!job.group_retires&&
                 phy_reads==3&&phy_writes==3&&phy_errors==1&&native_retire==6&&guard_admits==6&&
                 !release_req&&!release_checks&&loan_live&&d.fill_lease_active&&d.lease_active&&
                 d.group_quarantined&&d.loan_adapter_quarantined&&d.fill_arm_valid&&!d.fill_arm_ready&&
                 !d.loan_release_valid&&!d.submit_ready&&arm_count==1,
                 "typed first-read stock failure acquired new credit or released the real protected owner");
        }
        verify_members();verify_media_close();
        std::cout<<"PASS dxa_v2_rv64_guarded_role_pair_rs_host_tile_"<<(mode==Good?"mounted":"first_payload_media_error")
                 <<" checks="<<checks<<" cycles="<<cycles<<" fill_aw="<<fill_aw<<" fill_w="<<fill_w<<" fill_b="<<fill_b
                 <<" fill_wr_hold="<<fill_wr_hold<<" fill_b_hold="<<fill_b_hold<<" loans="<<loan_count<<" loan_hold="<<loan_hold
                 <<" pre_i_paid="<<pre_i_paid<<" pre_d_paid="<<pre_d_paid<<" pre_dcr_paid="<<pre_dcr_paid<<" prebind_hold="<<pre_hold
                 <<" first_payload_hold="<<first_read_hold<<" scalar_audit_r="<<audit_r<<" peer_r="<<peer_r
                 <<" payload_reads="<<guard_returns[2]<<" decoded_bytes="<<job.decoded_bytes<<" bank_commits="<<job.commits
                 <<" stock_waits="<<(job.member[0].wait_write+job.member[1].wait_write)
                 <<" stock_txbar="<<(job.member[0].tx_write+job.member[1].tx_write)
                 <<" stock_wakes="<<(job.member[0].wakes+job.member[1].wakes)
                 <<" stock_loads="<<(job.member[0].local_returns+job.member[1].local_returns)
                 <<" owner_drains="<<(job.member[0].owner_drains+job.member[1].owner_drains)
                 <<" group_retires="<<job.group_retires<<" release_takes="<<release_req<<" release_checks="<<release_checks
                 <<" phy_reads="<<phy_reads<<" phy_writes="<<phy_writes<<" phy_errors="<<phy_errors
                 <<" native_returns="<<native_retire<<" guard_admits="<<guard_admits<<'\\n';
    }
    void wrong() {
        phase="wrong first format with real held arm, stock job and original host inputs";
        d.s64_wvalid=1;d.s64_wlast=1;d.s64_wstrb=0xff00;pack(d.s64_wdata,fill_data);
        step(4);
        need(old_cold_w==4&&!d.scalar_w_buffer_valid,"real cold early W captured without AW or mount");
        arm(witness_epoch);stock_offer();full_aw();full_w();
        d.s_arvalid=1;d.s_araddr=peer_addr;d.s_arid=peer_id;peer_offer=true;
        d.s_bready=d.s_rready=d.s64_bready=d.s64_rready=d.raw_ready=1;
        step(7);
        d.media_format=0;d.media_format_valid=1;
        until([&]{return d.media_format_fault;},"wrong actual first format never became sticky");
        d.media_format=rs_format;d.media_format_valid=1;
        until([&]{return refs_closed[0]&&refs_closed[1]&&refs_closed[2]&&refs_closed[3];},
              "closed mounting blocked an actual physical REF");
        step(8);
        need(!arm_count&&!loan_count&&!job.host&&!release_req&&!d.fill_arm_ready&&!d.submit_ready&&!d.loan_valid&&
             d.fill_arm_valid&&d.submit_valid&&d.s_awvalid&&d.s_wvalid&&d.s_arvalid&&d.s64_wvalid&&
             d.media_format_valid&&d.media_format_fault&&d.media_format==rs_format&&!d.media_format_ready&&
             !phy_reads&&!phy_writes&&!native_retire&&!guard_admits&&backing==initial_code,
             "wrong first format captured host/stock/debt or withdrew a genuine denied offer");
        std::cout<<"PASS dxa_v2_rv64_guarded_role_pair_rs_host_tile_wrong_first checks="<<checks<<" cycles="<<cycles
                 <<" format_accepts="<<format_count<<" arms="<<arm_count<<" loans="<<loan_count<<" jobs="<<job.host
                 <<" cold_early_w="<<old_cold_w<<" phy_reads="<<phy_reads<<" phy_writes="<<phy_writes
                 <<" ref0="<<refs_closed[0]<<" ref1="<<refs_closed[1]<<" ref2="<<refs_closed[2]<<" ref3="<<refs_closed[3]<<'\\n';
        // All offered and denied tuples remain unchanged through process exit.
    }
public:
    explicit Bench(Mode m):mode(m) {job.failed=m==FirstMedia;}
    void run() {init();if(mode==Wrong)wrong();else mounted();d.final();}
};
} // namespace

int main(int argc,char **argv) {
    Mode mode=Good;
    if(argc==2){
        const std::string flag(argv[1]);
        if(flag=="--first-payload-media-error")mode=FirstMedia;
        else if(flag=="--wrong-first")mode=Wrong;
        else{std::cerr<<"unknown P96 mode "<<flag<<'\\n';return 2;}
    } else if(argc!=1)return 2;
    Verilated::commandArgs(argc,argv);
    try{Bench b(mode);b.run();return 0;}
    catch(const std::exception& e){std::cerr<<"FAIL dxa_v2_rv64_guarded_role_pair_rs_host_tile "<<e.what()<<'\\n';return 1;}
}
"""


def project(p66: bytes,p95: bytes) -> bytes:
    a=exact(p66,P66_SHA,"P66 stock")
    b=exact(p95,P95_SHA,"P95 RS")
    head=a[:a.index("struct Native {")]
    head=head[:head.index("Beat memory(unsigned beat)")]
    head=swap(head,"""// Actual production two-island tile on public board interfaces only.
// Stock suppliers, paired engine, mailbox and SRAM commits are passive traces.""",
              """// Real mounted source fill, one shared RS fabric, and two untouched stock islands.
// Board suppliers are modeled; stock, mailbox, SRAM and source retirement are passive.""")
    head=swap(head,'#include "Vtb_dxa_v2_rv64_guarded_role_pair_tile_top.h"',
              '#include "Vtb_dxa_v2_rv64_guarded_role_pair_rs_host_tile_top.h"')
    head=swap(head,"#include <array>","#include <algorithm>\n#include <array>")
    head=swap(head,"constexpr unsigned addr(unsigned j){return 0x534+j*0x80;}",
              "constexpr unsigned addr(unsigned){return 0x3008;}")
    head=swap(head,"reads{{{0,2},{4,3},{12,3},{20,3},{28,1}}};",
              "reads{{{0,3},{8,3},{16,3},{24,2},{28,1}}};")
    head=swap(head,"addr(0)+reads[2].off==0x540&&addr(1)+reads[2].off==0x5c0",
              "addr(0)+reads[2].off==0x3018&&addr(0)+reads[4].off==0x3024")
    rs=section(b,"Beat pattern(unsigned seed) {","struct Ticket {")
    orig_types=section(a,"struct Native {","struct Flight {")
    members=section(a,"struct Member {","class Bench {")
    members=swap(members,"    bool allow_exit=false;","    bool allow_exit=false,failed=false;")
    members=swap(members,"bool media_error() const {return group==2;}","bool media_error() const {return failed;}")
    members=swap(members,"media_error()?32:48","media_error()?0:48",2)
    members=swap(members,"    unsigned index;\n","    unsigned index;\n    bool failed=false;\n")
    members=swap(members,"bool media_error() const {return index==2;}","bool media_error() const {return failed;}")
    members=swap(members,"return media_error()?3:5;","return media_error()?1:5;")
    board_members=section(a,"    std::array<bool,2> receptive{};","    void need(bool ok")
    pacing=section(a,"    void need(bool ok","    void offer(unsigned j)")
    pacing=swap(pacing," (active?std::to_string(active->index):\"none\")+\" \"+message);",
                " (active?std::to_string(active->index):\"none\")+\" phase=\"+phase+\" \"+message);")
    banks=section(a,"    void banks(Job& j)","    void transfer(Job& j)")
    transfers=section(a,"    void transfer(Job& j)","    Native source_terminal()")
    transfers=swap(transfers,"const bool error=j.media_error()&&j.returned==2;",
                   "const bool error=j.media_error()&&j.returned==0;")
    transfers=swap(transfers,"const unsigned n=j.media_error()?32:48;","const unsigned n=j.media_error()?0:48;")
    proj=section(a,"    Native source_terminal()","    unsigned pc_index(Quad address)")
    proj=swap(proj,"==(j.armed()?5:0)&&!flight",
              "==(j.armed()?5:0)&&j.guard_done==j.n_guard()")
    stock=section(a,"    unsigned pc_index(Quad address)","    void tick() {")
    stock_close=section(a,"    void dcr(unsigned r,bool wr,Word data)","    void run_job(Job& j)")
    result="".join((head,rs,orig_types,GEOM,members,"class Bench {\n",MODEL_STATE,board_members,pacing,
                    MODEL,MEDIA,HOST,PREBIND,banks,transfers,proj,stock,TICK,stock_close,CASE))
    return result.encode("utf-8")


def derive(p66: bytes,p95: bytes) -> bytes:
    b=project(p66,p95)
    if hashlib.sha256(b).hexdigest()!=OUTPUT_SHA:
        raise ValueError("P96 projected C++ differs from its sealed exact receipt")
    return b


def main() -> int:
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("p66_cpp",type=Path)
    p.add_argument("p95_cpp",type=Path)
    p.add_argument("out_dir",nargs="?",type=Path,help="fresh output directory")
    p.add_argument("--check",action="store_true",help="validate without writing")
    a=p.parse_args()
    if a.check==(a.out_dir is not None):
        p.error("set exactly one of a fresh output directory or --check")
    b=derive(a.p66_cpp.read_bytes(),a.p95_cpp.read_bytes())
    if not a.check:
        a.out_dir.mkdir(exist_ok=False)
        with (a.out_dir/OUTPUT_NAME).open("xb") as out:out.write(b)
    print(f"{OUTPUT_SHA} {len(b)} {OUTPUT_NAME}")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
