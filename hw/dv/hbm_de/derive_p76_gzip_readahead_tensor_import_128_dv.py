#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive the opt-in 128-byte verified tensor-import DV from exact P51.

The old stock SRAM fixture and the actual five guarded ports remain the
physical model. Only the new parameter, passive evidence and case oracle vary.
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

OLD = "tb_dxa_v2_gzip_readahead_tensor_import"
NEW = OLD + "_128"
PINS = {
    f"{OLD}_top.sv": "5fb46e02ee96f3bdba144870b578a83adcfd1aa5d7fd3a614863af1a2cbc6cf6",
    f"{OLD}.cpp": "dc9b8b5118c909fcc927205b161faec29a01b9e88cef8168cde7ed950f4b4015",
}


def once(text: str, old: str, new: str) -> str:
    if text.count(old) != 1:
        raise ValueError(f"non-unique P51 anchor: {old!r}")
    return text.replace(old, new, 1)


def section(text: str, start: str, stop: str) -> str:
    if text.count(start) != 1 or text.count(stop) != 1:
        raise ValueError(f"non-unique P51 section: {start!r}")
    a, b = text.index(start), text.index(stop)
    if a >= b:
        raise ValueError(f"bad P51 section order: {start!r}")
    return text[a:b]


def derive_sv(text: str) -> str:
    text = once(text, f"module {OLD}_top\n", f"module {NEW}_top\n")
    text = once(text, ".SOURCE_READ_TAG(8'hd0), .CTA_READ_TAG(8'hd1)",
                ".SOURCE_READ_TAG(8'hd0), .CTA_READ_TAG(8'hd1), .RECORD_BYTES(128)")
    for field in ("rsp_committed_bytes", "rsp_staged_bytes", "store_rsp_committed_bytes"):
        text = once(text, f"    output wire [6:0]   {field},", f"    output wire [7:0]   {field},")
    text = once(text, "    output wire         fetch_cmd_valid,",
                """    output wire [7:0]   staged_bytes,
    output wire         staged_last,
    output wire         verify_rsp_valid,
    output wire         verify_rsp_ready,
    output wire [7:0]   verify_rsp_tag,
    output wire [1:0]   verify_rsp_status,
    output wire [1023:0] verify_rsp_record,
    output wire         fetch_cmd_valid,""")
    text = once(text, "    assign fetch_cmd_valid = u_dut.u_fetch.fetch_valid;",
                """    assign staged_bytes = u_dut.u_store.u_verify.staged_bytes_q;
    assign staged_last = u_dut.u_store.u_verify.staged_last_q;
    assign verify_rsp_valid = u_dut.u_store.u_verify.rsp_valid;
    assign verify_rsp_ready = u_dut.u_store.u_verify.rsp_ready;
    assign verify_rsp_tag = u_dut.u_store.u_verify.rsp_tag;
    assign verify_rsp_status = u_dut.u_store.u_verify.rsp_status;
    assign verify_rsp_record = u_dut.u_store.u_verify.rsp_record;

    assign fetch_cmd_valid = u_dut.u_fetch.fetch_valid;""")
    old_shape = section(text, "    assign cta_cmd_tensor = ", "    assign payload_req_valid = ")
    text = once(text, old_shape, """    assign cta_cmd_tensor = !u_dut.u_cta.cmd_decompress && !u_dut.u_cta.cmd_im2col
                         && u_dut.u_cta.cmd_swizzle == 0 && u_dut.u_cta.cmd_origin == 0
                         && u_dut.u_cta.cmd_shape == 40'h0202020202
                         && u_dut.u_cta.cmd_extent == 40'h0202020202
                         && u_dut.u_cta.cmd_strides[1] == 4 && u_dut.u_cta.cmd_strides[2] == 16
                         && u_dut.u_cta.cmd_strides[3] == 32 && u_dut.u_cta.cmd_strides[4] == 64
                         && u_dut.u_cta.cmd_batch == 0 && u_dut.u_cta.cmd_pad == 0
                         && u_dut.u_cta.cmd_step == 0 && u_dut.u_cta.cmd_dilation == 0
                         && u_dut.u_cta.cmd_oob_fill == 0
                         && u_dut.u_cta.cmd_codec == 0 && u_dut.u_cta.cmd_input_bytes == 0;
""")
    return text


def derive_cpp(text: str) -> str:
    reference = section(text, "template <std::size_t N, typename Wide>\nstd::array<Byte, N> unpack",
                        "class Sim {")
    reference = once(reference, "uint32_t host_crc(const Beat& data)", "uint32_t host_crc(const Record& data)")
    helpers = section(text, "    void need(bool safe,const char* why) {", "    const Job& job() const")
    source = section(text, "    void check_source() {", "    void check_payload() {")
    source = once(source, "greedy F87 fragments", "greedy F151 fragments")
    source = once(source, "active>=0&&job().stores()&&store_started", "active>=0&&store_started")
    edges = section(text, "    struct LsuEdge {", "    void collect(JobId id) {")
    edges = once(edges, "d.cmd_bytes=87;", "d.cmd_bytes=frame_bytes;")
    lsu = section(text, "    unsigned send_lsu(unsigned c,unsigned row,bool is_write,const Row& data) {",
                  "public:\n    void run() {")
    lsu = once(lsu, "    void read_range(unsigned first) {\n        for (unsigned c=0;c<3;++c)\n"
               "            for (unsigned r=first;r<first+4;++r) read_lsu(c,r);\n    }",
               "    void read_range() {\n"
               "        for(unsigned c=0;c<3;++c) for(unsigned r:seeded_rows) read_lsu(c,r);\n    }")
    return HEAD + reference + WORLD + helpers + MEDIA + source + TENSOR + edges + COLLECT + lsu + RUN


HEAD = r"""// SPDX-License-Identifier: Apache-2.0
// P76: one complete real 128B gzip record and stock programmable rank-five
// transfer. The retained P51 transport and ordinary LSU probes are passive.
#include "Vtb_dxa_v2_gzip_readahead_tensor_import_128_top.h"
#include <verilated.h>

#include <array>
#include <cstdint>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>

namespace {
using Byte=std::uint8_t;
using Word=std::uint32_t;
using Quad=std::uint64_t;
using Beat=std::array<Byte,64>;
using Row=std::array<Byte,32>;
using Code=std::array<Byte,72>;
constexpr unsigned record_bytes=128,frame_bytes=151,element_count=32,footer_off=143,payload_off=15;
using Frame=std::array<Byte,frame_bytes>;
using Record=std::array<Byte,record_bytes>;
using Descriptor=std::array<Byte,128>;
constexpr Word source=0x271,source_lo=0x240,source_hi=0x340,footer=0x300;
constexpr Word dst=0x500,dst_end=0x580,writable_end=0x600;
constexpr Word good_desc=0x600,bad_desc=0x680,metadata_lo=0x600,metadata_end=0x700;
constexpr unsigned lm_base=0x160,lm_end=0x1e0,selected=5;
constexpr unsigned source_tag=0xd0,payload_tag=0xd1,phy_read=2,phy_write=3;
constexpr unsigned ok=0,store_fail=2,fetch_fail=3,write_fail=3,fetch_bad_span=4;
constexpr unsigned cap=12000,wait_cap=2000,hold_ticks=9;
constexpr unsigned forever=std::numeric_limits<unsigned>::max();
constexpr Word gzip_crc=0x8bbbb338u;
static_assert(source+payload_off==0x280&&source+footer_off==footer&&source+frame_bytes==0x308);
static_assert(dst+8+4+16+32+64+4==dst_end&&dst+8+4+16+32+68+4==0x584&&dst_end<writable_end);
static_assert(lm_base+record_bytes==lm_end&&lm_base/32==11&&lm_end/32==15);

struct Slice {Word addr;unsigned bytes;unsigned beat() const {return addr/64;}};
constexpr std::array<Slice,21> slices{{
    {0x271,1},{0x272,2},{0x274,4},{0x278,8},
    {0x280,8},{0x288,8},{0x290,8},{0x298,8},{0x2a0,8},{0x2a8,8},{0x2b0,8},{0x2b8,8},
    {0x2c0,8},{0x2c8,8},{0x2d0,8},{0x2d8,8},{0x2e0,8},{0x2e8,8},{0x2f0,8},{0x2f8,8},{0x300,8},
}};
constexpr unsigned trailer=slices.size()-1,writer_lo=slices.size(),writer_hi=writer_lo+1;
constexpr unsigned meta_first=writer_hi+1,payload_first=meta_first+2,upper_payload=payload_first+16;
constexpr unsigned flight_count=payload_first+element_count;
constexpr std::array<unsigned,32> source_offsets{{
    0,8,4,12,16,24,20,28,32,40,36,44,48,56,52,60,
    64,72,68,76,80,88,84,92,96,104,100,108,112,120,116,124,
}};
constexpr std::array<unsigned,5> good_strides{{8,4,16,32,64}};
constexpr std::array<unsigned,6> seeded_rows{{10,11,12,13,14,15}};

enum JobId {FaultWrite,BadSpan,Good,JobCount};
struct Job {
    const char* label;
    unsigned tag,status;
    Word desc,lo,hi;
    bool fetches() const {return status!=store_fail;}
    bool imports() const {return status==ok;}
};
constexpr std::array<Job,JobCount> jobs{{
    {"genuine upper WRITE media failure before metadata",0x27,store_fail,good_desc,metadata_lo,metadata_end},
    {"real rank-five stride68 proof exceeds committed bytes",0x39,fetch_fail,bad_desc,metadata_lo,metadata_end},
    {"dense rank-five transpose across two retained physical beats",0x71,ok,good_desc,metadata_lo,metadata_end},
}};
struct Flight {
    bool narrow=false,guard=false,native=false,phy=false,phy_return=false;
    bool native_return=false,guard_return=false,narrow_return=false;
    unsigned client=5,tag=0,seq=0,native_tag=0,token=0,due=forever,beat=0;
    Code encoded{};
};
struct Member {
    Record payload{};
    Frame frame{};
    std::array<Beat,4> data{};
    std::array<Code,4> coded{};
};
constexpr std::array<Byte,payload_off> gzip_stored{{
    0x1f,0x8b,8,0,0,0,0,0,0,0xff,1,0x80,0,0x7f,0xff
}};
Beat half(const Record& x,unsigned which) {
    Beat data{};
    for(unsigned i=0;i<64;++i) data[i]=x.at(64*which+i);
    return data;
}
Beat sentinel(unsigned beat) {
    Beat data{};
    for(unsigned i=0;i<64;++i) data[i]=Byte((0xda+11*i)^(0x57*beat));
    return data;
}
"""

WORLD = r"""
Member make_member() {
    Member m;
    for(unsigned b=0;b<m.data.size();++b)
        for(unsigned i=0;i<64;++i) m.data[b][i]=Byte((0x7d+41*i)^(0x26*b));
    for(unsigned i=0;i<gzip_stored.size();++i) m.frame[i]=gzip_stored[i];
    for(unsigned i=0;i<record_bytes;++i)
        m.frame[payload_off+i]=m.payload[i]=Byte(Byte(0x29+73*i)^(i>=64?0x6d:0)^0x76);
    for(unsigned i=0;i<4;++i) {
        m.frame[footer_off+i]=Byte(gzip_crc>>(8*i));
        m.frame[footer_off+4+i]=Byte(Word(record_bytes)>>(8*i));
    }
    for(unsigned i=0;i<frame_bytes;++i) {
        const Word addr=source+i;
        m.data.at(addr/64-source_lo/64)[addr%64]=m.frame[i];
    }
    for(unsigned i=0;i<m.data.size();++i) m.coded[i]=independent_secded(m.data[i]);
    return m;
}
Descriptor descriptor(unsigned last_stride) {
    Descriptor d{};
    const auto put=[&](unsigned offset,unsigned size,Quad value) {
        for(unsigned i=0;i<size;++i) d.at(offset+i)=Byte(value>>(8*i));
    };
    put(0,4,0x32415844u);
    d[4]=1;d[5]=5;d[6]=2;d[7]=0; // Canonical rank5, four-byte elements, no SW/IM2COL/codec.
    put(8,8,dst);
    for(unsigned a=0;a<5;++a) {
        put(16+2*a,2,2);put(26+2*a,2,2);
        put(56+6*a,6,a==4?last_stride:good_strides[a]);
    }
    put(94,4,record_bytes);
    return d;
}

class Sim {
    Vtb_dxa_v2_gzip_readahead_tensor_import_128_top d;
    const Member member=make_member();
    const std::array<Descriptor,2> records{{descriptor(68),descriptor(64)}};
    std::array<std::array<Beat,2>,2> meta_data{};
    std::array<std::array<Code,2>,2> meta_code{};
    std::array<Code,2> backing{{independent_secded(sentinel(0)),independent_secded(sentinel(1))}};
    std::array<Flight,flight_count> f{};
    std::array<int,2> source_slots{{-1,-1}},physical{{-1,-1}};
    std::array<unsigned,5> guard_calls{},guard_returns{};
    std::array<unsigned,2> lane_reads{},lane_writes{},lane_returns{},payload_half_reads{};
    std::array<std::array<Row,128>,3> lmem_image{};
    unsigned checks=0,cycles=0,admitted=0,retired=0,sequence=0,lsu_tag_next=0x21;
    int active=-1;
    unsigned issued=0,returned=0,meta_issued=0,meta_returned=0,payload_issued=0,payload_returned=0;
    unsigned bank_writes=0,commits=0,cta_seen=0;
    bool store_started=false,store_paid=false,verify_paid=false,fetch_started=false,fetch_paid=false;
    bool cta_started=false,agg_paid=false,terminal_held=false,verified_held=false;
    unsigned store_starts=0,store_results=0,verified_records=0,fetch_starts=0,fetch_results=0,cta_starts=0,agg_results=0;
    unsigned media_rejects=0,span_rejects=0,success=0,write_failures=0,partial_ack=0;
    unsigned source_reads=0,source_returns=0,payload_reads=0,payload_returns=0;
    unsigned native_reads=0,native_writes=0,native_returns=0,acknowledged_models=0;
    unsigned real_bank_writes=0,real_commits=0,cta_events=0;
    unsigned held_footer=0,held_lo=0,held_hi=0,held_meta=0,held_payload=0,held_fetch_after_agg=0,held_agg=0,held_cta=0;
    unsigned held_outer=0,held_next=0,stock_seeds=0,stock_reads=0,causal_stock_reads=0;

"""
MEDIA = r"""    const Job& job() const {return jobs.at(unsigned(active));}
    bool owed(unsigned i) const {return f[i].phy&&!f[i].phy_return;}
    bool write(unsigned i) const {return i==writer_lo||i==writer_hi;}
    bool media_fail(unsigned i) const {return active==FaultWrite&&i==writer_hi;}
    unsigned metadata_record() const {return active==BadSpan?0:1;}
    unsigned payload_part(unsigned j) const {return source_offsets.at(j)/64;}
    Beat writer_data(unsigned i) const {return half(member.payload,i-writer_lo);}
    Word tensor_word(unsigned logical) const {
        const auto offset=source_offsets.at(logical);
        Word w=0;
        for(unsigned b=0;b<4;++b) w|=Word(member.payload.at(offset+b))<<(8*b);
        return w;
    }
    Beat decoded_beat(unsigned i) const {
        if(i>=payload_first) return half(member.payload,payload_part(i-payload_first));
        if(i>=meta_first) return meta_data[metadata_record()][i-meta_first];
        return member.data.at(slices.at(i).beat()-source_lo/64);
    }
    Quad narrow_value(unsigned i) const {
        const auto& q=slices.at(i);const auto beat=decoded_beat(i);Quad out=0;
        for(unsigned j=0;j<q.bytes;++j) out|=Quad(beat.at((q.addr+j)%64))<<(8*j);
        return out;
    }
    void oracle() {
        need(host_crc(member.payload)==gzip_crc&&half(member.payload,0)!=sentinel(0)
             &&half(member.payload,1)!=sentinel(1)&&half(member.payload,0)!=half(member.payload,1),
             "fixed stored frame checksum or distinct physical half payloads and sentinels changed");
        for(unsigned i=0;i<frame_bytes;++i) {
            const Word addr=source+i;
            need(member.frame[i]==member.data.at(addr/64-source_lo/64)[addr%64],
                 "exact compressed-member backing geometry changed");
        }
        for(unsigned b=0;b<4;++b)
            need(member.coded[b]==independent_secded(member.data[b]),"source codeword did not encode its independent media beat");
        for(unsigned b=0;b<4;++b)
            need(member.frame[footer_off+b]==Byte(gzip_crc>>(8*b))
                 &&member.frame[footer_off+4+b]==Byte(Word(record_bytes)>>(8*b)),
                 "fixed independent CRC/ISIZE trailer differs");
        for(unsigned i=0;i<element_count;++i) {
            unsigned address=0;
            for(unsigned a=0;a<5;++a) address+=unsigned(bit(i,a))*good_strides[a];
            need(source_offsets[i]==address&&address+4<=record_bytes&&address%4==0,
                 "independent literal traversal differs from dimension-zero-fast rank-five transpose");
        }
        need(source_offsets[1]==8&&source_offsets[2]==4&&source_offsets[16]==64&&tensor_word(1)!=tensor_word(2),
             "test bytes do not distinguish transpose or upper-beat selection");
        for(unsigned n=0;n<2;++n) {
            const auto le=[&](unsigned off,unsigned bytes) {
                Quad value=0;
                for(unsigned i=0;i<bytes;++i) value|=Quad(records[n].at(off+i))<<(8*i);
                return value;
            };
            need(le(0,4)==0x32415844u&&le(4,4)==0x00020501u&&le(8,8)==dst
                 &&le(86,8)==0&&le(94,4)==record_bytes&&le(98,8)==0&&le(106,8)==0
                 &&le(114,8)==0&&le(122,6)==0,
                 "canonical header, zero inactive controls and reserved tail are not exact");
            Quad exclusive=le(8,8)+4;
            for(unsigned a=0;a<5;++a) {
                const unsigned stride=(a==4&&n==0)?68:good_strides[a];
                need(le(16+2*a,2)==2&&le(26+2*a,2)==2&&le(36+4*a,4)==0
                     &&le(56+6*a,6)==stride,"canonical descriptor axis shape/extent/stride changed");
                exclusive+=le(56+6*a,6);
            }
            need(exclusive==(n?dst_end:0x584),"exact wide physical source end is not distinguished by final stride");
            for(unsigned i=0;i<128;++i)
                if(i!=80) need(records[n][i]==records[0][i],"descriptor variants differed outside axis4 low stride byte");
            for(unsigned part=0;part<2;++part) {
                for(unsigned b=0;b<64;++b) meta_data[n][part][b]=records[n][64*part+b];
                meta_code[n][part]=independent_secded(meta_data[n][part]);
            }
        }
    }
    void respond_phy() {
        d.phy_cpl_valid=0;d.phy_cpl_error=0;
        for(unsigned lane=0;lane<2;++lane) {
            d.phy_cpl_token[lane]=0;Code code{};
            if(physical[lane]>=0) {
                const unsigned i=unsigned(physical[lane]);
                if(cycles>=f[i].due) {
                    d.phy_cpl_valid|=1u<<lane;d.phy_cpl_token[lane]=f[i].token;
                    d.phy_cpl_error|=unsigned(media_fail(i))<<lane;
                    if(i<writer_lo) code=member.coded.at(slices.at(i).beat()-source_lo/64);
                    if(i>=meta_first&&i<payload_first) code=meta_code[metadata_record()][i-meta_first];
                    if(i>=payload_first) code=backing.at(payload_part(i-payload_first));
                }
            }
            pack(d.phy_cpl_rcode[lane],code);
        }
    }
    void check_guard() {
        for(unsigned c=0;c<5;++c) {
            if(bit(d.guard_req_valid,c)) {
                unsigned i=flight_count,beat=0,tag=0;
                if(c<2) {
                    need(active>=0&&store_started&&source_slots[c]>=0,"compressed media offer lacks a real source owner");
                    i=unsigned(source_slots[c]);beat=slices.at(i).beat();tag=source_tag;
                } else if(c==2) {
                    need(active>=0&&store_started&&!store_paid&&f[trailer].guard_return&&returned==slices.size(),
                         "writer escaped genuinely complete 151-byte media or true held store");
                    i=f[writer_lo].guard?writer_hi:writer_lo;
                    if(i==writer_lo)
                        need(!verify_paid&&d.verify_rsp_valid&&d.verify_rsp_tag==job().tag&&d.verify_rsp_status==ok
                             &&unpack<record_bytes>(d.verify_rsp_record)==member.payload,
                             "lower WRITE did not borrow the real complete 1024-bit verifier result");
                    else need(verify_paid&&f[writer_lo].guard_return&&f[writer_lo].native_return&&f[writer_lo].phy_return
                              &&f[writer_lo].tag+1==guard_calls[2],"upper WRITE escaped real clean lower ACK or tag");
                    beat=dst/64+i-writer_lo;tag=guard_calls[2];
                } else if(c==3) {
                    need(active>=0&&job().fetches()&&store_paid&&fetch_started&&meta_issued==meta_returned&&meta_issued<2
                         &&f[writer_lo].guard_return&&f[writer_hi].guard_return,
                         "real metadata offer before both successful acknowledged halves or after failed upper");
                    i=meta_first+meta_issued;beat=job().desc/64+meta_issued;tag=guard_calls[3];
                } else {
                    need(active==Good&&store_paid&&cta_started&&meta_returned==2
                         &&payload_returned<payload_issued&&payload_returned<element_count,
                         "payload READ escaped actual bounded descriptor, complete write, or ordered narrow issuer");
                    i=payload_first+payload_returned;beat=dst/64+payload_part(payload_returned);tag=payload_tag;
                }
                const bool w=write(i);
                need(!f.at(i).guard&&d.guard_req_beat[c]==beat&&d.guard_req_tag[c]==tag&&d.guard_req_op[c]==unsigned(w)
                     &&d.guard_req_strobe[c]==(w?std::numeric_limits<Quad>::max():0)
                     &&unpack<64>(d.guard_req_data[c])==(w?writer_data(i):Beat{}),
                     "real guard request changed exact beat, tag, direction, all strobes or full record half");
                if(bit(d.guard_req_ready,c)) {
                    f[i].guard=true;f[i].client=c;f[i].tag=tag;f[i].beat=beat;f[i].seq=++sequence;
                    ++guard_calls[c];meta_issued+=unsigned(c==3);
                }
            }
            if(bit(d.guard_rsp_valid,c)) {
                const unsigned i=pick([&](unsigned k){return f[k].guard&&!f[k].guard_return&&f[k].client==c;},
                                       "guard terminal lacks real uniquely owned request");
                const bool w=write(i);
                need(f[i].native_return&&f[i].phy_return&&d.guard_rsp_tag[c]==f[i].tag&&d.guard_rsp_op[c]==unsigned(w)
                     &&!bit(d.guard_rsp_corrected,c)&&bit(d.guard_rsp_error,c)==media_fail(i)
                     &&unpack<64>(d.guard_rsp_data[c])==(w?Beat{}:decoded_beat(i)),
                     "guard terminal data/error/tag was not the genuine selected native ownership");
                if(bit(d.guard_rsp_ready,c)) {f[i].guard_return=true;++guard_returns[c];meta_returned+=unsigned(c==3);}
            }
        }
    }
    void check_native() {
        if(d.native_req_valid) {
            unsigned i=flight_count,age=forever;
            for(unsigned k=0;k<flight_count;++k)
                if(f[k].guard&&!f[k].native&&f[k].beat==d.native_req_beat&&f[k].seq<age) {i=k;age=f[k].seq;}
            need(i<flight_count,"actual native offer has no authorized guarded owner");
            for(const auto& x:f)
                if(x.native&&x.beat==d.native_req_beat) need(x.native_return,"later same-beat native issue passed an earlier real terminal");
            const bool w=write(i);
            need(bool(d.native_req_write)==w&&unpack<64>(d.native_req_data)==(w?writer_data(i):Beat{}),
                 "native full-write data or READ direction changed");
            if(d.native_req_ready) {
                for(const auto& x:f) need(!x.native||x.native_return||x.native_tag!=d.native_req_tag,"two live native tags alias");
                f[i].native=true;f[i].native_tag=d.native_req_tag;
                native_reads+=unsigned(!w);native_writes+=unsigned(w);
            }
        }
        if(d.native_rsp_valid) {
            const auto i=pick([&](unsigned k){return f[k].native&&!f[k].native_return&&f[k].native_tag==d.native_rsp_tag;},
                                  "native terminal was not the original full matching tag");
            const bool w=write(i);
            need(f[i].phy_return&&bool(d.native_rsp_write)==w&&bool(d.native_rsp_error)==media_fail(i)&&!d.native_rsp_corrected
                 &&unpack<64>(d.native_rsp_data)==(w?Beat{}:decoded_beat(i)),
                 "real native result changed physical typed media, operation or complete data");
            if(d.native_rsp_ready) {f[i].native_return=true;++native_returns;}
        }
    }
    void check_phy() {
        for(unsigned lane=0;lane<2;++lane) {
            const unsigned op=d.phy_cmd_op[lane];
            if(bit(d.phy_cmd_valid,lane)&&(op==phy_read||op==phy_write)) {
                const unsigned beat=((unsigned(d.phy_cmd_row[lane])*8+d.phy_cmd_bank[lane])*64
                                     +d.phy_cmd_col[lane])*2+lane;
                const unsigned i=pick([&](unsigned k){return f[k].native&&!f[k].phy&&f[k].beat==beat;},
                                       "physical CAS not accounted for by real guard and native ownership");
                const bool w=write(i);
                const Code code=unpack<72>(d.phy_cmd_wcode[lane]);
                need(op==(w?phy_write:phy_read)&&d.phy_cmd_row[lane]==0&&d.phy_cmd_bank[lane]==0
                     &&d.phy_cmd_col[lane]==beat/2&&code==(w?independent_secded(writer_data(i)):Code{}),
                     "PHY direction, coordinate or exact transmitted full codeword changed");
                if(bit(d.phy_cmd_ready,lane)) {
                    need(physical[lane]<0,"two modeled live CAS unexpectedly overlap this same physical lane");
                    if(i>=payload_first) {
                        const unsigned part=payload_part(i-payload_first);
                        need(active==Good&&store_paid&&acknowledged_models==5&&f[writer_lo].guard_return
                             &&f[writer_hi].guard_return&&backing[part]==f[writer_lo+part].encoded
                             &&backing[part]==independent_secded(half(member.payload,part)),
                             "physical payload read was not sourced from the current job's actual ACK-updated half");
                        ++payload_half_reads[part];
                    }
                    f[i].phy=true;f[i].token=d.phy_cmd_token[lane];f[i].encoded=code;
                    f[i].due=w||i==trailer||(active==Good&&(i==meta_first+1||i==upper_payload))
                        ?forever:cycles+4;
                    physical[lane]=int(i);lane_reads[lane]+=unsigned(!w);lane_writes[lane]+=unsigned(w);
                }
            }
            if(bit(d.phy_cpl_valid&d.phy_cpl_ready,lane)) {
                need(physical[lane]>=0,"physical echo had no real accepted ownership");
                const unsigned i=unsigned(physical[lane]);
                need(owed(i)&&f[i].token==d.phy_cpl_token[lane]&&(f[i].beat&1)==lane
                     &&bit(d.phy_cpl_error,lane)==media_fail(i),"physical echo changed accepted exact token or media status");
                if(write(i)) {
                    const unsigned part=i-writer_lo;
                    if(media_fail(i)) {
                        need(active==FaultWrite&&part==1&&f[writer_lo].guard_return
                             &&backing[0]==f[writer_lo].encoded&&backing[1]==independent_secded(sentinel(1)),
                             "genuine upper error did not follow exact acknowledged lower and old modeled upper");
                        ++write_failures;
                    } else {
                        backing[part]=f[i].encoded;++acknowledged_models;
                    }
                }
                f[i].phy_return=true;physical[lane]=-1;++lane_returns[lane];
            }
        }
    }
"""
TENSOR = r"""    void check_payload() {
        if(d.payload_req_valid) {
            need(active==Good&&cta_started&&store_paid&&meta_returned==2&&payload_issued==payload_returned
                 &&payload_issued<element_count&&commits==2*payload_issued,
                 "actual next payload offer bypassed typed descriptor or previous element's stock commits");
            const unsigned i=payload_first+payload_issued;
            need(!f[i].narrow&&d.payload_req_addr==dst+source_offsets.at(payload_issued)&&d.payload_req_size==2,
                 "actual rank-five READ address/width differs from exact transposed source order");
            if(d.payload_req_ready) {f[i].narrow=true;++payload_issued;++payload_reads;}
        }
        if(d.payload_rsp_valid) {
            need(active==Good&&cta_started&&payload_returned<payload_issued,"unowned actual tensor response");
            const unsigned i=payload_first+payload_returned;
            need(f[i].guard_return&&!f[i].narrow_return&&!d.payload_rsp_error
                 &&d.payload_rsp_data==tensor_word(payload_returned),
                 "actual narrow READ did not reflect exactly the bit-transposed word in the correct committed physical half");
            if(d.payload_rsp_ready) {f[i].narrow_return=true;++payload_returned;++payload_returns;}
        }
    }
    void check_bank() {
        if(d.commit_valid) {
            need(active==Good&&cta_started&&commits<bank_writes&&!d.commit_error
                 &&d.commit_id==((commits&1u)?2u:0u),
                 "real stock bridge commit did not follow the matching physical bank acceptance");
            if(d.commit_ready) {++commits;++real_commits;}
        }
        const unsigned fired=d.bank_fire;
        need(fired==(d.bank_valid&d.bank_ready)&&(fired==0||fired==1||fired==4),
             "actual stock DMA edges do not match sparse selected bank ownership");
        for(unsigned c=0;c<3;++c) if(bit(d.bank_valid,c)) {
            need(active==Good&&cta_started&&store_paid&&meta_returned==2&&bank_writes<2*element_count,
                 "actual stock bank traffic occurred before validated child or on rejected job");
            const unsigned elem=bank_writes/2,addr=lm_base+4*elem,off=addr%32,row=addr/32;
            need(c==((bank_writes&1u)?2u:0u)&&d.bank_row[c]==row&&d.bank_strb[c]==(Word(15)<<off)
                 &&f[payload_first+elem].narrow_return&&addr+4<=lm_end,
                 "physical bank row/exact four strobes or true preceding narrow source response differ");
            const auto data=unpack<32>(d.bank_data[c]);
            const Word w=tensor_word(elem);
            for(unsigned b=0;b<4;++b)
                need(data[off+b]==Byte(w>>(8*b)),"stock physical bank data differs from transposed source word");
            if(bit(fired,c)) {
                need(d.bank_write_mask[c]==(1u<<(off/8)),"actual stock word write-enable differs from the exact bank");
                for(unsigned b=0;b<4;++b) lmem_image[c][row][off+b]=Byte(w>>(8*b));
                ++bank_writes;++real_bank_writes;
            }
        }
        for(unsigned c=0;c<3;++c) if(!bit(fired,c))
            need(d.bank_write_mask[c]==0,"unaccepted/nonselected bank received actual DMA write-enable");
    }
    void check_mailboxes() {
        for(unsigned c=0;c<3;++c) if(bit(d.cta_valid,c)) {
            need(active==Good&&cta_started&&bit(selected,c)&&!bit(cta_seen,c)&&commits==2*element_count
                 &&d.cta_tag[c]==job().tag&&d.cta_outcome[c]==0&&d.cta_bytes[c]==record_bytes,
                 "real CTA typed result was premature, duplicate or not true committed 128 bytes");
            if(bit(d.cta_ready,c)) {cta_seen|=1u<<c;++cta_events;}
        }
        if(active==Good&&cta_seen==4&&bit(d.cta_valid,0)&&!bit(d.cta_ready,0)) {
            need(!d.agg_valid&&!d.rsp_valid,"aggregate ignored the actual held CTA0 obligation");
            ++held_cta;
        }
        if(d.agg_valid) {
            need(active==Good&&cta_started&&!agg_paid&&cta_seen==selected&&d.agg_tag==job().tag
                 &&d.agg_cta_mask==selected&&d.agg_notified_mask==selected&&d.agg_outcome==0&&d.agg_status==0
                 &&d.agg_codec_status==0&&d.agg_bytes[0]==record_bytes&&d.agg_bytes[1]==0&&d.agg_bytes[2]==record_bytes,
                 "raw P9 aggregate lost exact sparse actual accepted completion counts");
            need(bool(d.agg_ready)==bool(d.aggregate_terminal_allow),"aggregate owed terminal ignored separate transport credit");
            if(d.agg_ready) {agg_paid=true;++agg_results;}
            else {need(!d.rsp_valid,"outer escaped genuinely held aggregate");++held_agg;}
        }
    }
    void check_control() {
        if(active>=0)
            need(d.lease_valid&&d.lease_tag==job().tag&&d.lease_intermediate_addr==dst&&d.lease_desc_addr==job().desc
                 &&d.lease_cta_mask==selected&&bool(d.lease_child_admitted)==cta_started&&!d.cmd_ready,
                 "actual import lease identity or admitted CTA changed before the outward host transfer");

        const bool first_transfer=bit(d.guard_req_valid&d.guard_req_ready,2)&&!f[writer_lo].guard_return;
        const bool verify_transfer=d.verify_rsp_valid&&d.verify_rsp_ready;
        if(verified_held) need(d.verify_rsp_valid,"original verified 128-byte result was withdrawn");
        need(first_transfer==verify_transfer,"original verified 128-byte result was not paid by the real first WRITE");
        if(d.verify_rsp_valid) {
            need(active>=0&&store_started&&!verify_paid&&f[trailer].guard_return&&returned==slices.size()
                 &&d.verify_rsp_tag==job().tag&&d.verify_rsp_status==ok&&d.staged_bytes==record_bytes
                 &&d.staged_last&&unpack<record_bytes>(d.verify_rsp_record)==member.payload,
                 "actual stage reserved/bypassed integrity or changed full verified record");
            if(verify_transfer) {verify_paid=true;++verified_records;}
        }
        verified_held=d.verify_rsp_valid&&!d.verify_rsp_ready;

        if(d.cta_cmd_valid) {
            need(active==Good&&store_paid&&fetch_started&&meta_returned==2&&!cta_started,
                 "P9 command offered on unproven/failed store or unauthorised rank-five descriptor");
            need(d.cta_cmd_tag==job().tag&&d.cta_cmd_source==dst&&d.cta_cmd_lmem==lm_base
                 &&d.cta_cmd_mask==selected&&d.cta_cmd_rank==5&&d.cta_cmd_elem_log2==2
                 &&d.cta_cmd_shape0==2&&d.cta_cmd_extent0==2&&d.cta_cmd_stride0==8
                 &&d.cta_cmd_expected==record_bytes&&d.cta_cmd_tensor,
                 "real checked rank-five shape, extent, all strides, element size or tensor mode changed");
            if(d.cta_cmd_ready) {cta_started=true;++cta_starts;}
        }
        if(d.fetch_cmd_valid) {
            need(active>=0&&job().fetches()&&store_paid&&!fetch_started&&f[writer_lo].guard_return&&f[writer_hi].guard_return,
                 "real P32 fetch offered before two actual accepted clean WRITE acknowledgments");
            need(d.fetch_cmd_tag==job().tag&&d.fetch_cmd_addr==job().desc&&d.fetch_cmd_window_base==job().lo
                 &&d.fetch_cmd_window_end==job().hi&&d.fetch_payload_base==dst&&d.fetch_payload_end==dst_end
                 &&d.fetch_payload_end<writable_end,
                 "P32 payload authority was not exactly the two clean acknowledged beats, independent of larger write grant");
            if(d.fetch_cmd_ready) {fetch_started=true;++fetch_starts;}
        }
        if(d.fetch_rsp_valid) {
            need(active>=0&&job().fetches()&&fetch_started&&!fetch_paid&&meta_issued==2&&meta_returned==2
                 &&d.fetch_rsp_tag==job().tag&&d.fetch_rsp_status==(active==BadSpan?fetch_bad_span:0)
                 &&d.fetch_rsp_meta_beats==2&&!d.fetch_rsp_corrected&&cta_started==job().imports(),
                 "real two-beat P32 result did not preserve precise stride68 BAD_SPAN or actual accepted descriptor");
            need(bool(d.fetch_rsp_ready)==bool(d.fetch_terminal_allow),"P32 receipt ignored separate trusted permit");
            if(active==Good&&agg_paid&&!d.agg_valid&&!d.fetch_rsp_ready) {
                need(!d.rsp_valid,"host receipt escaped real held P32 after earlier independent aggregate");
                ++held_fetch_after_agg;
            }
            if(d.fetch_rsp_ready) {fetch_paid=true;++fetch_results;}
        }
        if(d.store_cmd_valid) {
            need(active>=0&&!store_started&&d.store_cmd_tag==job().tag
                 &&d.store_cmd_source==source&&d.store_cmd_dst==dst,"real store command lost original gzip and destination authority");
            if(d.store_cmd_ready) {store_started=true;++store_starts;}
        }
        if(d.store_rsp_valid) {
            need(active>=0&&store_started&&verify_paid&&!store_paid&&issued==slices.size()&&returned==issued
                 &&d.store_rsp_tag==job().tag&&d.store_rsp_status==(active==FaultWrite?write_fail:0)
                 &&d.store_rsp_committed_bytes==(active==FaultWrite?64u:128u)
                 &&f[writer_lo].guard_return&&f[writer_hi].guard_return,
                 "actual inner store receipt lacks exact two true settled WRITE terminals and acknowledged prefix");
            if(d.store_rsp_ready) {store_paid=true;++store_results;}
        }
        if(active==FaultWrite)
            need(!d.fetch_cmd_valid&&!d.fetch_rsp_valid&&!d.cta_cmd_valid&&!d.lease_child_admitted
                 &&!(d.guard_req_valid&0x18)&&!d.payload_req_valid&&!d.bank_valid&&!d.cta_valid&&!d.agg_valid,
                 "genuine partial store failure allowed metadata, payload, stock DMA or fabricated child retirement");
        if(owed(trailer)&&d.staged_bytes==record_bytes&&d.staged_last)
            need(!bit(d.guard_req_valid,2)&&!d.verify_rsp_valid&&!d.store_rsp_valid
                 &&!d.fetch_cmd_valid&&!d.rsp_valid,
                 "provisional full decoded gzip record bypassed the genuinely held trailer");
        if(owed(writer_lo)||owed(writer_hi))
            need(!d.store_rsp_valid&&!d.fetch_cmd_valid&&!d.cta_cmd_valid&&!(d.guard_req_valid&0x18)
                 &&!d.rsp_valid&&!d.bank_valid,"real WRITE remained unpaid while metadata, P9 or host advanced");
        if(active==Good&&owed(meta_first+1)) {
            need(store_paid&&fetch_started&&meta_returned==1&&!d.cta_cmd_valid&&!d.bank_valid&&!d.rsp_valid
                 &&!bit(d.guard_req_valid,4),"real upper metadata not yet paid while tensor advanced");
            ++held_meta;
        }
        if(active==Good&&owed(upper_payload)) {
            need(cta_started&&bank_writes==32&&commits==32&&payload_issued==17&&payload_returned==16
                 &&!d.cta_valid&&!d.agg_valid&&!d.rsp_valid,"upper payload hold did not isolate real already-committed lower SRAM prefix");
            ++held_payload;
        }
        if(terminal_held) need(d.rsp_valid,"real typed outward result withdrew under backpressure");
        if(d.rsp_valid) {
            need(active>=0&&d.rsp_tag==job().tag&&d.rsp_status==job().status&&store_paid
                 &&fetch_paid==job().fetches()&&cta_started==job().imports()&&agg_paid==job().imports(),
                 "outward result escaped actual typed original store/fetch/aggregate obligations");
            need(d.rsp_store_valid&&d.rsp_store_status==(active==FaultWrite?write_fail:0)
                 &&d.rsp_committed_bytes==(active==FaultWrite?64u:128u)
                 &&d.rsp_verify_valid&&d.rsp_verify_status==0&&d.rsp_source_valid&&d.rsp_source_status==0
                 &&d.rsp_source_bytes==frame_bytes&&!d.rsp_source_prefix_corrected
                 &&d.rsp_gzip_valid&&d.rsp_gzip_status==0&&d.rsp_raw_error==0&&d.rsp_staged_bytes==record_bytes,
                 "outer did not carry exact store result, validated record bytes or committed half-prefix");
            need(bool(d.rsp_fetch_valid)==job().fetches()&&d.rsp_fetch_status==(active==BadSpan?fetch_bad_span:0)
                 &&d.rsp_fetch_meta_beats==(job().fetches()?2u:0u)&&!d.rsp_fetch_corrected
                 &&(active!=FaultWrite||d.fetch_payload_end==d.fetch_payload_base),
                 "outer lost genuine checked metadata span failure or invented fetch authority for partial store");
            need(bool(d.rsp_agg_valid)==job().imports()&&d.rsp_agg_cta_mask==(job().imports()?selected:0)
                 &&d.rsp_agg_notified_mask==(job().imports()?selected:0)&&d.rsp_agg_outcome==0
                 &&d.rsp_agg_status==0&&d.rsp_agg_codec_status==0
                 &&d.rsp_agg_bytes[0]==(job().imports()?record_bytes:0)&&d.rsp_agg_bytes[1]==0
                 &&d.rsp_agg_bytes[2]==(job().imports()?record_bytes:0),
                 "outer did not preserve actual sparse 128/0/128 committed aggregate");
            if(d.rsp_ready) {
                if(active==FaultWrite) {++media_rejects;partial_ack+=d.rsp_committed_bytes;}
                span_rejects+=unsigned(active==BadSpan);success+=unsigned(active==Good);
                active=-1;++retired;
            } else {++held_outer;held_next+=unsigned(d.cmd_valid);}
        }
        terminal_held=d.rsp_valid&&!d.rsp_ready;
        if(d.cmd_valid&&d.cmd_ready) {
            need(active<0&&admitted==retired&&admitted<JobCount
                 &&source_slots[0]<0&&source_slots[1]<0&&physical[0]<0&&physical[1]<0,
                 "new import accepted before previous real transport and result settled");
            const auto& j=jobs.at(admitted);
            need(d.cmd_tag==j.tag&&d.cmd_base==source&&d.cmd_bytes==frame_bytes&&d.cmd_window_base==source_lo
                 &&d.cmd_window_end==source_hi&&d.cmd_dst_addr==dst&&d.cmd_dst_window_base==dst
                 &&d.cmd_dst_window_end==writable_end&&d.cmd_lmem_base==lm_base
                 &&d.cmd_lmem_window_base==lm_base&&d.cmd_lmem_window_end==lm_end&&d.cmd_cta_mask==selected
                 &&d.cmd_desc_addr==j.desc&&d.cmd_desc_window_base==j.lo&&d.cmd_desc_window_end==j.hi,
                 "real host command changed trusted compressed/whole writable/LMEM/descriptor windows");
            active=int(admitted++);f={};
            issued=returned=meta_issued=meta_returned=payload_issued=payload_returned=bank_writes=commits=cta_seen=0;
            store_started=store_paid=verify_paid=fetch_started=fetch_paid=cta_started=agg_paid=false;
        }
    }
"""
COLLECT = r"""    void collect(JobId id) {
        need(active==int(id)&&!d.rsp_ready,"no expected actual owned tensor receipt");
        until([&]{return bool(d.rsp_valid);},jobs[id].label);
        for(unsigned i=0;i<hold_ticks;++i) {
            need(d.rsp_valid&&!d.rsp_ready&&retired==unsigned(id),"real typed receipt was not held");
            tick();
        }
        for(unsigned i=0;i<flight_count;++i) {
            const bool expected=i<meta_first||(i<payload_first?jobs[id].fetches():jobs[id].imports());
            const auto& x=f[i];
            if(expected) {
                need(x.guard&&x.native&&x.phy&&x.phy_return&&x.native_return&&x.guard_return,
                     "expected authorized guard/native/PHY debt did not all settle before outward result");
                if(i<writer_lo||i>=payload_first)
                    need(x.narrow&&x.narrow_return,"true source/payload narrow debt did not settle");
            } else need(!x.narrow&&!x.guard&&!x.native&&!x.phy,"prohibited metadata or payload reached a real transport");
        }
        d.rsp_ready=1;tick();d.rsp_ready=0;
        need(retired==unsigned(id)+1&&active<0,"real typed tensor receipt did not transfer once");
    }
    void release(unsigned i) {
        need(owed(i)&&f[i].due==forever,"delayed command has no real originally accepted PHY token");
        f[i].due=cycles;
    }
    void hold_trailer() {
        until([&]{return owed(trailer)&&d.staged_bytes==record_bytes&&d.staged_last;},
              "true isolated CRC/ISIZE READ was not owed while the full 128 bytes were staged");
        const unsigned token=f[trailer].token;
        for(unsigned i=0;i<hold_ticks;++i) {
            need(owed(trailer)&&f[trailer].token==token&&f[trailer].beat==footer/64
                 &&!f[writer_lo].guard&&!f[writer_hi].guard&&!d.verify_rsp_valid,
                 "held real trailer lost its token or paid before verified physical writes");
            ++held_footer;tick();
        }
        release(trailer);
    }
    void hold_write(unsigned i) {
        d.rsp_ready=1; // True host credit would expose any fabricated result immediately.
        until([&]{return owed(i);},"exact full physical writer half never became owed");
        const unsigned part=i-writer_lo,token=f[i].token;
        const auto old=backing[part];
        for(unsigned k=0;k<hold_ticks;++k) {
            need(owed(i)&&f[i].token==token&&f[i].beat==dst/64+part&&backing[part]==old
                 &&!d.store_rsp_valid&&!d.rsp_valid&&(part?f[writer_lo].guard_return:!f[writer_hi].guard),
                 "actual separately held WRITE paid early, changed physical bytes or skipped lower ordering");
            if(part) ++held_hi;else ++held_lo;
            tick();
        }
        d.rsp_ready=0;
        release(i);
    }
"""

RUN = r"""public:
    void run() {
        oracle();
        d.reset=1;d.cmd_valid=0;d.cmd_tag=0;d.cmd_base=0;d.cmd_bytes=0;
        d.cmd_window_base=0;d.cmd_window_end=0;d.cmd_dst_addr=0;d.cmd_dst_window_base=0;d.cmd_dst_window_end=0;
        d.cmd_lmem_base=0;d.cmd_lmem_window_base=0;d.cmd_lmem_window_end=0;d.cmd_cta_mask=0;
        d.cmd_desc_addr=0;d.cmd_desc_window_base=0;d.cmd_desc_window_end=0;
        d.fetch_terminal_allow=1;d.aggregate_terminal_allow=0;d.cta_ready=0;d.rsp_ready=0;
        d.lsu_valid=0;d.lsu_write=0;d.lsu_row=0;d.lsu_tag=0;d.lsu_rsp_ready=0;
        pack(d.lsu_wdata,Row{});d.phy_cmd_ready=3;
        for(unsigned k=0;k<4;++k) tick();
        d.reset=0;seed();

        begin(FaultWrite);hold_trailer();hold_write(writer_lo);hold_write(writer_hi);
        until([&]{return bool(d.rsp_valid);},"true upper media failure did not yield typed partial store receipt");
        need(acknowledged_models==1&&write_failures==1&&backing[0]==f[writer_lo].encoded
             &&backing[1]==independent_secded(sentinel(1))&&!fetch_starts&&!cta_starts&&!real_bank_writes,
             "matched upper failure was not distinct from genuine acknowledged physical lower half");
        read_range(); // Failed store has no physical LMEM effects; true stock reads check sentinels.
        drive(BadSpan);
        collect(FaultWrite);
        need(admitted==unsigned(BadSpan)&&partial_ack==64,"failed store released a queued job before true host transfer or wrong prefix");
        until([&]{return admitted==unsigned(BadSpan)+1;},"queued bounded descriptor job did not accept after old result");
        d.cmd_valid=0;hold_trailer();hold_write(writer_lo);hold_write(writer_hi);collect(BadSpan);
        need(acknowledged_models==3&&fetch_starts==1&&fetch_results==1&&!cta_starts&&!real_bank_writes,
             "stride68 reject occurred without two actual metadata READs or opened a forbidden tensor");
        read_range(); // Wider writable grant must not authorize a higher source or any destination changes.

        d.fetch_terminal_allow=0;
        begin(Good);hold_trailer();hold_write(writer_lo);hold_write(writer_hi);
        until([&]{return owed(meta_first+1);},"real upper descriptor has no held physical READ");
        for(unsigned k=0;k<hold_ticks;++k) tick();
        release(meta_first+1);
        until([&]{return owed(upper_payload);},"first exact upper committed payload READ did not reach PHY");
        need(!fetch_paid&&d.fetch_rsp_valid&&commits==32&&bank_writes==32
             &&payload_returned==16&&payload_half_reads[0]==16&&payload_half_reads[1]==1,
             "upper physical hold did not preserve the independently paid real lower prefix");
        read_lsu(0,12,true);read_lsu(2,12,true); // Last real lower row.
        read_lsu(0,13,true);read_lsu(2,13,true); // First upper row still seeded, despite the owed true READ.
        for(unsigned k=0;k<hold_ticks;++k) tick();
        release(upper_payload);
        accept_cta_in_order();
        until([&]{return bool(d.agg_valid);},"real selected aggregate never formed under explicit backpressure");
        need(d.fetch_rsp_valid&&!d.fetch_rsp_ready&&!d.agg_ready&&!d.rsp_valid,
             "actual metadata and raw aggregate cannot both remain held");
        read_range(); // Selected dense tensor data, unselected slot and two neighbor rows, via ordinary stock LSU.
        for(unsigned k=0;k<hold_ticks;++k) tick();
        d.aggregate_terminal_allow=1;tick();
        need(agg_paid&&!fetch_paid,"real P9 aggregate did not accept before held P32 result");
        d.aggregate_terminal_allow=0;
        until([&]{return held_fetch_after_agg==hold_ticks;},"real P32 stayed held after independently retired P9 aggregate");
        d.fetch_terminal_allow=1;
        collect(Good);
        for(unsigned k=0;k<5;++k) tick();

        need(admitted==JobCount&&retired==JobCount&&active<0&&!d.rsp_valid&&!d.lease_valid&&media_rejects==1
             &&span_rejects==1&&success==1&&partial_ack==64&&verified_records==3
             &&store_starts==3&&store_results==3&&fetch_starts==2&&fetch_results==2&&cta_starts==1&&agg_results==1,
             "exact partial-store, real span denial and complete rank-five outcomes did not reconcile");
        need(cta_events==2&&real_bank_writes==64&&real_commits==64&&stock_seeds==18
             &&stock_reads==58&&causal_stock_reads==4,"actual selected SRAM and exact stock LSU witness counts differ");
        need(source_reads==63&&source_returns==63&&payload_reads==32&&payload_returns==32
             &&payload_half_reads==std::array<unsigned,2>{16,16}&&guard_calls[0]>0&&guard_calls[1]>0
             &&guard_calls[0]+guard_calls[1]==63&&guard_calls[2]==6&&guard_calls[3]==4&&guard_calls[4]==32
             &&guard_returns==guard_calls&&native_reads==99&&native_writes==6&&native_returns==105
             &&lane_reads==std::array<unsigned,2>{45,54}&&lane_writes==std::array<unsigned,2>{3,3}
             &&lane_returns==std::array<unsigned,2>{48,57}&&write_failures==1&&acknowledged_models==5,
             "actual five-lane guarded/native/PHY full beats and exact transposed upper/lower READs did not reconcile");
        need(held_footer==3*hold_ticks&&held_lo==3*hold_ticks&&held_hi==3*hold_ticks
             &&held_meta>=hold_ticks&&held_payload>=hold_ticks&&held_fetch_after_agg==hold_ticks
             &&held_agg>=hold_ticks&&held_cta>=hold_ticks&&held_outer>=JobCount*hold_ticks&&held_next>=hold_ticks,
             "required real trailer, separate writes, upper read, CTA and/or independently held receipt were not witnessed");
        d.final();
        std::cout<<"PASS dxa_v2_gzip_readahead_tensor_import_128 checks="<<checks<<" cycles="<<cycles
            <<" commands="<<admitted<<" receipts="<<retired<<" media_rejected="<<media_rejects
            <<" failure_prefix="<<partial_ack<<" span_rejected="<<span_rejects<<" success="<<success
            <<" verified_records="<<verified_records<<" store_starts="<<store_starts<<" store_results="<<store_results
            <<" fetch_starts="<<fetch_starts<<" fetch_results="<<fetch_results<<" cta_starts="<<cta_starts
            <<" agg_results="<<agg_results<<" cta_events="<<cta_events<<" bank_writes="<<real_bank_writes
            <<" commits="<<real_commits<<" stock_seeds="<<stock_seeds<<" stock_reads="<<stock_reads
            <<" causal_stock_reads="<<causal_stock_reads<<" source_reads="<<source_reads<<" source_returns="<<source_returns
            <<" payload_reads="<<payload_reads<<" payload_returns="<<payload_returns
            <<" payload_half0="<<payload_half_reads[0]<<" payload_half1="<<payload_half_reads[1]
            <<" p0="<<guard_calls[0]<<" p1="<<guard_calls[1]<<" p2="<<guard_calls[2]<<" p3="<<guard_calls[3]<<" p4="<<guard_calls[4]
            <<" native_reads="<<native_reads<<" native_writes="<<native_writes<<" native_returns="<<native_returns
            <<" phy_reads="<<lane_reads[0]+lane_reads[1]<<" phy_writes="<<lane_writes[0]+lane_writes[1]
            <<" phy_returns="<<lane_returns[0]+lane_returns[1]<<" lane0="<<lane_returns[0]<<" lane1="<<lane_returns[1]
            <<" modeled_writes="<<acknowledged_models<<" phy_write_failures="<<write_failures
            <<" held_footer="<<held_footer<<" held_lo="<<held_lo<<" held_hi="<<held_hi
            <<" held_meta="<<held_meta<<" held_payload="<<held_payload<<" held_fetch_after_agg="<<held_fetch_after_agg
            <<" held_agg="<<held_agg<<" held_cta="<<held_cta<<" held_outer="<<held_outer<<" held_next="<<held_next<<"\n";
    }
};
} // namespace

int main(int argc,char** argv) {
    Verilated::commandArgs(argc,argv);
    try {Sim sim;sim.run();return 0;}
    catch(const std::exception& e) {std::cerr<<"dxa_v2_gzip_readahead_tensor_import_128: "<<e.what()<<'\n';return 1;}
}
"""


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def derive(directory: Path) -> dict[str, bytes]:
    inputs = {}
    for name, expected in PINS.items():
        raw = (directory / name).read_bytes()
        if sha256(raw) != expected:
            raise ValueError(f"unexpected exact P51 bytes for {name}")
        inputs[name] = raw.decode("utf-8")
    return {f"{NEW}_top.sv": derive_sv(inputs[f"{OLD}_top.sv"]).encode("utf-8"),
            f"{NEW}.cpp": derive_cpp(inputs[f"{OLD}.cpp"]).encode("utf-8")}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path, help="directory containing the exact stock P51 test pair")
    parser.add_argument("output", type=Path, nargs="?", help="fresh P76 output directory")
    parser.add_argument("--check", action="store_true", help="derive and hash without writes")
    args = parser.parse_args()
    if args.check == bool(args.output):
        parser.error("provide exactly one of --check and a fresh output directory")
    try:
        outputs = derive(args.baseline)
        if args.output is not None:
            args.output.mkdir()
            for name, data in outputs.items():
                with (args.output / name).open("xb") as stream:
                    stream.write(data)
        for name, data in outputs.items():
            print(f"{sha256(data)} {len(data)} {name}")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"derive P76 fixture: {exc}\n")


if __name__ == "__main__":
    main()
