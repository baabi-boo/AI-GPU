#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive the exact two-beat P103 stock Snappy bench from verified P101.

Keep the authentic stock I/D, KMU, barrier, mailbox and retirement model.
The checked deltas introduce a 128-byte AXI fill, the independent 70-byte
literal/copy oracle and a matched modeled upper READ error. The partial
prefix is cross-checked against real selected SRAM/commit handshakes, not
inferred from requested input. A pure inverse validates the byte edit trace.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
from pathlib import Path
import re

SOURCE = (
    "tb_dxa_v2_rv64_guarded_role_pair_rs_host_snappy_tile.cpp",
    "fc38c2100ad298a810df53db755c1c07666abb6200a223aa89bac70645fae07e",
    103494,
)
TARGET = (
    "tb_dxa_v2_rv64_guarded_role_pair_rs_host_burst_snappy_tile.cpp",
    "14f9add24d69b8d3e20050df686a8d4101620118f3779883cd6b049abb5a22e0",
    111147,
)

# Each local edit has a unique / exact-count context after the prior edit.
# Sections retain immutable boundary lines and only replace the body.
_PATCHES = (
    ("replace", "dxa_v2_rv64_guarded_role_pair_rs_host_snappy_tile",
     "dxa_v2_rv64_guarded_role_pair_rs_host_burst_snappy_tile",
     5),
    ("replace", "Malformed",
     "UpperMedia",
     8),
    ("replace", "malformed()",
     "media_error()",
     31),
    ("replace", "run_malformed_tail",
     "run_upper_read",
     2),
    ("replace", "bad_tail_hold",
     "upper_read_hold",
     5),
    ("replace", "release_bad_tail",
     "release_upper_read",
     4),
    ("replace", "tail_owed",
     "upper_owed",
     3),
    ("replace", "// Profile-specific raw Snappy on the mounted P96 fill/loan and two stock islands.",
     "// Two-beat raw Snappy on a real mounted host-burst loan and two stock islands.",
     1),
    ("replace", "selected=5, width=48, budget=12000, timeout=3200;",
     "selected=5, width=72, budget=12000, timeout=3200;",
     1),
    ("section", "constexpr unsigned addr(unsigned)",
     "constexpr Word bne(",
     r"""constexpr unsigned addr(unsigned){return 0x3018;}
constexpr unsigned row_base(unsigned){return 0x160/32;}
constexpr unsigned codec_snappy=1, dxa_gmem_error=3;
constexpr unsigned frame_bytes=70, literal_bytes=64, lower_input_bytes=40, lower_literal_bytes=37;
constexpr unsigned full_lower_prefix=(lower_literal_bytes/8)*8;
constexpr Byte literal(unsigned i) {return Byte((37u*i)^(i>>2)^0xa6u);}
constexpr Byte decoded(unsigned,unsigned i) {return literal(i<literal_bytes?i:i-8);}
constexpr Quad decoded_word(unsigned j,unsigned i) {
    Quad value=0;
    for(unsigned n=0;n<8;++n)value|=Quad(decoded(j,8*i+n))<<(8*n);
    return value;
}
constexpr unsigned stock_probe_offset(unsigned r){return r?0x1a0:0x160;}
constexpr Quad stock_probe(unsigned r){return decoded_word(0,(stock_probe_offset(r)-0x160)/8);}
static_assert(stock_probe(0)==0xa4791e33c9ec83a6ULL&&stock_probe(1)==0xb25f78052fca95b0ULL
              &&stock_probe_offset(1)+8==0x160+width);
// Authentic stock LD probes the final upper-derived word for role 1.
"""),
    ("replace", "    0x03000393u,                  // 20: li   t2, 48 (expected successful byte count)",
     "    0x04800393u,                  // 20: li   t2, 72 (expected successful byte count)",
     1),
    ("replace", "stock_probe_ld(1)==0x1784b603u",
     "stock_probe_ld(1)==0x1a04b603u",
     1),
    ("section", "struct Slice {unsigned off, size;};",
     "template<std::size_t N> Quad le(",
     r"""struct Slice {unsigned off, size;};
constexpr std::array<Slice,10> reads{{
    {0,3},{8,3},{16,3},{24,3},{32,3},{40,3},{48,3},{56,3},{64,2},{68,1}
}};
constexpr std::array<Byte,frame_bytes> build_frame() {
    std::array<Byte,frame_bytes> raw{};
    raw[0]=0x48; raw[1]=0xf0; raw[2]=0x3f;
    for(unsigned i=0;i<literal_bytes;++i)raw[3+i]=literal(i);
    raw[67]=0x1e; raw[68]=0x08; raw[69]=0;
    return raw;
}
constexpr auto good_frame=build_frame();
constexpr Byte frame(unsigned off) {return good_frame[off];}
static_assert(good_frame.size()==70&&addr(0)+reads[4].off==0x3038&&
              addr(0)+reads[5].off==0x3040&&addr(0)+reads[9].off==0x305c&&
              good_frame[67]==0x1e&&good_frame[68]==0x08&&
              lower_literal_bytes==lower_input_bytes-3&&full_lower_prefix==32);
"""),
    ("replace", "    d[26]=6; d[94]=48; d[98]=30;",
     "    d[26]=9; d[94]=width; d[98]=frame_bytes;",
     1),
    ("section", "constexpr Quad fill_addr=0x3000,",
     "enum Command : unsigned {Act,Pre,Rd,Wr,Ref};",
     r"""constexpr Quad fill_addr=0x3000, fill_upper_addr=0x3040, fill_end=0x3080;
constexpr Quad desc_addr=0x3180, desc_end=0x3200, peer_addr=0x3140, audit_addr=0x3188;
constexpr Word witness_epoch=0x0101005a;
constexpr unsigned pre_role=1;
static_assert(addr(0)==fill_addr+24&&addr(0)+lower_input_bytes==fill_upper_addr&&
              addr(0)+frame_bytes==0x305e&&addr(0)+frame_bytes<=fill_end&&
              fill_addr+128==fill_end&&desc_addr+128==desc_end&&((audit_addr>>3)&7)==1);
enum Image { SrcLo, SrcHi, Meta0, Meta1, Peer, Images };
constexpr std::array<Quad,Images> physical{fill_addr,fill_upper_addr,desc_addr,desc_addr+64,peer_addr};
constexpr unsigned stripe(Image i) {return unsigned((physical[i]>>6)&3);}
constexpr unsigned local(Image i) {return unsigned(physical[i]>>8);}
static_assert(stripe(SrcLo)==0&&stripe(SrcHi)==1&&local(SrcLo)==0x30&&local(SrcHi)==0x30&&
              stripe(Meta0)==2&&stripe(Meta1)==3&&stripe(Peer)==1&&
              local(Peer)==0x31&&local(Meta0)==0x31&&local(Meta1)==0x31);
enum Event { FillLoWR, FillHiWR, M0WR, M1WR, M0RD, M1RD, P0RD, P1RD, P2RD, P3RD, P4RD,
             P5RD, P6RD, P7RD, P8RD, P9RD, AuditRD, PeerRD, Events };
constexpr Event fill_event(unsigned i) {return i?FillHiWR:FillLoWR;}
constexpr bool fill_write(Event x) {return x==FillLoWR||x==FillHiWR;}
constexpr unsigned fill_index(Event x) {return x==FillHiWR?1u:0u;}
struct Media {Image image; unsigned client; bool wr;};
constexpr std::array<Media,Events> event{{
    {SrcLo,writer,true},{SrcHi,writer,true},{Meta0,4,true},{Meta1,4,true},{Meta0,5,false},{Meta1,5,false},
    {SrcLo,6,false},{SrcLo,6,false},{SrcLo,6,false},{SrcLo,6,false},{SrcLo,6,false},
    {SrcHi,6,false},{SrcHi,6,false},{SrcHi,6,false},{SrcHi,6,false},{SrcHi,6,false},
    {Meta0,scalar,false},{Peer,0,false}
}};
using LaneOrder=std::array<std::array<Event,7>,lanes>;
constexpr LaneOrder good_order{{
    {FillLoWR,P0RD,P1RD,P2RD,P3RD,P4RD,Events},
    {FillHiWR,PeerRD,P5RD,P6RD,P7RD,P8RD,P9RD},
    {M0WR,M0RD,AuditRD,Events,Events,Events,Events},{M1WR,M1RD,Events,Events,Events,Events,Events}
}};
constexpr LaneOrder error_order{{
    {FillLoWR,P0RD,P1RD,P2RD,P3RD,P4RD,Events},
    {FillHiWR,P5RD,Events,Events,Events,Events,Events},
    {M0WR,M0RD,Events,Events,Events,Events,Events},{M1WR,M1RD,Events,Events,Events,Events,Events}
}};
constexpr std::array<unsigned,lanes> good_limit{6,7,3,2}, error_limit{6,2,2,2}, wrong_limit{};
"""),
    ("replace", r"""    bool allow_exit=false,failed=false;
""",
     r"""    bool allow_exit=false,failed=false;
    unsigned failed_prefix=0;
""",
     1),
    ("replace", "    unsigned count(unsigned) const {return media_error()?0:48;}",
     "    unsigned count(unsigned) const {return media_error()?failed_prefix:width;}",
     1),
    ("replace", "    Quad typed() const {return (Quad(media_error()?dxa_de_error:0)<<32)|count(0);}",
     "    Quad typed() const {return (Quad(media_error()?dxa_gmem_error:0)<<32)|count(0);}",
     1),
    ("replace", "    unsigned n_reads() const {return reads.size();}",
     "    unsigned n_reads() const {return media_error()?6u:reads.size();}",
     1),
    ("replace", "    unsigned count(unsigned c) const {return c==1?0:media_error()?0:48;}",
     "    unsigned count(unsigned c) const {return c==1?0:member[c/2].count(c);}",
     1),
    ("replace", "    unsigned bank_total() const {return (count(0)+count(2))/8;}",
     r"""    unsigned bank_total() const {return (count(0)+count(2))/8;}
    unsigned bank_limit() const {return 2*(media_error()?full_lower_prefix:width)/8;}""",
     1),
    ("replace", "    unsigned engine_status() const {return media_error()?dxa_de_error:0;}",
     "    unsigned engine_status() const {return media_error()?dxa_gmem_error:0;}",
     1),
    ("replace", "    unsigned codec_status() const {return media_error()?snappy_distance:0;}",
     "    unsigned codec_status() const {return 0;}",
     1),
    ("replace", "    Beat fill_data{},audit_data{};",
     r"""    std::array<Beat,2> fill_data{};
    Beat audit_data{};""",
     1),
    ("replace", "    unsigned cycles=0,checks=0,phy_reads=0,phy_writes=0,native_retire=0,guard_admits=0;",
     "    unsigned cycles=0,checks=0,phy_reads=0,phy_writes=0,phy_errors=0,native_retire=0,guard_admits=0;",
     1),
    ("replace", "    unsigned fill_wr_hold=0,fill_b_hold=0,loan_count=0,loan_hold=0,release_req=0,release_checks=0;",
     r"""    std::array<unsigned,2> fill_wr_hold{};
    unsigned fill_b_hold=0,fill_guard_done=0,loan_count=0,loan_hold=0,release_req=0,release_checks=0;""",
     1),
    ("replace", "    bool release_fill=false,release_payload0=false,release_upper_read=false,fill_guard_w=false,fill_guard_done=false;",
     r"""    std::array<bool,2> release_fill{};
    bool release_payload0=false,release_upper_read=false;""",
     1),
    ("section", "    bool fill_owed() const",
     "    void drive_phy()",
     r"""    bool fill_owed(unsigned i) const {return has_phy(fill_event(i))&&!release_fill[i];}
    bool payload_owed() const {return has_phy(P0RD)&&!release_payload0;}
    bool upper_owed() const {return has_phy(P5RD)&&!release_upper_read;}
    bool media_failed(Event x) const {return mode==UpperMedia&&x==P5RD;}
    unsigned client(Event x) const {
        if(x!=PeerRD)return event[x].client;
        if(!peer_slot)throw std::logic_error("peer has no actual read slot");
        return first_reader+*peer_slot;
    }
    Beat event_data(Event x) const {
        switch(event[x].image) {
            case SrcLo:return fill_data[0];
            case SrcHi:return fill_data[1];
            case Meta0:return descriptor(0,0);
            case Meta1:return descriptor(0,1);
            case Peer:return initial_data[Peer];
            default:throw std::logic_error("invalid native event image");
        }
    }
    Beat terminal_data(Event x) const {
        return (event[x].wr||media_failed(x))?Beat{}:event_data(x);
    }
    unsigned expect_count(unsigned l) const {
        return (mode==Good?good_limit:mode==UpperMedia?error_limit:wrong_limit)[l];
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
        fill_data[0]=pattern(0xc7);fill_data[1]=pattern(0x9d);
        for(unsigned i=0;i<frame_bytes;++i){
            const auto offset=unsigned(addr(0)-fill_addr)+i;
            fill_data[offset/64][offset%64]=frame(i);
        }
        auto m0=descriptor(0,0);
        for(unsigned i=0;i<8;++i)audit_data[8+i]=m0[8+i];
        need(encode(fill_data[0])!=initial_code[SrcLo]&&encode(fill_data[1])!=initial_code[SrcHi]&&
             encode(fill_data[0])!=encode(fill_data[1])&&encode(m0)!=initial_code[Meta0]&&
             encode(descriptor(0,1))!=initial_code[Meta1]&&le(audit_data,8,8)==addr(0),
             "two source beat/metadata sentinels or exact scalar lane audit weak");
    }
"""),
    ("replace", r"""            if((x==FillWR&&!release_fill)||(x==P0RD&&!release_payload0)||
               (x==P4RD&&mode==UpperMedia&&!release_upper_read))continue;""",
     r"""            if((fill_write(x)&&!release_fill[fill_index(x)])||(x==P0RD&&!release_payload0)||
               (x==P5RD&&!release_upper_read))continue;""",
     1),
    ("replace", r"""            if(event[x].wr)d.phy_cpl_write|=1u<<l;
            pack(d.phy_cpl_rcode[l],event[x].wr?Code{}:f.snapshot);""",
     r"""            if(event[x].wr)d.phy_cpl_write|=1u<<l;
            if(media_failed(x))d.phy_cpl_error|=1u<<l;
            pack(d.phy_cpl_rcode[l],event[x].wr?Code{}:f.snapshot);""",
     1),
    ("replace", "bit(d.phy_cpl_write,l)==m.wr&&!bit(d.phy_cpl_error,l)&&",
     "bit(d.phy_cpl_write,l)==m.wr&&bit(d.phy_cpl_error,l)==media_failed(x)&&",
     1),
    ("replace", "                if(m.wr){need(backing[m.image]==initial_code[m.image],\"premature physical WRITE modification\");backing[m.image]=f.snapshot;}",
     r"""                if(media_failed(x)) {
                    need(!m.wr&&x==P5RD&&backing[SrcHi]==encode(fill_data[1]),
                         "upper fault did not pay one actual READ with unchanged clean uploaded data");
                    ++phy_errors;
                }
                if(m.wr){need(backing[m.image]==initial_code[m.image],"premature physical WRITE modification");backing[m.image]=f.snapshot;}""",
     1),
    ("section", "    Event stock_event(unsigned i) const {",
     "    void sample_stock_req(Job *j)",
     r"""    Event stock_event(unsigned i) const {
        if(i>=4+reads.size())throw std::logic_error("unowned frozen stock guard operation index");
        if(i<4)return static_cast<Event>(M0WR+i);
        return static_cast<Event>(P0RD+i-4);
    }
"""),
    ("replace", r"""                 !bit(d.guard_rsp_error,p)&&
                 unpack<64>(d.guard_rsp_data[p])==(m.wr?Beat{}:event_data(x))&&""",
     r"""                 bit(d.guard_rsp_error,p)==media_failed(x)&&
                 unpack<64>(d.guard_rsp_data[p])==terminal_data(x)&&""",
     1),
    ("replace", r"""                     !bit(d.bridge_rsp_corrected,c)&&!bit(d.bridge_rsp_error,c)&&
                     unpack<64>(d.bridge_rsp_data[c])==(m.wr?Beat{}:event_data(x)),""",
     r"""                     !bit(d.bridge_rsp_corrected,c)&&bit(d.bridge_rsp_error,c)==media_failed(x)&&
                     unpack<64>(d.bridge_rsp_data[c])==terminal_data(x),""",
     1),
    ("replace", "                if(x==FillWR){need(d.lease_fill_rsp_fire,\"actual selected clean fill returned but observer missing\");++fill_rsp;}",
     r"""                if(fill_write(x)){
                    need(d.lease_fill_rsp_fire&&fill_rsp==fill_index(x),
                         "wrong original clean fill return role or premature credit");
                    ++fill_rsp;
                }""",
     1),
    ("replace", "                const auto x=lane_order[l][lane_cursor[l]];const auto &m=event[x];",
     "                const auto x=(mode==Good?good_order:error_order)[l][lane_cursor[l]];const auto &m=event[x];",
     1),
    ("replace", r"""                     !bit(d.lane_native_rsp_corrected,l)&&!bit(d.lane_native_rsp_error,l)&&
                     unpack<64>(d.lane_native_rsp_data[l])==(m.wr?Beat{}:event_data(x)),""",
     r"""                     !bit(d.lane_native_rsp_corrected,l)&&bit(d.lane_native_rsp_error,l)==media_failed(x)&&
                     unpack<64>(d.lane_native_rsp_data[l])==terminal_data(x),""",
     1),
    ("replace", "             bool(d.lease_aw_fire)==bool(d.writer_aw_take)&&bool(d.lease_b_fire)==bool(d.s_bvalid&&d.s_bready)&&",
     r"""             bool(d.lease_aw_fire)==bool(d.writer_aw_take)&&bool(d.lease_w_fire)==bool(d.writer_w_take)&&
             bool(d.lease_b_fire)==bool(d.s_bvalid&&d.s_bready)&&""",
     1),
    ("replace", "        if(!d.fill_source_write_paid)need(!d.fill_source_prepared||fill_b,\"unqualified mounted source unexpectedly prepared\");",
     r"""        need(fill_rsp<=2,"extra owned host guarded write response");
        const unsigned paid=release_checks?0u:fill_rsp;
        need(d.fill_source_write_paid_mask==((1u<<paid)-1)&&d.fill_source_paid_prefix_bytes==64*paid&&
             bool(d.fill_source_write_paid)==(paid==2),
             "protected upload credits did not follow the exact lower and upper matched clean returns");
        if(paid!=2)need(!d.fill_source_prepared&&!d.loan_valid,"unqualified mounted source unexpectedly prepared");""",
     1),
    ("replace", "d.s_awid==fill_id&&d.s_awlen==0&&",
     "d.s_awid==fill_id&&d.s_awlen==1&&",
     1),
    ("section", "        if(d.writer_w_take) {",
     "        if(bit(d.exchange_req_valid,1)) {",
     r"""        if(d.writer_w_take) {
            need(fill_aw==1&&fill_w<2&&bool(d.s_wlast)==(fill_w==1)&&d.s_wstrb==~Quad(0)&&
                 unpack<64>(d.s_wdata)==fill_data[fill_w]&&fill_rsp==fill_w&&fill_guard_done==fill_w,
                 "true full-strobe lower/upper W lost original AW ordinal or advanced before lower pay");
            ++fill_w;
        }
        if(d.lease_permit_source_fill) {
            need(fill_capture<2&&fill_w==fill_capture+1&&d.lease_permit_source_beat==(physical[event[fill_event(fill_capture)].image]>>6),
                 "protected source qualification was not tied to its own captured W and exact beat");
        } else need(!d.lease_permit_source_beat,"unowned source beat permission");
        if(bit(d.exchange_req_valid,0)) {
            need(fill_capture<2&&fill_w==fill_capture+1,"unsolicited or early protected full WRITE");
            const auto x=fill_event(fill_capture);const auto &m=event[x];
            need(d.exchange_req_beat[0]==(physical[m.image]>>6)&&d.exchange_req_op[0]==write&&
                 d.exchange_req_strobe[0]==~Quad(0)&&unpack<64>(d.exchange_req_data[0])==fill_data[fill_capture]&&
                 !debt[x].tag,"actual approved upstream fill lost its physical beat or exact original full W");
            if(bit(d.exchange_req_fire,0)) {
                need(d.bulk_filter_fill_capture&&d.lease_permit_source_fill&&
                     (fill_capture==0||(debt[FillLoWR].upstream&&d.fill_source_write_paid_mask==1)),
                     "real protected WRITE capture was not authorized after its own earlier debt");
                debt[x].tag=unsigned(d.exchange_req_tag[0]);++fill_capture;
            }
        }
"""),
    ("replace", r"""            need(fill_w==1&&!fill_b&&fill_guard_done&&debt[FillWR].phy&&h==BHead{fill_id,okay}&&
                 (!held_b||*held_b==h)&&!d.fill_source_b_paid,
                 "original source B lacked actual matching native/PHY and typed lower receipt");""",
     r"""            need(fill_w==2&&!fill_b&&fill_guard_done==2&&debt[FillLoWR].phy&&debt[FillHiWR].phy&&
                 d.fill_source_write_paid_mask==3&&d.fill_source_paid_prefix_bytes==128&&h==BHead{fill_id,okay}&&
                 (!held_b||*held_b==h)&&!d.fill_source_b_paid,
                 "original source B preceded both actual physical and typed protected WRITE credits");""",
     1),
    ("section", "    void frontend_terminals() {",
     "    void observe_composition()",
     r"""    void frontend_terminals() {
        for(unsigned q=0;q<2;++q)if(bit(d.exchange_rsp_valid,q)){
            need(q!=0||fill_guard_done<2,"extra original AXI source guard receipt");
            const auto x=q==0?fill_event(fill_guard_done):AuditRD;const auto &m=event[x];
            need(debt[x].returned&&!debt[x].upstream&&debt[x].tag==unsigned(d.exchange_rsp_tag[q])&&
                 d.exchange_rsp_op[q]==(m.wr?write:read)&&!bit(d.exchange_rsp_corrected,q)&&
                 !bit(d.exchange_rsp_error,q)&&unpack<64>(d.exchange_rsp_data[q])==terminal_data(x),
                 "actual filtered host terminal did not pay its exact previously forwarded real write/read");
            if(bit(d.exchange_rsp_fire,q)){debt[x].upstream=true;if(q==0)++fill_guard_done;}
        }
        if(d.lease_fill_req_fire){
            need(fill_req<2&&debt[fill_event(fill_req)].forwarded&&fill_capture==fill_req+1,
                 "new lease fill request did not observe the exact existing c0 guard operation");
            ++fill_req;
        }
    }
"""),
    ("replace", r"""            need(mode!=Wrong&&fill_b==1&&d.fill_source_prepared&&d.fill_source_write_paid&&d.fill_source_b_paid&&
                 h==LoanHead{witness_epoch,fill_addr,fill_end}&&(!held_loan||*held_loan==h),""",
     r"""            need(mode!=Wrong&&fill_b==1&&d.fill_source_prepared&&d.fill_source_write_paid&&d.fill_source_b_paid&&
                 d.fill_source_write_paid_mask==3&&d.fill_source_paid_prefix_bytes==128&&
                 h==LoanHead{witness_epoch,fill_addr,fill_end}&&(!held_loan||*held_loan==h),""",
     1),
    ("replace", "j.n_banks<j.bank_total()&&c==2*(j.n_banks%2)",
     "j.n_banks<j.bank_limit()&&c==2*(j.n_banks%2)",
     1),
    ("replace", r"""d.child_input_bytes==30&&d.child_expected==width
                 &&d.child_rank==1&&d.child_extent0==6""",
     r"""d.child_input_bytes==frame_bytes&&d.child_expected==width
                 &&d.child_rank==1&&d.child_extent0==9""",
     1),
    ("replace", "d.decoder_input_count==30&&d.decoder_output_count==48,\"wrong real raw Snappy decoder admission\");",
     "d.decoder_input_count==frame_bytes&&d.decoder_output_count==width,\"wrong real cross-beat raw Snappy decoder admission\");",
     1),
    ("section", "        if(d.src_rsp_valid) {",
     "        if(d.engine_terminal_fire) {",
     r"""        if(d.src_rsp_valid) {
            need(j.armed()&&j.requests==j.returned+1&&j.returned<j.n_reads()&&j.guard_done>=j.returned+5,
                 "unsolicited real compressed source result");
            const auto slice=reads[j.returned];
            const bool failed=j.media_error()&&j.returned==5;
            Quad expected=0;
            if(!failed)for(unsigned i=0;i<(1u<<slice.size);++i)
                expected|=Quad(frame(slice.off+i))<<(8*i);
            need(bool(d.src_error)==failed&&!d.src_corrected&&d.src_value==expected&&
                 (!failed||debt[P5RD].upstream),
                 "raw Snappy input did not originate in the exact matching media slice/error");
            if(d.src_rsp_ready){++j.returned;if(!failed)j.read_bytes+=1u<<slice.size;}
        }
        if(d.decoder_in_valid) {
            need(j.armed()&&j.bytes_fed<j.read_bytes&&d.decoder_input==frame(j.bytes_fed),
                 "decoder consumed a byte outside actual clean protected input");
            if(d.decoder_in_ready) ++j.bytes_fed;
        }
        need(!d.feed_error||(j.media_error()&&debt[P5RD].phy),
             "unexpected HBM feed error without the actual protected upper completion");
        if(d.decoder_out_valid) {
            const unsigned limit=j.media_error()?lower_literal_bytes:width;
            need(j.armed()&&j.decoded_bytes<limit&&d.decoder_output==decoded(j.index,j.decoded_bytes)
                 &&bool(d.decoder_last)==(!j.media_error()&&j.decoded_bytes==limit-1),
                 "actual raw Snappy decode disagrees with independent cross-beat literal/copy reference");
            if(d.decoder_out_ready) ++j.decoded_bytes;
        }
        if(d.decoder_done_valid) {
            need(!j.media_error()&&!j.codec_done&&j.bytes_fed==frame_bytes&&j.returned==reads.size()&&
                 j.decoded_bytes==width&&d.decoder_error==0,
                 "raw Snappy success preceded paid input/output or forged a codec terminal after media failure");
            if(d.decoder_done_ready) ++j.codec_done;
        }
"""),
    ("replace", "                 &&j.codec_done==1&&d.engine_bytes[0]==j.count(0)&&!d.engine_bytes[1]",
     r"""                 &&j.returned==j.n_reads()&&j.codec_done==unsigned(!j.media_error())
                 &&j.bytes_fed==(j.media_error()?lower_input_bytes:frame_bytes)&&d.engine_bytes[0]==j.count(0)&&!d.engine_bytes[1]""",
     1),
    ("replace", "    unsigned first_read_hold=0,upper_read_hold=0,audit_r=0,peer_r=0,old_cold_w=0;",
     r"""    unsigned first_read_hold=0,upper_read_hold=0,audit_r=0,peer_r=0,old_cold_w=0;
    std::array<unsigned,2> observed_lower_prefix{};""",
     1),
    ("replace", "!d.reader_ar_take&&!d.fill_arm_ready&&!d.fill_lease_active&&!d.fill_source_prepared&&",
     r"""!d.reader_ar_take&&!d.fill_arm_ready&&!d.fill_lease_active&&!d.fill_source_prepared&&
             !d.fill_source_write_paid_mask&&!d.fill_source_paid_prefix_bytes&&!d.lease_w_fire&&""",
     1),
    ("replace", r"""            if(fill_owed()){
                need(!d.s_bvalid&&!d.fill_source_prepared&&!d.loan_valid&&backing[Src]==initial_code[Src],
                     "unpaid genuine source WRITE freed B, credit, or changed modeled bytes");
                ++fill_wr_hold;
            }""",
     r"""            for(unsigned i=0;i<2;++i)if(fill_owed(i)){
                const auto image=i?SrcHi:SrcLo;
                need(!d.s_bvalid&&!d.fill_source_prepared&&!d.loan_valid&&!d.host_bind_fire&&
                     d.fill_source_write_paid_mask==(i?1u:0u)&&d.fill_source_paid_prefix_bytes==64*i&&
                     backing[image]==initial_code[image],
                     "unpaid genuine lower/upper WRITE freed B, credit, or changed modeled bytes");
                if(i==0&&d.s_wvalid)
                    need(fill_w==1&&d.s_wlast&&!d.s_wready&&unpack<64>(d.s_wdata)==fill_data[1],
                         "held next W did not preserve its ordinal behind the actual lower WRITE");
                ++fill_wr_hold[i];
            }""",
     1),
    ("section", "    void full_aw() {",
     "    void prebind(Job& j)",
     r"""    void full_aw() {
        d.s_awvalid=1;d.s_awaddr=fill_addr;d.s_awid=fill_id;d.s_awlen=1;
    }
    void full_w(unsigned i) {
        d.s_wvalid=1;d.s_wlast=i==1;d.s_wstrb=~Quad(0);pack(d.s_wdata,fill_data.at(i));
    }
    void fill() {
        phase="registered medium and original two-beat AXI AW";
        d.media_format=rs_format;d.media_format_valid=1;
        until([&]{return d.media_open;},"actual RS format did not register");
        arm(witness_epoch);until([&]{return arm_count==1;},"trusted fill arm never genuinely paid");
        full_aw();until([&]{return fill_aw==1;},"qualified actual two-beat source AW did not accept");

        phase="genuine lower source WRITE held; upper public W cannot spend it";
        full_w(0);until([&]{return fill_owed(0);},"selected lower source WRITE did not book a real token");
        full_w(1);step(9);
        need(fill_w==1&&d.s_wvalid&&d.s_wlast&&!d.s_wready&&fill_owed(0)&&!fill_rsp&&
             !d.fill_source_write_paid_mask&&!d.fill_source_paid_prefix_bytes,
             "true second W was allowed to bypass the exact older matched physical debt");
        release_fill[0]=true;

        phase="lower physical credit paid; independently hold genuine upper source WRITE";
        until([&]{return fill_owed(1);},"actual upper source WRITE did not independently reach its physical lane");
        need(fill_w==2&&fill_rsp==1&&fill_guard_done==1&&debt[FillLoWR].upstream&&
             d.fill_source_write_paid_mask==1&&d.fill_source_paid_prefix_bytes==64&&
             backing[SrcLo]==encode(fill_data[0])&&backing[SrcHi]==initial_code[SrcHi],
             "upper physical issue did not leave precisely the already paid lower source prefix");
        step(9);release_fill[1]=true;

        phase="both physical credits paid; separately hold matching original AXI B";
        until([&]{return d.s_bvalid;},"both clean actual physical fills did not yield original B");
        step(8);
        need(fill_guard_done==2&&d.fill_source_write_paid&&d.fill_source_write_paid_mask==3&&
             d.fill_source_paid_prefix_bytes==128&&!d.fill_source_b_paid&&!d.fill_source_prepared&&!d.loan_valid&&
             fill_capture==2&&fill_req==2&&fill_rsp==2&&backing[SrcLo]==encode(fill_data[0])&&
             backing[SrcHi]==encode(fill_data[1]),"two matched WRITE credits or original held B lost source ownership");
        d.s_bready=1;tick();d.s_bready=0;
        until([&]{return d.fill_source_prepared&&d.fill_source_b_paid;},
              "matching genuine original paid B never prepared the real 128-byte loan");
    }
"""),
    ("replace", "actual external job, P95 loan and genuine P66 tile bind",
     "actual external job, P102 burst loan and genuine P66 tile bind",
     1),
    ("replace", "both true P66 and P95 leases",
     "both true P66 and P102 leases",
     1),
    ("section", "    void verify_media_close() {",
     "    void mounted() {",
     r"""    void verify_media_close() {
        const auto want=mode==Good?good_limit:error_limit;
        for(unsigned l=0;l<lanes;++l)need(!live[l]&&lane_cursor[l]==want[l],"unpaid or missing real striped native packet");
        for(unsigned i=0;i<Events;++i) {
            const auto x=static_cast<Event>(i);
            const bool wanted=mode==Good||x<=P5RD;
            need(debt[x].tag.has_value()==wanted&&debt[x].guard==wanted&&debt[x].phy==wanted&&debt[x].native==wanted&&
                 debt[x].forwarded==wanted&&debt[x].returned==wanted&&debt[x].upstream==wanted,
                 "exact selected live media debts did not reconcile both host writes and stock source scope");
        }
        need(job.boot_words==20&&job.boot_starts==1&&job.host==1&&job.launches==1&&
             job.child==1&&job.engine==1&&job.aggregate==1&&job.physical_events==5&&job.relays==3&&
             job.results==3&&job.raw==1&&job.raw_hold>=hold&&
             job.guard==job.n_guard()&&job.guard_done==job.guard&&job.commits==job.bank_total()&&
             guard_transfers==guard_returns&&fill_b==1&&fill_capture==2&&fill_req==2&&fill_rsp==2&&
             fill_wr_hold[0]>=9&&fill_wr_hold[1]>=9&&fill_b_hold>=8&&loan_count==1&&!d.span_busy&&
             backing[SrcLo]==encode(fill_data[0])&&backing[SrcHi]==encode(fill_data[1])&&
             backing[Meta0]==encode(descriptor(0,0))&&backing[Meta1]==encode(descriptor(0,1))&&
             backing[Peer]==initial_code[Peer],
             "exact original source/metadata/stock or authentic model codeword final accounting changed");
    }
    void run_upper_read() {
        phase="first actual upper source READ held after lower decoded output and stock bank prefix";
        until([&]{return upper_owed()&&job.requests==6&&job.returned==5&&job.bytes_fed==lower_input_bytes&&
                         job.decoded_bytes==lower_literal_bytes&&job.banks[0]*8==full_lower_prefix&&
                         job.banks[2]*8==full_lower_prefix&&job.commits==job.n_banks;},
              "real upper source READ and settled lower-only stock bank prefix were not observed");
        auto& upper=live[stripe(SrcHi)];
        need(upper&&upper->kind==P5RD&&upper->token&&debt[P5RD].guard,
             "missing genuine full physical upper READ token on its own lane");
        const unsigned token=*upper->token;
        observed_lower_prefix={8*job.banks[0],8*job.banks[2]};
        for(unsigned n=0;n<hold;++n) {
            need(upper_owed()&&upper->token==token&&job.read_bytes==lower_input_bytes&&job.bytes_fed==lower_input_bytes&&
                 job.decoded_bytes==lower_literal_bytes&&observed_lower_prefix[0]==8*job.banks[0]&&
                 observed_lower_prefix[1]==8*job.banks[2]&&job.commits==job.n_banks&&
                 !bit(d.phy_cpl_valid,stripe(SrcHi))&&!d.phy_cpl_error&&!d.feed_error&&
                 !debt[P5RD].phy&&!debt[P5RD].native&&!debt[P5RD].returned&&!debt[P5RD].upstream&&
                 job.guard_done==9&&!job.codec_done&&!d.decoder_out_valid&&!d.decoder_done_valid&&
                 !d.bank_valid&&!d.commit_valid&&!d.engine_terminal_fire&&!d.terminal_valid&&
                 !d.source_event_valid&&!d.raw_valid&&!d.txbar_offer[0]&&!d.txbar_offer[1]&&
                 !job.member[0].waiter&&!job.member[1].waiter,
                 "withheld upper physical data fabricated decoder/stock terminal or changed paid lower bank prefix");
            ++upper_read_hold;tick();
        }
        if(mode==UpperMedia)for(unsigned r=0;r<2;++r)job.member[r].failed_prefix=observed_lower_prefix[r];
        phase=mode==UpperMedia?"pay matching upper READ with real modeled media error":
                               "pay matching upper READ with genuinely uploaded clean data";
        release_upper_read=true;
        if(mode==UpperMedia) {
            until([&]{return job.engine==1;},"real lower-prefix transport failure did not reach the original engine");
            need(phy_errors==1&&debt[P5RD].phy&&debt[P5RD].native&&debt[P5RD].returned&&debt[P5RD].upstream&&
                 job.requests==6&&job.returned==6&&job.read_bytes==lower_input_bytes&&job.bytes_fed==lower_input_bytes&&
                 job.decoded_bytes==lower_literal_bytes&&job.n_banks==job.bank_total()&&job.commits==job.n_banks&&
                 !job.codec_done&&job.engine_status()==dxa_gmem_error&&job.codec_status()==0&&
                 d.fill_source_write_paid_mask==3&&d.fill_source_b_paid&&d.fill_source_paid_prefix_bytes==128,
                 "matching upper READ media error did not retain original uploaded source and exact stock prefix");
            finish_member(job,0);finish_member(job,1);
        }
    }
"""),
    ("replace", r"""        release_payload0=true;
        if(mode==UpperMedia) {
            run_upper_read();
        } else {""",
     r"""        release_payload0=true;
        run_upper_read();
        if(mode==Good) {""",
     1),
    ("replace", r"""                 job.bytes_fed==30&&job.decoded_bytes==48&&job.codec_done==1&&job.banks[0]==6&&job.banks[2]==6&&
                 phy_reads==9&&phy_writes==3&&native_retire==12&&guard_admits==12,""",
     r"""                 upper_read_hold>=hold&&job.returned==reads.size()&&job.bytes_fed==frame_bytes&&job.decoded_bytes==width&&
                 job.codec_done==1&&job.banks[0]*8==width&&job.banks[2]*8==width&&
                 phy_reads==14&&phy_writes==4&&!phy_errors&&native_retire==18&&guard_admits==18,""",
     1),
    ("replace", r"""                 job.bytes_fed==30&&job.returned==5&&!job.decoded_bytes&&job.codec_done==1&&
                 !job.commits&&!job.group_retires&&
                 phy_reads==7&&phy_writes==3&&native_retire==10&&guard_admits==10&&
                 !release_req&&!release_checks&&loan_live&&d.fill_lease_active&&d.lease_active&&""",
     r"""                 job.bytes_fed==lower_input_bytes&&job.returned==6&&job.decoded_bytes==lower_literal_bytes&&!job.codec_done&&
                 job.commits==job.bank_total()&&job.commits>0&&!job.group_retires&&
                 phy_reads==8&&phy_writes==4&&phy_errors==1&&native_retire==12&&guard_admits==12&&
                 d.fill_source_write_paid_mask==3&&d.fill_source_paid_prefix_bytes==128&&d.fill_source_b_paid&&
                 !release_req&&!release_checks&&loan_live&&d.fill_lease_active&&d.lease_active&&""",
     1),
    ("replace", "typed Snappy failure acquired new credit or released the real protected owner",
     "upper media failure acquired new credit or released the real protected source owner",
     1),
    ("replace", "<<(mode==Good?\"mounted\":\"malformed_snappy\")",
     "<<(mode==Good?\"mounted\":\"upper_read_media_error\")",
     1),
    ("replace", "                 <<\" fill_wr_hold=\"<<fill_wr_hold<<\" fill_b_hold=\"<<fill_b_hold<<\" loans=\"<<loan_count<<\" loan_hold=\"<<loan_hold",
     r"""                 <<" fill_lower_wr_hold="<<fill_wr_hold[0]<<" fill_upper_wr_hold="<<fill_wr_hold[1]
                 <<" fill_b_hold="<<fill_b_hold<<" fill_paid_beats="<<fill_rsp
                 <<" loans="<<loan_count<<" loan_hold="<<loan_hold""",
     1),
    ("replace", "                 <<\" payload_reads=\"<<guard_returns[2]<<\" codec_input=\"<<job.bytes_fed",
     r"""                 <<" payload_reads="<<guard_returns[2]<<" codec_input="<<job.bytes_fed
                 <<" held_upper_prefix0="<<observed_lower_prefix[0]<<" held_upper_prefix2="<<observed_lower_prefix[1]
                 <<" result_prefix0="<<job.count(0)<<" result_prefix2="<<job.count(2)""",
     1),
    ("replace", "                 <<\" codec_status=\"<<job.codec_status()<<\" decoded_bytes=\"<<job.decoded_bytes<<\" bank_commits=\"<<job.commits",
     r"""                 <<" engine_status="<<job.engine_status()<<" codec_status="<<job.codec_status()
                 <<" decoded_bytes="<<job.decoded_bytes<<" bank_commits="<<job.commits""",
     1),
    ("replace", "                 <<\" phy_reads=\"<<phy_reads<<\" phy_writes=\"<<phy_writes<<\" phy_errors=0\"",
     "                 <<\" phy_reads=\"<<phy_reads<<\" phy_writes=\"<<phy_writes<<\" phy_errors=\"<<phy_errors",
     1),
    ("replace", "d.s64_wstrb=0xff00;pack(d.s64_wdata,fill_data);",
     "d.s64_wstrb=0xff00;pack(d.s64_wdata,fill_data[0]);",
     1),
    ("replace", "arm(witness_epoch);stock_offer();full_aw();full_w();",
     "arm(witness_epoch);stock_offer();full_aw();full_w(0);",
     1),
    ("replace", "             !phy_reads&&!phy_writes&&!native_retire&&!guard_admits&&backing==initial_code,",
     "             !phy_reads&&!phy_writes&&!phy_errors&&!native_retire&&!guard_admits&&backing==initial_code,",
     1),
    ("replace", "if(flag==\"--malformed-snappy\")mode=UpperMedia;",
     "if(flag==\"--upper-read-media-error\")mode=UpperMedia;",
     1),
    ("replace", "else{std::cerr<<\"unknown P96 mode \"",
     "else{std::cerr<<\"unknown P103 mode \"",
     1),
    ("replace", "    Job job{0};",
     "    Job job{};",
     1),
)


def _verify(data: bytes, pin: tuple[str, str, int]) -> None:
    if len(data) != pin[2] or sha256(data).hexdigest() != pin[1]:
        raise ValueError(f"{pin[0]}: exact source/fixture digest mismatch")


def _edit(text: str, edits: list[tuple[int, str, str]]) -> tuple[str, list[tuple[int, str, str]]]:
    """Apply adjacent-safe positional edits; retain the reverse mapping."""
    chunks: list[str] = []
    undo: list[tuple[int, str, str]] = []
    cursor = displacement = 0
    for start, old, new in edits:
        if start < cursor or text[start:start + len(old)] != old:
            raise ValueError("ambiguous overlapping exact-source edit")
        chunks.extend((text[cursor:start], new))
        undo.append((start + displacement, new, old))
        displacement += len(new) - len(old)
        cursor = start + len(old)
    chunks.append(text[cursor:])
    return "".join(chunks), undo


def _restore(text: str, inverse: list[list[tuple[int, str, str]]]) -> str:
    for step in reversed(inverse):
        text, _ = _edit(text, step)
    return text


def derive(data: bytes) -> bytes:
    _verify(data, SOURCE)
    original = data.decode("ascii", errors="strict")
    text = original
    inverse: list[list[tuple[int, str, str]]] = []
    for kind, first, second, operand in _PATCHES:
        if kind == "replace":
            positions = [m.start() for m in re.finditer(re.escape(first), text)]
            if len(positions) != operand:
                raise ValueError(f"unexpected exact anchor count: {first[:72]!r}")
            text, undo = _edit(text, [(pos, first, second) for pos in positions])
        elif kind == "section":
            if text.count(first) != 1 or text.count(second) != 1:
                raise ValueError(f"ambiguous exact section: {first[:72]!r}")
            start = text.index(first)
            end = text.find(second, start + len(first))
            if end < 0:
                raise ValueError(f"section delimiters out of order: {first[:72]!r}")
            text, undo = _edit(text, [(start, text[start:end], operand)])
        else:
            raise ValueError("unknown exact-source edit")
        inverse.append(undo)
    result = text.encode("ascii")
    _verify(result, TARGET)
    restored = _restore(text, inverse).encode("ascii")
    _verify(restored, SOURCE)
    if restored != data:
        raise ValueError("positional inverse did not recover the byte-exact P101 fixture")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("out_dir", nargs="?", type=Path)
    parser.add_argument("--check", action="store_true", help="validate forward/inverse without writing")
    args = parser.parse_args()
    if args.check == (args.out_dir is not None):
        parser.error("choose exactly one fresh out directory or --check")
    if args.source.name != SOURCE[0] or args.source.is_symlink() or not args.source.is_file():
        parser.error("P101 source must be the explicit exact regular fixture")
    try:
        with args.source.open("rb") as original:
            raw = derive(original.read(SOURCE[2] + 1))
        if not args.check:
            args.out_dir.mkdir()
            with (args.out_dir / TARGET[0]).open("xb") as out:
                out.write(raw)
    except (OSError, ValueError) as error:
        parser.exit(2, f"P103 C++ projection: {error}\n")
    print(f"{TARGET[1]} {TARGET[2]} {TARGET[0]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
