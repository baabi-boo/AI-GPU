// SPDX-License-Identifier: Apache-2.0
// Independent two-owner stock-RV64 witness for guarded raw LZ4. Both
// descriptors traverse actual media. Successful and malformed streams use
// disjoint input spans and different motifs; neither supplies a synthetic
// decoder result or a direct private mailbox result.
#include "Vtb_dxa_v2_rv64_guarded_cta_pair_lz4_top.h"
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
constexpr Quad pc=0x20000, mailbox=0x9000, sink=0x9100, tail_sink=0x9120;
constexpr Quad local_base=0x1fffc0000ULL;
constexpr unsigned hold=9, budget=30000, limit=6100, never=std::numeric_limits<unsigned>::max();
constexpr unsigned raw_lz4=0, ok=0, de_error=5, distance=3, xfer_fail=2;
constexpr unsigned expected_bytes=48, committed_prefix=32, initial_input=12;
constexpr unsigned dst(unsigned j) {return j==0 ? 0x160 : 0x260;}
constexpr unsigned bytes(unsigned j) {return j==0 ? expected_bytes : committed_prefix;}
constexpr unsigned status(unsigned j) {return j==0 ? ok : de_error;}
constexpr unsigned codec_status(unsigned j) {return j==0 ? ok : distance;}
constexpr Word group(unsigned j) {return j==0 ? 0x2711bc03u : 0x61dd14aeu;}
constexpr Word seq(unsigned j,unsigned i) {return (j==0 ? 0x511u : 0x6a3u)^(i*0x40u);}
constexpr unsigned cas_start(unsigned j) {return j==0 ? 0 : 9;}
constexpr unsigned cas_tail(unsigned j) {return cas_start(j)+6;}
constexpr unsigned source_addr(unsigned j) {return j==0 ? 0x534 : 0x5b4;}
constexpr unsigned grant_base(unsigned j) {return j==0 ? 0x500 : 0x580;}
constexpr unsigned grant_end(unsigned j) {return grant_base(j)+128;}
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
             imm(0x13,0,7,0,48),bne(10,7,26-15),ld(12,9,0x178),sd(12,6,256),
             ld(13,9,0x180+island*8),sd(13,6,288),jmp(22-20),sd(10,6,256),
             imm(0x13,4,7,5,0x40),sd(7,6,96),sd(5,6,96),0x0000000bu,
             imm(0x13,0,12,0,4095),sd(12,6,256),0x0000000bu}};
}
constexpr unsigned exit_index=25;
constexpr Quad exit_pc=pc+4*exit_index;
static_assert(program(0)[2]==0x08033383u&&program(1)[10]==0xfe539ee3u&&program(0)[16]==0x1784b603u
              &&program(0)[18]!=program(1)[18]&&seq(0,0)!=seq(0,1)&&seq(1,0)!=seq(1,1));

// Reference LE128 bytes, not encoded by the DUT or by a shadow publisher.
constexpr char metadata_good[] =
    "4458413201010308340500000000000000000000000000000000060000000000"
    "0000000000000000000000000000000000000000000000000000000000000000"
    "0000000000000000000000000000000000000000000000000000000000003000"
    "00001e0000000000000000000000000000000000000000000000000000000000";
constexpr char metadata_failed[] =
    "4458413201010308b40500000000000000000000000000000000060000000000"
    "0000000000000000000000000000000000000000000000000000000000000000"
    "0000000000000000000000000000000000000000000000000000000000003000"
    "00000f0000000000000000000000000000000000000000000000000000000000";
// Successful block: 8 literals, 24 bytes of overlapping distance-8 copy,
// then 16 terminal literals. Failure uses different initial literals and
// a zero-offset match only once that good 32-byte prefix is already paid.
constexpr char frame_good[] =
    "8f1973a64ce205bd80080005f001b34fe910227dc6515a89a403fc3762dd";
constexpr char frame_failed[] =
    "8fb642991760d52ef3080005000000";
constexpr std::array<Quad,2> motif{{0x80bd05e24ca67319ULL,0xf32ed560179942b6ULL}};
constexpr std::array<Quad,2> tail{{0x51c67d2210e94fb3ULL,0xdd6237fc03a4895aULL}};
template<std::size_t N> constexpr auto literal(const char (&s)[N]) {
    static_assert(N%2==1);
    std::array<Byte,(N-1)/2> b{};
    const auto digit=[](char k){return unsigned(k>='a' ? k-'a'+10 : k-'0');};
    for (unsigned i=0;i<b.size();++i) b[i]=Byte((digit(s[2*i])<<4)|digit(s[2*i+1]));
    return b;
}
constexpr std::array<Descriptor,2> descs{{literal(metadata_good),literal(metadata_failed)}};
constexpr auto good_block=literal(frame_good);
constexpr auto bad_block=literal(frame_failed);
constexpr unsigned frame_size(unsigned j) {return j==0 ? good_block.size() : bad_block.size();}
constexpr Byte frame(unsigned j,unsigned i) {return j==0 ? good_block[i] : bad_block[i];}
constexpr Quad word(unsigned j,unsigned i) {return i<4 ? motif[j] : tail[i-4];}
constexpr Byte decoded(unsigned j,unsigned n) {return Byte(word(j,n/8)>>(8*(n%8)));}
constexpr unsigned bank_row(unsigned j,unsigned half) {return dst(j)/32+half;}
constexpr Beat metadata(unsigned j,unsigned part) {
    Beat a{};
    for(unsigned k=0;k<a.size();++k)a[k]=descs[j][64*part+k];
    return a;
}
constexpr Beat dirty(unsigned b) {
    Beat a{};for(unsigned k=0;k<a.size();++k)a[k]=Byte(0x33+93*k+27*b);return a;
}
constexpr Beat payload(unsigned beat) {
    Beat a{};
    const unsigned who=unsigned(beat>=22);
    for(unsigned i=0;i<a.size();++i) {
        const unsigned addr=beat*64+i, base=source_addr(who);
        a[i]=(addr>=base&&addr<base+frame_size(who))
            ? frame(who,addr-base) : Byte((addr*113)^(addr>>4)^0x47);
    }
    return a;
}
constexpr Row seed(unsigned slot,unsigned row) {
    Row a{};for(unsigned b=0;b<a.size();++b)a[b]=Byte((0x95+37*slot+43*row+19*b)^(b*3+slot));return a;
}
constexpr Row expected(unsigned slot,unsigned j,unsigned half) {
    Row a=seed(slot,bank_row(j,half));
    if(slot==1) return a;
    for(unsigned b=0;b<a.size()&&32*half+b<bytes(j);++b) a[b]=decoded(j,32*half+b);
    return a;
}
template<std::size_t N> constexpr Quad le(const std::array<Byte,N>& a,unsigned off,unsigned n) {
    Quad q=0;for(unsigned b=0;b<n;++b)q|=Quad(a[off+b])<<(8*b);return q;
}
struct Slice {unsigned addr,log2;};
constexpr std::array<Slice,5> good_slices{{{0x534,2},{0x538,3},{0x540,3},{0x548,3},{0x550,1}}};
constexpr std::array<Slice,4> bad_slices{{{0x5b4,2},{0x5b8,3},{0x5c0,1},{0x5c2,0}}};
constexpr unsigned slices(unsigned j) {return j==0 ? good_slices.size() : bad_slices.size();}
constexpr Slice slice(unsigned j,unsigned i) {return j==0 ? good_slices[i] : bad_slices[i];}
constexpr Quad slice_word(unsigned j,Slice q) {
    Quad v=0;
    for(unsigned b=0;b<(1u<<q.log2);++b) v|=Quad(frame(j,q.addr-source_addr(j)+b))<<(8*b);
    return v;
}
constexpr bool fixture_geometry() {
    for(unsigned j=0;j<2;++j) {
        if(le(descs[j],0,8)!=0x0803010132415844ULL||le(descs[j],8,8)!=source_addr(j)
            ||le(descs[j],26,2)!=6||le(descs[j],94,4)!=expected_bytes||le(descs[j],98,4)!=frame_size(j)) return false;
        unsigned address=source_addr(j);
        for(unsigned k=0;k<slices(j);++k) {
            const auto q=slice(j,k);
            const unsigned count=1u<<q.log2;
            if(q.addr!=address||q.addr%count||q.addr%64+count>64||q.addr<grant_base(j)||q.addr+count>grant_end(j)) return false;
            address+=count;
        }
        if(address!=source_addr(j)+frame_size(j)||slice(j,2).addr!=source_addr(j)+initial_input
            ||slice(j,2).addr%64||frame(j,0)!=0x8f||frame(j,9)!=8||frame(j,10)!=0||frame(j,11)!=5) return false;
        for(unsigned k=0;k<8;++k)
            if(frame(j,k+1)!=decoded(j,k)||decoded(j,k)!=decoded(j,k+24)) return false;
    }
    for(unsigned n=0;n<16;++n) if(frame(0,n+14)!=decoded(0,n+32)) return false;
    return frame(0,12)==0xf0&&frame(0,13)==1&&frame(1,12)==0&&frame(1,13)==0&&frame(1,14)==0;
}
static_assert(fixture_geometry()&&frame_size(0)==30&&frame_size(1)==15&&motif[0]!=motif[1]
    &&tail[0]!=tail[1]&&le(expected(2,1,1),0,8)==le(seed(2,bank_row(1,1)),0,8)
    &&source_addr(0)+frame_size(0)==0x552&&source_addr(1)+frame_size(1)==0x5c3);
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
struct Op {unsigned job,port,beat,tag;};
constexpr Op op(unsigned n) {
    const unsigned j=n>=cas_start(1),k=n-cas_start(j);
    return {j,k<2?0u:k<4?1u:2u,k<4?24u+(k&1):slice(j,k-4).addr/64,k<4?2*j+(k&1):0xd0u};
}
constexpr unsigned code_slot(unsigned beat){return beat-20;}
constexpr unsigned num_ops=17;
static_assert(op(cas_tail(0)).beat==21&&op(cas_tail(1)).beat==23&&op(num_ops-1).beat==23);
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
    unsigned binds=0,publishes=0,children=0,reads=0,narrow=0,narrow_bytes=0;
    unsigned raw_launch=0,raw_input=0,raw_output=0,raw_result=0,engine_done=0;
    unsigned banks=0,commits=0,events=0,agg=0,service=0,outer=0;
    unsigned skewed_claim=0,held_meta=0,held_tail=0,held_event=0,held_drain=0,held_outer=0;
};
struct Probe {unsigned slot,job,half,tag;bool write;};
class Bench {
    Vtb_dxa_v2_rv64_guarded_cta_pair_lz4_top d;
    std::array<Scenario,2> jobs{};
    int active=-1;
    unsigned cycles=0,checks=0,binds=0,receipts=0,diagnosed=0,queued=0,seeds=0,audits=0;
    std::array<std::optional<Ins>,2> ins{};
    std::array<std::optional<Read>,2> reads{};
    std::array<std::optional<Quad>,2> locals{};
    std::array<bool,2> allow_fetch{{true,true}};
    std::array<int,2> live{{-1,-1}};
    std::array<Flight,num_ops> f{};
    std::array<Code,6> codes{{ecc(payload(20)),ecc(payload(21)),ecc(payload(22)),ecc(payload(23)),
                              ecc(dirty(0)),ecc(dirty(1))}};
    std::array<unsigned,3> guard_count{},guard_returns{};
    std::array<unsigned,2> cas_count{};
    unsigned nreq=0,nret=0,physical_returns=0,metadata_commits=0,event_transfers=0;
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
        if(request)return p.port==0 ? metadata(p.job,p.beat-24) : Beat{};
        if(p.port==0)return {};
        return p.port==1 ? metadata(p.job,p.beat-24) : payload(p.beat);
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
                    setbit(d.phy_cpl_valid,lane,true);
                    d.phy_cpl_token[lane]=f[n].token;
                    if(x.port!=0)r=codes[code_slot(x.beat)];
                }
            }
            pack(d.phy_cpl_rcode[lane],r);
        }
    }
    void media(Scenario* s) {
        const auto owner=[&](unsigned n){return s&&unsigned(active)==op(n).job;};
        for(unsigned l=0;l<2;++l)if(bit(d.phy_cpl_valid&d.phy_cpl_ready,l)) {
            need(live[l]>=0,"unowned PHY completion");
            const unsigned n=unsigned(live[l]);const auto x=op(n);
            need(owner(n)&&owed(n)&&d.phy_cpl_token[l]==f[n].token&&!bit(d.phy_cpl_error,l),
                "actual physical completion lost earlier same-lane debt or injected an invalid media error");
            if(x.port==0) {
                need(f[n].actual==ecc(metadata(x.job,x.beat-24)),"emitted metadata codeword differed before actual commit");
                codes[code_slot(x.beat)]=f[n].actual;++metadata_commits;
            }
            if(n==cas_tail(x.job)) {
                need(s->raw_input==initial_input&&s->raw_output==committed_prefix
                    &&s->banks==8&&s->commits==8&&!s->raw_result&&!s->events&&!s->service,
                    "tail guard return did not preserve both independently committed 32-byte prefixes");
            }
            f[n].returned=true;live[l]=-1;++physical_returns;
        }
        if(d.native_rsp_valid) {
            const unsigned n=find([&](unsigned k){return f[k].issued&&!f[k].native&&f[k].tag==d.native_rsp_tag;},
                                  "no previously accepted tagged native request");
            const auto x=op(n);
            need(owner(n)&&f[n].returned&&bool(d.native_rsp_write)==(x.port==0)
                &&!d.native_rsp_error&&!d.native_rsp_corrected&&unpack<64>(d.native_rsp_data)==data(n,false),
                "actual decoded native result did not match its returned physical token or payload");
            if(d.native_rsp_ready){f[n].native=true;++nret;}
        }
        for(unsigned p=0;p<3;++p)if(bit(d.guard_rsp_valid,p)) {
            const unsigned n=find([&](unsigned k){return f[k].offered&&!f[k].guard&&op(k).port==p;},
                                  "no prior same-port guarded debt");
            const auto x=op(n);
            need(owner(n)&&f[n].native&&d.guard_rsp_tag[p]==x.tag&&d.guard_rsp_op[p]==unsigned(p==0)
                &&!bit(d.guard_rsp_error,p)&&!bit(d.guard_rsp_corrected,p)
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
                "wrong LE128 write, fetch, or bounded raw LZ4 payload guard offer");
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
                &&(x.port!=0||unpack<72>(d.phy_cmd_wcode[l])==ecc(metadata(x.job,x.beat-24))),
                "actual CAS geometry/encoded write data differs from independently computed descriptor codeword");
            if(!bit(d.phy_cmd_ready,l))continue;
            need(live[l]<0,"second actual CAS reused physical lane debt");
            if(x.port==1)need(codes[code_slot(x.beat)]==ecc(metadata(x.job,x.beat-24))
                &&metadata_commits==2+2*x.job,"metadata read before two real physical write commits");
            f[n].cas=true;f[n].token=d.phy_cmd_token[l];f[n].actual=unpack<72>(d.phy_cmd_wcode[l]);
            f[n].due=(n==cas_start(x.job)+1||n==cas_tail(x.job)) ? never : cycles+3;
            live[l]=int(n);++cas_count[l];
        }
        if(!s)return;
        const unsigned upper=cas_start(unsigned(active))+1;
        if(owed(upper)&&f[upper].due==never) {
            need((d.guard_req_valid&6)==0&&!d.child_valid&&!d.narrow_valid&&!d.service_dma_valid
                &&!d.result_valid&&!d.rsp_valid,"later-stage offer before held second genuine metadata WRITE ACK");
            ++s->held_meta;
        }
        const unsigned tail_read=cas_tail(unsigned(active));
        if(owed(tail_read)&&f[tail_read].due==never) {
            need(s->narrow==2&&s->raw_input==initial_input&&s->raw_output<=committed_prefix
                &&s->banks<=8&&s->commits<=8&&!d.raw_rsp_valid&&!d.engine_done_valid&&!d.event_valid
                &&!d.agg_valid&&!d.result_valid&&!d.local_valid&&!d.rsp_valid,
                "held physical tail allowed unissued history output, a codec terminal or one early core result");
            if(s->commits==8) {
                need(s->raw_output==committed_prefix&&s->banks==8&&!d.service_dma_valid,
                    "paid held-tail prefix is not an exact overlap-copy to both real LMEMs");
                ++s->held_tail;
            }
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
                    ||addr==mailbox+96||addr==mailbox+128 : write&&(addr==sink||addr==tail_sink)),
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
            } else if(addr==sink||addr==tail_sink) {
                need(m->results==1&&m->resultseq==1&&m->resultstatus==1&&!bit(d.d_mailbox,i)
                    &&!bit(d.cpu_claim|d.cpu_ack,i),"real output store before both typed mailbox reads");
                if(j==0) {
                    need(m->outputs<2&&addr==(m->outputs ? tail_sink:sink)&&value==(m->outputs ? tail[i]:motif[0])
                        // The real LSU can issue the younger load while this SD is pending.
                        // Each store still needs its own already accepted matching bank return.
                        &&m->localret>=m->outputs+1&&m->localreq>=m->localret&&m->localreq<=2,
                        "stock SD didn't contain actual overlap-copy or its island-specific literal tail word");
                } else need(!m->outputs&&addr==sink&&value==((Quad(de_error)<<32)|committed_prefix)&&!m->localreq&&!m->localret,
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
            const unsigned offset=ix==0?0x178:0x180+8*i;
            need(s&&active==0&&m->results&&m->resultstatus==1&&ix<2
                &&s->banks==12&&s->commits==12&&d.local_mask[i]==1&&!bit(d.local_write,i)
                &&d.local_strb[i]==0xff&&d.local_word[i]==(((local_base+offset)>>3)&0xffff),
                "true core local LSU used wrong or nonresident source/destination offset");
            if(bit(d.local_ready,i)) {
                need(!locals[i],"multiple local reads over one real private bank tag");
                locals[i]=d.local_tag[i];++m->localreq;++real_local_reads;
            }
        }
        if(bit(d.local_rsp_valid,i)) {
            need(m&&m->localreq==m->localret+1&&locals[i]&&d.local_rsp_tag[i]==*locals[i]&&d.local_rsp_mask[i]==1
                &&d.local_rsp_data[i]==(m->localret ? tail[i]:motif[0]),"wrong actual SRAM-return tag, overlap copy or island-specific literal tail");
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
                need(s&&s->children==1&&!s->service&&s->banks<bytes(unsigned(active))/4,
                    "unexpected grouped bank write before actual accepted decode or beyond its allowed prefix");
                const unsigned j=unsigned(active), e=s->banks/2, off=(8*e)%32;
                need(slot==2*(s->banks&1)&&d.bank_row[slot]==bank_row(j,(8*e)/32)
                    &&bit(d.bank_write,slot),"actual bank row/write did not match its selected physical recipient");
                if(bit(service,slot)) {
                    need(d.bank_wmask[slot]==(1u<<(off/8))&&d.bank_strb[slot]==(Word(255)<<off)
                        &&le(unpack<32>(d.bank_data[slot]),off,8)==word(j,e),"actual bank SRAM enables/data missed decoded eight-byte element");
                    need(s->raw_output>=8*(e+1),"bank write reached stock SRAM before eight owned real decoder bytes");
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
        const unsigned j=unsigned(active);
        if(d.child_valid) {
            need(s&&s->publishes==1&&f[cas_start(j)+2].guard&&f[cas_start(j)+3].guard
                &&d.child_tag==group(j)&&d.child_mask==5&&!s->children&&d.child_source==source_addr(j)
                &&d.child_input_bytes==frame_size(j)&&d.child_expected_bytes==expected_bytes
                &&d.child_rank==1&&d.child_elem_log2==3&&d.child_decompress&&!d.child_im2col&&d.child_codec==raw_lz4,
                "actual CTA command didn't use both paid LE128 reads or original rank/length/codec");
            if(d.child_fire)++s->children;
        }
        if(d.narrow_valid) {
            need(s&&s->raw_launch==1&&s->reads<slices(j)&&s->reads==s->narrow
                &&d.narrow_addr==slice(j,s->reads).addr&&d.narrow_size==slice(j,s->reads).log2,
                "actual feeder READ outside the expected aligned bytes or after this source span");
            if(d.narrow_ready)++s->reads;
        }
        if(d.narrow_rsp_valid) {
            need(s&&s->reads==s->narrow+1&&s->narrow<slices(j)
                &&f[cas_start(j)+4+s->narrow].guard&&!d.narrow_corrected&&!d.narrow_error
                &&d.narrow_data==slice_word(j,slice(j,s->narrow)),
                "actual clean narrow reply doesn't contain authenticated raw block bytes");
            if(d.narrow_rsp_ready) {s->narrow_bytes+=(1u<<slice(j,s->narrow).log2);++s->narrow;}
        }
        if(d.raw_req_valid) {
            need(s&&s->children==1&&!s->raw_launch&&d.raw_req_codec==raw_lz4
                &&d.raw_req_input_bytes==frame_size(j)&&d.raw_req_output_bytes==expected_bytes,
                "actual bound raw LZ4 engine wasn't launched from original compressed descriptor");
            if(d.raw_req_ready)++s->raw_launch;
        }
        if(d.raw_input_valid) {
            need(s&&s->raw_launch&&s->raw_input<s->narrow_bytes&&s->raw_input<frame_size(j)
                &&d.raw_input==frame(j,s->raw_input)&&!s->raw_result,
                "actual accepted decoder-facing byte stream missed physically read data or leaked outside declared frame");
            if(d.raw_input_ready)++s->raw_input;
        }
        if(d.raw_output_valid) {
            need(s&&s->raw_launch&&s->raw_output<bytes(j)&&!s->raw_result
                &&d.raw_output==decoded(j,s->raw_output)
                &&bool(d.raw_output_last)==(j==0&&s->raw_output+1==expected_bytes),
                "actual codec output/data/last differs from independent valid or retained partial decode");
            if(d.raw_output_ready)++s->raw_output;
        }
        if(d.raw_rsp_valid) {
            need(s&&s->raw_launch&&!s->raw_result&&s->narrow==slices(j)&&s->raw_input==frame_size(j)
                &&s->raw_output==bytes(j)&&!d.raw_output_valid&&d.raw_rsp_error==codec_status(j),
                "true raw codec terminal did not distinguish good data from late zero-distance error");
            if(d.raw_rsp_ready)++s->raw_result;
        }
        if(d.engine_done_valid) {
            need(s&&s->raw_result==1&&!s->engine_done&&s->banks==bytes(j)/4&&s->commits==s->banks
                &&d.engine_done_tag==group(j)&&d.engine_done_mask==5&&d.engine_done_status==status(j)
                &&d.engine_done_codec_status==codec_status(j)
                &&d.engine_done_bytes[0]==bytes(j)&&d.engine_done_bytes[1]==0&&d.engine_done_bytes[2]==bytes(j),
                "real engine terminal hid the raw distance or altered its paid physical prefix");
            if(d.engine_done_ready)++s->engine_done;
        }
        need((d.event_valid&2)==0,"unselected CTA endpoint offered completion");
        for(unsigned slot=0;slot<3;slot+=2)if(bit(d.event_valid,slot)) {
            need(s&&s->engine_done==1&&!bit(s->events,slot)&&s->commits==bytes(j)/4
                &&s->banks==s->commits&&s->narrow==slices(j)
                &&d.event_tag[slot]==group(j)&&d.event_bytes[slot]==bytes(j)
                &&d.event_outcome[slot]==(j?xfer_fail:ok),"actual P9 event didn't follow recipient's committed prefix and raw codec terminal");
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
            need(s&&s->events==5&&!s->agg&&d.agg_tag==group(j)&&d.agg_mask==5&&d.agg_notified==5
                &&d.agg_outcome==(j?xfer_fail:ok)&&d.agg_status==status(j)&&d.agg_codec==codec_status(j)
                &&d.agg_bytes[0]==bytes(j)&&d.agg_bytes[1]==0&&d.agg_bytes[2]==bytes(j),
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
                &&d.rsp_agg_outcome==(j?xfer_fail:ok)&&d.rsp_agg_status==status(j)&&d.rsp_agg_codec_status==codec_status(j)
                &&d.rsp_cta_valid==5&&!d.rsp_lease_protocol_fault,
                "held group receipt did not reflect both authentic program ACKs/drains and true hierarchical result");
            for(unsigned slot=0;slot<3;++slot) {
                const unsigned value=slot==1?0:bytes(j),outcome=slot==1?0:(j?xfer_fail:ok);
                need(d.rsp_agg_bytes[slot]==value&&d.rsp_cta_bytes[slot]==value&&d.rsp_cta_outcome[slot]==outcome,
                    "offered typed group result lost a slot's true accepted event, status or byte count");
            }
            if(!d.rsp_ready)++s->held_outer;
            else {++s->outer;++receipts;active=-1;}
        }
        if(d.bind_valid&&d.bind_ready) {
            need(!s&&binds==receipts&&binds<2&&d.group_tag==group(binds)
                &&d.member_seq[0]==seq(binds,0)&&d.member_seq[1]==seq(binds,1)&&d.destination==dst(binds)
                &&d.source==source_addr(binds)&&d.payload_base==grant_base(binds)
                &&d.payload_limit==grant_end(binds)&&d.frame_bytes==frame_size(binds),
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
        d.destination=dst(j);d.source=source_addr(j);d.payload_base=grant_base(j);
        d.payload_limit=grant_end(j);d.frame_bytes=frame_size(j);d.bind_valid=1;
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
        const unsigned tail_index=cas_tail(j);
        until([&]{return owed(tail_index)&&s.commits==8;},
            "no genuine pending tail read with independently paid overlap-copy prefix on both banks");
        for(unsigned n=0;n<hold;++n)tick();
        need(s.held_tail>=hold&&s.banks==8&&s.raw_input==initial_input&&s.raw_output==committed_prefix
            &&!s.raw_result&&!s.m[0].results&&!s.m[1].results,"tail hold did not independently protect two 32-byte live prefixes");
        f[tail_index].due=cycles; // same PHY READ token, clean codeword, deliberately bad *frame* in job B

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
            &&s.banks==bytes(j)/4&&s.commits==s.banks&&s.reads==slices(j)&&s.narrow==s.reads
            &&s.narrow_bytes==frame_size(j)&&s.raw_launch==1&&s.raw_input==frame_size(j)
            &&s.raw_output==bytes(j)&&s.raw_result==1&&s.engine_done==1,
            "group did not close all physically read source bytes, true decoder and paid stock writes");
    }
public:
    void run() {
        d.clk=0;d.reset=1;d.bind_valid=0;d.rsp_ready=0;d.group_tag=0;d.member_seq[0]=0;d.member_seq[1]=0;
        d.source=0;d.payload_base=0;d.payload_limit=0;d.frame_bytes=0;d.destination=0;
        d.dcr_valid=0;d.dcr_addr=0;d.dcr_data=0;d.kmu_start=0;d.event_allow=0;d.ack_allow=0;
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
        need(guard_count==std::array<unsigned,3>{4,4,9}&&guard_returns==guard_count&&nreq==num_ops&&nret==num_ops
            &&cas_count==std::array<unsigned,2>{8,9}&&physical_returns==num_ops&&metadata_commits==4
            &&codes[4]==ecc(metadata(1,0))&&codes[5]==ecc(metadata(1,1))&&live==std::array<int,2>{-1,-1},
            "actual encoded media ledger does not reconcile both real LE128 writes or every clean range-bound raw READ");
        for(unsigned b=0;b<4;++b)
            need(codes[b]==ecc(payload(20+b)),"raw payload was modified by metadata publisher or backend test");
        for(const auto& x:f)need(x.offered&&x.issued&&x.cas&&x.returned&&x.native&&x.guard,"residual media debt");
        need(binds==2&&receipts==2&&real_kmu==4&&acknowledged==4&&real_outputs==6&&real_local_reads==4&&real_dreads==real_dreturns
            &&event_transfers==4&&seeds==12&&audits==12&&inactive_writes==4&&diagnosed==3&&queued>=3*hold
            &&endpoint_audits[0]==4&&endpoint_audits[1]==4&&endpoint_audits[2]==4,"end-to-end group payments not exact");
        unsigned ierr=0,iret=0,polls=0,acks=0,drains=0;
        for(const auto& s:jobs)for(const auto& m:s.m){ierr+=m.ireads;iret+=m.ireturns;polls+=m.empty;acks+=m.bad_ack;drains+=m.drains;}
        need(ierr==iret&&real_dreads==polls+12,"stock I/D ledgers globally unbalanced");
        d.final();
        std::cout<<"PASS dxa_v2_rv64_guarded_cta_pair_lz4 checks="<<checks<<" cycles="<<cycles
            <<" groups="<<binds<<" public_results="<<receipts<<" core_admissions="<<real_kmu
            <<" i_reads="<<ierr<<" i_returns="<<iret<<" d_reads="<<real_dreads<<" d_returns="<<real_dreturns
            <<" empty_polls="<<polls<<" private_outputs="<<real_outputs<<" local_reads="<<real_local_reads
            <<" foreign_acks="<<acks<<" program_acks="<<acknowledged<<" inner_releases="<<drains
            <<" p0_writes="<<guard_count[0]<<" p1_reads="<<guard_count[1]<<" p2_reads="<<guard_count[2]
            <<" native_requests="<<nreq<<" native_returns="<<nret<<" phy_lane0="<<cas_count[0]
            <<" phy_lane1="<<cas_count[1]<<" clean_phy_returns="<<physical_returns<<" metadata_commits="<<metadata_commits
            <<" raw_a_in="<<jobs[0].raw_input<<" raw_b_in="<<jobs[1].raw_input
            <<" raw_a_out="<<jobs[0].raw_output<<" raw_b_out="<<jobs[1].raw_output
            <<" raw_terminals="<<jobs[0].raw_result+jobs[1].raw_result
            <<" engine_terminals="<<jobs[0].engine_done+jobs[1].engine_done
            <<" good_bank_writes="<<jobs[0].banks<<" fail_bank_writes="<<jobs[1].banks
            <<" good_commits="<<jobs[0].commits<<" fail_commits="<<jobs[1].commits
            <<" cta_events="<<event_transfers<<" aggregates="<<jobs[0].agg+jobs[1].agg
            <<" seeds="<<seeds<<" audits="<<audits<<" peer_audits="<<endpoint_audits[1]
            <<" claim_skew="<<jobs[0].skewed_claim+jobs[1].skewed_claim<<" held_upper="<<jobs[0].held_meta+jobs[1].held_meta
            <<" held_a_tail="<<jobs[0].held_tail<<" held_b_tail="<<jobs[1].held_tail
            <<" held_event="<<jobs[0].held_event+jobs[1].held_event
            <<" held_return="<<held_return<<" held_peer="<<jobs[0].held_drain+jobs[1].held_drain
            <<" held_outer="<<jobs[0].held_outer+jobs[1].held_outer<<" queued_hold="<<queued<<" quiet="<<quiet<<'\n';
    }
};
}
int main(int argc,char**argv){
    Verilated::commandArgs(argc,argv);
    try{Bench b;b.run();return 0;}
    catch(const std::exception& e){std::cerr<<"test_dxa_v2_rv64_guarded_cta_pair_lz4: "<<e.what()<<'\n';return 1;}
}
