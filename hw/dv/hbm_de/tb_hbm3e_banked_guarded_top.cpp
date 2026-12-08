// SPDX-License-Identifier: Apache-2.0
//
// Actual four-lane router, four unchanged guarded controllers and four
// independently modeled PHYs. Payload and ownership scoreboards are external.
#include "Vtb_hbm3e_banked_guarded_top.h"
#include <verilated.h>

#include <array>
#include <cstdint>
#include <iostream>
#include <limits>
#include <map>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using Byte=std::uint8_t;
using Word=std::uint32_t;
using Quad=std::uint64_t;
using Beat=std::array<Byte,64>;
using Code=std::array<Byte,72>;
constexpr unsigned nlanes=4,nclients=4,all=15,hold=9,max_cycles=3600;
constexpr unsigned never=std::numeric_limits<unsigned>::max();
enum Op {READ,WRITE};
enum Cmd {ACT,PRE,RD,WR,REF};
enum Id {Old,First1,First2,First3,Again1,Masked2,Again3,Duplicate,Audit2,Count};
enum Cut {NoCut,CommandCut,PhysicalCut,HostCut,DoneCut};
constexpr unsigned shared_tag=0x5a,peer_tag=0x72,audit_tag=0xc8;
constexpr unsigned local_beat(unsigned row,unsigned bank,unsigned col){return (row*8+bank)*64+col;}
constexpr unsigned global_beat(unsigned local,unsigned lane){return local*4+lane;}
constexpr unsigned common=local_beat(0x4123,3,0x32),elsewhere=local_beat(0x5065,5,0x17);
constexpr Quad mask=0xa50360814021030dULL;
static_assert(common>=1u<<23&&common<1u<<24&&elsewhere<1u<<24);
static_assert(global_beat(common,3)>=1u<<25&&global_beat(common,3)<1u<<26);
static_assert(mask!=0&&mask!=std::numeric_limits<Quad>::max());

constexpr bool bit(unsigned n,unsigned i){return (n&(1u<<i))!=0;}

Beat pattern(unsigned seed) {
    Beat result{};
    for(unsigned i=0;i<64;++i)
        result[i]=Byte(((seed+2)*0x6du)^((i+3)*0x79u)^(i>>3));
    return result;
}
Beat merged(Beat initial,const Beat& update,Quad strobe) {
    for(unsigned i=0;i<64;++i) if(strobe&(Quad(1)<<i)) initial[i]=update[i];
    return initial;
}
Code ecc(const Beat& data) {
    Code result{};
    for(unsigned w=0;w<8;++w) {
        std::array<unsigned,73> bits{};
        unsigned data_bit=0;
        for(unsigned p=1;p<=71;++p) if(p&(p-1)) {
            bits[p]=(data[w*8+data_bit/8]>>(data_bit%8))&1u;
            ++data_bit;
        }
        for(unsigned mask_bit=1;mask_bit<=64;mask_bit<<=1)
            for(unsigned p=1;p<=71;++p) if(p!=mask_bit&&(p&mask_bit)) bits[mask_bit]^=bits[p];
        for(unsigned p=1;p<=71;++p) bits[72]^=bits[p];
        for(unsigned p=0;p<72;++p) result[w*9+p/8]|=Byte(bits[p+1]<<(p%8));
    }
    return result;
}
template<std::size_t N,class Wide> std::array<Byte,N> unpack(const Wide& words) {
    std::array<Byte,N> data{};
    for(unsigned i=0;i<N;++i) data[i]=Byte(words[i/4]>>(8*(i%4)));
    return data;
}
template<std::size_t N,class Wide> void pack(Wide& words,const std::array<Byte,N>& data) {
    static_assert(N%4==0);
    for(unsigned i=0;i<N;i+=4)
        words[i/4]=Word(data[i])|(Word(data[i+1])<<8)|(Word(data[i+2])<<16)|(Word(data[i+3])<<24);
}

struct Job {
    unsigned client,tag,address,op;
    Beat bytes{};
    Quad strobe=0;
    Beat old{},expected{};
    unsigned lane() const {return address%4;}
    unsigned local() const {return address/4;}
};
Job read(unsigned client,unsigned tag,unsigned lane,unsigned location,const Beat& expected) {
    return {client,tag,global_beat(location,lane),READ,{},0,expected,expected};
}
std::array<Job,Count> plan() {
    const auto a=pattern(0x10),b=pattern(0x21),c=pattern(0x32),d=pattern(0x43);
    const auto update=pattern(0x69),final=merged(c,update,mask);
    return {{
       read(0,shared_tag,0,common,a),read(1,shared_tag,1,common,b),
       read(2,shared_tag,2,common,c),read(3,shared_tag,3,common,d),
       read(1,peer_tag,1,common,b),
       {2,peer_tag,global_beat(common,2),WRITE,update,mask,c,final},
       read(3,peer_tag,3,common,d),
       read(0,shared_tag,3,elsewhere,pattern(0x96)),
       read(2,audit_tag,2,common,final),
    }};
}

struct State {
    bool admitted=false,lane_admitted=false,lower_terminal=false,done=false;
    unsigned native_reads=0,native_writes=0,phy_reads=0,phy_writes=0;
};
struct Native {
    unsigned id,tag;
    bool write;
    bool cas=false,paid=false;
    unsigned token=0,due=never;
    Code code{};
};
struct WireCmd {
    unsigned op,bank,row,col,token;
    Code code;
    bool operator==(const WireCmd& a) const {
        return op==a.op&&bank==a.bank&&row==a.row&&col==a.col&&token==a.token&&code==a.code;
    }
};
struct WireRsp {
    unsigned op,tag;
    Beat data;
    bool corrected,error;
    bool operator==(const WireRsp& a) const {
        return op==a.op&&tag==a.tag&&data==a.data&&corrected==a.corrected&&error==a.error;
    }
};
class Sim {
    Vtb_hbm3e_banked_guarded_top d;
    const std::array<Job,Count> jobs=plan();
    std::array<State,Count> state{};
    std::array<std::optional<unsigned>,nclients> offers{};
    std::array<std::optional<Native>,nlanes> owed{};
    std::array<std::optional<WireCmd>,nlanes> held_cmd{};
    std::array<std::optional<WireRsp>,nclients> held_rsp{};
    std::array<std::array<std::optional<unsigned>,8>,nlanes> open_rows{};
    std::map<unsigned,Code> backing;
    std::array<unsigned,nlanes> lane_admits{},lane_results{},physical_reads{},physical_writes{},physical_returns{},refresh{};
    std::array<unsigned,nclients> host_admits{},host_results{};
    unsigned checks=0,cycles=0;
    Cut cut=NoCut;
    unsigned rsp_credits=all&~1u;
    bool hold_old_cmd=true,hold_old_return=true;
    unsigned command_samples=0,old_owed_samples=0,host_hold_samples=0,duplicate_blocks=0;
    unsigned command_peers=0,return_peers=0,command_peer_admits=0,return_peer_admits=0;
    unsigned refresh_while_cmd=0,refresh_while_return=0,rmw_commits=0,equal_live_peak=0;

    void need(bool yes,const char* what) {
        ++checks;
        if(!yes) throw std::runtime_error("cycle "+std::to_string(cycles)+" cut "+std::to_string(cut)+": "+what);
    }
    template<class Pred> void until(Pred done,const char* what) {
        for(unsigned i=0;i<720&&!done();++i) tick();
        need(done(),what);
    }
    template<class Pred> unsigned find(Pred matches,const char* what) {
        unsigned id=Count;
        for(unsigned j=0;j<Count;++j) if(matches(j)) {
            need(id==Count,"ambiguous independent real owner");id=j;
        }
        need(id<Count,what);
        return id;
    }
    unsigned owner(unsigned c,unsigned tag) {
        return find([&](unsigned i){
            return state[i].admitted&&!state[i].done&&jobs[i].client==c&&jobs[i].tag==tag;
        },"visible lower/upper tag has no independently admitted owning client");
    }
    void present(unsigned id) {
        const auto c=jobs.at(id).client;
        need(!offers[c]&&!state[id].admitted&&!state[id].done,"fixture replaced an unaccepted host offer or reused a job");
        offers[c]=id;
    }
    void seed() {
        for(unsigned i=Old;i<=First3;++i)
            backing.emplace(jobs[i].address,ecc(jobs[i].old));
        backing.emplace(jobs[Duplicate].address,ecc(jobs[Duplicate].old));
        for(unsigned i=Old;i<=First3;++i) for(unsigned k=i+1;k<=First3;++k)
            need(jobs[i].local()==jobs[k].local()&&jobs[i].lane()!=jobs[k].lane()&&jobs[i].tag==jobs[k].tag
                 &&jobs[i].client!=jobs[k].client&&jobs[i].old!=jobs[k].old,
                 "independent fixtures do not distinguish four lanes at same normalized beat and equal external tag");
        need(jobs[Masked2].old!=jobs[Masked2].expected&&jobs[Masked2].bytes!=jobs[Masked2].expected,
             "masked writer's new model would not distinguish strobe loss and old bytes");
        need(jobs[Duplicate].local()!=jobs[Old].local()&&jobs[Duplicate].lane()!=jobs[Old].lane()
             &&jobs[Duplicate].client==jobs[Old].client&&jobs[Duplicate].tag==jobs[Old].tag
             &&jobs[Duplicate].expected!=jobs[Old].expected,"duplicate turn is not a genuinely different physical destination");
    }

    void drive() {
        d.clk=0;d.req_valid=0;d.rsp_ready=rsp_credits;d.phy_cmd_ready=all;
        d.phy_cpl_valid=0;d.phy_cpl_error=0;
        for(unsigned c=0;c<nclients;++c) {
            d.req_op[c]=0;d.req_beat[c]=0;d.req_tag[c]=0;d.req_strobe[c]=0;
            if(offers[c]) {
                const auto& q=jobs[*offers[c]];
                d.req_valid|=1u<<c;
                d.req_op[c]=q.op;d.req_beat[c]=q.address;d.req_tag[c]=q.tag;d.req_strobe[c]=q.strobe;
                pack(d.req_data[c],q.bytes);
            } else pack(d.req_data[c],Beat{});
        }
        for(unsigned l=0;l<nlanes;++l) {
            Code code{};
            d.phy_cpl_token[l]=0;
            if(owed[l]&&owed[l]->cas&&!owed[l]->paid&&owed[l]->due<=cycles) {
                d.phy_cpl_valid|=1u<<l;d.phy_cpl_token[l]=owed[l]->token;
                if(!owed[l]->write) code=owed[l]->code;
            }
            pack(d.phy_cpl_rcode[l],code);
        }
        d.eval();
        // Ready is removed before the sampling edge of a genuine already offered RD.
        // ACT/PRE/REF on lane zero are not gated by this actuator.
        if(!d.reset&&hold_old_cmd&&bit(d.phy_cmd_valid,0)&&d.phy_cmd_op[0]==RD) {
            d.phy_cmd_ready=all&~1u;
            d.eval();
        }
    }

    void lower_ingress() {
        for(unsigned l=0;l<nlanes;++l) {
            const unsigned taken=d.lane_req_valid[l]&d.lane_req_ready[l];
            need(!taken||!(taken&(taken-1)),"one actual stock guard accepted multiple client offers");
            for(unsigned c=0;c<nclients;++c) if(bit(d.lane_req_valid[l],c)) {
                const auto i=owner(c,d.lane_req_tag[l][c]);
                const auto& q=jobs[i];
                need(!state[i].lane_admitted&&q.lane()==l&&d.lane_req_op[l][c]==q.op
                     &&d.lane_req_local[l][c]==q.local(),
                     "held router offer changed exact client/op or did not remove only the two lane bits");
                if(bit(taken,c)) {state[i].lane_admitted=true;++lane_admits[l];}
            }
        }
    }

    void native_ingress() {
        for(unsigned l=0;l<nlanes;++l) if(bit(d.native_req_valid,l)) {
            need(!owed[l],"fixture unexpectedly overlaps two native requests on one physical lane");
            const bool write=bit(d.native_req_write,l);
            const auto i=find([&](unsigned j) {
                const auto& x=state[j];const auto& q=jobs[j];
                if(!x.lane_admitted||x.done||q.lane()!=l||q.local()!=d.native_req_beat[l]) return false;
                return write?q.op==WRITE&&x.native_reads==1&&!x.native_writes:!x.native_reads&&!x.native_writes;
            },"native issue had no true authorized lane-local physical owner");
            need(unpack<64>(d.native_req_data[l])==(write?jobs[i].expected:Beat{}),
                 "actual native offer did not preserve full merged data or read-only shape");
            if(bit(d.native_req_ready,l))
                owed[l]=Native{i,unsigned(d.native_req_tag[l]),write,false,false,0,never,{}};
        }
    }

    void physical_commands() {
        for(unsigned l=0;l<nlanes;++l) {
            const bool v=bit(d.phy_cmd_valid,l), r=bit(d.phy_cmd_ready,l);
            const WireCmd q{d.phy_cmd_op[l],d.phy_cmd_bank[l],d.phy_cmd_row[l],d.phy_cmd_col[l],
                            d.phy_cmd_token[l],unpack<72>(d.phy_cmd_wcode[l])};
            if(held_cmd[l]) need(v&&q==*held_cmd[l],"physical command lost full row/bank/column/token/data while held");
            if(!v) continue;
            held_cmd[l]=(r?std::optional<WireCmd>{}:std::optional<WireCmd>{q});
            need(q.op<=REF&&q.bank<8,"unrecognized physical command/geometry");
            if(q.op==RD||q.op==WR) {
                need(owed[l]&&!owed[l]->cas,"physical CAS lacks its unique previously accepted native debt");
                auto& n=*owed[l];
                const auto& job=jobs[n.id];
                need(job.lane()==l&&job.local()==local_beat(q.row,q.bank,q.col)
                     &&q.op==(n.write?WR:RD)&&open_rows[l][q.bank]&&*open_rows[l][q.bank]==q.row
                     &&q.code==(n.write?ecc(job.expected):Code{}),
                     "actual lane/row/bank/column, ACT owner, direction or encoded merged write data differ");
                if(!r) {
                    need(l==0&&n.id==Old&&q.op==RD&&hold_old_cmd,
                         "unexpected physical command was backpressured");
                    if(cut==CommandCut) ++command_samples;
                    continue;
                }
                n.cas=true;n.token=q.token;n.code=n.write?q.code:backing.at(job.address);
                n.due=(n.id==Old&&hold_old_return)?never:cycles+4;
                if(n.write) {++physical_writes[l];++state[n.id].phy_writes;}
                else {++physical_reads[l];++state[n.id].phy_reads;}
                continue;
            }
            if(!r) continue;
            auto& row=open_rows[l][q.bank];
            if(q.op==ACT) {
                need(!row,"ACT issued into an open physical bank");
                row=q.row;
            } else if(q.op==PRE) {
                need(bool(row),"PRE issued into a closed physical bank");
                row.reset();
            } else {
                need(!row,"actual REF issued before its bank closed");
                ++refresh[l];
                if(l!=0&&cut==CommandCut&&bit(d.phy_cmd_valid,0)&&!bit(d.phy_cmd_ready,0)
                   &&d.phy_cmd_op[0]==RD) ++refresh_while_cmd;
                if(l!=0&&cut==PhysicalCut&&older_return_owed()) ++refresh_while_return;
            }
        }
    }

    void physical_returns_step() {
        for(unsigned l=0;l<nlanes;++l) if(bit(d.phy_cpl_valid,l)) {
            need(owed[l]&&owed[l]->cas&&!owed[l]->paid&&owed[l]->due<=cycles
                 &&d.phy_cpl_token[l]==owed[l]->token&&!bit(d.phy_cpl_error,l)
                 &&unpack<72>(d.phy_cpl_rcode[l])==(owed[l]->write?Code{}:owed[l]->code),
                 "physical return was not its original accepted exact token, direction or independent backing code");
            if(bit(d.phy_cpl_ready,l)) {
                auto& n=*owed[l];n.paid=true;++physical_returns[l];
                if(n.write) {
                    const auto& q=jobs[n.id];
                    need(n.id==Masked2&&n.code==ecc(q.expected)&&backing.at(q.address)==ecc(q.old),
                         "modeled masked write committed before its genuinely settled final WR or changed old media");
                    backing.at(q.address)=n.code;++rmw_commits;
                }
            }
        }
    }

    void native_egress() {
        for(unsigned l=0;l<nlanes;++l) if(bit(d.native_rsp_valid,l)) {
            need(owed[l]&&owed[l]->paid&&owed[l]->tag==d.native_rsp_tag[l]
                 &&owed[l]->write==bit(d.native_rsp_write,l)
                 &&!bit(d.native_rsp_error|d.native_rsp_corrected,l),
                 "native terminal changed actual matching physical ownership, tag or status");
            const auto& n=*owed[l];
            need(unpack<64>(d.native_rsp_data[l])==(n.write?Beat{}:jobs[n.id].old),
                 "native terminal did not carry the complete exact physical half with its own data");
            if(bit(d.native_rsp_ready,l)) {
                auto& x=state[n.id];
                if(n.write) ++x.native_writes;else ++x.native_reads;
                owed[l].reset();
            }
        }
    }

    bool paid_native(unsigned i) const {
        const auto& x=state[i]; const auto& q=jobs[i];
        return x.native_reads==1&&x.phy_reads==1
            &&x.native_writes==unsigned(q.op==WRITE)&&x.phy_writes==unsigned(q.op==WRITE);
    }
    void lower_egress() {
        for(unsigned l=0;l<nlanes;++l) for(unsigned c=0;c<nclients;++c)
            if(bit(d.lane_rsp_valid[l],c)) {
                const auto i=owner(c,d.lane_rsp_tag[l][c]);const auto& q=jobs[i];
                need(q.lane()==l&&d.lane_rsp_op[l][c]==q.op&&state[i].lane_admitted
                     &&!state[i].lower_terminal&&paid_native(i),
                     "real lower response lacked exact genuine native/physical owner and operation");
                if(bit(d.lane_rsp_ready[l],c)) {
                    need(bit(d.rsp_valid&d.rsp_ready,c)&&d.rsp_tag[c]==q.tag&&d.rsp_op[c]==q.op,
                         "router consumed actual lower result before matching public host acceptance");
                    state[i].lower_terminal=true;++lane_results[l];
                }
            }
    }

    void host_egress() {
        for(unsigned c=0;c<nclients;++c) {
            if(held_rsp[c]) need(bit(d.rsp_valid,c),"held host output withdrew VALID");
            if(!bit(d.rsp_valid,c)) continue;
            const auto i=owner(c,d.rsp_tag[c]); const auto& q=jobs[i];
            const WireRsp observed{d.rsp_op[c],d.rsp_tag[c],unpack<64>(d.rsp_data[c]),
                                   bit(d.rsp_corrected,c),bit(d.rsp_error,c)};
            need(observed.op==q.op&&observed.tag==q.tag&&observed.data==(q.op==READ?q.expected:Beat{})
                 &&!observed.corrected&&!observed.error&&paid_native(i)
                 &&bit(d.lane_rsp_valid[q.lane()],c)&&d.lane_rsp_tag[q.lane()][c]==q.tag,
                 "public result lost original owner, full bytes, lower identity or status");
            if(held_rsp[c]) need(*held_rsp[c]==observed,"public result mutated with consumer stalled");
            if(!bit(d.rsp_ready,c)) {
                need(!state[i].lower_terminal,"held host result silently released its actual lower ownership");
                held_rsp[c]=observed;
                if(i==Old&&cut==HostCut) ++host_hold_samples;
                continue;
            }
            need(state[i].lower_terminal,"public transfer lacked its matching actual lower response edge");
            state[i].done=true;++host_results[c];held_rsp[c].reset();
            if(i>=First1&&i<=First3) {
                need(cut==CommandCut&&!state[Old].done&&bit(d.phy_cmd_valid,0)&&!bit(d.phy_cmd_ready,0)
                     &&d.phy_cmd_op[0]==RD,"first peers did not complete while actual old lane-zero RD was held");
                command_peers|=1u<<q.lane();
            }
            if(i>=Again1&&i<=Again3) {
                need(cut==PhysicalCut&&older_return_owed(),
                     "second peers did not complete while actual old lane-zero completion was still physically owed");
                return_peers|=1u<<q.lane();
            }
        }
    }

    bool older_return_owed() const {
        return owed[0]&&owed[0]->id==Old&&owed[0]->cas&&!owed[0]->paid&&owed[0]->due==never;
    }
    void host_ingress() {
        for(unsigned c=0;c<nclients;++c) if(bit(d.req_valid,c)) {
            need(bool(offers[c]),"host VALID without a retained actual fixture offer");
            const auto i=*offers[c];const auto& q=jobs[i];
            if(i==Duplicate&&!state[Old].done) {
                need(!bit(d.req_ready,c),"same client and same external tag accepted before the actual old host edge");
                ++duplicate_blocks;
            }
            if(!bit(d.req_ready,c)) continue;
            need(!state[i].admitted&&d.req_tag[c]==q.tag&&d.req_beat[c]==q.address&&d.req_op[c]==q.op
                 &&d.req_strobe[c]==q.strobe&&unpack<64>(d.req_data[c])==q.bytes,
                 "actual accepted host tuple missing exact offered bytes or duplicate admission");
            for(unsigned j=0;j<Count;++j)
                need(!state[j].admitted||state[j].done||jobs[j].client!=c||jobs[j].tag!=q.tag,
                     "duplicate same-client external tag obtained two independent live credits");
            state[i].admitted=true;++host_admits[c];offers[c].reset();
            if(i>=First1&&i<=First3) {
                need(cut==CommandCut&&bit(d.phy_cmd_valid,0)&&!bit(d.phy_cmd_ready,0),
                     "first real peer ingress was not independent of the held lane-zero physical command");
                command_peer_admits|=1u<<q.lane();
            }
            if(i>=Again1&&i<=Again3) {
                need(cut==PhysicalCut&&older_return_owed(),
                     "second real peer ingress was not independent of the owed lane-zero return");
                return_peer_admits|=1u<<q.lane();
            }
        }
    }

    void tick() {
        need(cycles<max_cycles,"four-lane fixture exceeded bounded model cycles");
        drive();
        if(!d.reset) {
            need(!d.guard_protocol_fault&&!d.lane_guard_protocol_fault&&!d.router_protocol_fault
                 &&!d.refresh_overdue&&!d.phy_protocol_fault,"unowned/malformed physical or router diagnostic in legal run");
            if(cut==PhysicalCut&&older_return_owed()) {
                need(!bit(d.phy_cpl_valid|d.rsp_valid,0)&&!state[Old].lower_terminal,
                     "old return owed to a real token nevertheless became a fabricated upstream result");
                ++old_owed_samples;
            }
            lower_ingress();native_ingress();physical_commands();physical_returns_step();
            native_egress();lower_egress();host_egress();host_ingress();
            unsigned same=0;
            for(unsigned i=Old;i<=First3;++i) same+=unsigned(state[i].admitted&&!state[i].done);
            if(same>equal_live_peak) equal_live_peak=same;
        }
        d.clk=1;d.eval();++cycles;
    }

public:
    void run() {
        seed();
        d.reset=1;
        for(unsigned i=0;i<4;++i) tick();
        d.reset=0;
        present(Old);
        until([&]{return bool(held_cmd[0]);},"first true lane-zero RD never reached physical ready stall");
        need(state[Old].admitted&&state[Old].lane_admitted&&owed[0]&&owed[0]->id==Old
             &&!owed[0]->cas&&!physical_reads[0]&&held_cmd[0]->op==RD,
             "initial physical hold was not a genuine already admitted RD");

        cut=CommandCut;
        present(Duplicate);
        for(unsigned i=First1;i<=First3;++i) present(i);
        until([&]{return command_peers==14&&refresh_while_cmd>0;},
              "peers did not independently settle and accept a real refresh during held lane-zero command");
        need(command_peer_admits==14&&command_samples>=hold&&equal_live_peak==4&&!state[Duplicate].admitted
             &&!state[Old].done&&!physical_reads[0]&&held_cmd[0]&&!owed[0]->cas,
             "lane-zero physical command was paid early or equal tags could not coexist on distinct clients");
        hold_old_cmd=false;
        until([&]{return older_return_owed();},"original held lane-zero RD did not accept with a true distinct physical debt");

        cut=PhysicalCut;
        for(unsigned i=Again1;i<=Again3;++i) present(i);
        until([&]{return return_peers==14&&refresh_while_return>0;},
              "peers did not accept another real refresh and independently settle while lane-zero PHY return was owed");
        need(return_peer_admits==14&&older_return_owed()&&old_owed_samples>=hold&&!state[Old].done
             &&!state[Duplicate].admitted&&!physical_returns[0]&&rmw_commits==1
             &&backing.at(jobs[Masked2].address)==ecc(jobs[Masked2].expected),
             "separate physical return hold, masked WR or real peer ingress was lost");

        cut=HostCut;
        hold_old_return=false;
        owed[0]->due=cycles+1;
        until([&]{return bit(d.rsp_valid,0);},"true old lane-zero return never reached the original held host receipt");
        for(unsigned i=0;i<hold;++i) {
            need(bit(d.rsp_valid,0)&&!bit(d.rsp_ready,0)&&!state[Old].done&&!state[Old].lower_terminal
                 &&offers[0]&&*offers[0]==Duplicate&&!state[Duplicate].admitted&&physical_returns[0]==1,
                 "real old result was not held with duplicate same-client tag still outstanding");
            tick();
        }
        need(host_hold_samples==hold,"old immutable outward response did not have nine sampled no-credit cycles");
        rsp_credits=all;
        until([&]{return state[Old].done&&state[Duplicate].admitted;},
              "fresh same-client tag turn failed to open after true actual old response transfer");
        cut=DoneCut;
        until([&]{return state[Duplicate].done;},"new tag turn did not return its distinct lane-three full data");
        present(Audit2);
        until([&]{return state[Audit2].done;},"separate actual lane-two readback did not observe exact merged bytes");
        for(unsigned i=0;i<hold;++i) tick();

        for(unsigned l=0;l<nlanes;++l)
            need(!owed[l]&&!held_cmd[l]&&!held_rsp[l]&&!offers[l]&&refresh[l]>0,
                 "unclosed transport/credit or no real per-lane refresh in complete positive run");
        for(unsigned i=0;i<Count;++i)
            need(state[i].admitted&&state[i].lane_admitted&&state[i].lower_terminal&&state[i].done&&paid_native(i),
                 "a planned positive exact tuple did not reconcile host/guard/native/PHY/result ownership");
        for(unsigned l=0;l<nlanes;++l) {
            const auto& old=jobs[Old+l];
            need(backing.at(old.address)==ecc(l==2?jobs[Masked2].expected:old.old),
                 "true scoped masked write disturbed another physical lane sharing the normalized beat");
        }
        need(host_admits==std::array<unsigned,4>{2,2,3,2}&&host_results==host_admits
             &&lane_admits==std::array<unsigned,4>{1,2,3,3}&&lane_results==lane_admits
             &&physical_reads==std::array<unsigned,4>{1,2,3,3}&&physical_writes==std::array<unsigned,4>{0,0,1,0}
             &&physical_returns==std::array<unsigned,4>{1,2,4,3}&&duplicate_blocks>=3*hold
             &&!d.rsp_valid&&!d.lane_guard_protocol_fault&&!d.router_protocol_fault&&rmw_commits==1,
             "actual complete physical/host trace or masked-write visibility did not reconcile");
        d.final();
        std::cout<<"PASS hbm3e_banked_guarded_top checks="<<checks<<" cycles="<<cycles
            <<" host_jobs="<<Count<<" same_tag_live_peak="<<equal_live_peak
            <<" first_peer_admit_mask="<<command_peer_admits<<" first_peer_retire_mask="<<command_peers
            <<" second_peer_admit_mask="<<return_peer_admits<<" second_peer_retire_mask="<<return_peers
            <<" held_phy_cmd="<<command_samples<<" owed_phy_return="<<old_owed_samples<<" held_host="<<host_hold_samples
            <<" duplicate_blocks="<<duplicate_blocks<<" refresh_cmd_peers="<<refresh_while_cmd
            <<" refresh_return_peers="<<refresh_while_return<<" refresh0="<<refresh[0]<<" refresh1="<<refresh[1]
            <<" refresh2="<<refresh[2]<<" refresh3="<<refresh[3]
            <<" lane0_reads="<<physical_reads[0]<<" lane1_reads="<<physical_reads[1]
            <<" lane2_reads="<<physical_reads[2]<<" lane3_reads="<<physical_reads[3]
            <<" masked_writes="<<rmw_commits<<" physical_returns="
            <<physical_returns[0]+physical_returns[1]+physical_returns[2]+physical_returns[3]
            <<" turn_accepted="<<unsigned(state[Duplicate].done)<<" exact_mask_readback="<<unsigned(state[Audit2].done)<<"\n";
    }
};
}

int main(int argc,char** argv) {
    Verilated::commandArgs(argc,argv);
    try {Sim sim;sim.run();return 0;}
    catch(const std::exception& e) {std::cerr<<"hbm3e_banked_guarded_top: "<<e.what()<<'\n';return 1;}
}
