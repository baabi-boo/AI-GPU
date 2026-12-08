// SPDX-License-Identifier: Apache-2.0
#include "Vtb_dxa_v2_rv64_guarded_ordinary_dmem_top.h"
#include <verilated.h>
#include <array>
#include <cstdint>
#include <iostream>
#include <map>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using U=std::uint32_t;
using Q=std::uint64_t;
using Byte=std::uint8_t;
using Word=std::array<Byte,16>;
using Beat=std::array<Byte,64>;
using Code=std::array<Byte,72>;
using Top=Vtb_dxa_v2_rv64_guarded_ordinary_dmem_top;
constexpr Q base=0x20000,end=0x20400;
constexpr unsigned target=0x806, peer=0x807, concurrent=0x80b, hold=6;
constexpr bool bit(Q v,unsigned n){return (v>>n)&1u;}
constexpr Q byte_address(unsigned b,unsigned offset){return Q(b)*64+offset;}
template<std::size_t N,class W> std::array<Byte,N> take(const W& x){
    std::array<Byte,N> b{};for(unsigned i=0;i<N;++i)b[i]=Byte(x[i/4]>>(8*(i%4)));return b;
}
template<std::size_t N,class W> void pack(W& x,const std::array<Byte,N>& b){
    for(unsigned i=0;i<N/4;++i){x[i]=0;for(unsigned k=0;k<4;++k)x[i]|=U(b[4*i+k])<<(8*k);}
}
Beat initial(unsigned beat){
    Beat b{};for(unsigned i=0;i<b.size();++i)b[i]=Byte((19+73*beat+107*i)^(beat>>3)^((i+3)*17));return b;
}
Word motif(unsigned rev){
    Word w{};for(unsigned i=0;i<w.size();++i)w[i]=Byte((0x79u+13*i+34*rev)^((i+5)*43));return w;
}
Code ecc(const Beat& data){
    Code code{};
    for(unsigned lane=0;lane<8;++lane){
        std::array<unsigned,73> b{};unsigned k=0;
        for(unsigned p=1;p<=71;++p)if(p&(p-1)){b[p]=bit(data[8*lane+k/8],k%8);++k;}
        for(unsigned m=1;m<=64;m*=2)for(unsigned p=1;p<=71;++p)if(p!=m&&(p&m))b[m]^=b[p];
        for(unsigned p=1;p<=71;++p)b[72]^=b[p];
        for(unsigned i=0;i<72;++i)code[9*lane+i/8]|=Byte(b[i+1]<<(i%8));
    }
    return code;
}
struct Request {
    bool write;Q addr;Word data;unsigned strobe,attr,tag;
    bool operator==(const Request& b) const{
        return write==b.write&&addr==b.addr&&data==b.data&&strobe==b.strobe&&attr==b.attr&&tag==b.tag;
    }
    unsigned beat()const{return unsigned(addr>>6);}
    unsigned offset()const{return unsigned(addr&63);}
};
Request rd(unsigned b,unsigned o,unsigned tag,unsigned strobe=0xff){return {false,byte_address(b,o),{},strobe,0,tag};}
Request wr(unsigned b,unsigned o,unsigned tag,unsigned strobe,unsigned rev){return {true,byte_address(b,o),motif(rev),strobe,0,tag};}
Word extract(const Beat& b,unsigned off){
    Word w{};for(unsigned i=0;i<w.size();++i)w[i]=b[off+i];return w;
}
Beat combine(Beat before,const Request& x){
    for(unsigned i=0;i<16;++i)if(bit(x.strobe,i))before[x.offset()+i]=x.data[i];
    return before;
}
struct Return {unsigned tag;Word data;bool operator==(const Return& b)const{return tag==b.tag&&data==b.data;}};
struct Fault {unsigned status,port,tag,op;Q addr;};
enum class Mode {clean, correct_one, read_error, prepare_error, write_error, wrong, late, invalid};
struct Owned {
    Request req;
    unsigned port;
    Mode mode;
    Beat before{}, after{};
    unsigned guard_tag=0;
    bool guard_issued=false, read_paid=false, write_paid=false, lower_paid=false, suppressed=false;
    bool memory_error()const{return mode==Mode::read_error||mode==Mode::prepare_error||mode==Mode::write_error;}
    bool success()const{return !memory_error()&&!suppressed;}
};
struct Audit {unsigned beat,tag;Beat expected;bool issued=false,native_paid=false;};
struct Native {
    unsigned beat,tag;
    bool audit,write,error,corrected;
    Beat data;
    bool cmd=false,physical_paid=false;
};
struct Phy {unsigned native_tag,token,due;Code code;};
struct Counts {
    unsigned checks=0,cycles=0,resets=0;
    std::array<unsigned,2> stock{},returns{};
    unsigned guard_req=0,guard_rsp=0, audit_req=0,audit_rsp=0,native_reads=0,native_writes=0;
    unsigned cas_reads=0,cas_writes=0, read_phy=0,write_phy=0,phy_errors=0, rsp_native=0;
    unsigned write_commits=0,corrected=0,flush=0,noops=0,held_write=0,held_stock=0;
    unsigned diagnostic=0,echoes=0,overlapping_audits=0,rounds=0;
};

class Bench {
    Top d;
    Counts n;
    std::string where;
    Mode mode=Mode::clean;
    std::array<std::optional<Request>,2> requests;
    std::array<std::optional<Return>,2> held;
    std::optional<Owned> own;
    std::optional<Audit> audit;
    std::optional<Fault> expected_fault;
    std::array<std::optional<Phy>,2> phy;
    std::map<unsigned,Native> native;
    std::map<unsigned,Beat> backing;
    bool hold_write=false,hold_stock_phy=false;
    unsigned took_stock=0,took_return=0;
    void need(bool result,const char* message){
        ++n.checks;if(!result)throw std::runtime_error(where+" cycle="+std::to_string(n.cycles)+": "+message);
    }
    Beat stored(unsigned b)const{
        const auto it=backing.find(b);return it==backing.end()?initial(b):it->second;
    }
    void drive_phy(){
        d.phy_cmd_ready=3;d.phy_cpl_valid=0;d.phy_cpl_error=0;
        for(unsigned l=0;l<2;++l){
            Code data{};d.phy_cpl_token[l]=0;
            if(phy[l]&&cycles_due(*phy[l])){
                const auto& x=native.at(phy[l]->native_tag);
                if(x.audit||(!hold_stock_phy&&(!x.write||!hold_write))){
                    d.phy_cpl_valid|=1u<<l;d.phy_cpl_error|=unsigned(x.error)<<l;
                    d.phy_cpl_token[l]=phy[l]->token;
                    if(!x.write&&!x.error){data=ecc(stored(x.beat));if(x.corrected)data[2]^=1;}
                }
            }
            pack(d.phy_cpl_rcode[l],data);
        }
    }
    bool cycles_due(const Phy& f)const{return n.cycles>=f.due;}
    void eval(){d.clk=0;drive_phy();d.eval();}
    void edge(){d.clk=1;d.eval();++n.cycles;}
    void step(unsigned k){while(k--)tick();}
    template<class F>void until(F ready,const char* why){
        for(unsigned k=0;k<700&&!ready();++k){tick();}
        need(ready(),why);
    }

    void cold(const char* test,Mode m=Mode::clean){
        where=test;mode=m;requests={};held={};own.reset();audit.reset();expected_fault.reset();phy={};native.clear();backing.clear();
        hold_write=hold_stock_phy=false;took_stock=took_return=0;
        d.reset=1;d.cpu_valid=d.cpu_write=0;d.cpu_return_ready=3;d.use_stock_flush=d.flush_req=0;
        d.guard_request_allow=1;d.injected_echo_valid=0;d.injected_echo_op=0;d.injected_echo_tag=0;d.fault_ready=0;
        d.audit_valid=0;d.audit_beat=0;d.audit_tag=0;d.audit_rsp_ready=1;
        for(unsigned p=0;p<2;++p){
            d.cpu_word[p]=d.cpu_attr[p]=d.cpu_strobe[p]=d.cpu_tag[p]=0;pack(d.cpu_data[p],Word{});
        }
        eval();edge();eval();edge();d.reset=0;eval();++n.resets;
        need(d.owner_drained&&d.ingress_empty&&!d.quarantined&&!d.protocol_fault&&!d.fault_valid,
             "coordinated router/HBM/PHY reset failed to make clean stock transport idle");
    }
    void queue(unsigned p,const Request& q){
        need(!requests[p]&&!(p==1&&d.use_stock_flush)&&(q.addr&15)==0,"driver attempted to overwrite a held or unaligned stock request");
        requests[p]=q;d.cpu_valid|=1u<<p;
        d.cpu_write=(d.cpu_write&~(1u<<p))|(unsigned(q.write)<<p);
        d.cpu_word[p]=q.addr/16;d.cpu_attr[p]=q.attr;d.cpu_strobe[p]=q.strobe;d.cpu_tag[p]=q.tag;
        pack(d.cpu_data[p],q.data);eval();
    }
    void ready(unsigned p,bool enable){
        d.cpu_return_ready=(d.cpu_return_ready&~(1u<<p))|(unsigned(enable)<<p);eval();
    }
    void offer_audit(unsigned b,unsigned tag){
        need(!audit&&!d.audit_valid,"independent guard client already has an old request");
        audit=Audit{b,tag,stored(b)};d.audit_valid=1;d.audit_beat=b;d.audit_tag=tag;eval();
    }
    Request stock(unsigned p)const{
        return {bit(d.stock_write,p),Q(d.stock_word[p])*16,take<16>(d.stock_data[p]),d.stock_strobe[p],d.stock_attr[p],d.stock_tag[p]};
    }
    void stock_returns(){
        for(unsigned p=0;p<2;++p){
            const bool expected=own&&own->port==p&&own->lower_paid&&!own->req.write&&own->success();
            need(bool(bit(d.stock_rsp_valid,p))==expected,"unexpected stock success, posted-write reply, wrong port or missing clean registered data");
            const Return r{d.stock_rsp_tag[p],take<16>(d.stock_rsp_data[p])};
            if(held[p])need(expected&&r==*held[p],"held stock result lost its complete tag/data or withdrew VALID");
            if(!expected)continue;
            need(r.tag==own->req.tag&&r.data==(own->req.attr==1?Word{}:extract(own->before,own->req.offset())),
                 "stock response changed the selected native word or full original tag");
            need(!d.owner_drained,"unpaid original stock response certified owner retirement");
            if(bit(d.stock_rsp_ready,p)){
                took_return|=1u<<p;++n.returns[p];if(own->req.attr==1)++n.flush;
                own.reset();held[p].reset();
            }else{held[p]=r;++n.held_stock;}
        }
    }
    void observe_fault(){
        if(!expected_fault)need(!d.fault_valid&&!d.quarantined&&!d.protocol_fault,"healthy path raised an unrelated Dmem fault");
        if(d.quarantined)need(!d.owner_drained&&!d.stock_ready,"quarantine offered true retirement or new stock admission");
        if(d.fault_valid){
            need(expected_fault&&d.fault_status==expected_fault->status&&d.fault_port==expected_fault->port
                 &&d.fault_tag==expected_fault->tag&&d.fault_op==expected_fault->op&&d.fault_addr==expected_fault->addr,
                 "held typed fault did not expose the real owning native tuple");
            if(d.fault_ready)++n.diagnostic;
        }
    }
    void stock_requests(){
        for(unsigned p=0;p<2;++p){
            const auto q=stock(p);
            if(d.use_stock_flush&&p==1){
                if(bit(d.stock_valid,p))need(q==Request{false,0,{},1,1,1},"fixture stock DCR token lost exact genuine native encoding");
            }else need(bool(bit(d.stock_valid,p))==bool(requests[p])&&(!requests[p]||q==*requests[p]),
                       "native fixture overwrote a held request");
            if(!bit(d.stock_valid&d.stock_ready,p))continue;
            need(!own&&took_stock==0,"one registered escrow accepted more than one physical stock request");
            ++n.stock[p];took_stock|=1u<<p;
            if(mode==Mode::invalid)continue;
            if(q.write&&!q.strobe){++n.noops;continue;}
            own=Owned{q,p,mode,stored(q.beat()),combine(stored(q.beat()),q)};
            if(q.attr==1)own->lower_paid=true;
        }
    }
    void guard_requests(){
        if(d.mem_req_valid){
            need(own&&!own->guard_issued&&own->req.attr==0,"guard offered without a fresh accepted ordinary-owner escrow");
            const auto& q=own->req;
            Beat payload{};
            for(unsigned i=0;i<16;++i)if(q.write)payload[q.offset()+i]=q.data[i];
            need(d.mem_req_op==unsigned(q.write)&&d.mem_req_beat==q.beat()
                &&d.mem_req_strobe==(q.write?(Q(q.strobe)<<q.offset()):0)&&take<64>(d.mem_req_data)==payload,
                 "guard request did not place native data/byte enables in the correct full physical beat");
            if(d.mem_req_fire){own->guard_issued=true;own->guard_tag=d.mem_req_tag;++n.guard_req;}
        }
        if(d.audit_valid&&d.audit_ready){
            need(audit&&!audit->issued&&d.audit_beat==audit->beat&&d.audit_tag==audit->tag,"independent actual guard read was not this audit");
            audit->issued=true;++n.audit_req;
        }
    }
    void guard_returns(){
        bool commit=false,corrected=false;
        if(d.injected_echo_fire){
            need(expected_fault&&expected_fault->status==4,"test injected an extra guard echo outside negative case");
            ++n.echoes;
            if(mode==Mode::wrong){need(own&&own->guard_issued&&!own->lower_paid,"wrong echo failed to overlap true old guard debt");own->suppressed=true;}
        }
        if(d.real_rsp_valid){
            need(own&&own->guard_issued&&!own->lower_paid&&own->read_paid
                 &&d.real_rsp_op==unsigned(own->req.write)&&d.real_rsp_tag==own->guard_tag
                 &&bool(d.real_rsp_error)==own->memory_error()&&bool(d.real_rsp_corrected)==(own->mode==Mode::correct_one)
                 &&take<64>(d.real_rsp_data)==((own->req.write||own->memory_error())?Beat{}:own->before),
                 "true guard terminal did not match exact previous client tag/operation and native outcome");
            if(own->req.write&&own->mode!=Mode::prepare_error)need(own->write_paid,"guard write acknowledged before a matching true final native completion");
            if(d.real_rsp_ready){
                ++n.guard_rsp;own->lower_paid=true;
                commit=own->req.write&&own->success();
                corrected=d.real_rsp_corrected&&own->success();
                if(own->req.write||!own->success())own.reset();
            }
        }
        need(bool(d.write_commit_pulse)==commit&&bool(d.corrected_pulse)==corrected,
             "write retirement/correction pulse bypassed expected true lower terminal");
        n.write_commits+=unsigned(commit);n.corrected+=unsigned(corrected);
        if(d.audit_rsp_valid){
            need(audit&&audit->native_paid&&d.audit_rsp_op==0&&d.audit_rsp_tag==audit->tag
                 &&!d.audit_rsp_error&&!d.audit_rsp_corrected&&take<64>(d.audit_rsp_data)==audit->expected,
                 "independent real guard audit failed to return all 64 physical bytes or exact tag");
            if(d.audit_rsp_ready){++n.audit_rsp;if(own&&hold_write)++n.overlapping_audits;audit.reset();}
        }
    }

    void native_request(){
        if(!d.native_req_valid)return;
        const unsigned b=d.native_req_beat,tag=d.native_req_tag;
        const bool wr=d.native_req_write;
        const bool auditing=audit&&audit->issued&&audit->beat==b;
        Beat data{};bool error=false,correct=false;
        if(auditing){
            need(!wr&&!audit->native_paid,"independent audit unexpectedly became a write or duplicate");data=audit->expected;
        }else{
            need(own&&own->guard_issued&&!own->lower_paid&&b==own->req.beat(),"native demand is not a true current guard lease");
            if(wr){
                need(own->req.write&&own->read_paid&&!own->write_paid&&own->mode!=Mode::prepare_error,
                     "physical write escaped clean completed RMW read");
                data=own->after;error=own->mode==Mode::write_error;
            }else{
                need(!own->read_paid,"duplicate native read for a stock escrow");
                data=own->before;error=own->mode==Mode::read_error||own->mode==Mode::prepare_error;
                correct=own->mode==Mode::correct_one;
            }
        }
        need(take<64>(d.native_req_data)==(wr?data:Beat{}),"real guard did not build the exact 64-byte merged/native request");
        if(!d.native_req_ready)return;
        need(native.emplace(tag,Native{b,tag,auditing,wr,error,correct,data}).second,"native controller reused a live full tag");
        if(wr)++n.native_writes;else ++n.native_reads;
    }
    void phy_transfer(){
        for(unsigned l=0;l<2;++l){
            if(bit(d.phy_cpl_valid&d.phy_cpl_ready,l)){
                need(phy[l]&&native.count(phy[l]->native_tag)==1,"unowned physical return echoed a token");
                const auto y=*phy[l];auto& x=native.at(y.native_tag);
                need(!x.physical_paid&&y.token==d.phy_cpl_token[l]&&x.error==bit(d.phy_cpl_error,l),
                     "model tried to complete wrong/already paid PHY command");
                if(x.write){if(!x.error)backing[x.beat]=x.data;++n.write_phy;}else ++n.read_phy;
                if(x.error)++n.phy_errors;
                x.physical_paid=true;phy[l].reset();
            }
            if(!bit(d.phy_cmd_valid&d.phy_cmd_ready,l))continue;
            const unsigned op=d.phy_cmd_op[l];if(op!=2&&op!=3)continue;
            const unsigned b=(((unsigned(d.phy_cmd_row[l])*8+d.phy_cmd_bank[l])*64+d.phy_cmd_col[l])*2)+l;
            auto match=native.end();
            for(auto it=native.begin();it!=native.end();++it){
                const auto& x=it->second;
                if(!x.cmd&&x.beat==b&&x.write==(op==3)){
                    need(match==native.end(),"ambiguous real native owner at physical CAS");match=it;
                }
            }
            need(!phy[l]&&match!=native.end(),"real physical CAS escaped its native address/direction/debt");
            auto& x=match->second;x.cmd=true;
            if(x.write){need(take<72>(d.phy_cmd_wcode[l])==ecc(x.data),"actual controller lost preserved bytes or ECC in physical WR");++n.cas_writes;}
            else ++n.cas_reads;
            phy[l]=Phy{x.tag,d.phy_cmd_token[l],n.cycles+3,take<72>(d.phy_cmd_wcode[l])};
        }
    }
    void native_return(){
        if(!d.native_rsp_valid)return;
        const auto it=native.find(d.native_rsp_tag);
        need(it!=native.end()&&it->second.physical_paid,"real native reply appeared before its complete actual PHY handshake");
        const auto& x=it->second;
        need(bool(d.native_rsp_write)==x.write&&bool(d.native_rsp_error)==x.error
             &&bool(d.native_rsp_corrected)==x.corrected&&take<64>(d.native_rsp_data)==((x.error||x.write)?Beat{}:x.data),
             "native controller reply lost exact physical token outcome, correction or data");
        if(!d.native_rsp_ready)return;
        if(x.audit){need(audit&&!audit->native_paid,"duplicate old typed audit reply");audit->native_paid=true;}
        else{
            need(own&&own->req.beat()==x.beat,"native echo paid different stock escrow");
            if(x.write){need(!own->write_paid,"duplicate physical write ack");own->write_paid=true;}
            else {need(!own->read_paid,"duplicate physical read ack");own->read_paid=true;}
        }
        ++n.rsp_native;native.erase(it);
    }
    void tick(){
        need(n.cycles<10000,"global bounded P67 native watchdog");
        eval();took_stock=took_return=0;
        need(bool(d.ingress_empty)==!d.stock_valid,"native ingress-empty changed meaning from external offers");
        need(!d.guard_protocol_fault&&!d.phy_protocol_fault&&!d.refresh_overdue&&!d.flush_unexpected_cpu_rsp,
             "unchanged guarded scheduler or stock DCR reported an unrelated fault");
        if(own||d.stock_valid||d.real_rsp_valid)need(!d.owner_drained,"live old stock/guard debt claimed early owner-drained");
        const bool took_audit=d.audit_valid&&d.audit_ready;
        stock_returns();observe_fault();guard_requests();native_request();phy_transfer();native_return();guard_returns();stock_requests();
        edge();
        for(unsigned p=0;p<2;++p)if(bit(took_stock,p)&&!(p==1&&d.use_stock_flush)){
            requests[p].reset();d.cpu_valid&=~(1u<<p);
        }
        if(took_audit)d.audit_valid=0;
        eval();
    }
    void submit(unsigned p,const Request& x){
        queue(p,x);until([&]{return !requests[p];},"native stock request was not genuinely accepted");
    }
    void quiet(){
        until([&]{return d.owner_drained&&!own&&!audit&&native.empty()&&!phy[0]&&!phy[1];},
              "healthy native/guard/PHY and original stock return ledgers did not settle");
    }
    void read(unsigned p,const Request& x){
        const auto old=n.returns[p];submit(p,x);
        until([&]{return n.returns[p]==old+1;},"word read did not return exactly once to owning original stock port");
    }
    void receipt(){
        until([&]{return d.fault_valid;},"expected typed held fault did not materialize");
        for(unsigned k=0;k<hold;++k){need(d.fault_valid&&d.quarantined&&!d.owner_drained,"diagnostic hold granted ownership eligibility");tick();}
        const auto old=n.diagnostic;d.fault_ready=1;
        until([&]{return n.diagnostic==old+1;},"typed fault sink did not accept real held record");
        d.fault_ready=0;eval();need(!d.fault_valid&&d.quarantined&&!d.owner_drained,"accepted error illegally released quarantined memory grant");
    }

    void fair_reads(){
        ready(0,false);ready(1,false);
        queue(0,rd(target,16,0x1a));queue(1,rd(peer,32,0x1a));
        until([&]{return !requests[0]||!requests[1];},"no native winner for simultaneous same-full-tag ports");
        need(!requests[0]&&requests[1],"native initial priority did not choose exactly one physical stock port");
        until([&]{return bit(d.stock_rsp_valid,0);},"first delayed stock read never offered");
        for(unsigned k=0;k<hold;++k){
            need(requests[1]&&!d.stock_ready&&d.stock_rsp_valid==1&&!d.owner_drained,
                 "unpaid port0 result failed to hold sibling request in one escrow");tick();
        }
        ready(0,true);tick();need(took_return==1,"held first result was not paid exactly to port0");
        queue(0,rd(target,0,0x1c));
        until([&]{return !requests[0]||!requests[1];},"neither competing port could acquire released escrow");
        need(requests[0]&&!requests[1],"round-robin failed to advance away from just-served port0");++n.rounds;
        until([&]{return bit(d.stock_rsp_valid,1);},"held sibling stock result never offered");
        for(unsigned k=0;k<hold;++k){
            need(requests[0]&&!d.stock_ready&&d.stock_rsp_valid==2&&!d.owner_drained,
                 "unpaid port1 result failed to hold sibling request in one escrow");tick();
        }
        ready(1,true);tick();need(took_return==2,"held sibling result was not paid exactly to port1");
        queue(1,rd(peer,48,0x1c));
        until([&]{return !requests[0]||!requests[1];},"both contenders stalled after port1 return");
        need(!requests[0]&&requests[1],"round-robin failed to advance away from just-served port1");++n.rounds;
        quiet();
        need(n.returns[0]==2&&n.returns[1]==2,"round-robin repeated or dropped an equal numeric tag on distinct stock ports");
    }
    void healthy(){
        cold("paired stock ports, real masked RMW, independent physical audit and real DCR fence");
        fair_reads();
        mode=Mode::correct_one;read(1,rd(target,16,0x12,0));mode=Mode::clean;
        need(n.corrected==1&&n.phy_errors==0,"single-bit PHY corruption was not actually corrected through the true lower path");
        const auto guard_before=n.guard_req;
        submit(0,wr(target,32,0x12,0,1));quiet();
        need(n.guard_req==guard_before&&n.noops==1&&!n.write_commits,"in-range zero-mask posted request did not remain genuinely local");
        offer_audit(target,0x91);until([&]{return !audit;},"no true full-beat audit before masked stock write");
        const auto before=stored(target);
        const auto q=wr(target,48,0x1e,0x95a3,3);
        const auto expected=combine(before,q);
        hold_write=true;d.guard_request_allow=0;
        submit(0,q);
        until([&]{return d.mem_req_valid;},"stock write did not create a real masked guard offer");
        const unsigned token=d.mem_req_tag;
        for(unsigned k=0;k<hold;++k){
            need(d.mem_req_valid&&!d.mem_req_ready&&d.mem_req_tag==token&&!d.owner_drained,
                 "held guarded payload lost its request identity or unsafe retirement");tick();
        }
        d.use_stock_flush=1;d.flush_req=1;d.guard_request_allow=1;
        const auto parked=[&]{return phy[target&1]&&native.at(phy[target&1]->native_tag).write;};
        until([&]{return parked()&&bit(d.stock_valid,1);},"real final physical WR or actual queued stock DCR token absent");
        offer_audit(concurrent,0x92);
        until([&]{return !audit;},"disjoint guard client did not progress through true controller during held RMW final WR");
        need(n.overlapping_audits==1&&parked(),"disjoint audit was not independent of actually owed physical WR");
        for(unsigned k=0;k<hold;++k){
            need(parked()&&bit(d.stock_valid,1)&&!bit(d.stock_ready,1)&&!d.stock_rsp_valid&&!d.real_rsp_valid
                 &&!d.owner_drained&&!d.write_commit_pulse&&!d.flush_done&&stored(target)==before,
                 "queued stock fence bypassed the clean final guarded WR ACK or old bytes changed prematurely");
            ++n.held_write;tick();
        }
        hold_write=false;
        until([&]{return n.write_commits==1;},"matched final WR never produced real stock posted-write retirement");
        until([&]{return d.flush_done;},"real L1-only unmodified stock DCR did not consume its exact local fence return");
        const auto total_guard=n.guard_req;
        for(unsigned k=0;k<hold;++k){
            need(d.flush_done&&n.flush==1&&n.guard_req==total_guard&&n.write_commits==1,
                 "held DCR request generated duplicate response or fabricated lower HBM operation");tick();
        }
        d.flush_req=0;step(2);need(!d.flush_done,"actual stock DCR did not rearm after request drop");d.use_stock_flush=0;
        need(stored(target)==expected,"full-beat RMW did not preserve every unstrobed physical byte");
        offer_audit(target,0x93);until([&]{return !audit;},"new full physical beat did not independently read back");
        read(1,rd(target,48,0x1e));read(0,rd(target,16,0x14));
        offer_audit(peer,0x94);until([&]{return !audit;},"neighbor full physical beat did not independently read back");
        need(stored(peer)==initial(peer)&&n.write_commits==1&&n.flush==1&&n.held_write==hold,
             "healthy write, audit, no-op or true fence ledger did not close exactly");
        quiet();
    }

    void media_fault(Mode m){
        const bool prep=m==Mode::prepare_error,wr_error=m==Mode::write_error;
        cold(prep?"matching native RMW-read PHY failure":wr_error?"matching real final WR PHY failure":"matching read PHY failure",m);
        const unsigned p=prep?0:1;
        const auto q=(prep||wr_error)?wr(target,32,0x1c,0xd527,7):rd(peer,48,0x1e);
        expected_fault=Fault{3,p,q.tag,unsigned(q.write),q.addr};
        const auto old_wr=n.cas_writes,old_err=n.phy_errors,old_commits=n.write_commits,old_guard=n.guard_rsp;
        const auto old_returns=n.returns;
        submit(p,q);receipt();
        need(!own&&native.empty()&&!phy[0]&&!phy[1]&&!d.stock_rsp_valid&&!d.owner_drained
            &&n.phy_errors==old_err+1&&n.guard_rsp==old_guard+1&&n.cas_writes==old_wr+unsigned(wr_error)
            &&n.write_commits==old_commits&&n.returns==old_returns&&stored(q.beat())==initial(q.beat()),
             "matching lower media error gave a false stock success, wrote after failed RMW, or fabricated a retirement");
        queue(1-p,rd(concurrent,0,0x0c));
        for(unsigned k=0;k<hold;++k){need(!d.stock_ready&&!d.mem_req_valid&&!d.owner_drained,"faulted binding accepted a fresh ordinary request");tick();}
    }
    void wrong_echo(){
        cold("wrong guard echo while the correct real native read is still owed",Mode::wrong);
        auto q=rd(peer,32,0x1a);hold_stock_phy=true;
        const auto old_real=n.guard_rsp,old_echoes=n.echoes;
        const auto old_returns=n.returns;
        submit(1,q);
        until([&]{return own&&own->guard_issued&&phy[peer&1];},"correct actual PHY debt missing before wrong client echo");
        expected_fault=Fault{4,1,q.tag,0,q.addr};
        d.injected_echo_op=0;d.injected_echo_tag=own->guard_tag^0x20;d.injected_echo_valid=1;
        until([&]{return n.echoes==old_echoes+1;},"malformed extra client result was not diagnosed on a real transfer");
        d.injected_echo_valid=0;receipt();
        need(own&&native.size()==1&&phy[peer&1]&&d.protocol_fault&&n.guard_rsp==old_real
             &&n.returns==old_returns&&!d.owner_drained,"wrong client echo spent an original not-yet-returned real transport debt");
        hold_stock_phy=false;
        until([&]{return n.guard_rsp==old_real+1;},"true matching old guard response did not drain after unrelated echo");
        need(!own&&native.empty()&&!d.stock_rsp_valid&&d.protocol_fault&&d.quarantined&&!d.owner_drained&&n.returns==old_returns,
             "draining actual old matching transport retroactively manufactured a clean stock result");
    }
    void late_echo(){
        cold("late unsolicited echo does not retract already offered healthy native word",Mode::late);
        const auto old_echoes=n.echoes;
        const auto old_returns=n.returns;
        ready(0,false);submit(0,rd(target,48,0x1e));
        until([&]{return d.stock_rsp_valid==1;},"healthy prior stock return never genuinely offered");
        need(own&&own->lower_paid&&!d.real_rsp_valid&&native.empty(),"late fault was not isolated from already settled lower transport");
        expected_fault=Fault{4,0,0,3,0};
        d.injected_echo_op=1;d.injected_echo_tag=own->guard_tag^0x80;d.injected_echo_valid=1;
        until([&]{return n.echoes==old_echoes+1;},"unowned late guard terminal did not transfer to diagnostic");
        d.injected_echo_valid=0;receipt();
        need(d.stock_rsp_valid==1&&!d.owner_drained&&n.returns==old_returns,"diagnostic retracted a prior truthful unpaid result");
        ready(0,true);tick();
        need(n.returns[0]==old_returns[0]+1&&n.returns[1]==old_returns[1]&&!own&&d.protocol_fault&&!d.owner_drained,
             "late unowned echo lost old truthful CPU return or unquarantined the scope");
    }
    void rejected(const char* label,Request q,unsigned status){
        cold(label,Mode::invalid);
        expected_fault=Fault{status,0,q.tag,unsigned(q.write),q.addr};
        const auto g=n.guard_req,cas=n.cas_reads+n.cas_writes;
        const auto old_returns=n.returns;
        submit(0,q);receipt();
        need(n.guard_req==g&&n.cas_reads+n.cas_writes==cas&&n.returns==old_returns&&!d.owner_drained,
             "rejected physical grant/shape leaked to HBM or forged a stock reply");
    }
public:
    void run(){
        healthy();
        media_fault(Mode::read_error);media_fault(Mode::prepare_error);media_fault(Mode::write_error);
        wrong_echo();late_echo();
        auto wrong_shape=rd(target,0,0x1c);wrong_shape.attr=2;
        rejected("outside ordinary request class: I/O attribute never enters physical grant",wrong_shape,1);
        rejected("exclusive aperture end is not an admitted whole beat",rd(unsigned(end/64),0,0x1f),2);
        auto high_alias=rd(unsigned(base/64),16,0x1b);high_alias.addr|=Q(1)<<40;
        rejected("widened physical comparison rejects same lower-beat high address alias",high_alias,2);
        cold("final coordinated clean reset");tick();
        need(n.write_commits==1&&n.corrected==1&&n.flush==1&&n.noops==1&&n.rounds==2&&n.diagnostic==8&&n.echoes==2
             &&n.cas_reads==n.native_reads&&n.cas_writes==n.native_writes&&n.read_phy==n.cas_reads&&n.write_phy==n.cas_writes
             &&n.rsp_native==n.native_reads+n.native_writes&&n.audit_rsp==4&&n.audit_req==n.audit_rsp&&n.overlapping_audits==1
             &&n.phy_errors==3&&n.guard_req==n.guard_rsp&&n.held_stock>=3*hold&&d.owner_drained,
             "source-bound native, guarded, stock, errors or backing coverage never actually occurred");
        std::cout<<"PASS dxa_v2_rv64_guarded_ordinary_dmem checks="<<n.checks<<" cycles="<<n.cycles<<" resets="<<n.resets
                 <<" stock0="<<n.stock[0]<<" stock1="<<n.stock[1]<<" returns0="<<n.returns[0]<<" returns1="<<n.returns[1]
                 <<" guard_requests="<<n.guard_req<<" guard_returns="<<n.guard_rsp<<" native_reads="<<n.native_reads
                 <<" native_writes="<<n.native_writes<<" phy_reads="<<n.read_phy<<" phy_writes="<<n.write_phy
                 <<" phy_errors="<<n.phy_errors<<" readback_beats="<<n.audit_rsp<<" parallel_audits="<<n.overlapping_audits
                 <<" committed_writes="<<n.write_commits<<" corrected_reads="<<n.corrected<<" local_flush="<<n.flush
                 <<" local_noop="<<n.noops<<" held_native_write="<<n.held_write<<" held_stock="<<n.held_stock
                 <<" rr_changes="<<n.rounds<<" diagnostics="<<n.diagnostic<<" extra_echoes="<<n.echoes<<'\n';
        d.final();
    }
};
} // namespace

int main(int argc,char** argv){
    Verilated::commandArgs(argc,argv);
    try{Bench b;b.run();}
    catch(const std::exception& ex){std::cerr<<"FAIL dxa_v2_rv64_guarded_ordinary_dmem: "<<ex.what()<<'\n';return 1;}
    return 0;
}
