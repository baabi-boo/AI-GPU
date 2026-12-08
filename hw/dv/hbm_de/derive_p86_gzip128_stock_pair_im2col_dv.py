#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Produce only the P86 C++ driver by adapting the exact published P66 fixture.

The unchanged board I/D, firmware, scheduler, DCR and drain observations are
carried from a hash-bound P66 input. This projection supplies a new real
six-client media scoreboard and exercises the original good gzip128/im2col
job or an opt-in, separately reset matching upper scratch WRITE media error.
The independently reviewed P86 SV top is a separate input to the native gate.
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

P66_CPP = "tb_dxa_v2_rv64_guarded_role_pair_tile.cpp"
CPP_NAME = "tb_dxa_v2_gzip128_stock_pair_im2col_service.cpp"
P66_INPUTS = {
    P66_CPP: "a118fe2989a4ea64c7cf3c8969c0b615d162fc44a70f5bf0e6243052845a720d",
    "tb_dxa_v2_rv64_guarded_role_pair_tile_top.sv":
        "2ac88bbd805b01aaa70ad4016809df214b52ba6ffdd1c75b7c73af8366de08df",
}
BASE_CPP_SHA256 = "e468b5e542cd4417a342553f317ab8561dd7d265ce4008fb4f3b138c819af0b0"
BASE_CPP_BYTES = 75549
CPP_SHA256 = "b3f389441b00f6e7e12d26dcec7ae6f160fc9f3f08376621f0791d18c7a1c0d5"
CPP_BYTES = 83783


def replace_exact(text: str, old: str, new: str, count: int = 1) -> str:
    if text.count(old) != count:
        raise ValueError(f"unexpected P66 anchor multiplicity: {old.splitlines()[0]!r}")
    return text.replace(old, new)


def section(text: str, first: str, after: str, new: str) -> str:
    if text.count(first) != 1 or text.count(after) != 1:
        raise ValueError(f"nonunique P66 section: {first!r} -> {after!r}")
    lo, hi = text.index(first), text.index(after)
    if lo >= hi:
        raise ValueError("reversed P66 board fixture section")
    return text[:lo] + new + text[hi:]


EXACT_PATCH_1_OLD = "// Actual production two-island tile on public board interfaces only.\n// Stock suppliers, paired engine, mailbox and SRAM commits are passive traces.\n#include \"Vtb_dxa_v2_rv64_guarded_role_pair_tile_top.h\""
EXACT_PATCH_1_NEW = "// P86 derives only the checked stock board driver, with its I/D/DCR ownership\n// tests preserved. Source, scratch, metadata, and tensor all use the real\n// six-client guard/PHY pins; internal observations cannot drive results.\n#include \"Vtb_dxa_v2_gzip128_stock_pair_im2col_service_top.h\""


GEOMETRY = r"""constexpr Quad pc=0x20000;
constexpr unsigned expect_i=12, arrive_i=14, wait_i=22, local_i=23, fail_i=26, exit_i=28;
constexpr Quad wait_pc=pc+4*wait_i, local_pc=pc+4*local_i, exit_pc=pc+4*exit_i;
constexpr unsigned slot=3, warp_bit=1;
constexpr Quad mailbox=0x9000, claim_addr=mailbox, seq_addr=mailbox+32;
constexpr Quad status_addr=mailbox+64, ack_addr=mailbox+96, version_addr=mailbox+128;
constexpr Quad ordinary_seed=0x9110, architectural_sink=0x9100, stock_lmem_base=0x1fffc0000ULL;
constexpr Word source=0x271, source_lo=0x240, source_hi=0x340, scratch=0x500, scratch_end=0x580;
constexpr Word desc=0x180, desc_end=0x200, fill=0xa1b2c3d4u;
constexpr unsigned width=48, selected=5, lm_base=0x160, frame_size=151, record_size=128;
constexpr unsigned hold=8, timeout=3200, never=std::numeric_limits<unsigned>::max();
constexpr Word epoch=0x0101005a;
constexpr Word seq_for(unsigned j,unsigned r){return 0x10000u*(j+1u)+0x81u+0x20u*r;}
constexpr bool bit(unsigned x,unsigned n){return (x&(1u<<n))!=0;}
using Record=std::array<Byte,record_size>;
using Frame=std::array<Byte,frame_size>;
constexpr std::array<Byte,15> header{{0x1f,0x8b,8,0,0,0,0,0,0,0xff,1,0x80,0,0x7f,0xff}};
constexpr std::array<Byte,8> trailer{{0x38,0xb3,0xbb,0x8b,0x80,0,0,0}};
constexpr Byte decoded(unsigned i){return Byte(Byte(0x29+73*i)^(i>=64?0x6d:0)^0x76);}
constexpr Byte compressed(unsigned i){
    return i<header.size()?header[i]:i<header.size()+record_size?decoded(i-header.size()):
           trailer[i-header.size()-record_size];
}
constexpr std::array<Word,8> tensor_source{{0x538,0x53c,0x540,0x544,0x548,0x54c,0x550,0x554}};
constexpr std::array<Word,12> tensor_words{{fill,fill,fill,fill,0x8ac51c57u,0x56a1f833u,
    0x5fe0a972u,0x7304cd96u,0x9758e1aau,0xab7c05ceu,0xcf9059e2u,0xe3b47d06u}};
constexpr unsigned lmem_destination(unsigned elem){
    const unsigned offset=4*elem;
    return lm_base+(offset^((offset/32)*16));
}
constexpr unsigned probe(unsigned role){return role?0x178:0x170;}
constexpr Quad witness(unsigned role){return role?0x7304cd965fe0a972ULL:0x56a1f8338ac51c57ULL;}
constexpr Quad footprint_mask=0xffff0000ffffffffULL;
static_assert(source+header.size()==0x280&&source+frame_size==0x308
              &&lmem_destination(4)==0x170&&lmem_destination(6)==0x178
              &&lmem_destination(8)==0x190&&scratch+4+8+16+56+4==0x558);
"""


GZIP_SLICES = r"""struct Slice { Word address; unsigned size; };
constexpr std::array<Slice,21> slices{{
    {0x271,0},{0x272,1},{0x274,2},{0x278,3},{0x280,3},{0x288,3},{0x290,3},
    {0x298,3},{0x2a0,3},{0x2a8,3},{0x2b0,3},{0x2b8,3},{0x2c0,3},{0x2c8,3},
    {0x2d0,3},{0x2d8,3},{0x2e0,3},{0x2e8,3},{0x2f0,3},{0x2f8,3},{0x300,3},
}};
constexpr unsigned footer_slice=slices.size()-1;
static_assert(slices[footer_slice].address==0x300);
"""


PACKET_ORACLES = r"""// Independent little-endian descriptor and gzip member oracles.
template<std::size_t N> void put_le(std::array<Byte,N>& out,unsigned offset,Quad value,unsigned size){
    for(unsigned i=0;i<size;++i) out.at(offset+i)=Byte(value>>(8*i));
}
Beat descriptor(unsigned part) {
    Record record{};
    put_le(record,0,0x32415844u,4);
    record[4]=1; record[5]=5; record[6]=2; record[7]=5;
    put_le(record,8,scratch,8);
    for(unsigned a=0;a<4;++a) put_le(record,16+2*a,2,2);
    constexpr std::array<unsigned,5> extents{{2,2,1,1,3}};
    constexpr std::array<unsigned,4> strides{{4,8,16,56}};
    for(unsigned a=0;a<5;++a) put_le(record,26+2*a,extents[a],2);
    for(unsigned a=0;a<4;++a) put_le(record,56+6*a,strides[a],6);
    put_le(record,86,0x88776655a1b2c3d4ULL,8);
    put_le(record,94,width,4); put_le(record,102,1,2);
    put_le(record,104,0x00010001u,4); put_le(record,108,0x00010001u,4);
    put_le(record,112,0x00010000u,4);
    Beat out{};
    for(unsigned i=0;i<64;++i) out[i]=record.at(64*part+i);
    return out;
}
Beat scratch_data(unsigned part) {
    Beat out{};
    for(unsigned i=0;i<64;++i) out[i]=decoded(64*part+i);
    return out;
}
Record record_data() {
    Record out{};
    for(unsigned i=0;i<out.size();++i) out[i]=decoded(i);
    return out;
}
Beat initial_memory(unsigned beat) {
    Beat out{};
    for(unsigned i=0;i<64;++i) {
        const unsigned a=64*beat+i;
        out[i]=(a>=source&&a<source+frame_size)?compressed(a-source):Byte((113*a)^(a>>4)^0x47);
    }
    return out;
}
Word record_crc() {
    Word crc=~Word(0);
    for(Byte b:record_data()) {
        crc^=b;
        for(unsigned k=0;k<8;++k) crc=(crc>>1)^(Word(0xedb88320u)&(Word(0)-(crc&1)));
    }
    return ~crc;
}
Quad expected_narrow(Slice x) {
    Quad out=0;
    for(unsigned b=0;b<(1u<<x.size);++b) out|=Quad(compressed(x.address-source+b))<<(8*b);
    return out;
}
"""


LEDGERS = r"""struct Flight {
    unsigned client, beat, tag, ordinal;
    bool write;
    Beat data;
    bool native=false, cas=false, physical_paid=false, native_paid=false;
    unsigned native_tag=0, token=0, due=never;
};
struct Member {
    unsigned group=0, role=0, index=0;
    unsigned admitted=0, claim_sd=0, claimed=0, posted=0, version=0, empty_polls=0, seq_read=0, status_read=0;
    unsigned firmware_out=0, ack_sd=0, ack_accepted=0, exit_returns=0, local_reads=0, local_returns=0;
    unsigned owner_drains=0, mailbox_releases=0, member_done=0;
    unsigned ordinary_loads=0, ordinary_returns=0, backing_writes=0;
    unsigned flush_i=0, flush_d=0, flush_i_return=0, flush_d_return=0, dcr_receipts=0, held_flush=0;
    unsigned expect=0, arrival=0, waiter=0, expect_write=0, arrival_write=0, wait_write=0;
    unsigned tx_offer=0, tx_write=0, wakes=0, stalled=0, peer_held=0;
    bool allow_exit=false;
    std::array<unsigned,32> pc_hits{};
    Word seq() const {return seq_for(group,role);}
    Quad typed() const {return width;}
    Quad output() const {return witness(role);}
};
struct Job {
    unsigned index=0;
    unsigned cmd=0, store_cmd=0, verify=0, store_rsp=0, bind_hold=0;
    unsigned store_rsp_cycle=never, retire_cycle=never, host_cycle=never;
    unsigned compressed_n=0, decoded_n=0, narrow_issued=0, narrow_paid=0, clean_feed=0;
    unsigned footer_hold=0, upper_hold=0, launches=0, fetches=0, fetch_paid=0;
    unsigned tensor_issued=0, tensor_paid=0, child=0, engine=0, aggregate=0;
    unsigned n_banks=0, commits=0, physical_events=0, relays=0, results=0, raw=0;
    unsigned host=0, host_hold=0, boot_words=0, boot_starts=0, group_retires=0, scratch_releases=0;
    std::array<Member,2> member{};
    std::array<unsigned,3> banks{};
    std::array<Quad,3> footprint{};
    std::optional<Native> terminal;
    Word epoch() const {return ::epoch;}
};
class Bench {
    Vtb_dxa_v2_gzip128_stock_pair_im2col_service_top d;
    Job job{};
    Job* active=nullptr;
    std::array<std::optional<Flight>,6> flights{};
    std::array<std::optional<unsigned>,2> narrow_owner{};
    std::array<bool,2> narrow_guard_paid{};
    std::array<Beat,22> backing{};
    std::array<unsigned,6> guard_transfers{},guard_returns{};
    unsigned cycles=0,checks=0,phy_reads=0,phy_writes=0,native_retire=0,next_ordinal=0;
    unsigned retained_board_post=0, refused_old_certificate=0, paid_backing_stores=0;
    unsigned i_req=0,i_ret=0,d_req=0,d_ret=0;
    std::array<bool,2> receptive{}, hold_wait_fetch{}, flush_live{}, flush_read_sent{}, allow_flush_d{};
    std::array<std::optional<Quad>,2> ordinary_posted;
    std::array<Quad,2> recovered_output{};
    struct IRead {Quad address, tag; unsigned due; bool flush;};
    struct DRead {Quad tag, native_tag, value; unsigned port, kind, due;};
    enum : unsigned {VERSION, EMPTY, SEQUENCE, STATUS, ORDINARY, DFLUSH};
    std::array<std::optional<IRead>,2> ip;
    std::array<std::optional<DRead>,2> dp;
    std::array<std::optional<Quad>,2> local_tag;
"""


MEDIA_AND_TENSOR = r"""    void offer(bool next=false) {
        d.cmd_epoch=epoch+(next?0x10000u:0);
        d.cmd_source_addr=source; d.cmd_source_bytes=frame_size; d.cmd_stride3=56;
        for(unsigned r=0;r<2;++r){d.cmd_seq[r]=seq_for(unsigned(next),r);d.cmd_phase[r]=next;}
    }
    bool quiet_media() const {
        for(const auto& p:flights) if(p) return false;
        return true;
    }
    Flight* owed(unsigned client,unsigned beat) {
        if(flights[client]&&flights[client]->beat==beat&&flights[client]->cas
           &&!flights[client]->physical_paid)return &*flights[client];
        return nullptr;
    }
    void drive_phy() {
        d.phy_cmd_ready=3; d.phy_cpl_valid=0; d.phy_cpl_error=0;
        for(unsigned lane=0;lane<2;++lane) {
            d.phy_cpl_token[lane]=0; Code code{};
            for(const auto& p:flights) {
                if(!p||!p->cas||p->physical_paid||p->due>cycles||(p->beat&1)!=lane) continue;
                if(bit(d.phy_cpl_valid,lane)) continue; // one deterministic owned return per physical lane
                d.phy_cpl_valid|=1u<<lane; d.phy_cpl_token[lane]=p->token;
                if(!p->write) code=encode(backing.at(p->beat));
            }
            pack(d.phy_cpl_rcode[lane],code);
        }
    }
    Beat read_result(const Flight& f) const {return f.write?Beat{}:backing.at(f.beat);}
    void media(Job& j) {
        for(unsigned lane=0;lane<2;++lane) if(bit(d.phy_cpl_valid&d.phy_cpl_ready,lane)) {
            Flight* f=nullptr;
            for(auto& p:flights) if(p&&p->cas&&!p->physical_paid&&(p->beat&1)==lane
                                         &&p->token==d.phy_cpl_token[lane]) {
                need(!f,"duplicate true physical READ/WRITE debt");f=&*p;
            }
            need(f&&f->due<=cycles&&!bit(d.phy_cpl_error,lane)
                 &&unpack<72>(d.phy_cpl_rcode[lane])==(f->write?Code{}:encode(backing.at(f->beat))),
                 "physical return did not pay one genuine matched lane/token and RAM image");
            if(f->write) backing.at(f->beat)=f->data;
            f->physical_paid=true;
        }
        if(d.native_rsp_valid) {
            Flight* f=nullptr;
            for(auto& p:flights) if(p&&p->native&&!p->native_paid&&p->native_tag==d.native_rsp_tag) {
                need(!f,"two simultaneous claims to one native return");f=&*p;
            }
            need(f&&f->physical_paid&&bool(d.native_rsp_write)==f->write&&!d.native_rsp_error
                 &&!d.native_rsp_corrected&&unpack<64>(d.native_rsp_data)==read_result(*f),
                 "native return changed guard identity, matched PHY transport or exact data");
            if(d.native_rsp_ready){f->native_paid=true;++native_retire;}
        }

        for(unsigned c=0;c<6;++c) {
            if(bit(d.guard_rsp_valid,c)) {
                auto& p=flights[c];
                need(p&&p->native_paid&&p->physical_paid&&d.guard_rsp_tag[c]==p->tag
                     &&d.guard_rsp_op[c]==unsigned(p->write)&&!bit(d.guard_rsp_error,c)
                     &&!bit(d.guard_rsp_corrected,c)&&unpack<64>(d.guard_rsp_data[c])==read_result(*p),
                     "client terminal did not preserve the matched real lower operation, tag and bytes");
                if(bit(d.guard_rsp_ready,c)) {
                    if(c==3||c==4) {
                        need(narrow_owner[c-3]&&!narrow_guard_paid[c-3],"guard return did not belong to the busy gzip slot");
                        narrow_guard_paid[c-3]=true;
                    }
                    p.reset();++guard_returns[c];
                }
            }
            if(!bit(d.guard_req_valid,c))continue;
            const unsigned n=guard_transfers[c];
            const bool write=c==0||c==5;
            unsigned beat=0, tag=0xd0u;
            Beat data{};
            need(!flights[c]&&j.cmd&&(c>=3||j.launches==1),
                 "unowed/overlapping native client offer or group use before genuine bind/launch");
            if(c==0) {
                need(n<2&&j.store_rsp==1&&j.host==1,"metadata WRITE escaped matched prepared scratch authority");
                beat=desc/64+n;tag=n;data=descriptor(n);
            } else if(c==1) {
                need(n<2&&j.fetches==1&&guard_returns[0]==2,"metadata READ did not wait on both actual descriptor ACKs");
                beat=desc/64+n;tag=n;
            } else if(c==2) {
                need(n<tensor_source.size()&&j.child==1&&j.tensor_issued==n+1,
                     "tensor guard read carries no genuinely requested, checked P32 child word");
                beat=tensor_source.at(n)/64;
            } else if(c<5) {
                need(j.store_cmd==1&&narrow_owner[c-3]&&!narrow_guard_paid[c-3],
                     "gzip slot offered without its actual narrow READ acceptance");
                beat=slices.at(*narrow_owner[c-3]).address/64;
            } else {
                need(n<2&&j.clean_feed&&j.decoded_n==record_size&&j.compressed_n==frame_size
                     &&(n?j.verify==1&&guard_returns[5]==1&&d.store_acknowledged_prefix==64
                           :d.store_verify_valid&&!j.verify&&d.store_verify_tag==j.epoch()
                             &&d.store_verify_status==0&&unpack<record_size>(d.store_verify_record)==record_data()),
                     "scratch write ignored verified record or preceding separately acknowledged half");
                beat=scratch/64+n;tag=n;data=scratch_data(n);
            }
            need(d.guard_beat[c]==beat&&d.guard_tag[c]==tag&&d.guard_op[c]==unsigned(write)
                 &&d.guard_strobe[c]==(write?~Quad(0):0)&&unpack<64>(d.guard_data[c])==data,
                 "real six-client guard offer changed authorized address, full tag, direction, strobe or bytes");
            if(bit(d.guard_req_ready,c)) {
                flights[c]=Flight{c,beat,tag,++next_ordinal,write,data};
                ++guard_transfers[c];
            }
        }
        if(d.native_req_valid) {
            Flight* f=nullptr;
            for(auto& p:flights) {
                if(!p||p->beat!=d.native_req_beat)continue;
                if(p->native)need(p->native_paid,"guard opened another operation on a genuinely live same beat");
                else if(!f||p->ordinal<f->ordinal)f=&*p;
            }
            need(f&&bool(d.native_req_write)==f->write&&unpack<64>(d.native_req_data)==f->data,
                 "native guard/controller request discarded authorized full physical address or write payload");
            if(d.native_req_ready){
                for(const auto& p:flights)
                    need(!p||!p->native||p->native_paid||p->native_tag!=d.native_req_tag,"duplicate live native token");
                f->native=true;f->native_tag=d.native_req_tag;
            }
        }
        for(unsigned lane=0;lane<2;++lane) if(bit(d.phy_cmd_valid&d.phy_cmd_ready,lane)) {
            const unsigned op=d.phy_cmd_op[lane];
            if(op!=2&&op!=3)continue; // real row/refresh commands carry no modeled CAS response
            const unsigned beat=((unsigned(d.phy_cmd_row[lane])*8+d.phy_cmd_bank[lane])*64+d.phy_cmd_col[lane])*2+lane;
            Flight* f=nullptr;
            for(auto& p:flights) if(p&&p->native&&!p->cas&&p->beat==beat&&p->write==(op==3)) {
                need(!f,"physical CAS could not be uniquely assigned to genuine native offer");f=&*p;
            }
            need(f&&unpack<72>(d.phy_cmd_wcode[lane])==(f->write?encode(f->data):Code{}),
                 "physical CAS direction, stripe, row/column or full SECDED write codeword changed");
            for(const auto& p:flights) if(p&&p->cas&&!p->physical_paid&&(p->beat&1)==lane)
                need(p->token!=d.phy_cmd_token[lane],"two live physical debts shared an echoed token");
            f->cas=true;f->token=d.phy_cmd_token[lane];
            f->due=(f->client==5&&beat==(scratch+64)/64)||(f->client>=3&&f->client<5&&beat==0x300/64)
                   ?never:cycles+3;
            if(f->write)++phy_writes;
            else {
                if(f->client==1)need(backing[beat]==descriptor(beat-desc/64),"real P32 readback did not find the exact previously committed descriptor");
                if(f->client==2)need(backing[beat]==scratch_data(beat-scratch/64),"stock tensor read did not use the two physically committed scratch beats");
                ++phy_reads;
            }
        }
    }
    void store_inputs(Job& j) {
        if(d.store_cmd_valid) {
            need(j.cmd==1&&!j.store_cmd&&d.store_cmd_tag==j.epoch()&&d.store_cmd_source==source
                 &&d.store_cmd_bytes==frame_size&&d.store_source_lo==source_lo&&d.store_source_hi==source_hi
                 &&d.store_cmd_dst==scratch&&d.store_dst_lo==scratch&&d.store_dst_hi==scratch_end
                 &&d.store_cmd_fire==d.store_cmd_ready,"P75 offer lost the captured exact source, epoch or scratch authority");
            if(d.store_cmd_fire)++j.store_cmd;
        } else need(!d.store_cmd_fire,"false P75 command acceptance");
        if(d.read_req_valid) {
            const unsigned slot=d.read_req_tag, k=j.narrow_issued;
            need(j.store_cmd==1&&slot<2&&k<slices.size()&&!narrow_owner[slot]&&bit(d.child_req_valid,slot)
                 &&d.read_req_addr==slices[k].address&&d.read_req_size==slices[k].size
                 &&d.child_req_addr[slot]==d.read_req_addr&&d.child_req_size[slot]==d.read_req_size,
                 "real split gzip reader did not use the exact greedy narrow request and empty owning slot");
            if(d.read_req_ready){
                need(bit(d.child_req_ready,slot),"narrow dispatch did not reach its actual per-port reader");
                narrow_owner[slot]=k;narrow_guard_paid[slot]=false;++j.narrow_issued;
            }
        }
        if(d.read_rsp_valid) {
            const unsigned slot=d.read_rsp_tag;
            need(slot<2&&narrow_owner[slot]&&narrow_guard_paid[slot]&&*narrow_owner[slot]==j.narrow_paid
                 &&!d.read_rsp_corrected&&!d.read_rsp_error&&d.read_rsp_data==expected_narrow(slices.at(j.narrow_paid)),
                 "narrow gzip read did not preserve oldest exact authorized returned bytes");
            if(d.read_rsp_ready){narrow_owner[slot].reset();narrow_guard_paid[slot]=false;++j.narrow_paid;}
        }
        if(d.feed_out_valid) {
            need(j.compressed_n<frame_size&&d.feed_out_data==compressed(j.compressed_n)
                 &&bool(d.feed_out_last)==(j.compressed_n+1==frame_size),
                 "true reader fed a different gzip record, LAST or retry");
            if(d.feed_out_ready)++j.compressed_n;
        }
        if(d.gzip_out_valid) {
            need(j.decoded_n<record_size&&d.gzip_out_data==decoded(j.decoded_n)
                 &&bool(d.gzip_out_last)==(j.decoded_n+1==record_size),
                 "true gzip output did not match independent full 128-byte record");
            if(d.gzip_out_ready)++j.decoded_n;
        }
        if(d.feed_rsp_valid&&d.feed_rsp_ready) {
            need(!j.clean_feed&&!d.feed_rsp_status&&j.compressed_n==frame_size
                 &&j.narrow_issued==slices.size()&&j.narrow_paid==slices.size(),
                 "source terminal arrived without exact real compressed coverage");
            ++j.clean_feed;
        }
    }
    void store_authority(Job& j,unsigned old_writes) {
        const bool writer_fire=bit(d.guard_req_valid&d.guard_req_ready,5);
        const bool lower=writer_fire&&guard_transfers[5]==1;
        need(d.store_acknowledged_prefix==64*old_writes
             &&bool(d.store_write_confirms_beat)==bit(d.guard_rsp_valid&d.guard_rsp_ready,5)
             &&bool(d.store_verify_fire)==lower&&bool(d.store_lower_write_fire)==lower,
             "two genuine physical writer credits and joint verified lower-only acceptance diverged");
        if(d.store_verify_valid)
            need(j.clean_feed&&j.decoded_n==record_size&&j.compressed_n==frame_size&&d.store_verify_tag==j.epoch()
                 &&!d.store_verify_status&&unpack<record_size>(d.store_verify_record)==record_data(),
                 "the actual held integrity result changed its full 1024-bit verified record");
        if(d.store_verify_fire) {need(!j.verify&&d.store_verify_ready,"duplicate/nonpaid record verification");++j.verify;}
        if(d.tile_bind_valid)
            need(j.store_rsp==1&&cycles>=j.store_rsp_cycle+2&&old_writes==2&&quiet_media()
                 &&d.tile_bind_payload_base==scratch&&d.tile_bind_payload_end==scratch_end,
                 "stock bind first offer bypassed paid full store receipt or the registered diagnostic edge");
        if(!j.host)
            need(!d.boot_write&&!d.boot_start&&!d.publish_fire&&!d.fetch_cmd_valid
                 &&!d.core_launch_fire[0]&&!d.core_launch_fire[1]&&!(d.guard_req_valid&7)
                 &&!d.lease_active,"stock boot/media escaped actual handoff");
        if(!j.store_rsp)
            need(!d.tile_bind_valid&&!d.raw_valid&&!d.rsp_store_valid,"prefix/staging alone minted group or public success");
        if(d.store_rsp_valid) {
            need(j.store_cmd==1&&j.verify==1&&!j.store_rsp&&d.store_rsp_tag==j.epoch()
                 &&!d.store_rsp_status&&d.store_rsp_committed_bytes==record_size
                 &&old_writes==2&&quiet_media()&&!d.tile_bind_valid,
                 "matched store terminal preceded the true separate writer ACKs or elided its registration");
            if(d.store_rsp_fire) {need(d.store_rsp_ready,"false store transfer");++j.store_rsp;j.store_rsp_cycle=cycles;}
        } else need(!d.store_rsp_fire,"fabricated store receipt acceptance");
    }
    void banks(Job& j) {
        need(!(d.bank_valid&2)&&!(d.bank_fire&2)&&(!d.bank_fire||d.bank_fire==1||d.bank_fire==4)
             &&d.bank_fire==(d.bank_valid&d.bank_ready),"actual stock DMA offer or handshake used an unselected/nonunique physical slot");
        if(d.commit_valid) {
            need(j.commits<j.n_banks&&!d.commit_error&&d.commit_slot==2*(j.commits%2),
                 "actual row commit was not backed by the specific selected physical SRAM acceptance");
            if(d.commit_ready)++j.commits;
        }
        for(unsigned c=0;c<3;++c) {
            if(bit(d.bank_valid,c)) {
                const unsigned elem=j.n_banks/2,a=lmem_destination(elem), off=a%32;
                need(j.child==1&&elem<tensor_words.size()&&c==2*(j.n_banks%2)
                     &&d.bank_row[c]==a/32&&d.bank_strobe[c]==(Word(15)<<off)
                     &&le(unpack<32>(d.bank_data[c]),off,4)==tensor_words.at(elem)
                     &&j.tensor_paid==(elem<4?0:elem-3),
                     "exact SW32 SRAM row/strobe or data failed: four OOB fills precede actual in-range scratch words");
                if(bit(d.bank_fire,c)) {
                    const Quad footprint=Quad(15)<<(a-lm_base);
                    need(d.bank_mask[c]==1u<<(off/8)&&!(j.footprint[c]&footprint),
                         "wrong selected physical bank or repeated physical four-byte footprint");
                    j.footprint[c]|=footprint;
                    ++j.n_banks;++j.banks[c];
                }
            }
            if(!bit(d.bank_fire,c))need(!d.bank_mask[c],"unowned or premature physical SRAM write");
        }
    }
    void transfer(Job& j) {
        if(d.fetch_cmd_valid) {
            need(j.launches==1&&!j.fetches&&j.store_rsp==1&&guard_returns[0]==2
                 &&d.fetch_cmd_tag==j.epoch()&&d.fetch_cmd_addr==desc&&d.fetch_cmd_lo==desc&&d.fetch_cmd_hi==desc_end
                 &&d.fetch_payload_lo==scratch&&d.fetch_payload_hi==scratch_end,
                 "actual P32 command lost the paid fixed grant, exact physical descriptor/record or epoch");
            if(d.fetch_cmd_ready)++j.fetches;
        }
        if(d.child_fire) {
            need(j.fetches==1&&j.launches==1&&!j.child&&guard_returns[1]==2
                 &&d.child_tag==j.epoch()&&d.child_source==scratch&&d.child_mask==selected&&!d.child_input_bytes
                 &&d.child_expected==width&&d.child_rank==5&&d.child_extent0==2
                 &&d.child_elem==2&&!d.child_codec&&!d.child_decompress
                 &&d.child_shape==0x02020202ULL&&d.child_extents==0x0301010202ULL&&!d.child_origin
                 &&d.child_strides[0]==4&&d.child_strides[1]==8&&d.child_strides[2]==16
                 &&d.child_strides[3]==56&&d.child_strides[4]==0
                 &&d.child_swizzle==1&&d.child_im2col&&d.child_batch==1&&d.child_step==0x0101
                 &&d.child_dilation==0x0101&&d.child_pad==0x0100&&d.child_lmem_base==lm_base,
                 "real P9 admission did not come from the exact canonical guarded im2col descriptor");
            ++j.child;
        }
        if(d.fetch_rsp_valid) {
            need(j.child==1&&!j.fetch_paid&&d.fetch_rsp_tag==j.epoch()&&!d.fetch_rsp_status
                 &&d.fetch_rsp_meta_beats==2&&!d.fetch_rsp_corrected,
                 "real P32 typed admission changed its exact original scope or clean two metadata reads");
            if(d.fetch_rsp_ready)++j.fetch_paid;
        }
        if(d.src_valid) {
            need(j.child==1&&j.tensor_issued==j.tensor_paid&&j.tensor_issued<tensor_source.size()
                 &&j.commits==2*(4+j.tensor_issued)&&d.src_addr==tensor_source[j.tensor_issued]&&d.src_size==2,
                 "real tensor read arrived before four actual OOB fills or changed exact authorized scratch word");
            if(d.src_ready)++j.tensor_issued;
        }
        if(d.src_rsp_valid) {
            need(j.tensor_issued==j.tensor_paid+1&&guard_returns[2]==j.tensor_paid+1
                 &&!d.src_error&&!d.src_corrected&&d.src_value==tensor_words.at(4+j.tensor_paid),
                 "real P9 narrow response was not the exact protected scratch word or filled OOB incorrectly");
            if(d.src_rsp_ready)++j.tensor_paid;
        }
        if(d.engine_terminal_fire) {
            need(j.child==1&&j.tensor_paid==tensor_source.size()&&!j.engine&&d.engine_tag==j.epoch()
                 &&d.engine_mask==selected&&!d.engine_status&&!d.engine_codec&&j.n_banks==24&&j.commits==24
                 &&j.footprint==std::array<Quad,3>{footprint_mask,0,footprint_mask}
                 &&d.engine_bytes[0]==width&&!d.engine_bytes[1]&&d.engine_bytes[2]==width,
                 "actual engine terminal did not follow all 96 physical stock LMEM bytes and both causally paid lanes");
            ++j.engine;
        }
        need(!(d.source_event_valid&2)&&!(d.source_event_ready&2),"inactive native slot1 was not disconnected");
        for(unsigned c=0;c<3;c+=2) if(bit(d.source_event_valid,c)) {
            need(j.engine==1&&!bit(j.physical_events,c)&&d.source_event_tag[c]==j.epoch()
                 &&!d.source_event_outcome[c]&&d.source_event_bytes[c]==width&&j.banks[c]*4==width,
                 "genuine source CTA event advanced without matching stock commits and live epoch");
            if(bit(d.source_event_ready,c))j.physical_events|=1u<<c;
        }
        if(d.agg_native_valid) {
            need(j.engine==1&&!j.aggregate&&j.physical_events==selected&&d.agg_tag==j.epoch()
                 &&d.agg_mask==selected&&d.agg_notified==selected&&!d.agg_outcome&&!d.agg_status&&!d.agg_codec
                 &&d.agg_bytes[0]==width&&!d.agg_bytes[1]&&d.agg_bytes[2]==width,
                 "original P9 aggregate did not retain both paid physical endpoints");
            if(d.agg_native_fire)++j.aggregate;
        }
    }
"""


ROLE_PROJECTION = r"""    Native expected_terminal(const Job& j) {
        return {j.epoch(),{0,128,1,0,2,0,1,selected,selected,0,0,0,0},{width,0,width}};
    }
    void projection(Job& j) {
        const unsigned prior_relays=j.relays;
        const bool prior_terminal=bool(j.terminal);
        if(d.terminal_valid) {
            need(j.launches==1&&!prior_terminal&&j.fetch_paid==1&&j.aggregate==1&&j.physical_events==selected
                 &&quiet_media()&&source_terminal()==expected_terminal(j),
                 "actual original P41 receipt differs from independently observed physical store, fetch and bank closure");
            if(d.terminal_ready)j.terminal=source_terminal();
        }
        if(d.raw_valid) {
            need(prior_terminal&&!j.raw&&raw_terminal()==*j.terminal&&raw_terminal()==expected_terminal(j)
                 &&d.rsp_group_valid&&d.rsp_success&&!d.rsp_status&&d.rsp_store_valid&&!d.rsp_store_status
                 &&d.rsp_store_verify_valid&&!d.rsp_store_verify_status&&d.rsp_store_source_valid
                 &&!d.rsp_store_source_status&&d.rsp_store_source_bytes==frame_size&&!d.rsp_store_source_prefix_corrected
                 &&d.rsp_store_gzip_valid&&!d.rsp_store_gzip_status&&!d.rsp_store_raw_error
                 &&d.rsp_store_staged_bytes==record_size&&d.rsp_store_committed_bytes==record_size,
                 "held public receipt replaced actual original result or the exact independently paid store tuple");
            if(d.raw_ready){++j.raw;j.host_cycle=cycles;}else ++j.host_hold;
        }
        need(bool(d.pair_rsp_fire)==bool(d.raw_valid&&d.raw_ready),"native P66 receipt was consumed independently of the public host edge");
        for(unsigned r=0;r<2;++r) {
            const unsigned c=2*r;
            if(bit(d.role_event_valid,r)) {
                need(bit(j.physical_events,c)&&!bit(prior_relays,r)&&d.role_event_epoch[r]==j.epoch()
                     &&!d.role_event_outcome[r]&&d.role_event_bytes[r]==4*j.banks[c],
                     "role event does not match its own actual paid slot and complete group epoch");
                if(bit(d.role_event_ready,r))j.relays|=1u<<r;
            }
            if(bit(d.role_result_valid,r)) {
                need(prior_terminal&&!bit(j.results,r)&&bit(prior_relays,r)&&d.role_result_epoch[r]==j.epoch()
                     &&!d.role_result_kind[r]&&!d.role_result_status[r]&&d.role_result_bytes[r]==width
                     &&bit(d.role_result_child_admitted,r)&&bit(d.role_result_event_delivered,r),
                     "typed role receipt did not reconcile its original event with actual independent group terminal");
                if(bit(d.role_result_ready,r))j.results|=1u<<r;
            }
        }
    }
"""


EXACT_PATCH_9_OLD = "        const auto i=pc_index(a); return r&&i==9 ? 0x50000693u : image[i];"
EXACT_PATCH_9_NEW = "        const auto i=pc_index(a);\n        if(r&&i==9)return 0x50000693u; // actual private slot5, not the role0 slot3\n        if(r&&i==local_i)return 0x1784b603u;\n        return image[i];"


EXACT_PATCH_11_OLD = "                if(i==fail_i)need(j->media_error()&&j->status_read==1&&!j->waiter,\"nonfailure fetched the error-reporting branch\");\n"
EXACT_PATCH_11_NEW = ""


EXACT_PATCH_12_OLD = "                         &&(j->media_error()?(!j->local_reads&&!j->local_returns&&!j->waiter&&!j->wakes):\n                                              (j->local_reads==1&&j->local_returns==1&&j->wakes==1)),\n                         \"ordinary posted board witness disagrees with own typed branch or architecturally loaded stock LMEM\");"
EXACT_PATCH_12_NEW = "                         &&j->local_reads==1&&j->local_returns==1&&j->wakes==1,\n                         \"ordinary posted board witness disagrees with the genuine stock LMEM LD\");"


COMMAND_OBSERVATION = r"""        if(d.cmd_fire) {
            need(j&&!j->cmd&&d.cmd_valid&&d.cmd_ready&&d.cmd_epoch==j->epoch()
                 &&!d.scratch_lease_active&&!d.host_bind_fire&&!d.lease_active,
                 "distinct outer scratch ownership captured an inactive or stale command");
            ++j->cmd;
        }
        if(j&&j->cmd&&!d.cmd_fire&&!j->scratch_releases)
            need(d.scratch_lease_active&&d.scratch_lease_epoch==j->epoch()&&!d.cmd_ready&&d.busy,
                 "scratch identity changed or escaped before its independent release");
        if(d.host_bind_fire) {
            need(j&&j->cmd==1&&j->store_rsp==1&&!j->host&&!d.cmd_valid&&d.tile_bind_valid&&d.tile_bind_ready
                 &&d.scratch_lease_active&&d.scratch_lease_epoch==j->epoch()&&cycles>=j->store_rsp_cycle+2,
                 "underlying pair bind did not receive exactly the registered, fully paid old preparation");
            ++j->host;
        }
"""


EXACT_PATCH_21_OLD = "d.rsp_member_seq[r]==j->member[r].seq()&&d.rsp_member_kind[r]==j->kind()\n                     &&d.rsp_member_status[r]==j->status()&&d.rsp_member_bytes[r]==j->member[r].count(0),"
EXACT_PATCH_21_NEW = "d.rsp_member_seq[r]==j->member[r].seq()&&!d.rsp_member_kind[r]\n                     &&!d.rsp_member_status[r]&&d.rsp_member_bytes[r]==width,"


NATIVE_RELEASE_AND_TICK = r"""        if(d.group_retire_fire) {
            need(j&&j->raw==1&&cycles>=j->host_cycle+2&&j->results==3
                 &&j->member[0].member_done==1&&j->member[1].member_done==1
                 &&d.member_lease[0]&&d.member_lease[1]&&d.lease_epoch==j->epoch()&&d.lease_active
                 &&d.scratch_lease_active&&!d.scratch_release_fire&&!d.cmd_ready&&!j->group_retires,
                 "atomic real native retirement outran public host receipt or either owner");
            ++j->group_retires;j->retire_cycle=cycles;
        }
        if(d.scratch_release_fire) {
            need(j&&j->group_retires==1&&!j->scratch_releases&&cycles==j->retire_cycle+1
                 &&d.scratch_lease_active&&d.scratch_lease_epoch==j->epoch()
                 &&!d.lease_active&&!d.member_lease[0]&&!d.member_lease[1]&&!d.cmd_ready&&!d.raw_valid,
                 "scratch was freed without distinct matched post-native closure");
            ++j->scratch_releases;
        }
    }
    void tick() {
        need(cycles<15000,"bounded P86 fixture exceeded cycle budget");
        settle();
        if(!d.reset) {
            need(!d.protocol_fault&&!d.tile_faults&&!d.service_fault&&!d.guard_fault&&!d.phy_protocol_fault
                 &&!d.refresh_overdue&&!d.native_slot1_active&&!d.quarantined&&!d.group_quarantined,
                 "unexpected clean-path hardware diagnostic or inactive physical slot traffic");
            auto* j=active;
            for(unsigned r=0;r<2;++r) {
                barrier(j?&j->member[r]:nullptr,r);
                instructions(j?&j->member[r]:nullptr,r);
            }
            if(j) {
                if(j->launches&&!j->terminal)
                    need(d.source_lease_valid&&d.source_lease_tag==j->epoch()
                         &&bool(d.source_child_admitted)==bool(j->child),
                         "live P41 lease changed exact accepted scratch group or child");
                if(d.publish_fire) {
                    need(!j->launches&&j->host==1&&j->member[0].claimed==1&&j->member[1].claimed==1
                         &&j->member[0].expect_write==1&&j->member[1].expect_write==1,
                         "P41 premature publish before genuine paired CLAIM and EXPECT");
                    ++j->launches;
                }
                const auto old_writes=guard_returns[5];
                media(*j); store_inputs(*j); store_authority(*j,old_writes);
                banks(*j);transfer(*j);projection(*j);
            }else need(!d.cmd_fire&&!d.host_bind_fire&&!d.scratch_lease_active&&!d.publish_fire&&!d.bank_fire
                       &&!d.guard_req_valid&&!d.guard_rsp_valid&&!d.terminal_valid&&!d.raw_valid&&!d.scratch_release_fire,
                       "candidate with VALID low had unowned HBM, stock, or scratch side effects");
            for(unsigned r=0;r<2;++r)data(j?&j->member[r]:nullptr,r);
            observe_owners(j);
        }
        d.clk=1;d.eval();++cycles;settle();
    }
"""


RUN = r"""    void run_job(Job& j) {
        for(unsigned r=0;r<2;++r){
            j.member[r].role=r;d.sink_ready[r]=0;d.txbar_allow[r]=0;d.board_attest[r]=31;
            d.program_ack_allow[r]=0;d.owner_drain_allow[r]=0;
            d.drain_epoch[r]=j.epoch();d.drain_seq[r]=j.member[r].seq();
        }
        active=&j;d.raw_ready=0;
        offer();d.cmd_valid=1;
        until([&]{return j.cmd==1;},"legal host request never booked a distinct scratch lease");
        d.cmd_valid=0;
        d.cmd_source_addr=0x700;d.cmd_source_bytes=1;d.cmd_stride3=84;d.cmd_epoch^=0x80000000u;
        for(unsigned r=0;r<2;++r){d.cmd_seq[r]^=0x01000000u;d.cmd_phase[r]^=1;}
        settle();

        auto footer=[&]() -> Flight* {
            if(auto* f=owed(3,0x300/64))return f;
            return owed(4,0x300/64);
        };
        until([&]{return footer()&&j.decoded_n==record_size;},"no genuine accepted footer RD held after all provisional gzip bytes");
        for(unsigned k=0;k<hold;++k){
            need(footer()&&footer()->due==never&&j.compressed_n==143&&j.decoded_n==record_size
                 &&!d.store_verify_valid&&!d.store_rsp_valid&&!d.tile_bind_valid&&!d.raw_valid
                 &&!guard_transfers[5]&&!(d.guard_req_valid&0x27),
                 "buffered 128 bytes escaped the still-owed actual gzip trailer READ");
            ++j.footer_hold;tick();
        }
        footer()->due=cycles;settle();
        until([&]{return owed(5,(scratch+64)/64)!=nullptr;},"the actual second full physical scratch WRITE never became owed");
        for(unsigned k=0;k<hold;++k){
            auto* f=owed(5,(scratch+64)/64);
            need(f&&f->due==never&&f->tag==1&&j.verify==1&&guard_transfers[5]==2&&guard_returns[5]==1
                 &&backing[scratch/64]==scratch_data(0)&&backing[(scratch+64)/64]==initial_memory((scratch+64)/64)
                 &&d.store_acknowledged_prefix==64&&!j.store_rsp&&!d.store_rsp_valid&&!d.tile_bind_valid
                 &&!d.host_bind_fire&&!d.raw_valid&&d.scratch_lease_active&&!d.lease_active,
                 "clean lower prefix became stock launch authority while original upper PHY token was still owed");
            ++j.upper_hold;tick();
        }

        // Withdraw a trusted board READY witness, without claiming false drain.
        // An offered P66 bind must remain stable while the exact prepared lease waits.
        d.board_attest[1]=30;
        owed(5,(scratch+64)/64)->due=cycles;settle();
        until([&]{return d.tile_bind_valid;},"unchanged tile did not receive prepared full lease after actual upper ACK");
        for(unsigned k=0;k<hold;++k){
            need(d.tile_bind_valid&&!d.tile_bind_ready&&!d.host_bind_fire&&j.store_rsp==1&&j.verify==1
                 &&j.store_rsp_cycle+2<=cycles&&!d.lease_active&&quiet_media()
                 &&backing[(scratch+64)/64]==scratch_data(1),
                 "held prepared P66 offer was replaced, consumed early, or never reached full real scratch commitment");
            ++j.bind_hold;tick();
        }
        d.board_attest[1]=31;settle();
        until([&]{return j.host==1;},"prepared exact P66 bind did not accept once both true board paths were quiet");
        d.board_attest[0]=d.board_attest[1]=16;settle();

        const unsigned lead=0, peer=1;
        hold_wait_fetch[peer]=true;
        until([&]{return j.launches==1;},"genuinely admitted stock roles did not both CLAIM and apply EXPECT");
        until([&]{return ip[peer]&&ip[peer]->address==wait_pc&&!ip[peer]->flush&&j.member[peer].status_read==1;},
              "actual peer board WAIT instruction debt was not independently held");
        own_success(j,lead);finish_member(j,lead);
        for(unsigned k=0;k<hold;++k){
            need(j.member[lead].member_done==1&&j.member[lead].wakes==1&&!j.member[peer].waiter
                 &&!j.member[peer].member_done&&ip[peer]&&ip[peer]->address==wait_pc&&!d.i_rsp_valid[peer]
                 &&!bit(d.tile_ipath_idle,peer)&&bit(d.tile_sealed,lead)&&!bit(d.tile_sealed,peer)
                 &&!d.raw_valid&&!d.cmd_ready&&d.scratch_lease_active&&d.member_lease[0]&&d.member_lease[1],
                 "first complete actual role was not independent of peer's unpaid board instruction/owner");
            ++j.member[lead].peer_held;tick();
        }
        hold_wait_fetch[peer]=false;own_success(j,peer);finish_member(j,peer);
        offer(true);settle(); // Never assert VALID for the prospective successor.
        until([&]{return d.raw_valid;},"genuine P41 + both members did not yield one outward receipt");
        for(unsigned k=0;k<hold;++k) {
            need(d.raw_valid&&!d.cmd_ready&&!d.group_retire_fire&&!d.scratch_release_fire
                 &&d.scratch_lease_active&&d.member_lease[0]&&d.member_lease[1]
                 &&!d.pair_rsp_fire&&d.tile_sealed==3,"held host receipt prematurely freed ownership or scratch");
            tick();
        }
        d.raw_ready=1;settle();
        until([&]{return j.raw==1;},"public receipt was not actually paid");d.raw_ready=0;settle();
        until([&]{return j.scratch_releases==1&&!d.scratch_lease_active&&!d.lease_active
                       &&!d.member_lease[0]&&!d.member_lease[1];},
              "matched native retirement and strictly later scratch-only release were not paid");
        for(unsigned r=0;r<2;++r) {
            const auto& m=j.member[r];
            need(m.admitted==1&&m.claimed==1&&m.posted==1&&m.expect_write==1&&m.arrival_write==1
                 &&m.version==1&&m.empty_polls>0&&m.seq_read==1&&m.status_read==1&&m.firmware_out==1
                 &&m.ack_accepted==1&&m.exit_returns==1&&m.owner_drains==1&&m.mailbox_releases==1&&m.member_done==1
                 &&m.ordinary_loads==1&&m.ordinary_returns==1&&m.backing_writes==1&&m.flush_i==1&&m.flush_d==1
                 &&m.flush_i_return==1&&m.flush_d_return==1&&m.dcr_receipts==1&&m.held_flush==hold
                 &&recovered_output[r]==m.output()&&!ordinary_posted[r]
                 &&!ip[r]&&!dp[r]&&!local_tag[r]&&m.wait_write==1&&m.tx_write==1&&m.wakes==1
                 &&m.local_returns==1&&m.stalled==hold,"stock role's real WAIT/LMEM/ACK/DCR/transport ledgers did not close");
        }
        need(j.cmd==1&&j.store_cmd==1&&j.store_rsp==1&&j.verify==1&&j.host==1&&j.boot_words==20&&j.boot_starts==1
             &&j.footer_hold==hold&&j.upper_hold==hold&&j.bind_hold==hold&&j.host_hold==hold
             &&j.launches==1&&j.fetches==1&&j.fetch_paid==1&&j.aggregate==1&&j.raw==1
             &&j.physical_events==5&&j.results==3&&j.relays==3&&j.n_banks==24&&j.commits==24
             &&j.group_retires==1&&j.member[lead].peer_held==hold&&j.scratch_releases==1
             &&j.narrow_paid==slices.size()&&j.clean_feed==1&&j.tensor_paid==8&&quiet_media(),
             "single truthful prepared-to-stock pipeline did not keep all original causal cuts");
        active=nullptr;settle();
    }
public:
    void run() {
        d.clk=0;d.reset=1;d.cmd_valid=0;offer();d.raw_ready=0;
        for(unsigned r=0;r<2;++r){
            d.dcr_valid[r]=0;d.dcr_write[r]=0;d.dcr_addr[r]=0;d.dcr_data[r]=0;
            d.txbar_allow[r]=0;d.program_ack_allow[r]=0;d.owner_drain_allow[r]=0;
            d.drain_epoch[r]=0;d.drain_seq[r]=0;d.sink_ready[r]=0;d.board_attest[r]=31;
        }
        need(record_crc()==0x8bbbb338u&&le(trailer,0,4)==record_crc()&&le(trailer,4,4)==record_size
             &&scratch_data(0)!=scratch_data(1),"independent exact 151-byte gzip/CRC stimulus");
        for(unsigned n=0;n<tensor_source.size();++n) {
            const auto p=tensor_source[n]-scratch;
            need(le(scratch_data(p/64),p%64,4)==tensor_words[n+4],
                 "independent im2col word constants disagree with the literal record");
        }
        for(unsigned i=0;i<backing.size();++i)backing[i]=initial_memory(i);
        step(6);d.reset=0;tick();settle();
        until([&]{return d.cmd_ready;},"inactive legal first candidate never saw prospective fresh P66 READY");
        need(!d.cmd_fire&&!d.host_bind_fire&&!d.scratch_lease_active,"legal candidate with VALID low consumed authority");
        run_job(job);
        until([&]{return d.cmd_ready;},"original scratch/native release did not restore prospective healthy command readiness");
        step(hold);
        need(paid_backing_stores==2&&retained_board_post==2*hold&&refused_old_certificate==4
             &&guard_transfers[0]==2&&guard_transfers[1]==2&&guard_transfers[2]==8
             &&guard_transfers[3]>0&&guard_transfers[4]>0&&guard_transfers[3]+guard_transfers[4]==21
             &&guard_transfers[5]==2&&guard_returns==guard_transfers&&phy_reads==31&&phy_writes==4
             &&native_retire==35&&i_req==i_ret&&d_req==d_ret&&quiet_media(),
             "original six-client source/descriptor/scratch and actual matched physical/readback totals did not reconcile");
        std::cout<<"PASS dxa_v2_gzip128_stock_pair_im2col_service checks="<<checks<<" cycles="<<cycles
          <<" jobs="<<job.cmd<<" gzip_narrow="<<job.narrow_paid<<" gzip_input="<<job.compressed_n
          <<" gzip_verified="<<job.decoded_n<<" scratch_writes="<<guard_returns[5]
          <<" footer_hold="<<job.footer_hold<<" upper_hold="<<job.upper_hold<<" bind_hold="<<job.bind_hold
          <<" stock_pair_binds="<<job.host<<" native="<<native_retire<<" phy_reads="<<phy_reads<<" phy_writes="<<phy_writes
          <<" metadata_writes="<<guard_returns[0]<<" metadata_reads="<<guard_returns[1]<<" tensor_reads="<<job.tensor_paid
          <<" bank_commits="<<job.commits<<" committed_bytes="<<job.commits*4<<" slot0_footprint="<<job.footprint[0]
          <<" slot1_footprint="<<job.footprint[1]<<" slot2_footprint="<<job.footprint[2]
          <<" role0_stock_ld="<<recovered_output[0]<<" role1_stock_ld="<<recovered_output[1]
          <<" stock_wakes="<<job.member[0].wakes+job.member[1].wakes
          <<" peer_wait_hold="<<job.member[0].peer_held<<" host_hold="<<job.host_hold
          <<" owner_drains="<<job.member[0].owner_drains+job.member[1].owner_drains
          <<" dcr_returns="<<job.member[0].dcr_receipts+job.member[1].dcr_receipts
          <<" group_retires="<<job.group_retires<<" scratch_releases="<<job.scratch_releases<<"\n";
        d.final();
    }
"""



UPPER_PATCH_1_OLD = "    unsigned retained_board_post=0, refused_old_certificate=0, paid_backing_stores=0;"
UPPER_PATCH_1_NEW = (
    "    unsigned retained_board_post=0, refused_old_certificate=0, paid_backing_stores=0;\n"
    "    bool upper_store_error=false;\n"
    "    unsigned physical_store_errors=0, native_store_errors=0, guard_store_errors=0;\n"
    "    unsigned failed_reuse_hold=0, failed_staged_bytes=0, failed_committed_bytes=0;"
)


UPPER_PATCH_2_OLD = (
    "    void drive_phy() {\n"
    "        d.phy_cmd_ready=3; d.phy_cpl_valid=0; d.phy_cpl_error=0;"
)
UPPER_PATCH_2_NEW = (
    "    bool fail_upper(const Flight& f) const {\n"
    "        return upper_store_error&&f.client==5&&f.write&&f.beat==(scratch+64)/64;\n"
    "    }\n"
    "    void drive_phy() {\n"
    "        d.phy_cmd_ready=3; d.phy_cpl_valid=0; d.phy_cpl_error=0;"
)


UPPER_PATCH_3_OLD = (
    "                d.phy_cpl_valid|=1u<<lane; d.phy_cpl_token[lane]=p->token;\n"
    "                if(!p->write) code=encode(backing.at(p->beat));"
)
UPPER_PATCH_3_NEW = (
    "                d.phy_cpl_valid|=1u<<lane; d.phy_cpl_token[lane]=p->token;\n"
    "                if(fail_upper(*p))d.phy_cpl_error|=1u<<lane;\n"
    "                if(!p->write) code=encode(backing.at(p->beat));"
)


UPPER_PATCH_4_OLD = (
    "            need(f&&f->due<=cycles&&!bit(d.phy_cpl_error,lane)\n"
    "                 &&unpack<72>(d.phy_cpl_rcode[lane])==(f->write?Code{}:encode(backing.at(f->beat))),\n"
    "                 \"physical return did not pay one genuine matched lane/token and RAM image\");\n"
    "            if(f->write) backing.at(f->beat)=f->data;"
)
UPPER_PATCH_4_NEW = (
    "            need(f&&f->due<=cycles&&bit(d.phy_cpl_error,lane)==fail_upper(*f)\n"
    "                 &&unpack<72>(d.phy_cpl_rcode[lane])==(f->write?Code{}:encode(backing.at(f->beat))),\n"
    "                 \"physical return did not pay one genuine matched lane/token and RAM image\");\n"
    "            if(f->write) {\n"
    "                if(fail_upper(*f)) {\n"
    "                    need(!physical_store_errors&&f->tag==1&&guard_returns[5]==1\n"
    "                         &&backing[scratch/64]==scratch_data(0)&&backing.at(f->beat)==initial_memory(f->beat),\n"
    "                         \"matching upper WRITE error did not preserve the committed lower half and original upper backing\");\n"
    "                    ++physical_store_errors;\n"
    "                }else backing.at(f->beat)=f->data;\n"
    "            }"
)


UPPER_PATCH_5_OLD = (
    "            need(f&&f->physical_paid&&bool(d.native_rsp_write)==f->write&&!d.native_rsp_error\n"
    "                 &&!d.native_rsp_corrected&&unpack<64>(d.native_rsp_data)==read_result(*f),"
)
UPPER_PATCH_5_NEW = (
    "            need(f&&f->physical_paid&&bool(d.native_rsp_write)==f->write&&bool(d.native_rsp_error)==fail_upper(*f)\n"
    "                 &&!d.native_rsp_corrected&&unpack<64>(d.native_rsp_data)==read_result(*f),"
)


UPPER_PATCH_6_OLD = "            if(d.native_rsp_ready){f->native_paid=true;++native_retire;}"
UPPER_PATCH_6_NEW = (
    "            if(d.native_rsp_ready){\n"
    "                f->native_paid=true;++native_retire;\n"
    "                if(d.native_rsp_error)++native_store_errors;\n"
    "            }"
)


UPPER_PATCH_7_OLD = (
    "                     &&d.guard_rsp_op[c]==unsigned(p->write)&&!bit(d.guard_rsp_error,c)\n"
    "                     &&!bit(d.guard_rsp_corrected,c)&&unpack<64>(d.guard_rsp_data[c])==read_result(*p),"
)
UPPER_PATCH_7_NEW = (
    "                     &&d.guard_rsp_op[c]==unsigned(p->write)&&bit(d.guard_rsp_error,c)==fail_upper(*p)\n"
    "                     &&!bit(d.guard_rsp_corrected,c)&&unpack<64>(d.guard_rsp_data[c])==read_result(*p),"
)


UPPER_PATCH_8_OLD = "                    p.reset();++guard_returns[c];"
UPPER_PATCH_8_NEW = (
    "                    if(bit(d.guard_rsp_error,c))++guard_store_errors;\n"
    "                    p.reset();++guard_returns[c];"
)


UPPER_PATCH_9_OLD = (
    "        need(d.store_acknowledged_prefix==64*old_writes\n"
    "             &&bool(d.store_write_confirms_beat)==bit(d.guard_rsp_valid&d.guard_rsp_ready,5)\n"
    "             &&bool(d.store_verify_fire)==lower&&bool(d.store_lower_write_fire)==lower,"
)
UPPER_PATCH_9_NEW = (
    "        const unsigned actual_prefix=64*(old_writes==2&&upper_store_error?1:old_writes);\n"
    "        need(d.store_acknowledged_prefix==actual_prefix\n"
    "             &&bool(d.store_write_confirms_beat)==bit(d.guard_rsp_valid&d.guard_rsp_ready&~d.guard_rsp_error,5)\n"
    "             &&bool(d.store_verify_fire)==lower&&bool(d.store_lower_write_fire)==lower,"
)


UPPER_PATCH_10_OLD = (
    "                 &&!d.store_rsp_status&&d.store_rsp_committed_bytes==record_size\n"
    "                 &&old_writes==2&&quiet_media()&&!d.tile_bind_valid,"
)
UPPER_PATCH_10_NEW = (
    "                 &&d.store_rsp_status==(upper_store_error?3:0)&&d.store_rsp_committed_bytes==actual_prefix\n"
    "                 &&old_writes==2&&quiet_media()&&!d.tile_bind_valid,"
)


UPPER_ERROR_PROJECTION = r"""    void upper_error_projection(Job& j) {
        need(!d.tile_bind_valid&&!d.host_bind_fire&&!d.boot_start&&!d.boot_write
             &&!d.kmu_busy[0]&&!d.kmu_busy[1]&&!d.kmu_valid[0]&&!d.kmu_valid[1]
             &&!d.lease_active&&!d.lease_epoch&&!d.member_lease[0]&&!d.member_lease[1]
             &&!d.core_launch_fire[0]&&!d.core_launch_fire[1]&&!d.i_req_valid[0]&&!d.i_req_valid[1]
             &&!d.d_req_valid[0]&&!d.d_req_valid[1]&&!d.local_req_valid[0]&&!d.local_req_valid[1]
             &&!d.publish_fire&&!d.fetch_cmd_valid&&!d.fetch_rsp_valid&&!d.src_valid&&!d.src_rsp_valid
             &&!d.child_fire&&!d.terminal_valid&&!d.bank_valid&&!d.commit_valid&&!d.source_event_valid
             &&!d.role_event_valid&&!d.role_result_valid&&!d.member_accept&&!d.pair_rsp_fire
             &&!d.rsp_group_valid&&!d.group_retire_fire&&!d.scratch_release_fire
             &&!(d.guard_req_valid&7)&&!(d.guard_rsp_valid&7),
             "unpaid upper scratch beat permitted a stock bind, operation, result or release");
        need(bool(d.quarantined)==bool(d.raw_valid||j.raw)
             &&bool(d.rsp_store_valid)==bool(d.raw_valid),
             "ordinary media failure did not enter the expected typed preparation/quarantine path");
        if(!d.raw_valid)return;
        const Native zero{};
        need(j.store_rsp==1&&!j.raw&&j.store_rsp_cycle+2<=cycles&&d.rsp_epoch==j.epoch()
             &&d.rsp_status==2&&d.rsp_store_status==3&&d.rsp_store_verify_valid&&!d.rsp_store_verify_status
             &&d.rsp_store_source_valid&&!d.rsp_store_source_status&&d.rsp_store_source_bytes==frame_size
             &&!d.rsp_store_source_prefix_corrected&&d.rsp_store_gzip_valid&&!d.rsp_store_gzip_status
             &&!d.rsp_store_raw_error&&d.rsp_store_staged_bytes==record_size&&d.rsp_store_committed_bytes==64
             &&!d.rsp_success&&!d.rsp_member_projected&&raw_terminal()==zero,
             "held genuine STORE_FAIL/WRITE_FAIL lost the verified 128-byte record or clean 64-byte prefix");
        for(unsigned r=0;r<2;++r)
            need(!d.rsp_member_seq[r]&&!d.rsp_member_kind[r]&&!d.rsp_member_status[r]&&!d.rsp_member_bytes[r]
                 &&!d.txbar_offer[r]&&!d.owner_drain_eligible[r],
                 "a preparation-only failure fabricated an actual member outcome or owner drain");
        if(d.raw_ready){
            failed_staged_bytes=d.rsp_store_staged_bytes;failed_committed_bytes=d.rsp_store_committed_bytes;
            ++j.raw;j.host_cycle=cycles;
        }else ++j.host_hold;
    }
"""


UPPER_PATCH_12_OLD = (
    "        if(d.raw_valid) {\n"
    "            need(j&&j->member[0].member_done==1&&j->member[1].member_done==1"
)
UPPER_PATCH_12_NEW = (
    "        if(d.raw_valid&&!upper_store_error) {\n"
    "            need(j&&j->member[0].member_done==1&&j->member[1].member_done==1"
)


UPPER_PATCH_13_OLD = "                 &&!d.refresh_overdue&&!d.native_slot1_active&&!d.quarantined&&!d.group_quarantined,"
UPPER_PATCH_13_NEW = "                 &&!d.refresh_overdue&&!d.native_slot1_active&&(!d.quarantined||upper_store_error)&&!d.group_quarantined,"


UPPER_PATCH_14_OLD = "                banks(*j);transfer(*j);projection(*j);"
UPPER_PATCH_14_NEW = (
    "                banks(*j);transfer(*j);\n"
    "                if(upper_store_error)upper_error_projection(*j);else projection(*j);"
)


UPPER_ERROR_ORCHESTRATION = r"""    void finish_upper_error(Job& j) {
        auto* f=owed(5,(scratch+64)/64);
        need(f&&f->due==never&&f->tag==1&&physical_store_errors==0&&native_store_errors==0&&guard_store_errors==0,
             "cannot inject the ordinary selected error without the exact accepted owed upper writer");
        f->due=cycles;settle();
        until([&]{return d.raw_valid;},"real matched upper WRITE error produced no held typed preparation result");
        for(unsigned k=0;k<hold;++k) {
            need(d.raw_valid&&!d.raw_ready&&d.quarantined&&d.scratch_lease_active&&d.scratch_lease_epoch==j.epoch()
                 &&!d.cmd_ready&&!d.tile_bind_valid&&!d.lease_active&&!d.group_retire_fire&&!d.scratch_release_fire
                 &&quiet_media()&&guard_returns[5]==2&&physical_store_errors==1&&native_store_errors==1&&guard_store_errors==1
                 &&backing[scratch/64]==scratch_data(0)&&backing[(scratch+64)/64]==initial_memory((scratch+64)/64),
                 "held genuine preparation error changed scratch, minted credit, or offered stock work");
            tick();
        }
        d.raw_ready=1;settle();
        until([&]{return j.raw==1;},"held exact preparation error was not accepted");
        d.raw_ready=0;
        offer(true);d.cmd_valid=1;settle(); // Keep the next legal proposal stable while denied.
        for(unsigned k=0;k<hold;++k) {
            need(!d.raw_valid&&d.quarantined&&d.scratch_lease_active&&d.scratch_lease_epoch==j.epoch()
                 &&!d.cmd_ready&&!d.cmd_fire&&!d.tile_bind_valid&&!d.lease_active
                 &&!d.group_retire_fire&&!d.scratch_release_fire&&guard_returns[5]==2&&quiet_media(),
                 "accepted media failure repeated its result or allowed quarantine to release/refill scratch");
            ++failed_reuse_hold;tick();
        }
        need(j.cmd==1&&j.store_cmd==1&&j.verify==1&&j.store_rsp==1&&j.raw==1
             &&j.footer_hold==hold&&j.upper_hold==hold&&j.host_hold==hold&&failed_reuse_hold==hold
             &&j.narrow_issued==slices.size()&&j.narrow_paid==slices.size()&&j.compressed_n==frame_size
             &&j.decoded_n==record_size&&j.clean_feed==1
             &&guard_transfers[0]==0&&guard_transfers[1]==0&&guard_transfers[2]==0
             &&guard_transfers[3]>0&&guard_transfers[4]>0&&guard_transfers[3]+guard_transfers[4]==21
             &&guard_transfers[5]==2&&guard_returns==guard_transfers&&phy_reads==21&&phy_writes==2&&native_retire==23
             &&physical_store_errors==1&&native_store_errors==1&&guard_store_errors==1
             &&failed_staged_bytes==record_size&&failed_committed_bytes==64
             &&!j.host&&!j.boot_words&&!j.boot_starts&&!j.child&&!j.tensor_issued&&!j.n_banks&&!j.commits
             &&!j.group_retires&&!j.scratch_releases&&!i_req&&!i_ret&&!d_req&&!d_ret&&!paid_backing_stores,
             "modeled upper media case did not conserve the source, exact debts and preparation-only prefix");
        std::cout<<"PASS dxa_v2_gzip128_stock_pair_im2col_service_upper_store_error checks="<<checks<<" cycles="<<cycles
          <<" jobs="<<j.cmd<<" gzip_narrow="<<j.narrow_paid<<" gzip_input="<<j.compressed_n<<" gzip_verified="<<j.decoded_n
          <<" footer_hold="<<j.footer_hold<<" upper_hold="<<j.upper_hold<<" host_hold="<<j.host_hold
          <<" blocked_reuse="<<failed_reuse_hold<<" native="<<native_retire<<" phy_reads="<<phy_reads<<" phy_writes="<<phy_writes
          <<" phy_errors="<<physical_store_errors<<" native_errors="<<native_store_errors<<" guard_errors="<<guard_store_errors
          <<" store_receipts="<<j.store_rsp<<" outer_failure_receipts="<<j.raw
          <<" staged_bytes="<<failed_staged_bytes<<" committed_prefix="<<failed_committed_bytes
          <<" stock_pair_binds="<<j.host<<" stock_starts="<<j.boot_starts<<" stock_i_reads="<<i_req
          <<" metadata_writes="<<guard_returns[0]<<" metadata_reads="<<guard_returns[1]<<" tensor_reads="<<j.tensor_issued
          <<" bank_commits="<<j.commits<<" group_retires="<<j.group_retires<<" scratch_releases="<<j.scratch_releases<<"\n";
    }
"""


UPPER_PATCH_16_OLD = "        // Withdraw a trusted board READY witness, without claiming false drain."
UPPER_PATCH_16_NEW = (
    "        if(upper_store_error){finish_upper_error(j);return;}\n"
    "\n"
    "        // Withdraw a trusted board READY witness, without claiming false drain."
)


UPPER_PATCH_17_OLD = (
    "    void run() {\n"
    "        d.clk=0;d.reset=1;d.cmd_valid=0;offer();d.raw_ready=0;"
)
UPPER_PATCH_17_NEW = (
    "    void run(bool media_error) {\n"
    "        upper_store_error=media_error;\n"
    "        d.clk=0;d.reset=1;d.cmd_valid=0;offer();d.raw_ready=0;"
)


UPPER_PATCH_18_OLD = (
    "        run_job(job);\n"
    "        until([&]{return d.cmd_ready;},"
)
UPPER_PATCH_18_NEW = (
    "        run_job(job);\n"
    "        if(upper_store_error){d.final();return;}\n"
    "        until([&]{return d.cmd_ready;},"
)


UPPER_PATCH_19_OLD = (
    "    Verilated::commandArgs(argc,argv);\n"
    "    try {Bench b; b.run(); return 0;}"
)
UPPER_PATCH_19_NEW = (
    "    if(argc!=1&&(argc!=2||std::string(argv[1])!=\"--upper-store-error\")){\n"
    "        std::cerr<<\"usage: \"<<argv[0]<<\" [--upper-store-error]\\n\";\n"
    "        return 2;\n"
    "    }\n"
    "    Verilated::commandArgs(argc,argv);\n"
    "    try {Bench b; b.run(argc==2); return 0;}"
)


def add_upper_media_case(text: str) -> str:
    """Branch only around the exact matching upper media receipt."""
    text = replace_exact(text, UPPER_PATCH_1_OLD, UPPER_PATCH_1_NEW)
    text = replace_exact(text, UPPER_PATCH_2_OLD, UPPER_PATCH_2_NEW)
    text = replace_exact(text, UPPER_PATCH_3_OLD, UPPER_PATCH_3_NEW)
    text = replace_exact(text, UPPER_PATCH_4_OLD, UPPER_PATCH_4_NEW)
    text = replace_exact(text, UPPER_PATCH_5_OLD, UPPER_PATCH_5_NEW)
    text = replace_exact(text, UPPER_PATCH_6_OLD, UPPER_PATCH_6_NEW)
    text = replace_exact(text, UPPER_PATCH_7_OLD, UPPER_PATCH_7_NEW)
    text = replace_exact(text, UPPER_PATCH_8_OLD, UPPER_PATCH_8_NEW)
    text = replace_exact(text, UPPER_PATCH_9_OLD, UPPER_PATCH_9_NEW)
    text = replace_exact(text, UPPER_PATCH_10_OLD, UPPER_PATCH_10_NEW)
    text = replace_exact(text, "    unsigned pc_index(Quad address) {", UPPER_ERROR_PROJECTION + "    unsigned pc_index(Quad address) {")
    text = replace_exact(text, UPPER_PATCH_12_OLD, UPPER_PATCH_12_NEW)
    text = replace_exact(text, UPPER_PATCH_13_OLD, UPPER_PATCH_13_NEW)
    text = replace_exact(text, UPPER_PATCH_14_OLD, UPPER_PATCH_14_NEW)
    text = replace_exact(text, "    void run_job(Job& j) {", UPPER_ERROR_ORCHESTRATION + "    void run_job(Job& j) {")
    text = replace_exact(text, UPPER_PATCH_16_OLD, UPPER_PATCH_16_NEW)
    text = replace_exact(text, UPPER_PATCH_17_OLD, UPPER_PATCH_17_NEW)
    text = replace_exact(text, UPPER_PATCH_18_OLD, UPPER_PATCH_18_NEW)
    text = replace_exact(text, UPPER_PATCH_19_OLD, UPPER_PATCH_19_NEW)
    return text


def derive(source: str) -> bytes:
    text = source
    text = replace_exact(text, EXACT_PATCH_1_OLD, EXACT_PATCH_1_NEW)
    text = section(text, "constexpr Quad pc=0x20000;", "// Architectural RV64 instructions", GEOMETRY)
    text = replace_exact(text,
                         "    0x1604b603u,                  // 23: ld   a2, 0x160(s1) (actual stock LMEM)",
                         "    0x1704b603u,                  // 23: ld   a2, 0x170(s1) (selected stock LMEM)")
    text = section(text, "struct Slice {unsigned off, size;};", "template<std::size_t N> Quad le(", GZIP_SLICES)
    text = section(text, "// Independent canonical LE128 offset oracle.", "Code encode(const Beat& in)", PACKET_ORACLES)
    text = section(text, "struct Flight {", "    void need(bool ok,", LEDGERS)
    text = section(text, "    void offer(unsigned j)", "    Native source_terminal()", MEDIA_AND_TENSOR)
    text = section(text, "    Native expected_terminal(const Job& j)", "    unsigned pc_index(", ROLE_PROJECTION)
    text = replace_exact(text, EXACT_PATCH_9_OLD, EXACT_PATCH_9_NEW)
    text = replace_exact(text,
                         "                need(i<29,\"firmware hit the unexpected typed result/version branch\");",
                         "                need(i<29&&i!=fail_i,\"positive firmware hit the unexpected typed result/version branch\");")
    text = replace_exact(text, EXACT_PATCH_11_OLD, EXACT_PATCH_11_NEW)
    text = replace_exact(text, EXACT_PATCH_12_OLD, EXACT_PATCH_12_NEW)
    text = replace_exact(text,
                         "const unsigned expected_word=((stock_lmem_base+0x160)>>3)&0xffff;",
                         "const unsigned expected_word=((stock_lmem_base+probe(r))>>3)&0xffff;")
    text = replace_exact(text, "d.local_rsp_data[r][0]==motifs[j->group]", "d.local_rsp_data[r][0]==witness(r)")
    text = replace_exact(text, "!j->media_error()&&", "", 10)
    text = section(text, "        if(d.host_bind_fire) {", "        need(bool(d.member_lease[0])", COMMAND_OBSERVATION)
    text = replace_exact(text, "!d.submit_ready,", "!d.cmd_ready,")
    text = replace_exact(text,
                         "d.member_done_kind[r]==j->kind()&&d.member_done_status[r]==j->status()",
                         "!d.member_done_kind[r]&&!d.member_done_status[r]")
    text = replace_exact(text,
                         "d.member_done_bytes[r]==m->count(0)&&bool(d.member_quarantine[r])==j->media_error(),",
                         "d.member_done_bytes[r]==width&&!d.member_quarantine[r],")
    text = replace_exact(text,
                         "d.rsp_epoch==j->epoch()&&bool(d.rsp_success)!=j->media_error()&&d.rsp_member_projected==3,",
                         "d.rsp_epoch==j->epoch()&&d.rsp_success&&d.rsp_member_projected==3,")
    text = replace_exact(text, EXACT_PATCH_21_OLD, EXACT_PATCH_21_NEW)
    text = section(text, "        if(d.group_retire_fire) {", "    void dcr(unsigned r", NATIVE_RELEASE_AND_TICK)
    text = replace_exact(text,
                         "recovered_output[j.index][r]=*ordinary_posted[r]",
                         "recovered_output[r]=*ordinary_posted[r]")
    text = section(text, "    void run_job(Job& j)", "};\n}\nint main(", RUN)
    text = replace_exact(text,
                         "std::cerr<<\"dxa_v2_rv64_guarded_role_pair_tile: \"",
                         "std::cerr<<\"dxa_v2_gzip128_stock_pair_im2col_service: \"")
    base = text.encode("utf-8")
    if len(base) != BASE_CPP_BYTES or hashlib.sha256(base).hexdigest() != BASE_CPP_SHA256:
        raise ValueError("P86 positive board projection no longer matches its exact sealed baseline")
    result = add_upper_media_case(text).encode("utf-8")
    if len(result) != CPP_BYTES or hashlib.sha256(result).hexdigest() != CPP_SHA256:
        raise ValueError("P86 dual-mode board projection changed")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("p66_fixture", type=Path, help="directory of freshly generated exact P66 fixture inputs")
    parser.add_argument("out_dir", type=Path, nargs="?", help="new directory for the one generated C++ file")
    parser.add_argument("--check", action="store_true", help="verify deterministic projection without writing")
    args = parser.parse_args()
    if args.check == (args.out_dir is not None):
        parser.error("set exactly one of the fresh output directory or --check")
    inputs = {name: (args.p66_fixture / name).read_bytes() for name in P66_INPUTS}
    if any(hashlib.sha256(inputs[name]).hexdigest() != sha for name, sha in P66_INPUTS.items()):
        parser.error("expected the exact P66 generated board fixture bytes")
    result = derive(inputs[P66_CPP].decode("utf-8", errors="strict"))
    if not args.check:
        args.out_dir.mkdir(exist_ok=False)
        (args.out_dir / CPP_NAME).write_bytes(result)
    print(f"{CPP_SHA256} {CPP_BYTES} {CPP_NAME}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
