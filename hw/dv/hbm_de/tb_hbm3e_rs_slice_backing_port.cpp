// SPDX-License-Identifier: Apache-2.0
//
// Real P52-mounted RS media, two independent new backing ports and a real
// finite patrol. Test memory persists only successfully acknowledged
// transmitted physical codewords. No decoded/native result is synthesized.
#include "Vtb_hbm3e_rs_slice_backing_port_top.h"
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
constexpr unsigned old_beat=0x1448ec8,repair_beat=0x1448eca;
constexpr unsigned peer_beat=0x1448ecb,error_beat=0x1448ecd;
constexpr unsigned first_base=0x1448ec6,first_end=0x1448ecb;
constexpr unsigned second_base=0x1448ecb,second_end=0x1448ecf;
constexpr unsigned part0=0x32,part1=0xa9,same_id=0x6d,patrol_tag=0xd2;
constexpr unsigned read=0,write=1,scrub=2,phy_rd=2,phy_wr=3;
constexpr unsigned run_done=0,port_repaired=1;
constexpr unsigned watchdog=11000,wait_cap=2200,hold=9;
constexpr unsigned withheld=std::numeric_limits<unsigned>::max();
constexpr Quad mask=0x8000020000020004ULL;
constexpr Quad addr(unsigned beat) {return Quad(beat)*64;}
constexpr bool bit(unsigned x,unsigned lane) {return (x>>lane)&1u;}
constexpr char good_a_literal[] =
    "13385d82a7ccf1163b6085aacff4193e6388add2f71c41668bb0d5fa1f44698eb3d8fd22"
    "476c91b6db00254a6f94b9de03284d7297bce1062b50759abfe4092e8509d3cf4034d7e0";
constexpr char bad_a_literal[] =
    "17285d82a7ccf1163b6085aacff4193e6388add2f71c41668bb0d5fa1f44698eb3d8fd22"
    "476c91b6db00254a6f94b9de03284d7297bce1062b50759abfe4092e8509d3cf4034d7e0";
constexpr char merged_a_literal[] =
    "13388f82a7ccf1163b6085aacff4193e6364add2f71c41668bb0d5fa1f44698eb3d8fd22"
    "476c91b6dbec254a6f94b9de03284d7297bce1062b50759abfe409be76677626f2197da1";

unsigned digit(char c) {
    if (c>='0'&&c<='9') return unsigned(c-'0');
    if (c>='a'&&c<='f') return unsigned(c-'a'+10);
    throw std::runtime_error("bad independent reference digit");
}
template <std::size_t N,std::size_t M>
std::array<Byte,N> literal(const char (&hex)[M]) {
    static_assert(M==2*N+1);
    std::array<Byte,N> bytes{};
    for (std::size_t i=0;i<N;++i) bytes[i]=Byte((digit(hex[2*i])<<4)|digit(hex[2*i+1]));
    return bytes;
}
template <std::size_t N,typename Wide>
std::array<Byte,N> unpack(const Wide& v) {
    std::array<Byte,N> bytes{};
    for (std::size_t i=0;i<N;++i) bytes[i]=Byte(v[i/4]>>(8*(i%4)));
    return bytes;
}
template <std::size_t N,typename Wide>
void pack(Wide& v,const std::array<Byte,N>& bytes) {
    static_assert(N%4==0);
    for (std::size_t i=0;i<N/4;++i) {
        v[i]=0;
        for (std::size_t j=0;j<4;++j) v[i]|=Word(bytes[4*i+j])<<(8*j);
    }
}
Byte gf_mul(Byte x,Byte y) {
    unsigned p=0;
    for (unsigned k=0;k<8;++k) if ((y>>k)&1u) p^=unsigned(x)<<k;
    for (int k=14;k>=8;--k) if ((p>>k)&1u) p^=0x11du<<(k-8);
    return Byte(p);
}
std::array<Byte,5> generator() {
    const std::array<Byte,4> roots{{2,4,8,16}};
    std::array<Byte,5> g{{1,0,0,0,0}};
    for (unsigned n=0;n<4;++n) {
        const auto old=g; g={};
        for (unsigned j=0;j<=n;++j) {g[j]^=old[j]; g[j+1]^=gf_mul(old[j],roots[n]);}
    }
    return g;
}
Code encode(const Data& d) {
    Code out{};
    const auto gen=generator();
    for (unsigned i=0;i<64;++i) out[i]=d[i];
    for (unsigned lane=0;lane<2;++lane) {
        std::array<Byte,36> word{};
        for (unsigned i=0;i<32;++i) word[i]=d[2*i+lane];
        for (unsigned i=0;i<32;++i) {
            const Byte lead=word[i];
            for (unsigned j=0;j<5;++j) word[i+j]^=gf_mul(lead,gen[j]);
        }
        for (unsigned j=0;j<4;++j) out[64+2*j+lane]=word[32+j];
    }
    return out;
}
Data pattern(unsigned which) {
    Data d{};
    for (unsigned i=0;i<64;++i)
        d[i]=Byte(which==0 ? 0xc1+19*i+(i>>1) : which==1 ? 0x61+31*i+(i>>2)
                 : which==2 ? 0xd4-43*i+(i&7) : which==3 ? 0x13+37*i : 0xd9-37*i);
    return d;
}
Data merge(const Data& d,const Data& patch) {
    Data result=d;
    for (unsigned i=0;i<64;++i) if ((mask>>i)&1u) result[i]=patch[i];
    return result;
}

enum Front : unsigned {
    Old,Young,WrongPartition,Poison,Outside,Alias,Unaligned,Update,Peer,Readback,ReadError,Fronts
};
enum Guard : unsigned {GOld,GYoung,GPatrol,GUpdate,GPeer,GReadback,GError,Guards};
enum Leg : unsigned {OldRead,YoungRead,PatrolRead,RepairWrite,RmwRead,MaskedWrite,PeerRead,FinalRead,FailedRead,Legs};
struct FrontSpec {unsigned port,id,part; Quad address; bool write,poison,deny; unsigned lower;};
constexpr std::array<FrontSpec,Fronts> front_specs{{
    {0,same_id,part0,addr(old_beat),false,false,false,GOld},
    {1,same_id,part1,addr(peer_beat),false,false,false,GYoung},
    {1,0x81,part0,addr(peer_beat),true,false,true,Guards},
    {0,0x91,part0,addr(old_beat),true,true,true,Guards},
    {0,0xa1,part0,addr(peer_beat),false,false,true,Guards},
    {0,0xb1,part0,addr(old_beat)+0x100000000000ULL,false,false,true,Guards},
    {1,0xc1,part1,addr(peer_beat)+1,true,false,true,Guards},
    {0,0x9e,part0,addr(repair_beat),true,false,false,GUpdate},
    {1,0x9e,part1,addr(peer_beat),false,false,false,GPeer},
    {0,0x34,part0,addr(repair_beat),false,false,false,GReadback},
    {1,0xeb,part1,addr(error_beat),false,false,false,GError},
}};
struct GSpec {unsigned port,op,beat,id,front,terminal; bool corrected,error;};
constexpr std::array<GSpec,Guards> guards{{
    {0,read,old_beat,same_id,Old,OldRead,false,false},
    {1,read,peer_beat,same_id,Young,YoungRead,false,false},
    {2,scrub,repair_beat,0,Fronts,RepairWrite,true,false},
    {0,write,repair_beat,0x9e,Update,MaskedWrite,false,false},
    {1,read,peer_beat,0x9e,Peer,PeerRead,false,false},
    {0,read,repair_beat,0x34,Readback,FinalRead,false,false},
    {1,read,error_beat,0xeb,ReadError,FailedRead,false,true},
}};
struct LegSpec {unsigned g,img; bool write,corrected,error;};
constexpr std::array<LegSpec,Legs> legs{{
    {GOld,0,false,false,false},{GYoung,1,false,false,false},
    {GPatrol,3,false,true,false},{GPatrol,3,true,false,false},
    {GUpdate,3,false,false,false},{GUpdate,3,true,false,false},
    {GPeer,1,false,false,false},{GReadback,3,false,false,false},
    {GError,2,false,false,true},
}};
static_assert(addr(first_base)==0x5123b180&&addr(first_end)==0x5123b2c0
              &&first_end==second_base&&addr(second_end)==0x5123b3c0
              &&old_beat%2==0&&peer_beat%2==1&&repair_beat%2==0&&error_beat%2==1);
struct FrontState {bool offered=false,accepted=false,paid=false,held=false;};
struct GuardState {bool accepted=false,paid=false;};
struct Flight {
    bool native=false,phy=false,phy_done=false,native_done=false;
    unsigned native_tag=0,token=0,due=withheld;
    Code outbound{};
};
class Bench {
    Vtb_hbm3e_rs_slice_backing_port_top d;
    const Data old_data=pattern(0),peer_data=pattern(1),error_data=pattern(2),a_data=pattern(3),patch=pattern(4);
    const Data merged=merge(a_data,patch);
    const Code clean_a=encode(a_data),clean_merge=encode(merged);
    Code corrupt_a=clean_a;
    std::array<Code,4> backing{};
    std::array<FrontState,Fronts> front{};
    std::array<GuardState,Guards> guard{};
    std::array<Flight,Legs> flight{};
    std::array<int,2> pending{{-1,-1}};
    std::array<int,2> queued{{-1,-1}},owned{{-1,-1}};
    std::array<unsigned,2> front_in{},front_out{},reads{},writes{},returns{};
    std::array<unsigned,3> guard_in{},guard_out{};
    unsigned cycles=0,checks=0,mounts=0,cold_overlap=0,same_id_shared=0;
    unsigned native_r=0,native_w=0,native_ret=0,native_ce=0,native_err=0,committed=0;
    unsigned denied=0,response_holds=0,queued_blocked=0,young_before_old=0,peer_during_repair=0;
    unsigned old_phy_hold=0,repair_hold=0,same_beat_fence=0,masked_write_hold=0;
    unsigned runs=0,patrol_cmds=0,patrol_port_returns=0,patrol_results=0,held_patrol=0,elapsed=0,run_cycle=0;
    unsigned media_error_returns=0,quiet=0;
    bool saw_patrol_result=false;

    void need(bool yes,const char* why) {
        ++checks;
        if (!yes) throw std::runtime_error(std::string(why)+" at cycle "+std::to_string(cycles)
            +" (guard="+std::to_string(guard_in[0])+"/"+std::to_string(guard_in[1])+"/"+std::to_string(guard_in[2])
            +", PHY="+std::to_string(returns[0])+"/"+std::to_string(returns[1])+")");
    }
    template <typename Predicate> unsigned pick(unsigned size,Predicate&& pred,const char* why) {
        unsigned result=size;
        for (unsigned i=0;i<size;++i) if (pred(i)) {
            need(result==size,"ambiguous independently attributed tag/port/beat debt"); result=i;
        }
        need(result<size,why); return result;
    }
    template <typename Predicate> void until(Predicate&& p,const char* why) {
        for (unsigned n=0;n<wait_cap&&!p();++n) tick();
        need(p(),why);
    }
    bool owed(unsigned i) const {return flight[i].phy&&!flight[i].phy_done;}
    bool visible(unsigned i) const {return owned[front_specs[i].port]==int(i)&&bit(d.slice_rsp_valid,front_specs[i].port);}
    unsigned beat_of(unsigned i) const {return guards[legs[i].g].beat;}
    Data data_expected(unsigned i) const {
        if (legs[i].error||legs[i].write) return {};
        switch (i) {
            case OldRead: return old_data;
            case YoungRead: case PeerRead: return peer_data;
            case PatrolRead: case RmwRead: return a_data;
            case FinalRead: return merged;
            default: throw std::logic_error("missing independent reference for real read");
        }
    }
    Data req_data_expected(unsigned i) const {
        return i==RepairWrite ? a_data : i==MaskedWrite ? merged : Data{};
    }
    Code write_code(unsigned i) const {
        return i==RepairWrite ? clean_a : i==MaskedWrite ? clean_merge : Code{};
    }
    Data front_data_expected(unsigned i) const {
        return (front_specs[i].deny||front_specs[i].write) ? Data{} : data_expected(guards[front_specs[i].lower].terminal);
    }
    void initialize_media() {
        need(generator()==std::array<Byte,5>{{1,30,216,231,116}}
            &&clean_a==literal<72>(good_a_literal)&&clean_merge==literal<72>(merged_a_literal)
            &&clean_merge!=clean_a,"independent RS interleave/codeword or masked patch oracle disagrees");
        corrupt_a[0]^=4; corrupt_a[1]^=16;
        need(corrupt_a==literal<72>(bad_a_literal),"stored CE not exactly one symbol in each RS interleave");
        backing={{encode(old_data),encode(peer_data),encode(error_data),corrupt_a}};
        for (unsigned i=0;i<64;++i)
            need(merged[i]==(((mask>>i)&1u) ? patch[i] : a_data[i]),"independent nonstrobed byte sentinel mismatch");
    }
    void drive_phy() {
        d.phy_cmd_ready=3;
        d.phy_cpl_valid=0; d.phy_cpl_write=0; d.phy_cpl_error=0;
        for (unsigned lane=0;lane<2;++lane) {
            Code code{}; d.phy_cpl_token[lane]=0;
            if (pending[lane]>=0) {
                const unsigned i=unsigned(pending[lane]);
                if (cycles>=flight[i].due) {
                    const auto& p=legs[i];
                    d.phy_cpl_valid|=1u<<lane;
                    d.phy_cpl_write|=unsigned(p.write)<<lane;
                    d.phy_cpl_error|=unsigned(p.error)<<lane;
                    d.phy_cpl_token[lane]=flight[i].token;
                    if (!p.write) code=backing[p.img];
                }
            }
            pack(d.phy_cpl_rcode[lane],code);
        }
    }
    void release(unsigned leg) {
        need(owed(leg)&&flight[leg].due==withheld,"fixture didn't actually hold original matched physical token");
        flight[leg].due=cycles;
    }

    void check_front() {
        const unsigned req_fire=d.slice_req_valid&d.slice_req_ready;
        const unsigned rsp_fire=d.slice_rsp_valid&d.slice_rsp_ready;
        need(req_fire==d.slice_req_fire&&rsp_fire==d.slice_rsp_fire
            &&d.slice_fg_req_fire==(d.fg_req_valid&d.fg_req_ready)
            &&d.slice_fg_rsp_fire==(d.fg_rsp_valid&d.fg_rsp_ready)
            &&d.slice_fg_rsp_match==d.slice_fg_rsp_fire,
            "true slice/foreground transfer taps are not both actual unmodified endpoints");
        if (req_fire==3) {
            need(!front[Old].accepted&&!front[Young].accepted&&d.slice_req_id[0]==same_id
                &&d.slice_req_id[1]==same_id&&d.slice_req_addr[0]!=d.slice_req_addr[1],
                "real two-slice equal-local-ID admission didn't retain distinct physical requests");
            ++same_id_shared;
        }
        for (unsigned p=0;p<2;++p) {
            if (owned[p]>=0) {
                const unsigned i=unsigned(owned[p]);
                const auto& f=front_specs[i];
                need(!bit(d.slice_req_ready,p)&&!bit(req_fire,p),"current held slice reused before true public retirement");
                if (f.deny) need(!bit(d.fg_req_valid,p),"locally rejected captured slice tuple offered lower foreground VALID");
                if (front[i].held) need(bit(d.slice_rsp_valid,p),"older held independent response withdrew");
                if (bit(d.slice_rsp_valid,p)) {
                    const bool error=f.deny||i==ReadError;
                    need(d.slice_rsp_id[p]==f.id&&d.slice_rsp_addr[p]==f.address
                        &&unpack<64>(d.slice_rsp_data[p])==front_data_expected(i)
                        &&bit(d.slice_rsp_error,p)==error&&bit(d.slice_rsp_poison,p)==error,
                        "slice completion doesn't retain original full address/local ID/error/poison/data");
                    if (f.deny) need(!bit(d.fg_req_valid,p)&&!bit(d.fg_rsp_valid,p),
                                     "local denied slice depended on a lower transaction");
                    else need(guard[f.lower].paid,"actual slice response presented before exact backend terminal");
                    if (bit(rsp_fire,p)) {
                        if (i==Young) {
                            need(owed(OldRead)&&!flight[OldRead].phy_done&&!front[Old].paid,
                                "younger slice did not actually retire ahead of older real PHY token");
                            ++young_before_old;
                        }
                        if (i==Peer) {
                            need(owed(RepairWrite)&&guard[GUpdate].accepted&&!flight[RepairWrite].native_done,
                                "independent peer did not retire while true patrol repair and same-beat foreground owed");
                            ++peer_during_repair;
                        }
                        if (i==ReadError) ++media_error_returns;
                        front[i].paid=true; front[i].held=false; owned[p]=-1; ++front_out[p];
                        denied+=unsigned(f.deny);
                    } else {
                        front[i].held=true; ++response_holds;
                        if (p==1&&i==Young&&bit(d.slice_req_valid,p)) {
                            need(queued[p]==int(WrongPartition)&&d.slice_req_id[p]!=f.id&&owed(OldRead),
                                "younger held response test lacked distinct genuinely queued new tuple");
                            ++queued_blocked;
                        }
                    }
                }
            } else {
                need(!bit(d.slice_rsp_valid,p),"unowned slice response");
                if (bit(req_fire,p)) {
                    need(queued[p]>=0,"actual input transfer did not match a queued original request");
                    const unsigned i=unsigned(queued[p]);
                    const auto& f=front_specs[i];
                    need(!front[i].accepted&&d.media_open&&f.port==p
                        &&d.slice_req_id[p]==f.id&&d.slice_req_addr[p]==f.address
                        &&d.slice_req_partition[p]==f.part&&bit(d.slice_req_write,p)==f.write
                        &&bit(d.slice_req_poison,p)==f.poison&&unpack<64>(d.slice_req_data[p])==patch
                        &&d.slice_req_strobe[p]==mask,
                        "real slice accepted a different original typed window/input tuple");
                    front[i].accepted=true; owned[p]=int(i); ++front_in[p];
                }
            }
        }
    }

    Data guard_read_data(unsigned g) const {
        return (guards[g].op==read) ? data_expected(guards[g].terminal) : Data{};
    }
    void check_guard() {
        for (unsigned p=0;p<3;++p) {
            if (p<2)
                need(bit(d.guard_req_valid,p)==bit(d.fg_req_valid,p)
                    &&bit(d.guard_req_ready,p)==bit(d.fg_req_ready,p)
                    &&bit(d.guard_rsp_valid,p)==bit(d.fg_rsp_valid,p)
                    &&bit(d.guard_rsp_ready,p)==bit(d.fg_rsp_ready,p),
                    "two slice adapters did not use the exact independent mounted P52 guard clients");
            if (bit(d.guard_req_valid,p)) {
                const unsigned i=pick(Guards,[&](unsigned k) {
                    const auto& g=guards[k];
                    return !guard[k].accepted&&g.port==p&&g.id==d.guard_req_tag[p]
                        &&g.op==d.guard_req_op[p]&&g.beat==d.guard_req_beat[p];
                },"unexpected actual raw guard offer (locally denied or wrong original port/tag/address)");
                const auto& g=guards[i];
                const bool w=g.op==write;
                const Data data=w ? patch : Data{};
                const Quad strobe=w ? mask : 0;
                need(unpack<64>(d.guard_req_data[p])==data&&d.guard_req_strobe[p]==strobe,
                    "actual guard READ was not normalized or WRITE lost the captured sparse payload");
                if (p<2)
                    need(owned[p]==int(g.front)&&front[g.front].accepted
                        &&d.fg_req_beat[p]==g.beat&&d.fg_req_tag[p]==g.id&&bit(d.fg_req_write,p)==w
                        &&d.fg_req_strobe[p]==strobe&&unpack<64>(d.fg_req_data[p])==data,
                        "same local ID or later requester field overwrote captured slice tuple");
                else need(runs==1&&patrol_cmds==1,"actual scrub guard offer lacked true trusted patrol permit/command");
                if (i==GUpdate||i==GPeer)
                    need(owed(RepairWrite)&&!flight[RepairWrite].native_done,
                        "same-beat/sibling foreground offer didn't overlap actual older repair token");
                if (i==GReadback)
                    need(front[Update].paid&&backing[3]==clean_merge,
                        "slice readback must use actual earlier acknowledged persisted encoded WRITE");
                if (bit(d.guard_req_ready,p)) {guard[i].accepted=true; ++guard_in[p];}
            }
            if (bit(d.guard_rsp_valid,p)) {
                const unsigned i=pick(Guards,[&](unsigned k) {
                    const auto& g=guards[k];
                    return guard[k].accepted&&!guard[k].paid&&g.port==p&&g.id==d.guard_rsp_tag[p]
                        &&g.op==d.guard_rsp_op[p];
                },"actual response not owned by right dedicated foreground/scrub client");
                const auto& g=guards[i];
                const Data data=guard_read_data(i);
                need(flight[g.terminal].native_done&&unpack<64>(d.guard_rsp_data[p])==data
                    &&bit(d.guard_rsp_corrected,p)==g.corrected&&bit(d.guard_rsp_error,p)==g.error,
                    "true guard terminal before matched physical/native result or wrong correction/data/error");
                if (p<2)
                    need(owned[p]==int(g.front)&&d.fg_rsp_tag[p]==g.id&&bit(d.fg_rsp_write,p)==(g.op==write)
                        &&unpack<64>(d.fg_rsp_data[p])==data&&bit(d.fg_rsp_corrected,p)==g.corrected
                        &&bit(d.fg_rsp_error,p)==g.error,"exact captured direction/local ID or raw tagged data was not preserved");
                if (bit(d.guard_rsp_ready,p)) {guard[i].paid=true; ++guard_out[p];}
            }
        }
    }

    void check_native() {
        if (owed(OldRead)&&flight[OldRead].due==withheld) {
            need(!bit(d.slice_rsp_valid,0)&&!flight[OldRead].native_done,
                "old equal-ID physical request incorrectly retired before its own actual PHY token");
            ++old_phy_hold;
        }
        if (owed(RepairWrite)&&flight[RepairWrite].due==withheld) {
            need(backing[3]==corrupt_a&&!d.patrol_rsp_valid,"RS repair got credit or changed modeled storage before owned ACK");
            ++repair_hold;
            if (guard[GUpdate].accepted) {
                need(!(d.native_req_valid&&!d.native_req_write&&d.native_req_beat==repair_beat)
                    &&!bit(d.slice_rsp_valid,0),
                    "guard offered same-beat native RMW READ before actual repair WRITE terminal");
                ++same_beat_fence;
            }
        }
        if (owed(MaskedWrite)&&flight[MaskedWrite].due==withheld) {
            need(backing[3]==clean_a&&!bit(d.slice_rsp_valid,0),
                "slice offered WRITE completion or modified model backing before actual sparse encoded WRITE ACK");
            ++masked_write_hold;
        }
        if (d.native_req_valid) {
            const unsigned i=pick(Legs,[&](unsigned k) {
                return guard[legs[k].g].accepted&&!flight[k].native&&beat_of(k)==d.native_req_beat
                    &&legs[k].write==bool(d.native_req_write);
            },"actual native offer not attributable to a legal earlier accepted guard operation");
            const auto& p=legs[i];
            if (i==RmwRead)
                need(flight[RepairWrite].native_done&&backing[3]==clean_a,
                    "same-beat native masked RMW READ offered before actual prior clean repair/native terminal");
            if (i==RepairWrite||i==MaskedWrite)
                need(flight[i-1].native_done,"encoded repair/RMW WRITE preceded its real old READ terminal");
            need(unpack<64>(d.native_req_data)==req_data_expected(i),
                "native encoded writer was not derived from known corrected or sparsely merged bytes");
            if (d.native_req_ready) {
                for (const auto& f:flight)
                    need(!f.native||f.native_done||f.native_tag!=d.native_req_tag,
                         "equal local slice ID escaped native ownership separation");
                flight[i].native=true; flight[i].native_tag=d.native_req_tag;
                native_r+=unsigned(!p.write); native_w+=unsigned(p.write);
            }
        }
        if (d.native_rsp_valid) {
            const unsigned i=pick(Legs,[&](unsigned k) {
                return flight[k].native&&!flight[k].native_done&&flight[k].native_tag==d.native_rsp_tag;
            },"actual native return did not echo an originally accepted independently tagged native debt");
            const auto& p=legs[i];
            need(flight[i].phy_done&&bool(d.native_rsp_write)==p.write
                &&bool(d.native_rsp_corrected)==p.corrected&&bool(d.native_rsp_error)==p.error
                &&unpack<64>(d.native_rsp_data)==data_expected(i),
                "actual native terminal lacked exact modeled matching PHY token/data/error/correction");
            if (d.native_rsp_ready) {
                flight[i].native_done=true; ++native_ret;
                native_ce+=unsigned(p.corrected); native_err+=unsigned(p.error);
            }
        }
    }

    void check_phy() {
        for (unsigned lane=0;lane<2;++lane) {
            const unsigned lane_mask=1u<<lane,op=d.phy_cmd_op[lane];
            if (d.phy_cpl_valid&d.phy_cpl_ready&lane_mask) {
                need(pending[lane]>=0,"modeled physical return without owned actual accepted CAS token");
                const unsigned i=unsigned(pending[lane]);
                const auto& p=legs[i]; auto& f=flight[i];
                need(!f.phy_done&&f.token==d.phy_cpl_token[lane]&&bit(d.phy_cpl_write,lane)==p.write
                    &&bit(d.phy_cpl_error,lane)==p.error,"actual matched physical echo identity lost");
                if (p.write) {
                    need(!p.error&&f.outbound==write_code(i)
                        &&backing[3]==(i==RepairWrite ? corrupt_a : clean_a),
                        "physical backing would update from something other than actual owed TX codeword");
                    backing[p.img]=f.outbound; ++committed;
                }
                f.phy_done=true; pending[lane]=-1; ++returns[lane];
            }
            if (!(d.phy_cmd_valid&lane_mask)||(op!=phy_rd&&op!=phy_wr)) continue;
            const unsigned beat=(((unsigned(d.phy_cmd_row[lane])*8+d.phy_cmd_bank[lane])*64+d.phy_cmd_col[lane])*2)+lane;
            const unsigned i=pick(Legs,[&](unsigned k) {
                return flight[k].native&&!flight[k].phy&&beat_of(k)==beat&&legs[k].write==(op==phy_wr);
            },"actual physical CAS offered without the exact native read/write ownership");
            const auto& p=legs[i];
            const Code sent=unpack<72>(d.phy_cmd_wcode[lane]);
            need(d.phy_cmd_row[lane]==0x5123&&d.phy_cmd_bank[lane]==5
                &&d.phy_cmd_col[lane]==((beat>>1)&63)&&sent==write_code(i),
                "transmitted physical address or independent 72-byte RS encoding differs");
            if (!(d.phy_cmd_ready&lane_mask)) continue;
            need(pending[lane]<0,"per-lane actual PHY token replaced before matched completion");
            auto& f=flight[i];
            f.phy=true; f.token=d.phy_cmd_token[lane]; f.outbound=sent;
            f.due=(i==OldRead||i==YoungRead||i==RepairWrite||i==MaskedWrite) ? withheld : cycles+4;
            pending[lane]=int(i); reads[lane]+=unsigned(!p.write); writes[lane]+=unsigned(p.write);
        }
    }

    void check_patrol() {
        if (d.patrol_run_valid&&d.patrol_run_ready) {
            need(!runs&&d.patrol_run_tag==patrol_tag&&d.patrol_run_start_addr==addr(repair_beat)
                &&d.patrol_run_end_addr==addr(repair_beat+1)&&d.patrol_run_max_attempts==1
                &&d.patrol_run_max_cycles==1600&&d.patrol_run_gap_cycles==1,
                "real trusted patrol acceptance not bounded to one known authorized beat");
            ++runs; run_cycle=cycles;
        }
        if (d.patrol_port_cmd_valid) {
            need(runs==1&&!patrol_cmds,"unexpected default, retried or out-of-scope actual P34 command offer");
            if (d.patrol_port_cmd_ready) ++patrol_cmds;
        }
        if (d.patrol_port_rsp_valid) {
            need(runs==1&&patrol_cmds==1&&!patrol_port_returns&&guard[GPatrol].paid
                &&d.patrol_port_rsp_addr==addr(repair_beat)&&d.patrol_port_rsp_status==port_repaired,
                "real P34 repaired status not derived from exact owned RS repair WR response");
            if (d.patrol_port_rsp_ready) ++patrol_port_returns;
        }
        if (saw_patrol_result) need(d.patrol_rsp_valid,"held true patrol result withdrawn");
        if (d.patrol_rsp_valid) {
            need(d.patrol_busy&&runs==1&&patrol_port_returns==1&&!patrol_results
                &&d.patrol_rsp_tag==patrol_tag&&d.patrol_rsp_status==run_done
                &&d.patrol_rsp_next_addr==addr(repair_beat+1)&&d.patrol_rsp_attempted==1
                &&d.patrol_rsp_clean==0&&d.patrol_rsp_repaired==1
                &&!d.patrol_rsp_failed_valid&&!d.patrol_rsp_failed_addr&&!d.patrol_rsp_port_status,
                "real finite one-beat P35 terminal not the original observed repaired prefix");
            if (!saw_patrol_result) {
                elapsed=d.patrol_rsp_elapsed_cycles;
                need(elapsed==cycles-run_cycle-1,"bounded P35 elapsed did not match actual old ownership");
            }
            need(elapsed==d.patrol_rsp_elapsed_cycles,"held typed patrol receipt changed");
            if (d.patrol_rsp_ready) ++patrol_results;
            else ++held_patrol;
        }
        saw_patrol_result=d.patrol_rsp_valid&&!d.patrol_rsp_ready;
    }

    void check_closed() {
        need(!d.media_open&&!d.media_format_fault&&d.media_format_ready&&!d.slice_req_ready
            &&!d.slice_req_fire&&!d.slice_rsp_valid&&!d.fg_req_valid&&!d.fg_req_ready&&!d.fg_rsp_valid
            &&!d.guard_req_valid&&!d.native_req_valid&&!d.patrol_run_ready&&!d.patrol_ctrl_ready
            &&!d.patrol_rsp_valid,"unbound P52/port accepted work on or before validated format declaration");
        for (unsigned p=0;p<2;++p)
            if (bit(d.phy_cmd_valid,p))
                need(d.phy_cmd_op[p]!=phy_rd&&d.phy_cmd_op[p]!=phy_wr,
                    "data CAS offered before genuine RS mount");
        if (d.slice_req_valid==3) ++cold_overlap;
        if (d.media_format_valid)
            need(d.media_format==1&&d.slice_req_valid==3&&d.slice_req_id[0]==d.slice_req_id[1],
                "explicit actual correct mount didn't overlap both held slice offers");
    }
    void wipe_offer(unsigned p) {
        d.slice_req_valid&=~(1u<<p);
        d.slice_req_write&=~(1u<<p);
        d.slice_req_poison&=~(1u<<p);
        d.slice_req_addr[p]=0x976500000001ULL;
        d.slice_req_id[p]=0x2e; d.slice_req_partition[p]=0;
        d.slice_req_strobe[p]=0; pack(d.slice_req_data[p],Data{});
        queued[p]=-1;
    }
    void tick() {
        need(cycles<watchdog,"bounded real two-slice mounted RS test watchdog");
        d.clk=0; drive_phy(); d.eval();
        const unsigned accepted=d.slice_req_valid&d.slice_req_ready;
        const bool mount=d.media_format_valid&&d.media_format_ready;
        if (!d.reset) {
            need(d.storage_format==1&&!d.slice_protocol_fault&&!d.guard_protocol_fault
                &&!d.phy_protocol_fault&&!d.refresh_overdue&&!d.patrol_control_fault
                &&!d.patrol_protocol_fault&&!d.patrol_paused,
                "unexpected mounted slice/guard/RS/finite patrol or refresh diagnostic");
            if (!mounts) check_closed();
            else {
                need(d.media_open&&!d.media_format_fault&&!d.media_format_ready&&!mount,
                    "actual immutable mounted RS ownership did not stay open");
                check_front(); check_guard(); check_native(); check_phy(); check_patrol();
            }
            if (mount) ++mounts;
        }
        d.clk=1; d.eval(); ++cycles;
        for (unsigned p=0;p<2;++p) if (bit(accepted,p)) wipe_offer(p);
    }
    void offer(unsigned i) {
        const auto& f=front_specs[i]; const unsigned p=f.port, b=1u<<p;
        need(!front[i].offered&&queued[p]<0&&!bit(d.slice_req_valid,p),
            "bad fixture tried to replace actual held input offer");
        queued[p]=int(i); front[i].offered=true;
        d.slice_req_id[p]=f.id; d.slice_req_addr[p]=f.address; d.slice_req_partition[p]=f.part;
        d.slice_req_strobe[p]=mask; pack(d.slice_req_data[p],patch);
        d.slice_req_write=(unsigned(d.slice_req_write)&~b)|(f.write ? b : 0);
        d.slice_req_poison=(unsigned(d.slice_req_poison)&~b)|(f.poison ? b : 0);
        d.slice_req_valid|=b;
    }
    void take(unsigned i,unsigned delay=hold) {
        const unsigned p=front_specs[i].port, b=1u<<p;
        until([&] {return visible(i);},"actual addressed slice response missing");
        for (unsigned n=0;n<delay;++n) tick();
        need(visible(i)&&!bit(d.slice_rsp_ready,p),"real slice response not actually held before transfer");
        d.slice_rsp_ready|=b;
        until([&] {return front[i].paid;},"true held addressed slice response did not accept");
        d.slice_rsp_ready&=~b;
    }
    void reset() {
        d.reset=1; d.clk=0;
        d.media_format_valid=0; d.media_format=0;
        d.slice_req_valid=0; d.slice_req_write=0; d.slice_req_poison=0; d.slice_rsp_ready=0;
        for (unsigned p=0;p<2;++p) wipe_offer(p);
        d.patrol_run_valid=0; d.patrol_run_tag=0; d.patrol_run_start_addr=0; d.patrol_run_end_addr=0;
        d.patrol_run_max_attempts=0; d.patrol_run_max_cycles=0; d.patrol_run_gap_cycles=0;
        d.foreground_busy=0; d.patrol_ctrl_valid=0; d.patrol_ctrl_tag=0; d.patrol_ctrl_op=0; d.patrol_rsp_ready=0;
        for (unsigned n=0;n<4;++n) tick();
        d.reset=0;
    }
    void run_overlap() {
        offer(Old); offer(Young);
        for (unsigned n=0;n<hold;++n) tick();
        d.media_format=1; d.media_format_valid=1;
        tick(); need(mounts==1&&!front[Old].accepted&&!front[Young].accepted,
                     "real actual RS declaration edge must not consume held slice input");
        d.media_format_valid=0;
        until([&] {return owed(OldRead)&&owed(YoungRead);},"same local ID on actual independent lanes not both physically owed");
        need(same_id_shared==1&&guard[GOld].accepted&&guard[GYoung].accepted
            &&flight[OldRead].native_tag!=flight[YoungRead].native_tag,
            "equal local slice ID didn't produce genuinely separate native ownership");
        release(YoungRead);
        until([&] {return visible(Young);},"actual younger opposite-lane response not available ahead of held old token");
        offer(WrongPartition);
        take(Young);
        need(queued_blocked>=hold&&owed(OldRead)&&!front[WrongPartition].accepted&&!front[Old].paid,
            "actual newly offered different partition tuple wasn't fenced through old held receipt edge");
        take(WrongPartition,2);
        for (unsigned n=0;n<hold;++n) tick();
        need(young_before_old==1&&owed(OldRead)&&!front[Old].paid,
            "older real physical debt didn't survive younger accepted result");
        release(OldRead); take(Old);

        for (const unsigned i:{unsigned(Poison),unsigned(Outside),unsigned(Alias),unsigned(Unaligned)}) {
            offer(i); take(i,2);
        }
        need(denied==5&&guard_in==std::array<unsigned,3>{{1,1,0}}
            &&native_r==2&&!native_w&&committed==0&&returns==std::array<unsigned,2>{{1,1}},
            "a poisoned/foreign/misaligned/adjacent/out-of-aperture slice escaped the local preflight");
    }
    void run_repair_and_patch() {
        d.patrol_run_tag=patrol_tag;
        d.patrol_run_start_addr=addr(repair_beat); d.patrol_run_end_addr=addr(repair_beat+1);
        d.patrol_run_max_attempts=1; d.patrol_run_max_cycles=1600; d.patrol_run_gap_cycles=1;
        d.patrol_run_valid=1;
        until([&] {return runs==1;},"actual P52 bounded repair run not admitted");
        d.patrol_run_valid=0;
        until([&] {return owed(RepairWrite);},"actual persistent RS double-interleave repair WRITE did not reach PHY");
        offer(Update);
        until([&] {return guard[GUpdate].accepted;},"younger exact same-beat masked write didn't actually queue behind RS repair");
        offer(Peer);
        take(Peer);
        for (unsigned n=0;n<hold;++n) tick();
        need(guard[GUpdate].accepted&&peer_during_repair==1&&owed(RepairWrite)&&!visible(Update)
            &&!flight[RmwRead].native&&same_beat_fence>=hold&&backing[3]==corrupt_a,
            "same-beat guard fence or independent peer progress never witnessed under true pending PHY ACK");
        release(RepairWrite);
        until([&] {return owed(MaskedWrite)&&d.patrol_rsp_valid;},"owned repair did not allow true following masked RMW and finite receipt");
        for (unsigned n=0;n<hold;++n) tick();
        need(masked_write_hold>=hold&&backing[3]==clean_a&&committed==1&&d.patrol_rsp_valid
            &&!visible(Update)&&!patrol_results,
            "true masked physical ACK did not gate held slice terminal after earlier repair");
        release(MaskedWrite); take(Update);
        // The P35 outer result was held; after the true native repair
        // terminal it need not block unrelated or same-beat foreground work.
        need(patrol_results==0&&d.patrol_rsp_valid&&backing[3]==clean_merge,
            "independent masked WRITE not modeled in backing while true patrol receipt remained held");
        offer(Readback); take(Readback);
        d.patrol_rsp_ready=1;
        until([&] {return patrol_results==1;},"true held finite patrol result did not accept");
        d.patrol_rsp_ready=0;

        offer(ReadError); take(ReadError);
        need(media_error_returns==1&&!d.slice_protocol_fault&&backing[2]==encode(error_data),
            "true physical error did not become one held zero-data poisoned/error owner result");
    }
public:
    void run() {
        initialize_media(); reset();
        run_overlap(); run_repair_and_patch();
        for (unsigned n=0;n<hold;++n) {
            tick();
            need(!d.slice_rsp_valid&&!d.fg_req_valid&&!d.guard_req_valid&&!d.native_req_valid
                &&!d.patrol_busy&&!d.patrol_rsp_valid&&!d.patrol_port_cmd_valid
                &&pending==std::array<int,2>{{-1,-1}},
                "unexpected automatic retry, default patrol or held request after true completion");
            ++quiet;
        }
        for (const auto& f:front) need(f.offered&&f.accepted&&f.paid,"authorized or locally rejected slice did not fully retire");
        for (const auto& g:guard) need(g.accepted&&g.paid,"real guard debt did not fully retire");
        for (const auto& f:flight)
            need(f.native&&f.phy&&f.phy_done&&f.native_done,"true raw leg not acquired/responded at each exact boundary");
        need(mounts==1&&cold_overlap>=hold&&same_id_shared==1&&young_before_old==1
            &&front_in==std::array<unsigned,2>{{6,5}}&&front_out==front_in&&denied==5
            &&guard_in==std::array<unsigned,3>{{3,3,1}}&&guard_out==guard_in
            &&native_r==7&&native_w==2&&native_ret==9&&native_ce==1&&native_err==1
            &&reads==std::array<unsigned,2>{{4,3}}&&writes==std::array<unsigned,2>{{2,0}}
            &&returns==std::array<unsigned,2>{{6,3}}&&committed==2&&backing[3]==clean_merge
            &&runs==1&&patrol_cmds==1&&patrol_port_returns==1&&patrol_results==1
            &&peer_during_repair==1&&media_error_returns==1&&same_beat_fence>=hold
            &&masked_write_hold>=hold&&held_patrol>=hold&&old_phy_hold>=hold&&quiet==hold,
            "two normal owners, five local rejects, independent RS repair, sparse merge and raw error ledger incomplete");
        d.final();
        std::cout<<"PASS hbm3e_rs_slice_backing_port checks="<<checks<<" cycles="<<cycles
            <<" mounts="<<mounts<<" cold_overlap="<<cold_overlap<<" equal_id_accept="<<same_id_shared
            <<" slice0="<<front_in[0]<<" slice1="<<front_in[1]<<" denied="<<denied
            <<" p0="<<guard_in[0]<<" p1="<<guard_in[1]<<" p2="<<guard_in[2]
            <<" native_reads="<<native_r<<" native_writes="<<native_w<<" native_returns="<<native_ret
            <<" native_corrected="<<native_ce<<" native_errors="<<native_err
            <<" phy_reads="<<reads[0]+reads[1]<<" phy_writes="<<writes[0]+writes[1]
            <<" phy_lane0="<<returns[0]<<" phy_lane1="<<returns[1]<<" model_commits="<<committed
            <<" out_of_order="<<young_before_old<<" queued_blocked="<<queued_blocked<<" response_holds="<<response_holds
            <<" old_phy_hold="<<old_phy_hold<<" repair_hold="<<repair_hold<<" same_beat_fence="<<same_beat_fence
            <<" peer_during_repair="<<peer_during_repair<<" masked_write_hold="<<masked_write_hold
            <<" patrol_runs="<<runs<<" patrol_repaired="<<patrol_results<<" held_patrol="<<held_patrol
            <<" media_error_returns="<<media_error_returns<<" quiet="<<quiet<<'\n';
    }
};
} // namespace

int main(int argc,char** argv) {
    Verilated::commandArgs(argc,argv);
    try { Bench b; b.run(); return 0; }
    catch (const std::exception& e) { std::cerr<<"test_hbm3e_rs_slice_backing_port: "<<e.what()<<'\n'; return 1; }
}
