// SPDX-License-Identifier: Apache-2.0
//
// Exact two-slice P2 response-owner unit. The test drives the record boundary
// of a registered P97-like peer, not P97, a controller, or a physical PHY.
#include "VVX_hbm3e_p2_response_owner.h"
#include "verilated.h"

#include <array>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>
#include <type_traits>

namespace {
using Beat = std::array<uint32_t,16>;
constexpr unsigned lanes=2, low=0, high=1;
constexpr unsigned req_bits=638, rsp_bits=571;
constexpr unsigned read=false, write=true;
constexpr unsigned committed=0, noop=1, backing_error=2, local_reject=3;
constexpr unsigned id=0x5a;
constexpr uint64_t physical_end=0x100000000ULL;
constexpr std::array<uint64_t,lanes> base{{0x2000,0xffffff00ULL}}, limit{{0x2440,physical_end}};
constexpr std::array<unsigned,lanes> part{{1,6}};
constexpr uint64_t full_mask=~uint64_t{0};

constexpr unsigned bit(unsigned s) {return 1u<<s;}
constexpr unsigned home(uint64_t addr) { return unsigned(((addr>>8)^(addr>>12)^(addr>>17))&1u); }
static_assert(home(0x2000)==0&&home(0x2400)==0&&home(0x2100)==1);
static_assert(home(0xffffff00ULL)==1&&home(0xffffff80ULL)==1);
static_assert(home(0xfffffd80ULL)==1&&0xfffffd80ULL<base[1]);
static_assert((0x1ffffff80ULL&0xffffffffULL)==0xffffff80ULL);

struct Request {
    bool valid=false,wr=false;
    unsigned tag=0;
    uint64_t address=0;
    Beat data{};
    uint64_t strobe=0;
    unsigned partition=0;
    bool poison=false;

    bool operator==(const Request& o) const {
        return valid==o.valid&&wr==o.wr&&tag==o.tag&&address==o.address&&data==o.data
            &&strobe==o.strobe&&partition==o.partition&&poison==o.poison;
    }
};

struct Reply {
    bool valid=false;
    unsigned tag=0;
    uint64_t address=0;
    Beat data{};
    bool error=false,poison=false;

    bool operator==(const Reply& o) const {
        return valid==o.valid&&tag==o.tag&&address==o.address&&data==o.data&&error==o.error&&poison==o.poison;
    }
};

template <typename W>
bool read_bit(const W& pin,unsigned p) {
    if constexpr(std::is_integral_v<W>)
        return ((uint64_t(pin)>>p)&1u)!=0;
    else
        return ((pin[p/32]>>(p%32))&1u)!=0;
}
template <typename W>
void set_bit(W& pin,unsigned p,bool v) {
    if constexpr(std::is_integral_v<W>) {
        const uint64_t mask=uint64_t{1}<<p;
        pin=W((uint64_t(pin)&~mask)|(v ? mask : 0u));
    } else {
        const uint32_t mask=uint32_t{1}<<(p%32);
        pin[p/32]=(pin[p/32]&~mask)|(v ? mask : 0u);
    }
}
template <typename W>
uint64_t extract(const W& pin,unsigned p,unsigned n) {
    uint64_t out=0;
    for (unsigned i=0;i<n;++i)
        out|=uint64_t(read_bit(pin,p+i))<<i;
    return out;
}
template <typename W>
void insert(W& pin,unsigned p,unsigned n,uint64_t data) {
    for (unsigned i=0;i<n;++i)
        set_bit(pin,p+i,((data>>i)&1u)!=0);
}
template <typename W>
Beat get_beat(const W& p,unsigned offset) {
    Beat bytes{};
    for (unsigned i=0;i<bytes.size();++i)
        bytes[i]=uint32_t(extract(p,offset+32u*i,32));
    return bytes;
}
template <typename W>
void put_beat(W& p,unsigned offset,const Beat& bytes) {
    for (unsigned i=0;i<bytes.size();++i)
        insert(p,offset+32u*i,32,bytes[i]);
}

// Fixed bit offsets come from the checked-in packed P2 request/reply
// declarations. Slot1 starts on a non-word boundary on both interfaces.
template <typename W>
void put_request(W& p,unsigned s,const Request& q) {
    const unsigned off=s*req_bits;
    insert(p,off+637,1,q.valid);
    insert(p,off+636,1,q.wr);
    insert(p,off+628,8,q.tag);
    insert(p,off+580,48,q.address);
    put_beat(p,off+68,q.data);
    insert(p,off+4,64,q.strobe);
    insert(p,off+1,3,q.partition);
    insert(p,off,1,q.poison);
}
template <typename W>
Request get_request(const W& p,unsigned s) {
    const unsigned o=s*req_bits;
    return {read_bit(p,o+637),read_bit(p,o+636),unsigned(extract(p,o+628,8)),
            extract(p,o+580,48),get_beat(p,o+68),extract(p,o+4,64),
            unsigned(extract(p,o+1,3)),read_bit(p,o)};
}
template <typename W>
void put_reply(W& p,unsigned s,const Reply& q) {
    const unsigned o=s*rsp_bits;
    insert(p,o+570,1,q.valid);
    insert(p,o+562,8,q.tag);
    insert(p,o+514,48,q.address);
    put_beat(p,o+2,q.data);
    insert(p,o+1,1,q.error);
    insert(p,o,1,q.poison);
}
template <typename W>
Reply get_reply(const W& p,unsigned s) {
    const unsigned o=s*rsp_bits;
    return {read_bit(p,o+570),unsigned(extract(p,o+562,8)),extract(p,o+514,48),
            get_beat(p,o+2),read_bit(p,o+1),read_bit(p,o)};
}

Beat pattern(uint32_t seed) {
    Beat out{};
    for (unsigned i=0;i<out.size();++i)
        out[i]=(seed+0x9e3779b9U*i)^(0x85ebca77U>>(i%19));
    return out;
}
Request req(unsigned s,uint64_t address,bool wr,unsigned tag=id,
            uint64_t strobe=full_mask,Beat data=pattern(0x715f0921U)) {
    return {true,wr,tag,address,wr ? data : Beat{},wr ? strobe : 0u,part[s],false};
}
Reply rsp(const Request& q,Beat data=Beat{},bool error=false) {
    return {true,q.tag,q.address,data,error,error};
}

bool lawful(const Request& q,unsigned s) {
    return !q.poison&&q.partition==part[s]&&q.address>=base[s]&&q.address<physical_end
        &&q.address+64<=limit[s]&&home(q.address)==s&&(q.address%128)==0
        &&(q.wr||(!q.strobe&&q.data==Beat{}));
}
bool reply_shape(const Request& q,const Reply& r) {
    return r.error==r.poison&&(!(q.wr||r.error)||r.data==Beat{});
}

struct Count {
    std::array<unsigned,lanes> cap{},issue{},pay{},reads{},writes{},local{};
};
unsigned total(const std::array<unsigned,lanes>& counts) {return counts[0]+counts[1];}

struct Owner {
    Request source;
    bool legal,issued=false,paid=false;
    Reply lower{};
};
struct Lane {
    std::optional<Owner> owner;
    bool park=false,refused=false;
};

struct Test {
    VerilatedContext context;
    VVX_hbm3e_p2_response_owner d{&context};
    std::array<Lane,lanes> lane{};
    Count n;
    unsigned checks=0,cycles=0,cases=0;
    std::string phase;

    void need(bool condition,const char* reason) {
        ++checks;
        if (!condition)
            throw std::runtime_error(phase+" cycle "+std::to_string(cycles)+" check "+
                                     std::to_string(checks)+": "+reason);
    }

    void audit_edge(unsigned s) {
        auto& l=lane[s];
        const auto ingress=get_request(d.p2_req_in,s);
        const auto offered=get_request(d.mem_req_out,s);
        const auto returned=get_reply(d.mem_rsp_in,s);
        const auto fill=get_reply(d.p2_read_rsp_out,s);
        const unsigned m=bit(s);
        const bool busy=l.owner.has_value();
        const bool parked=l.park||bool(d.backing_slice_parked&m);
        const bool owed=busy&&l.owner->issued&&!l.owner->paid;
        const bool lower_offer=busy&&l.owner->legal&&!l.owner->issued;
        const bool match=owed&&!l.refused&&returned.tag==l.owner->source.tag&&
                         returned.address==l.owner->source.address&&reply_shape(l.owner->source,returned);
        const bool cap=ingress.valid&&bool(d.p2_req_ready&m);
        const bool issue=offered.valid&&bool(d.mem_req_ready&m);
        const bool pay=returned.valid&&bool(d.mem_rsp_ready&m);
        const bool at_output=busy&&(!l.owner->legal||l.owner->paid);
        const bool wr_out=at_output&&l.owner->source.wr;
        const bool rd_out=at_output&&!l.owner->source.wr;
        const bool take_wr=bool(d.write_receipt_valid&m)&&bool(d.write_receipt_ready&m);
        const bool take_rd=fill.valid&&bool(d.p2_read_rsp_ready&m);
        need(bool(d.slice_busy&m)==busy&&bool(d.slice_parked&m)==parked&&
             bool(d.slice_protocol_fault&m)==l.refused&&bool(d.slice_backing_owed&m)==owed,
             "actual slot state lost independent ingress, READ/WRITE debt or parked owner");
        need(bool(d.p2_req_ready&m)==(!busy&&!parked&&!returned.valid&&d.media_open&&d.backing_windows_ok),
             "prospective ready was confused with actual valid capture or opened a closed lane");
        need(offered==(lower_offer ? l.owner->source : Request{}),
             "lower offer carried a changed record, wrong owner, or false acceptance provenance");
        need(bool(d.mem_rsp_ready&m)==(returned.valid&&match),
             "lower return readiness admitted an unrelated/unissued/noncanonical head");
        need(bool(d.write_receipt_valid&m)==wr_out&&fill.valid==rd_out&&
             !(wr_out&&rd_out),"a posted WRITE terminal leaked into the old fill path");
        need(unsigned(cap)+unsigned(issue)+unsigned(pay)+unsigned(take_wr)+unsigned(take_rd)<=1,
             "one slice spent two different stages on one edge");
        if (rd_out) {
            const auto& o=*l.owner;
            const bool error=!o.legal||o.lower.error;
            need(fill==rsp(o.source,error ? Beat{} : o.lower.data,error),
                 "READ result lost original full identity, data or canonical paired error flags");
        } else {
            need(fill==Reply{},"inactive read record exposed stale payload");
        }

        const unsigned out_id=unsigned(extract(d.write_receipt_id,8*s,8));
        const auto out_addr=extract(d.write_receipt_addr,48*s,48);
        const unsigned out_part=unsigned(extract(d.write_receipt_partition,3*s,3));
        const auto out_strobe=extract(d.write_receipt_strobe,64*s,64);
        const unsigned out_status=unsigned(extract(d.write_receipt_status,3*s,3));
        if (wr_out) {
            const auto& o=*l.owner;
            const unsigned status=!o.legal ? local_reject : o.lower.error ? backing_error :
                                  o.source.strobe==0 ? noop : committed;
            need(out_id==o.source.tag&&out_addr==o.source.address&&out_part==o.source.partition&&
                 out_strobe==o.source.strobe&&out_status==status,
                 "held posted receipt lost exact strobe, typed status, full address or original ID/part");
        } else {
            need(!out_id&&!out_addr&&!out_part&&!out_strobe&&!out_status,
                 "inactive posted receipt exposed stale payload");
        }

        if (returned.valid&&!match) {
            l.refused=true;
            l.park=true;
        }
        if (cap) {
            l.owner=Owner{ingress,lawful(ingress,s)};
            ++n.cap[s];
            if (!l.owner->legal) {
                ++n.local[s];
                l.park=l.park||ingress.wr;
            }
        }
        if (issue) {
            l.owner->issued=true;
            ++n.issue[s];
        }
        if (pay) {
            l.owner->paid=true;
            l.owner->lower=returned;
            l.park=l.park||(l.owner->source.wr&&returned.error);
            ++n.pay[s];
        }
        if (take_rd||take_wr) {
            n.reads[s]+=unsigned(take_rd);
            n.writes[s]+=unsigned(take_wr);
            l.owner.reset();
        }
    }

    void step() {
        d.clk=0;
        d.eval();
        if (!d.reset)
            for (unsigned s=0;s<lanes;++s)
                audit_edge(s);
        context.timeInc(1);
        d.clk=1;
        d.eval();
        context.timeInc(1);
        d.clk=0;
        d.eval();
        ++cycles;
    }

    void reset(const char* name) {
        phase=name;
        ++cases;
        d.reset=1;
        d.media_open=0;
        d.backing_windows_ok=0;
        d.backing_slice_parked=0;
        d.p2_read_rsp_ready=0;
        d.write_receipt_ready=0;
        d.mem_req_ready=0;
        lane={};
        for (unsigned s=0;s<lanes;++s) {
            put_request(d.p2_req_in,s,Request{});
            put_reply(d.mem_rsp_in,s,Reply{});
        }
        step();
        step();
        d.reset=0;
        d.eval();
        need(d.configuration_ok&&!d.p2_req_ready&&!d.slice_busy&&!d.slice_backing_owed&&
             !d.slice_parked&&!d.slice_protocol_fault&&!d.write_receipt_valid&&!d.mem_rsp_ready&&
             get_reply(d.p2_read_rsp_out,low)==Reply{}&&get_reply(d.p2_read_rsp_out,high)==Reply{},
             "wrong unit specialization or reset left ghost state");
    }

    void mount() {
        d.media_open=1;
        d.backing_windows_ok=1;
        d.eval();
    }
    void place(unsigned s,const Request& q) {
        put_request(d.p2_req_in,s,q);
        d.eval();
        need(get_request(d.p2_req_in,s)==q,"test packed the wrong public record");
    }
    void lower(unsigned s,const Reply& q) {
        put_reply(d.mem_rsp_in,s,q);
        d.eval();
        need(get_reply(d.mem_rsp_in,s)==q,"test packed the wrong lower terminal");
    }
    void ingress(unsigned expected) {
        unsigned offered=0;
        for (unsigned s=0;s<lanes;++s)
            if (get_request(d.p2_req_in,s).valid)
                offered|=bit(s);
        d.eval();
        need((offered&d.p2_req_ready)==expected&&expected!=0,"expected actual new upper ingress did not handshake");
        const auto old=total(n.cap);
        step();
        for (unsigned s=0;s<lanes;++s)
            if (expected&bit(s))
                put_request(d.p2_req_in,s,Request{});
        d.eval();
        need(total(n.cap)==old+unsigned(bool(expected&1u))+unsigned(bool(expected&2u)),
             "actual request count changed without a real ingress edge");
    }
    void submit(unsigned s,const Request& q) {
        place(s,q);
        ingress(bit(s));
    }
    void accept_lower(unsigned mask) {
        const auto prior=total(n.issue);
        d.mem_req_ready=mask;
        d.eval();
        unsigned observed=0;
        for (unsigned s=0;s<lanes;++s)
            if (get_request(d.mem_req_out,s).valid)
                observed|=bit(s);
        need((observed&mask)==mask&&mask!=0,"no authentic held backing request offered for requested edge");
        step();
        d.mem_req_ready=0;
        d.eval();
        need(total(n.issue)==prior+unsigned(bool(mask&1u))+unsigned(bool(mask&2u)),
             "prospective backing READY spent a nonexistent valid command");
    }
    void pay(unsigned s,const Reply& q) {
        const auto prior=n.pay[s];
        lower(s,q);
        need(d.mem_rsp_ready&bit(s),"exact canonical registered reply lacked old backing debt");
        step();
        put_reply(d.mem_rsp_in,s,Reply{});
        d.eval();
        need(n.pay[s]==prior+1,"one real backing return did not spend exactly one old debt");
    }
    void take_reads(unsigned mask) {
        const auto prior=total(n.reads);
        for (unsigned s=0;s<lanes;++s)
            if (mask&bit(s))
                need(get_reply(d.p2_read_rsp_out,s).valid,"test attempted nonexistent READ terminal take");
        d.p2_read_rsp_ready=mask;
        step();
        d.p2_read_rsp_ready=0;
        d.eval();
        need(total(n.reads)==prior+unsigned(bool(mask&1u))+unsigned(bool(mask&2u)),
             "exact read-ready edge processed the wrong owner");
    }
    void take_writes(unsigned mask) {
        const auto prior=total(n.writes);
        need((d.write_receipt_valid&mask)==mask&&mask!=0,"test attempted nonexistent WRITE receipt take");
        d.write_receipt_ready=mask;
        step();
        d.write_receipt_ready=0;
        d.eval();
        need(total(n.writes)==prior+unsigned(bool(mask&1u))+unsigned(bool(mask&2u)),
             "exact receipt-ready edge processed the wrong owner");
    }
    void steps(unsigned count) { for (unsigned i=0;i<count;++i)step(); }

    void clean() {
        reset("cold and geometry fences are distinct from actual per-slice capture");
        const auto a=req(low,0x2000,read);
        const auto b=req(high,0xffffff80ULL,write,id,0x80021abc0045f0d1ULL,pattern(0xa9893231U));
        place(low,req(low,0x2080,read,0x37));
        place(high,req(high,0xffffff00ULL,read,0xc8));
        d.mem_req_ready=3; // ready from peer, not a valid signal or capture
        steps(4);
        d.media_open=1;
        steps(4);
        d.media_open=0;
        d.backing_windows_ok=1;
        steps(4);
        need(!total(n.cap)&&!total(n.issue)&&!total(n.pay)&&!d.slice_busy,
             "a cold or geometrically closed offer populated a real owner");
        place(low,a);
        place(high,b);
        mount();
        d.backing_slice_parked=2;
        d.eval();
        need(d.p2_req_ready==1&&d.slice_parked==2,"actual lower slice status did not gate only its own fresh offer");
        d.backing_slice_parked=0;
        d.mem_req_ready=0;
        ingress(3);

        // Both actual owners have equal numeric IDs, but independent typed
        // payloads and distinct physical intervals. Pay the writer first.
        steps(6);
        accept_lower(2);
        steps(5);
        accept_lower(1);
        need(d.slice_backing_owed==3&&!d.write_receipt_valid,
             "both real registered backing debts were not held independently");
        pay(high,rsp(b));
        need(d.write_receipt_valid==2&&!get_reply(d.p2_read_rsp_out,high).valid&&d.slice_backing_owed==1,
             "younger WRITE dropped its own receipt or spent older exact READ");
        steps(5);
        pay(low,rsp(a,pattern(0x118be51U)));
        need(get_reply(d.p2_read_rsp_out,low).valid&&d.write_receipt_valid==2&&d.slice_busy==3,
             "independent held original read and posted write did not coexist");

        const auto again_a=req(low,0x2400,write,id,0xd5c93eadU,pattern(0xd2fc8177U));
        const auto again_b=req(high,0xffffff00ULL,read);
        place(low,again_a);
        place(high,again_b);
        d.p2_read_rsp_ready=2;
        d.write_receipt_ready=1;
        steps(6);
        need(d.p2_req_ready==0&&total(n.cap)==2&&total(n.reads)==0&&total(n.writes)==0,
             "wrong receipt READY or duplicate numeric ID spent the still-held older debt");
        d.p2_read_rsp_ready=0;
        d.write_receipt_ready=0;
        take_reads(1);
        need(d.p2_req_ready==1&&d.write_receipt_valid==2&&total(n.cap)==2,
             "older READ retirement recycled same slice too early or unblocked peer WRITE");
        ingress(1);
        accept_lower(1);
        pay(low,rsp(again_a));
        need(d.write_receipt_valid==3,"later same numeric ID did not create its own typed WRITE alongside old peer receipt");
        steps(4);
        take_writes(3);
        need(d.p2_req_ready==3&&total(n.cap)==3,
             "peer later same numeric ID bypassed true prior write-receipt retirement");
        ingress(2);
        accept_lower(2);
        pay(high,rsp(again_b,Beat{})); // genuine zero-data READ, not a write receipt
        take_reads(2);
        need(!d.slice_busy&&!d.slice_parked&&!d.slice_protocol_fault&&!d.slice_backing_owed&&
             total(n.cap)==4&&total(n.issue)==4&&total(n.pay)==4&&total(n.reads)==2&&total(n.writes)==2,
             "clean capture/accepted backing/response split do not reconcile");
    }

    void local_read(unsigned s,const Request& wrong) {
        const auto before=n;
        need(!lawful(wrong,s)&&!wrong.wr,"test did not choose a real invalid READ case");
        submit(s,wrong);
        need(get_reply(d.p2_read_rsp_out,s)==rsp(wrong,Beat{},true)&&!get_request(d.mem_req_out,s).valid,
             "wrong READ was forwarded or did not return exact canonical local error");
        steps(2);
        take_reads(bit(s));
        need(n.issue==before.issue&&n.pay==before.pay&&n.local[s]==before.local[s]+1&&!(d.slice_parked&bit(s)),
             "local rejected read acquired fake backend debt or parked a usable slice");
    }

    void typed() {
        reset("actual no-op, typed media failures and address/partition/sector envelope");
        mount();
        const auto no_write=req(high,0xffffff80ULL,write,0xa4,0,pattern(0xfd2a551eU));
        submit(high,no_write);
        accept_lower(2);
        steps(4);
        need(!d.write_receipt_valid,"zero mask falsely created NOOP before a real registered lower repayment");
        pay(high,rsp(no_write));
        steps(3);
        take_writes(2);
        need(!d.slice_parked,"healthy zero-strobe lower return improperly parked the lender");

        const auto read_error=req(low,0x2080,read,0xd1);
        submit(low,read_error);
        accept_lower(1);
        pay(low,rsp(read_error,Beat{},true));
        take_reads(1);
        need(!d.slice_protocol_fault&&!d.slice_parked,"canonical read media error looked like a shared protocol fault");

        local_read(low,req(low,0x2100,read,0x81));                 // same window; other hash
        local_read(high,req(high,0xfffffe80ULL,read,0x82));        // outside assigned high window
        local_read(high,req(high,0xfffffd80ULL,read,0x83));        // high outside, correct hash
        local_read(high,req(high,0x1ffffff80ULL,read,0x84));       // upper alias, no 32-bit truncation
        local_read(high,req(high,0xffffffc0ULL,read,0x85));        // in range, correct hash, upper sector
        auto wrong=req(low,0x2080,read,0x86);
        wrong.partition=part[high];
        local_read(low,wrong);
        wrong=req(low,0x2080,read,0x87);
        wrong.strobe=0x8000000000000001ULL;
        local_read(low,wrong);
        wrong=req(high,0xffffff00ULL,read,0x88);
        wrong.data=pattern(0x11f27775U);
        local_read(high,wrong);
        wrong=req(low,0x2000,read,0x89);
        wrong.poison=true;
        local_read(low,wrong);

        const auto rejected=req(high,0xffffffc0ULL,write,0xc1,0x120804A5U,pattern(0x992f1180U));
        submit(high,rejected);
        need(d.write_receipt_valid==2&&d.slice_parked==2&&!get_request(d.mem_req_out,high).valid,
             "improper high upper-sector posted WRITE lost retained local rejection");
        steps(6);
        take_writes(2);

        const auto write_error=req(low,0x2400,write,0x93,0x4000190281057011ULL,pattern(0xbf3292e1U));
        submit(low,write_error);
        accept_lower(1);
        pay(low,rsp(write_error,Beat{},true));
        need(d.write_receipt_valid==1&&d.slice_parked==3&&!d.slice_protocol_fault,
             "canonical old WRITE failure did not park only its remaining owner with a typed receipt");
        steps(5);
        take_writes(1);
        need(d.slice_parked==3&&!d.slice_protocol_fault&&!d.slice_busy&&!d.slice_backing_owed&&
             total(n.cap)==13&&total(n.issue)==3&&total(n.pay)==3&&total(n.local)==10&&
             total(n.reads)==10&&total(n.writes)==3,
             "typed canonical errors/no-op/local rejection did not reconcile actual edge credits");
    }

    void held_early() {
        reset("refuse identical premature head; old immutable offer and independent peer still progress");
        mount();
        const auto old=req(low,0x2000,read);
        submit(low,old);
        const auto illegal_early=rsp(old,pattern(0x786ea207U));
        lower(low,illegal_early);
        need(!d.mem_rsp_ready&&!d.slice_backing_owed,"unissued earlier exact-shaped response paid a guessed request");
        steps(6);
        need(d.slice_protocol_fault==1&&d.slice_parked==1&&get_request(d.mem_req_out,low)==old,
             "early head diagnosis withdrew an already valid exact lower request");
        accept_lower(1);
        need(d.slice_backing_owed==1&&!d.mem_rsp_ready,"earlier refused held head became a match after true acceptance");

        // The same numeric tag through a separate actual lower slice does
        // not use the parked slice's outstanding borrowed completion.
        const auto b=req(high,0xffffff80ULL,write,id,0x2348abc19001ULL,pattern(0xbb0132U));
        submit(high,b);
        accept_lower(2);
        lower(high,rsp(b));
        need(d.mem_rsp_ready==2&&d.slice_backing_owed==3,
             "exact matching peer terminal did not remain independently payable");
        step();
        put_reply(d.mem_rsp_in,high,Reply{});
        d.eval();
        take_writes(2);
        steps(7);
        need(get_reply(d.mem_rsp_in,low)==illegal_early&&d.slice_backing_owed==1&&
             d.slice_protocol_fault==1&&d.slice_parked==1&&d.p2_req_ready==2&&
             total(n.issue)==2&&total(n.pay)==1&&total(n.writes)==1&&total(n.reads)==0,
             "same held early head was upgraded, erased, or paid by unrelated peer");
    }

    void malformed_one(unsigned kind) {
        const char* names[]={"wrong full upper address echo",
                             "wrong echoed local tag", "mismatched canonical error/poison flags",
                             "errored READ with data", "WRITE completion illegally carries data"};
        reset(names[kind]);
        const Count before=n;
        mount();
        const unsigned s=kind==0 ? high : low;
        const unsigned peer=s^1u;
        const bool wr=kind==4;
        const auto original=req(s,s==high ? 0xffffff80ULL : 0x2080,wr,id);
        submit(s,original);
        accept_lower(bit(s));
        Reply invalid=rsp(original);
        if (kind==0) invalid.address=0x1ffffff80ULL;
        if (kind==1) invalid.tag^=0x40u;
        if (kind==2) invalid.error=true;
        if (kind==3) {invalid.error=true;invalid.poison=true;invalid.data=pattern(0x23ed70aU);}
        if (kind==4) invalid.data=pattern(0x83c16f2U);
        lower(s,invalid);
        steps(5);
        need(!(d.mem_rsp_ready&bit(s))&&d.slice_backing_owed==bit(s)&&
             d.slice_protocol_fault==bit(s)&&d.slice_parked==bit(s)&&!d.write_receipt_valid,
             "wrong echo or noncanonical payload spent exact lower debt or created an upper completion");
        const auto other=req(peer,peer==high ? 0xffffff00ULL : 0x2400,read,id);
        submit(peer,other);
        accept_lower(bit(peer));
        pay(peer,rsp(other,pattern(0x92da85U+kind)));
        take_reads(bit(peer));
        steps(4);
        need(get_reply(d.mem_rsp_in,s)==invalid&&d.slice_backing_owed==bit(s)&&
             d.slice_protocol_fault==bit(s)&&d.p2_req_ready==bit(peer)&&n.pay[s]==before.pay[s]&&
             n.pay[peer]==before.pay[peer]+1&&n.reads[peer]==before.reads[peer]+1,
             "foreign held head was dropped/requalified or stole a healthy same-numbered independent result");
    }
};
} // namespace

int main(int argc,char** argv) {
    try {
        if (argc>2)
            throw std::runtime_error("usage: [--typed|--held-early-head|--malformed-head]");
        const std::string mode=argc==2 ? argv[1] : "clean";
        Test t;
        t.context.commandArgs(argc,argv);
        t.context.assertOn(true);
        if (mode=="clean")
            t.clean();
        else if (mode=="--typed")
            t.typed();
        else if (mode=="--held-early-head")
            t.held_early();
        else if (mode=="--malformed-head")
            for (unsigned kind=0;kind<5;++kind)t.malformed_one(kind);
        else
            throw std::runtime_error("unknown P2 owner unit mode "+mode);
        t.d.final();
        std::cout<<"P113_RESPONSE_OWNER_UNIT PASS checks="<<t.checks<<" cycles="<<t.cycles
                 <<" cases="<<t.cases<<" captures="<<total(t.n.cap)<<" lower_issues="<<total(t.n.issue)
                 <<" lower_payments="<<total(t.n.pay)<<" read_receipts="<<total(t.n.reads)
                 <<" write_receipts="<<total(t.n.writes)<<" local_rejects="<<total(t.n.local)<<'\n';
    } catch (const std::exception& error) {
        std::cerr<<"P113_RESPONSE_OWNER_UNIT FAIL "<<error.what()<<'\n';
        return 1;
    }
    return 0;
}
