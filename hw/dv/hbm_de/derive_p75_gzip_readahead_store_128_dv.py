#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Produce the opt-in 128-byte verified gzip store DV from exact P49 inputs.

Pass the directory containing the original P49 fixture pair, then a fresh output
directory. With --check, verify and report without writing. The two real guarded
source lanes and lower/native model remain the P49 topology, not a mock store.
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

OLD = "tb_de_gzip_readahead_store"
NEW = OLD + "_128"
PINS = {
    f"{OLD}_top.sv": "bd42567fea0ab6ed8aa6f8e773371350ce1d05d05a4ea6800755e0d3f301359a",
    f"{OLD}.cpp": "cc692a8cfe40e36f4e738a6b3af35ff254126577900dcffed15ad8ef3c255d41",
}


def once(text: str, old: str, new: str) -> str:
    if text.count(old) != 1:
        raise ValueError(f"non-unique P49 anchor: {old!r}")
    return text.replace(old, new, 1)


def section(text: str, start: str, stop: str) -> str:
    if text.count(start) != 1 or text.count(stop) != 1:
        raise ValueError("non-unique P49 source section")
    a, b = text.index(start), text.index(stop)
    if a >= b:
        raise ValueError("invalid P49 source section order")
    return text[a:b]


def derive_sv(text: str) -> str:
    text = once(text, f"module {OLD}_top (", f"module {NEW}_top (")
    text = once(text, "// P49 with both actual P48 source lanes, a real store client and an",
                "// P75 opt-in 128B: both actual source lanes, a real store client and an")
    text = once(text, ".GUARD_TAG_BITS(8), .READ_TAG(8'hd0)",
                ".GUARD_TAG_BITS(8), .READ_TAG(8'hd0), .RECORD_BYTES(128)")
    for field in ("rsp_staged_bytes", "rsp_committed_bytes", "verify_rsp_staged_bytes", "staged_bytes"):
        text = once(text, f"    output wire [6:0]   {field},", f"    output wire [7:0]   {field},")
    return once(text, "    output wire [511:0] verify_rsp_record,",
                "    output wire [1023:0] verify_rsp_record,")


def derive_cpp(old: str) -> str:
    oracles = section(old, "template <std::size_t N, typename Wide>\nstd::array<Byte, N> unpack",
                      "class Sim {")
    oracles = once(oracles, "uint32_t host_crc(const Beat& data)",
                   "uint32_t host_crc(const Record& data)")
    debt_helpers = section(old, "    void need(bool safe, const char* why) {",
                           "    const Job& job() const {")
    source = section(old, "    void check_source() {", "    void check_receipts() {")
    for a, b in (
        ("                narrow_corr+=unsigned(source_corrected(i));\n", ""),
        ("s.addr+s.bytes<=source+87", "s.addr+s.bytes<=source+frame_size"),
        ("compressed<87", "compressed<frame_size"),
        ("(compressed==86)", "(compressed==frame_size-1)"),
        ("produced<64", "produced<record_size"),
        ("plain.at(produced)", "image().payload.at(produced)"),
        ("(produced==63)", "(produced==record_size-1)"),
    ):
        source = once(source, a, b)
    return CPP_HEAD + oracles + CPP_START + debt_helpers + CPP_MEMORY + source + CPP_FINISH


CPP_HEAD = r"""// SPDX-License-Identifier: Apache-2.0
//
// Exact P75 128-byte case on the real P49 guard topology. P49's bit-level
// SECDED and independently ordered narrow-source oracle are carried unchanged
// except for the sealed 128-byte member geometry.
#include "Vtb_de_gzip_readahead_store_128_top.h"
#include <verilated.h>

#include <array>
#include <cstdint>
#include <iostream>
#include <limits>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using Byte=std::uint8_t;
using Word=std::uint32_t;
using Quad=std::uint64_t;
constexpr unsigned record_size=128, frame_size=151, payload_off=15, trailer_off=143;
using Beat=std::array<Byte,64>;
using Code=std::array<Byte,72>;
using Frame=std::array<Byte,frame_size>;
using Record=std::array<Byte,record_size>;
constexpr Word source=0x271, source_lo=0x240, source_hi=0x340, footer=0x300;
constexpr Word destination=0x500, short_end=0x540, dst_end=0x580;
constexpr unsigned src_first_beat=source_lo/64, src_beats=4, read_tag=0xd0, probe_tag=0xc7;
constexpr unsigned read_op=0, write_op=1, phy_read=2, phy_write=3;
constexpr unsigned success=0, bad_scope=1, check_fail=2, write_fail=3, verify_gzip_fail=2, bad_crc=5;
constexpr unsigned cap=12000, wait_cap=2000, hold_depth=9;
constexpr unsigned forever=std::numeric_limits<unsigned>::max();
static_assert(source+payload_off==0x280&&source+trailer_off==footer
              &&source+frame_size==0x308&&source_hi==footer+64);
static_assert(destination/64==20&&short_end/64==21&&dst_end/64==22&&source_hi<destination);

struct Slice {
    Word addr;
    unsigned bytes;
    unsigned beat() const {return addr/64;}
};
constexpr std::array<Slice,21> slices{{
    {0x271,1},{0x272,2},{0x274,4},{0x278,8},
    {0x280,8},{0x288,8},{0x290,8},{0x298,8},{0x2a0,8},{0x2a8,8},{0x2b0,8},{0x2b8,8},
    {0x2c0,8},{0x2c8,8},{0x2d0,8},{0x2d8,8},{0x2e0,8},{0x2e8,8},{0x2f0,8},{0x2f8,8},{0x300,8},
}};
constexpr unsigned trailer_idx=slices.size()-1, writer_lo=slices.size(), writer_hi=writer_lo+1;
constexpr unsigned peer_idx=writer_hi+1, flight_count=peer_idx+1;
static_assert(slices[trailer_idx].addr==footer&&slices[trailer_idx].bytes==8);

enum JobId {ShortGrant,Crc,Good,FaultWrite,JobCount};
struct Job {
    const char* name;
    unsigned tag,status;
    Word end;
    bool starts() const {return status!=bad_scope;}
    bool writes() const {return status==success||status==write_fail;}
};
constexpr std::array<Job,JobCount> jobs{{
    {"whole two-beat grant refused before verification",0x31,bad_scope,short_end},
    {"readable CRC-only failure after all 128 staged",0x82,check_fail,dst_end},
    {"two clean real write returns and independent readback",0x56,success,dst_end},
    {"true upper physical WRITE error, acknowledged prefix 64",0xc7,write_fail,dst_end},
}};
struct Flight {
    bool narrow=false,guard=false,native=false,phy=false,phy_return=false;
    bool native_return=false,guard_return=false,narrow_return=false;
    unsigned client=4,local_tag=0,guard_seq=0,native_tag=0,token=0,due=forever,beat=0;
    Code write_code{};
};
struct SourceImage {
    Record payload{};
    Frame frame{};
    std::array<Beat,src_beats> bytes{};
    std::array<Code,src_beats> code{};
};
struct Probe {
    unsigned part,tag;
    Beat expected;
};
constexpr std::array<Byte,payload_off> gzip_stored{{
    0x1f,0x8b,0x08,0,0,0,0,0,0,0xff, // fixed gzip header and stored final DEFLATE block
    1,0x80,0,0x7f,0xff                // LEN=128, one's complement NLEN
}};
constexpr std::array<Word,JobCount> fixed_crc{{0,0xf5859955u,0x8bbbb338u,0x736013a6u}};

constexpr Byte motif(unsigned job,unsigned i) {
    return Byte(Byte(0x29+73*i)^(i>=64?0x6d:0)^(0x3b*job));
}
Beat half(const Record& data,unsigned part) {
    Beat out{};
    for(unsigned i=0;i<64;++i) out[i]=data.at(64*part+i);
    return out;
}
Beat sentinel(unsigned part) {
    Beat out{};
    for(unsigned i=0;i<64;++i) out[i]=Byte((0xda+11*i)^(0x57*part));
    return out;
}
"""

CPP_START = r"""
SourceImage media_for(JobId id) {
    SourceImage out;
    for(unsigned b=0;b<src_beats;++b)
        for(unsigned i=0;i<64;++i) out.bytes[b][i]=Byte((0x7d+41*i)^(0x26*b));
    for(unsigned i=0;i<gzip_stored.size();++i) out.frame[i]=gzip_stored[i];
    for(unsigned i=0;i<record_size;++i) out.frame[payload_off+i]=out.payload[i]=motif(id,i);
    for(unsigned i=0;i<4;++i) {
        out.frame[trailer_off+i]=Byte(fixed_crc[id]>>(8*i));
        out.frame[trailer_off+4+i]=Byte(Word(record_size)>>(8*i));
    }
    if(id==Crc) out.frame[trailer_off+3]^=0x80; // Re-encoded below, not an ECC failure.
    for(unsigned i=0;i<frame_size;++i) {
        const Word a=source+i;
        out.bytes.at(a/64-src_first_beat)[a%64]=out.frame[i];
    }
    for(unsigned b=0;b<src_beats;++b) out.code[b]=independent_secded(out.bytes[b]);
    return out;
}

class Sim {
    Vtb_de_gzip_readahead_store_128_top d;
    const std::array<SourceImage,JobCount> images{{{},media_for(Crc),media_for(Good),media_for(FaultWrite)}};
    std::array<Code,2> destination_memory{{independent_secded(sentinel(0)),independent_secded(sentinel(1))}};
    std::array<Flight,flight_count> f{};
    std::array<int,2> owner{{-1,-1}},physical{{-1,-1}};
    std::array<unsigned,4> guard_calls{},guard_returns{};
    std::array<unsigned,2> lane_reads{},lane_writes{},lane_returns{};
    std::array<bool,2> held_child{};
    std::optional<Probe> reading_back;
    unsigned checks=0,cycles=0,admitted=0,retired=0;
    int active=-1;
    unsigned issued=0,returned=0,compressed=0,produced=0,raw_seq=0;
    bool completed_last=false,verified_started=false,verified_paid=false,held_receipt=false;
    bool source_paid=false,decoder_paid=false,held_verified=false,held_peer=false;
    unsigned verify_starts=0,verify_returns=0,verify_failures=0,joint_lowers=0;
    unsigned source_terminals=0,gzip_terminals=0,narrow_reads=0,narrow_returns=0;
    unsigned native_reads=0,native_writes=0,native_returns=0;
    unsigned source_bytes=0,provisional=0,provisional_lasts=0,media_write_failures=0;
    unsigned modeled_commits=0,receipts_ok=0,typed_bad_scope=0,typed_crc=0,typed_write_error=0;
    unsigned footer_hold=0,lower_hold=0,upper_hold=0,receipt_hold=0,peer_hold=0,peer_goods=0,peer_faults=0;
    unsigned full_record_ack=0,prefix_ack=0;

"""
CPP_MEMORY = r"""    const Job& job() const {return jobs.at(unsigned(active));}
    const SourceImage& image() const {return images.at(unsigned(active));}
    bool actual_owed(unsigned i) const {return f[i].phy&&!f[i].phy_return;}
    bool actual_write(unsigned i) const {return i==writer_lo||i==writer_hi;}
    bool media_fails(unsigned i) const {return i==writer_hi&&active==FaultWrite;}
    bool source_corrected(unsigned) const {return false;}
    Byte frame_byte(unsigned i) const {return image().frame.at(i);}
    const Beat& data_source(unsigned i) const {return image().bytes.at(slices.at(i).beat()-src_first_beat);}
    Beat write_data(unsigned i) const {return half(image().payload,i-writer_lo);}
    Quad narrow_value(unsigned i) const {
        const auto s=slices.at(i);
        Quad value=0;
        for(unsigned n=0;n<s.bytes;++n) value|=Quad(data_source(i)[(s.addr+n)%64])<<(8*n);
        return value;
    }
    const Beat& result_data(unsigned i) const {
        return i==peer_idx ? reading_back->expected : data_source(i);
    }
    void verify_fixture() {
        need(sentinel(0)!=sentinel(1),"the two original physical beats need different sentinels");
        for(unsigned j=Crc;j<JobCount;++j) {
            const auto& x=images[j];
            need(host_crc(x.payload)==fixed_crc[j]&&half(x.payload,0)!=half(x.payload,1)
                 &&half(x.payload,0)!=sentinel(0)&&half(x.payload,1)!=sentinel(1),
                 "fixture CRC or distinct opaque exact record/sentinel bytes changed");
            for(unsigned n=0;n<record_size;++n)
                need(x.frame[payload_off+n]==motif(j,n),"independent stored-member literal bytes changed");
            for(unsigned n=0;n<4;++n) {
                const auto bit_flip=Byte((j==Crc&&n==3)?0x80:0);
                need(x.frame[trailer_off+n]==Byte(Byte(fixed_crc[j]>>(8*n))^bit_flip)
                     &&x.frame[trailer_off+4+n]==Byte(Word(record_size)>>(8*n)),
                     "only the selected CRC trailer bit may differ; ISIZE is exact 128");
            }
            for(unsigned n=0;n<x.frame.size();++n) {
                const unsigned addr=source+n;
                need(x.bytes.at(addr/64-src_first_beat)[addr%64]==x.frame[n],
                     "exact compressed object footprint did not match independent backing media");
            }
            for(unsigned b=0;b<src_beats;++b)
                need(x.code[b]==independent_secded(x.bytes[b]),"source media codeword changed");
        }
        need(half(images[Good].payload,0)!=half(images[FaultWrite].payload,0)
             &&half(images[Good].payload,1)!=half(images[FaultWrite].payload,1),
             "clean and fault images must differ in both opaque 64-byte halves");
        unsigned covered=source;
        for(auto s:slices) {
            need(s.addr==covered&&s.addr%s.bytes==0&&s.beat()==(s.addr+s.bytes-1)/64,
                 "accepted-slice oracle has a hole, bad alignment or cross-beat read");
            covered+=s.bytes;
        }
        need(covered==source+frame_size&&slices.back().addr==footer&&slices.back().bytes==8,
             "trailer-only eighth-byte slice must be a separate true physical READ");
    }
    void respond_phy() {
        d.phy_cpl_valid=0;
        d.phy_cpl_error=0;
        for(unsigned lane=0;lane<2;++lane) {
            d.phy_cpl_token[lane]=0;
            Code data{};
            if(physical[lane]>=0) {
                const unsigned i=unsigned(physical[lane]);
                if(cycles>=f[i].due) {
                    d.phy_cpl_valid|=1u<<lane;
                    d.phy_cpl_token[lane]=f[i].token;
                    d.phy_cpl_error|=unsigned(media_fails(i))<<lane;
                    if(i<writer_lo) data=image().code.at(f[i].beat-src_first_beat);
                    else if(i==peer_idx) data=destination_memory.at(f[i].beat-destination/64);
                }
            }
            pack(d.phy_cpl_rcode[lane],data);
        }
    }
    void check_guard() {
        for(unsigned c=0;c<4;++c) {
            if(bit(d.guard_req_valid,c)) {
                unsigned i=flight_count,beat=0,tag=0;
                if(c<2) {
                    need(active>=0&&job().starts()&&owner[c]>=0,"real source READ has no owned grouped slot");
                    i=unsigned(owner[c]);beat=slices.at(i).beat();tag=read_tag;
                } else if(c==2) {
                    need(active>=0&&job().writes()&&verified_started&&source_paid&&decoder_paid,
                         "writer offered before both actual integrity/transport terminals were accepted");
                    i=f[writer_lo].guard?writer_hi:writer_lo;
                    if(i==writer_lo) {
                        need(!verified_paid&&d.verify_rsp_valid&&d.verify_rsp_status==success
                             &&d.verify_rsp_tag==job().tag&&unpack<record_size>(d.verify_rsp_record)==image().payload,
                             "lower write lacked original genuine complete, verified 128B record");
                    } else {
                        need(verified_paid&&f[writer_lo].guard_return&&f[writer_lo].phy_return
                             &&f[writer_lo].native_return&&f[writer_lo].local_tag+1==guard_calls[2],
                             "upper write escaped before the lower's distinct, clean matching terminal");
                    }
                    beat=destination/64+i-writer_lo;
                    tag=guard_calls[2];
                } else {
                    need(reading_back&&active<0&&admitted==retired&&d.peer_req_valid
                         &&d.peer_req_beat==destination/64+reading_back->part&&d.peer_req_tag==reading_back->tag,
                         "independent guard read was not tied to a retired job and exact physical beat");
                    i=peer_idx;beat=destination/64+reading_back->part;tag=reading_back->tag;
                }
                const bool write=actual_write(i);
                need(!f.at(i).guard&&d.guard_req_beat[c]==beat&&d.guard_req_tag[c]==tag
                     &&d.guard_req_op[c]==(write?write_op:read_op)
                     &&d.guard_req_strobe[c]==(write?std::numeric_limits<Quad>::max():0)
                     &&unpack<64>(d.guard_req_data[c])==(write?write_data(i):Beat{}),
                     "guard offer changed full strobe, operation, tag, beat, or one of the two exact 64-byte payloads");
                if(bit(d.guard_req_ready,c)) {
                    f[i].guard=true;f[i].client=c;f[i].beat=beat;f[i].local_tag=tag;
                    f[i].guard_seq=++raw_seq;++guard_calls[c];
                }
            }
            if(bit(d.guard_rsp_valid,c)) {
                const unsigned i=pick([&](unsigned k) {
                    return f[k].guard&&!f[k].guard_return&&f[k].client==c;
                },"guard result had no uniquely owned real request");
                const bool write=actual_write(i);
                need(f[i].native_return&&f[i].phy_return&&d.guard_rsp_tag[c]==f[i].local_tag
                     &&d.guard_rsp_op[c]==(write?write_op:read_op)&&bit(d.guard_rsp_error,c)==media_fails(i)
                     &&!bit(d.guard_rsp_corrected,c)
                     &&unpack<64>(d.guard_rsp_data[c])==(write?Beat{}:result_data(i)),
                     "guard returned without matching real native transport, full original bytes and typed error");
                if(c==3) {
                    need(reading_back&&i==peer_idx,"independent readback response lost its qualified original probe");
                    if(!d.peer_rsp_ready) ++peer_hold;
                }
                if(bit(d.guard_rsp_ready,c)) {f[i].guard_return=true;++guard_returns[c];}
            }
        }
        if(held_peer) need(bit(d.guard_rsp_valid,3),"held independent guard response withdrew VALID");
        held_peer=bit(d.guard_rsp_valid,3)&&!d.peer_rsp_ready;
    }
    void check_native() {
        if(d.native_req_valid) {
            unsigned i=flight_count,oldest=forever;
            for(unsigned k=0;k<flight_count;++k)
                if(f[k].guard&&!f[k].native&&f[k].beat==d.native_req_beat&&f[k].guard_seq<oldest) {
                    i=k;oldest=f[k].guard_seq;
                }
            need(i<flight_count,"native request lacked a real authorized guarded beat");
            for(const auto& x:f)
                if(x.native&&x.beat==d.native_req_beat) need(x.native_return,"same-beat permit bypassed old native debt");
            const bool write=actual_write(i);
            need(bool(d.native_req_write)==write&&unpack<64>(d.native_req_data)==(write?write_data(i):Beat{}),
                 "unexpected native direction/RMW or 64-byte write payload");
            if(d.native_req_ready) {
                for(const auto& x:f)
                    need(!x.native||x.native_return||x.native_tag!=d.native_req_tag,"two live native tags alias");
                f[i].native=true;f[i].native_tag=d.native_req_tag;
                native_reads+=unsigned(!write);native_writes+=unsigned(write);
            }
        }
        if(d.native_rsp_valid) {
            const unsigned i=pick([&](unsigned k) {
                return f[k].native&&!f[k].native_return&&f[k].native_tag==d.native_rsp_tag;
            },"native response lost its real original tag or arrived twice");
            const bool write=actual_write(i);
            need(f[i].phy_return&&bool(d.native_rsp_write)==write&&bool(d.native_rsp_error)==media_fails(i)
                 &&!d.native_rsp_corrected&&unpack<64>(d.native_rsp_data)==(write?Beat{}:result_data(i)),
                 "native response did not reflect real physical codeword, operation and media status");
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
                                      "actual physical CAS did not match a genuinely accepted native beat");
                const bool write=actual_write(i);
                need(op==(write?phy_write:phy_read)&&d.phy_cmd_row[lane]==0&&d.phy_cmd_bank[lane]==0
                     &&d.phy_cmd_col[lane]==beat/2,"physical operation or actual coordinate tuple changed");
                const Code code=unpack<72>(d.phy_cmd_wcode[lane]);
                need(code==(write?independent_secded(write_data(i)):Code{}),
                     "actual physical WRITE codeword did not encode its exact authorized payload half");
                if(bit(d.phy_cmd_ready,lane)) {
                    need(physical[lane]<0,"fixture unexpectedly had two physical CAS debts on the same channel");
                    physical[lane]=int(i);f[i].phy=true;f[i].token=d.phy_cmd_token[lane];f[i].write_code=code;
                    f[i].due=(write||i==trailer_idx)?forever:cycles+4;
                    lane_reads[lane]+=unsigned(!write);lane_writes[lane]+=unsigned(write);
                }
            }
            if(bit(d.phy_cpl_valid&d.phy_cpl_ready,lane)) {
                need(physical[lane]>=0,"physical terminal did not have a live real CAS");
                const unsigned i=unsigned(physical[lane]);
                need(actual_owed(i)&&d.phy_cpl_token[lane]==f[i].token&&(f[i].beat&1)==lane
                     &&bit(d.phy_cpl_error,lane)==media_fails(i),
                     "actual physical terminal had wrong channel, exact full token or selected media status");
                if(actual_write(i)) {
                    const unsigned part=i-writer_lo;
                    if(media_fails(i)) {
                        need(i==writer_hi&&f[writer_lo].guard_return
                             &&destination_memory[0]==f[writer_lo].write_code,
                             "modeled upper WRITE failed without a truly acknowledged updated lower beat");
                        ++media_write_failures; // Error return never edits the modeled backing.
                    } else {
                        need(destination_memory[part]!=f[i].write_code
                             &&f[i].write_code==independent_secded(write_data(i)),
                             "clean actual write ACK was not a distinct observed full encoded image");
                        destination_memory[part]=f[i].write_code;
                        ++modeled_commits;
                    }
                }
                f[i].phy_return=true;physical[lane]=-1;++lane_returns[lane];
            }
        }
    }
"""
CPP_FINISH = r"""    void check_receipts() {
        const bool writer_fire=bit(d.guard_req_valid&d.guard_req_ready,2);
        const bool lower_fire=writer_fire&&!f[writer_lo].guard_return;
        const bool verify_fire=d.verify_rsp_valid&&d.verify_rsp_ready;
        if(d.feed_rsp_valid&&d.feed_rsp_ready) {
            need(active>=0&&job().starts()&&verified_started&&!source_paid
                 &&compressed==frame_size&&issued==slices.size()&&returned==issued&&d.feed_rsp_status==0,
                 "complete source terminal preceded its exact transported 151-byte member");
            source_paid=true;++source_terminals;
        }
        if(d.gzip_rsp_valid&&d.gzip_rsp_ready) {
            need(active>=0&&job().starts()&&verified_started&&!decoder_paid
                 &&compressed==frame_size&&produced==record_size&&d.gzip_rsp_status==(active==Crc?bad_crc:0),
                 "real gzip terminal lost its exact complete member and CRC disposition");
            decoder_paid=true;++gzip_terminals;
        }
        if(held_verified) need(d.verify_rsp_valid,"held real 128-byte verification receipt withdrew VALID");
        need(lower_fire==(verify_fire&&d.verify_rsp_status==success),
             "only the first real full writer admission can pay the successful 128-byte record");
        if(d.verify_rsp_valid) {
            need(active>=0&&job().starts()&&verified_started&&!verified_paid&&source_paid&&decoder_paid
                 &&d.verify_rsp_tag==job().tag&&d.verify_rsp_status==(active==Crc?verify_gzip_fail:success)
                 &&d.verify_rsp_source_valid&&d.verify_rsp_source_status==0&&d.verify_rsp_source_bytes==frame_size
                 &&!d.verify_rsp_source_prefix_corrected&&d.verify_rsp_gzip_valid
                 &&d.verify_rsp_gzip_status==(active==Crc?bad_crc:0)&&d.verify_rsp_raw_error==0
                 &&d.verify_rsp_staged_bytes==record_size
                 &&unpack<record_size>(d.verify_rsp_record)==(active==Crc?Record{}:image().payload),
                 "real verifier receipt changed full 1024-bit payload, exact staged length or CRC status");
            if(verify_fire) {
                verified_paid=true;++verify_returns;
                verify_failures+=unsigned(active==Crc);joint_lowers+=unsigned(lower_fire);
            }
        }
        held_verified=d.verify_rsp_valid&&!d.verify_rsp_ready;
        if(d.verify_cmd_valid) {
            need(active>=0&&job().starts()&&!verified_started
                 &&d.verify_cmd_tag==job().tag&&d.verify_cmd_base==source&&d.verify_cmd_bytes==frame_size
                 &&d.verify_cmd_window_base==source_lo&&d.verify_cmd_window_end==source_hi,
                 "bad two-beat grant escaped to verification or changed retained trusted command");
            if(d.verify_cmd_ready) {verified_started=true;++verify_starts;}
        }
        if(actual_owed(trailer_idx)&&produced==record_size&&d.staged_last)
            need(compressed==trailer_off&&!decoder_paid&&!d.verify_rsp_valid&&!d.rsp_valid
                 &&!bit(d.guard_req_valid,2)&&!d.rsp_committed_bytes,
                 "128 staged bytes minted WRITE/committed credit before the physically owed trailer");
        if(actual_owed(writer_lo))
            need(!d.rsp_valid&&!d.rsp_committed_bytes&&!f[writer_hi].guard&&!bit(d.guard_req_valid,2),
                 "lower WRITE admission minted public credit or offered upper before actual matching ACK");
        if(actual_owed(writer_hi))
            need(f[writer_lo].guard_return&&!d.rsp_valid&&!d.rsp_committed_bytes,
                 "clean lower ACK alone minted public success or typed credit while upper is physically owed");
        if(held_receipt) need(d.rsp_valid,"typed public store result was lost under backpressure");
        if(!d.rsp_valid) need(!d.rsp_committed_bytes,"public credit without a real typed receipt");
        if(active>=0) need(!d.cmd_ready,"new host command opened before old typed result acceptance");
        if(d.rsp_valid) {
            need(active>=0&&d.rsp_tag==job().tag&&d.rsp_status==job().status
                 &&verified_paid==job().starts()
                 &&(!job().writes()||(f[writer_lo].guard_return&&f[writer_hi].guard_return))
                 &&(job().starts()?issued==slices.size()&&returned==issued:issued==0),
                 "held typed result was early, stale or lacked the matching required physical ACKs");
            const unsigned acknowledged=active==Good?128u:active==FaultWrite?64u:0u;
            need(bool(d.rsp_verify_valid)==job().starts()&&d.rsp_verify_status==(active==Crc?verify_gzip_fail:success)
                 &&bool(d.rsp_source_valid)==job().starts()&&d.rsp_source_status==0&&!d.rsp_source_prefix_corrected
                 &&d.rsp_source_bytes==(job().starts()?frame_size:0)
                 &&bool(d.rsp_gzip_valid)==job().starts()&&d.rsp_gzip_status==(active==Crc?bad_crc:0)
                 &&d.rsp_raw_error==0&&d.rsp_staged_bytes==(job().starts()?record_size:0)
                 &&d.rsp_committed_bytes==acknowledged,
                 "public exact staged/committed prefix or typed original verifier/gzip/source diagnostics differ");
            if(d.rsp_ready) {
                if(active==Good) {++receipts_ok;full_record_ack+=d.rsp_committed_bytes;}
                if(active==FaultWrite) {++typed_write_error;prefix_ack+=d.rsp_committed_bytes;}
                if(active==ShortGrant) ++typed_bad_scope;
                if(active==Crc) ++typed_crc;
                active=-1;++retired;
            } else ++receipt_hold;
        }
        held_receipt=d.rsp_valid&&!d.rsp_ready;
        if(d.cmd_valid&&d.cmd_ready) {
            need(active<0&&!reading_back&&admitted==retired&&admitted<JobCount
                 &&owner[0]<0&&owner[1]<0&&physical[0]<0&&physical[1]<0,
                 "new host accepted before all actual prior transport and typed result settled");
            const auto& next=jobs.at(admitted);
            need(d.cmd_tag==next.tag&&d.cmd_base==source&&d.cmd_bytes==frame_size&&d.cmd_window_base==source_lo
                 &&d.cmd_window_end==source_hi&&d.cmd_dst_addr==destination
                 &&d.cmd_dst_window_base==destination&&d.cmd_dst_window_end==next.end,
                 "actual acceptance did not retain exact legal or deliberately short trusted grant");
            active=int(admitted++);f={};issued=returned=compressed=produced=0;
            completed_last=verified_started=verified_paid=source_paid=decoder_paid=false;
        }
    }
    void tick() {
        need(cycles<cap,"bounded native 128-byte fixture watchdog");
        d.clk=0;respond_phy();d.eval();
        if(!d.reset) {
            need(!d.rd_guard_protocol_fault&&!d.source_protocol_fault&&!d.verify_protocol_fault&&!d.store_protocol_fault
                 &&!d.backend_guard_protocol_fault&&!d.phy_protocol_fault&&!d.refresh_overdue,
                 "unexpected product, stock guard or controller protocol fault");
            check_guard();check_native();check_phy();check_source();check_receipts();
        }
        d.clk=1;d.eval();++cycles;
    }
    void begin(JobId id) {
        need(admitted==unsigned(id)&&!reading_back,"fixture job order or readback ownership changed");
        d.cmd_valid=1;d.cmd_tag=jobs[id].tag;d.cmd_base=source;d.cmd_bytes=frame_size;
        d.cmd_window_base=source_lo;d.cmd_window_end=source_hi;
        d.cmd_dst_addr=destination;d.cmd_dst_window_base=destination;d.cmd_dst_window_end=jobs[id].end;
        until([&]{return admitted==unsigned(id)+1;},"actual host did not accept expected source/destination tuple");
        d.cmd_valid=0;
    }
    void release(unsigned i) {
        need(actual_owed(i)&&f[i].due==forever,"cannot release an unaccepted/already-paid physical token");
        f[i].due=cycles;
    }
    void hold_footer() {
        until([&]{return actual_owed(trailer_idx)&&produced==record_size&&d.staged_last;},
              "real isolated trailer READ not held with all 128 provisional bytes and original LAST");
        const unsigned token=f[trailer_idx].token;
        for(unsigned k=0;k<hold_depth;++k) {
            need(actual_owed(trailer_idx)&&f[trailer_idx].token==token&&f[trailer_idx].beat==footer/64
                 &&f[trailer_idx].due==forever&&compressed==trailer_off&&produced==record_size
                 &&!f[writer_lo].guard&&!f[writer_hi].guard&&!d.rsp_valid,
                 "isolated footer was not a real live READ withheld from verification and all WRITE credit");
            ++footer_hold;tick();
        }
        release(trailer_idx);
    }
    void hold_write(unsigned i) {
        d.rsp_ready=1; // A premature result would have real consumer credit and fail the per-edge oracle.
        until([&]{return actual_owed(i);},"the exact lower/upper full physical WRITE CAS never became owed");
        const unsigned token=f[i].token;
        const unsigned part=i-writer_lo;
        const auto old=destination_memory[part];
        for(unsigned k=0;k<hold_depth;++k) {
            need(actual_owed(i)&&f[i].token==token&&f[i].due==forever&&f[i].beat==destination/64+part
                 &&destination_memory[part]==old&&!d.rsp_valid&&!d.rsp_committed_bytes
                 &&(part?f[writer_lo].guard_return:!f[writer_hi].guard),
                 "held physical WRITE lost credit/tag/phase ownership or changed backing before its ACK");
            if(part) ++upper_hold; else ++lower_hold;
            tick();
        }
        d.rsp_ready=0;
        release(i);
    }
    void collect(JobId id) {
        need(active==int(id)&&!d.rsp_ready,"no real owned receipt to hold");
        until([&]{return bool(d.rsp_valid);},jobs[id].name);
        for(unsigned i=0;i<hold_depth;++i) {
            need(d.rsp_valid&&!d.rsp_ready&&retired==unsigned(id),"typed public receipt failed to hold");
            tick();
        }
        for(unsigned i=0;i<slices.size();++i) {
            const auto& x=f[i];
            if(jobs[id].starts())
                need(x.narrow&&x.guard&&x.native&&x.phy&&x.phy_return&&x.native_return&&x.guard_return&&x.narrow_return,
                     "issued actual source transport failed to close by typed result");
            else
                need(!x.narrow&&!x.guard&&!x.native&&!x.phy,"short destination grant reached shared source/media");
        }
        for(unsigned i=writer_lo;i<=writer_hi;++i) {
            const auto& w=f[i];
            if(jobs[id].writes())
                need(w.guard&&w.native&&w.phy&&w.phy_return&&w.native_return&&w.guard_return,
                     "public exact prefix lacked a settled genuine requested WRITE terminal");
            else
                need(!w.guard&&!w.native&&!w.phy,"rejected scope or unverified CRC reached destination");
        }
        d.rsp_ready=1;tick();d.rsp_ready=0;
        need(retired==unsigned(id)+1&&active<0,"held public result did not pay its actual sink");
    }
    void probe(JobId id,unsigned part,const Beat& expected) {
        need(active<0&&admitted==unsigned(id)+1&&admitted==retired&&!reading_back
             &&(physical[0]<0&&physical[1]<0)&&(!f[peer_idx].guard||f[peer_idx].guard_return),
             "independent audit read was not after a paid typed receipt or would overwrite an older probe debt");
        f[peer_idx]={};
        reading_back=Probe{part,probe_tag+guard_calls[3],expected};
        d.peer_req_valid=1;d.peer_req_beat=destination/64+part;d.peer_req_tag=reading_back->tag;
        until([&]{return f[peer_idx].guard;},"real independent client3 guard READ was not accepted");
        d.peer_req_valid=0;
        until([&]{return bit(d.guard_rsp_valid,3);},"real independently read physical backing did not return");
        for(unsigned k=0;k<hold_depth;++k) tick();
        d.peer_rsp_ready=1;tick();d.peer_rsp_ready=0;
        need(f[peer_idx].phy_return&&f[peer_idx].native_return&&f[peer_idx].guard_return,
             "independent actual full-data readback transport did not settle");
        if(id==Good) ++peer_goods;else ++peer_faults;
        reading_back.reset();
    }
public:
    void run() {
        verify_fixture();
        d.reset=1;
        d.cmd_valid=0;d.cmd_tag=0;d.cmd_base=0;d.cmd_bytes=0;d.cmd_window_base=0;d.cmd_window_end=0;
        d.cmd_dst_addr=0;d.cmd_dst_window_base=0;d.cmd_dst_window_end=0;d.rsp_ready=0;
        d.peer_req_valid=0;d.peer_req_beat=0;d.peer_req_tag=0;d.peer_rsp_ready=0;d.phy_cmd_ready=3;
        for(unsigned k=0;k<4;++k) tick();
        d.reset=0;
        begin(ShortGrant);collect(ShortGrant);
        begin(Crc);hold_footer();collect(Crc);
        need(destination_memory[0]==independent_secded(sentinel(0))
             &&destination_memory[1]==independent_secded(sentinel(1))&&!guard_calls[2]&&!modeled_commits,
             "short grant or CRC-only failure changed the modeled destination");

        begin(Good);hold_footer();hold_write(writer_lo);hold_write(writer_hi);collect(Good);
        need(full_record_ack==record_size&&modeled_commits==2,"clean result was not backed by exactly two real WRITE ACKs");
        probe(Good,0,half(images[Good].payload,0));
        probe(Good,1,half(images[Good].payload,1));

        begin(FaultWrite);hold_footer();hold_write(writer_lo);hold_write(writer_hi);collect(FaultWrite);
        need(prefix_ack==64&&modeled_commits==3&&media_write_failures==1,
             "genuine upper media error was not distinct from the acknowledged lower prefix");
        probe(FaultWrite,0,half(images[FaultWrite].payload,0));
        // This is an observation of the explicit modeled failure policy, not physical atomicity or rollback.
        probe(FaultWrite,1,half(images[Good].payload,1));
        for(unsigned k=0;k<5;++k) tick();

        need(admitted==JobCount&&retired==JobCount&&active<0&&!d.rsp_valid&&!d.reader_slot_busy
             &&typed_bad_scope==1&&typed_crc==1&&receipts_ok==1&&typed_write_error==1
             &&verify_starts==3&&verify_returns==3&&verify_failures==1&&source_terminals==3&&gzip_terminals==3,
             "real four public outcomes or original verified/source/gzip terminals did not reconcile");
        need(narrow_reads==63&&narrow_returns==63&&guard_calls[0]>0&&guard_calls[1]>0
             &&guard_calls[0]+guard_calls[1]==63&&guard_calls[2]==4&&guard_calls[3]==4
             &&guard_returns==guard_calls&&native_reads==67&&native_writes==4&&native_returns==71
             &&lane_reads==std::array<unsigned,2>{29,38}&&lane_writes==std::array<unsigned,2>{2,2}
             &&lane_returns==std::array<unsigned,2>{31,40},
             "real guard, native, physical channels and exact readback transfer counts did not reconcile");
        need(source_bytes==3*frame_size&&provisional==3*record_size&&provisional_lasts==3&&joint_lowers==2
             &&modeled_commits==3&&full_record_ack==128&&prefix_ack==64&&peer_goods==2&&peer_faults==2
             &&footer_hold==3*hold_depth&&lower_hold==2*hold_depth&&upper_hold==2*hold_depth
             &&receipt_hold>=JobCount*hold_depth&&peer_hold>=4*hold_depth,
             "real footer/lower/upper/backpressure, verified outputs and exact acknowledged prefixes were not witnessed");
        d.final();
        std::cout<<"PASS de_gzip_readahead_store_128 checks="<<checks<<" cycles="<<cycles
            <<" commands="<<admitted<<" receipts="<<retired<<" short_grant="<<typed_bad_scope
            <<" crc_rejected="<<typed_crc<<" upper_write_failed="<<typed_write_error<<" success="<<receipts_ok
            <<" staged="<<provisional<<" staged_lasts="<<provisional_lasts<<" source_bytes="<<source_bytes
            <<" verify_starts="<<verify_starts<<" verify_receipts="<<verify_returns<<" verify_fails="<<verify_failures
            <<" source_terminals="<<source_terminals<<" gzip_terminals="<<gzip_terminals<<" joint_lowers="<<joint_lowers
            <<" narrow_reads="<<narrow_reads<<" narrow_returns="<<narrow_returns
            <<" p0="<<guard_calls[0]<<" p1="<<guard_calls[1]<<" p2_writes="<<guard_calls[2]<<" p3_reads="<<guard_calls[3]
            <<" native_reads="<<native_reads<<" native_writes="<<native_writes<<" native_returns="<<native_returns
            <<" phy_reads="<<lane_reads[0]+lane_reads[1]<<" phy_writes="<<lane_writes[0]+lane_writes[1]
            <<" phy_returns="<<lane_returns[0]+lane_returns[1]<<" ch0="<<lane_returns[0]<<" ch1="<<lane_returns[1]
            <<" full_ack="<<full_record_ack<<" failure_prefix="<<prefix_ack<<" physical_errors="<<media_write_failures
            <<" modeled_writes="<<modeled_commits<<" good_readbacks="<<peer_goods<<" failure_readbacks="<<peer_faults
            <<" footer_hold="<<footer_hold<<" lower_hold="<<lower_hold<<" upper_hold="<<upper_hold
            <<" receipt_hold="<<receipt_hold<<" readback_hold="<<peer_hold<<"\n";
    }
};
} // namespace

int main(int argc,char** argv) {
    Verilated::commandArgs(argc,argv);
    try {Sim sim;sim.run();return 0;}
    catch(const std::exception& e) {std::cerr<<"de_gzip_readahead_store_128: "<<e.what()<<'\n';return 1;}
}
"""


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def derive(directory: Path) -> dict[str, bytes]:
    snapshots = {}
    for name, expected in PINS.items():
        raw = (directory / name).read_bytes()
        if sha256(raw) != expected:
            raise ValueError(f"unexpected exact P49 bytes for {name}")
        snapshots[name] = raw.decode("utf-8")
    return {f"{NEW}_top.sv": derive_sv(snapshots[f"{OLD}_top.sv"]).encode("utf-8"),
            f"{NEW}.cpp": derive_cpp(snapshots[f"{OLD}.cpp"]).encode("utf-8")}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path, help="directory containing the byte-exact P49 fixture pair")
    parser.add_argument("output", type=Path, nargs="?", help="fresh P75 output directory")
    parser.add_argument("--check", action="store_true", help="derive/verify/hash without writing")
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
        parser.exit(1, f"derive P75 fixture: {exc}\n")


if __name__ == "__main__":
    main()
