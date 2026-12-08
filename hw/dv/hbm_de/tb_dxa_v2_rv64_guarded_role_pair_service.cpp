// SPDX-License-Identifier: Apache-2.0
// The real common P41 and both stock SRAMs are recorded independently
// of both private stock RV64 firmware instances and their P53 results.
// Each core can reach its real local barrier without waiting for its peer.
#include "Vtb_dxa_v2_rv64_guarded_role_pair_service_top.h"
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
using Row=std::array<Byte,32>;
using Beat=std::array<Byte,64>;
using Code=std::array<Byte,72>;
constexpr Quad pc=0x20000;
constexpr unsigned expect_i=12, arrive_i=14, wait_i=22, local_i=23, fail_i=26, ack_i=27, exit_i=28;
constexpr Quad wait_pc=pc+4*wait_i, local_pc=pc+4*local_i, exit_pc=pc+4*exit_i;
constexpr unsigned slot=3, warp_bit=1;
constexpr Quad mailbox=0x9000, claim_addr=mailbox, seq_addr=mailbox+32;
constexpr Quad status_addr=mailbox+64, ack_addr=mailbox+96, version_addr=mailbox+128;
constexpr Quad sink_addr=0x9100, stock_lmem_base=0x1fffc0000ULL;
constexpr unsigned hold=8, never=std::numeric_limits<unsigned>::max();
constexpr unsigned roles=3, selected=5, width=48, budget=12000, timeout=3200;
constexpr std::array<Word,3> epochs{{0x0101005a,0x0102005a,0x0103005a}};
constexpr Word seq_for(unsigned j,unsigned r) {return 0x10000u*(j+1u)+0x81u+0x20u*r;}
constexpr Quad architectural_sink=0x9100;
constexpr bool bit(unsigned x,unsigned n){return (x&(1u<<n))!=0;}
constexpr unsigned addr(unsigned j){return 0x534+j*0x80;}
constexpr unsigned row_base(unsigned){return 0x160/32;}
constexpr std::array<unsigned,3> rows{{row_base(0),row_base(0)+1,127}};
constexpr std::array<Quad,3> motifs{{0x80bd05e24ca67319ULL,0xf32ed560179942b6ULL,0x227a98fb59dc870bULL}};
constexpr std::array<Quad,2> tail{{0x51c67d2210e94fb3ULL,0xdd6237fc03a4895aULL}};
constexpr Quad decoded_word(unsigned j,unsigned i){return i<4?motifs[j]:tail[i-4];}
constexpr Byte decoded(unsigned j,unsigned i){return Byte(decoded_word(j,i/8)>>(8*(i%8)));}
// Architectural RV64 instructions delivered unchanged at the real I port.
// Branch and local barrier encodings are independent of the DUT decoder.
constexpr Word bne(unsigned rs1,unsigned rs2,int rel) {
    const Word imm=Word(rel)&0x1fff;
    return (((imm>>12)&1)<<31)|(((imm>>5)&0x3f)<<25)|(rs2<<20)|(rs1<<15)
        |0x1000|(((imm>>1)&0xf)<<8)|(((imm>>11)&1)<<7)|0x63;
}
constexpr Word bar(unsigned rd,unsigned rs1,unsigned rs2) {
    return (rs2<<20)|(rs1<<15)|0x6000|(rd<<7)|0x0b;
}
constexpr std::array<Word,32> image{{
    0x340022f3u,                  //  0: csrr t0, mscratch (full owning sequence)
    0x00009337u,                  //  1: lui  t1, 0x9 (private mailbox)
    0x08033383u,                  //  2: ld   t2, 0x80(t1) (ABI version)
    0x00100413u,                  //  3: li   s0, 1
    bne(7,8,4*(29-4)),           //  4: bne  t2, s0, trap
    0xcd002473u,                  //  5: csrr s0, vx_thread_id
    bne(8,0,4*(29-6)),           //  6: bnez s0, trap (one active lane)
    0xcdf024f3u,                  //  7: csrr s1, vx_local_mem_base
    0x00533023u,                  //  8: sd   t0, 0(t1) (CLAIM)
    0x30000693u,                  //  9: li   a3, 0x300 (local group 0, barrier ID 3)
    0x80000737u,                  // 10: lui  a4, 0x80000
    0x00170713u,                  // 11: addi a4, a4, 1
    bar(15,13,14),                // 12: EXPECT(1) (real rd nonzero, rs2[31] = 1)
    0x00100413u,                  // 13: li   s0, 1
    bar(16,13,8),                 // 14: ARRIVE(1), return actual old phase in a6
    0x02033383u,                  // 15: ld   t2, 0x20(t1) (result sequence)
    bne(7,5,-4),                 // 16: bne  t2, t0, poll
    0x04033503u,                  // 17: ld   a0, 0x40(t1) (typed status and bytes)
    0x02055593u,                  // 18: srli a1, a0, 32
    bne(11,0,4*(26-19)),         // 19: bnez a1, emit_error (NO WAIT/LMEM)
    0x03000393u,                  // 20: li   t2, 48 (expected successful byte count)
    bne(10,7,4*(29-21)),         // 21: bne  a0, t2, trap
    bar(0,13,16),                 // 22: WAIT, same barrier and genuine returned phase
    0x1604b603u,                  // 23: ld   a2, 0x160(s1) (actual stock LMEM)
    0x10c33023u,                  // 24: sd   a2, 0x100(t1) (witness actual DMA data)
    0x0080006fu,                  // 25: j    ack
    0x10a33023u,                  // 26: sd   a0, 0x100(t1) (emit_error, exact packed receipt)
    0x06533023u,                  // 27: sd   t0, 0x60(t1) (exact ACK)
    0x0000000bu,                  // 28: custom0 TMC zero (retire)
    0xfff00613u,                  // 29: li   a2, -1 (trap sentinel)
    0x10c33023u,                  // 30: sd   a2, 0x100(t1)
    0x0000000bu,                  // 31: custom0 TMC zero
}};
static_assert(image[expect_i]==0x00e6e78b&&image[arrive_i]==0x0086e80b
              &&image[wait_i]==0x0106e00b&&image[exit_i]==11u);
struct Slice {unsigned off, size;};
constexpr std::array<Slice,5> reads{{{0,2},{4,3},{12,3},{20,3},{28,1}}};
constexpr Byte frame(unsigned j,unsigned off) {
    if(!off) return 0x8f;
    if(off<=8) return decoded(j,off-1);
    if(off==9) return 8;
    if(off==10) return 0;
    if(off==11) return 5;
    if(off==12) return 0xf0;
    if(off==13) return 1;
    return decoded(j,off+18);
}
static_assert(frame(0,1)==0x19&&frame(1,1)==0xb6&&frame(0,29)==0xdd
              &&addr(0)+reads[2].off==0x540&&addr(1)+reads[2].off==0x5c0);
template<std::size_t N> Quad le(const std::array<Byte,N>& x,unsigned o,unsigned n) {
    Quad v=0;
    for(unsigned i=0;i<n;++i) v|=Quad(x.at(o+i))<<(8*i);
    return v;
}
template<std::size_t N,class Wide> std::array<Byte,N> unpack(const Wide& x) {
    std::array<Byte,N> b{};
    for(unsigned i=0;i<N;++i) b[i]=Byte(x[i/4]>>(8*(i%4)));
    return b;
}
template<std::size_t N,class Wide> void pack(Wide& x,const std::array<Byte,N>& b) {
    static_assert(N%4==0);
    for(unsigned i=0;i<N/4;++i) x[i]=Word(le(b,4*i,4));
}
// Independent canonical LE128 offset oracle. No copied DUT publisher output.
Beat descriptor(unsigned j,unsigned part) {
    std::array<Byte,128> d{};
    d[0]=0x44; d[1]=0x58; d[2]=0x41; d[3]=0x32; d[4]=1; d[5]=1; d[6]=3; d[7]=8;
    d[8]=Byte(addr(j)); d[9]=Byte(addr(j)>>8);
    d[26]=6; d[94]=48; d[98]=30;
    Beat b{};
    for(unsigned i=0;i<64;++i) b[i]=d[64*part+i];
    return b;
}
Beat memory(unsigned beat) {
    Beat p{};
    const unsigned j=beat>=20?(beat-20)/2:0;
    for(unsigned k=0;k<64;++k) {
        const unsigned a=64*beat+k;
        p[k]=(a>=addr(j)&&a<addr(j)+30)?frame(j,a-addr(j)):Byte((113*a)^(a>>4)^0x47);
    }
    return p;
}
Code encode(const Beat& in) {
    Code code{};
    for(unsigned lane=0;lane<8;++lane) {
        std::array<unsigned,73> bits{};
        unsigned q=0;
        for(unsigned p=1;p<=71;++p) if(p&(p-1)) {
            bits[p]=(in[8*lane+q/8]>>(q%8))&1;
            ++q;
        }
        for(unsigned k=1;k<=64;k*=2)
            for(unsigned p=1;p<=71;++p) if(p!=k&&(p&k)) bits[k]^=bits[p];
        for(unsigned p=1;p<=71;++p) bits[72]^=bits[p];
        for(unsigned i=0;i<72;++i) code[9*lane+i/8]|=Byte(bits[i+1]<<(i%8));
    }
    return code;
}
Row sentinel(unsigned c,unsigned row) {
    Row b{};
    for(unsigned i=0;i<32;++i) b[i]=Byte((0xa9+41*c+31*row+11*i)^(3*i+c));
    return b;
}
struct Native {
    Word tag;
    std::array<unsigned,13> fields;
    std::array<unsigned,3> bytes;
    bool operator==(const Native& n) const {return n.tag==tag&&n.fields==fields&&n.bytes==bytes;}
};
struct Flight {
    unsigned port, beat, tag;
    bool write, error;
    bool native=false, cas=false, physical_paid=false, native_paid=false;
    unsigned native_tag=0, token=0, due=never;
    Code code{};
};
struct Member {
    unsigned group=0, role=0, index=0;
    unsigned admitted=0, claim_sd=0, claimed=0, posted=0, version=0, empty_polls=0, seq_read=0, status_read=0;
    unsigned firmware_out=0, ack_sd=0, ack_accepted=0, exit_returns=0, local_reads=0, local_returns=0;
    unsigned owner_drains=0, mailbox_releases=0, member_done=0;
    unsigned expect=0, arrival=0, waiter=0, expect_write=0, arrival_write=0, wait_write=0;
    unsigned tx_offer=0, tx_write=0, wakes=0, stalled=0, prewait_held=0, peer_held=0;
    bool allow_exit=false;
    std::array<unsigned,32> pc_hits{};

    bool media_error() const {return group==2;}
    Word seq() const {return seq_for(group,role);}
    unsigned count(unsigned) const {return media_error()?(role==0?32:24):48;}
    Quad typed() const {return (Quad(media_error()?3:0)<<32)|count(0);}
    Quad output() const {return media_error()?typed():motifs[group];}
};
struct Job {
    unsigned index;
    unsigned launches=0, guard=0, guard_done=0, bytes_fed=0, requests=0, returned=0, read_bytes=0;
    unsigned decode_launch=0, decoded_bytes=0, codec_done=0, child=0, engine=0, aggregate=0;
    unsigned n_banks=0, commits=0, physical_events=0, relays=0, results=0, raw=0;
    unsigned source_hold=0, role_hold=0, result_hold=0, raw_hold=0, lost_bank_hold=0;
    unsigned error_retained_at_bank=0, independent=0;
    unsigned host=0;
    unsigned group_retires=0;
    std::array<Member,2> member{};
    bool open_bank=false;
    std::array<unsigned,3> banks{};
    std::optional<Native> terminal;
    bool child_job() const {return true;}
    bool armed() const {return true;}
    bool media_error() const {return index==2;}
    unsigned n_reads() const {return media_error()?3:5;}
    unsigned n_guard() const {return child_job()?4+n_reads():0;}
    unsigned count(unsigned c) const {return c==1?0:media_error()?(c==0?32:24):48;}
    unsigned bank_total() const {return (count(0)+count(2))/8;}
    unsigned outcome() const {return media_error()?2:0;}
    unsigned engine_status() const {return media_error()?3:0;}
    unsigned pub_status() const {return 0;}
    unsigned kind() const {return media_error()?3:0;}
    unsigned status() const {return engine_status();}
    Word epoch() const {return epochs.at(index);}
};
class Bench {
    Vtb_dxa_v2_rv64_guarded_role_pair_service_top d;
    std::array<Job,3> jobs{{{0},{1},{2}}};
    Job* active=nullptr;
    std::optional<Flight> flight;
    std::array<Code,26> backing{};
    std::array<unsigned,3> guard_transfers{},guard_returns{},endpoint_audits{};
    unsigned cycles=0,checks=0,phy_reads=0,phy_writes=0,phy_errors=0,native_retire=0;
    unsigned seeds=0,readbacks=0,separate_relay_progress=0,core_seed=0,core_readback=0,blocked_fresh=0;
    unsigned i_req=0,i_ret=0,d_req=0,d_ret=0;
    std::array<bool,2> receptive{};
    unsigned audited_jobs=0;
    struct IRead {Quad address, tag; unsigned due;};
    struct DRead {Quad tag, native_tag, value; unsigned port, kind;};
    enum : unsigned {VERSION, EMPTY, SEQUENCE, STATUS};
    std::array<std::optional<IRead>,2> ip;
    std::array<std::optional<DRead>,2> dp;
    std::array<std::optional<Quad>,2> local_tag;
    void need(bool ok,const char* message) {
        ++checks;
        if(!ok) throw std::runtime_error("cycle="+std::to_string(cycles)+" group="+
            (active?std::to_string(active->index):"none")+" "+message);
    }
    void settle() {
        d.clk=0; drive_phy(); drive_i(0); drive_i(1); d.eval();
    }
    template<class F> void until(F done,const char* message) {
        for(unsigned n=0;n<timeout&&!done();++n) tick();
        need(done(),message);
    }
    void step(unsigned n){while(n--) tick();}
    void offer(unsigned j) {
        d.submit_valid=1; d.submit_case=j; d.submit_epoch=epochs.at(j);
        for(unsigned r=0;r<2;++r){d.submit_seq[r]=seq_for(j,r); d.submit_phase[r]=j&1;}
    }
    void drive_phy() {
        d.phy_cmd_ready=3; d.phy_cpl_valid=0; d.phy_cpl_error=0;
        for(unsigned lane=0;lane<2;++lane) {
            d.phy_cpl_token[lane]=0;
            Code v{};
            if(flight&&flight->cas&&!flight->physical_paid&&flight->due<=cycles&&((flight->beat&1)==lane)) {
                d.phy_cpl_valid|=1u<<lane; d.phy_cpl_error|=unsigned(flight->error)<<lane;
                d.phy_cpl_token[lane]=flight->token;
                if(!flight->write) v=backing.at(flight->beat);
            }
            pack(d.phy_cpl_rcode[lane],v);
        }
    }
    Beat returned(const Job& j,const Flight& f) {
        if(f.write||f.error) return {};
        return f.port==1?descriptor(j.index,f.beat-6):memory(f.beat);
    }
    void media(Job& j) {
        for(unsigned lane=0;lane<2;++lane) if((d.phy_cpl_valid&d.phy_cpl_ready)&(1u<<lane)) {
            need(flight&&flight->cas&&!flight->physical_paid&&flight->token==d.phy_cpl_token[lane]
                 &&(flight->beat&1)==lane&&flight->error==bit(d.phy_cpl_error,lane),
                 "physical reply lacks an actual current RAM token");
            auto& f=*flight;
            if(f.write) backing[f.beat]=f.code;
            if(f.error) {
                need(j.media_error()&&j.decoded_bytes==32&&j.commits==6&&j.banks[0]==3&&j.banks[2]==3
                     &&(d.bank_valid&1)&&!(d.bank_ready&1)&&!d.bank_fire&&!j.open_bank,
                     "injected PHY error did not occur while exact true fourth physical slot0 write was held");
                ++phy_errors;
            }
            f.physical_paid=true;
        }
        if(d.native_rsp_valid) {
            need(flight&&flight->physical_paid&&!flight->native_paid
                 &&d.native_rsp_tag==flight->native_tag&&bool(d.native_rsp_write)==flight->write
                 &&bool(d.native_rsp_error)==flight->error&&!d.native_rsp_corrected
                 &&unpack<64>(d.native_rsp_data)==returned(j,*flight),
                 "native guard return does not match accepted wire token/address");
            if(d.native_rsp_ready){flight->native_paid=true; ++native_retire;}
        }
        for(unsigned p=0;p<3;++p) if(bit(d.guard_rsp_valid,p)) {
            need(flight&&flight->native_paid&&flight->port==p
                 &&d.guard_rsp_tag[p]==flight->tag&&d.guard_rsp_op[p]==unsigned(flight->write)
                 &&bit(d.guard_rsp_error,p)==flight->error&&!bit(d.guard_rsp_corrected,p)
                 &&unpack<64>(d.guard_rsp_data[p])==returned(j,*flight),
                 "client guard terminal departed from real acknowledged PHY/native debt");
            if(bit(d.guard_rsp_ready,p)){flight.reset(); ++j.guard_done; ++guard_returns[p];}
        }
        for(unsigned p=0;p<3;++p) if(bit(d.guard_req_valid,p)) {
            const unsigned i=j.guard;
            need(j.launches==1&&!flight&&i<j.n_guard(),"unexpected/parallel guarded offer");
            const unsigned port=i<2?0:i<4?1:2;
            const unsigned beat=i<4?6+i%2:(addr(j.index)+reads.at(i-4).off)/64;
            const unsigned tag=i<4?2*j.index+i%2:0xd0u;
            const bool wr=i<2, error=j.media_error()&&i==6;
            need(p==port&&d.guard_beat[p]==beat&&d.guard_tag[p]==tag&&d.guard_op[p]==unsigned(wr)
                 &&d.guard_strobe[p]==(wr?~Quad(0):0)&&unpack<64>(d.guard_data[p])==(wr?descriptor(j.index,i):Beat{})
                 &&(p!=2||j.child==1),
                 "actual original guard request not canonical authorized metadata or raw input read");
            if(bit(d.guard_req_ready,p)){flight=Flight{p,beat,tag,wr,error}; ++j.guard; ++guard_transfers[p];}
        }
        if(d.native_req_valid) {
            need(flight&&!flight->native&&d.native_req_beat==flight->beat
                 &&bool(d.native_req_write)==flight->write
                 &&unpack<64>(d.native_req_data)==(flight->write?descriptor(j.index,flight->beat-6):Beat{}),
                 "underlying native request did not preserve real client's physical beat");
            if(d.native_req_ready){flight->native=true; flight->native_tag=d.native_req_tag;}
        }
        for(unsigned lane=0;lane<2;++lane) if(bit(d.phy_cmd_valid&d.phy_cmd_ready,lane)) {
            const unsigned op=d.phy_cmd_op[lane];
            if(op!=2&&op!=3) continue;
            const unsigned beat=((unsigned(d.phy_cmd_row[lane])*8+d.phy_cmd_bank[lane])*64+d.phy_cmd_col[lane])*2+lane;
            need(flight&&flight->native&&!flight->cas&&flight->beat==beat&&flight->write==(op==3),
                 "physical row/channel/direction not for actual guarded demand");
            auto& f=*flight;
            f.cas=true; f.token=d.phy_cmd_token[lane]; f.due=f.error?never:cycles+3;
            f.code=unpack<72>(d.phy_cmd_wcode[lane]);
            if(f.write) {
                need(f.code==encode(descriptor(j.index,beat-6)),"encoded physical write is not canonical LE128");
                ++phy_writes;
            } else {
                need(f.port!=1||backing[beat]==encode(descriptor(j.index,beat-6)),
                    "actual metadata read was not sourced by this accepted physical write");
                ++phy_reads;
            }
        }
    }
    void banks(Job& j) {
        need(!(d.bank_valid&2)&& !(d.bank_fire&2)
             &&(!d.bank_fire||d.bank_fire==1||d.bank_fire==4),
             "nonselected or multiple actual stock DMA writes");
        need(d.bank_fire==(d.bank_valid&d.bank_ready),"gated physical handshake was not the real SRAM edge");
        if(d.commit_valid) {
            need(j.commits<j.n_banks&&!d.commit_error&&d.commit_slot==2*(j.commits%2),
                 "actual engine commit did not follow corresponding bank acceptance");
            if(d.commit_ready) ++j.commits;
        }
        for(unsigned c=0;c<3;++c) {
            if(bit(d.bank_valid,c)) {
                const unsigned elem=j.n_banks/2, off=8*elem%32;
                need(j.armed()&&j.child==1&&j.n_banks<j.bank_total()&&c==2*(j.n_banks%2)
                     &&d.bank_row[c]==row_base(j.index)+(8*elem)/32&&d.bank_strobe[c]==(Word(255)<<off)
                     &&le(unpack<32>(d.bank_data[c]),off,8)==decoded_word(j.index,elem)
                     &&j.decoded_bytes>=8*(elem+1),"real DMA offer exceeded correct addressed decoded prefix");
                if(bit(d.bank_fire,c)) {
                    need(d.bank_mask[c]==1u<<(off/8),"selected physical bank did not spend exact byte enable");
                    ++j.n_banks; ++j.banks[c];
                }
            }
            if(!bit(d.bank_fire,c)) need(!d.bank_mask[c],"unowned physical bank write");
        }
        if(j.media_error()&&!j.open_bank&&j.n_banks==6&&(d.bank_valid&1)) {
            need(!(d.bank_ready&1)&&!d.bank_fire&&!d.commit_valid&&!d.source_event_valid&&!d.terminal_valid,
                 "blocked stock fourth write leaked a commit or public completion");
            ++j.lost_bank_hold;
            if(d.feed_error) ++j.error_retained_at_bank;
        }
    }
    void transfer(Job& j) {
        if(d.child_fire) {
            need(j.child_job()&&j.launches==1&&!j.child&&j.guard_done==4&&d.child_tag==j.epoch()
                 &&d.child_source==addr(j.index)&&d.child_mask==selected&&d.child_input_bytes==30&&d.child_expected==width
                 &&d.child_rank==1&&d.child_extent0==6
                 &&d.child_elem==3&&!d.child_codec&&d.child_decompress,"genuine P9 child did not fetch exact accepted metadata");
            ++j.child;
        }
        if(d.decoder_req_valid) {
            need(j.armed()&&j.child==1&&!j.decode_launch&&!d.decoder_codec
                 &&d.decoder_input_count==30&&d.decoder_output_count==48,"wrong real raw LZ4 decoder admission");
            if(d.decoder_req_ready) ++j.decode_launch;
        }
        if(d.src_valid) {
            need(j.armed()&&j.decode_launch==1&&j.requests==j.returned&&j.requests<j.n_reads()
                 &&d.src_addr==addr(j.index)+reads[j.requests].off&&d.src_size==reads[j.requests].size,
                 "actual compressed read skipped the exact bounded aligned input slice");
            if(d.src_ready) ++j.requests;
        }
        if(d.src_rsp_valid) {
            need(j.armed()&&j.requests==j.returned+1&&j.returned<j.n_reads()&&j.guard_done>=j.returned+5,
                 "unsolicited real compressed source result");
            const auto slice=reads[j.returned]; const bool error=j.media_error()&&j.returned==2;
            Quad expected=0;
            if(!error) for(unsigned i=0;i<(1u<<slice.size);++i) expected|=Quad(frame(j.index,slice.off+i))<<(8*i);
            need(bool(d.src_error)==error&&!d.src_corrected&&d.src_value==expected,
                 "narrow response data/errors did not originate in matching physical read");
            if(d.src_rsp_ready){++j.returned;if(!error) j.read_bytes+=1u<<slice.size;}
        }
        if(d.decoder_in_valid) {
            need(j.armed()&&j.bytes_fed<j.read_bytes&&d.decoder_input==frame(j.index,j.bytes_fed),
                 "decoder consumed a byte outside actual clean protected input");
            if(d.decoder_in_ready) ++j.bytes_fed;
        }
        if(d.decoder_out_valid) {
            const unsigned n=j.media_error()?32:48;
            need(j.armed()&&j.decoded_bytes<n&&d.decoder_output==decoded(j.index,j.decoded_bytes)
                 &&bool(d.decoder_last)==(!j.media_error()&&j.decoded_bytes==n-1),
                 "actual raw LZ4 decode disagrees with independent literal/overlap-copy reference");
            if(d.decoder_out_ready) ++j.decoded_bytes;
        }
        if(d.decoder_done_valid) {
            need(!j.media_error()&&!j.codec_done&&j.bytes_fed==30&&j.decoded_bytes==48&&!d.decoder_error,
                 "raw decoder clean terminal was too early or replaced a real media error");
            if(d.decoder_done_ready) ++j.codec_done;
        }
        if(d.engine_terminal_fire) {
            need(j.child_job()&&j.child==1&&!j.engine&&d.engine_tag==j.epoch()&&d.engine_mask==selected
                 &&d.engine_status==j.engine_status()&&!d.engine_codec&&j.n_banks==j.bank_total()&&j.commits==j.n_banks
                 &&j.codec_done==unsigned(!j.media_error())&&d.engine_bytes[0]==j.count(0)&&!d.engine_bytes[1]
                 &&d.engine_bytes[2]==j.count(2),"actual engine status and per-recipient physical counts did not reconcile");
            ++j.engine;
        }
        need(!(d.source_event_valid&2)&&!(d.source_event_ready&2),"role projector accepted traffic outside mask101");
        for(unsigned c=0;c<3;c+=2) if(bit(d.source_event_valid,c)) {
            need(j.armed()&&j.engine==1&&!bit(j.physical_events,c)
                 &&d.source_event_tag[c]==j.epoch()&&d.source_event_outcome[c]==j.outcome()
                 &&d.source_event_bytes[c]==j.count(c)&&j.banks[c]*8==j.count(c),
                 "genuine source per-CTA event did not match actual paid stock prefix and epoch");
            if(bit(d.source_event_ready,c)) j.physical_events|=1u<<c;
            else ++j.source_hold;
        }
        if(d.agg_native_valid) {
            need(j.child_job()&&j.engine==1&&!j.aggregate&&j.physical_events==(j.armed()?5:0)
                &&d.agg_tag==j.epoch()&&d.agg_mask==5&&d.agg_notified==j.physical_events
                &&d.agg_outcome==j.outcome()&&d.agg_status==j.engine_status()&&!d.agg_codec
                &&d.agg_bytes[0]==j.count(0)&&!d.agg_bytes[1]&&d.agg_bytes[2]==j.count(2),
                "genuine P9 aggregate did not retain independent prefixes and completed events");
            if(d.agg_native_fire) ++j.aggregate;
        }
    }
    Native source_terminal() {
        return {d.terminal_tag,{d.terminal_publish_status,d.terminal_publish_committed_bytes,
            d.terminal_fetch_valid,d.terminal_fetch_status,d.terminal_fetch_meta_beats,d.terminal_fetch_corrected,
            d.terminal_child_valid,d.terminal_agg_cta_mask,d.terminal_agg_notified_mask,d.terminal_agg_outcome,
            d.terminal_agg_status,d.terminal_agg_codec_status,d.terminal_lease_protocol_fault},
            {d.terminal_agg_bytes[0],d.terminal_agg_bytes[1],d.terminal_agg_bytes[2]}};
    }
    Native raw_terminal() {
        return {d.raw_tag,{d.raw_publish_status,d.raw_publish_committed_bytes,
            d.raw_fetch_valid,d.raw_fetch_status,d.raw_fetch_meta_beats,d.raw_fetch_corrected,
            d.raw_child_valid,d.raw_agg_cta_mask,d.raw_agg_notified_mask,d.raw_agg_outcome,
            d.raw_agg_status,d.raw_agg_codec_status,d.raw_lease_protocol_fault},
            {d.raw_agg_bytes[0],d.raw_agg_bytes[1],d.raw_agg_bytes[2]}};
    }
    Native expected_terminal(const Job& j) {
        const unsigned child=unsigned(j.child_job());
        return {j.epoch(),{j.pub_status(),128*child,child,0,2*child,0,child,selected*child,
            j.armed()?selected:0,j.outcome(),j.engine_status(),0,0},{j.count(0),0,j.count(2)}};
    }
    void projection(Job& j) {
        const unsigned prior_relays=j.relays;
        const bool prior_terminal=bool(j.terminal);
        if(d.terminal_valid) {
            need(j.launches==1&&!prior_terminal&&j.aggregate==unsigned(j.child_job())
                 &&j.physical_events==(j.armed()?5:0)&&!flight
                 &&source_terminal()==expected_terminal(j),"real original P41 terminal is inconsistent with independently paid media/banks");
            if(d.terminal_ready) j.terminal=source_terminal();
        }
        if(d.raw_valid) {
            need(prior_terminal&&!j.raw&&raw_terminal()==*j.terminal&&raw_terminal()==expected_terminal(j),
                 "retained unmodified raw terminal differs from the real original transfer");
            if(d.raw_ready) ++j.raw; else ++j.raw_hold;
        }
        for(unsigned r=0;r<2;++r) {
            const unsigned c=2*r;
            if(bit(d.role_event_valid,r)) {
                need(j.armed()&&bit(j.physical_events,c)&&!bit(prior_relays,r)
                    &&d.role_event_epoch[r]==j.epoch()&&d.role_event_outcome[r]==j.outcome()
                    &&d.role_event_bytes[r]==8*j.banks[c],"role event was created without matching genuine physical CTA");
                if(bit(d.role_event_ready,r)) j.relays|=1u<<r; else ++j.role_hold;
            }
            if(bit(d.role_result_valid,r)) {
                need(prior_terminal&&!bit(j.results,r)&&(!j.armed()||bit(prior_relays,r))
                     &&d.role_result_epoch[r]==j.epoch()&&d.role_result_kind[r]==j.kind()
                     &&d.role_result_status[r]==j.status()&&d.role_result_bytes[r]==j.count(c)
                     &&bit(d.role_result_child_admitted,r)==j.child_job()
                     &&bit(d.role_result_event_delivered,r)==j.armed(),
                     "typed role tuple changed epoch, physical prefix, event or raw diagnosis");
                if(bit(d.role_result_ready,r)) {
                    j.results|=1u<<r;
                    if(j.armed()&&!bit(prior_relays,1-r)) {++j.independent; ++separate_relay_progress;}
                } else ++j.result_hold;
            }
        }
    }
    Row expected_row(unsigned c,unsigned row) {
        Row out=sentinel(c,row);
        for(unsigned j=0;j<audited_jobs;++j) if(row==row_base(j)||row==row_base(j)+1) {
            const unsigned off=32*(row-row_base(j)), total=jobs[j].count(c);
            for(unsigned b=0;b<32&&off+b<total;++b) out[b]=decoded(j,off+b);
        }
        return out;
    }
    void probe(unsigned c,unsigned row,bool write) {
        // The source-bound single-core NDEBUG profile has a two-bit
        // stock direct DMA tag (one-bit UUID plus the engine tag bit).
        // Both selected physical roles use this same direct DMA tag width.
        // Drive the full legal on-wire tag and require it back verbatim.
        const unsigned tag=(seeds+readbacks)&3u;
        d.lsu_valid=1u<<c; d.lsu_write=write; d.lsu_tag=tag; d.lsu_row=row; d.lsu_rsp_ready=0;
        pack(d.lsu_wdata,sentinel(c,row)); settle();
        until([&]{return bit(d.lsu_ready,c);},"true stock LSU probe request never accepted");
        {
            need(d.core_probe_fire[c/2]&&d.core_probe_mask[c/2]==(write?15:0),
                 "independent selected core seed/read did not traverse true private stock core DMA endpoint");
            if(write) ++core_seed; else ++core_readback;
        }
        tick(); d.lsu_valid=0; settle();
        if(write){++seeds; step(2); return;}
        until([&]{return bit(d.lsu_rsp_valid,c);},"true stock LSU readback never offered");
        for(unsigned n=0;n<3;++n) {
            need(d.lsu_rsp_valid==(1u<<c)&&d.lsu_rsp_tag[c]==tag&&d.lsu_rsp_mask[c]==15
                 &&unpack<32>(d.lsu_rsp_data[c])==expected_row(c,row),
                 "stock readback found a wrong decoded prefix, suffix, untouched old suffix or selected neighbor sentinel");
            tick();
        }
        d.lsu_rsp_ready=1u<<c; tick(); d.lsu_rsp_ready=0;
        ++readbacks; ++endpoint_audits[c];
    }
    unsigned pc_index(Quad address) {
        need(address>=pc&&address<pc+4*image.size()&&(address&3)==0,"actual private I request left verified firmware");
        return unsigned((address-pc)/4);
    }
    Word instruction(unsigned r,Quad a) {
        const auto i=pc_index(a); return r&&i==9 ? 0x50000693u : image[i];
    }
    void drive_i(unsigned r) {
        d.i_req_ready[r]=!ip[r]&&(receptive[r]||cycles%5!=1);
        d.i_rsp_valid[r]=0; d.i_rsp_tag[r]=0; d.i_rsp_data[r]=0;
        if(ip[r]&&cycles>=ip[r]->due&&(ip[r]->address!=exit_pc||(active&&active->member[r].allow_exit))) {
            d.i_rsp_valid[r]=1; d.i_rsp_tag[r]=ip[r]->tag; d.i_rsp_data[r]=instruction(r,ip[r]->address);
        }
    }
    void instructions(Member* j,unsigned r) {
        need(bool(d.i_debt[r])==bool(ip[r]),"external actual instruction debt diverged from private verifier");
        if(d.i_req_valid[r]) {
            need(j&&j->admitted==1&&!d.i_req_write[r]&&d.i_req_strb[r]==15&&!d.i_req_attr[r],
                 "actual instruction offer not a plain read from current owning stock core");
            const unsigned i=pc_index(d.i_req_addr[r]);
            need(i<29,"firmware hit the unexpected typed result/version branch");
            if(i==wait_i)
                need(!j->media_error()&&j->status_read==1&&!j->wakes,"failed/pre-status actual program fetched WAIT");
            if(i==local_i)
                need(!j->media_error()&&j->wait_write==1&&j->wakes==1&&j->tx_write==1,
                     "stock instruction following WAIT fetched before its own matched wake");
            if(i==fail_i) need(j->media_error()&&j->status_read==1&&!j->waiter,
                               "nonfailure actual firmware fetched error-reporting branch");
        }
        if(d.i_req_fire[r]) {
            need(j&&!ip[r]&&d.i_req_valid[r]&&d.i_req_ready[r],"real I read was duplicated or missed exact acceptance");
            ip[r]=IRead{d.i_req_addr[r],d.i_req_tag[r],cycles+3}; ++i_req;
        }
        if(d.i_rsp_fire[r]) {
            need(j&&ip[r]&&d.i_rsp_tag[r]==ip[r]->tag&&d.i_rsp_data[r]==instruction(r,ip[r]->address),
                 "actual source response lost the original I tag or immutable program word");
            ++j->pc_hits[pc_index(ip[r]->address)];
            if(ip[r]->address==exit_pc) {
                need(j->ack_accepted==1&&j->allow_exit&&!j->exit_returns,
                    "old I exit instruction escaped independently held execution debt");
                ++j->exit_returns;
            }
            ip[r].reset(); ++i_ret;
        }
    }
    unsigned d_port(unsigned vector,unsigned r) {
        need(vector&&(vector&(vector-1))==0,"true joined D transfer had no unique underlying core port");
        unsigned p=0;
        while((vector>>p)!=1) ++p;
        need(p<d.d_ports[r],"actual D port absent from configured topology");
        return p;
    }
    void data(Member* j,unsigned r) {
        need(bool(d.d_debt[r])==bool(dp[r])&&bool(d.d_req_fire[r])==bool(d.d_core_req_fire[r])
             &&bool(d.d_rsp_fire[r])==bool(d.d_core_rsp_fire[r]),"actual D bus ownership boundary or tagged debt changed");
        if(d.d_req_valid[r]) {
            const auto a=d.d_req_addr[r];
            need(j&&d.d_req_strb[r]==0xff&&(d.d_req_attr[r]&0xf)==2
                 &&(a==claim_addr||a==seq_addr||a==status_addr||a==ack_addr||a==version_addr||a==architectural_sink),
                 "actual firmware D offer escaped unused cache or approved private mailbox/posted sink");
        }
        if(d.d_rsp_valid[r]) {
            need(j&&dp[r]&&d.d_rsp_tag[r]==dp[r]->tag,"unsolicited private tagged status response");
            const auto data=unpack<32>(d.d_rsp_data[r]);
            need(le(data,0,8)==dp[r]->value&&!le(data,8,8)&&!le(data,16,8)&&!le(data,24,8),
                 "actual P53 CPU response did not preserve exact independent addressed value");
            if(d.d_rsp_fire[r]) {
                need(d_port(d.d_core_rsp_fire[r],r)==dp[r]->port&&d.d_core_rsp_tag[r][dp[r]->port]==dp[r]->native_tag,
                     "actual D return lost original physical core tag/path");
                if(dp[r]->kind==VERSION) ++j->version;
                if(dp[r]->kind==EMPTY) ++j->empty_polls;
                if(dp[r]->kind==SEQUENCE) ++j->seq_read;
                if(dp[r]->kind==STATUS) ++j->status_read;
                dp[r].reset(); ++d_ret;
            }
        }
        if(d.d_req_fire[r]) {
            need(j&&d.d_req_valid[r]&&d.d_req_ready[r],"real stock D transfer without current owner");
            const unsigned p=d_port(d.d_core_req_fire[r],r);
            const auto a=d.d_req_addr[r];
            const auto tag=d.d_core_req_tag[r][p];
            need((tag&1)==0&&d.d_req_tag[r]==((tag<<d.d_select_bits[r])|p)
                 &&bool(d.mailbox_bus_fire[r])==(a!=architectural_sink)&&bool(d.sink_fire[r])==(a==architectural_sink),
                 "D ingress lost real tag/channel or went to both endpoint and sink");
            if(!d.d_req_write[r]) {
                need(!dp[r]&&!d.cpu_claim[r]&&!d.cpu_ack[r],"actual private LD overlapped old debt or created fake posted action");
                unsigned k=VERSION;
                Quad x=1;
                if(a==version_addr) need(!j->version&&!j->claim_sd,"firmware ABI LD appeared after ownership");
                else if(a==seq_addr) {
                    need(j->claim_sd==1&&!j->status_read,"mailbox sequence poll out of order");
                    k=j->posted?SEQUENCE:EMPTY; x=j->posted?j->seq():0;
                } else {
                    need(a==status_addr&&j->posted&&j->seq_read==1&&!j->status_read,
                         "architectural LD read status before accepted owned sequence");
                    k=STATUS; x=j->typed();
                }
                dp[r]=DRead{d.d_req_tag[r],tag,x,p,k}; ++d_req;
            } else {
                const Quad x=le(unpack<32>(d.d_req_data[r]),0,8);
                if(a==claim_addr) {
                    need(d.cpu_claim[r]&&!d.cpu_ack[r]&&!j->claim_sd&&j->version==1&&x==j->seq(),
                         "real P53 claimant did not use the private honest architectural owner tag");
                    ++j->claim_sd;
                } else if(a==architectural_sink) {
                    need(!j->firmware_out&&!d.cpu_claim[r]&&!d.cpu_ack[r]&&j->status_read==1&&x==j->output()
                         &&(j->media_error()?(!j->local_reads&&!j->local_returns&&!j->waiter&&!j->wakes):
                                              (j->local_reads==1&&j->local_returns==1&&j->wakes==1)),
                         "stock firmware result did not branch on its own typed role and same-bank payload");
                    ++j->firmware_out;
                } else {
                    need(a==ack_addr&&j->firmware_out==1&&!j->ack_sd&&x==j->seq()&&d.cpu_ack[r]&&!d.cpu_claim[r]
                         &&d.result_seq_seen[r]&&d.result_status_seen[r],"private actual ACK did not pay exact consumed typed LDs");
                    ++j->ack_sd;
                }
            }
        }
        if(d.claim_fire[r]) {need(j&&j->claim_sd==1&&!j->claimed,"CLAIM not actual P53 action"); ++j->claimed;}
        if(d.result_post[r]) {
            need(j&&bit(active->results,r)&&bit(active->relays,r)&&active->terminal&&!j->posted&&!active->raw&&j->arrival_write==1,
                 "P53 post was not backed by exact accepted owned role from genuinely reconciled P41");
            ++j->posted;
        }
        if(d.program_ack_fire[r]) {
            need(j&&j->ack_sd==1&&!j->ack_accepted&&d.program_ack_allow[r]&&ip[r]&&ip[r]->address==exit_pc,
                 "actual P53 ACK lacked private typed owner or still-resident exit debt");
            ++j->ack_accepted;
        }
        if(d.local_req_valid[r]) {
            const unsigned expected_word=((stock_lmem_base+0x160)>>3)&0xffff;
            need(j&&!j->media_error()&&j->wakes==1&&j->wait_write==1&&j->status_read==1&&!j->local_reads
                 &&!d.local_req_write[r]&&d.local_req_mask[r]==1&&d.local_req_word[r][0]==expected_word&&d.local_req_strb[r][0]==0xff,
                 "real stock local LSU offer escaped wake, exact row or correct successful owner");
            if(d.local_req_ready[r]){local_tag[r]=d.local_req_tag[r]; ++j->local_reads;}
        }
        if(d.local_rsp_valid[r]) {
            need(j&&!j->media_error()&&j->local_reads==1&&!j->local_returns&&local_tag[r]
                 &&d.local_rsp_mask[r]==1&&d.local_rsp_tag[r]==*local_tag[r]&&d.local_rsp_data[r][0]==motifs[j->group],
                 "live stock firmware LMEM read lost tagged data from exact service bank");
            if(d.local_rsp_ready[r]){local_tag[r].reset(); ++j->local_returns;}
        }
    }
    void barrier(Member* j,unsigned r) {
        if(d.stock_bar_fire[r]) {
            need(j&&d.stock_bar_slot[r]==slot+2*r&&d.stock_bar_wid[r]==0&&d.scheduler_active[r]==warp_bit&&d.member_lease[r],
                 "architectural barrier did not act on the current private physical slot");
            const unsigned phase=j->index;
            if(d.stock_bar_expect[r]) {
                need(j->pc_hits[expect_i]==1&&j->claim_sd==1&&!j->expect&&!d.stock_bar_arrive[r]
                     &&d.stock_bar_size_m1[r]==0&&d.stock_bar_phase[r]&&d.stock_bar_rsp_valid[r]&&d.stock_bar_rsp_phase[r]==phase,
                     "architectural EXPECT failed single real old-phase transaction debt");
                ++j->expect;
            } else if(d.stock_bar_arrive[r]) {
                need(j->pc_hits[arrive_i]==1&&j->expect_write==1&&!j->arrival&&d.expect_applied[r]
                     &&d.stock_bar_size_m1[r]==0&&d.stock_bar_phase[r]&&d.stock_bar_rsp_valid[r]&&d.stock_bar_rsp_phase[r]==phase,
                     "real ARRIVE lost previously applied single EXPECT or actual phase return");
                ++j->arrival;
            } else {
                need(d.stock_bar_wait[r]&&!j->media_error()&&j->pc_hits[wait_i]==1&&j->status_read==1&&j->posted==1
                     &&j->arrival_write==1&&!j->waiter&&!j->tx_offer&&!d.stock_bar_rsp_valid[r]
                     &&d.stock_bar_phase[r]==phase&&d.scheduler_stalled[r]==warp_bit,
                     "only actual successful member may issue its own old-phase WAIT");
                ++j->waiter;
            }
        }
        if(d.stock_store_valid[r]) {
            need(j&&d.stock_store_slot[r]==slot+2*r&&d.stock_old_phase[r]==j->index,
                 "actual stock barrier wrote a foreign slot or wrong old phase");
            if(d.stock_store_event[r]&&d.stock_store_direction[r]) {
                need(j->expect==1&&!j->expect_write&&d.stock_old_debt[r]==0&&d.stock_new_debt[r]==1
                     &&!d.stock_old_waiters[r]&&!d.stock_new_waiters[r]&&d.stock_new_phase[r]==d.stock_old_phase[r],
                     "actual EXPECT did not add the sole pending local debt");
                ++j->expect_write;
            } else if(d.stock_store_arrive[r]) {
                need(j->expect_write==1&&j->arrival==1&&!j->arrival_write&&d.stock_old_debt[r]==1&&d.stock_new_debt[r]==1
                     &&!d.stock_old_waiters[r]&&!d.stock_new_waiters[r]&&d.stock_new_phase[r]==d.stock_old_phase[r],
                     "actual ARRIVE decremented or released the pending transaction");
                ++j->arrival_write;
            } else if(!d.stock_store_event[r]) {
                need(!j->media_error()&&j->waiter==1&&!j->wait_write&&d.stock_old_debt[r]==1&&d.stock_new_debt[r]==1
                     &&!d.stock_old_waiters[r]&&d.stock_new_waiters[r]==warp_bit&&d.stock_new_phase[r]==d.stock_old_phase[r],
                     "actual WAIT did not make an old-phase stock waiter");
                ++j->wait_write;
            } else {
                need(!j->media_error()&&j->tx_offer==1&&j->wait_write==1&&!j->tx_write
                     &&d.stock_old_debt[r]==1&&d.stock_new_debt[r]==0&&d.stock_old_waiters[r]==warp_bit
                     &&!d.stock_new_waiters[r]&&d.stock_new_phase[r]!=d.stock_old_phase[r],
                     "actual TXBAR did not pay exactly one pending event at the original waiter");
                ++j->tx_write;
            }
        }
        if(d.txbar_offer[r])
            need(j&&!j->media_error()&&!j->tx_offer&&j->wait_write==1&&bit(active->relays,r)&&bit(active->results,r)
                 &&!active->raw&&j->stalled>=hold&&d.txbar_slot[r]==slot+2*r&&d.txbar_done[r],
                 "typed role woke before its own WAIT or waited on the unrelated held peer/raw sink");
        if(d.txbar_fire[r]) ++j->tx_offer;
        if(d.stock_unlock[r]) {
            need(j&&!j->media_error()&&j->tx_write==1&&!j->wakes&&bit(active->relays,r)&&bit(active->results,r)
                 &&d.stock_unlock_mask[r]==warp_bit&&d.scheduler_active[r]==warp_bit&&d.scheduler_stalled[r]==warp_bit,
                 "unowned/duplicate stock scheduler wake or peer readiness was needed");
            ++j->wakes;
        }
    }
    void observe_owners(Job* j) {
        if(d.host_bind_fire) {
            need(j&&!j->host&&d.submit_epoch==j->epoch()&&d.submit_valid&&d.submit_ready,
                 "paired host captured stale/unprepared grouped grant before actual availability");
            ++j->host;
        }
        need(bool(d.member_lease[0])==bool(d.member_lease[1]),"split private ownership/refill was observed");
        for(unsigned r=0;r<2;++r) {
            auto* m=j?&j->member[r]:nullptr;
            need(!d.endpoint_fault[r]&&!d.mailbox_fault[r]&&!d.legacy_txbar_valid[r]
                 &&!d.legacy_txbar_ready[r]&&!d.dxa_req_valid[r]&&!d.gbar_req_valid[r]&&!d.dcr_rsp_valid[r],
                 "unowned stock/barrier/mailbox diagnostic in private island");
            need(bool(d.core_launch_fire[r])==bool(d.mailbox_bind_fire[r]),"actual stock admission and own P53 bind diverged");
            if(d.core_launch_fire[r]) {
                need(j&&j->host==1&&!m->admitted&&d.kmu_valid[r]&&d.kmu_single[r]&&d.kmu_eop[r]
                     &&d.kmu_pc[r]==pc&&d.kmu_entry[r]==pc&&d.kmu_param[r]==m->seq()
                     &&d.kmu_lmem_size[r]==0x4000&&d.kmu_context[r]==j->index+1,
                     "wrong genuine resident KMU envelope, selected physical role or private sequence");
                ++m->admitted;
            }
            if(j&&j->host&&!j->group_retires&&!d.host_bind_fire)
                need(d.member_lease[r]&&d.member_epoch[r]==j->epoch()&&d.member_seq[r]==m->seq()&&!d.submit_ready,
                     "either private member changed epoch/sequence or released before atomic host retirement");
            if(d.owner_drain_eligible[r])
                need(m&&m->ack_accepted==1&&m->exit_returns==1&&!d.scheduler_active[r]&&!d.core_busy[r]
                     &&!d.lsu_busy[r]&&!d.kmu_busy[r]&&!ip[r]&&!dp[r]&&!local_tag[r],"silent core/drain could not be independently certified");
            if(d.owner_drain_fire[r]) {
                need(m&&d.owner_drain_eligible[r]&&d.owner_drain_allow[r]&&!m->owner_drains,"foreign or duplicate member drain");
                ++m->owner_drains;
            }
            if(d.mailbox_release[r]) {
                need(m&&m->owner_drains==1&&!m->mailbox_releases&&d.mailbox_live[r],"own P53 release preceded tagged drain");
                ++m->mailbox_releases;
            }
            if(d.member_done_valid[r]) {
                need(m&&!m->member_done&&m->mailbox_releases==1&&d.member_drained[r]&&!d.mailbox_live[r]
                     &&d.member_done_projected[r]&&d.member_done_epoch[r]==j->epoch()&&d.member_done_seq[r]==m->seq()
                     &&d.member_done_kind[r]==j->kind()&&d.member_done_status[r]==j->status()
                     &&d.member_done_bytes[r]==m->count(0)&&bool(d.member_quarantine[r])==j->media_error(),
                     "member receipt not actual own typed firmware/drain tuple");
                if(bit(d.member_accept,r)) ++m->member_done;
            }
        }
        if(d.raw_valid) {
            need(j&&j->member[0].member_done==1&&j->member[1].member_done==1
                 &&d.rsp_epoch==j->epoch()&&bool(d.rsp_success)!=j->media_error()&&d.rsp_member_projected==3,
                 "outward group receipt inferred a member or misstated original group result");
            for(unsigned r=0;r<2;++r)
                need(d.rsp_member_seq[r]==j->member[r].seq()&&d.rsp_member_kind[r]==j->kind()
                     &&d.rsp_member_status[r]==j->status()&&d.rsp_member_bytes[r]==j->member[r].count(0),
                     "outward paired result replaced one physical role by the peer's count/seq");
        }
        if(d.group_retire_fire) {
            need(j&&!j->media_error()&&j->raw==1&&j->results==3&&j->member[0].member_done==1
                 &&j->member[1].member_done==1&&d.member_lease[0]&&d.member_lease[1]&&!d.submit_ready&&!j->group_retires,
                 "atomic group retirement escaped true host acceptance or retired only one physical role");
            ++j->group_retires;
        }
    }
    void tick() {
        need(cycles<24000,"bounded complete paired-core gate exceeded cycle budget");
        d.bank_allow=(active&&active->media_error()&&active->n_banks==6&&!active->open_bank)?4:5;
        settle();
        if(!d.reset) {
            need(!d.protocol_fault&&!d.service_fault&&!d.guard_fault&&!d.phy_protocol_fault
                 &&!d.refresh_overdue&&!d.native_slot1_active,"unexpected leaf activity or non-owner physical slot1 traffic");
            auto* j=active;
            for(unsigned r=0;r<2;++r) {
                barrier(j?&j->member[r]:nullptr,r);
                instructions(j?&j->member[r]:nullptr,r);
            }
            if(j) {
                if(j->launches&&!j->terminal)
                    need(d.source_lease_valid&&d.source_lease_tag==j->epoch()&&bool(d.source_child_admitted)==bool(j->child),
                         "source identity was changed while actual guarded child was active");
                if(d.publish_fire) {
                    need(!j->launches&&j->host==1&&j->member[0].claimed==1&&j->member[1].claimed==1
                         &&j->member[0].expect_write==1&&j->member[1].expect_write==1,
                         "common real P41 published before both actual firmware CLAIM and stock EXPECT applied");
                    ++j->launches;
                }
                media(*j); banks(*j); transfer(*j); projection(*j);
            } else need(!d.publish_fire&&!d.bank_fire&&!d.source_event_valid&&!d.terminal_valid&&!d.raw_valid,
                        "owned paired transfer shifted physical side effects into independent readback window");
            for(unsigned r=0;r<2;++r) data(j?&j->member[r]:nullptr,r);
            observe_owners(j);
        }
        d.clk=1; d.eval(); ++cycles; settle();
    }
    void dcr(unsigned a,Word x) {
        for(unsigned r=0;r<2;++r){d.dcr_valid[r]=1;d.dcr_addr[r]=a;d.dcr_data[r]=x;}
        tick(); for(unsigned r=0;r<2;++r)d.dcr_valid[r]=0;
    }
    void program() {
        dcr(0x010,Word(pc));dcr(0x011,0);dcr(0x012,Word(pc));dcr(0x013,0);
        for(unsigned a=0x016;a<=0x01b;++a)dcr(a,1);
        dcr(0x01c,0x4000);dcr(0x01d,1);dcr(0x01e,4);dcr(0x01f,0);dcr(0x020,0);
        for(unsigned a=0x021;a<=0x023;++a)dcr(a,1);
        step(2);
    }
    void set_sequences(const Job& j) {
        for(unsigned r=0;r<2;++r){d.dcr_valid[r]=1;d.dcr_addr[r]=0x014;d.dcr_data[r]=j.member[r].seq();}
        tick();for(unsigned r=0;r<2;++r)d.dcr_valid[r]=0;
        dcr(0x015,0);step(2);
    }
    void own_success(Job& j,unsigned r) {
        auto& m=j.member[r];
        receptive[r]=true; d.sink_ready[r]=1;
        until([&]{return m.wait_write==1&&!ip[r]&&d.scheduler_stalled[r]==warp_bit;},"actual selected core never reached its own stock WAIT");
        for(unsigned k=0;k<hold;++k) {
            need(m.status_read==1&&d.wait_applied[r]&&d.scheduler_active[r]==warp_bit&&d.scheduler_stalled[r]==warp_bit
                 &&d.i_req_ready[r]&&d.mailbox_receptive[r]&&!ip[r]&&!dp[r]&&!d.i_req_valid[r]&&!d.d_req_valid[r]
                 &&!d.local_req_valid[r]&&!d.stock_unlock[r]&&!d.txbar_offer[r]&&!m.wakes,
                 "member had no genuine open-I/D stock scheduler WAIT interlock");
            ++m.stalled;tick();
        }
        receptive[r]=false;d.sink_ready[r]=0;d.txbar_allow[r]=1;
        until([&]{return m.wakes==1;},"one paid member did not wake own actual scheduler");
        d.txbar_allow[r]=0;
    }
    void finish_member(Job& j,unsigned r) {
        auto& m=j.member[r];
        until([&]{return d.d_req_valid[r]&&d.d_req_addr[r]==architectural_sink;},"real firmware branch output missing");
        d.sink_ready[r]=1;
        until([&]{return m.ack_sd==1&&ip[r]&&ip[r]->address==exit_pc;},"real ACK and independently owed exit instruction missing");
        d.program_ack_allow[r]=1;
        until([&]{return m.ack_accepted==1;},"exact own program ACK was not accepted");
        d.program_ack_allow[r]=0;
        for(unsigned k=0;k<hold;++k) {
            need(!d.owner_drain_eligible[r]&&!m.exit_returns&&ip[r]&&ip[r]->address==exit_pc
                 &&d.core_busy[r],"ACK alone released still-resident actual exit transport");tick();
        }
        m.allow_exit=true;
        until([&]{return d.owner_drain_eligible[r];},"real drained local owner never became eligible");
        d.owner_drain_allow[r]=1;
        until([&]{return m.member_done==1;},"real local result/drain could not retire independently");
        d.owner_drain_allow[r]=0;
    }
    void run_job(Job& j) {
        for(unsigned r=0;r<2;++r) {
            j.member[r].group=j.index;j.member[r].role=r;j.member[r].index=j.index&1;
            d.d_return_allow[r]=1;d.sink_ready[r]=0;d.txbar_allow[r]=j.media_error();
            d.program_ack_allow[r]=0;d.owner_drain_allow[r]=0;
        }
        set_sequences(j);
        active=&j; d.raw_ready=0;offer(j.index);
        until([&]{return j.host==1;},"paired host did not capture exact group and private startup tuple");
        d.submit_valid=0;
        until([&]{return j.launches==1;},"two genuinely admitted processors did not CLAIM and apply EXPECT");
        unsigned lead=j.index&1u, peer=1-lead;
        if(j.media_error()) {
            until([&]{return flight&&flight->cas&&flight->error&&flight->due==never&&j.n_banks==6&&j.commits==6
                      &&(d.bank_valid&1)&&!(d.bank_ready&1);},"real old slot0 fourth write not held at two earlier 24-byte prefixes");
            step(hold); flight->due=cycles+1;
            until([&]{return d.feed_error&&j.returned==3;},"exact failed physical tail did not raise actual narrow-feed failure");
            step(hold);need(j.error_retained_at_bank>=hold,"error did not overlap physically retained real old write");
            j.open_bank=true; finish_member(j,0);finish_member(j,1);
        } else {
            until([&]{return dp[peer]&&dp[peer]->kind==SEQUENCE;},"real straggler typed sequence LD not available to hold");
            d.d_return_allow[peer]=0; own_success(j,lead); finish_member(j,lead);
            for(unsigned k=0;k<hold;++k) {
                need(j.member[lead].member_done==1&&j.member[lead].wakes==1&&!j.member[peer].waiter
                     &&!j.member[peer].member_done&&d.d_rsp_valid[peer]&&!d.d_rsp_ready[peer]
                     &&!d.raw_valid&&!d.submit_ready&&d.member_lease[0]&&d.member_lease[1],
                     "leader could not run independently or aggregate settled before real straggler");
                ++j.member[lead].peer_held; tick();
            }
            d.d_return_allow[peer]=1; own_success(j,peer); finish_member(j,peer);
        }
        until([&]{return d.raw_valid;},"true both-member host receipt not available");
        for(unsigned k=0;k<hold;++k) {
            need(d.raw_valid&&!d.submit_ready&&!d.group_retire_fire&&d.member_lease[0]&&d.member_lease[1],
                 "one-sided success reclaim before actual host receipt acceptance");tick();
        }
        d.raw_ready=1;until([&]{return j.raw==1;},"held original and both typed records not accepted");d.raw_ready=0;
        if(!j.media_error())
            until([&]{return j.group_retires==1&&!d.lease_active&&!d.member_lease[0]&&!d.member_lease[1];},
                  "actual host-accepted success did not atomically reclaim both members");
        else {
            for(unsigned k=0;k<hold;++k) {
                need(d.group_quarantined&&d.lease_active&&d.member_quarantine[0]&&d.member_quarantine[1]
                     &&!d.group_retire_fire&&!d.submit_ready&&!d.txbar_offer[0]&&!d.txbar_offer[1],
                     "failed paired group escaped quarantine after host receipt");tick();
            }
        }
        for(unsigned r=0;r<2;++r) {
            const auto& m=j.member[r];
            need(m.admitted==1&&m.claimed==1&&m.posted==1&&m.expect_write==1&&m.arrival_write==1
                 &&m.version==1&&m.empty_polls>0&&m.seq_read==1&&m.status_read==1&&m.firmware_out==1
                 &&m.ack_accepted==1&&m.exit_returns==1&&m.owner_drains==1&&m.mailbox_releases==1&&m.member_done==1
                 &&!ip[r]&&!dp[r]&&!local_tag[r]&&(j.media_error()?(!m.wait_write&&!m.wakes&&!m.tx_write&&!m.local_returns)
                    :(m.wait_write==1&&m.tx_write==1&&m.wakes==1&&m.local_returns==1&&m.stalled==hold)),
                 "per-core genuine decode, WAIT, readback, ACK/drain did not reconcile");
        }
        need(j.host==1&&j.launches==1&&j.raw==1&&j.physical_events==5&&j.results==3&&j.relays==3
             &&j.n_banks==j.bank_total()&&j.commits==j.n_banks&&j.guard==j.n_guard()&&j.guard_done==j.n_guard()
             &&j.group_retires==unsigned(!j.media_error())&&(j.media_error()||j.member[lead].peer_held>=hold),"group ledgers did not close");
        active=nullptr; ++audited_jobs;
        for(unsigned c=0;c<3;c+=2)for(unsigned row:rows)probe(c,row,false);
    }
public:
    void run() {
        d.clk=0;d.reset=1;d.submit_valid=0;d.submit_case=0;d.submit_epoch=0;d.raw_ready=0;
        d.lsu_valid=0;d.lsu_write=0;d.lsu_rsp_ready=0;d.lsu_row=0;d.lsu_tag=0;pack(d.lsu_wdata,Row{});
        for(unsigned r=0;r<2;++r){d.dcr_valid[r]=0;d.dcr_addr[r]=0;d.dcr_data[r]=0;d.submit_seq[r]=0;d.submit_phase[r]=0;
            d.txbar_allow[r]=0;d.program_ack_allow[r]=0;d.owner_drain_allow[r]=0;d.sink_ready[r]=0;d.d_return_allow[r]=1;}
        for(unsigned i=0;i<backing.size();++i)backing[i]=encode(memory(i));
        step(6);d.reset=0;tick();
        for(unsigned c=0;c<3;c+=2)for(unsigned row:rows)probe(c,row,true);
        program();for(auto& j:jobs)run_job(j);
        d.submit_valid=1;d.submit_epoch=0x0104005a;
        for(unsigned r=0;r<2;++r){d.submit_seq[r]=seq_for(3,r);d.submit_phase[r]=0;}
        for(unsigned k=0;k<hold;++k){tick();need(!d.submit_ready&&!d.host_bind_fire&&d.group_quarantined
            &&d.member_lease[0]&&d.member_lease[1]&&!d.group_retire_fire,"fresh otherwise valid paired refill escaped real failure quarantine");++blocked_fresh;}
        d.submit_valid=0;
        need(seeds==6&&readbacks==18&&endpoint_audits==std::array<unsigned,3>{9,0,9}
             &&guard_transfers==std::array<unsigned,3>{6,6,13}&&guard_returns==guard_transfers
             &&phy_reads==19&&phy_writes==6&&phy_errors==1&&native_retire==25&&i_req==i_ret&&d_req==d_ret,
             "complete physical/tagged core or SRAM audit counts do not close");
        std::cout<<"PASS dxa_v2_rv64_guarded_role_pair_service checks="<<checks<<" cycles="<<cycles
            <<" groups=3 core_roles=2 stock_waits=4 stock_txbar=4 stock_wakes=4 core_lmem_loads=4"
            <<" failed_waits=0 failed_wakes=0 failed_loads=0 slot0_fail="<<jobs[2].member[0].count(0)
            <<" slot2_fail="<<jobs[2].member[1].count(0)<<" i_reads="<<i_req<<" i_returns="<<i_ret
            <<" d_reads="<<d_req<<" d_returns="<<d_ret<<" native="<<native_retire<<" phy_errors="<<phy_errors
            <<" bank_commits="<<jobs[0].commits+jobs[1].commits+jobs[2].commits<<" stock_readbacks="<<readbacks
            <<" held_core0_first="<<jobs[0].member[0].peer_held<<" held_core2_first="<<jobs[1].member[1].peer_held
            <<" group_retires="<<jobs[0].group_retires+jobs[1].group_retires<<" refused_refill="<<blocked_fresh<<"\n";
        d.final();
    }
};
}
int main(int argc,char** argv) {
    Verilated::commandArgs(argc,argv);
    try {Bench b; b.run(); return 0;}
    catch(const std::exception& e){std::cerr<<"test_dxa_v2_rv64_guarded_role_pair_service: "<<e.what()<<"\n";return 1;}
}
