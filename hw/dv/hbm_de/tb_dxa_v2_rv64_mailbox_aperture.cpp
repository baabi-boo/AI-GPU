// SPDX-License-Identifier: Apache-2.0
#include "Vtb_dxa_v2_rv64_mailbox_aperture_top.h"
#include <verilated.h>

#include <array>
#include <cstdint>
#include <deque>
#include <iostream>
#include <map>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using U = std::uint32_t;
using Q = std::uint64_t;
using Line = std::array<U, 4>;
using Top = Vtb_dxa_v2_rv64_mailbox_aperture_top;
constexpr Q base=0x9000, version=base+0x80, sequence=base+0x20, status=base+0x40, ack=base+0x60;
constexpr U flush=1, io=2, local=4, om=8, amo=16, noalloc=1u<<14;
constexpr U owner=0xd13e7284u, result_bytes=0x89abcde1u;
constexpr U result_status=3;
constexpr unsigned hold=5;
constexpr bool bit(unsigned x,unsigned n) { return (x&(1u<<n))!=0; }
constexpr Line low64(Q x) { return {U(x),U(x>>32),0,0}; }
constexpr Q low(const Line& x) { return (Q(x[1])<<32)|x[0]; }
constexpr Line seed(Q a) { return {0x5a19a8d3u^U(a),0x42b7efe2u^U(a>>7),0xcc8543f4u^U(a>>28),0x8af7021bu^U(a>>12)}; }
template <class W> Line unpack(const W& w) {return {w[0],w[1],w[2],w[3]};}
template <class W> void pack(W& w,const Line& x){for(unsigned i=0;i<4;++i)w[i]=x[i];}

struct Request {
    bool write;
    Q word;
    Line data;
    U strobe, attr, tag;
    Q addr() const { return word*16; }
    bool p53() const { return addr()>=base && addr()<base+256 && (attr&(flush|io|local|om|amo|noalloc))==io; }
    bool operator==(const Request& b) const {
        return write==b.write&&word==b.word&&data==b.data&&strobe==b.strobe&&attr==b.attr&&tag==b.tag;
    }
};
Request rd(Q a,U tag,U attr=0,U strobe=0xff) { return {false,a/16,seed(a),strobe,attr,tag}; }
Request wr(Q a,U tag,U attr,U strobe,Line data) {return {true,a/16,data,strobe,attr,tag};}
struct Reply {
    U tag;
    Line data;
    bool operator==(const Reply& b) const {return tag==b.tag&&data==b.data;}
};
struct Offered { Reply reply; bool rogue; };
enum class Mark { ordinary, version, sequence, status, unposted, neutral };
enum class Lease { idle, wait_claim, claim, wait_result, posted, ack, drain };
struct PrivateDebt { unsigned port; Reply reply; Mark kind; };
struct Counts {
    unsigned checks=0, cycles=0, resets=0, raw_port[2]={}, roles[2]={};
    unsigned ordinary_reads=0, ordinary_returns=0, ordinary_writes=0, committed_writes=0, posted_aborts=0;
    unsigned private_reads=0, private_returns=0, private_writes=0, aborted_ordinary=0, aborted_private=0;
    unsigned mixed_equal=0, held_ordinary=0, held_mailbox=0, flush_tokens=0, fence_tokens=0, atomic_reads=0;
    unsigned p53_claims=0, p53_acks=0, p53_releases=0, p53_bind=0, p53_typed=0, versions=0, faults=0;
};

class Bench {
    Top d;
    Counts n;
    std::string test;
    std::array<std::optional<Request>,2> cpu, held_ord_req;
    std::array<std::optional<Reply>,2> held_src_rsp;
    std::optional<Request> held_mb_req;
    std::array<std::map<U, Reply>,2> ordinary;
    std::array<std::optional<Offered>,2> offered;
    std::optional<PrivateDebt> priv;
    std::deque<Request> posted;
    std::map<Q,Line> memory;
    Lease lease=Lease::idle;
    U lease_seq=0, typed_status=0, typed_bytes=0;
    bool saw_seq=false,saw_status=false,p53_fault=false,router_fault=false;
    unsigned last_req=0,last_ret=0;
    void need(bool condition,const char* why) {
        ++n.checks;
        if(!condition)throw std::runtime_error(test+" cycle="+std::to_string(n.cycles)+": "+why);
    }
    void eval(){d.clk=0;d.eval();}
    void edge(){d.clk=1;d.eval();++n.cycles;eval();}
    bool src_v(unsigned p) const {return bit(d.src_valid,p);}
    bool src_rv(unsigned p) const {return bit(d.src_return_valid,p);}
    Request actual_req(unsigned p) const {
        return {bit(d.src_write,p),d.src_addr[p],unpack(d.src_data[p]),d.src_strobe[p],d.src_attr[p],d.src_tag[p]};
    }
    Request actual_ord(unsigned p) const {
        return {bit(d.ord_write,p),d.ord_addr[p],unpack(d.ord_data[p]),d.ord_strobe[p],d.ord_attr[p],d.ord_tag[p]};
    }
    Request actual_mb() const {return {bool(d.mb_write),d.mb_addr,unpack(d.mb_data),d.mb_strobe,d.mb_attr,d.mb_tag};}
    Reply actual_rsp(unsigned p) const {return {d.src_return_tag[p],unpack(d.src_return_data[p])};}
    Line value(Q word) const {
        const auto got=memory.find(word);
        return got==memory.end()?seed(word):got->second;
    }
    void retire_write(){
        need(!posted.empty(),"no accepted posted write to retire in ordinary backing");
        const auto w=posted.front();posted.pop_front();
        auto x=value(w.word);
        for(unsigned b=0;b<16;++b)if(bit(w.strobe,b)) {
            const U mask=0xffu<<(8*(b%4));
            x[b/4]=(x[b/4]&~mask)|(w.data[b/4]&mask);
        }
        memory[w.word]=x;
        ++n.committed_writes;
    }
    void certificate(bool yes){
        need(!yes||posted.empty(),"cannot certify a still-queued ordinary posted write");
        d.ordinary_owner_drained=yes;eval();
    }
    void enqueue(unsigned p,const Request& q){
        need(!cpu[p]&&!(p==0&&d.use_stock_flush),"synthetic ingress reused a held/stock port");
        cpu[p]=q;d.cpu_valid|=1u<<p;
        d.cpu_write=(d.cpu_write&~(1u<<p))|(unsigned(q.write)<<p);
        d.cpu_addr[p]=q.word;pack(d.cpu_data[p],q.data);d.cpu_strobe[p]=q.strobe;
        d.cpu_attr[p]=q.attr;d.cpu_tag[p]=q.tag;eval();
    }
    void give(unsigned p,U tag){
        need(!offered[p]&&ordinary[p].count(tag)==1,"ordinary endpoint has no matching read debt to return");
        offered[p]=Offered{ordinary[p].at(tag),false};
        drive_offer(p);
    }
    void drive_offer(unsigned p){
        need(bool(offered[p]),"empty ordinary return offer");
        d.ord_return_valid|=1u<<p;d.ord_return_tag[p]=offered[p]->reply.tag;
        pack(d.ord_return_data[p],offered[p]->reply.data);eval();
    }
    void repay(unsigned p,U tag){give(p,tag);until([&]{return !offered[p];},"ordinary return not paid");}
    void cpu_ready(unsigned p,bool allow){
        d.cpu_return_ready=(d.cpu_return_ready&~(1u<<p))|(unsigned(allow)<<p);eval();
    }
    void submit(unsigned p,const Request& q){
        enqueue(p,q);until([&]{return !cpu[p];},"CPU request did not transfer");
    }
    void step(unsigned k){while(k--)tick();}
    template<class F> void until(F done,const char* why){
        for(unsigned k=0;k<96;++k){if(done())return;tick();}
        need(done(),why);
    }
    void coordinated_reset(const char* label,bool stock=false){
        test=label;
        for(auto& o:ordinary){n.aborted_ordinary+=o.size();o.clear();}
        n.aborted_private+=unsigned(bool(priv));priv.reset();
        n.posted_aborts+=posted.size();posted.clear();
        cpu={};offered={};held_ord_req={};held_src_rsp={};held_mb_req.reset();
        lease=Lease::idle;lease_seq=typed_status=typed_bytes=0;saw_seq=saw_status=p53_fault=router_fault=false;
        d.reset=1;d.cpu_valid=d.cpu_write=d.ord_return_valid=0;d.cpu_return_ready=d.ord_ready=3;
        d.bind_valid=d.claim_ready=d.result_valid=d.ack_ready=0;
        d.bind_seq=d.result_seq=d.result_status=d.result_bytes=0;
        d.ordinary_owner_drained=0;d.mailbox_request_allow=1;d.poison_return_tag=0;
        d.use_stock_flush=stock;d.stock_flush_req=0;d.stock_l1_only=1;
        for(unsigned p=0;p<2;++p){
            d.cpu_addr[p]=d.cpu_attr[p]=d.cpu_strobe[p]=d.cpu_tag[p]=d.ord_return_tag[p]=0;
            pack(d.cpu_data[p],{});pack(d.ord_return_data[p],{});
        }
        eval();edge();edge();
        need(!d.src_ready&&!d.src_return_valid&&!d.ord_valid&&!d.mb_valid&&!d.router_idle&&!d.owner_transport_drained,
             "reset left a live private/ordinary transport offer");
        d.reset=0;eval();++n.resets;
        need(d.router_idle&&!d.owner_transport_drained&&!d.router_fault&&!d.p53_fault&&!d.lease_active,
             "coordinated reset failed to clear independent local debt");
    }

    void private_accept(unsigned p,const Request& q){
        need(q.p53(),"ordinary request accepted by the real P53");
        const bool exact=q.strobe==0xff;
        if(q.write){
            ++n.private_writes;
            const bool same=low(q.data)==lease_seq;
            if(q.addr()==base&&exact&&same&&lease==Lease::wait_claim)lease=Lease::claim;
            else if(q.addr()==ack&&exact&&same&&lease==Lease::posted&&saw_seq&&saw_status)lease=Lease::ack;
            else p53_fault=true;
            return;
        }
        ++n.private_reads;
        need(!priv,"more than one shared mailbox read was outstanding");
        Q payload=0;Mark kind=Mark::neutral;
        if(exact&&q.addr()==version){payload=1;kind=Mark::version;}
        else if(exact&&q.addr()==sequence){
            if(lease==Lease::posted){payload=lease_seq;kind=Mark::sequence;}
        }else if(exact&&q.addr()==status){
            if(lease==Lease::posted){payload=(Q(typed_status)<<32)|typed_bytes;kind=Mark::status;}
            else {payload=Q(0xff)<<32;kind=Mark::unposted;}
        }else p53_fault=true;
        priv=PrivateDebt{p,{q.tag,low64(payload)},kind};
    }

    void tick(){
        eval();last_req=last_ret=0;
        need(bool(d.router_fault)==router_fault&&bool(d.p53_fault)==p53_fault,"wrong sticky router/P53 fault boundary");
        const bool quiet=!d.src_valid&&!priv&&ordinary[0].empty()&&ordinary[1].empty()&&!offered[0]&&!offered[1];
        need(bool(d.router_idle)==quiet,"local idle did not account for offered or unpaid physical transport");
        need(bool(d.owner_transport_drained)==(quiet&&d.ordinary_owner_drained&&!router_fault),
             "qualified drain ignored local transport, independent ordinary certificate or fault");
        need(!d.stock_unexpected_core_return,"real DCR flush response went to the unused stock LSU branch");
        const auto old=lease;
        need(bool(d.lease_active)==(old!=Lease::idle)&&d.lease_seq==(old!=Lease::idle?lease_seq:0),"real P53 lease state lost its owner");
        need(bool(d.claim_valid)==(old==Lease::claim)&&(!d.claim_valid||d.claim_seq==lease_seq),"real P53 claim did not hold its sequence");
        need(bool(d.ack_valid)==(old==Lease::ack)&&(!d.ack_valid||(d.ack_seq==lease_seq&&d.ack_status==typed_status&&d.ack_bytes==typed_bytes)),
             "real P53 ACK did not hold its exact typed result");
        const bool mb_take=d.mb_valid&&d.mb_ready;
        need(bool(d.p53_request_fire)==mb_take,"symmetric mailbox gate did not preserve genuine P53 acceptance");
        unsigned mb_port=0;
        if(d.mb_valid){
            const auto q=actual_mb();mb_port=q.tag&1;
            auto s=actual_req(mb_port);const U original=s.tag;s.tag=(s.tag<<1)|mb_port;
            need(src_v(mb_port)&&s.p53()&&q==s&&q.tag>>1==original,"private request lost payload, full original tag or physical-port suffix");
            if(held_mb_req)need(q==*held_mb_req,"mailbox request changed under downstream hold");
            held_mb_req=d.mb_ready?std::nullopt:std::optional<Request>(q);
        }else need(!held_mb_req,"mailbox withdrew a held offer to let another route overtake");
        for(unsigned p=0;p<2;++p){
            if(d.use_stock_flush&&p==0&&src_v(p)){
                const auto q=actual_req(p);
                need(!q.write&&q.addr()==0&&q.attr==flush&&q.strobe==unsigned(d.stock_l1_only)&&q.tag==1&&q.data==Line{},
                     "stock VX_dcr_flush token did not retain its exact odd-tag encoding");
            }else if(!(d.use_stock_flush&&p==0)){
                need(src_v(p)==bool(cpu[p])&&(!cpu[p]||actual_req(p)==*cpu[p]),"fixture changed source ingress before physical router");
            }
            const bool ord_v=bit(d.ord_valid,p);
            if(ord_v){
                const auto q=actual_ord(p);
                need(src_v(p)&&!q.p53()&&q==actual_req(p),"ordinary request changed payload, physical port, attributes or complete tag");
                if(held_ord_req[p])need(q==*held_ord_req[p],"ordinary request payload changed under hold");
                held_ord_req[p]=bit(d.ord_ready,p)?std::nullopt:std::optional<Request>(q);
            }else need(!held_ord_req[p],"ordinary request withdrew VALID while held");
            const bool ord_take=ord_v&&bit(d.ord_ready,p), private_take=mb_take&&mb_port==p;
            const bool source_take=src_v(p)&&bit(d.src_ready,p);
            need(!(ord_take&&private_take)&&source_take==(ord_take||private_take),"source debt was accepted zero or twice at the two targets");
            if(source_take)last_req|=1u<<p;
        }
        if(last_req==3&&mb_take&&actual_req(0).tag==actual_req(1).tag)++n.mixed_equal;

        const bool real_mb=bool(priv);
        need(bool(d.mb_return_valid)==real_mb,"actual P53 response absent, duplicated or not owed");
        if(real_mb){
            const unsigned full=(priv->reply.tag<<1)|priv->port;
            need(d.p53_return_tag==full&&d.mb_return_tag==(full^d.poison_return_tag)
                 &&unpack(d.mb_return_data)==priv->reply.data,"true P53 response lost its recorded tag or expected typed word");
        }
        bool mb_pay=false;
        unsigned ord_pay=0;
        for(unsigned p=0;p<2;++p){
            const bool normal=offered[p]&&!offered[p]->rogue;
            const bool private_ok=real_mb&&priv->port==p&&!d.poison_return_tag;
            need(src_rv(p)==(normal||private_ok),"wrong port or unavailable candidate appeared at the CPU return");
            if(src_rv(p)){
                const auto q=actual_rsp(p);
                const bool from_ord=normal&&q==offered[p]->reply;
                const bool from_mb=private_ok&&q==priv->reply;
                need(from_ord!=from_mb,"CPU response was not exactly one owed matched producer or full tag");
                if(held_src_rsp[p])need(q==*held_src_rsp[p],"held CPU response switched producer or payload");
                if(bit(d.src_return_ready,p)){
                    last_ret|=1u<<p;
                    if(from_ord)ord_pay|=1u<<p;
                    if(from_mb)mb_pay=true;
                    held_src_rsp[p].reset();
                }else{
                    held_src_rsp[p]=q;
                    if(normal&&private_ok){
                        if(from_ord)++n.held_ordinary;
                        else ++n.held_mailbox;
                    }
                }
            }else need(!held_src_rsp[p],"held CPU response withdrew VALID");
            need((bit(d.ord_return_valid,p)&&bit(d.ord_return_ready,p))==bit(ord_pay,p),
                 "ordinary return spent a non-owning, posted or held debt");
            if(offered[p]&&offered[p]->rogue){if(!router_fault)++n.faults;router_fault=true;}
        }
        need(bool(d.mb_return_valid&&d.mb_return_ready)==mb_pay,"mailbox returned before the exact owning CPU handshake");
        if(real_mb&&d.poison_return_tag){if(!router_fault)++n.faults;router_fault=true;}

        const bool releasing=old==Lease::drain&&bool(d.owner_transport_drained)&&!priv&&!mb_take;
        need(bool(d.p53_release)==releasing,"P53 released without actual ACK and qualified drain");
        if(releasing){++n.p53_releases;lease=Lease::idle;}
        if(d.bind_valid&&d.bind_ready){
            need(old==Lease::idle&&d.bind_seq!=0,"bad real P53 bind");
            lease_seq=d.bind_seq;lease=Lease::wait_claim;saw_seq=saw_status=false;++n.p53_bind;
        }
        if(d.claim_valid&&d.claim_ready){lease=Lease::wait_result;++n.p53_claims;}
        if(d.result_valid&&d.result_ready){
            need(old==Lease::wait_result&&d.result_seq==lease_seq&&d.result_status!=0xff,"bad genuine P53 typed source receipt");
            lease=Lease::posted;typed_status=d.result_status;typed_bytes=d.result_bytes;++n.p53_typed;
        }
        if(d.ack_valid&&d.ack_ready){lease=Lease::drain;++n.p53_acks;}
        if(mb_pay){
            if(priv->kind==Mark::sequence)saw_seq=true;
            if(priv->kind==Mark::status)saw_status=true;
            if(priv->kind==Mark::version)++n.versions;
            ++n.private_returns;priv.reset();
        }
        for(unsigned p=0;p<2;++p)if(bit(ord_pay,p)){
            need(ordinary[p].erase(offered[p]->reply.tag)==1,"ordinary retirement escaped its exact physical debt");
            ++n.ordinary_returns;offered[p].reset();
        }
        for(unsigned p=0;p<2;++p)if(bit(last_req,p)){
            const auto q=actual_req(p);++n.raw_port[p];
            if(mb_take&&mb_port==p){++n.roles[p];private_accept(p,q);}
            else if(q.write){++n.ordinary_writes;posted.push_back(q);}
            else {
                const auto matched=ordinary[p].emplace(q.tag,Reply{q.tag,(q.attr&flush)?Line{}:value(q.word)});
                need(matched.second,"ordinary read reused an outstanding full tag on its own physical port");
                ++n.ordinary_reads;
                if(q.attr&amo)++n.atomic_reads;
                if(q.attr&flush){if(q.tag&1)++n.flush_tokens;else ++n.fence_tokens;}
            }
        }
        edge();
        for(unsigned p=0;p<2;++p){
            if(bit(last_req,p)&&!(d.use_stock_flush&&p==0)){cpu[p].reset();d.cpu_valid&=~(1u<<p);}
            if(bit(ord_pay,p))d.ord_return_valid&=~(1u<<p);
        }
        eval();
    }

    void read_mailbox(unsigned p,const Request& q){
        need(q.p53()&&!q.write,"read_mailbox called with wrong class");
        const auto want=n.private_returns+1;submit(p,q);
        until([&]{return n.private_returns==want;},"actual P53 LD failed to return to source");
    }
    void read_normal(unsigned p,const Request& q){
        need(!q.p53()&&!q.write,"read_normal called with wrong class");
        submit(p,q);repay(p,q.tag);
    }
    void cross_equal(unsigned mailbox_port,Q addr,U tag){
        const auto other=1-mailbox_port;const auto ready_before=n.ordinary_returns;
        const auto private_before=n.private_returns;const auto mixed_before=n.mixed_equal;
        cpu_ready(mailbox_port,false);
        enqueue(mailbox_port,rd(version,tag,io));enqueue(other,rd(addr,tag));tick();
        need(n.mixed_equal==mixed_before+1&&last_req==3,"equal full stock tags did not launch simultaneously on both physical routes");
        repay(other,tag);
        for(unsigned k=0;k<hold;++k){
            need(n.ordinary_returns==ready_before+1&&n.private_returns==private_before&&d.mb_return_valid
                &&!d.mb_return_ready&&src_rv(mailbox_port)&&!src_rv(other),"held mailbox lane blocked or misrouted independent ordinary peer");
            tick();
        }
        cpu_ready(mailbox_port,true);
        until([&]{return n.private_returns==private_before+1;},"held private response failed to resume on owning port");
    }

    void typed_owner(){
        coordinated_reset("typed-owner and both return arbiters");
        d.bind_seq=owner;d.bind_valid=1;tick();d.bind_valid=0;eval();
        need(d.lease_active&&d.lease_seq==owner,"genuine owner did not bind to actual P53");
        cross_equal(1,0x12100,0x1a);
        cross_equal(0,0x12200,0x1d);
        const auto two_private_before=n.private_returns;
        cpu_ready(0,false);
        cpu_ready(1,false);
        enqueue(0,rd(version,0x1b,io));
        enqueue(1,rd(version,0x1b,io));
        tick();
        need(last_req==1||last_req==2,"equal native mailbox tags made more than one owner");
        const unsigned first=last_req==1?0u:1u;
        for(unsigned k=0;k<hold;++k){
            need(priv&&priv->port==first&&cpu[1-first]&&!d.mb_valid&&d.mb_return_valid&&!d.mb_return_ready,
                 "second equal-tag mailbox offered before actual first CPU return");
            tick();
        }
        cpu_ready(first,true);
        tick();
        cpu_ready(1-first,true);
        until([&]{return !cpu[1-first]&&!priv&&n.private_returns==two_private_before+2;},
              "equal native mailbox tags did not retire at two distinct physical ports");
        submit(1,wr(base,0x1c,io,0xff,{owner,0,0xdeadbeefu,0x8264cfc2u}));
        for(unsigned i=0;i<hold;++i){need(d.claim_valid&&d.claim_seq==owner,"real P53 CLAIM was not held");tick();}
        d.claim_ready=1;tick();d.claim_ready=0;
        read_mailbox(0,rd(status,0x07,io));
        d.result_seq=owner;d.result_status=result_status;d.result_bytes=result_bytes;d.result_valid=1;tick();d.result_valid=0;

        read_normal(0,rd(0x13f00,0x0d));
        cpu_ready(0,false);
        submit(0,rd(0x14100,0x17));give(0,0x17);tick();
        submit(0,rd(sequence,0x1f,io));
        for(unsigned i=0;i<hold;++i){
            need(d.mb_return_valid&&!d.mb_return_ready&&d.src_return_tag[0]==0x17&&bit(d.ord_return_valid,0),
                 "new private candidate displaced the held ordinary return");tick();
        }
        cpu_ready(0,true);
        until([&]{return !offered[0]&&!priv;},"both originally held ordinary/private receipts must drain once");
        need(saw_seq,"P53 sequence receipt was not returned");

        read_mailbox(1,rd(version,0x0e,io));
        cpu_ready(1,false);
        submit(1,rd(status,0x05,io));tick();
        submit(1,rd(0x14500,0x18));give(1,0x18);
        for(unsigned i=0;i<hold;++i){
            need(d.mb_return_valid&&!d.mb_return_ready&&d.src_return_tag[1]==0x05&&bit(d.ord_return_valid,1),
                 "new ordinary candidate displaced the held private return");tick();
        }
        cpu_ready(1,true);
        until([&]{return !offered[1]&&!priv;},"both originally held private/ordinary receipts must drain once");
        need(saw_status,"actual P53 status/prefix receipt was not returned");

        constexpr Q output=0x9100;
        constexpr Line old{0x10203040u,0x50607080u,0x90a0b0c0u,0xd0e0f000u};
        constexpr Line put{0x44332211u,0x88776655u,0xccbbaa99u,0x00ffeedd};
        constexpr Line combined{0x10333011u,0x88606680u,0xcca0aac0u,0xd0fff0ddu};
        memory[output/16]=old;
        submit(0,wr(output,0x1d,io,0x5aa5,put));
        need(value(output/16)==old&&posted.size()==1,"ordinary posted write retired before modeled physical acceptance");
        submit(1,wr(ack,0x13,io,0xff,low64(owner)));
        for(unsigned i=0;i<hold;++i){
            need(d.ack_valid&&d.ack_status==result_status&&d.ack_bytes==result_bytes,"typed program ACK was not genuinely held");tick();
        }
        d.ack_ready=1;tick();d.ack_ready=0;
        for(unsigned i=0;i<hold;++i){
            need(d.router_idle&&!d.owner_transport_drained&&d.lease_active&&!d.p53_release,
                 "core/local idle incorrectly certified ordinary posted backing while still queued");tick();
        }
        retire_write();need(value(output/16)==combined,"independent backing byte strobes lost preserved bytes");
        step(2);need(d.lease_active&&!d.owner_transport_drained,"physical posted acceptance is not an implicit external certificate");
        certificate(true);
        until([&]{return !d.lease_active;},"real P53 lease did not release with independent cookie-free ordinary drain level");
        need(n.p53_releases==1,"actual P53 release was not singular");
        read_normal(1,rd(output,0x1e,io));
        need(!d.p53_fault&&!d.router_fault,"valid typed or memory traffic raised a fault");
    }

    void decode_and_read_order(){
        coordinated_reset("exact byte aperture and stock attribute classes");
        const std::array<Request,10> cases{{
            rd(0x8ff0,0x1d,io),rd(0x9100,0x1c,io),rd(0x10000009000ULL,0x1b,io),
            rd(version,0x1a,0),rd(version,0x19,io|local),rd(version,0x18,io|om),
            rd(version,0x0c,io|flush,0),rd(version,0x17,io|noalloc),
            rd(version,0x16,io|amo|(3u<<5)|(7u<<10)),rd(0x12340,0x15,0)
        }};
        for(unsigned i=0;i<cases.size();++i)read_normal(i&1,cases[i]);
        read_mailbox(0,rd(version,0x14,io|(7u<<10)|(1u<<9)|(4u<<5)));
        const auto pr=n.private_reads;
        read_mailbox(1,rd(0x90f0,0x1f,io));
        need(d.p53_fault&&!d.router_fault,"eligible unknown register did not return actual P53 neutral/fault");
        read_mailbox(0,rd(version,0x1e,io,0xff00));
        need(n.private_reads==pr+2&&d.p53_fault&&!d.router_fault,"eligible malformed strobe escaped the actual P53");

        const auto r0=rd(0x18100,0x1c),r1=rd(0x18200,0x04),r2=rd(0x18300,0x12),r3=rd(0x18400,0x1d);
        submit(0,r0);submit(0,r1);submit(0,r2);
        give(0,r2.tag);enqueue(0,r3);tick();
        need(last_req==1&&last_ret==1&&ordinary[0].size()==3,"real same-edge ordinary admission/retirement or out-of-order debt lost");
        repay(0,r1.tag);repay(0,r3.tag);repay(0,r0.tag);
        need(d.router_idle&&ordinary[0].empty(),"ordinary out-of-order returns did not settle all tags");
    }

    void fresh_fence(){
        coordinated_reset("unheld native architectural fence outranks a new mailbox offer");
        cpu_ready(0,false);
        enqueue(0,rd(0,0x16,io|flush|noalloc,0));enqueue(1,rd(version,0x1a,io));
        need((d.ord_valid&1)&&!d.mb_valid,"fresh fence and mailbox chose the wrong initial route");
        tick();need(last_req==1&&cpu[1]&&!d.mb_valid,"new mailbox got ahead of an admitted fence");
        step(hold);
        give(0,0x16);
        for(unsigned i=0;i<hold;++i){
            need(!d.mb_valid&&bit(d.src_return_valid,0)&&!bit(d.ord_return_ready,0),
                 "unpaid native fence did not order the new private offer");tick();
        }
        cpu_ready(0,true);tick();
        need(last_ret==1&&!offered[0]&&d.mb_valid,"ordered mailbox did not open after true CPU fence receipt");
        until([&]{return !cpu[1]&&!priv;},"ordered mailbox stranded after native fence completion");
        need(d.router_idle&&!d.owner_transport_drained,"fence completion did not replace the independent certificate");
    }

    void live_stock_flush(){
        coordinated_reset("actual stock DCR flush behind already-offered and accepted private debt",true);
        cpu_ready(1,false);d.mailbox_request_allow=0;
        enqueue(1,rd(version,0x1f,io));tick();
        need(d.mb_valid&&!d.mb_ready&&!d.p53_request_fire,"private source did not present an actual held mailbox request");
        d.stock_flush_req=1;eval();
        until([&]{return src_v(0);},"unchanged VX_dcr_flush never generated its physical token");
        for(unsigned i=0;i<hold;++i){
            need(d.mb_valid&&!d.mb_ready&&!(d.ord_valid&1)&&!d.stock_flush_done,"new stock flush overtook already offered mailbox");tick();
        }
        d.mailbox_request_allow=1;eval();tick();
        need(!cpu[1]&&priv&&d.mb_return_valid&&!d.mb_return_ready,"held mailbox never became real P53 LD debt");
        for(unsigned i=0;i<hold;++i){
            need(d.mb_return_valid&&!d.mb_return_ready&&!(d.ord_valid&1)&&!d.stock_flush_done,
                 "stock flush escaped before accepted private read returned to CPU");tick();
        }
        cpu_ready(1,true);tick();
        need(last_ret==2&&!priv&&bit(d.ord_valid,0)&&!d.stock_flush_done,"ordinary stock flush failed to resume after real private return");
        const auto prev=n.flush_tokens;
        until([&]{return n.flush_tokens==prev+1;},"real stock flush request did not physically transfer");
        for(unsigned i=0;i<hold;++i){
            need(!d.stock_flush_done&&!d.owner_transport_drained&&!d.router_idle,"stock flush reported completion before exact ordinary response");tick();
        }
        repay(0,1);
        until([&]{return d.stock_flush_done!=0;},"matching ordinary tag did not reach actual stock flush receiver");
        step(hold);
        need(n.flush_tokens==prev+1&&!d.owner_transport_drained,"stock flush repeated or improperly required its own downstream certificate");
        d.stock_flush_req=0;eval();step(2);
        need(!d.stock_flush_done&&!d.router_fault&&d.router_idle,"stock flush did not re-arm on falling request");
    }

    void wrong_returns(){
        coordinated_reset("ordinary response on wrong physical port keeps debt local");
        submit(0,rd(0x19000,0x1f));
        offered[1]=Offered{{0x1f,ordinary[0].at(0x1f).data},true};drive_offer(1);
        tick();need(d.router_fault&&!d.owner_transport_drained&&!src_rv(1)&&!bit(d.ord_return_ready,1),
                    "foreign matching numerical tag was credited or forwarded");
        repay(0,0x1f);
        certificate(true);step(hold);
        need(!d.owner_transport_drained&&offered[1]&&!bit(d.ord_return_ready,1),"unowed ordinary response certified as a paid owner");

        coordinated_reset("malformed tag on genuine P53 response");
        d.poison_return_tag=1;submit(1,rd(version,0x1c,io));
        step(hold);
        need(d.router_fault&&!d.p53_fault&&d.mb_return_valid&&!d.mb_return_ready&&!d.src_return_valid
             &&d.mb_return_tag==(d.p53_return_tag^1)&&!d.owner_transport_drained&&priv,
             "wrong physical-port suffix on actual P53 response paid the held owner");
        coordinated_reset("final clean lease and transport after fault isolation");
        certificate(true);tick();
        need(d.owner_transport_drained&&!d.router_fault&&!d.p53_fault,"coordinated reset did not restore the qualified boundary");
    }
public:
    void run(){
        typed_owner();decode_and_read_order();fresh_fence();live_stock_flush();wrong_returns();
        need(n.raw_port[0]>0&&n.raw_port[1]>0&&n.roles[0]>0&&n.roles[1]>0&&n.mixed_equal==2
             &&n.held_ordinary>=hold&&n.held_mailbox>=hold&&n.flush_tokens==1&&n.fence_tokens==2&&n.atomic_reads==1
             &&n.p53_bind==1&&n.p53_typed==1&&n.p53_claims==1&&n.p53_acks==1&&n.p53_releases==1&&n.faults==2
             &&n.ordinary_reads==n.ordinary_returns+n.aborted_ordinary&&n.private_reads==n.private_returns+n.aborted_private
             &&n.ordinary_writes==n.committed_writes+n.posted_aborts&&n.committed_writes==1&&n.aborted_private==1
             &&n.private_writes==2&&n.versions>=5&&n.resets==7,
             "required positive, negative or final source-bound coverage was not actually observed");
        std::cout<<"PASS dxa_v2_rv64_mailbox_aperture checks="<<n.checks<<" cycles="<<n.cycles<<" resets="<<n.resets
                 <<" source0="<<n.raw_port[0]<<" source1="<<n.raw_port[1]<<" mailbox0="<<n.roles[0]<<" mailbox1="<<n.roles[1]
                 <<" ordinary_reads="<<n.ordinary_reads<<" ordinary_returns="<<n.ordinary_returns
                 <<" ordinary_writes="<<n.ordinary_writes<<" committed_writes="<<n.committed_writes
                 <<" private_reads="<<n.private_reads<<" private_returns="<<n.private_returns<<" private_writes="<<n.private_writes
                 <<" mixed_equal="<<n.mixed_equal<<" held_ordinary="<<n.held_ordinary<<" held_mailbox="<<n.held_mailbox
                 <<" flush_tokens="<<n.flush_tokens<<" fence_tokens="<<n.fence_tokens<<" atomic_reads="<<n.atomic_reads
                 <<" p53_claims="<<n.p53_claims<<" p53_typed="<<n.p53_typed<<" p53_acks="<<n.p53_acks<<" p53_releases="<<n.p53_releases
                 <<" versions="<<n.versions<<" transport_faults="<<n.faults<<" aborted_ordinary="<<n.aborted_ordinary
                 <<" aborted_private="<<n.aborted_private<<'\n';
        d.final();
    }
};
} // namespace

int main(int argc,char** argv){
    Verilated::commandArgs(argc,argv);
    try {Bench b;b.run();}
    catch(const std::exception& e){std::cerr<<"FAIL dxa_v2_rv64_mailbox_aperture: "<<e.what()<<'\n';return 1;}
    return 0;
}
