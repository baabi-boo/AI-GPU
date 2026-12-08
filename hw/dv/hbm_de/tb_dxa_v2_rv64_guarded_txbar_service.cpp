// SPDX-License-Identifier: Apache-2.0
// Verify the reusable guarded TXBAR service through actual RV64 firmware.
// The independent canonical metadata, media, tagged I/D, barrier and SRAM
// oracles preserve the preceding private-core fixture's real leaf evidence.
// Only the candidate service owns claim, publication, drain and retention.
#include "Vtb_dxa_v2_rv64_guarded_txbar_service_top.h"
#include <verilated.h>

#include <array>
#include <cstdint>
#include <iostream>
#include <limits>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using Word=std::uint32_t;
using Quad=std::uint64_t;
using Row=std::array<Quad,4>;
constexpr Quad pc=0x20000;
constexpr unsigned expect_i=12, arrive_i=14, wait_i=22, local_i=23, fail_i=26, ack_i=27, exit_i=28;
constexpr Quad wait_pc=pc+4*wait_i, local_pc=pc+4*local_i, exit_pc=pc+4*exit_i;
constexpr unsigned slot=3, warp_bit=1;
constexpr Quad mailbox=0x9000, claim_addr=mailbox, seq_addr=mailbox+32;
constexpr Quad status_addr=mailbox+64, ack_addr=mailbox+96, version_addr=mailbox+128;
constexpr Quad sink_addr=0x9100, stock_lmem_base=0x1fffc0000ULL;
constexpr unsigned watchdog=24000, wait_limit=5000, hold=9;
constexpr unsigned never=std::numeric_limits<unsigned>::max();
using Byte=std::uint8_t;
using Beat=std::array<Byte,64>;
using Code=std::array<Byte,72>;
using Descriptor=std::array<Byte,128>;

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
    0x00800393u,                  // 20: li   t2, 8 (expected successful byte count)
    bne(10,7,4*(29-21)),         // 21: bne  a0, t2, trap
    bar(0,13,16),                 // 22: WAIT, same barrier and genuine returned phase
    0x0004b603u,                  // 23: ld   a2, 0(s1) (actual stock LMEM)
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
// Independent architectural outputs, not taken from the returned core buses.
constexpr Quad good=0xe0214d326107bf99ULL;
constexpr Quad low4=0x8401cc11;
constexpr Quad error_word=(Quad(3)<<32)|4;
constexpr Row seed{{0xa124ea986132c5f3ULL,0x7c103d6aeb2a9752ULL,
                    0x6821bcbf7842915aULL,0xe14063201da8957eULL}};
constexpr Row final_row{{(good&0xffffffff00000000ULL)|low4,seed[1],seed[2],seed[3]}};
constexpr std::array<Word,2> source_base{{0x23d,0x27d}};
constexpr std::array<Word,2> grant_base{{0x200,0x240}};
constexpr std::array<Word,2> grant_end{{0x280,0x2c0}};
constexpr std::array<std::array<Word,2>,2> payload{{
    {{0x6107bf99,0xe0214d32}},{{0x8401cc11,0x9a5f0023}}
}};
static_assert(error_word==0x0000000300000004ULL
              && final_row[0]==0xe0214d328401cc11ULL
              && source_base[0]+8==0x245&&source_base[1]+8==0x285);

constexpr char good_desc[] =
    "44584132010102003d0200000000000002000000000000000000020000000000"
    "0000000000000000000000000000000000000000000000000400000000000000"
    "0000000000000000000000000000000000000000000000000000000000000800"
    "0000000000000000000000000000000000000000000000000000000000000000";
constexpr char fail_desc[] =
    "44584132010102007d0200000000000002000000000000000000020000000000"
    "0000000000000000000000000000000000000000000000000400000000000000"
    "0000000000000000000000000000000000000000000000000000000000000800"
    "0000000000000000000000000000000000000000000000000000000000000000";
template <std::size_t N, std::size_t M>
std::array<Byte,N> literal(const char (&s)[M]) {
    static_assert(M==2*N+1);
    std::array<Byte,N> x{};
    for (unsigned i=0;i<N;++i) {
        const auto n=[](char k) { return unsigned(k>='a' ? k-'a'+10 : k-'0'); };
        x[i]=Byte((n(s[2*i])<<4)|n(s[2*i+1]));
    }
    return x;
}
template <std::size_t N, typename Wide>
std::array<Byte,N> unpack_bytes(const Wide& x) {
    std::array<Byte,N> p{};
    for (unsigned i=0;i<N;++i) p[i]=Byte(x[i/4]>>(8*(i%4)));
    return p;
}
template <std::size_t N, typename Wide>
void pack_bytes(Wide& x,const std::array<Byte,N>& p) {
    static_assert(N%4==0);
    for (unsigned w=0;w<N/4;++w) {
        x[w]=0;
        for (unsigned i=0;i<4;++i) x[w]|=Word(p[4*w+i])<<(8*i);
    }
}

Byte source_byte(unsigned addr) {
    for (unsigned j=0;j<2;++j) {
        if (addr>=source_base[j]&&addr<source_base[j]+8) {
            const unsigned k=addr-source_base[j];
            return Byte(payload[j][k/4]>>(8*(k%4)));
        }
    }
    return Byte(((addr*113)^(addr>>4))^0x47);
}
Beat source_beat(unsigned beat) {
    Beat r{};
    for (unsigned i=0;i<64;++i) r[i]=source_byte(64*beat+i);
    return r;
}
Beat old_metadata(unsigned part) {
    Beat r{};
    for (unsigned i=0;i<64;++i) r[i]=Byte(0xed+19*part+73*i);
    return r;
}
Code encode(const Beat& bytes) {
    Code out{};
    for (unsigned w=0;w<8;++w) {
        std::array<unsigned,73> b{};
        unsigned j=0;
        for (unsigned p=1;p<=71;++p)
            if (p&(p-1)) {b[p]=(bytes[8*w+j/8]>>(j%8))&1u; ++j;}
        for (unsigned mask=1;mask<=64;mask<<=1)
            for (unsigned p=1;p<=71;++p)
                if ((p&mask)&&p!=mask) b[mask]^=b[p];
        for (unsigned p=1;p<=71;++p) b[72]^=b[p];
        for (unsigned k=0;k<72;++k) out[9*w+k/8]|=Byte(b[k+1]<<(k%8));
    }
    return out;
}

struct Op {unsigned job,port,beat,tag; bool write,error;};
constexpr unsigned pub=0,meta=1,load=2,phy_rd=2,phy_wr=3;
constexpr unsigned per_job=7;
constexpr std::array<Op,14> deck{{
    {0,pub,6,0,true,false},{0,pub,7,1,true,false},
    {0,meta,6,0,false,false},{0,meta,7,1,false,false},
    {0,load,8,0xd0,false,false},{0,load,9,0xd0,false,false},{0,load,9,0xd0,false,false},
    {1,pub,6,2,true,false},{1,pub,7,3,true,false},
    {1,meta,6,2,false,false},{1,meta,7,3,false,false},
    {1,load,9,0xd0,false,false},{1,load,10,0xd0,false,false},{1,load,10,0xd0,false,true},
}};
struct Flight {
    bool guard=false, native=false, phy=false, phy_done=false, native_done=false, guard_done=false;
    unsigned native_tag=0,phy_token=0,due=never;
    Code outbound{};
};
template <typename Wide>
Row unpack(const Wide& x) {
    Row r{};
    for (unsigned i=0;i<4;++i) r[i]=Quad(x[2*i])|(Quad(x[2*i+1])<<32);
    return r;
}
template <typename Wide>
void pack(Wide& x,const Row& r) {
    for (unsigned i=0;i<4;++i) {x[2*i]=Word(r[i]); x[2*i+1]=Word(r[i]>>32);}
}

struct Job {
    Word seq;
    unsigned status,bytes;
    Quad expected_output;
    unsigned host_bound=0,kmu_starts=0,admitted=0,claim_write=0,claimed=0,posted=0;
    unsigned held_pre_kmu=0,scrambled_grant=0,held_drain_credit=0,drain_tokens=0;
    unsigned right_ack=0,acked=0,released=0,output=0;
    unsigned version=0,empty_polls=0,data_seq=0,data_status=0;
    unsigned local_requests=0,local_returns=0,exit_returns=0,outer=0;
    unsigned published=0,ctas=0,agg=0,service=0,service_child=0,commits=0;
    unsigned source_reqs=0,source_rsps=0,held_upper=0,held_failure=0,held_outer=0;
    unsigned i_reads=0,i_returns=0,prefix_write=0,busy_clocks=0;
    unsigned held_ack=0,held_exit_after_ack=0,held_posted=0,held_sink=0;
    unsigned bar_expect=0,bar_arrive=0,bar_wait=0,expect_store=0,arrive_store=0,wait_store=0;
    unsigned tx_fire=0,tx_store=0,wakes=0,held_warp=0,resume_fetches=0;
    std::array<unsigned,image.size()> pc_hits{};
    bool allow_exit=false;
};
enum Kind { Version, EmptySeq, PostedSeq, PostedStatus };
struct IRead {unsigned owner,due; Quad addr,tag; Word data;};
struct DRead {unsigned owner,lane; Quad guard_tag,source_tag,value; Kind kind;};
struct Dma {
    bool write;
    unsigned tag,strb;
    Row payload;
};

class Bench {
    Vtb_dxa_v2_rv64_guarded_txbar_service_top d;
    std::array<Job,2> jobs{{{0x10001,0,8,good},{0x20001,3,4,error_word}}};
    std::optional<IRead> i_pending;
    std::optional<DRead> d_pending;
    std::optional<Quad> local_tag;
    std::optional<Dma> dma_offer;
    std::optional<unsigned> dma_rtag;
    const std::array<Descriptor,2> records{{literal<128>(good_desc),literal<128>(fail_desc)}};
    std::array<Flight,deck.size()> flights{};
    std::array<Code,5> backing{};
    std::array<int,2> phy_live{{-1,-1}};
    std::array<unsigned,3> guards{},guard_returns{};
    std::array<unsigned,2> phy_reads{},phy_writes{},phy_returns{};
    unsigned native_reads=0,native_writes=0,native_returns=0,phy_errors=0,media_commits=0;
    unsigned checks=0,cycles=0,starts=0,binds=0,releases=0,dcr_stages=0;
    unsigned i_requests=0,i_responses=0,i_stall=0,d_reads=0,d_returns=0,d_writes=0;
    unsigned dma_writes=0,dma_reads=0,dma_returns=0,bank_writes=0,bank_reads=0;
    unsigned selected_bank_writes=0,queued_launch_hold=0,post_release_quiet=0,post_host_reclaim=0;
    unsigned external_stores=0,next_start_cycle=0,first_release_cycle=0,first_outer_cycle=0,outer_results=0;
    int owner=-1;
    bool force_receptive=false,held_i_request=false;
    unsigned quarantined_refill=0;
    Quad held_i_addr=0,held_i_tag=0;

    void need(bool ok,const char* why) {
        ++checks;
        if (!ok) throw std::runtime_error(std::string(why)+" at cycle "+std::to_string(cycles)
            +" (start="+std::to_string(starts)+", bind="+std::to_string(binds)
            +", I="+std::to_string(i_requests)+"/"+std::to_string(i_responses)
            +", D="+std::to_string(d_reads)+"/"+std::to_string(d_returns)+")");
    }
    template <typename Predicate> void until(Predicate&& p,const char* why) {
        for (unsigned n=0;n<wait_limit&&!p();++n) tick();
        need(p(),why);
    }
    unsigned lane_of(unsigned mask) {
        need(mask!=0&&(mask&(mask-1))==0,"real core D transfer was missing or not one-hot");
        unsigned lane=0;
        while ((mask>>lane)!=1) ++lane;
        need(lane<d.d_ports,"real core D transfer had no existing stock port");
        return lane;
    }
    unsigned image_index(Quad addr) {
        need(addr>=pc&&addr<pc+128&&((addr-pc)&3)==0,"actual stock instruction fetch outside approved ROM");
        return unsigned((addr-pc)/4);
    }
    Word instruction(Quad addr) {
        const unsigned i=image_index(addr);
        // Aligned fetch padding is NOP, never a fake exit or result.
        return i<image.size() ? image[i] : 0x00000013u;
    }

    Beat metadata(unsigned job,unsigned part) const {
        Beat b{};
        for (unsigned i=0;i<64;++i) b[i]=records[job][64*part+i];
        return b;
    }
    Beat decoded_result(unsigned i) const {
        const auto& p=deck[i];
        if (p.write||p.error) return {};
        return p.port==meta ? metadata(p.job,p.beat-6) : source_beat(p.beat);
    }
    template <typename Filter>
    unsigned locate_media(Filter&& p,const char* why) {
        unsigned found=unsigned(deck.size());
        for (unsigned i=0;i<deck.size();++i) if (p(i)) {
            need(found==deck.size(),"ambiguous actual READ/WRITE debt"); found=i;
        }
        need(found<deck.size(),why); return found;
    }
    bool owed_phy(unsigned i) const {return flights[i].phy&&!flights[i].phy_done;}
    void initialize_media() {
        backing[0]=encode(old_metadata(0)); backing[1]=encode(old_metadata(1));
        for (unsigned i=2;i<5;++i) backing[i]=encode(source_beat(i+6));
        need(backing[0]!=encode(metadata(0,0))&&backing[1]!=encode(metadata(0,1))
            &&metadata(0,0)!=metadata(1,0)&&metadata(0,1)==metadata(1,1)
            &&encode(metadata(0,0))!=encode(metadata(1,0)),
            "independent canonical rewritten metadata is not the initially modeled backing");
    }
    void drive_phy() {
        d.phy_cmd_ready=3;
        d.phy_cpl_valid=0; d.phy_cpl_error=0;
        for (unsigned lane=0;lane<2;++lane) {
            Code readback{};
            d.phy_cpl_token[lane]=0;
            if (phy_live[lane]>=0) {
                const unsigned i=unsigned(phy_live[lane]);
                const auto& p=deck[i];
                const auto& f=flights[i];
                if (cycles>=f.due) {
                    d.phy_cpl_valid|=1u<<lane;
                    d.phy_cpl_error|=unsigned(p.error)<<lane;
                    d.phy_cpl_token[lane]=f.phy_token;
                    if (!p.write) readback=backing[p.beat-6];
                }
            }
            pack_bytes(d.phy_cpl_rcode[lane],readback);
        }
    }
    void open_media(unsigned i) {
        need(owed_phy(i)&&flights[i].due==never,"test is not releasing an actual held matched physical token");
        flights[i].due=cycles;
    }
    void hbm(Job* j) {
        // At a *real outstanding upper WRITE* no downstream meta READ,
        // CTA or payload even VALID is allowed, independent of READY.
        if (j) {
            const unsigned upper=per_job*unsigned(owner)+1;
            if (owed_phy(upper)&&flights[upper].due==never) {
                need((d.guard_req_valid&6)==0&&!d.service_launch_valid&&!d.src_req_valid
                    &&!d.result_valid&&!d.rsp_valid&&!d.service_bank_fire&&!d.ack_valid,
                    "metadata or firmware result offered before actual upper metadata WRITE ACK");
                ++j->held_upper;
            }
            if (owner==1&&owed_phy(13)&&flights[13].due==never) {
                need(j->prefix_write<=1&&j->commits<=1&&j->source_rsps==1
                    &&!d.guard_req_valid&&!d.result_valid&&!d.rsp_valid&&!d.local_req_valid&&!d.service_agg_valid,
                    "actual pending failed media token leaked additional source work or an early public/core result");
                if (j->commits==1) {
                    need(j->prefix_write==1&&!d.service_bank_fire&&!d.service_commit_fire,
                        "actual failed READ hold did not preserve exactly one earlier committed stock write");
                    ++j->held_failure;
                }
            }
        }
        for (unsigned lane=0;lane<2;++lane) {
            if (!(d.phy_cpl_valid&d.phy_cpl_ready&(1u<<lane))) continue;
            need(j&&phy_live[lane]>=0,"real physical completion lacked admitted owning debited token");
            const unsigned i=unsigned(phy_live[lane]);
            const auto& p=deck[i]; auto& f=flights[i];
            need(p.job==unsigned(owner)&&owed_phy(i)&&f.phy_token==d.phy_cpl_token[lane]
                &&bool(d.phy_cpl_error&(1u<<lane))==p.error,
                "actual PHY completion did not echo original accepted geometry/token/error");
            if (p.write) {
                need(!p.error&&p.port==pub&&f.outbound==encode(metadata(p.job,p.beat-6)),
                    "test backing update was not the actual validated emitted metadata codeword");
                backing[p.beat-6]=f.outbound; ++media_commits;
            }
            if (p.error) {
                need(i==13&&j->prefix_write==1&&j->commits==1&&j->source_rsps==1&&!j->posted,
                    "actual failing matching PHY token did not arrive after genuine selected bank prefix");
                ++phy_errors;
            }
            f.phy_done=true; phy_live[lane]=-1; ++phy_returns[lane];
        }
        if (d.native_rsp_valid) {
            const unsigned i=locate_media([&](unsigned k) {
                return flights[k].native&&!flights[k].native_done&&flights[k].native_tag==d.native_rsp_tag;
            },"actual native result not attributed by independently recorded live native tag");
            const auto& p=deck[i]; auto& f=flights[i];
            need(j&&p.job==unsigned(owner)&&f.phy_done&&bool(d.native_rsp_write)==p.write
                &&bool(d.native_rsp_error)==p.error&&!d.native_rsp_corrected
                &&unpack_bytes<64>(d.native_rsp_data)==decoded_result(i),
                "actual native terminal lacked owned physical response or decoded data/shape");
            if (d.native_rsp_ready) {f.native_done=true; ++native_returns;}
        }
        for (unsigned port=0;port<3;++port) {
            if (!(d.guard_rsp_valid&(1u<<port))) continue;
            const unsigned i=locate_media([&](unsigned k) {
                return flights[k].guard&&!flights[k].guard_done&&deck[k].port==port;
            },"unowned raw guard terminal for P33/P32 or P9");
            const auto& p=deck[i]; auto& f=flights[i];
            need(j&&p.job==unsigned(owner)&&f.native_done&&p.tag==d.guard_rsp_tag[port]
                &&unsigned(p.write)==d.guard_rsp_op[port]&&!(d.guard_rsp_corrected&(1u<<port))
                &&bool(d.guard_rsp_error&(1u<<port))==p.error
                &&unpack_bytes<64>(d.guard_rsp_data[port])==decoded_result(i),
                "original native guard tag/op/actual decode not preserved to independent child");
            if (d.guard_rsp_ready&(1u<<port)) {f.guard_done=true; ++guard_returns[port];}
        }

        for (unsigned port=0;port<3;++port) {
            if (!(d.guard_req_valid&(1u<<port))) continue;
            const unsigned i=locate_media([&](unsigned k) {
                return !flights[k].guard&&(!k||flights[k-1].guard_done);
            },"new raw guard offer before prior independently owed terminal");
            const auto& p=deck[i]; auto& f=flights[i];
            need(j&&p.job==unsigned(owner)&&j->published==1&&p.port==port
                &&d.guard_req_beat[port]==p.beat&&d.guard_req_tag[port]==p.tag
                &&d.guard_req_op[port]==unsigned(p.write)
                &&d.guard_req_strobe[port]==(p.write ? ~Quad(0) : 0)
                &&unpack_bytes<64>(d.guard_req_data[port])==(p.write ? metadata(p.job,p.beat-6) : Beat{})
                &&(port!=load||j->service_child==1),
                "actual guard READ/WRITE offer is early or differs from independent metadata/payload deck");
            if (d.guard_req_ready&(1u<<port)) {f.guard=true; ++guards[port];}
        }
        if (d.native_req_valid) {
            const unsigned i=locate_media([&](unsigned k) {
                return flights[k].guard&&!flights[k].native;
            },"unexpected physical-guard native offer or RMW");
            const auto& p=deck[i]; auto& f=flights[i];
            need(d.native_req_beat==p.beat&&bool(d.native_req_write)==p.write
                &&unpack_bytes<64>(d.native_req_data)==(p.write ? metadata(p.job,p.beat-6) : Beat{}),
                "native req no longer exact trusted original request address/direction/data");
            if (d.native_req_ready) {
                f.native=true; f.native_tag=d.native_req_tag;
                native_reads+=unsigned(!p.write); native_writes+=unsigned(p.write);
            }
        }
        for (unsigned lane=0;lane<2;++lane) {
            const unsigned op=d.phy_cmd_op[lane];
            if (!(d.phy_cmd_valid&(1u<<lane))||(op!=phy_rd&&op!=phy_wr)) continue;
            const unsigned i=locate_media([&](unsigned k) {
                return flights[k].native&&!flights[k].phy;
            },"actual PHY CAS appears without genuine accepted native debt");
            const auto& p=deck[i]; auto& f=flights[i];
            const unsigned beat=((unsigned(d.phy_cmd_row[lane])*8+d.phy_cmd_bank[lane])*64
                                +d.phy_cmd_col[lane])*2+lane;
            need(j&&p.job==unsigned(owner)&&p.beat==beat&&p.write==(op==phy_wr)
                &&(!p.write||unpack_bytes<72>(d.phy_cmd_wcode[lane])==encode(metadata(p.job,p.beat-6))),
                "actual encoded physical CAS address/direction/codeword doesn't match independent fixture");
            if (!(d.phy_cmd_ready&(1u<<lane))) continue;
            need(phy_live[lane]<0,"second actual CAS reused an owed physical lane");
            if (p.port==meta)
                need(backing[p.beat-6]==encode(metadata(p.job,p.beat-6))&&media_commits>=2*(1+p.job),
                    "actual metadata read used old/preseeded backing instead of accepted WRITE codeword");
            f.phy=true; f.phy_token=d.phy_cmd_token[lane]; phy_live[lane]=int(i);
            f.outbound=unpack_bytes<72>(d.phy_cmd_wcode[lane]);
            f.due=(i==1||i==8||i==13) ? never : cycles+3;
            phy_reads[lane]+=unsigned(!p.write); phy_writes[lane]+=unsigned(p.write);
        }
    }

    void backend(Job* j) {
        if (d.service_publish_valid)
            need(j&&j->claimed==1&&!j->published&&!d.claim_fire&&!d.result_valid
                &&d.expect_applied&&j->expect_store==1&&d.txbar_lease,
                "descriptor offer must follow genuine CPU CLAIM and stock EXPECT RAM apply");
        if (d.service_publish_fire) {need(d.service_publish_valid,"fake publish fire"); ++j->published;}
        if (d.service_launch_valid) {
            const unsigned base=per_job*unsigned(owner);
            need(j&&j->published==1&&!j->service_child&&flights[base+2].guard_done
                &&flights[base+3].guard_done&&d.service_launch_tag==j->seq
                &&d.service_source_base==source_base[unsigned(owner)]
                &&d.service_payload_base==grant_base[unsigned(owner)]
                &&d.service_payload_end==grant_end[unsigned(owner)],
                "actual CTA child offer escaped two real metadata READs or original full sequence/grant");
        }
        if (d.service_launch_fire) {
            need(d.service_launch_valid&&j&&!j->service_child,"spurious actual CTA child admission");
            ++j->service_child;
        }
        if (d.src_req_valid) {
            need(j&&j->service_child==1&&j->source_reqs<2
                &&d.src_req_size==2&&d.src_req_addr==source_base[unsigned(owner)]+4*j->source_reqs,
                "actual P9 byte reader request not exact ordered 4-byte element from declared source grant");
            if (d.src_req_ready) {
                need(j->source_reqs==j->source_rsps,"byte reader accepted newer element over unpaid current element");
                ++j->source_reqs;
            }
        }
        if (d.src_rsp_valid) {
            need(j&&j->source_rsps<2&&j->source_reqs==j->source_rsps+1&&!d.src_rsp_corrected,
                "actual byte source result missing owned accepted addressed element");
            const unsigned i=j->source_rsps;
            const bool error=(j->status!=0&&i==1);
            const unsigned g=per_job*unsigned(owner)+(i==0 ? 5 : 6);
            need(flights[g].guard_done&&bool(d.src_rsp_error)==error
                &&d.src_rsp_data==(error ? 0 : payload[unsigned(owner)][i]),
                "actual guarded narrow data/error lost proper cross-beat value or later failed media debt");
            if (d.src_rsp_ready) ++j->source_rsps;
        }
        if (d.service_commit_fire) {
            need(j&&j->service_child==1&&j->prefix_write==j->commits+1&&!d.service_commit_error,
                "real P9 DMA commit did not follow independently accepted stock bank write");
            ++j->commits;
        }
        if (d.service_cta_fire) {
            need(j&&j->source_rsps==2&&!j->ctas&&j->commits==j->bytes/4
                &&d.service_cta_tag==j->seq&&d.service_cta_bytes==j->bytes
                &&d.service_cta_outcome==(j->status ? 2 : 0),
                "actual selected P9 notification not sourced by real DMA prefix/end state");
            ++j->ctas;
        }
        if (d.service_agg_valid)
            need(j&&j->ctas==1&&j->commits==j->bytes/4&&!j->agg,
                "actual P9 aggregate offered before its selected receipt and DMA");
        if (d.service_agg_fire) {need(d.service_agg_valid,"fake P9 aggregate fire"); ++j->agg;}
        if (d.service_rsp_valid)
            need(j&&j->service_child==1&&j->ctas==1&&j->agg==1&&!j->service,
                "P41 result did not await genuine P9 aggregate");
        if (d.service_rsp_fire) {
            need(d.service_rsp_valid&&d.txbar_lease&&!d.result_fire&&!d.txbar_offer
                &&d.service_rsp_tag==j->seq&&d.service_rsp_publish_status==0&&d.service_rsp_publish_committed_bytes==128
                &&d.service_rsp_fetch_valid&&!d.service_rsp_fetch_status&&d.service_rsp_fetch_meta_beats==2&&!d.service_rsp_fetch_corrected
                &&d.service_rsp_child_valid&&d.service_rsp_agg_cta_mask==1&&d.service_rsp_agg_notified_mask==1
                &&d.service_rsp_agg_outcome==(j->status?2:0)&&d.service_rsp_agg_status==j->status
                &&!d.service_rsp_agg_codec_status&&d.service_rsp_agg_bytes==j->bytes&&!d.service_rsp_lease_protocol_fault,
                "real P41 terminal passed wrong transport tuple, or skipped the independent P59 posting stage");
            ++j->service;
        }
    }

    void drive_i() {
        d.i_req_ready=!i_pending&&(force_receptive||cycles%5!=1);
        d.i_rsp_valid=0; d.i_rsp_data=0; d.i_rsp_tag=0;
        if (!i_pending) return;
        const auto& r=*i_pending;
        if (cycles<r.due||(r.addr==exit_pc&&!jobs[r.owner].allow_exit)) return;
        d.i_rsp_valid=1; d.i_rsp_tag=r.tag; d.i_rsp_data=r.data;
    }
    void instructions(Job* j) {
        need(bool(d.i_req_fire)==bool(d.i_req_valid&&d.i_req_ready)
            &&bool(d.i_rsp_fire)==bool(d.i_rsp_valid&&d.i_rsp_ready),
             "instruction ledger isn't at the true core AXI-free cache boundary");
        if (held_i_request)
            need(d.i_req_valid&&d.i_req_addr==held_i_addr&&d.i_req_tag==held_i_tag,
                "actual stock instruction request changed under independently held READY");
        held_i_request=d.i_req_valid&&!d.i_req_ready;
        if (held_i_request) {held_i_addr=d.i_req_addr; held_i_tag=d.i_req_tag; ++i_stall;}
        if (d.i_req_valid) {
            need(j&&!d.i_req_write&&d.i_req_strb==15&&d.i_req_attr==0&&(d.i_req_tag&1)==0,
                "actual I offer not plain stock instruction read for the accepted owner");
            const unsigned insn=image_index(d.i_req_addr);
            need(insn<29,"unexpected firmware trap, stray fetch, or bad status branch");
            if (d.i_req_addr==wait_pc)
                need(!j->status&&j->data_status==1&&!j->tx_store&&!j->wakes,
                     "failure or pre-status firmware fetched the success-only WAIT");
            if (d.i_req_addr==local_pc)
                need(!j->status&&j->wakes==1&&j->tx_store==1&&j->wait_store==1,
                     "post-WAIT fetch became eligible before the stock scheduler wake");
            if (insn==fail_i) need(j->status==3&&j->data_status==1&&!j->bar_wait,
                                  "typed-failure branch fetched on non-failure or after WAIT");
        }
        if (d.i_req_fire) {
            need(j&&!i_pending,"unexpected parallel or unbound instruction request");
            i_pending=IRead{unsigned(owner),cycles+3,d.i_req_addr,d.i_req_tag,instruction(d.i_req_addr)};
            ++j->i_reads; ++i_requests;
            if (d.i_req_addr==local_pc) ++j->resume_fetches;
        }
        if (d.i_rsp_fire) {
            need(j&&i_pending&&i_pending->owner==unsigned(owner)&&i_pending->tag==d.i_rsp_tag
                &&i_pending->data==d.i_rsp_data&&instruction(i_pending->addr)==d.i_rsp_data,
                "actual instruction RESPONSE did not echo the original owning tag and immutable program word");
            const unsigned i=image_index(i_pending->addr);
            if (i<image.size()) ++j->pc_hits[i];
            if (i_pending->addr==exit_pc) {
                need(j->acked&&j->allow_exit&&++j->exit_returns==1,
                    "exit instruction reached the actual stock core before accepting the true provider ACK");
            }
            i_pending.reset(); ++j->i_returns; ++i_responses;
        }
    }

    void data_bus(Job* j) {
        need(bool(d.d_req_fire)==bool(d.d_req_valid&&d.d_req_ready)
            &&bool(d.d_rsp_fire)==bool(d.d_rsp_valid&&d.d_rsp_ready),
            "D transfer not taken from actual interface fires");
        need(bool(d.d_req_fire)==bool(d.d_core_req_fire)
            &&bool(d.d_rsp_fire)==bool(d.d_core_rsp_fire)
            &&!((d.d_core_req_fire)&~(d.d_core_req_valid)),
            "D adapter did not preserve true core request/return edges");
        if (d.d_req_valid) {
            need(j&&d.d_req_strb==0xff&&(d.d_req_attr&0xf)==2
                &&((d.d_req_addr==sink_addr&&d.d_req_write&&!d.d_is_mailbox)
                  || (d.d_is_mailbox&&(d.d_req_addr==claim_addr||d.d_req_addr==seq_addr
                     ||d.d_req_addr==status_addr||d.d_req_addr==ack_addr||d.d_req_addr==version_addr))),
                "true stock D offer outside the private uncached LD/SD cells and explicit passive sink");
            if (d.d_req_addr==sink_addr&&!d.sink_ready) {
                need(!d.d_req_fire&&!d.sink_fire&&unpack(d.d_req_data)[0]==j->expected_output,
                    "held actual output SD changed or transferred without sink READY");
                ++j->held_sink;
            }
        }
        if (d.d_rsp_valid) {
            need(j&&d_pending&&d_pending->owner==unsigned(owner)&&d_pending->guard_tag==d.d_rsp_tag
                &&unpack(d.d_rsp_data)==Row{d_pending->value,0,0,0},
                "real tagged mailbox D response changed or did not match independent addressed reference");
            if (!d.d_return_allow) {
                need(!d.d_rsp_fire&&!d.d_core_rsp_fire&&!d.ack_valid&&d_pending->kind==PostedSeq
                    &&!j->data_seq&&!d.result_seq_seen,
                    "held posted sequence response was consumed early or earned seen credit");
                ++j->held_posted;
            }
        }
        if (d.d_rsp_fire) {
            need(d_pending&&j,"true tagged data read response lacked actual read debt");
            const auto x=*d_pending;
            const unsigned lane=lane_of(d.d_core_rsp_fire);
            need(lane==x.lane&&d.d_core_rsp_tag[lane]==x.source_tag,
                "actual D return did not preserve original cache channel/tag across the true arbiter");
            if (x.kind==Version) ++j->version;
            else if (x.kind==EmptySeq) ++j->empty_polls;
            else if (x.kind==PostedSeq) ++j->data_seq;
            else ++j->data_status;
            d_pending.reset(); ++d_returns;
        }
        if (!d.d_req_fire) {
            need(!d.mailbox_bus_fire&&!d.sink_fire&&!d.cpu_claim&&!d.cpu_ack,
                "a private/visible posted store was inferred without a real bus acceptance");
            return;
        }
        need(j,"data acceptance without a true resident CTA");
        const unsigned lane=lane_of(d.d_core_req_fire);
        const Quad tag=d.d_core_req_tag[lane];
        need(d.d_req_tag==((tag<<d.d_select_bits)|lane)&&(tag&1)==0,
            "actual D request lost its original tag, route or normal non-flush identity");
        need(bool(d.mailbox_bus_fire)==bool(d.d_is_mailbox)&&bool(d.sink_fire)!=bool(d.d_is_mailbox),
            "accepted actual D request not exclusively routed to mailbox or passive sink");
        const Quad a=d.d_req_addr;
        if (!d.d_req_write) {
            need(d.d_is_mailbox&&!d_pending&&!d.cpu_claim&&!d.cpu_ack,
                "non-mailbox read, additional D read debt or false CPU action");
            Kind k=Version;
            Quad data=1;
            if (a==version_addr) need(!j->version&&!j->claim_write,"ABI_VERSION not the first genuine firmware LD");
            else if (a==seq_addr) {
                need(j->claim_write==1&&!j->data_status,"real result poll outside correct owner state");
                k=j->posted ? PostedSeq : EmptySeq;
                data=j->posted ? j->seq : 0;
            } else {
                need(a==status_addr&&j->posted&&j->data_seq==1&&!j->data_status,
                    "real firmware status read arrived before accepting exact result sequence data");
                k=PostedStatus; data=(Quad(j->status)<<32)|j->bytes;
            }
            d_pending=DRead{unsigned(owner),lane,d.d_req_tag,tag,data,k}; ++d_reads;
            return;
        }

        ++d_writes;
        const Quad value=unpack(d.d_req_data)[0];
        if (a==claim_addr) {
            need(j->version==1&&!j->claim_write&&value==j->seq&&d.cpu_claim&&!d.cpu_ack,
                "owned CLAIM was not actual MSCRATCH sequence written by stock RV64 SD");
            ++j->claim_write;
        } else if (a==sink_addr) {
            need(j->posted&&j->data_seq==1&&j->data_status==1&&!j->output
                &&value==j->expected_output&&!d.cpu_claim&&!d.cpu_ack
                &&(j->status==0 ? (j->local_requests==1&&j->local_returns==1&&j->wakes==1&&j->wait_store==1)
                                : (!j->local_requests&&!j->local_returns&&!j->bar_wait&&!j->wakes&&d.txbar_quarantined)),
                "actual firmware sink value disagrees with LMEM success vs typed failure branch");
            ++j->output; ++external_stores;
        } else {
            need(a==ack_addr&&j->output==1&&j->data_seq==1&&j->data_status==1
                &&d.result_seq_seen&&d.result_status_seen&&!d.cpu_claim&&!d.ack_valid,
                "actual core ACK SD was early or did not follow the two accepted typed LD returns");
            need(value==j->seq&&!j->right_ack&&d.cpu_ack,
                "real matching CPU ACK did not satisfy the exact result-bearing owner");
            ++j->right_ack;
        }
    }

    void local_bus(Job* j) {
        if (d.local_req_valid) {
            constexpr unsigned stock_base_word_low=(stock_lmem_base>>3)&0xffff;
            need(j&&j->status==0&&j->posted&&j->data_status==1&&j->prefix_write==j->bytes/4&&j->commits==j->bytes/4
                &&j->wait_store==1&&j->tx_store==1&&j->wakes==1&&j->resume_fetches==1
                &&!j->local_requests&&!d.local_req_write&&d.local_req_mask==1
                &&d.local_req_word[0]==stock_base_word_low&&d.local_req_strb[0]==0xff,
                "unexpected stock LMEM LSU offer: failure must not read, success must use only CTA0 base and lane0");
            if (d.local_req_ready) {local_tag=d.local_req_tag; ++j->local_requests;}
        }
        if (d.local_rsp_valid) {
            need(j&&j->status==0&&j->local_requests==1&&!j->local_returns&&local_tag
                &&d.local_rsp_tag==*local_tag&&d.local_rsp_mask==1&&d.local_rsp_data[0]==good,
                "actual stock LMEM LSU result lacked original tag/lane or exact DMA payload");
            if (d.local_rsp_ready) {local_tag.reset(); ++j->local_returns;}
        }
    }

    void dma_bus(Job* j) {
        const bool probe=d.dma_valid&&d.dma_ready;
        need(bool(d.bank_fire)==bool(probe||d.service_bank_fire)&&!(probe&&d.service_bank_fire),
            "actual stock SRAM bank row doesn't match exclusive service/probe port acceptance");
        if (d.service_bank_fire) {
            need(j&&j->service_child==1&&!j->posted&&j->prefix_write<j->bytes/4
                &&j->source_rsps>j->prefix_write&&d.bank_write&&d.bank_row==0&&d.bank_wmask==1,
                "real P9 DMA outside proven bank/prefix owner or after terminal");
            const unsigned k=j->prefix_write, shift=32*k;
            need(d.bank_strb==(0x0fu<<(4*k))
                &&Word(unpack(d.bank_data)[0]>>shift)==payload[unsigned(owner)][k],
                "actual selected SRAM row strobe/data lost cross-beat little-endian element");
            ++j->prefix_write; ++bank_writes; ++selected_bank_writes;
        } else if (probe) {
            need(!j&&dma_offer&&d.bank_row==0&&bool(d.bank_write)==dma_offer->write,
                 "independent pre/post probe attempted to consume an actual service-owned DMA row");
            const auto x=*dma_offer;
            if (x.write) {
                need(!starts&&d.bank_wmask==15&&d.bank_strb==0xffffffffu
                    &&x.strb==0xffffffffu&&unpack(d.bank_data)==seed&&x.payload==seed,
                    "initial independent true stock SRAM seed had wrong physical byte lanes/data");
                ++dma_writes; ++bank_writes; selected_bank_writes+=4;
            } else {
                need(outer_results==2&&!d.bank_wmask&&!dma_rtag,
                    "stock readback before real two owner receipts or counterfeit SRAM write");
                dma_rtag=x.tag; ++dma_reads; ++bank_reads;
            }
            dma_offer.reset();
        } else need(!d.bank_wmask,"unexpected actual physical SRAM write outside admitted P9 or test seed");
        if (d.dma_rsp_valid) {
            need(!j&&outer_results==2&&dma_rtag&&d.dma_rsp_tag==*dma_rtag&&unpack(d.dma_rsp_data)==final_row,
                "real tagged stock SRAM readback did not preserve error prefix/prior high4 and other banks");
            if (d.dma_rsp_ready) {dma_rtag.reset(); ++dma_returns;}
        }
    }

    void job_edges(Job* j) {
        if (d.claim_valid)
            need(j&&j->claim_write==1&&!j->claimed&&d.claim_seq==j->seq&&!d.result_valid,
                "actual provider claim did not follow correct RV64 posted CLAIM");
        if (d.claim_fire) {
            need(j&&j->claim_write==1&&!j->claimed,"duplication of actual firmware claim");
            ++j->claimed;
        }
        if (d.result_valid)
            need(j&&j->claimed==1&&!j->posted&&j->service==1&&!d.service_rsp_fire
                &&d.result_transport&&j->arrive_store==1&&d.result_seq==j->seq&&d.result_status==j->status&&d.result_bytes==j->bytes,
                "real mailbox result did not consume owned P41 transfer/diagnostics exactly");
        if (d.result_fire) ++j->posted;
        if (d.ack_valid) {
            need(j&&j->right_ack==1&&!j->acked&&d.ack_seq==j->seq
                &&d.ack_status==j->status&&d.ack_bytes==j->bytes&&(!d.ack_ready||d.program_ack_allow),
                "ACK appeared for wrong sequence or held typed result identity changed");
            if (!d.ack_ready) ++j->held_ack;
        }
        need(bool(d.claim_fire)==bool(d.claim_valid&&d.claim_ready)
            &&bool(d.result_fire)==bool(d.result_ready&&d.result_valid)
            &&bool(d.ack_fire)==bool(d.ack_ready&&d.ack_valid),
            "actual CPU mailbox ready/valid taps and accepted ownership edge disagree");
        if (d.ack_fire) {
            need(j&&j->right_ack==1&&!j->acked&&!d.owner_drain_eligible&&!d.release_fire
                &&d.core_busy&&i_pending&&i_pending->addr==exit_pc,
                "test did not accept exact matching ACK under still owed real old stock instruction");
            ++j->acked;
        }
        if (j&&j->acked&&!j->allow_exit) {
            need(i_pending&&i_pending->addr==exit_pc&&d.core_busy&&!d.i_rsp_fire
                &&!d.owner_drain_eligible&&!d.release_fire&&!d.rsp_valid&&!d.launch_start_fire,
                "correct ACK alone retired real old lease ahead of unfinished stock CPU execution");
            ++j->held_exit_after_ack;
        }
        if (d.owner_drain_eligible) {
            need(j&&j->acked==1&&j->exit_returns==1&&j->busy_clocks
                &&!d.core_busy&&!d.lsu_busy&&!d.kmu_busy&&!d.scheduler_active
                &&!i_pending&&!d_pending&&!local_tag&&!d.i_req_valid&&!d.i_rsp_valid&&!d.d_req_valid
                &&!d.d_rsp_valid&&!d.local_req_valid&&!d.local_rsp_valid,
                "stock CPU/LSU/cache evidence was not truly quiet for typed owner drain");
        }
        if (d.owner_drain_fire) {
            need(j&&!j->drain_tokens&&j->acked==1&&j->exit_returns==1
                 &&d.owner_drain_eligible&&d.owner_drain_allow&&!d.owner_drain_certified&&!d.lease_owner_drained
                 &&!d.release_fire&&!d.rsp_valid&&d.mailbox_lease_active,
                 "typed external drain credit bypassed the actual owning resident/drained lane");
            ++j->drain_tokens;
        }
        if (d.release_fire) {
            need(j&&j->acked==1&&j->exit_returns==1&&j->drain_tokens==1&&d.owner_drain_certified&&!d.lease_owner_drained&&!j->released
                &&d.mailbox_lease_active&&!d.rsp_valid&&!d.launch_start_fire&&!d.core_launch_fire&&!d.kmu_valid,
                "real nested lease did not require stock execution drain and separate earn");
            ++j->released; ++releases;
            if (releases==1) first_release_cycle=cycles;
        }
        if (d.rsp_valid) {
            need(j&&j->released==1&&j->agg==1&&j->service==1&&j->posted==1&&!j->outer
                &&!d.mailbox_lease_active&&d.lease_active&&d.lease_claimed&&d.lease_program_acked
                &&d.rsp_seq==j->seq&&d.rsp_status==j->status&&d.rsp_bytes==j->bytes
                &&d.rsp_transport_valid&&d.txbar_lease&&d.txbar_epoch==j->seq
                &&bool(d.txbar_quarantined)==bool(j->status)&&bool(d.wrapper_quarantined)==bool(j->status)
                &&d.lease_owner_drained&&!d.product_bind_ready
                &&d.rsp_publish_status==0&&d.rsp_publish_committed_bytes==128
                &&d.rsp_fetch_valid&&!d.rsp_fetch_status&&d.rsp_fetch_meta_beats==2&&!d.rsp_fetch_corrected
                &&d.rsp_child_valid&&d.rsp_agg_cta_mask==1&&d.rsp_agg_notified_mask==1
                &&d.rsp_agg_outcome==(j->status ? 2 : 0)&&d.rsp_agg_status==j->status
                &&!d.rsp_agg_codec_status&&d.rsp_agg_bytes==j->bytes&&!d.rsp_lease_protocol_fault
                &&d.rsp_cta_valid&&d.rsp_cta_outcome==(j->status ? 2 : 0)&&d.rsp_cta_bytes==j->bytes,
                "held external original receipt disagrees with actual two-WR/two-RD metadata, P9, CPU, or drain");
            need(!d.launch_start_fire&&!d.core_launch_fire&&!d.kmu_valid,
                "same-edge refill before accepted public lease completion");
            if (!d.rsp_ready) ++j->held_outer;
            else {
                ++j->outer; ++outer_results;
                if (outer_results==1) first_outer_cycle=cycles;
                owner=-1;
            }
        }
    }

    void barrier(Job* j) {
        need(!d.legacy_txbar_valid&&!d.legacy_txbar_ready,
             "fixture unexpectedly touched the disconnected stock legacy notification path");
        if (d.stock_bar_fire) {
            need(j&&d.stock_bar_slot==slot&&d.stock_bar_wid==0&&d.txbar_lease&&d.txbar_epoch==j->seq
                 &&d.scheduler_active==warp_bit,"stock architectural BAR did not use the one local reserved owner");
            const unsigned phase=unsigned(owner);
            if(d.stock_bar_expect) {
                need(j->pc_hits[expect_i]==1&&j->claim_write==1&&!j->bar_expect&&!j->bar_arrive
                     &&!d.stock_bar_arrive&&d.stock_bar_size_m1==0&&d.stock_bar_phase
                     &&d.stock_bar_rsp_valid&&d.stock_bar_rsp_phase==phase,
                     "firmware EXPECT(1) did not register one real transaction on the old phase");
                ++j->bar_expect;
            } else if (d.stock_bar_arrive) {
                need(j->pc_hits[arrive_i]==1&&j->expect_store==1&&!j->bar_arrive&&d.expect_applied
                     &&d.stock_bar_size_m1==0&&d.stock_bar_phase&&d.stock_bar_rsp_valid&&d.stock_bar_rsp_phase==phase,
                     "actual ARRIVE(1) skipped applied EXPECT or did not return the true old phase");
                ++j->bar_arrive;
            } else {
                need(d.stock_bar_wait&&!j->status&&j->pc_hits[wait_i]==1&&j->data_status==1&&j->posted==1
                     &&j->arrive_store==1&&!j->bar_wait&&!j->tx_fire
                     &&!d.stock_bar_rsp_valid&&d.stock_bar_phase==phase
                     &&d.scheduler_stalled==warp_bit,"only success may issue a stalling same-owner/phase WAIT");
                ++j->bar_wait;
            }
        }
        if (d.stock_store_valid) {
            need(j&&d.stock_store_slot==slot&&d.stock_old_phase==unsigned(owner),
                 "real stock local barrier RAM changed wrong slot or old generation");
            if (d.stock_store_event&&d.stock_store_direction) {
                need(j->bar_expect==1&&!j->expect_store&&d.stock_old_debt==0&&d.stock_new_debt==1
                     &&!d.stock_old_waiters&&!d.stock_new_waiters&&d.stock_new_phase==d.stock_old_phase,
                     "real stock EXPECT did not add exactly one debt without early wake");
                ++j->expect_store;
            } else if(d.stock_store_arrive) {
                need(j->expect_store==1&&j->bar_arrive==1&&!j->arrive_store
                     &&d.stock_old_debt==1&&d.stock_new_debt==1&&!d.stock_old_waiters&&!d.stock_new_waiters
                     &&d.stock_new_phase==d.stock_old_phase,"stock ARRIVE prematurely spent pending DMA event");
                ++j->arrive_store;
            } else if(!d.stock_store_event) {
                need(!j->status&&j->bar_wait==1&&!j->wait_store&&d.stock_old_debt==1&&d.stock_new_debt==1
                     &&!d.stock_old_waiters&&d.stock_new_waiters==warp_bit&&d.stock_new_phase==d.stock_old_phase,
                     "real same-phase WAIT did not install the stock scheduler's sole waiter");
                ++j->wait_store;
            } else {
                need(!j->status&&j->tx_fire==1&&j->wait_store==1&&!j->tx_store
                     &&d.stock_old_debt==1&&d.stock_new_debt==0&&d.stock_old_waiters==warp_bit&&!d.stock_new_waiters
                     &&d.stock_new_phase!=d.stock_old_phase,"real TXBAR did not decrement and flip exactly the waiting slot");
                ++j->tx_store;
            }
        }
        if (d.txbar_offer)
            need(j&&!j->status&&!j->tx_fire&&j->wait_store==1&&j->posted==1&&j->held_warp>=hold
                 &&d.txbar_slot==slot&&d.txbar_done,"TXBAR offered outside paid true P41 success/stalled stock WAIT");
        if (d.txbar_fire) ++j->tx_fire;
        if (d.stock_unlock) {
            need(j&&!j->status&&j->tx_store==1&&j->tx_fire==1&&!j->wakes
                 &&d.stock_unlock_mask==warp_bit&&d.scheduler_active==warp_bit
                 &&d.scheduler_stalled==warp_bit,"stock scheduler saw early, duplicate or foreign wake");
            ++j->wakes;
        }
    }

    void tick() {
        need(cycles<watchdog,"global bounded actual RV64 test watchdog");
        d.clk=0;
        drive_i(); drive_phy();
        d.eval();
        const bool started=d.launch_start_fire;
        if (!d.reset) {
            Job* const j=owner>=0 ? &jobs[unsigned(owner)] : nullptr;
            need(!d.provider_protocol_fault&&!d.service_protocol_fault&&!d.guard_protocol_fault
                &&!d.phy_protocol_fault&&!d.refresh_overdue,"unexpected guarded backend/scheduled media diagnostic");
            need(!d.dcr_rsp_valid&&!d.dxa_req_valid&&!d.gbar_req_valid,
                "fixture accidentally invoked an unmodeled DCR response, stock DXA engine, or global barrier");
            need(!d.protocol_fault&&!d.bridge_fault,
                "real mailbox or reserved local barrier reported an unexpected protocol fault");
            need(bool(d.bridge_bind_fire)==bool(d.core_launch_fire),
                 "reserved slot lease was not the exact real KMU/Core start edge");
            if(j) {
                const bool bridge_live=j->admitted!=0;
                need(bool(d.txbar_lease)==bridge_live&&d.txbar_epoch==(bridge_live?j->seq:0)
                    &&(!bridge_live||d.txbar_phase==unsigned(owner))
                    &&bool(d.txbar_quarantined)==bool(j->status&&j->service),
                    "full P59 lease/phase or quarantine changed outside its real owner/transport lifetimes");
            } else if(outer_results==2)
                need(d.lease_active&&d.lease_seq==jobs[1].seq&&d.lease_owner_drained&&d.wrapper_quarantined
                     &&d.txbar_lease&&d.txbar_epoch==jobs[1].seq&&d.txbar_quarantined&&!d.launch_ready,
                     "firmware drain or host transfer improperly canceled/retagged failed pending event");
            barrier(j);
            need(bool(d.i_debt)==bool(i_pending)&&bool(d.d_debt)==bool(d_pending),
                "trusted binder debt did not match actual independent accepted I/D scoreboards");
            if(j)
                need(d.lease_active&&d.lease_seq==j->seq&&bool(d.lease_admitted)==bool(j->admitted)
                    &&bool(d.owner_drain_certified)==bool(j->drain_tokens)&&bool(d.lease_owner_drained)==bool(j->released),
                    "actual product lease phase/identity changed outside the typed host/admission/drain edges");
            else if(outer_results==1 && d.lease_active) {
                need(d.lease_seq==jobs[0].seq&&d.lease_admitted&&d.lease_owner_drained
                     &&!d.product_bind_ready&&!d.launch_ready&&!d.rsp_valid&&!d.mailbox_lease_active,
                     "old success lease escaped the distinct real post-host barrier reclaim");
                ++post_host_reclaim;
            } else if(outer_results<2)
                need(!d.lease_active&&!d.lease_admitted,
                     "product retained an unowned lease outside reclaim or final quarantine");
            if (j) {
                need(!d.launch_ready&&!d.product_bind_ready&&!started,
                    "new command accepted before old actual ACK and separate host receipt");
                if(d.bind_payload_scramble) ++j->scrambled_grant;
                // P53 clears its prior returned-word diagnostics only on
                // actual stock admission, not on the wrapper's earlier host bind.
                if(j->admitted)
                    need(bool(d.result_seq_seen)==bool(j->data_seq)&&bool(d.result_status_seen)==bool(j->data_status),
                         "result seen witnesses were not the current accepted returned words");
                need(bool(d.lease_claimed)==bool(j->claimed)&&bool(d.lease_program_acked)==bool(j->acked)
                    &&bool(d.mailbox_lease_active)==bool(j->admitted&&!j->released),
                    "nested mailbox/outer entitlement was inferred rather than paid by actual owner edges");
                if (d.core_busy) ++j->busy_clocks;
                if (d.launch_valid) ++queued_launch_hold;
            } else need(!d.claim_valid&&!d.result_ready&&!d.ack_valid&&!d.owner_drain_fire&&!d.rsp_valid,
                       "unowned CPU-side mailbox presentation");
            if (started) {
                need(!j&&starts==binds&&starts<jobs.size()&&d.launch_seq==jobs[starts].seq
                    &&!d.kmu_valid&&!d.core_busy&&!d.lsu_busy&&!d.kmu_busy
                    &&(starts==0 || (releases==1&&outer_results==1&&cycles>first_outer_cycle&&first_outer_cycle>first_release_cycle)),
                    "new stock start not serialization-safe or didn't read correct queued port");
                if (starts==1) next_start_cycle=cycles;
                owner=int(starts);
                ++jobs[starts].host_bound;
                ++starts;
            }
            if(d.kmu_start_fire) {
                need(j&&j->host_bound==1&&!j->kmu_starts&&!j->admitted&&!started
                     &&j->held_pre_kmu>=hold&&!d.kmu_busy&&!d.kmu_valid&&!d.mailbox_lease_active,
                     "actual KMU started without separately captured trusted host grant");
                ++j->kmu_starts;
            }
            need(bool(d.core_launch_fire)==bool(d.bind_fire),
                "mailbox bind was not the exact true stock KMU/Core launch acceptance");
            if (d.core_launch_fire) {
                need(j&&binds<jobs.size()&&j==&jobs[binds]&&!started&&starts==binds+1
                    &&j->host_bound==1&&j->kmu_starts==1&&!j->admitted&&d.kmu_valid&&d.kmu_single&&d.kmu_eop&&d.kmu_pc==pc&&d.kmu_entry==pc
                    &&d.kmu_param==jobs[binds].seq&&d.kmu_lmem_size==0x4000&&d.kmu_context==binds+1,
                    "actual accepted stock KMU geometry/DCR record/owner differs from programmed configuration");
                ++j->admitted; ++binds;
            }
            instructions(j);
            data_bus(j);             // Read values sample pre-edge provider state.
            local_bus(j);
            hbm(j);
            dma_bus(j);
            backend(j);
            job_edges(j);
        }
        d.clk=1; d.eval(); ++cycles;
        if (started) d.launch_valid=0;
    }

    void dcr(unsigned a,Word value) {
        d.dcr_valid=1; d.dcr_addr=a; d.dcr_data=value;
        tick(); ++dcr_stages; d.dcr_valid=0;
    }
    void program_seq(Word seq) {
        dcr(0x014,seq); dcr(0x015,0);
    }
    void program() {
        dcr(0x010,Word(pc)); dcr(0x011,0); dcr(0x012,Word(pc)); dcr(0x013,0);
        program_seq(jobs[0].seq);
        for (unsigned a=0x016;a<=0x01b;++a) dcr(a,1);
        dcr(0x01c,0x4000); dcr(0x01d,1);
        dcr(0x01e,4); dcr(0x01f,0); dcr(0x020,0);
        for (unsigned a=0x021;a<=0x023;++a) dcr(a,1);
        tick(); tick(); // settle stock registered cluster size/footprint before start
    }
    void drive_dma(bool w,unsigned tag,unsigned strb,const Row& r) {
        need(!dma_offer&&!dma_rtag,"driver tried to replace a live real DMA transaction");
        dma_offer=Dma{w,tag,strb,r};
        d.dma_valid=1; d.dma_write=w; d.dma_row=0; d.dma_tag=tag;
        d.dma_strb=strb; pack(d.dma_data,r);
        until([&] {return !dma_offer;},"actual direct stock LMEM DMA bank acceptance missing");
        d.dma_valid=0;
    }
    void offer_launch(unsigned j) {
        need(!d.launch_valid,"driver tried to replace queued trusted start");
        d.launch_seq=jobs[j].seq; d.launch_phase=j; d.bind_payload_scramble=0;
        d.launch_source_base=source_base[j]; d.launch_payload_base=grant_base[j]; d.launch_payload_end=grant_end[j];
        d.launch_valid=1;
    }

    void run_job(unsigned id) {
        auto& j=jobs[id];
        d.sink_ready=0;
        d.kmu_start_allow=0;
        d.owner_drain_allow=0;
        until([&] {return j.host_bound==1;},"reusable service did not consume real trusted descriptor bind");
        // Wavefront input and the software leaf only see a genuine KMU after
        // the already accepted host grant is deliberately no longer on the pin.
        d.bind_payload_scramble=1;
        for(unsigned n=0;n<hold;++n) {
            tick();
            need(d.lease_active&&d.lease_seq==j.seq&&!d.lease_admitted&&!d.product_bind_ready
                 &&!d.kmu_valid&&!d.kmu_busy&&!d.kmu_start_fire&&!d.core_launch_fire
                 &&!d.txbar_lease&&!d.mailbox_lease_active&&!d.i_req_valid&&!d.d_req_valid
                 &&!d.service_publish_valid&&!d.rsp_valid,
                 "pending trusted host grant admitted or published before any real KMU");
            ++j.held_pre_kmu;
        }
        d.kmu_start_allow=1;
        until([&] {return j.admitted==1;},"stock KMU did not dispatch real single CTA and full sequence");
        d.kmu_start_allow=0;
        const unsigned upper=per_job*id+1;
        until([&] {return owed_phy(upper)&&j.empty_polls>0;},
            "no actual upper metadata WR hold with live CPU polling not-posted state");
        for (unsigned n=0;n<hold;++n) tick();
        need(j.claimed==1&&j.held_upper>=hold&&!j.service_child&&!j.posted&&!j.prefix_write,
            "fixture did not overlap genuine accepted claim and old still owed upper physical metadata WR");
        open_media(upper);
        if (id==1) {
            until([&] {return owed_phy(13)&&j.commits==1;},
                "real failing second element PHY token with exactly one previous stock commit absent");
            for (unsigned n=0;n<hold;++n) tick();
            need(j.held_failure>=hold&&j.prefix_write==1&&!j.posted,
                "separately genuine physical media-failure debt not held after the real prefix");
            open_media(13);
        }
        until([&] {return j.posted==1;},"actual P41 owned result did not post through real mailbox");
        until([&] {return d_pending&&d_pending->kind==PostedSeq;},
            "actual stock LSU never requested result-bearing sequence word");
        d.d_return_allow=0;
        for (unsigned n=0;n<hold;++n) tick();
        need(j.held_posted>=hold&&j.data_seq==0&&d.d_rsp_valid&&!d.d_rsp_ready,
            "result-bearing actual D response was not held at the real interface");
        d.d_return_allow=1;
        if (id==0) {
            force_receptive=true;
            d.sink_ready=1;
            until([&] {return j.wait_store==1&&!i_pending&&d.scheduler_stalled==warp_bit;},
                  "real unmodified scheduler never stalled at decoded success WAIT");
            for (unsigned n=0;n<hold;++n) {
                need(j.data_status==1&&j.bar_wait==1&&j.wait_store==1&&d.wait_applied
                    &&d.scheduler_active==warp_bit&&d.scheduler_stalled==warp_bit&&d.core_busy
                    &&d.i_req_ready&&d.mailbox_receptive&&d.sink_ready
                    &&!i_pending&&!d_pending&&!d.i_req_valid&&!d.i_rsp_valid&&!d.d_req_valid&&!d.d_rsp_valid
                    &&!d.local_req_valid&&!d.local_rsp_valid&&!d.stock_unlock&&!d.txbar_offer&&!j.wakes,
                    "success WAIT was not a real scheduler interlock on an otherwise receptive machine");
                ++j.held_warp;
                tick();
            }
            d.sink_ready=0;
            force_receptive=false;
            d.txbar_allow=1;
            until([&] {return j.wakes==1;}, "no genuine P59 completion through the stock scheduler wake");
            d.txbar_allow=0;
        } else {
            // A real failure must not produce a decrement even with permit high.
            d.txbar_allow=1;
        }
        until([&] {return d.d_req_valid&&d.d_req_addr==sink_addr;},
            "proper success/failure firmware branch did not make actual posted output store");
        for (unsigned n=0;n<hold;++n) tick();
        need(!j.output&&j.held_sink>=hold,"actual posted output store was not held before sink acceptance");
        d.sink_ready=1;

        until([&] {return d.ack_valid&&i_pending&&i_pending->addr==exit_pc;},
            "true right ACK and separately owed real stock exit fetch didn't arrive");
        if (id==0) {
            program_seq(jobs[1].seq);
            offer_launch(1);
        }
        for (unsigned n=0;n<hold;++n) tick();
        need(j.output==1&&j.right_ack==1&&!j.acked&&j.held_ack>=hold
            &&d.lease_active&&!d.owner_drain_eligible&&i_pending&&i_pending->addr==exit_pc&&!d.rsp_valid,
            "correct provider ACK and independent real stock instruction debt weren't both actually held");
        d.program_ack_allow=1;
        until([&] {return j.acked==1;},"true correct provider ACK did not accept");
        d.program_ack_allow=0;
        for (unsigned n=0;n<hold;++n) tick();
        need(!j.released&&j.held_exit_after_ack>=hold&&!j.exit_returns&&d.lease_active,
            "real ACK alone discharged still-resident stock execution");
        j.allow_exit=true;
        until([&] {return d.owner_drain_eligible;},"real program exit and debited CPU/LSU/I/D never reached true idle");
        // Hold authorization after the actual old machine is genuinely
        // quiet; no result or lease release may be inferred from silence.
        for(unsigned n=0;n<hold;++n) {
            need(j.acked==1&&j.exit_returns==1&&d.owner_drain_eligible&&!d.owner_drain_fire
                 &&!d.lease_owner_drained&&!d.release_fire&&!d.rsp_valid&&d.mailbox_lease_active
                 &&d.txbar_lease&&d.lease_active&&!d.product_bind_ready
                 &&!d.core_busy&&!d.lsu_busy&&!d.kmu_busy&&!d.i_req_valid&&!d.d_req_valid,
                 "true silence retired owned grants without accepted explicit matching drain");
            ++j.held_drain_credit;
            tick();
        }
        d.owner_drain_allow=1;
        until([&] {return j.drain_tokens==1;},"accepted owner drain token did not follow actual owner retirement");
        d.owner_drain_allow=0;
        until([&] {return j.released==1&&d.rsp_valid;},"actual P53 release then independently held external terminal missing");
        for (unsigned n=0;n<hold;++n) tick();
        need(j.held_outer>=hold&&!j.outer&&!d.mailbox_lease_active&&d.lease_active
            &&(!id ? d.launch_valid : true)&&!d.launch_ready&&!d.kmu_valid,
            "outer entitlement did not retain allocations after genuine nested mailbox was already idle");
        d.rsp_ready=1;
        until([&] {return j.outer==1;},"actual held external receipt did not accept");
        d.rsp_ready=0;
        need(j.exit_returns==1&&j.host_bound==1&&j.kmu_starts==1&&j.admitted==1&&j.version==1&&j.empty_polls>0
            &&j.held_pre_kmu>=hold&&j.scrambled_grant>=hold&&j.held_drain_credit>=hold&&j.drain_tokens==1
            &&j.data_seq==1&&j.data_status==1&&j.output==1&&j.i_reads==j.i_returns
            &&j.pc_hits[0]==1&&j.pc_hits[2]==1&&j.pc_hits[8]==1&&j.pc_hits[15]>1&&j.pc_hits[17]==1
            &&j.pc_hits[expect_i]==1&&j.pc_hits[arrive_i]==1&&j.pc_hits[ack_i]==1&&j.pc_hits[exit_i]==1
            &&j.claimed==1&&j.published==1&&j.service_child==1&&j.ctas==1&&j.agg==1&&j.service==1
            &&j.prefix_write==j.bytes/4&&j.commits==j.bytes/4&&j.source_reqs==2&&j.source_rsps==2
            &&j.bar_expect==1&&j.bar_arrive==1&&j.expect_store==1&&j.arrive_store==1
            &&(j.status==0 ? j.local_requests==1&&j.local_returns==1&&j.pc_hits[wait_i]==1&&j.pc_hits[local_i]==1
                             &&!j.pc_hits[fail_i]&&j.bar_wait==1&&j.wait_store==1&&j.wakes==1
                             &&j.tx_fire==1&&j.tx_store==1&&j.resume_fetches==1&&j.held_warp>=hold
                           : !j.local_requests&&!j.local_returns&&!j.pc_hits[wait_i]&&!j.pc_hits[local_i]
                             &&j.pc_hits[fail_i]==1&&!j.bar_wait&&!j.wait_store&&!j.wakes
                             &&!j.tx_fire&&!j.tx_store&&!j.resume_fetches&&d.txbar_quarantined),
            "real CPU branch/WAIT/scheduler/guarded service ownership evidence did not close exactly");
        d.txbar_allow=0;
    }

public:
    void run() {
        d.clk=0; d.reset=1;
        d.dcr_valid=0; d.dcr_addr=0; d.dcr_data=0; d.launch_valid=0; d.launch_seq=0;
        d.launch_source_base=0; d.launch_payload_base=0; d.launch_payload_end=0;
        d.txbar_allow=0; d.launch_phase=0; d.kmu_start_allow=0;
        d.bind_payload_scramble=0; d.owner_drain_allow=0;
        d.program_ack_allow=0; d.rsp_ready=0;
        d.i_req_ready=0; d.i_rsp_valid=0; d.i_rsp_tag=0; d.i_rsp_data=0;
        d.d_return_allow=1; d.sink_ready=0; d.dma_valid=0; d.dma_write=0; d.dma_rsp_ready=0;
        d.dma_row=0; d.dma_tag=0; d.dma_strb=0; pack(d.dma_data,Row{});
        initialize_media();
        for (unsigned n=0;n<6;++n) tick();
        d.reset=0; tick();
        need(d.d_ports>=1&&d.d_ports<=8&&(1u<<d.d_select_bits)>=d.d_ports
            &&(d.d_word_bytes==8||d.d_word_bytes==16||d.d_word_bytes==32),
            "not the intended stock data-cache/LMEM tag geometry");
        drive_dma(true,0,0xffffffffu,seed);
        program();
        offer_launch(0);
        run_job(0);
        run_job(1);

        drive_dma(false,2,0,Row{});
        until([&] {return bool(d.dma_rsp_valid);},"true stock DMA verification readback never appeared");
        for (unsigned n=0;n<hold;++n) tick();
        d.dma_rsp_ready=1;
        until([&] {return dma_returns==1;},"true tag-matched held DMA verification result never accepted");
        d.dma_rsp_ready=0;
        for (unsigned n=0;n<hold;++n) {
            tick();
            need(!d.core_busy&&!d.lsu_busy&&!d.kmu_busy&&!d.kmu_valid
                &&!d.i_req_valid&&!d.d_req_valid&&!d.i_rsp_valid&&!d.d_rsp_valid
                &&!d.dma_rsp_valid&&!d.bank_fire&&!d.claim_valid&&!d.ack_valid&&!d.rsp_valid
                &&!d.guard_req_valid&&!d.native_req_valid&&!d.txbar_offer&&!d.stock_unlock
                &&d.txbar_quarantined&&d.txbar_epoch==jobs[1].seq,
                "failed quarantine did not remain after actual CPU/cache/LMEM drain");
            ++post_release_quiet;
        }
        // Fresh request must remain held while the failed physical debt is quarantined.
        // Do not reset a live contract or inject a fake barrier completion.
        d.launch_valid=1; d.launch_seq=0x30001; d.launch_phase=1; d.txbar_allow=1;
        for(unsigned n=0;n<hold;++n) {
            tick();
            need(!d.launch_ready&&!d.launch_start_fire&&!d.core_launch_fire&&!d.kmu_valid
                 &&!d.txbar_offer&&!d.stock_unlock&&d.txbar_lease&&d.txbar_quarantined&&d.wrapper_quarantined
                 &&!d.product_bind_ready,
                 "quarantined unresolved stock event allowed a new CTA or a synthetic wake");
            ++quarantined_refill;
        }
        d.launch_valid=0; d.txbar_allow=0;
        need(starts==2&&binds==2&&releases==2&&outer_results==2&&dcr_stages==22
            &&i_requests==i_responses&&i_stall>0&&d_reads==d_returns
            &&d_reads==6+jobs[0].empty_polls+jobs[1].empty_polls&&d_writes==6
            &&dma_writes==1&&dma_reads==1&&dma_returns==1
            &&bank_writes==4&&bank_reads==1&&selected_bank_writes==7&&external_stores==2
            &&queued_launch_hold>=3*hold&&next_start_cycle>first_outer_cycle
            &&post_release_quiet==hold&&quarantined_refill==hold&&post_host_reclaim!=0,
            "two real owners, stock execution hold, and independent final SRAM readback did not close exactly");
        need(guards==std::array<unsigned,3>{4,4,6}&&guard_returns==guards
            &&native_reads==10&&native_writes==4&&native_returns==14
            &&phy_reads==std::array<unsigned,2>{5,5}&&phy_writes==std::array<unsigned,2>{2,2}
            &&phy_returns==std::array<unsigned,2>{7,7}&&phy_errors==1&&media_commits==4
            &&backing[0]==encode(metadata(1,0))&&backing[1]==encode(metadata(1,1))
            &&phy_live==std::array<int,2>{-1,-1},
            "private guarded store/descriptor/payload native and physical ledgers not exactly closed");
        for (const auto& f:flights)
            need(f.guard&&f.native&&f.phy&&f.phy_done&&f.native_done&&f.guard_done,
                "real complete physical ownership chain missing for a prescribed read or write");

        d.final();
        std::cout<<"PASS dxa_v2_rv64_guarded_txbar_service checks="<<checks<<" cycles="<<cycles
            <<" dcr_stages="<<dcr_stages<<" starts="<<starts<<" binds="<<binds
            <<" inner_releases="<<releases<<" outer_results="<<outer_results
            <<" i_reads="<<i_requests<<" i_returns="<<i_responses<<" i_stalls="<<i_stall
            <<" d_reads="<<d_reads<<" d_returns="<<d_returns<<" d_writes="<<d_writes
            <<" p0_writes="<<guards[0]<<" p1_reads="<<guards[1]<<" p2_reads="<<guards[2]
            <<" native_reads="<<native_reads<<" native_writes="<<native_writes<<" native_returns="<<native_returns
            <<" phy_reads="<<phy_reads[0]+phy_reads[1]<<" phy_writes="<<phy_writes[0]+phy_writes[1]
            <<" phy_lane0="<<phy_returns[0]<<" phy_lane1="<<phy_returns[1]<<" phy_errors="<<phy_errors
            <<" metadata_commits="<<media_commits<<" cta_events="<<jobs[0].ctas+jobs[1].ctas
            <<" aggregate_events="<<jobs[0].agg+jobs[1].agg
            <<" good_bank_writes="<<jobs[0].prefix_write<<" fail_bank_writes="<<jobs[1].prefix_write
            <<" stock_seed="<<dma_writes<<" stock_readback="<<dma_returns
            <<" good_local_reads="<<jobs[0].local_requests<<" fail_local_reads="<<jobs[1].local_requests
            <<" old_polls="<<jobs[0].empty_polls<<" new_polls="<<jobs[1].empty_polls
            <<" real_expect="<<jobs[0].expect_store+jobs[1].expect_store
            <<" real_arrive="<<jobs[0].arrive_store+jobs[1].arrive_store
            <<" success_waits="<<jobs[0].wait_store<<" failure_waits="<<jobs[1].wait_store
            <<" success_txbar="<<jobs[0].tx_store<<" failure_txbar="<<jobs[1].tx_store
            <<" success_wakes="<<jobs[0].wakes<<" failure_wakes="<<jobs[1].wakes
            <<" held_warp="<<jobs[0].held_warp<<" resume_fetches="<<jobs[0].resume_fetches
            <<" quarantine_hold="<<quarantined_refill<<" post_host_reclaim="<<post_host_reclaim
            <<" pre_kmu_hold="<<jobs[0].held_pre_kmu+jobs[1].held_pre_kmu
            <<" scrambled_bind_cycles="<<jobs[0].scrambled_grant+jobs[1].scrambled_grant
            <<" drains_accepted="<<jobs[0].drain_tokens+jobs[1].drain_tokens
            <<" authorized_drain_hold="<<jobs[0].held_drain_credit+jobs[1].held_drain_credit
            <<" accepted_ack="<<jobs[0].acked+jobs[1].acked
            <<" held_hbm_upper="<<jobs[0].held_upper+jobs[1].held_upper
            <<" held_hbm_failure="<<jobs[1].held_failure
            <<" held_typed_d="<<jobs[0].held_posted+jobs[1].held_posted
            <<" held_exit_after_ack="<<jobs[0].held_exit_after_ack+jobs[1].held_exit_after_ack
            <<" held_outer="<<jobs[0].held_outer+jobs[1].held_outer<<" queued_launch_hold="<<queued_launch_hold
            <<" quiet="<<post_release_quiet<<'\n';
    }
};
} // namespace

int main(int argc,char** argv) {
    Verilated::commandArgs(argc,argv);
    try { Bench b; b.run(); return 0; }
    catch (const std::exception& e) { std::cerr<<"test_dxa_v2_rv64_guarded_txbar_service: "<<e.what()<<'\n'; return 1; }
}
