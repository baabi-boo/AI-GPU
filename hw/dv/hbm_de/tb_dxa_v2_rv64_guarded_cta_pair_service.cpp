// SPDX-License-Identifier: Apache-2.0
// Two independent stock instruction/data endpoints; one immutable rank-five
// source, one actually published descriptor, two distinct private SRAMs, and
// a third real scratchpad never selected by the grouped service.
#include "Vtb_dxa_v2_rv64_guarded_cta_pair_service_top.h"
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
using Beat=std::array<Byte,64>;
using Code=std::array<Byte,72>;
using Row=std::array<Byte,32>;
using Descriptor=std::array<Byte,128>;
constexpr Quad pc=0x20000, mailbox=0x9000, sink=0x9100, hole_sink=0x9120;
constexpr Quad local_base=0x1fffc0000ULL;
constexpr unsigned hold=9, budget=30000, limit=6100, never=std::numeric_limits<unsigned>::max();
constexpr unsigned dst(unsigned j) {return j==0 ? 0x160 : 0x260;}
constexpr unsigned bytes(unsigned j) {return j==0 ? 48 : 24;}
constexpr unsigned status(unsigned j) {return j==0 ? 0 : 3;}
constexpr Word group(unsigned j) {return j==0 ? 0x991122eeu : 0x111104deu;}
constexpr Word seq(unsigned j,unsigned i) {return (j==0 ? 0x101u : 0x203u)^(i*0x40u);}
constexpr unsigned cas_start(unsigned j) {return j==0 ? 0 : 12;}
constexpr bool bit(unsigned x,unsigned n) {return (x&(1u<<n))!=0;}
constexpr void setbit(unsigned char& x,unsigned n,bool val) {
    x=Byte((unsigned(x)&~(1u<<n))|(unsigned(val)<<n));
}
constexpr Word imm(unsigned op,unsigned f,unsigned rd,unsigned base,unsigned value) {
    return ((value&4095u)<<20)|(base<<15)|(f<<12)|(rd<<7)|op;
}
constexpr Word ld(unsigned rd,unsigned base,unsigned off) {return imm(3,3,rd,base,off);}
constexpr Word sd(unsigned src,unsigned base,unsigned off) {
    return ((off>>5)<<25)|(src<<20)|(base<<15)|(3<<12)|((off&31)<<7)|0x23;
}
constexpr Word bne(unsigned a,unsigned b,int words) {
    const unsigned imm12=unsigned(words*4);
    return (((imm12>>12)&1)<<31)|(((imm12>>5)&63)<<25)|(b<<20)|(a<<15)|(1<<12)
        |(((imm12>>1)&15)<<8)|(((imm12>>11)&1)<<7)|0x63;
}
constexpr Word jmp(int words) {
    const unsigned x=unsigned(words*4);
    return (((x>>20)&1)<<31)|(((x>>1)&1023)<<21)|(((x>>11)&1)<<20)|(((x>>12)&255)<<12)|0x6f;
}
constexpr std::array<Word,29> program(unsigned island) {
    return {{0x340022f3u,0x00009337u,ld(7,6,128),imm(0x13,0,8,0,1),bne(7,8,26-4),
             0xcd002473u,bne(8,0,26-6),0xcdf024f3u,sd(5,6,0),ld(7,6,32),
             bne(7,5,-1),ld(10,6,64),imm(0x13,5,11,10,32),bne(11,0,21-13),
             imm(0x13,0,7,0,48),bne(10,7,26-15),ld(12,9,0x170),sd(12,6,256),
             ld(13,9,0x180+island*8),sd(13,6,288),jmp(22-20),sd(10,6,256),
             imm(0x13,4,7,5,0x40),sd(7,6,96),sd(5,6,96),0x0000000bu,
             imm(0x13,0,12,0,4095),sd(12,6,256),0x0000000bu}};
}
constexpr unsigned exit_index=25;
constexpr Quad exit_pc=pc+4*exit_index;
static_assert(program(0)[2]==0x08033383u&&program(1)[10]==0xfe539ee3u&&program(0)[16]==0x1704b603u
              &&program(0)[18]!=program(1)[18]&&seq(0,0)!=seq(0,1)&&seq(1,0)!=seq(1,1));

constexpr char meta_hex[] =
    "445841320105020500050000000000000200020002000200000002000200010001000300"
    "000000000000000000000000000000000000000004000000000008000000000010000000"
    "0000200000000000000000000000d4c3b2a1556677883000000000000000010001000100"
    "0100010000000100000000000000000000000000";
constexpr char src_hex[] =
    "2972bb044d96df2871ba034c95de2770b9024b94dd266fb8014a93dc256eb7004992db24"
    "6db6ff4891da236cb5fe4790d9226bb4fd468fd8216ab3fc458ed720";
constexpr std::array<unsigned,12> offsets{{0,4,8,12,16,20,24,28,48,52,56,60}};
constexpr std::array<Word,12> words{{0xa1b2c3d4,0xa1b2c3d4,0xa1b2c3d4,0xa1b2c3d4,
    0x24db9249,0x48ffb66d,0x6c23da91,0x9047feb5,0xb46b22d9,0xd88f46fd,0xfcb36a21,0x20d78e45}};
template<std::size_t N> constexpr auto literal(const char (&s)[N]) {
    static_assert(N%2==1);
    std::array<Byte,(N-1)/2> b{};
    const auto digit=[](char k){return unsigned(k>='a' ? k-'a'+10 : k-'0');};
    for (unsigned i=0;i<b.size();++i) b[i]=Byte((digit(s[2*i])<<4)|digit(s[2*i+1]));
    return b;
}
constexpr auto desc=literal(meta_hex);
constexpr auto source=literal(src_hex);
constexpr unsigned bank_row(unsigned j,unsigned half) {return dst(j)/32+half;}
constexpr Beat metadata(unsigned b) {
    Beat a{};for(unsigned k=0;k<a.size();++k)a[k]=desc[64*b+k];return a;
}
constexpr Beat dirty(unsigned b) {
    Beat a{};for(unsigned k=0;k<a.size();++k)a[k]=Byte(0x33+93*k+27*b);return a;
}
constexpr Row seed(unsigned slot,unsigned row) {
    Row a{};for(unsigned b=0;b<a.size();++b)a[b]=Byte((0x95+37*slot+43*row+19*b)^(b*3+slot));return a;
}
constexpr Row expected(unsigned slot,unsigned j,unsigned half) {
    Row a=seed(slot,bank_row(j,half));
    if(slot==1) return a;
    for(unsigned e=0;e<bytes(j)/4;++e) if(offsets[e]/32==half)
        for(unsigned b=0;b<4;++b) a[offsets[e]%32+b]=Byte(words[e]>>(8*b));
    return a;
}
template<std::size_t N> constexpr Quad le(const std::array<Byte,N>& a,unsigned off,unsigned n) {
    Quad q=0;for(unsigned b=0;b<n;++b)q|=Quad(a[off+b])<<(8*b);return q;
}
constexpr Quad success=le(source,32,8);
constexpr Quad canary(unsigned i) {return le(seed(2*i,bank_row(0,1)),8*i,8);}
static_assert(desc.size()==128&&source.size()==64&&success==0x48ffb66d24db9249ULL
        &&canary(0)!=canary(1)&&canary(0)!=success&&canary(1)!=success
        &&le(expected(2,1,0),24,8)==le(seed(2,bank_row(1,0)),24,8));
template<std::size_t N,typename Wide> auto unpack(const Wide& x) {
    std::array<Byte,N> a{};
    for(unsigned k=0;k<N;++k)a[k]=Byte(x[k/4]>>(8*(k%4)));
    return a;
}
template<std::size_t N,typename Wide> void pack(Wide& x,const std::array<Byte,N>& a) {
    for(unsigned w=0;w<N/4;++w)x[w]=Word(le(a,4*w,4));
}
Code ecc(const Beat& a) {
    Code out{};
    for(unsigned lane=0;lane<8;++lane) {
        std::array<unsigned,73> bits{};
        unsigned data=0;
        for(unsigned p=1;p<=71;++p) if((p&(p-1))!=0) {
            bits[p]=(a[8*lane+data/8]>>(data%8))&1; ++data;
        }
        for(unsigned par=1;par<=64;par<<=1)
            for(unsigned p=1;p<=71;++p)if(p!=par&&(p&par))bits[par]^=bits[p];
        for(unsigned p=1;p<=71;++p)bits[72]^=bits[p];
        for(unsigned b=0;b<72;++b)out[9*lane+b/8]|=Byte(bits[b+1]<<(b%8));
    }
    return out;
}
struct Op {unsigned port,beat,tag;bool error;};
constexpr Op op(unsigned n) {
    const unsigned job=n>=12,k=n-cas_start(job);
    return {k<2?0u:k<4?1u:2u,k<4?24u+(k&1):20u,k<4?2*job+(k&1):0xd0u,n==18};
}
constexpr unsigned code_slot(unsigned beat){return beat==20?2:beat-24;}
constexpr unsigned num_ops=19;
struct Flight {bool offered=false,issued=false,cas=false,returned=false,native=false,guard=false;
    unsigned tag=0,token=0,due=never;Code actual{};};
struct Ins {Quad addr,tag;Word word;unsigned due;};
enum ReadKind {Version,Empty,Result,Status};
struct Read {ReadKind k;Quad tag,value;};
struct Member {
    unsigned admitted=0,claimstore=0,claims=0,results=0,version=0,empty=0,resultseq=0,resultstatus=0;
    unsigned outputs=0,bad_ack=0,good_ack=0,acks=0,drains=0,ireads=0,ireturns=0,exits=0;
    unsigned localreq=0,localret=0,stall_ack=0,stall_exit=0,busy=0;
    std::array<unsigned,29> executed{};
    bool allow_exit=false;
};
struct Scenario {
    std::array<Member,2> m{};
    unsigned binds=0,publishes=0,children=0,reads=0,narrow=0,banks=0,commits=0,events=0,agg=0,service=0,outer=0;
    unsigned skewed_claim=0,held_meta=0,held_failure=0,held_event=0,held_drain=0,held_outer=0;
};
struct Probe {unsigned slot,job,half,tag;bool write;};
class Bench {
    Vtb_dxa_v2_rv64_guarded_cta_pair_service_top d;
    std::array<Scenario,2> jobs{};
    int active=-1;
    unsigned cycles=0,checks=0,binds=0,receipts=0,diagnosed=0,queued=0,seeds=0,audits=0;
    std::array<std::optional<Ins>,2> ins{};
    std::array<std::optional<Read>,2> reads{};
    std::array<std::optional<Quad>,2> locals{};
    std::array<bool,2> allow_fetch{{true,true}};
    std::array<int,2> live{{-1,-1}};
    std::array<Flight,num_ops> f{};
    std::array<Code,3> codes{{ecc(dirty(0)),ecc(dirty(1)),ecc(source)}};
    std::array<unsigned,3> guard_count{},guard_returns{};
    std::array<unsigned,2> cas_count{};
    unsigned nreq=0,nret=0,physical_errors=0,metadata_commits=0,oob_stores=0,event_transfers=0;
    unsigned real_dreads=0,real_dreturns=0,real_kmu=0,real_local_reads=0,real_outputs=0,acknowledged=0;
    unsigned inactive_writes=0,endpoint_audits[3]={0,0,0},held_return=0,hold_island=2,quiet=0;
    std::optional<Probe> probe_offer,probe_read;
    void need(bool ok,const char* why) {
        ++checks;
        if(!ok) throw std::runtime_error(std::string(why)+" at cycle "+std::to_string(cycles)
            +" group="+std::to_string(active)+" (binds="+std::to_string(binds)
            +", p0/1/2="+std::to_string(guard_count[0])+"/"+std::to_string(guard_count[1])+"/"
            +std::to_string(guard_count[2])+", cas="+std::to_string(cas_count[0])+"/"+std::to_string(cas_count[1])+")");
    }
    template<typename Pred> void until(Pred done,const char* why) {
        for(unsigned n=0;n<limit&&!done();++n)tick();
        need(done(),why);
    }
    template<typename Pred> unsigned find(Pred ok,const char* why) {
        unsigned match=num_ops;
        for(unsigned i=0;i<num_ops;++i)if(ok(i)) {need(match==num_ops,"ambiguous real media ownership");match=i;}
        need(match<num_ops,why);return match;
    }
    Beat data(unsigned n,bool request) const {
        const auto p=op(n);
        if(request)return p.port==0 ? metadata(p.beat-24) : Beat{};
        if(p.error||p.port==0)return {};
        return p.port==1 ? metadata(p.beat-24) : source;
    }
    bool owed(unsigned n)const{return f[n].cas&&!f[n].returned;}
    void drive() {
        d.i_ready=0;d.i_rsp_valid=0;
        for(unsigned i=0;i<2;++i) {
            setbit(d.i_ready,i,!ins[i]&&(cycles+i)%6!=1);
            d.i_rsp_tag[i]=0;d.i_rsp_data[i]=0;
            if(!ins[i]||active<0)continue;
            const auto& v=*ins[i];
            if(allow_fetch[i]&&cycles>=v.due&&(v.addr!=exit_pc||jobs[unsigned(active)].m[i].allow_exit)) {
                setbit(d.i_rsp_valid,i,true);d.i_rsp_tag[i]=v.tag;d.i_rsp_data[i]=v.word;
            }
        }
        d.phy_cmd_ready=3;d.phy_cpl_valid=0;d.phy_cpl_error=0;
        for(unsigned lane=0;lane<2;++lane) {
            Code r{}; d.phy_cpl_token[lane]=0;
            if(live[lane]>=0) {
                const unsigned n=unsigned(live[lane]);const auto x=op(n);
                if(cycles>=f[n].due) {
                    setbit(d.phy_cpl_valid,lane,true);setbit(d.phy_cpl_error,lane,x.error);
                    d.phy_cpl_token[lane]=f[n].token;
                    if(x.port!=0)r=codes[code_slot(x.beat)];
                }
            }
            pack(d.phy_cpl_rcode[lane],r);
        }
    }
    void media(Scenario* s) {
        const auto owner=[&](unsigned n){return s&&unsigned(active)==unsigned(n>=12);};
        for(unsigned l=0;l<2;++l)if(bit(d.phy_cpl_valid&d.phy_cpl_ready,l)) {
            need(live[l]>=0,"unowned PHY completion");
            const unsigned n=unsigned(live[l]);const auto x=op(n);
            need(owner(n)&&owed(n)&&d.phy_cpl_token[l]==f[n].token&&bit(d.phy_cpl_error,l)==x.error,
                "actual physical completion lost earlier same-lane debt/tag/error");
            if(x.port==0) {
                need(f[n].actual==ecc(metadata(x.beat-24)),"emitted metadata codeword differed before actual commit");
                codes[code_slot(x.beat)]=f[n].actual;++metadata_commits;
            }
            if(x.error) {
                need(n==18&&s->narrow==2&&s->banks==12&&s->commits==12&&!s->events&&!s->service,
                    "real media failure did not follow exactly two read words and 12 physical writes");
                ++physical_errors;
            }
            f[n].returned=true;live[l]=-1;
        }
        if(d.native_rsp_valid) {
            const unsigned n=find([&](unsigned k){return f[k].issued&&!f[k].native&&f[k].tag==d.native_rsp_tag;},
                                  "no previously accepted tagged native request");
            const auto x=op(n);
            need(owner(n)&&f[n].returned&&bool(d.native_rsp_write)==(x.port==0)
                &&bool(d.native_rsp_error)==x.error&&!d.native_rsp_corrected&&unpack<64>(d.native_rsp_data)==data(n,false),
                "actual decoded native result did not match its returned physical token or payload");
            if(d.native_rsp_ready){f[n].native=true;++nret;}
        }
        for(unsigned p=0;p<3;++p)if(bit(d.guard_rsp_valid,p)) {
            const unsigned n=find([&](unsigned k){return f[k].offered&&!f[k].guard&&op(k).port==p;},
                                  "no prior same-port guarded debt");
            const auto x=op(n);
            need(owner(n)&&f[n].native&&d.guard_rsp_tag[p]==x.tag&&d.guard_rsp_op[p]==unsigned(p==0)
                &&bit(d.guard_rsp_error,p)==x.error&&!bit(d.guard_rsp_corrected,p)
                &&unpack<64>(d.guard_rsp_data[p])==data(n,false),"true guard response had bad provenance/data/shape");
            if(bit(d.guard_rsp_ready,p)){f[n].guard=true;++guard_returns[p];}
        }
        for(unsigned p=0;p<3;++p)if(bit(d.guard_req_valid,p)) {
            const unsigned n=find([&](unsigned k){return !f[k].offered&&(k==0||f[k-1].guard);},
                                  "unexpected new guard offer while earlier terminal still owed");
            const auto x=op(n);
            need(owner(n)&&s->publishes==1&&x.port==p&&d.guard_req_beat[p]==x.beat&&d.guard_req_tag[p]==x.tag
                &&d.guard_req_op[p]==unsigned(p==0)&&d.guard_req_strobe[p]==(p==0?~Quad(0):0)
                &&unpack<64>(d.guard_req_data[p])==data(n,true)&&(p!=2||s->children==1),
                "wrong LE128 descriptor write, metadata fetch, or shared rank-five payload guard offer");
            if(bit(d.guard_req_ready,p)){f[n].offered=true;++guard_count[p];}
        }
        if(d.native_req_valid) {
            const unsigned n=find([&](unsigned k){return f[k].offered&&!f[k].issued;},"native request without accepted guard");
            const auto x=op(n);
            need(owner(n)&&d.native_req_beat==x.beat&&bool(d.native_req_write)==(x.port==0)
                &&unpack<64>(d.native_req_data)==data(n,true),"raw native address/data differs from accepted guard input");
            if(d.native_req_ready){f[n].issued=true;f[n].tag=d.native_req_tag;++nreq;}
        }
        for(unsigned l=0;l<2;++l) {
            const auto dir=d.phy_cmd_op[l];
            if(!bit(d.phy_cmd_valid,l)||(dir!=2&&dir!=3))continue;
            const unsigned n=find([&](unsigned k){return f[k].issued&&!f[k].cas;},"PHY CAS has no native owner");
            const auto x=op(n);
            const unsigned beat=((unsigned(d.phy_cmd_row[l])*8+d.phy_cmd_bank[l])*64+d.phy_cmd_col[l])*2+l;
            need(owner(n)&&x.beat==beat&&(dir==3)==(x.port==0)
                &&(x.port!=0||unpack<72>(d.phy_cmd_wcode[l])==ecc(metadata(x.beat-24))),
                "actual CAS geometry/encoded write data differs from independently computed descriptor codeword");
            if(!bit(d.phy_cmd_ready,l))continue;
            need(live[l]<0,"second actual CAS reused physical lane debt");
            if(x.port==1)need(codes[code_slot(x.beat)]==ecc(metadata(x.beat-24))
                &&metadata_commits==2+(n>=12 ? 2u : 0u),"metadata read before two real physical write commits");
            f[n].cas=true;f[n].token=d.phy_cmd_token[l];f[n].actual=unpack<72>(d.phy_cmd_wcode[l]);
            f[n].due=(n==1||n==13||n==18) ? never : cycles+3;live[l]=int(n);++cas_count[l];
        }
        if(!s)return;
        const unsigned upper=cas_start(unsigned(active))+1;
        if(owed(upper)&&f[upper].due==never) {
            need((d.guard_req_valid&6)==0&&!d.child_valid&&!d.narrow_valid&&!d.service_dma_valid
                &&!d.result_valid&&!d.rsp_valid,"later-stage offer before held second genuine metadata WRITE ACK");
            ++s->held_meta;
        }
        if(active==1&&owed(18)&&f[18].due==never) {
            need(s->banks==12&&s->commits==12&&s->narrow==2&&!d.service_dma_valid&&!d.local_valid
                &&!d.event_valid&&!d.agg_valid&&!d.result_valid,"held failed payload READ corrupted previously paid 24-byte prefixes");
            ++s->held_failure;
        }
    }
    void member_io(unsigned i,Scenario* s) {
        const bool ifire=bit(d.i_valid&d.i_ready,i), ir=bit(d.i_rsp_valid&d.i_rsp_ready,i);
        const bool dfire=bit(d.d_valid&d.d_ready,i), dr=bit(d.d_rsp_valid&d.d_rsp_ready,i);
        need(bit(d.i_debt,i)==bool(ins[i])&&bit(d.d_debt,i)==bool(reads[i]),
            "actual private bound I/D debt disagrees with independent scoreboard");
        Member* const m=s ? &s->m[i] : nullptr;
        if(bit(d.i_valid,i)) {
            need(m&&m->admitted==1&&!bit(d.i_write,i)&&d.i_strb[i]==15&&d.i_addr[i]>=pc
                &&d.i_addr[i]<pc+128&&((d.i_addr[i]-pc)%4)==0,"true stock instruction offer outside trusted private ROM");
        }
        if(ifire) {
            need(!ins[i]&&m,"accepted new I request with unpaid tag");
            const unsigned ix=unsigned((d.i_addr[i]-pc)/4);
            Word word=ix<program(i).size() ? program(i)[ix] : 0x13;
            ins[i]=Ins{d.i_addr[i],d.i_tag[i],word,cycles+3};++m->ireads;
        }
        if(ir) {
            need(m&&ins[i]&&ins[i]->tag==d.i_rsp_tag[i]&&ins[i]->word==d.i_rsp_data[i],
                 "accepted actual I return not tagged for its private instruction request");
            unsigned ix=unsigned((ins[i]->addr-pc)/4);
            if(ix<m->executed.size())++m->executed[ix];
            if(ix==exit_index) {
                need(m->acks==1&&m->allow_exit&&!m->exits,"returned stock TMC exit before genuine program ACK");++m->exits;
            }
            ins[i].reset();++m->ireturns;
        }
        if(bit(d.d_valid,i)) {
            const auto addr=d.d_addr[i];bool write=bit(d.d_write,i);
            need(m&&m->admitted==1&&d.d_strb[i]==0xff&&(d.d_attr[i]&0xf)==2
                &&(bit(d.d_mailbox,i) ? addr==mailbox||addr==mailbox+32||addr==mailbox+64
                    ||addr==mailbox+96||addr==mailbox+128 : write&&(addr==sink||addr==hole_sink)),
                "real private uncached D operation outside allowed claim/result/ACK/sink cells");
        }
        if(bit(d.d_rsp_valid,i)) {
            need(m&&reads[i]&&reads[i]->tag==d.d_rsp_tag[i]&&le(unpack<32>(d.d_rsp_data[i]),0,8)==reads[i]->value,
                "real private D response differs from addressed mailbox owner/tag");
            auto row=unpack<32>(d.d_rsp_data[i]);for(unsigned k=8;k<32;++k)need(row[k]==0,"mailbox returned nonzero upper data");
            if(!bit(d.d_return_allow,i)) {
                need(hold_island==i&&reads[i]->k==Result&&!dr&&!bit(d.seen_seq,i),
                    "held posted D reply was consumed or credited early");++held_return;
            }
        }
        if(dr) {
            const auto x=*reads[i];reads[i].reset();++real_dreturns;
            if(x.k==Version)++m->version;
            else if(x.k==Empty)++m->empty;
            else if(x.k==Result)++m->resultseq;
            else ++m->resultstatus;
        }
        if(!dfire) {
            need(!bit(d.cpu_claim|d.cpu_ack,i),"CPU claim/ACK recognized without real D request transfer");
        } else {
            const unsigned j=unsigned(active);const Quad addr=d.d_addr[i],value=le(unpack<32>(d.d_data[i]),0,8);
            if(!bit(d.d_write,i)) {
                need(!reads[i]&&bit(d.d_mailbox,i)&&!bit(d.cpu_claim|d.cpu_ack,i),"unowned additional mailbox read");
                ReadKind k=Version;Quad answer=1;
                if(addr==mailbox+128)need(!m->version&&!m->claimstore,"ABI read not before CLAIM");
                else if(addr==mailbox+32) {
                    need(m->claimstore&&!m->resultstatus,"sequence poll outside this owner's live request");
                    k=m->results ? Result:Empty;answer=m->results ? seq(j,i):0;
                } else {
                    need(addr==mailbox+64&&m->resultseq==1&&m->results==1&&!m->resultstatus,
                        "status LD before accepted result-bearing sequence LD");
                    k=Status;answer=(Quad(status(j))<<32)|bytes(j);
                }
                reads[i]=Read{k,d.d_tag[i],answer};++real_dreads;
            } else if(addr==mailbox) {
                need(m->version==1&&!m->claimstore&&value==seq(j,i)&&bit(d.cpu_claim,i)&&!bit(d.cpu_ack,i),
                    "true claim SD failed to use this physical core's real KMU param");++m->claimstore;
            } else if(addr==sink||addr==hole_sink) {
                need(m->results==1&&m->resultseq==1&&m->resultstatus==1&&!bit(d.d_mailbox,i)
                    &&!bit(d.cpu_claim|d.cpu_ack,i),"real output store before both typed mailbox reads");
                if(j==0) {
                    need(m->outputs<2&&addr==(m->outputs ? hole_sink:sink)&&value==(m->outputs ? canary(i):success)
                        // The real LSU can issue the younger load while this SD is pending.
                        // Each store still needs its own already accepted matching bank return.
                        &&m->localret>=m->outputs+1&&m->localreq>=m->localret&&m->localreq<=2,
                        "stock SD didn't contain actual selected-bank payload/hole sentinel from correct island");
                } else need(!m->outputs&&addr==sink&&value==((Quad(3)<<32)|24)&&!m->localreq&&!m->localret,
                    "erroring stock core read scratchpad or lost raw status/prefix in its actual posted SD");
                ++m->outputs;++real_outputs;
            } else {
                need(addr==mailbox+96&&m->outputs==(j ? 1u:2u)&&m->resultseq==1&&m->resultstatus==1
                    &&bit(d.seen_seq,i)&&bit(d.seen_status,i)&&!bit(d.cpu_claim,i)&&!bit(d.ack_valid,i),
                    "true ACK SD didn't follow genuine per-owner result reads and complete program output");
                if(!m->bad_ack) {
                    need(value==seq(j,1-i)&&!bit(d.cpu_ack,i),"other live recipient's actual sequence incorrectly credited");
                    ++m->bad_ack;diagnosed|=1u<<i;
                } else {
                    need(!m->good_ack&&value==seq(j,i)&&bit(d.cpu_ack,i),"later correct native ACK store not recognized");
                    ++m->good_ack;
                }
            }
        }
        if(bit(d.local_valid,i)) {
            const unsigned ix=m?m->localreq:99;
            const unsigned offset=ix==0?0x170:0x180+8*i;
            need(s&&active==0&&m->results&&m->resultstatus==1&&ix<2
                &&s->banks==24&&s->commits==24&&d.local_mask[i]==1&&!bit(d.local_write,i)
                &&d.local_strb[i]==0xff&&d.local_word[i]==(((local_base+offset)>>3)&0xffff),
                "true core local LSU used wrong or nonresident source/destination offset");
            if(bit(d.local_ready,i)) {
                need(!locals[i],"multiple local reads over one real private bank tag");
                locals[i]=d.local_tag[i];++m->localreq;++real_local_reads;
            }
        }
        if(bit(d.local_rsp_valid,i)) {
            need(m&&m->localreq==m->localret+1&&locals[i]&&d.local_rsp_tag[i]==*locals[i]&&d.local_rsp_mask[i]==1
                &&d.local_rsp_data[i]==(m->localret ? canary(i):success),"wrong actual SRAM-return tag/payload/canary");
            if(bit(d.local_rsp_ready,i)){locals[i].reset();++m->localret;}
        }
    }
    void member_edges(unsigned i,Scenario* s) {
        const unsigned mask=1u<<i;
        if(!s) {
            need(!(mask&(d.kmu_fire|d.core_launch|d.claim_fire|d.result_valid|d.ack_valid|d.release_fire|d.owner_drained)),
                "unexpected active stock member before trusted group bind");return;
        }
        const unsigned j=unsigned(active);auto& m=s->m[i];
        need(bit(d.lease_admitted,i)==bool(m.admitted)&&bit(d.lease_claimed,i)==bool(m.claims)
            &&bit(d.lease_program_acked,i)==bool(m.acks)&&bit(d.nested_active,i)==bool(m.admitted&&!m.drains),
            "per-member entitlement changed without its corresponding real ownership edge");
        need(bit(d.kmu_fire,i)==bit(d.core_launch,i),"actual KMU source + actual stock core not atomic");
        if(bit(d.core_launch,i)) {
            need(!m.admitted&&bit(d.kmu_valid&d.kmu_eop&d.launch_shape,i)&&d.kmu_param[i]==seq(j,i)
                &&d.kmu_pc[i]==pc&&d.kmu_entry[i]==pc&&d.kmu_lmem_size[i]==0x4000
                &&d.kmu_context[i]==1+j,"true accepted stock KMU was not sole resident CTA, sequence or geometry");
            ++m.admitted;++real_kmu;
        }
        if(bit(d.core_busy,i))++m.busy;
        if(bit(d.claim_fire,i)) {
            need(m.admitted==1&&m.claimstore==1&&!m.claims&&d.claim_seq[i]==seq(j,i),
                "unexpected consumed P53 claim before authentic stock program store");++m.claims;
        }
        if(bit(d.result_valid,i)) {
            need(m.claims==1&&s->service==1&&s->agg==1&&s->events==5&&!m.results
                &&d.result_seq[i]==seq(j,i)&&d.result_status[i]==status(j)&&d.result_bytes[i]==bytes(j),
                "typed mailbox output not from actual grouped aggregate and this physical owner");
            if(bit(d.result_ready,i))++m.results;
        }
        if(bit(d.ack_valid,i)) {
            need(m.bad_ack==1&&m.good_ack==1&&!m.acks&&d.ack_seq[i]==seq(j,i)
                &&d.ack_status[i]==status(j)&&d.ack_bytes[i]==bytes(j),
                "real provider ACK invalid or reattributed to peer");
            if(bit(d.ack_ready,i)) {
                need(bit(d.ack_allow,i)&&ins[i]&&ins[i]->addr==exit_pc&&bit(d.core_busy,i)&&!bit(d.owner_drained,i),
                    "ACK settlement did not coexist with unpaid real exit response on this core");
                ++m.acks;++acknowledged;
            } else ++m.stall_ack;
        }
        if(m.acks&&!m.allow_exit) {
            need(ins[i]&&ins[i]->addr==exit_pc&&bit(d.core_busy,i)&&!bit(d.owner_drained|d.release_fire,i)
                &&!d.rsp_valid,"old real stock execution released before accepting the held exit instruction");
            ++m.stall_exit;
        }
        if(bit(d.owner_drained,i)) {
            need(m.busy&&!ins[i]&&!reads[i]&&!locals[i]&&m.exits==1&&!(mask&(d.core_busy|d.lsu_busy|d.kmu_busy
                |d.i_valid|d.i_rsp_valid|d.d_valid|d.d_rsp_valid|d.local_valid|d.local_rsp_valid)),
                "claimed private owner drain without an independently silent real core and its transport");
        }
        if(bit(d.release_fire,i)) {
            need(m.acks==1&&!m.drains&&m.exits==1&&bit(d.owner_drained,i)&&!d.rsp_valid,
                "actual P53 release did not follow this core's ACK/exit/drain debt");++m.drains;
        }
    }
    void banks(Scenario* s) {
        if(d.commit_valid) {
            need(s&&s->children==1&&!d.commit_error&&s->commits<s->banks&&d.commit_slot==2*(s->commits&1),
                "commit offered without earlier paid stock bank destination/strobe");
            if(d.commit_ready)++s->commits;
        }
        const bool accepted=d.probe_valid&&d.probe_ready;
        const unsigned service=d.service_dma_fire;
        need(!(d.service_dma_valid&2)&&!(service&2)&&(!service||service==1||service==4)
            &&d.bank_fire==(service|(accepted?(1u<<d.probe_slot):0u)),"unselected bank saw service traffic or DMA mux broke stock edge");
        for(unsigned slot=0;slot<3;++slot) {
            if(bit(d.service_dma_valid,slot)) {
                need(s&&s->children==1&&!s->service&&s->banks<bytes(unsigned(active))/2,
                    "unexpected grouped bank write before actual accepted child or beyond allowed prefix");
                unsigned e=s->banks/2,off=offsets[e]%32;
                need(slot==2*(s->banks&1)&&d.bank_row[slot]==bank_row(unsigned(active),offsets[e]/32)
                    &&bit(d.bank_write,slot),"wrong original physical recipient, SW32 row or write direction");
                if(bit(service,slot)) {
                    need(d.bank_wmask[slot]==(1u<<(off/8))&&d.bank_strb[slot]==(Word(15)<<off)
                        &&le(unpack<32>(d.bank_data[slot]),off,4)==words[e],"actual bank SRAM enables/data missed fill or source element");
                    if(e<4){need(s->reads==0&&!s->narrow,"OOB fill issued an actual source read");++oob_stores;}
                    else need(s->narrow>=e-3,"source element reached actual SRAM before its narrow response");
                    ++s->banks;
                }
            }
            if(!bit(d.bank_fire,slot))need(d.bank_wmask[slot]==0,"unowned physical SRAM write");
        }
        if(accepted) {
            need(!s&&probe_offer&&d.probe_slot==probe_offer->slot&&!service,"external actual direct SRAM audit accepted under lease");
            const auto x=*probe_offer;const unsigned r=bank_row(x.job,x.half);
            need(d.bank_row[x.slot]==r&&bit(d.bank_write,x.slot)==x.write,"audit did not traverse correct physical stock row");
            if(x.write) {
                need(!binds&&d.bank_wmask[x.slot]==15&&d.bank_strb[x.slot]==0xffffffffu
                    &&unpack<32>(d.bank_data[x.slot])==seed(x.slot,r),"real physical seed did not set all distinct bank bytes");
                ++seeds;inactive_writes+=unsigned(x.slot==1);
            } else {
                need(receipts==2&&!probe_read&&!d.bank_wmask[x.slot],"readback obtained before both real group receipts");
                probe_read=x;
            }
            probe_offer.reset();
        }
        if(d.probe_rsp_valid) {
            need(!s&&probe_read&&d.probe_rsp_tag==probe_read->tag
                &&unpack<32>(d.probe_rsp_data)==expected(probe_read->slot,probe_read->job,probe_read->half),
                "true tagged full-row SRAM readback lost untouched holes, error suffix or nonrecipient data");
            if(d.probe_rsp_ready){++endpoint_audits[probe_read->slot];++audits;probe_read.reset();}
        }
    }
    void backend(Scenario* s) {
        if(d.publish_valid) {
            need(s&&s->m[0].claims==1&&s->m[1].claims==1&&!s->publishes&&!d.claim_fire,
                 "single shared descriptor offered before both actual programs consumed CLAIM");
            if(d.publish_fire)++s->publishes;
        }
        if(d.child_valid) {
            need(s&&s->publishes==1&&f[cas_start(unsigned(active))+2].guard&&f[cas_start(unsigned(active))+3].guard
                &&d.child_tag==group(unsigned(active))&&d.child_mask==5&&!s->children,
                "actual issued grouped CTA command was not fed by both paid metadata reads");
            if(d.child_fire)++s->children;
        }
        if(d.narrow_valid) {
            need(s&&s->children==1&&s->banks>=8&&s->reads<(active?3u:8u)&&s->reads==s->narrow
                &&d.narrow_addr==0x520+4*s->reads&&d.narrow_size==2,
                "actual narrow source request not rank-five contiguous byte address following the four OOB fills");
            if(d.narrow_ready)++s->reads;
        }
        if(d.narrow_rsp_valid) {
            need(s&&s->reads==s->narrow+1&&s->narrow<(active?3u:8u)
                &&f[cas_start(unsigned(active))+4+s->narrow].guard&&!d.narrow_corrected
                &&bool(d.narrow_error)==(active==1&&s->narrow==2)
                &&d.narrow_data==(d.narrow_error?0:words[4+s->narrow]),
                "narrow source reply missing owned guard return, exact coded word or real error");
            if(d.narrow_rsp_ready)++s->narrow;
        }
        need((d.event_valid&2)==0,"unselected CTA endpoint offered completion");
        for(unsigned slot=0;slot<3;slot+=2)if(bit(d.event_valid,slot)) {
            need(s&&s->children==1&&!bit(s->events,slot)&&s->commits==bytes(unsigned(active))/2
                &&s->banks==s->commits&&s->narrow==(active?3u:8u)
                &&d.event_tag[slot]==group(unsigned(active))&&d.event_bytes[slot]==bytes(unsigned(active))
                &&d.event_outcome[slot]==(active?2:0),"per-recipient raw P9 event didn't follow actual stock prefix and media result");
            if(bit(d.event_ready,slot)) {
                need(bit(d.event_allow,slot/2),"CTA event transferable despite its own independent acceptance permit being held low");
                s->events|=1u<<slot;++event_transfers;
            }
        }
        if(s&&(s->events==1||s->events==4)&&d.event_valid&&!(d.event_valid&d.event_ready)) {
            need(!d.agg_valid&&!d.service_valid&&!d.result_valid&&!d.rsp_valid,
                "unpaid peer CTA event incorrectly permitted aggregate or mailbox settlement");++s->held_event;
        }
        if(d.agg_valid) {
            need(s&&s->events==5&&!s->agg&&d.agg_tag==group(unsigned(active))&&d.agg_mask==5&&d.agg_notified==5
                &&d.agg_outcome==(active?2:0)&&d.agg_status==status(unsigned(active))&&!d.agg_codec
                &&d.agg_bytes[0]==bytes(unsigned(active))&&d.agg_bytes[1]==0&&d.agg_bytes[2]==bytes(unsigned(active)),
                "actual P9 aggregate doesn't reconcile with both independently retired raw recipient events");
            if(d.agg_ready)++s->agg;
        }
        if(d.service_valid) {
            need(s&&s->agg==1&&s->events==5&&!s->service&&!d.result_valid,
                 "P41 terminal early, duplicated, or independently posted result offered before capture");
            if(d.service_ready)++s->service;
        }
    }
    void group_edges(Scenario* s) {
        if(s) {
            const unsigned j=unsigned(active);
            need(d.lease_active&&d.lease_seq==group(j)&&d.lease_member[0]==seq(j,0)&&d.lease_member[1]==seq(j,1)
                &&!d.bind_ready,"group grant or physical recipient identity changed while still owned");
            if(d.bind_valid)++queued;
            if(s->m[0].claims+s->m[1].claims==1&&!d.claim_fire) {
                need(!d.publish_valid&&!d.guard_req_valid&&!d.child_valid&&!d.result_valid,
                    "one authentic program claim was enough to publish grouped metadata");++s->skewed_claim;
            }
            if(s->m[0].drains+s->m[1].drains==1) {
                need(!d.rsp_valid&&!d.bind_ready&&!d.kmu_fire&&!d.core_launch,
                     "first private drain recycled still-entitled physical peer/grant");++s->held_drain;
            }
        } else need(!d.lease_active&&!d.rsp_valid&&!d.lease_admitted&&!d.lease_claimed&&!d.lease_program_acked,
                    "host has an unowned group result/lease");
        if(d.rsp_valid) {
            const unsigned j=unsigned(active);
            need(s&&s->service==1&&s->agg==1&&s->events==5&&!s->outer
                &&s->m[0].drains==1&&s->m[1].drains==1&&s->m[0].acks==1&&s->m[1].acks==1
                &&d.lease_drained==3&&!d.nested_active&&d.rsp_seq==group(j)&&d.rsp_status==status(j)
                &&d.rsp_bytes[0]==bytes(j)&&d.rsp_bytes[1]==bytes(j)
                &&d.rsp_publish_status==0&&d.rsp_publish_committed_bytes==128
                &&d.rsp_fetch_valid&&!d.rsp_fetch_status&&d.rsp_fetch_meta_beats==2&&!d.rsp_fetch_corrected
                &&d.rsp_child_valid&&d.rsp_agg_cta_mask==5&&d.rsp_agg_notified_mask==5
                &&d.rsp_agg_outcome==(j?2:0)&&d.rsp_agg_status==status(j)&&!d.rsp_agg_codec_status
                &&d.rsp_cta_valid==5&&!d.rsp_lease_protocol_fault,
                "held group receipt did not reflect both authentic program ACKs/drains and true hierarchical result");
            for(unsigned slot=0;slot<3;++slot) {
                const unsigned value=slot==1?0:bytes(j),outcome=slot==1?0:(j?2:0);
                need(d.rsp_agg_bytes[slot]==value&&d.rsp_cta_bytes[slot]==value&&d.rsp_cta_outcome[slot]==outcome,
                    "offered typed group result lost a slot's true accepted event, status or byte count");
            }
            if(!d.rsp_ready)++s->held_outer;
            else {++s->outer;++receipts;active=-1;}
        }
        if(d.bind_valid&&d.bind_ready) {
            need(!s&&binds==receipts&&binds<2&&d.group_tag==group(binds)
                &&d.member_seq[0]==seq(binds,0)&&d.member_seq[1]==seq(binds,1)&&d.destination==dst(binds),
                "real submission reused pending old allocations or wrong explicit identities");
            active=int(binds);++jobs[binds].binds;++binds;
        }
    }
    void tick() {
        need(cycles<budget,"global watchdog");d.clk=0;drive();d.eval();
        const bool submission=d.bind_valid&&d.bind_ready;
        if(!d.reset) {
            auto* s=active>=0 ? &jobs[unsigned(active)] : nullptr;
            need(!d.unused_traffic&&!d.provider_fault&&!d.service_fault&&!d.guard_protocol_fault
                &&!d.phy_protocol_fault&&!d.refresh_overdue,"unexpected real stock or guarded-layer diagnostic");
            need(d.mailbox_fault==diagnosed,"per-core sticky mailbox diagnostic not caused by prior actual foreign ACK SD");
            if(s&&s->m[0].claims+s->m[1].claims<2)
                need(!d.publish_valid&&!d.guard_req_valid&&!d.child_valid,"publisher or guard active without both earlier claims");
            for(unsigned i=0;i<2;++i)member_io(i,s);
            media(s);banks(s);backend(s);
            for(unsigned i=0;i<2;++i)member_edges(i,s);
            group_edges(s);
        }
        d.clk=1;d.eval();++cycles;if(submission)d.bind_valid=0;
    }
    void config(unsigned mask,unsigned addr,Word value) {
        d.dcr_addr=addr;d.dcr_data=value;d.dcr_valid=Byte(mask);tick();d.dcr_valid=0;
    }
    void identities(unsigned j) {
        for(unsigned i=0;i<2;++i) config(1u<<i,0x014,seq(j,i));
        config(3,0x015,0);
    }
    void setup() {
        config(3,0x010,Word(pc));config(3,0x011,0);config(3,0x012,Word(pc));config(3,0x013,0);
        identities(0);
        for(unsigned a=0x016;a<=0x01b;++a) config(3,a,1);
        config(3,0x01c,0x4000);config(3,0x01d,1);config(3,0x01e,4);
        config(3,0x01f,0);config(3,0x020,0);
        for(unsigned a=0x021;a<=0x023;++a)config(3,a,1);
        tick();tick();
    }
    void submit(unsigned j) {
        d.group_tag=group(j);d.member_seq[0]=seq(j,0);d.member_seq[1]=seq(j,1);
        d.destination=dst(j);d.bind_valid=1;
    }
    void start(unsigned i) {d.kmu_start=Byte(1u<<i);tick();d.kmu_start=0;}
    void audit(unsigned slot,unsigned j,unsigned h,bool writing) {
        need(!probe_offer&&!probe_read&&!d.bind_valid,"audit launched over old tagged debt or queued bind");
        // Real DMA tag is a narrow independent value; do not invent receiving slot identity from it.
        const unsigned tag=(j+h+slot)&1;
        probe_offer=Probe{slot,j,h,tag,writing};d.probe_valid=1;d.probe_slot=slot;d.probe_write=writing;
        d.probe_tag=tag;d.probe_row=bank_row(j,h);pack(d.probe_data,writing?seed(slot,d.probe_row):Row{});
        until([&]{return !probe_offer;},"stock endpoint didn't accept independent seed/read probe");
        d.probe_valid=0;
        if(!writing) {
            until([&]{return bool(d.probe_rsp_valid);},"actual stock audit read never returned");
            for(unsigned n=0;n<3;++n)tick();
            d.probe_rsp_ready=1;until([&]{return !probe_read;},"held tagged SRAM audit was not accepted");
            d.probe_rsp_ready=0;
        }
    }
    void scenario(unsigned j) {
        auto& s=jobs[j];
        const unsigned first=j==0?0:1,other=1-first;
        d.event_allow=Byte(1u<<first);d.ack_allow=0;d.sink_ready=3;
        until([&]{return s.binds==1;},"trusted grouped bind not accepted after prior receipt");
        start(first);
        until([&]{return s.m[first].claims==1;},"genuine first private KMU/start/program CLAIM missing");
        for(unsigned n=0;n<hold;++n)tick();
        need(s.skewed_claim>=hold&&!s.m[other].admitted&&!s.publishes,
            "early single real owner was not observed without its peer");
        allow_fetch[other]=false;start(other);
        until([&]{return s.m[other].admitted&&ins[other]&&ins[other]->addr==pc;},
              "second selected private stock island did not actually fetch its first instruction");
        for(unsigned n=0;n<hold;++n)tick();
        need(!s.m[other].claims&&!s.publishes&&!s.children,"metadata prelaunch while second core has an owed first fetch");
        allow_fetch[other]=true;
        const unsigned upper=cas_start(j)+1;
        until([&]{return owed(upper)&&s.m[0].empty&&s.m[1].empty;},
            "genuine upper metadata WRITE and two actual polling programs never overlapped");
        for(unsigned n=0;n<hold;++n)tick();
        need(s.held_meta>=hold&&!s.children&&!s.banks&&s.publishes==1,"upper metadata-WR hold not actually witnessed");
        f[upper].due=cycles;
        if(j) {
            until([&]{return owed(18)&&s.commits==12;},"actual third shared source token didn't arrive after two accepted source words");
            for(unsigned n=0;n<hold;++n)tick();
            need(s.held_failure>=hold&&s.banks==12&&!s.m[0].results&&!s.m[1].results,"failure hold didn't protect real prefixes");
            f[18].due=cycles;
        }
        const unsigned first_event=1u<<(2*first);
        until([&]{return s.events==first_event;},"first real admitted raw CTA completion did not transfer");
        for(unsigned n=0;n<hold;++n)tick();
        need(s.held_event>=hold&&!s.agg&&!s.service&&!s.m[0].results&&!s.m[1].results,
            "did not isolate opposite real P9 event debt before aggregate");
        d.event_allow=3;
        until([&]{return s.m[0].results==1&&s.m[1].results==1;},"paid P41 aggregate not posted once to both genuine mailboxes");
        // Stop only one posted result return before acceptance. Its peer executes normally.
        until([&]{return reads[first]&&reads[first]->k==Result;},
            "program didn't issue actual LD for result-bearing (not old/poll) sequence");
        hold_island=first;setbit(d.d_return_allow,first,false);
        const unsigned old_held=held_return;
        for(unsigned n=0;n<hold;++n)tick();
        need(held_return>=old_held+hold&&s.m[first].resultseq==0,"true result sequence response failed to hold its seen bit low");
        setbit(d.d_return_allow,first,true);hold_island=2;
        until([&]{return d.ack_valid==3&&ins[0]&&ins[1]&&ins[0]->addr==exit_pc&&ins[1]->addr==exit_pc;},
            "both programs did not reach separate real correct ACK/owed exit instructions");
        if(j==0) {identities(1);submit(1);}
        for(unsigned n=0;n<hold;++n)tick();
        need(!s.m[0].acks&&!s.m[1].acks&&s.m[0].stall_ack>=hold&&s.m[1].stall_ack>=hold,
            "separate authentic provider ACKs not both held");
        const unsigned early=j==0?1:0,late=1-early;
        d.ack_allow=Byte(1u<<early);
        until([&]{return s.m[early].acks==1;},"first program ACK was not independently paid");
        for(unsigned n=0;n<hold;++n)tick();
        s.m[early].allow_exit=true;
        until([&]{return s.m[early].drains==1;},"first core's true execution drain/P53 release missing");
        need(!s.m[late].acks&&!s.m[late].drains&&!s.outer,"other island was recycled on peer release");
        setbit(d.ack_allow,late,true);
        until([&]{return s.m[late].acks==1;},"second correct native ACK did not transfer");
        for(unsigned n=0;n<hold;++n)tick();
        need(s.held_drain>=hold&&s.m[late].stall_exit>=hold&&!s.m[late].drains&&!s.outer
            &&bit(d.core_busy,late)&&ins[late]&&ins[late]->addr==exit_pc
            &&s.m[early].exits==1&&!bit(d.nested_active,early),"first fully retired core improperly freed live peer/grants");
        s.m[late].allow_exit=true;
        until([&]{return bool(d.rsp_valid);},"both genuine cores drained but no independent host terminal");
        for(unsigned n=0;n<hold;++n)tick();
        need(s.held_outer>=hold&&!s.outer&&d.nested_active==0&&d.lease_active
            &&(j!=0||d.bind_valid)&&!d.bind_ready,"final external grant did not hold while nested mailboxes already idle");
        d.rsp_ready=1;until([&]{return s.outer==1;},"held group receipt not accepted");d.rsp_ready=0;
        for(unsigned i=0;i<2;++i) {
            const auto& m=s.m[i];
            need(m.admitted==1&&m.claimstore==1&&m.claims==1&&m.results==1&&m.version==1&&m.empty>0
                &&m.resultseq==1&&m.resultstatus==1&&m.bad_ack==1&&m.good_ack==1&&m.acks==1&&m.drains==1&&m.exits==1
                &&m.localreq==(j?0u:2u)&&m.localret==m.localreq&&m.outputs==(j?1u:2u)&&m.ireads==m.ireturns
                &&m.executed[0]&&m.executed[5]&&m.executed[8]&&m.executed[9]&&m.executed[11]&&m.executed[24]
                &&m.executed[25]&&m.executed[j?21:16]&&m.executed[j?21:18],"independent stock firmware path did not close");
        }
        need(s.binds==1&&s.publishes==1&&s.children==1&&s.events==5&&s.agg==1&&s.service==1
            &&s.banks==bytes(j)/2&&s.commits==s.banks&&s.reads==(j?3u:8u)&&s.narrow==s.reads,
            "group's actual hierarchy and each payment did not close");
    }
public:
    void run() {
        d.clk=0;d.reset=1;d.bind_valid=0;d.rsp_ready=0;d.group_tag=0;d.member_seq[0]=0;d.member_seq[1]=0;
        d.destination=0;d.dcr_valid=0;d.dcr_addr=0;d.dcr_data=0;d.kmu_start=0;d.event_allow=0;d.ack_allow=0;
        d.sink_ready=0;d.d_return_allow=3;d.probe_valid=0;d.probe_write=0;d.probe_rsp_ready=0;
        d.probe_slot=0;d.probe_row=0;d.probe_tag=0;pack(d.probe_data,Row{});
        for(unsigned n=0;n<6;++n)tick();
        d.reset=0;tick();
        // A permanently invalid input is not allowed to mutate under a held
        // VALID. End that isolated test by resetting both peers before the real
        // stock SRAM seeds/DCR configuration and the two legal submissions.
        submit(0);d.member_seq[1]=d.member_seq[0];
        for(unsigned n=0;n<hold;++n){tick();need(!d.bind_ready&&!binds&&!d.lease_active,"aliased member identities accepted");}
        d.reset=1;tick();d.bind_valid=0;tick();d.reset=0;tick();
        for(unsigned j=0;j<2;++j)for(unsigned s=0;s<3;++s)for(unsigned h=0;h<2;++h)audit(s,j,h,true);
        setup();
        submit(0);scenario(0);scenario(1);
        for(unsigned j=0;j<2;++j)for(unsigned s=0;s<3;++s)for(unsigned h=0;h<2;++h)audit(s,j,h,false);
        for(unsigned n=0;n<hold;++n) {
            tick();need(!d.lease_active&&!d.nested_active&&!d.core_busy&&!d.kmu_busy&&!d.lsu_busy&&!d.i_valid&&!d.d_valid
                &&!d.bank_fire&&!d.event_valid&&!d.guard_req_valid&&!d.native_req_valid&&!d.rsp_valid,
                "new work appeared after both groups and all SRAM audits retired");++quiet;
        }
        need(guard_count==std::array<unsigned,3>{4,4,11}&&guard_returns==guard_count&&nreq==19&&nret==19
            &&cas_count==std::array<unsigned,2>{15,4}&&physical_errors==1&&metadata_commits==4
            &&codes[0]==ecc(metadata(0))&&codes[1]==ecc(metadata(1))&&codes[2]==ecc(source)&&live==std::array<int,2>{-1,-1},
            "held-modeled encoded media ledger did not reconcile original metadata writes, source words or true failing read");
        for(const auto& x:f)need(x.offered&&x.issued&&x.cas&&x.returned&&x.native&&x.guard,"residual media debt");
        need(binds==2&&receipts==2&&real_kmu==4&&acknowledged==4&&real_outputs==6&&real_local_reads==4&&real_dreads==real_dreturns
            &&event_transfers==4&&oob_stores==16&&seeds==12&&audits==12&&inactive_writes==4&&diagnosed==3&&queued>=3*hold
            &&endpoint_audits[0]==4&&endpoint_audits[1]==4&&endpoint_audits[2]==4,"end-to-end group payments not exact");
        unsigned ierr=0,iret=0,polls=0,acks=0,drains=0;
        for(const auto& s:jobs)for(const auto& m:s.m){ierr+=m.ireads;iret+=m.ireturns;polls+=m.empty;acks+=m.bad_ack;drains+=m.drains;}
        need(ierr==iret&&real_dreads==polls+12,"stock I/D ledgers globally unbalanced");
        d.final();
        std::cout<<"PASS dxa_v2_rv64_guarded_cta_pair_service checks="<<checks<<" cycles="<<cycles
            <<" groups="<<binds<<" public_results="<<receipts<<" core_admissions="<<real_kmu
            <<" i_reads="<<ierr<<" i_returns="<<iret<<" d_reads="<<real_dreads<<" d_returns="<<real_dreturns
            <<" empty_polls="<<polls<<" private_outputs="<<real_outputs<<" local_reads="<<real_local_reads
            <<" foreign_acks="<<acks<<" program_acks="<<acknowledged<<" inner_releases="<<drains
            <<" p0_writes="<<guard_count[0]<<" p1_reads="<<guard_count[1]<<" p2_reads="<<guard_count[2]
            <<" native_requests="<<nreq<<" native_returns="<<nret<<" phy_lane0="<<cas_count[0]
            <<" phy_lane1="<<cas_count[1]<<" phy_errors="<<physical_errors<<" metadata_commits="<<metadata_commits
            <<" good_bank_writes="<<jobs[0].banks<<" fail_bank_writes="<<jobs[1].banks
            <<" good_commits="<<jobs[0].commits<<" fail_commits="<<jobs[1].commits<<" oob_writes="<<oob_stores
            <<" cta_events="<<event_transfers<<" aggregates="<<jobs[0].agg+jobs[1].agg
            <<" seeds="<<seeds<<" audits="<<audits<<" peer_audits="<<endpoint_audits[1]
            <<" claim_skew="<<jobs[0].skewed_claim+jobs[1].skewed_claim<<" held_upper="<<jobs[0].held_meta+jobs[1].held_meta
            <<" held_failure="<<jobs[1].held_failure<<" held_event="<<jobs[0].held_event+jobs[1].held_event
            <<" held_return="<<held_return<<" held_peer="<<jobs[0].held_drain+jobs[1].held_drain
            <<" held_outer="<<jobs[0].held_outer+jobs[1].held_outer<<" queued_hold="<<queued<<" quiet="<<quiet<<'\n';
    }
};
}
int main(int argc,char**argv){
    Verilated::commandArgs(argc,argv);
    try{Bench b;b.run();return 0;}
    catch(const std::exception& e){std::cerr<<"test_dxa_v2_rv64_guarded_cta_pair_service: "<<e.what()<<'\n';return 1;}
}
