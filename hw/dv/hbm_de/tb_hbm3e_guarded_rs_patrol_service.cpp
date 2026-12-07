// SPDX-License-Identifier: Apache-2.0
//
// Exact persistent RS media with real mounted service, independent AXI
// foregrounds and actual guarded patrol. No response is injected at a
// decoded/native boundary; only the owning modeled PHY completion supplies it.
#include "Vtb_hbm3e_guarded_rs_patrol_service_top.h"
#include <verilated.h>

#include <array>
#include <cstddef>
#include <cstdint>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>

namespace {
using Byte=std::uint8_t;
using Word=std::uint32_t;
using Quad=std::uint64_t;
using Data=std::array<Byte,64>;
using Code=std::array<Byte,72>;
constexpr unsigned a=0x1448eca,b=0x1448ecb,c=0x1448ecd,f=0x1448ed0;
constexpr unsigned read=0,write=1,scrub=2,phy_rd=2,phy_wr=3;
constexpr unsigned done=0,repaired=1,media_error=5,port_media_error=4,stop=2;
constexpr unsigned cap=9000,wait_cap=1800,hold_ticks=9;
constexpr unsigned forever=std::numeric_limits<unsigned>::max();
constexpr unsigned good_tag=0x35,fail_tag=0x76,read_a_id=0xa3,write_c_id=0x62,read_c_id=0xd7;
constexpr Quad c_mask=0x8000020000020004ULL;
constexpr Quad byte_addr(unsigned beat) {return Quad(beat)*64;}
constexpr bool bit(unsigned mask,unsigned lane) {return (mask>>lane)&1u;}
constexpr char original_a[] =
    "13385d82a7ccf1163b6085aacff4193e6388add2f71c41668bb0d5fa1f44698eb3d8fd22"
    "476c91b6db00254a6f94b9de03284d7297bce1062b50759abfe4092e";
constexpr char golden_acode[] =
    "13385d82a7ccf1163b6085aacff4193e6388add2f71c41668bb0d5fa1f44698eb3d8fd22"
    "476c91b6db00254a6f94b9de03284d7297bce1062b50759abfe4092e8509d3cf4034d7e0";
constexpr char damaged_acode[] =
    "17285d82a7ccf1163b6085aacff4193e6388add2f71c41668bb0d5fa1f44698eb3d8fd22"
    "476c91b6db00254a6f94b9de03284d7297bce1062b50759abfe4092e8509d3cf4034d7e0";

unsigned digit(char c) {
    if (c >= '0' && c <= '9') return unsigned(c - '0');
    if (c >= 'a' && c <= 'f') return unsigned(c - 'a') + 10;
    throw std::runtime_error("invalid exact reference hex digit");
}
template <std::size_t N, std::size_t M>
std::array<Byte,N> literal(const char (&hex)[M]) {
    static_assert(M==2*N+1);
    std::array<Byte,N> data{};
    for (std::size_t i=0;i<N;++i)
        data[i]=Byte((digit(hex[2*i])<<4) | digit(hex[2*i+1]));
    return data;
}
template <std::size_t N, typename Wide>
std::array<Byte,N> unpack(const Wide& wide) {
    std::array<Byte,N> data{};
    for (std::size_t i=0;i<N;++i) data[i]=Byte(wide[i/4]>>(8*(i%4)));
    return data;
}
template <std::size_t N, typename Wide>
void pack(Wide& wide,const std::array<Byte,N>& data) {
    static_assert(N%4==0);
    for (std::size_t i=0;i<N/4;++i) {
        wide[i]=0;
        for (std::size_t b=0;b<4;++b) wide[i]|=Word(data[4*i+b])<<(8*b);
    }
}

Byte gf_mul(Byte x,Byte y) {
    unsigned p=0;
    for (unsigned bit=0;bit<8;++bit) if ((y>>bit)&1u) p^=unsigned(x)<<bit;
    for (int bit=14;bit>=8;--bit) if ((p>>bit)&1u) p^=0x11du<<(bit-8);
    return Byte(p);
}
std::array<Byte,5> generator() {
    std::array<Byte,5> coef{{1,0,0,0,0}};
    const std::array<Byte,4> roots{{2,4,8,16}};
    for (unsigned n=0;n<4;++n) {
        auto old=coef; coef={};
        for (unsigned j=0;j<=n;++j) {
            coef[j]^=old[j];
            coef[j+1]^=gf_mul(old[j],roots[n]);
        }
    }
    return coef;
}
Code rs_code(const Data& plain) {
    const auto g=generator();
    Code code{};
    for (unsigned n=0;n<64;++n) code[n]=plain[n];
    for (unsigned lane=0;lane<2;++lane) {
        std::array<Byte,36> dividend{};
        for (unsigned n=0;n<32;++n) dividend[n]=plain[2*n+lane];
        for (unsigned n=0;n<32;++n) {
            const Byte head=dividend[n];
            for (unsigned j=0;j<5;++j) dividend[n+j]^=gf_mul(head,g[j]);
        }
        for (unsigned j=0;j<4;++j) code[64+2*j+lane]=dividend[32+j];
    }
    return code;
}
Data pattern(unsigned which) {
    Data d{};
    for (unsigned i=0;i<64;++i)
        d[i]=Byte(which==0 ? 0x61+31*i+(i>>2)
            : which==1 ? 0x3c+17*i+5*(i&7)
            : which==2 ? 0xa1+57*i : 0xd9-37*i);
    return d;
}
Data merge(const Data& dst,const Data& patch) {
    Data out=dst;
    for (unsigned i=0;i<64;++i) if ((c_mask>>i)&1u) out[i]=patch[i];
    return out;
}
enum Job { ScrubA, ForeA, MaskC, ForeC, ScrubB, ScrubF, Jobs };
enum Leg { EvalA, FixA, ReadA, OldC, SaveC, ReadC, EvalB, EvalF, FixF, Legs };
struct Request {unsigned port,op,beat,tag; Leg terminal; bool corr,error;};
constexpr std::array<Request,Jobs> reqs{{
    {2,scrub,a,0,FixA,true,false},{0,read,a,0,ReadA,false,false},
    {1,write,c,1,SaveC,false,false},{1,read,c,0,ReadC,false,false},
    {2,scrub,b,1,EvalB,false,false},{2,scrub,f,2,FixF,false,true},
}};
struct Physical {Job owner; bool write,corr,error;};
constexpr std::array<Physical,Legs> schedule{{
    {ScrubA,false,true,false},{ScrubA,true,false,false},{ForeA,false,false,false},
    {MaskC,false,false,false},{MaskC,true,false,false},{ForeC,false,false,false},
    {ScrubB,false,false,false},{ScrubF,false,true,false},{ScrubF,true,false,true},
}};
struct Flight {
    bool native=false,phy=false,phy_return=false,native_return=false;
    unsigned native_tag=0,token=0,due=forever;
    Code out{};
};
struct Transaction {bool accepted=false,retired=false;};
enum Phase {CLOSED, FAILED_MOUNT, OPEN};
struct Edge {unsigned aw,w,b,ar,r; bool mount,run,ctrl,summary;};

class Bench {
    Vtb_hbm3e_guarded_rs_patrol_service_top d;
    const Data raw_a=literal<64>(original_a), raw_b=pattern(0), raw_c=pattern(1), raw_f=pattern(2), patch=pattern(3);
    const Data merged_c=merge(raw_c,patch);
    const Code clean_a=rs_code(raw_a), clean_b=rs_code(raw_b), clean_c=rs_code(raw_c), clean_f=rs_code(raw_f);
    const Code clean_merged_c=rs_code(merged_c);
    Code bad_a=clean_a,bad_f=clean_f;
    std::array<Code,4> backing{};
    std::array<Transaction,Jobs> g{};
    std::array<Flight,Legs> fstate{};
    std::array<int,2> pending{{-1,-1}};
    std::array<unsigned,3> guard_in{},guard_out{};
    std::array<unsigned,2> reads{},writes{},returns{};
    unsigned checks=0,cycles=0;
    Phase phase=CLOSED;
    bool boot_wrong=true, fail_run=false;
    unsigned wrong_mounts=0,clean_mounts=0,closed_wait=0,wrong_wait=0,prelude_ar=0;
    unsigned native_reads=0,native_writes=0,native_returns=0,native_corrected=0,native_errors=0,model_commits=0;
    unsigned good_runs=0,fail_runs=0,run_accepts=0,controls=0,port_accepts=0,port_returns=0;
    unsigned foreground_aw=0,foreground_w=0,foreground_b=0,foreground_ar=0,foreground_r=0;
    unsigned held_repair=0,held_same_beat=0,peer_b_while_held=0,peer_r_while_held=0,held_failed=0,held_run_rsp=0;
    unsigned foreground_ar_hold=0,no_retry=0;
    std::array<bool,2> held_axi_r{},held_axi_b{};
    bool held_summary=false,run_live=false;
    unsigned summary_elapsed=0,run_cycle=0;

    void need(bool ok,const char* why) {
        ++checks;
        if (!ok) throw std::runtime_error(std::string(why)+" at cycle "+std::to_string(cycles)
            +" (mount="+std::to_string(phase)+", runs="+std::to_string(run_accepts)
            +", PHY="+std::to_string(returns[0])+"/"+std::to_string(returns[1])+")");
    }
    template <typename Predicate> unsigned pick(unsigned n,Predicate&& p,const char* why) {
        unsigned found=n;
        for (unsigned i=0;i<n;++i) if (p(i)) {
            need(found==n,"ambiguous independent actual ownership selection"); found=i;
        }
        need(found<n,why); return found;
    }
    template <typename Predicate> void until(Predicate&& pred,const char* why) {
        for (unsigned i=0;i<wait_cap&&!pred();++i) tick();
        need(pred(),why);
    }
    bool owed(unsigned i) const {return fstate[i].phy&&!fstate[i].phy_return;}
    unsigned beat(unsigned i) const {return reqs[schedule[i].owner].beat;}
    unsigned image(unsigned i) const {
        const auto p=beat(i);
        return p==a ? 0 : p==b ? 1 : p==c ? 2 : 3;
    }
    const Data& expected(unsigned i) const {
        switch (i) {
        case EvalA: case FixA: case ReadA: return raw_a;
        case EvalB: return raw_b;
        case OldC: return raw_c;
        case SaveC: case ReadC: return merged_c;
        default: return raw_f;
        }
    }
    const Code& encoded_write(unsigned i) const {
        return i==FixA ? clean_a : i==SaveC ? clean_merged_c : clean_f;
    }
    void fixture() {
        need(generator()==std::array<Byte,5>{1,30,216,231,116}
            &&clean_a==literal<72>(golden_acode),"independent long-division RS generator/parity mismatch");
        bad_a[0]^=4; bad_a[1]^=16;
        bad_f[14]^=0x21; bad_f[51]^=0x88;
        need(bad_a==literal<72>(damaged_acode)&&raw_c!=merged_c,"persistent two-interleave and masked-write references");
        for (unsigned i=0;i<64;++i)
            need(merged_c[i]==(((c_mask>>i)&1u) ? patch[i] : raw_c[i]),"peer exact independent preserved sentinels");
        backing={{bad_a,clean_b,clean_c,bad_f}};
    }
    void respond_phy() {
        d.phy_cpl_valid=0; d.phy_cpl_write=0; d.phy_cpl_error=0;
        for (unsigned lane=0;lane<2;++lane) {
            d.phy_cpl_token[lane]=0; Code code{};
            if (pending[lane]>=0) {
                const auto i=unsigned(pending[lane]);
                if (cycles>=fstate[i].due) {
                    const auto& p=schedule[i];
                    d.phy_cpl_valid|=1u<<lane;
                    d.phy_cpl_write|=unsigned(p.write)<<lane;
                    d.phy_cpl_error|=unsigned(p.error)<<lane;
                    d.phy_cpl_token[lane]=fstate[i].token;
                    if (!p.write) code=backing[image(i)];
                }
            }
            pack(d.phy_cpl_rcode[lane],code);
        }
    }
    void check_guard() {
        for (unsigned cidx=0;cidx<3;++cidx) {
            if (bit(d.guard_req_valid,cidx)) {
                const unsigned i=pick(Jobs,[&](unsigned k) {
                    const auto& r=reqs[k];
                    return !g[k].accepted&&r.port==cidx&&r.tag==d.guard_req_tag[cidx]
                        &&r.op==d.guard_req_op[cidx]&&r.beat==d.guard_req_beat[cidx];
                },"unexpected/retried real guard request offer");
                const bool cwrite=i==MaskC;
                need(unpack<64>(d.guard_req_data[cidx])==(cwrite ? patch : Data{})
                    &&d.guard_req_strobe[cidx]==(cwrite ? c_mask : 0),"actual real guard input data/strobe changed");
                if (i==ForeA||i==MaskC||i==ForeC)
                    need(owed(FixA)&&!fstate[FixA].native_return,"foreground fixture was not actually queued during held repair");
                if (i==ScrubB) need(g[ScrubA].retired,"patrol advanced before original real repair terminal");
                if (i==ScrubF) need(fail_run&&run_accepts==2,"new failed fixture SCRUB not from actual second run");
                if (cidx<2)
                    need(bit(d.fg_req_valid,cidx)&&bit(d.fg_req_ready,cidx)==bit(d.guard_req_ready,cidx)
                        &&d.fg_original_req_op[cidx]==reqs[i].op
                        &&bit(d.fg_req_write,cidx)==cwrite&&d.fg_req_tag[cidx]==reqs[i].tag
                        &&d.fg_req_beat[cidx]==reqs[i].beat&&d.fg_req_strobe[cidx]==(cwrite ? c_mask : 0)
                        &&unpack<64>(d.fg_req_data[cidx])==(cwrite ? patch : Data{}),
                        "actual trusted raw foreground input wasn't the frozen adapter's real transaction");
                if (bit(d.guard_req_ready,cidx)) {g[i].accepted=true; ++guard_in[cidx];}
            }
            if (bit(d.guard_rsp_valid,cidx)) {
                const unsigned i=pick(Jobs,[&](unsigned k) {
                    return g[k].accepted&&!g[k].retired&&reqs[k].port==cidx;
                },"genuine guard reply did not have an independently observed original request");
                const auto& r=reqs[i];
                const Data data=r.op==read ? expected(r.terminal) : Data{};
                need(fstate[r.terminal].native_return&&d.guard_rsp_op[cidx]==r.op&&d.guard_rsp_tag[cidx]==r.tag
                    &&bit(d.guard_rsp_corrected,cidx)==r.corr&&bit(d.guard_rsp_error,cidx)==r.error
                    &&unpack<64>(d.guard_rsp_data[cidx])==data,"genuine guard terminal lacks matching actual native result/shape");
                if (cidx<2)
                    need(bit(d.fg_rsp_valid,cidx)&&bit(d.fg_rsp_ready,cidx)==bit(d.guard_rsp_ready,cidx)
                        &&bit(d.fg_rsp_write,cidx)==(r.op==write)&&d.fg_rsp_tag[cidx]==r.tag
                        &&unpack<64>(d.fg_rsp_data[cidx])==data&&bit(d.fg_rsp_corrected,cidx)==r.corr
                        &&bit(d.fg_rsp_error,cidx)==r.error,"actual service output not original typed guard terminal");
                if (bit(d.guard_rsp_ready,cidx)) {g[i].retired=true; ++guard_out[cidx];}
            }
        }
    }
    void check_native() {
        if (g[ForeA].accepted&&owed(FixA)&&!fstate[FixA].native_return) {
            need(!(d.native_req_valid&&!d.native_req_write&&d.native_req_beat==a),
                "same-beat foreground native READ offered before held real repair WRITE resolved");
            need(!bit(d.s_rvalid,0),"same-beat AXI R exposed as repaired before actual native terminal");
            ++held_same_beat;
        }
        if (d.native_req_valid) {
            const unsigned i=pick(Legs,[&](unsigned k) {
                return g[schedule[k].owner].accepted&&!fstate[k].native&&beat(k)==d.native_req_beat
                    &&schedule[k].write==bool(d.native_req_write);
            },"genuine native offer was not authorized by actual earlier guard admission");
            const auto& p=schedule[i];
            if (i==ReadA) need(fstate[FixA].native_return&&backing[0]==clean_a,
                "same-beat foreground READ did not wait actual native repair terminal and persisted model");
            if (i==FixA||i==SaveC||i==FixF)
                need(fstate[i-1].native_return,"actual repair/RMW write preceded owning decoded native READ");
            need(unpack<64>(d.native_req_data)==(p.write ? expected(i) : Data{}),
                "real native full repaired/merged record or empty read request mismatch");
            if (d.native_req_ready) {
                for (const auto& x:fstate)
                    need(!x.native||x.native_return||x.native_tag!=d.native_req_tag,"alias of live accepted native response tags");
                fstate[i].native=true; fstate[i].native_tag=d.native_req_tag;
                native_writes+=unsigned(p.write); native_reads+=unsigned(!p.write);
            }
        }
        if (d.native_rsp_valid) {
            const unsigned i=pick(Legs,[&](unsigned k) {
                return fstate[k].native&&!fstate[k].native_return&&fstate[k].native_tag==d.native_rsp_tag;
            },"native result not matched to its original owning actual tag");
            const auto& p=schedule[i];
            need(fstate[i].phy_return&&bool(d.native_rsp_write)==p.write&&bool(d.native_rsp_corrected)==p.corr
                &&bool(d.native_rsp_error)==p.error&&unpack<64>(d.native_rsp_data)==(p.write ? Data{} : expected(i)),
                "actual native response was not the real matching physical codeword/terminal");
            if (d.native_rsp_ready) {
                fstate[i].native_return=true; ++native_returns;
                native_corrected+=unsigned(p.corr); native_errors+=unsigned(p.error);
            }
        }
    }
    void check_phy() {
        for (unsigned lane=0;lane<2;++lane) {
            const unsigned op=d.phy_cmd_op[lane];
            if (bit(d.phy_cmd_valid,lane)&&(op==phy_rd||op==phy_wr)) {
                const unsigned bnum=(((unsigned(d.phy_cmd_row[lane])*8+d.phy_cmd_bank[lane])*64
                    +d.phy_cmd_col[lane])*2)+lane;
                const unsigned i=pick(Legs,[&](unsigned k) {
                    return fstate[k].native&&!fstate[k].phy&&beat(k)==bnum&&schedule[k].write==(op==phy_wr);
                },"actual CAS offer lacked specific original accepted native ownership");
                const auto& p=schedule[i];
                const Code on_wire=unpack<72>(d.phy_cmd_wcode[lane]);
                need(d.phy_cmd_row[lane]==0x5123&&d.phy_cmd_bank[lane]==5
                    &&d.phy_cmd_col[lane]==((bnum>>1)&63)&&on_wire==(p.write ? encoded_write(i) : Code{}),
                    "actual transmitted RS codeword/geometry differs from independent encoding");
                if (bit(d.phy_cmd_ready,lane)) {
                    need(pending[lane]<0,"unexpected overlapping actual PHY token on the modeled lane");
                    fstate[i].phy=true; fstate[i].token=d.phy_cmd_token[lane]; fstate[i].out=on_wire;
                    fstate[i].due=(i==FixA||i==FixF) ? forever : cycles+4;
                    pending[lane]=int(i);
                    reads[lane]+=unsigned(!p.write); writes[lane]+=unsigned(p.write);
                }
            }
            if (bit(d.phy_cpl_valid&d.phy_cpl_ready,lane)) {
                need(pending[lane]>=0,"physical completion without actually accepted owning token");
                const unsigned i=unsigned(pending[lane]);
                const auto& p=schedule[i];
                need(!fstate[i].phy_return&&fstate[i].token==d.phy_cpl_token[lane]
                    &&bit(d.phy_cpl_write,lane)==p.write&&bit(d.phy_cpl_error,lane)==p.error,
                    "actual PHY completion did not echo accepted token, direction and scoped failure");
                if (p.write&&!p.error) {
                    need(i==FixA ? backing[0]==bad_a : i==SaveC&&backing[2]==clean_c,
                        "test backing mutated before actual clean ACK or wrong address");
                    backing[image(i)]=fstate[i].out; ++model_commits;
                }
                if (i==FixF)
                    need(backing[3]==bad_f&&controls==1,"actual failed ACK did not arrive in live STOP/no modeled commit case");
                fstate[i].phy_return=true; pending[lane]=-1; ++returns[lane];
            }
        }
    }
    void check_closed(const Edge& e) {
        need(d.storage_format==1,"actual immutable RS backend did not bind logical format 1");
        need(!d.media_open&&!d.fg_req_ready&&!d.fg_rsp_valid&&!d.patrol_run_ready&&!d.patrol_ctrl_ready
            &&!d.patrol_rsp_valid&&!d.guard_req_valid&&!d.native_req_valid&&!e.run&&!e.ctrl,
            "closed/wrong media admitted actual foreground or patrol/data work");
        for (unsigned lane=0;lane<2;++lane) if (bit(d.phy_cmd_valid,lane))
            need(d.phy_cmd_op[lane]!=phy_rd&&d.phy_cmd_op[lane]!=phy_wr,
                "data CAS offered before correct explicit media mount");
        if (phase==FAILED_MOUNT) {
            need(d.media_format_fault&&!d.media_format_ready&&!e.mount
                &&bit(d.fg_req_valid,0)&&d.patrol_run_valid,
                "wrong mount did not stay failed closed with real buffered AXI and actual patrol offers");
            ++wrong_wait;
        } else {
            need(!d.media_format_fault&&d.media_format_ready,"cold declaration gate not initially open");
            if (bit(d.fg_req_valid,0)&&d.patrol_run_valid) ++closed_wait;
            if (e.mount) {
                if (boot_wrong) {
                    need(d.media_format==0&&bit(d.fg_req_valid,0)&&d.patrol_run_valid,
                        "failed medium declaration didn't coincide with actual presented work");
                    phase=FAILED_MOUNT; ++wrong_mounts;
                } else {
                    need(d.media_format==1&&d.patrol_run_valid,"matching explicit declaration before actual queued run absent");
                    phase=OPEN; ++clean_mounts;
                }
            }
        }
        if (e.ar) {
            need(boot_wrong&&e.ar==1&&d.s_arid[0]==0x09&&d.s_araddr[0]==byte_addr(a),
                "wrong-mode fixture's upstream buffering wasn't the intended normal AXI AR");
            ++prelude_ar;
        }
        need(!e.aw&&!e.w&&!e.b&&!e.r,"unexpected upstream response or write in closed fixture");
    }
    void check_axi(const Edge& e) {
        if (e.aw) {
            need(e.aw==2&&d.s_awid[1]==write_c_id&&d.s_awaddr[1]==byte_addr(c)&&!fail_run&&owed(FixA),
                "actual foreground AW not the owning disjoint masked-write during repair");
            ++foreground_aw;
        }
        if (e.w) {
            need(e.w==2&&d.s_wstrb[1]==c_mask&&unpack<64>(d.s_wdata[1])==patch&&owed(FixA),
                "actual frozen AXI bridge accepted wrong disjoint WDATA/strobes");
            ++foreground_w;
        }
        if (e.ar) {
            need((e.ar==1||e.ar==2)&&owed(FixA)&&!fail_run,"actual foreground READ wasn't queued during old genuine repair");
            const unsigned p=e.ar==1 ? 0 : 1;
            need(d.s_araddr[p]==byte_addr(p==0 ? a : c)&&d.s_arid[p]==(p==0 ? read_a_id : read_c_id)
                &&d.s_arsize[p]==6&&d.s_arlen[p]==0&&d.s_arburst[p]==1,"original AXI AR full-beat identity mismatch");
            ++foreground_ar;
        }
        for (unsigned p=0;p<2;++p) {
            if (held_axi_r[p]) need(bit(d.s_rvalid,p),"held real AXI R was withdrawn");
            if (held_axi_b[p]) need(bit(d.s_bvalid,p),"held real AXI B was withdrawn");
            if (bit(d.s_bvalid,p)) {
                need(p==1&&g[MaskC].retired&&owed(FixA)&&d.s_bid[p]==write_c_id&&d.s_bresp[p]==0,
                    "real foreground B did not follow its exact merged WRITE while disjoint repair held");
                if (bit(e.b,p)) {++peer_b_while_held; ++foreground_b;}
            }
            if (bit(d.s_rvalid,p)) {
                const bool same=p==0;
                need(g[same ? ForeA : ForeC].retired&&d.s_rid[p]==(same ? read_a_id : read_c_id)
                    &&bit(d.s_rlast,p)&&d.s_rresp[p]==0
                    &&unpack<64>(d.s_rdata[p])==(same ? raw_a : merged_c),
                    "actual foreground AXI READ data/RID/resp not precise clean persisted/merged record");
                if (same) {
                    need(fstate[FixA].native_return&&backing[0]==clean_a,"same target exposed repaired AXI R before true native repair");
                    if (!bit(d.s_rready,p)) ++foreground_ar_hold;
                } else {
                    need(owed(FixA)&&backing[2]==clean_merged_c,"disjoint p1 R did not complete under still owed original repair");
                    if (bit(e.r,p)) ++peer_r_while_held;
                }
                if (bit(e.r,p)) ++foreground_r;
            }
            held_axi_r[p]=bit(d.s_rvalid,p)&&!bit(d.s_rready,p);
            held_axi_b[p]=bit(d.s_bvalid,p)&&!bit(d.s_bready,p);
        }
    }
    void check_patrol(const Edge& e) {
        if (e.run) {
            const unsigned expected_start=fail_run?f:a, expected_end=fail_run?f+2:b+1;
            need(!run_live&&d.patrol_run_tag==(fail_run?fail_tag:good_tag)
                &&d.patrol_run_start_addr==byte_addr(expected_start)&&d.patrol_run_end_addr==byte_addr(expected_end)
                &&d.patrol_run_max_attempts==2&&d.patrol_run_max_cycles==1700&&d.patrol_run_gap_cycles==11,
                "actual patrol admission not exact trusted bounded run");
            run_live=true; run_cycle=cycles; ++run_accepts;
        }
        if (e.ctrl) {
            need(run_live&&fail_run&&owed(FixF)&&controls==0&&d.patrol_ctrl_tag==fail_tag&&d.patrol_ctrl_op==stop,
                "actual STOP did not occur with matching original failed-write token outstanding");
            ++controls;
        }
        if (d.patrol_port_cmd_valid&&d.patrol_port_cmd_ready) {
            need(run_live&&port_accepts<3&&!controls,"extra scrub attempt accepted after STOP/error");
            ++port_accepts;
        }
        if (d.patrol_port_rsp_valid&&d.patrol_port_rsp_ready) {
            const unsigned i=port_returns==0 ? unsigned(ScrubA) : port_returns==1 ? unsigned(ScrubB) : unsigned(ScrubF);
            const unsigned expected_status=i==ScrubA ? repaired : i==ScrubB ? 0 : port_media_error;
            need(run_live&&port_returns<3&&g[i].retired&&d.patrol_port_rsp_addr==byte_addr(reqs[i].beat)
                &&d.patrol_port_rsp_status==expected_status,"actual P34 terminal doesn't reflect precise real clean/repair/failed media ownership");
            ++port_returns;
        }
        if (owed(FixA)) {
            need(!d.patrol_rsp_valid&&backing[0]==bad_a,"repair credited or replaced persistent corrupt data before actual completion");
            ++held_repair;
        }
        if (owed(FixF)) {
            need(!d.patrol_rsp_valid&&backing[3]==bad_f,"failed repair inaccurately credited while actual token still owed");
            if (controls) ++held_failed;
        }
        if (held_summary) need(d.patrol_rsp_valid,"held real run receipt withdrew VALID");
        if (d.patrol_rsp_valid) {
            need(run_live&&d.patrol_busy&&d.patrol_rsp_tag==(fail_run?fail_tag:good_tag)
                &&d.patrol_rsp_status==(fail_run?media_error:done)
                &&d.patrol_rsp_next_addr==byte_addr(fail_run?f:b+1)
                &&d.patrol_rsp_attempted==(fail_run?1u:2u)
                &&d.patrol_rsp_clean==(fail_run?0u:1u)&&d.patrol_rsp_repaired==(fail_run?0u:1u)
                &&bool(d.patrol_rsp_failed_valid)==fail_run
                &&d.patrol_rsp_failed_addr==(fail_run?byte_addr(f):0)
                &&d.patrol_rsp_port_status==(fail_run?port_media_error:0),
                "actual patrol summary incorrect (matched media failure must outrank accepted STOP and grant no credit)");
            need(fail_run ? g[ScrubF].retired&&controls==1 : g[ScrubA].retired&&g[ScrubB].retired,
                "actual typed patrol result predates required matched guard terminal");
            if (!held_summary) {
                summary_elapsed=d.patrol_rsp_elapsed_cycles;
                need(summary_elapsed==cycles-run_cycle-1,"reported patrol elapsed not real accepted run/window length");
            }
            need(d.patrol_rsp_elapsed_cycles==summary_elapsed,"held run elapsed changed while owed to caller");
            if (e.summary) {
                run_live=false; fail_runs+=unsigned(fail_run); good_runs+=unsigned(!fail_run);
            } else ++held_run_rsp;
        }
        held_summary=d.patrol_rsp_valid&&!d.patrol_rsp_ready;
    }
    Edge tick() {
        need(cycles<cap,"global bounded exact model watchdog");
        d.clk=0; respond_phy(); d.eval();
        const Edge e{unsigned(d.s_awvalid&d.s_awready),unsigned(d.s_wvalid&d.s_wready),
            unsigned(d.s_bvalid&d.s_bready),unsigned(d.s_arvalid&d.s_arready),unsigned(d.s_rvalid&d.s_rready),
            bool(d.media_format_valid&&d.media_format_ready),bool(d.patrol_run_valid&&d.patrol_run_ready),
            bool(d.patrol_ctrl_valid&&d.patrol_ctrl_ready),bool(d.patrol_rsp_valid&&d.patrol_rsp_ready)};
        if (!d.reset) {
            need(!d.axi_protocol_fault&&!d.guard_protocol_fault&&!d.phy_protocol_fault&&!d.refresh_overdue
                &&!d.patrol_control_fault&&!d.patrol_protocol_fault,"unexpected leaf/guard/AXI/PHY diagnostic");
            if (phase==OPEN) {
                need(d.media_open&&!d.media_format_fault&&!d.media_format_ready&&!e.mount&&d.storage_format==1
                    &&!d.patrol_paused,"mounted RS Boolean owner changed unexpectedly");
                check_guard(); check_native(); check_phy(); check_axi(e); check_patrol(e);
            } else check_closed(e);
        }
        d.clk=1; d.eval(); ++cycles; return e;
    }
    void release(unsigned i) {
        need(owed(i)&&fstate[i].due==forever,"test failed to hold an actual PHY WRITE token");
        fstate[i].due=cycles;
    }
    void reset_logic() {
        d.reset=1;
        d.media_format_valid=0; d.media_format=0; d.foreground_busy=0;
        d.patrol_run_valid=0; d.patrol_run_tag=0; d.patrol_run_start_addr=0; d.patrol_run_end_addr=0;
        d.patrol_run_max_attempts=0; d.patrol_run_max_cycles=0; d.patrol_run_gap_cycles=0;
        d.patrol_ctrl_valid=0; d.patrol_ctrl_tag=0; d.patrol_ctrl_op=0; d.patrol_rsp_ready=0;
        d.s_awvalid=0; d.s_awlock=0; d.s_wvalid=0; d.s_wlast=0; d.s_bready=0;
        d.s_arvalid=0; d.s_arlock=0; d.s_rready=0;
        for (unsigned p=0;p<2;++p) {
            d.s_awaddr[p]=0; d.s_awid[p]=0; d.s_awlen[p]=0; d.s_awsize[p]=6; d.s_awburst[p]=1;
            d.s_wstrb[p]=0; pack(d.s_wdata[p],Data{});
            d.s_araddr[p]=0; d.s_arid[p]=0; d.s_arlen[p]=0; d.s_arsize[p]=6; d.s_arburst[p]=1;
        }
        d.phy_cmd_ready=3;
        phase=CLOSED;
        for (unsigned i=0;i<4;++i) tick();
        d.reset=0;
    }
    void drive_run(bool failing) {
        fail_run=failing;
        d.patrol_run_tag=failing ? fail_tag : good_tag;
        d.patrol_run_start_addr=byte_addr(failing ? f : a);
        d.patrol_run_end_addr=byte_addr(failing ? f+2 : b+1);
        d.patrol_run_max_attempts=2;
        d.patrol_run_max_cycles=1700;
        d.patrol_run_gap_cycles=11;
        d.patrol_run_valid=1;
    }
    void issue_read(unsigned port,unsigned target,unsigned id) {
        const unsigned mask=1u<<port;
        d.s_araddr[port]=byte_addr(target); d.s_arid[port]=id;
        d.s_arlen[port]=0; d.s_arsize[port]=6; d.s_arburst[port]=1;
        d.s_arvalid=mask;
        for (unsigned i=0;i<wait_cap;++i) {
            if (tick().ar==mask) {d.s_arvalid=0; return;}
        }
        need(false,"upstream actual full AXI AR didn't accept");
    }
    void issue_write_c() {
        d.s_awaddr[1]=byte_addr(c); d.s_awid[1]=write_c_id;
        d.s_awlen[1]=0; d.s_awsize[1]=6; d.s_awburst[1]=1;
        d.s_awvalid=2; d.s_wvalid=2; d.s_wlast=2; d.s_wstrb[1]=c_mask;
        pack(d.s_wdata[1],patch);
        for (unsigned i=0;i<wait_cap && (d.s_awvalid||d.s_wvalid);++i) {
            const auto e=tick();
            if (e.aw==2) d.s_awvalid=0;
            if (e.w==2) d.s_wvalid=0;
        }
        need(!d.s_awvalid&&!d.s_wvalid,"actual AW/W did not both accept");
    }
    void take_b_c() {
        until([&] {return bit(d.s_bvalid,1);},"actual masked write B didn't arrive during repair hold");
        for (unsigned i=0;i<hold_ticks;++i) tick();
        d.s_bready=2;
        need(tick().b==2,"actual foreground B didn't accept");
        d.s_bready=0;
    }
    void take_r(unsigned port) {
        const unsigned mask=1u<<port;
        until([&] {return bit(d.s_rvalid,port);},"actual foreground R did not arrive");
        for (unsigned i=0;i<hold_ticks;++i) tick();
        d.s_rready=mask;
        need(tick().r==mask,"actual foreground R didn't accept");
        d.s_rready=0;
    }
    void take_summary(bool failing) {
        need(run_live&&fail_run==failing&&!d.patrol_rsp_ready,"bad fixture live run arrangement");
        until([&] {return bool(d.patrol_rsp_valid);},failing?"owned failed patrol summary missing":"owned repaired+clean patrol summary missing");
        for (unsigned i=0;i<hold_ticks;++i) {
            need(d.patrol_rsp_valid&&!d.patrol_rsp_ready,"genuine held run receipt lost");
            tick();
        }
        d.patrol_rsp_ready=1;
        need(tick().summary,"actual held patrol receipt didn't transfer");
        d.patrol_rsp_ready=0;
    }

public:
    void run() {
        fixture();
        reset_logic();
        drive_run(false); // Present real legal original work at the service boundary.
        issue_read(0,a,0x09); // The upstream AXI bridge is allowed to buffer this.
        until([&] {return bit(d.fg_req_valid,0);},"did not actually present a frozen AXI request at unbound media gate");
        d.media_format=0; d.media_format_valid=1;
        need(tick().mount&&phase==FAILED_MOUNT,"actual accepted wrong media declaration didn't fail closed");
        d.media_format=1; // Prior declaration genuinely accepted; alternate still cannot rebind.
        for (unsigned i=0;i<hold_ticks;++i) tick();
        need(backing==std::array<Code,4>{bad_a,clean_b,clean_c,bad_f},"closed mount modified persistent media model");

        boot_wrong=false; reset_logic(); // Coordinated logic reset, persistent encoded storage untouched.
        drive_run(false); d.media_format=1; d.media_format_valid=1;
        need(tick().mount&&phase==OPEN,"actual legitimate first declared RS format failed");
        d.media_format_valid=0;
        until([&] {return run_accepts==1;},"owned run did not start following correct mount");
        d.patrol_run_valid=0;
        until([&] {return owed(FixA);},"good SCRUB hasn't issued actual matched-codeword repair WRITE");
        issue_read(0,a,read_a_id);
        until([&] {return g[ForeA].accepted;},"same-beat p0 READ did not actually admit behind held repair");
        issue_write_c(); take_b_c();
        issue_read(1,c,read_c_id); take_r(1);
        need(peer_b_while_held==1&&peer_r_while_held==1&&owed(FixA)
            &&backing[0]==bad_a&&backing[2]==clean_merged_c,"disjoint actual persistent masked-write/read did not progress under original hold");
        for (unsigned i=0;i<hold_ticks;++i) tick();
        release(FixA);
        take_r(0);
        take_summary(false);

        drive_run(true);
        until([&] {return run_accepts==2;},"second real owned patrol run did not accept");
        d.patrol_run_valid=0;
        until([&] {return owed(FixF);},"fault run did not accept actual repair WRITE token");
        d.patrol_ctrl_tag=fail_tag; d.patrol_ctrl_op=stop; d.patrol_ctrl_valid=1;
        until([&] {return controls==1;},"true STOP didn't accept during owned failed repair");
        d.patrol_ctrl_valid=0;
        for (unsigned i=0;i<hold_ticks;++i) tick();
        release(FixF);
        take_summary(true);
        for (unsigned i=0;i<2*hold_ticks;++i) {
            tick();
            need(!d.patrol_port_cmd_valid&&!d.guard_req_valid&&!d.native_req_valid
                &&!d.patrol_rsp_valid&&!d.patrol_busy,"later retry/attempt appeared after actual failed stopped patrol");
            ++no_retry;
        }

        for (const auto& x:g) need(x.accepted&&x.retired,"an authorized actual guard command didn't close");
        for (const auto& x:fstate) need(x.native&&x.phy&&x.phy_return&&x.native_return,"an actual modeled PHY leg didn't close");
        need(wrong_mounts==1&&clean_mounts==1&&closed_wait>0&&wrong_wait==hold_ticks&&prelude_ar==1
            &&guard_in==std::array<unsigned,3>{1,2,3}&&guard_out==guard_in,"actual mount and guard fixture totals");
        need(guard_in[1]==2&&foreground_aw==1&&foreground_w==1&&foreground_b==1
            &&foreground_ar==2&&foreground_r==2&&peer_b_while_held==1&&peer_r_while_held==1,
            "genuine disjoint foreground AXI accepted/retired counts");
        need(native_reads==6&&native_writes==3&&native_returns==9&&native_corrected==2&&native_errors==1
            &&reads==std::array<unsigned,2>{3,3}&&writes==std::array<unsigned,2>{2,1}
            &&returns==std::array<unsigned,2>{5,4}&&model_commits==2&&backing[0]==clean_a
            &&backing[1]==clean_b&&backing[2]==clean_merged_c&&backing[3]==bad_f,
            "actual RS/native/PHY event and modeled accepted clean store totals");
        need(run_accepts==2&&good_runs==1&&fail_runs==1&&controls==1&&port_accepts==3&&port_returns==3
            &&held_repair>held_same_beat&&held_same_beat>=hold_ticks
            &&held_failed>=hold_ticks&&held_run_rsp>=2*hold_ticks&&foreground_ar_hold>=hold_ticks
            &&no_retry==2*hold_ticks,"required genuine RS mount/repair/patrol held-debt witness absent");
        d.final();
        std::cout<<"PASS hbm3e_guarded_rs_patrol_service checks="<<checks<<" cycles="<<cycles
            <<" wrong_mounts="<<wrong_mounts<<" clean_mounts="<<clean_mounts<<" prelude_ar="<<prelude_ar
            <<" closed_wait="<<closed_wait<<" wrong_wait="<<wrong_wait
            <<" p0="<<guard_in[0]<<" p1="<<guard_in[1]<<" p2="<<guard_in[2]
            <<" native_reads="<<native_reads<<" native_writes="<<native_writes<<" native_returns="<<native_returns
            <<" native_corrected="<<native_corrected<<" native_errors="<<native_errors
            <<" phy_reads="<<reads[0]+reads[1]<<" phy_writes="<<writes[0]+writes[1]
            <<" phy_returns="<<returns[0]+returns[1]<<" lane0="<<returns[0]<<" lane1="<<returns[1]
            <<" model_commits="<<model_commits<<" run_accepts="<<run_accepts
            <<" good_runs="<<good_runs<<" failed_runs="<<fail_runs<<" controls="<<controls
            <<" port_accepts="<<port_accepts<<" port_returns="<<port_returns
            <<" foreground_aw="<<foreground_aw<<" foreground_w="<<foreground_w<<" foreground_b="<<foreground_b
            <<" foreground_ar="<<foreground_ar<<" foreground_r="<<foreground_r
            <<" peer_b_while_held="<<peer_b_while_held<<" peer_r_while_held="<<peer_r_while_held
            <<" held_repair="<<held_repair<<" held_same_beat="<<held_same_beat<<" held_failed="<<held_failed
            <<" held_run_rsp="<<held_run_rsp<<" same_r_hold="<<foreground_ar_hold<<" no_retry="<<no_retry<<'\n';
    }
};
} // namespace

int main(int argc,char** argv) {
    Verilated::commandArgs(argc,argv);
    try { Bench bench; bench.run(); return 0; }
    catch (const std::exception& e) { std::cerr<<"test_hbm3e_guarded_rs_patrol_service: "<<e.what()<<'\n'; return 1; }
}
