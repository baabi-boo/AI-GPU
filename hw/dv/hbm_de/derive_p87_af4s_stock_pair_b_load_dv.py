#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Produce the P87 positive C++ B-load driver from the exact P86 board artifact.

The P86 generator must first materialize its checked P66-derived dual-mode
C++ fixture. This projection retains the actual stock I/D/DCR and retirement
checks; it replaces gzip preparation with one legal AF4S v1 eight-client
guarded B + MX publication and ordinary rank-one stock load. The independently
reviewed P87 SV top is a separate input to the native gate.
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

P86_CPP = "tb_dxa_v2_gzip128_stock_pair_im2col_service.cpp"
P86_SHA256 = "b3f389441b00f6e7e12d26dcec7ae6f160fc9f3f08376621f0791d18c7a1c0d5"
CPP_NAME = "tb_dxa_v2_af4s_stock_pair_b_load.cpp"
CPP_SHA256 = "7d8a48f546b572c08fd19e7cbef6fc385edb0121f39964aa6718933197eebe4a"
CPP_BYTES = 79214


def replace_exact(text: str, old: str, new: str) -> str:
    if text.count(old) != 1:
        raise ValueError(f"unexpected exact P86 anchor: {old.splitlines()[0]!r}")
    return text.replace(old, new, 1)


def replace_section(text: str, first: str, after: str, new: str) -> str:
    if text.count(first) != 1 or text.count(after) != 1:
        raise ValueError(f"nonunique P86 board section: {first!r} -> {after!r}")
    lo, hi = text.index(first), text.index(after)
    if hi <= lo:
        raise ValueError("P86 board section is reversed")
    return text[:lo] + new + text[hi:]


EXACT_EDIT_1_OLD = (
    "// P86 derives only the checked stock board driver, with its I/D/DCR ownership\n"
    "// tests preserved. Source, scratch, metadata, and tensor all use the real\n"
    "// six-client guard/PHY pins; internal observations cannot drive results.\n"
    "#include \"Vtb_dxa_v2_gzip128_stock_pair_im2col_service_top.h\""
)
EXACT_EDIT_1_NEW = (
    "// P87 retains the real detached stock board driver from the exact P86 source.\n"
    "// Open AF4S B/scale/MX staging and stock image reads use eight real guard\n"
    "// clients. The scoreboard replaces no handshake or native outcome.\n"
    "#include \"Vtb_dxa_v2_af4s_stock_pair_b_load_top.h\""
)


GEOMETRY = r"""constexpr Quad pc=0x20000;
constexpr unsigned expect_i=12,arrive_i=14,wait_i=22,local_i=23,fail_i=26,exit_i=28;
constexpr Quad wait_pc=pc+4*wait_i,exit_pc=pc+4*exit_i;
constexpr unsigned slot=3,warp_bit=1;
constexpr Quad mailbox=0x9000,claim_addr=mailbox,seq_addr=mailbox+32;
constexpr Quad status_addr=mailbox+64,ack_addr=mailbox+96,version_addr=mailbox+128;
constexpr Quad ordinary_seed=0x9110,architectural_sink=0x9100,stock_lmem_base=0x1fffc0000ULL;
constexpr Word source_lo=0x240,source_hi=0x3c0,image_base=0x500,mx_base=0x580,image_end=0x5c0;
constexpr Word raw_base=0x640,desc=0x180,desc_end=0x200;
constexpr unsigned width=160,b_bytes=128,mx_bytes=32,raw_bytes=8,selected=5,lm_base=0x160;
constexpr unsigned n_columns=8,logical_k=32,words=20,rows=5,hold=8,timeout=3200;
constexpr unsigned never=std::numeric_limits<unsigned>::max(), clients=8;
enum Client : unsigned { FrameRead, BPut, RawPut, RawRead, MXPut, DescPut, DescRead, TensorRead };
constexpr Word epoch=0x0101005a;
constexpr Word seq_for(unsigned j,unsigned r){return 0x10000u*(j+1u)+0x81u+0x20u*r;}
constexpr bool bit(Quad x,unsigned n){return (x&(Quad(1)<<n))!=0;}
constexpr unsigned probe(unsigned role){return role?0x1e0:0x160;}
constexpr Quad witness(unsigned role){return role?0xff80755583817f7eULL:0x0080000000000003ULL;}
static_assert(image_base+b_bytes==mx_base&&mx_base+mx_bytes==0x5a0&&image_end==mx_base+64
              &&lm_base+8*words==0x200&&width==8*words&&width==32*rows);
"""


AF4S_FIXTURE = r"""constexpr Word source=0x271;
constexpr std::array<Byte,89> frame{{
    0x41,0x46,0x34,0x53,0x01,0x00,0x08,0x00,0x01,0x7e,0x01,0x20,
    0x00,0x80,0x83,0x0f,0x02,0x7f,0x00,0x81,0x83,0x3d,0xd8,0x83,
    0x3d,0xd8,0x83,0x3d,0xd8,0x83,0x3d,0xd8,0x83,0x3d,0xd8,0x83,
    0x01,0x83,0x04,0x82,0x40,0x20,0xa1,0x68,0x0c,0x02,0x55,0x01,
    0x75,0xff,0x5f,0x55,0x55,0x85,0xeb,0x52,0xb8,0x2e,0x85,0x2b,
    0xe8,0xb5,0x82,0x5e,0x00,0x80,0x10,0x32,0x54,0x76,0x98,0xba,
    0xdc,0xfe,0x10,0x32,0x54,0x76,0x98,0xba,0xdc,0xfe,0x01,0xff,
    0x00,0x00,0x00,0x80,0x08,
}};
constexpr std::array<Byte,128> b_plane{{
    0x03,0x00,0x00,0x00,0x00,0x00,0x80,0x00,0x00,0x00,0x00,0x00,
    0x00,0x00,0x00,0xf0,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,
    0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x83,0x3d,0xd8,0x83,
    0x3d,0xd8,0x83,0x3d,0xd8,0x83,0x3d,0xd8,0x83,0x3d,0xd8,0x83,
    0x00,0x01,0x00,0x00,0xa0,0x00,0x00,0x80,0x00,0x00,0x00,0x06,
    0x00,0x00,0xc0,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,
    0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x85,0xeb,0x52,0xb8,
    0x2e,0x85,0x0b,0x02,0x08,0x0e,0x05,0x0b,0x02,0x08,0x0e,0x05,
    0x10,0x32,0x54,0x76,0x98,0xba,0xdc,0xfe,0x10,0x32,0x54,0x76,
    0x98,0xba,0xdc,0xfe,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,
    0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x80,
}};
constexpr std::array<Byte,8> scales{{0x7e,0x7f,0x81,0x83,0x55,0x75,0x80,0xff}};
struct Slice {Word address;unsigned size;};
constexpr std::array<Slice,14> frame_slices{{
    {0x271,0},{0x272,1},{0x274,2},{0x278,3},{0x280,3},{0x288,3},{0x290,3},
    {0x298,3},{0x2a0,3},{0x2a8,3},{0x2b0,3},{0x2b8,3},{0x2c0,3},{0x2c8,1},
}};
static_assert(source+frame.size()==0x2ca&&frame_slices.front().address==source
              &&frame_slices.back().address+2==source+frame.size());
"""


PHYSICAL_ORACLES = r"""template<std::size_t N> void put_le(std::array<Byte,N>& out,unsigned offset,Quad value,unsigned size) {
    for(unsigned i=0;i<size;++i)out.at(offset+i)=Byte(value>>(8*i));
}
Beat descriptor(unsigned part) {
    std::array<Byte,128> bytes{};
    put_le(bytes,0,0x32415844u,4);
    bytes[4]=1;bytes[5]=1;bytes[6]=3;
    put_le(bytes,8,image_base,8);put_le(bytes,16,words,2);put_le(bytes,26,words,2);
    put_le(bytes,56,8,6);put_le(bytes,94,width,4);
    Beat out{};for(unsigned i=0;i<64;++i)out[i]=bytes.at(64*part+i);
    return out;
}
Beat initial_memory(unsigned beat) {
    Beat out{};
    for(unsigned i=0;i<64;++i){
        const auto a=64*beat+i;
        out[i]=(a>=source&&a<source+frame.size())?frame.at(a-source):Byte((113*a)^(a>>4)^0x47);
    }
    return out;
}
Beat merge(Beat old,const Beat& data,Quad strobe) {
    for(unsigned i=0;i<64;++i)if(bit(strobe,i))old[i]=data[i];
    return old;
}
Beat image_weight_beat(unsigned part) {
    Beat out{};
    for(unsigned i=0;i<64;++i)out[i]=b_plane.at(64*part+i);
    return out;
}
Beat mx_payload() {
    Beat out{};
    for(unsigned i=0;i<scales.size();++i)out[i]=scales[i];
    return out;
}
Beat final_mx_beat() {return merge(initial_memory(mx_base/64),mx_payload(),0xffffffffULL);}
Beat final_raw_beat() {return merge(initial_memory(raw_base/64),mx_payload(),0xff);}
Quad image_word(unsigned index) {
    if(index<b_bytes/8)return le(b_plane,8*index,8);
    return le(mx_payload(),8*(index-b_bytes/8),8); // trailing 24 bytes must be physically zero
}
Quad frame_word(Slice slice) {return le(frame,slice.address-source,1u<<slice.size);}
"""


OWNERSHIP_LEDGERS = r"""struct Flight {
    unsigned client,beat,tag,ordinal;
    bool write;
    Quad strobe;
    Beat client_data;
    // A single guard request owns both genuine native phases of an RMW.
    bool started=false,native_active=false,phase_write=false,cas=false,phy_paid=false,finished=false;
    unsigned native_tag=0,read_tag=0,token=0,due=never;
    bool merged_valid=false;
    Beat merged{},returned{};
    bool partial() const {return write&&strobe!=~Quad(0);}
    bool next_write() const {return write&&(!partial()||merged_valid);}
};
struct Member {
    unsigned group=0,role=0,index=0;
    unsigned admitted=0,claim_sd=0,claimed=0,posted=0,version=0,empty_polls=0,seq_read=0,status_read=0;
    unsigned firmware_out=0,ack_sd=0,ack_accepted=0,exit_returns=0,local_reads=0,local_returns=0;
    unsigned owner_drains=0,mailbox_releases=0,member_done=0;
    unsigned ordinary_loads=0,ordinary_returns=0,backing_writes=0;
    unsigned flush_i=0,flush_d=0,flush_i_return=0,flush_d_return=0,dcr_receipts=0,held_flush=0;
    unsigned expect=0,arrival=0,waiter=0,expect_write=0,arrival_write=0,wait_write=0;
    unsigned tx_offer=0,tx_write=0,wakes=0,stalled=0,peer_held=0;
    bool allow_exit=false;
    std::array<unsigned,32> pc_hits{};
    Word seq() const {return seq_for(group,role);}
    Quad typed() const {return width;}
    Quad output() const {return witness(role);}
};
struct Job {
    unsigned index=0;
    unsigned cmd=0,prep_cmd=0,prep_rsp=0,bind_hold=0;
    unsigned prep_rsp_cycle=never,retire_cycle=never,host_cycle=never;
    unsigned frame_bytes_paid=0,frame_issued=0,frame_paid=0,stage_done=0;
    unsigned scale_issued=0,scale_paid=0,mx_issued=0,mx_paid=0,mx_hold=0;
    std::array<unsigned,2> stage_issued{},stage_paid{};
    unsigned launches=0,fetches=0,fetch_paid=0,tensor_issued=0,tensor_paid=0,child=0,engine=0,aggregate=0;
    unsigned n_banks=0,commits=0,physical_events=0,relays=0,results=0,raw=0;
    unsigned host=0,host_hold=0,boot_words=0,boot_starts=0,group_retires=0,scratch_releases=0;
    std::array<Member,2> member{};
    std::array<unsigned,3> banks{};
    std::array<std::array<Word,rows>,3> footprints{};
    std::optional<Native> terminal;
    Word epoch() const {return ::epoch;}
};
class Bench {
    Vtb_dxa_v2_af4s_stock_pair_b_load_top d;
    Job job{};
    Job* active=nullptr;
    std::array<std::optional<Flight>,clients> flights{};
    std::array<Beat,raw_base/64+1> backing{};
    std::array<unsigned,clients> guard_transfers{},guard_returns{},rmw_reads{},rmw_writes{};
    Word frame_cursor=source;
    std::optional<Slice> frame_owed;
    unsigned cycles=0,checks=0,phy_reads=0,phy_writes=0,native_retire=0,next_ordinal=0;
    unsigned retained_board_post=0,refused_old_certificate=0,paid_backing_stores=0;
    unsigned i_req=0,i_ret=0,d_req=0,d_ret=0;
    std::array<bool,2> receptive{},hold_wait_fetch{},flush_live{},flush_read_sent{},allow_flush_d{};
    std::array<std::optional<Quad>,2> ordinary_posted;
    std::array<Quad,2> recovered_output{};
    struct IRead {Quad address,tag;unsigned due;bool flush;};
    struct DRead {Quad tag,native_tag,value;unsigned port,kind,due;};
    enum : unsigned {VERSION,EMPTY,SEQUENCE,STATUS,ORDINARY,DFLUSH};
    std::array<std::optional<IRead>,2> ip;
    std::array<std::optional<DRead>,2> dp;
    std::array<std::optional<Quad>,2> local_tag;
"""


GUARD_AND_STOCK_TRANSFER = r"""    void offer(bool next=false) {
        d.cmd_epoch=epoch+(next?0x10000u:0);
        d.cmd_source_addr=source;d.cmd_source_bytes=frame.size();
        for(unsigned r=0;r<2;++r){d.cmd_seq[r]=seq_for(unsigned(next),r);d.cmd_phase[r]=next;}
    }
    bool quiet_media() const {
        for(const auto& f:flights)if(f)return false;
        return true;
    }
    Flight* owed_mx_write() {
        auto& f=flights[MXPut];
        if(f&&f->beat==mx_base/64&&f->native_active&&f->phase_write&&f->cas&&!f->phy_paid&&f->merged_valid)
            return &*f;
        return nullptr;
    }
    void drive_phy() {
        d.phy_cmd_ready=3;d.phy_cpl_valid=0;d.phy_cpl_error=0;
        for(unsigned lane=0;lane<2;++lane){
            d.phy_cpl_token[lane]=0;Code code{};
            for(const auto& f:flights){
                if(!f||!f->cas||f->phy_paid||f->due>cycles||(f->beat&1)!=lane||bit(d.phy_cpl_valid,lane))continue;
                d.phy_cpl_valid|=1u<<lane;d.phy_cpl_token[lane]=f->token;
                if(!f->phase_write)code=encode(backing.at(f->beat));
            }
            pack(d.phy_cpl_rcode[lane],code);
        }
    }
    void media(Job& j) {
        need(d.guard_req_fire==(d.guard_req_valid&d.guard_req_ready)&&d.guard_rsp_fire==(d.guard_rsp_valid&d.guard_rsp_ready),
             "passive guard observation did not represent actual public client acceptances");
        for(unsigned lane=0;lane<2;++lane)if(bit(d.phy_cpl_valid&d.phy_cpl_ready,lane)){
            Flight* f=nullptr;
            for(auto& p:flights)if(p&&p->native_active&&p->cas&&!p->phy_paid&&(p->beat&1)==lane
                                       &&p->token==d.phy_cpl_token[lane]){
                need(!f,"two live accepted PHY debts share an echoed channel/token");f=&*p;
            }
            need(f&&f->due<=cycles&&!bit(d.phy_cpl_error,lane)
                 &&unpack<72>(d.phy_cpl_rcode[lane])==(f->phase_write?Code{}:encode(backing.at(f->beat))),
                 "actual channel/token response did not carry the paid addressed codeword or write ACK");
            if(f->phase_write){
                if(f->client==MXPut)
                    need(backing.at(f->beat)==initial_memory(f->beat)&&f->merged==final_mx_beat(),
                         "the true MX write terminal did not originate from the original high-half sentinel");
                backing.at(f->beat)=f->partial()?f->merged:f->client_data;
            }
            f->phy_paid=true;
        }
        if(d.native_rsp_valid){
            Flight* f=nullptr;
            for(auto& p:flights)if(p&&p->native_active&&p->native_tag==d.native_rsp_tag){
                need(!f,"duplicate native transaction identity");f=&*p;
            }
            need(f&&f->phy_paid&&bool(d.native_rsp_write)==f->phase_write&&!d.native_rsp_error&&!d.native_rsp_corrected
                 &&unpack<64>(d.native_rsp_data)==(f->phase_write?Beat{}:backing.at(f->beat)),
                 "guard/controller terminal did not reflect the exact actually owed native transaction");
            if(d.native_rsp_ready){
                if(f->partial()&&!f->phase_write){
                    need(!f->merged_valid,"guard repeated the old-data read of a masked operation");
                    f->merged=merge(backing.at(f->beat),f->client_data,f->strobe);f->merged_valid=true;
                    f->read_tag=f->native_tag;++rmw_reads[f->client];
                }else{
                    f->returned=f->write?Beat{}:backing.at(f->beat);f->finished=true;
                    if(f->partial())++rmw_writes[f->client];
                }
                f->native_active=f->cas=f->phy_paid=false;++native_retire;
            }
        }

        for(unsigned c=0;c<clients;++c){
            if(bit(d.guard_rsp_valid,c)){
                auto& p=flights[c];
                need(p&&p->finished&&!p->native_active&&d.guard_rsp_tag[c]==p->tag
                     &&d.guard_rsp_op[c]==unsigned(p->write)&&!bit(d.guard_rsp_error,c)
                     &&!bit(d.guard_rsp_corrected,c)&&unpack<64>(d.guard_rsp_data[c])==p->returned,
                     "original guard terminal was not backed by all owed physical and native phases");
                if(bit(d.guard_rsp_fire,c)){p.reset();++guard_returns[c];}
            }
            if(!bit(d.guard_req_valid,c))continue;
            const unsigned n=guard_transfers[c];
            const bool write=c==BPut||c==RawPut||c==MXPut||c==DescPut;
            unsigned beat=0,tag=0;
            Quad mask=0;Beat data{};
            need(!flights[c]&&j.cmd&&(c<DescPut?j.prep_cmd==1:j.launches==1),
                 "unowned guard offer or paired request before genuine stock admission");
            if(c==FrameRead){
                need(frame_owed&&j.frame_issued==n+1,"frame guard READ was not backed by the exact narrow offer");
                beat=frame_owed->address/64;tag=0xd0u;
            }else if(c==BPut){
                need(n<n_columns&&j.stage_issued[0]==n+1,"B weight put appeared without exact stage acceptance");
                const unsigned address=image_base+16*n,offset=address%64;
                beat=address/64;tag=1;mask=Quad(0xffff)<<offset;
                for(unsigned k=0;k<16;++k)data[offset+k]=b_plane[16*n+k];
            }else if(c==RawPut){
                need(n<raw_bytes&&j.stage_issued[1]==n+1,"raw scale put appeared without exact stage acceptance");
                beat=raw_base/64;tag=2;mask=Quad(1)<<n;data[n]=scales[n];
            }else if(c==RawRead){
                need(!n&&j.stage_done==1&&j.scale_issued==1&&guard_returns[RawPut]==raw_bytes,
                     "raw scale read came before real stage put drainage");
                beat=raw_base/64;tag=0xd1u;
            }else if(c==MXPut){
                need(!n&&j.scale_paid==1&&!j.mx_issued&&d.meta_put_issued==bit(d.guard_req_ready,c),
                     "MX metadata put lacked paid real raw scale data or exact own admission");
                beat=mx_base/64;tag=1;mask=0xffffffffULL;data=mx_payload();
            }else if(c==DescPut){
                need(n<2&&j.prep_rsp==1&&j.host==1,"stock descriptor store crossed unproven preparation");
                beat=desc/64+n;tag=n;mask=~Quad(0);data=descriptor(n);
            }else if(c==DescRead){
                need(n<2&&j.fetches==1&&guard_returns[DescPut]==2,"stock descriptor read outran the two real metadata ACKs");
                beat=desc/64+n;tag=n;
            }else{
                need(c==TensorRead&&n<words&&j.child==1&&j.tensor_issued==n+1,
                     "stock protected-image READ lacked the owned rank-one source request");
                beat=(image_base+8*n)/64;tag=0xd0u;
            }
            need(d.guard_beat[c]==beat&&d.guard_tag[c]==tag&&d.guard_op[c]==unsigned(write)
                 &&d.guard_strobe[c]==mask&&unpack<64>(d.guard_data[c])==data,
                 "actual guard offer changed open-format plane address, byte strobes, tag, op, or exact payload");
            if(bit(d.guard_req_fire,c)){
                flights[c]=Flight{c,beat,tag,++next_ordinal,write,mask,data};++guard_transfers[c];
            }
        }

        if(d.native_req_valid){
            Flight* f=nullptr;
            for(auto& p:flights)if(p&&!p->finished&&p->beat==d.native_req_beat&&(!f||p->ordinal<f->ordinal))f=&*p;
            need(f&&!f->native_active&&!f->cas&&bool(d.native_req_write)==f->next_write()
                 &&bit(d.native_req_tag,3)==f->next_write()
                 &&(!f->merged_valid||d.native_req_tag==(f->read_tag^8u))
                 &&unpack<64>(d.native_req_data)==(f->next_write()?(f->partial()?f->merged:f->client_data):Beat{}),
                 "native offer lost the paid old-data merge, full write byte image, same-beat order or exact phase tag");
            if(d.native_req_ready){
                for(const auto& p:flights)
                    need(!p||!p->native_active||p->native_tag!=d.native_req_tag,"simultaneous duplicate native tag");
                f->native_active=true;f->started=true;f->phase_write=f->next_write();f->native_tag=d.native_req_tag;
            }
        }
        for(unsigned lane=0;lane<2;++lane)if(bit(d.phy_cmd_valid&d.phy_cmd_ready,lane)){
            const unsigned op=d.phy_cmd_op[lane];
            if(op!=2&&op!=3)continue; // no terminal on scheduler ACT/PRE/REF
            const unsigned beat=((unsigned(d.phy_cmd_row[lane])*8+d.phy_cmd_bank[lane])*64+d.phy_cmd_col[lane])*2+lane;
            Flight* f=nullptr;
            for(auto& p:flights)if(p&&p->native_active&&!p->cas&&p->beat==beat&&p->phase_write==(op==3)){
                need(!f,"actual READ/WRITE command ambiguously matched modeled ownership");f=&*p;
            }
            need(f&&unpack<72>(d.phy_cmd_wcode[lane])==(f->phase_write?encode(f->partial()?f->merged:f->client_data):Code{}),
                 "real CAS used a different row, channel, direction or full protected SECDED image");
            for(const auto& p:flights)if(p&&p->cas&&!p->phy_paid&&(p->beat&1)==lane)
                need(p->token!=d.phy_cmd_token[lane],"aliased actual live full physical token");
            f->cas=true;f->token=d.phy_cmd_token[lane];f->due=f->client==MXPut&&f->phase_write?never:cycles+3;
            if(f->phase_write)++phy_writes;
            else {
                ++phy_reads;
                if(f->client==RawRead)need(backing[beat]==final_raw_beat(),"raw scale old RAM image changed after real stage ACKs");
                if(f->client==DescRead)need(backing[beat]==descriptor(beat-desc/64),"P32 actual read did not see canonical stored LE128");
                if(f->client==TensorRead)need(backing[beat]==(beat==mx_base/64?final_mx_beat():image_weight_beat(beat-image_base/64)),
                                             "stock guarded native image READ lost B/MX or modified terminal high half");
            }
        }
    }
    void prepare(Job& j) {
        if(d.prep_cmd_valid){
            need(j.cmd==1&&!j.prep_cmd&&d.prep_cmd_tag==j.epoch()&&d.prep_cmd_source==source
                 &&d.prep_cmd_bytes==frame.size()&&d.prep_cmd_n==n_columns&&d.prep_cmd_k==logical_k
                 &&d.prep_cmd_b_base==image_base&&d.prep_cmd_b_capacity==b_bytes
                 &&d.prep_cmd_raw_scale_base==raw_base&&d.prep_cmd_raw_scale_capacity==raw_bytes
                 &&d.prep_cmd_mx_b_base==mx_base&&d.prep_cmd_mx_b_capacity==mx_bytes
                 &&bool(d.prep_cmd_fire)==bool(d.prep_cmd_ready),
                 "captured AF4S publication offer lost verified format shape, bounded planar grants or old epoch");
            if(d.prep_cmd_fire)++j.prep_cmd;
        }else need(!d.prep_cmd_fire,"unpaired publisher admission");
        if(d.frame_req_valid){
            const auto k=j.frame_issued;
            need(j.prep_cmd==1&&!frame_owed&&k<frame_slices.size()&&d.frame_req_addr==frame_cursor
                 &&d.frame_req_addr==frame_slices[k].address&&d.frame_req_size==frame_slices[k].size,
                 "actual guarded AF4S transport did not read the exact greedy aligned frame span");
            if(d.frame_req_ready){frame_owed=frame_slices[k];++j.frame_issued;}
        }
        if(d.frame_rsp_valid){
            need(frame_owed&&j.frame_paid<j.frame_issued&&guard_returns[FrameRead]==j.frame_paid+1
                 &&!d.frame_rsp_corrected&&!d.frame_rsp_error&&d.frame_rsp_data==frame_word(*frame_owed),
                 "the original narrow AF4S bytes changed after the paid guarded frame return");
            if(d.frame_rsp_ready){
                const unsigned bytes=1u<<frame_owed->size;
                frame_cursor+=bytes;j.frame_bytes_paid+=bytes;frame_owed.reset();++j.frame_paid;
            }
        }
        for(unsigned p=0;p<2;++p){
            if(bit(d.stage_put_fire,p)){
                need(j.prep_cmd==1&&!j.stage_done&&j.stage_issued[p]<n_columns
                     &&j.stage_issued[p]==j.stage_paid[p],"open AF4S stager duplicated an actual outstanding put");
                ++j.stage_issued[p];
            }
            if(bit(d.stage_put_cpl_fire,p)){
                const unsigned pguard=p?RawPut:BPut;
                need(j.stage_issued[p]==j.stage_paid[p]+1&&guard_returns[pguard]==j.stage_paid[p]+1
                     &&rmw_writes[pguard]==guard_returns[pguard]&&!bit(d.stage_put_cpl_error,p),
                     "stage logical put paid before its actual masked native/PHY phases");
                ++j.stage_paid[p];
            }
        }
        if(d.stage_rsp_valid){
            need(j.prep_cmd==1&&!j.stage_done&&j.frame_paid==frame_slices.size()&&j.frame_bytes_paid==frame.size()
                 &&frame_cursor==source+frame.size()&&j.stage_issued==std::array<unsigned,2>{n_columns,n_columns}
                 &&j.stage_paid==j.stage_issued&&quiet_media()&&!d.stage_rsp_error
                 &&d.stage_rsp_blocks==n_columns&&d.stage_rsp_weight_bytes==b_bytes&&d.stage_rsp_scale_bytes==raw_bytes
                 &&backing[image_base/64]==image_weight_beat(0)&&backing[image_base/64+1]==image_weight_beat(1)
                 &&backing[raw_base/64]==final_raw_beat()&&backing[mx_base/64]==initial_memory(mx_base/64),
                 "live stager reported success before exact drained B/scales and independently observed physical memory");
            if(d.stage_rsp_ready)++j.stage_done;
        }
        if(d.scale_req_valid){
            need(j.stage_done==1&&!j.scale_issued&&d.scale_req_addr==raw_base&&d.scale_req_size==3
                 &&guard_returns[RawPut]==raw_bytes,"publisher re-read unretired or unrelated private scale scratch");
            if(d.scale_req_ready)++j.scale_issued;
        }
        if(d.scale_rsp_valid){
            need(j.scale_issued==1&&!j.scale_paid&&guard_returns[RawRead]==1
                 &&!d.scale_rsp_corrected&&!d.scale_rsp_error&&d.scale_rsp_data==le(scales,0,8),
                 "actual private scale return changed physical byte order or clean native evidence");
            if(d.scale_rsp_ready)++j.scale_paid;
        }
        if(d.meta_put_issued) {
            need(!j.mx_issued&&d.guard_req_fire==(1u<<MXPut),"publisher MX offer was not accepted by real client 4");
            ++j.mx_issued;
        }
        if(d.meta_put_ack) {
            need(j.mx_issued==1&&!j.mx_paid&&guard_returns[MXPut]==1&&bit(d.guard_rsp_fire,MXPut)
                 &&rmw_reads[MXPut]==1&&rmw_writes[MXPut]==1&&backing[mx_base/64]==final_mx_beat(),
                 "publisher MX ACK preceded actual held matched old-read/full merged write payment");
            ++j.mx_paid;
        }
        if(d.tile_bind_valid)
            need(j.prep_rsp==1&&cycles>=j.prep_rsp_cycle+2&&j.mx_paid==1&&quiet_media()
                 &&d.tile_bind_payload_base==image_base&&d.tile_bind_payload_end==image_end,
                 "stock bind first offer bypassed exact paid AF4S publisher receipt or subsequent diagnostic edge");
        if(!j.host)
            need(!d.boot_write&&!d.boot_start&&!d.publish_fire&&!d.fetch_cmd_valid
                 &&!d.core_launch_fire[0]&&!d.core_launch_fire[1]&&!(d.guard_req_valid&0xe0)&&!d.lease_active,
                 "native stock boot/descriptor activity escaped the real prepared image handoff");
        if(!j.prep_rsp)
            need(!d.tile_bind_valid&&!d.raw_valid&&!d.rsp_prep_valid,"partial prepared plane minted a host or native result");
        if(d.prep_rsp_valid){
            need(j.prep_cmd==1&&j.stage_done==1&&j.scale_paid==1&&j.mx_paid==1&&!j.prep_rsp&&quiet_media()
                 &&d.prep_rsp_epoch==j.epoch()&&!d.prep_rsp_error&&d.prep_rsp_publish&&d.prep_rsp_layout_version==1
                 &&!d.prep_rsp_read_corrected&&d.prep_rsp_b_base==image_base&&d.prep_rsp_b_bytes==b_bytes
                 &&d.prep_rsp_mx_b_base==mx_base&&d.prep_rsp_mx_b_bytes==mx_bytes&&!d.tile_bind_valid,
                 "genuine typed publisher terminal changed exact paid image/metadata scope or overlapped bind");
            if(d.prep_rsp_fire){need(d.prep_rsp_ready,"false prep receipt edge");++j.prep_rsp;j.prep_rsp_cycle=cycles;}
        }else need(!d.prep_rsp_fire,"fabricated AF4S publisher transfer");
    }
    bool complete_footprints(const Job& j) const {
        for(unsigned r=0;r<rows;++r)
            if(j.footprints[0][r]!=~Word(0)||j.footprints[1][r]||j.footprints[2][r]!=~Word(0))return false;
        return true;
    }
    void banks(Job& j) {
        need(!(d.bank_valid&2)&&!(d.bank_fire&2)&&(!d.bank_fire||d.bank_fire==1||d.bank_fire==4)
             &&d.bank_fire==(d.bank_valid&d.bank_ready),"actual stock DMA used an unselected or unpredictable bank transfer");
        if(d.commit_valid){
            need(j.commits<j.n_banks&&!d.commit_error&&d.commit_slot==2*(j.commits%2),
                 "actual row proof preceded its selected physical SRAM acceptance");
            if(d.commit_ready)++j.commits;
        }
        for(unsigned c=0;c<3;++c){
            if(bit(d.bank_valid,c)){
                const unsigned elem=j.n_banks/2,address=lm_base+8*elem,offset=address%32,row=elem/4;
                need(j.child==1&&elem<words&&c==2*(j.n_banks%2)&&d.bank_row[c]==address/32
                     &&d.bank_strobe[c]==(Word(255)<<offset)&&j.tensor_paid==elem+1
                     &&le(unpack<32>(d.bank_data[c]),offset,8)==image_word(elem),
                     "actual stock DMA address/strobe or B/MX source word departed the verified owned rank-one image");
                if(bit(d.bank_fire,c)){
                    need(d.bank_mask[c]==1u<<(offset/8)&&!(j.footprints[c][row]&d.bank_strobe[c]),
                         "duplicate physical SRAM bytes or wrong selected bank");
                    j.footprints[c][row]|=d.bank_strobe[c];++j.n_banks;++j.banks[c];
                }
            }
            if(!bit(d.bank_fire,c))need(!d.bank_mask[c],"unowned physical bank write");
        }
    }
    void transfer(Job& j) {
        if(d.fetch_cmd_valid){
            need(j.launches==1&&!j.fetches&&j.prep_rsp==1&&guard_returns[DescPut]==2
                 &&d.fetch_cmd_tag==j.epoch()&&d.fetch_cmd_addr==desc&&d.fetch_cmd_lo==desc&&d.fetch_cmd_hi==desc_end
                 &&d.fetch_payload_lo==image_base&&d.fetch_payload_hi==image_end,
                 "actual P32 metadata handoff included foreign scope or private scales");
            if(d.fetch_cmd_ready)++j.fetches;
        }
        if(d.child_fire){
            need(j.fetches==1&&j.launches==1&&!j.child&&guard_returns[DescRead]==2
                 &&d.child_tag==j.epoch()&&d.child_source==image_base&&d.child_mask==selected&&!d.child_input_bytes
                 &&d.child_expected==width&&d.child_rank==1&&d.child_extent0==words&&d.child_elem==3
                 &&!d.child_codec&&!d.child_decompress&&d.child_shape==words&&d.child_extents==words&&!d.child_origin
                 &&d.child_strides[0]==8&&!d.child_strides[1]&&!d.child_strides[2]&&!d.child_strides[3]&&!d.child_strides[4]
                 &&!d.child_swizzle&&!d.child_im2col&&!d.child_batch&&!d.child_step&&!d.child_dilation&&!d.child_pad
                 &&d.child_lmem_base==lm_base,
                 "actual P9 command did not use the canonical guarded 20×8 copy of the prepared B+MX image");
            ++j.child;
        }
        if(d.fetch_rsp_valid){
            need(j.child==1&&!j.fetch_paid&&d.fetch_rsp_tag==j.epoch()&&!d.fetch_rsp_status
                 &&d.fetch_rsp_meta_beats==2&&!d.fetch_rsp_corrected,
                 "actual P32 success did not follow both real clean metadata reads and child acceptance");
            if(d.fetch_rsp_ready)++j.fetch_paid;
        }
        if(d.src_valid){
            need(j.child==1&&j.tensor_issued==j.tensor_paid&&j.tensor_issued<words
                 &&j.commits==2*j.tensor_issued&&d.src_addr==image_base+8*j.tensor_issued&&d.src_size==3,
                 "true tensor source addressed a private raw-scale byte, the high sentinel, or a wrong logical word");
            if(d.src_ready)++j.tensor_issued;
        }
        if(d.src_rsp_valid){
            need(j.tensor_issued==j.tensor_paid+1&&guard_returns[TensorRead]==j.tensor_paid+1
                 &&!d.src_error&&!d.src_corrected&&d.src_value==image_word(j.tensor_paid),
                 "actual protected tensor narrow response lost byte ordering or used data outside the prepared 160 bytes");
            if(d.src_rsp_ready)++j.tensor_paid;
        }
        if(d.engine_terminal_fire){
            need(j.child==1&&j.tensor_paid==words&&!j.engine&&d.engine_tag==j.epoch()
                 &&d.engine_mask==selected&&!d.engine_status&&!d.engine_codec&&j.n_banks==2*words&&j.commits==2*words
                 &&complete_footprints(j)&&d.engine_bytes[0]==width&&!d.engine_bytes[1]&&d.engine_bytes[2]==width,
                 "real engine terminal was not backed by 160 physical bytes in each selected bank");
            ++j.engine;
        }
        need(!(d.source_event_valid&2)&&!(d.source_event_ready&2),"inactive role got an original event");
        for(unsigned c=0;c<3;c+=2)if(bit(d.source_event_valid,c)){
            need(j.engine==1&&!bit(j.physical_events,c)&&d.source_event_tag[c]==j.epoch()
                 &&!d.source_event_outcome[c]&&d.source_event_bytes[c]==width&&j.banks[c]*8==width,
                 "actual source CTA event exceeded independently witnessed physical words");
            if(bit(d.source_event_ready,c))j.physical_events|=1u<<c;
        }
        if(d.agg_native_valid){
            need(j.engine==1&&!j.aggregate&&j.physical_events==selected&&d.agg_tag==j.epoch()
                 &&d.agg_mask==selected&&d.agg_notified==selected&&!d.agg_outcome&&!d.agg_status&&!d.agg_codec
                 &&d.agg_bytes[0]==width&&!d.agg_bytes[1]&&d.agg_bytes[2]==width,
                 "real aggregate lost distinct selected owner bytes or original epoch");
            if(d.agg_native_fire)++j.aggregate;
        }
    }
"""


PREPARED_RECEIPT = r"""        if(d.raw_valid) {
            need(prior_terminal&&!j.raw&&raw_terminal()==*j.terminal&&raw_terminal()==expected_terminal(j)
                 &&d.rsp_group_valid&&d.rsp_success&&!d.rsp_status&&d.rsp_prep_valid
                 &&d.rsp_prep_epoch==j.epoch()&&!d.rsp_prep_error&&d.rsp_prep_publish
                 &&d.rsp_prep_layout_version==1&&!d.rsp_prep_read_corrected
                 &&d.rsp_prep_b_base==image_base&&d.rsp_prep_b_bytes==b_bytes
                 &&d.rsp_prep_mx_b_base==mx_base&&d.rsp_prep_mx_b_bytes==mx_bytes,
                 "public receipt replaced the actual original stock terminal or exact owned typed AF4S publish result");
"""


OMIT_OLD_ERROR_PROJECTION = ""


CLOCK_AND_OBSERVATION = r"""    void tick() {
        need(cycles<15000,"bounded P87 fixture exceeded cycle budget");
        settle();
        if(!d.reset){
            need(!d.protocol_fault&&!d.tile_faults&&!d.service_fault&&!d.guard_fault&&!d.phy_protocol_fault
                 &&!d.refresh_overdue&&!d.native_slot1_active&&!d.quarantined&&!d.group_quarantined,
                 "unexpected positive open AF4S or stock/PHY diagnostic");
            auto* j=active;
            for(unsigned r=0;r<2;++r){
                barrier(j?&j->member[r]:nullptr,r);
                instructions(j?&j->member[r]:nullptr,r);
            }
            if(j){
                if(j->launches&&!j->terminal)
                    need(d.source_lease_valid&&d.source_lease_tag==j->epoch()
                         &&bool(d.source_child_admitted)==bool(j->child),"actual stock guarded source lease changed before its terminal");
                if(d.publish_fire){
                    need(!j->launches&&j->host==1&&j->member[0].claimed==1&&j->member[1].claimed==1
                         &&j->member[0].expect_write==1&&j->member[1].expect_write==1,
                         "the real paired descriptor publish crossed before both actual CLAIM and stock EXPECT");
                    ++j->launches;
                }
                media(*j);prepare(*j);banks(*j);transfer(*j);projection(*j);
            }else need(!d.cmd_fire&&!d.host_bind_fire&&!d.scratch_lease_active&&!d.publish_fire&&!d.bank_fire
                       &&!d.guard_req_valid&&!d.guard_rsp_valid&&!d.terminal_valid&&!d.raw_valid&&!d.scratch_release_fire,
                       "inactive board candidate caused unowned staging, stock work or scratch release");
            for(unsigned r=0;r<2;++r)data(j?&j->member[r]:nullptr,r);
            observe_owners(j);
        }
        d.clk=1;d.eval();++cycles;settle();
    }
"""


PREPARED_JOB = r"""    void run_job(Job& j) {
        for(unsigned r=0;r<2;++r){
            j.member[r].role=r;d.sink_ready[r]=0;d.txbar_allow[r]=0;d.board_attest[r]=31;
            d.program_ack_allow[r]=0;d.owner_drain_allow[r]=0;
            d.drain_epoch[r]=j.epoch();d.drain_seq[r]=j.member[r].seq();
        }
        active=&j;d.raw_ready=0;offer();d.cmd_valid=1;
        until([&]{return j.cmd==1;},"legal AF4S host command never booked an independent private image lease");
        d.cmd_valid=0;d.cmd_source_addr=0x740;d.cmd_source_bytes=24;d.cmd_epoch^=0x80000000u;
        for(unsigned r=0;r<2;++r){d.cmd_seq[r]^=0x01000000u;d.cmd_phase[r]^=1;}
        settle();

        until([&]{return owed_mx_write()!=nullptr;},"actual merged MX_B physical WRITE never became owed");
        for(unsigned k=0;k<hold;++k){
            auto* f=owed_mx_write();
            need(f&&f->due==never&&f->tag==1&&f->strobe==0xffffffffULL&&f->merged==final_mx_beat()
                 &&j.stage_done==1&&j.scale_paid==1&&j.mx_issued==1&&!j.mx_paid&&!j.prep_rsp
                 &&rmw_reads[MXPut]==1&&!rmw_writes[MXPut]&&backing[mx_base/64]==initial_memory(mx_base/64)
                 &&d.scratch_lease_active&&!d.lease_active&&!d.prep_rsp_valid&&!d.tile_bind_valid
                 &&!d.host_bind_fire&&!d.boot_start&&!d.raw_valid&&!(d.guard_req_valid&0xe0),
                 "held actual MX_B write credited preparation, changed old high bytes, or started stock work");
            ++j.mx_hold;tick();
        }

        // Board may conservatively withhold its qualification of an idle lane.
        d.board_attest[1]=30;
        owed_mx_write()->due=cycles;settle();
        until([&]{return d.tile_bind_valid;},"no native bind offer following exact AF4S publisher credit and registered guard check");
        for(unsigned k=0;k<hold;++k){
            need(d.tile_bind_valid&&!d.tile_bind_ready&&!d.host_bind_fire&&j.prep_rsp==1
                 &&j.prep_rsp_cycle+2<=cycles&&!d.lease_active&&quiet_media()&&backing[mx_base/64]==final_mx_beat()
                 &&d.tile_bind_payload_base==image_base&&d.tile_bind_payload_end==image_end,
                 "prepared original B/MX offer changed while the actual downstream tile held READY low");
            ++j.bind_hold;tick();
        }
        d.board_attest[1]=31;settle();
        until([&]{return j.host==1;},"exact sealed AF4S image did not reach the actual two-member P66 bind");
        d.board_attest[0]=d.board_attest[1]=16;settle();

"""


VERIFY_AND_REPORT = r"""        need(j.cmd==1&&j.prep_cmd==1&&j.prep_rsp==1&&j.host==1&&j.boot_words==20&&j.boot_starts==1
             &&j.mx_hold==hold&&j.bind_hold==hold&&j.host_hold==hold&&j.stage_done==1
             &&j.launches==1&&j.fetches==1&&j.fetch_paid==1&&j.aggregate==1&&j.raw==1
             &&j.physical_events==5&&j.results==3&&j.relays==3&&j.n_banks==2*words&&j.commits==2*words
             &&complete_footprints(j)&&j.group_retires==1&&j.member[lead].peer_held==hold&&j.scratch_releases==1
             &&j.frame_paid==frame_slices.size()&&j.frame_bytes_paid==frame.size()
             &&j.scale_paid==1&&j.mx_paid==1&&j.tensor_paid==words&&quiet_media(),
             "prepared AF4S stock pair did not conserve its real transport, per-role byte/retirement and lease evidence");
        active=nullptr;settle();
    }
    void check_vector() {
        // Independent open AF4S-v1 check; no DUT decoder, proprietary format,
        // or host encoder supplies the expected B/MX words below.
        need(le(frame,0,4)==0x53344641u&&le(frame,4,2)==1&&le(frame,6,2)==n_columns,
             "read-only AF4S fixture header did not describe the exact eight blocks");
        std::array<unsigned,3> modes{};
        std::array<Byte,b_bytes> plain{};unsigned cursor=8;
        for(unsigned rec=0;rec<n_columns;++rec){
            const unsigned mode=frame.at(cursor++);
            need(mode<3&&frame.at(cursor++)==scales[rec],"AF4S literal record mode/scale changed");
            ++modes[mode];
            if(mode==0){
                for(unsigned k=0;k<16;++k)plain[16*rec+k]=frame.at(cursor++);
            }else if(mode==1){
                const Quad mask=le(frame,cursor,4);cursor+=4;
                unsigned k=0;
                for(unsigned b=0;b<32;++b)if(bit(mask,b)){
                    const unsigned nib=(frame.at(cursor+k/2)>>(4*(k%2)))&15u;
                    need(nib!=0,"open sparse mask declared a zero nibble");
                    plain[16*rec+b/2]|=Byte(nib<<(4*(b%2)));++k;
                }
                if(k%2)need((frame.at(cursor+k/2)&0xf0)==0,"open sparse record odd padding changed");
                cursor+=(k+1)/2;
            }
        }
        need(cursor==frame.size()&&modes==std::array<unsigned,3>{2,4,2}&&plain==b_plane
             &&image_word(0)==witness(0)&&image_word(16)==witness(1),
             "independent AF4S mixed record decoding, B data or raw-scale/MX witness changed");
    }
public:
    void run() {
        d.clk=0;d.reset=1;d.cmd_valid=0;offer();d.raw_ready=0;
        for(unsigned r=0;r<2;++r){
            d.dcr_valid[r]=0;d.dcr_write[r]=0;d.dcr_addr[r]=0;d.dcr_data[r]=0;
            d.txbar_allow[r]=0;d.program_ack_allow[r]=0;d.owner_drain_allow[r]=0;
            d.drain_epoch[r]=0;d.drain_seq[r]=0;d.sink_ready[r]=0;d.board_attest[r]=31;
        }
        check_vector();
        for(unsigned i=0;i<backing.size();++i)backing[i]=initial_memory(i);
        step(6);d.reset=0;tick();settle();
        until([&]{return d.cmd_ready;},"legal inactive AF4S candidate failed to get prospective native board READY");
        need(!d.cmd_fire&&!d.host_bind_fire&&!d.scratch_lease_active,"VALID-low AF4S candidate spent ownership");
        run_job(job);
        until([&]{return d.cmd_ready;},"after actual group retire and scratch-only clear, legal next prospective READY was missing");
        step(hold);
        const std::array<unsigned,clients> guard_count{{unsigned(frame_slices.size()),n_columns,raw_bytes,1,1,2,2,words}};
        const std::array<unsigned,clients> rmw_count{{0,n_columns,raw_bytes,0,1,0,0,0}};
        need(paid_backing_stores==2&&retained_board_post==2*hold&&refused_old_certificate==4
             &&guard_transfers==guard_count&&guard_returns==guard_count&&rmw_reads==rmw_count&&rmw_writes==rmw_count
             &&phy_reads==frame_slices.size()+40&&phy_writes==19&&native_retire==frame_slices.size()+59
             &&i_req==i_ret&&d_req==d_ret&&quiet_media()&&backing[mx_base/64]==final_mx_beat()&&backing[raw_base/64]==final_raw_beat(),
             "eight-client guards did not resolve all real phases or modified the private/raw and MX sentinel RAM");
        std::cout<<"PASS dxa_v2_af4s_stock_pair_b_load checks="<<checks<<" cycles="<<cycles
          <<" groups="<<job.cmd<<" frame_narrow="<<job.frame_paid<<" frame_bytes="<<job.frame_bytes_paid
          <<" weight_puts="<<guard_returns[BPut]<<" raw_scale_puts="<<guard_returns[RawPut]
          <<" scale_reads="<<guard_returns[RawRead]<<" mx_puts="<<guard_returns[MXPut]
          <<" good_prep="<<job.prep_rsp<<" mx_write_hold="<<job.mx_hold<<" bind_hold="<<job.bind_hold
          <<" metadata_writes="<<guard_returns[DescPut]<<" metadata_reads="<<guard_returns[DescRead]
          <<" tensor_words="<<job.tensor_paid<<" native="<<native_retire<<" phy_reads="<<phy_reads<<" phy_writes="<<phy_writes
          <<" rmw_reads="<<rmw_reads[BPut]+rmw_reads[RawPut]+rmw_reads[MXPut]
          <<" rmw_writes="<<rmw_writes[BPut]+rmw_writes[RawPut]+rmw_writes[MXPut]
          <<" slot0_bytes="<<job.banks[0]*8<<" slot1_bytes="<<job.banks[1]*8<<" slot2_bytes="<<job.banks[2]*8
          <<" bank_commits="<<job.commits<<" role0_stock_ld="<<recovered_output[0]<<" role1_stock_ld="<<recovered_output[1]
          <<" stock_wakes="<<job.member[0].wakes+job.member[1].wakes<<" stock_pair_binds="<<job.host
          <<" peer_wait_hold="<<job.member[0].peer_held<<" host_hold="<<job.host_hold
          <<" owner_drains="<<job.member[0].owner_drains+job.member[1].owner_drains
          <<" dcr_returns="<<job.member[0].dcr_receipts+job.member[1].dcr_receipts
          <<" group_retires="<<job.group_retires<<" scratch_releases="<<job.scratch_releases<<"\n";
        d.final();
    }
"""


EXACT_EDIT_20_OLD = (
    "    if(argc!=1&&(argc!=2||std::string(argv[1])!=\"--upper-store-error\")){\n"
    "        std::cerr<<\"usage: \"<<argv[0]<<\" [--upper-store-error]\\n\";\n"
    "        return 2;\n"
    "    }\n"
    "    Verilated::commandArgs(argc,argv);\n"
    "    try {Bench b; b.run(argc==2); return 0;}\n"
    "    catch(const std::exception& e){std::cerr<<\"dxa_v2_gzip128_stock_pair_im2col_service: \"<<e.what()<<\"\\n\";return 1;}"
)
EXACT_EDIT_20_NEW = (
    "    if(argc!=1){std::cerr<<\"usage: \"<<argv[0]<<\"\\n\";return 2;}\n"
    "    Verilated::commandArgs(argc,argv);\n"
    "    try {Bench b; b.run(); return 0;}\n"
    "    catch(const std::exception& e){std::cerr<<\"dxa_v2_af4s_stock_pair_b_load: \"<<e.what()<<\"\\n\";return 1;}"
)



def derive(source: bytes) -> bytes:
    if hashlib.sha256(source).hexdigest() != P86_SHA256:
        raise ValueError("expected exact generated P86 C++ input bytes")
    text = source.decode("utf-8", errors="strict")
    text = replace_exact(text, EXACT_EDIT_1_OLD, EXACT_EDIT_1_NEW)
    text = replace_section(text, "constexpr Quad pc=0x20000;", "// Architectural RV64 instructions", GEOMETRY)
    text = replace_exact(text,
                         "    0x03000393u,                  // 20: li   t2, 48 (expected successful byte count)",
                         "    0x0a000393u,                  // 20: li   t2, 160 (expected B + MX byte count)")
    text = replace_exact(text,
                         "    0x1704b603u,                  // 23: ld   a2, 0x170(s1) (selected stock LMEM)",
                         "    0x1604b603u,                  // 23: ld   a2, 0x160(s1) (B word in selected stock LMEM)")
    text = replace_section(text, "struct Slice { Word address; unsigned size; };", "template<std::size_t N> Quad le(", AF4S_FIXTURE)
    text = replace_section(text, "// Independent little-endian descriptor and gzip member oracles.", "Code encode(const Beat& in)", PHYSICAL_ORACLES)
    text = replace_section(text, "struct Flight {", "    void need(bool ok,", OWNERSHIP_LEDGERS)
    text = replace_section(text, "    void offer(bool next=false)", "    Native source_terminal()", GUARD_AND_STOCK_TRANSFER)
    text = replace_exact(text,
                         "                 \"actual original P41 receipt differs from independently observed physical store, fetch and bank closure\");",
                         "                 \"actual original P41 receipt differs from independently observed B/MX, fetch and bank closure\");")
    text = replace_section(text, "        if(d.raw_valid) {\n            need(prior_terminal", "            if(d.raw_ready){++j.raw;j.host_cycle=cycles;}else ++j.host_hold;", PREPARED_RECEIPT)
    text = replace_exact(text,
                         "&&!d.role_event_outcome[r]&&d.role_event_bytes[r]==4*j.banks[c],",
                         "&&!d.role_event_outcome[r]&&d.role_event_bytes[r]==8*j.banks[c],")
    text = replace_section(text, "    void upper_error_projection(Job& j) {", "    unsigned pc_index(Quad address) {", OMIT_OLD_ERROR_PROJECTION)
    text = replace_exact(text,
                         "        if(r&&i==local_i)return 0x1784b603u;",
                         "        if(r&&i==local_i)return 0x1e04b603u; // own first MX byte group")
    text = replace_exact(text, "j->store_rsp==1", "j->prep_rsp==1")
    text = replace_exact(text, "j->store_rsp_cycle+2", "j->prep_rsp_cycle+2")
    text = replace_exact(text, "        if(d.raw_valid&&!upper_store_error) {", "        if(d.raw_valid) {")
    text = replace_section(text, "    void tick() {", "    void dcr(unsigned r", CLOCK_AND_OBSERVATION)
    text = replace_section(text, "    void finish_upper_error(Job& j) {", "        const unsigned lead=0, peer=1;", PREPARED_JOB)
    text = replace_section(text, "        need(j.cmd==1&&j.store_cmd==1&&j.store_rsp==1&&j.verify==1&&j.host==1", "};\n}\nint main(", VERIFY_AND_REPORT)
    text = replace_exact(text, EXACT_EDIT_20_OLD, EXACT_EDIT_20_NEW)
    result = text.encode("utf-8")
    if len(result) != CPP_BYTES or hashlib.sha256(result).hexdigest() != CPP_SHA256:
        raise ValueError("P87 stock board test projection is not the sealed positive fixture")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("p86_fixture", type=Path, help="directory of freshly generated exact P86 C++")
    parser.add_argument("out_dir", type=Path, nargs="?", help="new destination for the one generated C++ driver")
    parser.add_argument("--check", action="store_true", help="verify the deterministic projection without writing")
    args = parser.parse_args()
    if args.check == (args.out_dir is not None):
        parser.error("set exactly one of a new output directory or --check")
    data = derive((args.p86_fixture / P86_CPP).read_bytes())
    if not args.check:
        args.out_dir.mkdir(exist_ok=False)
        (args.out_dir / CPP_NAME).write_bytes(data)
    print(f"{CPP_SHA256} {CPP_BYTES} {CPP_NAME}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
