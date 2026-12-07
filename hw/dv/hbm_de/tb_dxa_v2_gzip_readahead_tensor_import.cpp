// SPDX-License-Identifier: Apache-2.0
//
// Real guarded store, real two-beat descriptor fetch, and actual banked
// DXA. Expected im2col/SW32 positions are independent software literals.
#include "Vtb_dxa_v2_gzip_readahead_tensor_import_top.h"
#include <verilated.h>

#include <array>
#include <cstdint>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>

namespace {
using Byte=std::uint8_t;
using Word=std::uint32_t;
using Quad=std::uint64_t;
using Beat=std::array<Byte,64>;
using Row=std::array<Byte,32>;
using Code=std::array<Byte,72>;
using Frame=std::array<Byte,87>;
using Descriptor=std::array<Byte,128>;
constexpr Word source=0x271, source_lo=0x240, source_hi=0x340;
constexpr Word dst=0x500, dst_end=0x540, writable_end=0x580;
constexpr Word good_desc=0x600, bad_desc=0x680, metadata_lo=0x600, metadata_end=0x700;
constexpr unsigned lm_base=0x160, lm_end=0x1a0, selected=5;
constexpr unsigned source_tag=0xd0, payload_tag=0xd1, phy_read=2, phy_write=3;
constexpr unsigned ok=0, bad_context=1, fetch_fail=3, fetch_bad_span=4;
constexpr unsigned cap=12000, wait_cap=1900, hold_ticks=9;
constexpr unsigned forever=std::numeric_limits<unsigned>::max();
constexpr unsigned writer=13, meta_first=14, payload_first=16, flight_count=24;
static_assert(source+87==0x2c8 && dst/64==20 && dst+64==dst_end && 0x500+36+16+8+4+4==0x544);
static_assert(lm_base/32==11 && lm_base+64==lm_end);

struct Slice { Word addr; unsigned bytes; unsigned beat() const {return addr/64;} };
constexpr std::array<Slice,13> slices{{
    {0x271,1},{0x272,2},{0x274,4},{0x278,8},{0x280,8},{0x288,8},{0x290,8},
    {0x298,8},{0x2a0,8},{0x2a8,8},{0x2b0,8},{0x2b8,8},{0x2c0,8},
}};
constexpr std::array<unsigned,12> offsets{{0,4,8,12,16,20,24,28,48,52,56,60}};
constexpr std::array<Word,12> tensor_words{{
    0xa1b2c3d4u, 0xa1b2c3d4u, 0xa1b2c3d4u, 0xa1b2c3d4u,
    0x24db9249u, 0x48ffb66du, 0x6c23da91u, 0x9047feb5u,
    0xb46b22d9u, 0xd88f46fdu, 0xfcb36a21u, 0x20d78e45u,
}};
// Full little-endian canonical DXA2 records with one exact changed stride byte.
constexpr char good_meta_hex[] =
    "445841320105020500050000000000000200020002000200000002000200010001000300"
    "000000000000000000000000000000000000000004000000000008000000000010000000"
    "0000200000000000000000000000d4c3b2a1556677883000000000000000010001000100"
    "0100010000000100000000000000000000000000";
constexpr char bad_meta_hex[] =
    "445841320105020500050000000000000200020002000200000002000200010001000300"
    "000000000000000000000000000000000000000004000000000008000000000010000000"
    "0000240000000000000000000000d4c3b2a1556677883000000000000000010001000100"
    "0100010000000100000000000000000000000000";
constexpr char frame_hex[] =
    "1f8b08000000000000ff014000bfff2972bb044d96df2871ba034c95de2770b9024b94dd"
    "266fb8014a93dc256eb7004992db246db6ff4891da236cb5fe4790d9226bb4fd468fd821"
    "6ab3fc458ed720deca105840000000";
constexpr char plain_hex[] =
    "2972bb044d96df2871ba034c95de2770b9024b94dd266fb8014a93dc256eb7004992db24"
    "6db6ff4891da236cb5fe4790d9226bb4fd468fd8216ab3fc458ed720";
constexpr char b9data_hex[] =
    "7dc68f5822ebb47dc7905922ecb57ec7915a23ecb67fc8915b24edb600c9925b25eeb700"
    "ca935c25efb801ca945d26efb91f8b08000000000000ff014000bfff";
constexpr char b9code_hex[] =
    "6ce7f81196c83aedbebd0c324b087bad5fe306296b84bbed1f72c855c5a45d2d40b2642d"
    "ae62fd9680f22457127f0e37c03265974977477b639102000000008180e0bf0010c0ef7f";
constexpr char b10data_hex[] =
    "2972bb044d96df2871ba034c95de2770b9024b94dd266fb8014a93dc256eb7004992db24"
    "6db6ff4891da236cb5fe4790d9226bb4fd468fd8216ab3fc458ed720";
constexpr char b10code_hex[] =
    "cf226e174193e537940627778053a5f789384cab600965b7c91b5c06a069927789db2d00"
    "c4a4721b499bed3f2486297b045badff11c8c42d648d6dbfd123ec0e226d967f91e3b590";
constexpr char b11data_hex[] =
    "deca1058400000006136ff440ad3986137fc450ad0996e37fd420bd0a66f34fd4308d1a6"
    "6c35fa4309dea76c32fb4009dfa46d32f84116dfa56a33f84e17dca5";
constexpr char b11code_hex[] =
    "7b2d190216100000008466e69f91c23466303d43bf480274a65b9be6af6881b4e91b4dfe"
    "9404215a295b8d7e21cde0fb149bcc3ed084fccdb4cd0c7e9045ef262a6d86bed305f7d2";

constexpr char sentinel_hex[] =
    "9aa5b0bbc6d1dce7f2fd08131e29343f4a55606b76818c97a2adb8c3ced9e4effa05101b"
    "26313c47525d68737e89949faab5c0cbd6e1ecf7020d18232e39444f";
constexpr char sentinelCode_hex[] =
    "53591476ae7134f7f3105f1f6184470acd9fd0d40a6c9a5d2063cb915a15f7b073367977"
    "595f00e286490ccfa319550b6d9c5f22e5cf525a1678b275387b7b10d00163884b0e51a7";




enum JobId {BadSpan, Good, Alias, JobCount};
struct Job {
    const char* label;
    unsigned tag,status;
    Word desc,lo,hi;
    bool stores() const {return status!=bad_context;}
    bool imports() const {return status==ok;}
};
constexpr std::array<Job,JobCount> jobs{{
    {"actual P32 full-tensor span escape",0x39,fetch_fail,bad_desc,metadata_lo,metadata_end},
    {"good rank5 im2col SW32",0x71,ok,good_desc,metadata_lo,metadata_end},
    {"alias grant despite disjoint record bytes",0xe2,bad_context,good_desc,dst,0x680},
}};
constexpr std::array<unsigned,4> seeded_rows{{10,11,12,13}};
struct Flight {
    bool narrow=false,guard=false,native=false,phy=false,phy_return=false;
    bool native_return=false,guard_return=false,narrow_return=false;
    unsigned client=5,tag=0,seq=0,native_tag=0,token=0,due=forever,beat=0;
    Code encoded{};
};
unsigned hex(char c) {
    if ('0' <= c && c <= '9') return unsigned(c - '0');
    if ('a' <= c && c <= 'f') return unsigned(c - 'a' + 10);
    throw std::runtime_error("bad literal backing");
}
template <std::size_t N, std::size_t M>
std::array<Byte, N> bytes(const char (&s)[M]) {
    static_assert(N * 2 + 1 == M);
    std::array<Byte, N> a{};
    for (unsigned i = 0; i < N; ++i) a[i] = Byte(16 * hex(s[2*i]) + hex(s[2*i+1]));
    return a;
}
template <std::size_t N, typename Wide>
std::array<Byte, N> unpack(const Wide& words) {
    std::array<Byte, N> a{};
    for (unsigned i = 0; i < N; ++i) a[i] = Byte(words[i/4] >> (8*(i%4)));
    return a;
}
template <std::size_t N, typename Wide>
void pack(Wide& words, const std::array<Byte, N>& a) {
    static_assert(N % 4 == 0);
    for (unsigned i = 0; i < N; i += 4) {
        words[i/4] = Word(a[i]) | Word(a[i+1]) << 8 | Word(a[i+2]) << 16 | Word(a[i+3]) << 24;
    }
}
bool bit(unsigned x, unsigned b) { return (x >> b) & 1u; }

Code independent_secded(const Beat& data) {
    Code result{};
    for (unsigned w = 0; w < 8; ++w) {
        std::array<unsigned, 73> c{};
        unsigned j = 0;
        for (unsigned pos = 1; pos <= 71; ++pos)
            if (pos & (pos - 1)) {
                c[pos] = (data[8*w + j/8] >> (j%8)) & 1;
                ++j;
            }
        for (unsigned mask = 1; mask <= 64; mask <<= 1)
            for (unsigned pos = 1; pos <= 71; ++pos)
                if ((pos & mask) && pos != mask) c[mask] ^= c[pos];
        for (unsigned pos = 1; pos <= 71; ++pos) c[72] ^= c[pos];
        for (unsigned i = 0; i < 72; ++i) result[9*w+i/8] |= Byte(c[i+1] << (i%8));
    }
    return result;
}
uint32_t host_crc(const Beat& data) {
    // Non-reflected polynomial through bit-reversed IO, independent of the
    // RTL's reflected right-shift implementation and of the encoded literals.
    const auto reverse = [](uint32_t x, unsigned len) {
        uint32_t y = 0;
        for (unsigned i = 0; i < len; ++i) { y = (y << 1) | (x & 1); x >>= 1; }
        return y;
    };
    uint32_t remainder = 0xffffffffu;
    for (Byte b : data) {
        remainder ^= reverse(b, 8) << 24;
        for (unsigned i = 0; i < 8; ++i)
            remainder = (remainder << 1) ^ ((remainder >> 31) ? 0x04c11db7u : 0u);
    }
    return ~reverse(remainder, 32);
}




class Sim {
    Vtb_dxa_v2_gzip_readahead_tensor_import_top d;
    const Frame frame=bytes<87>(frame_hex);
    const Beat plain=bytes<64>(plain_hex), sentinel=bytes<64>(sentinel_hex);
    const Code seeded_code=bytes<72>(sentinelCode_hex);
    const std::array<Beat,3> src_data{{bytes<64>(b9data_hex),bytes<64>(b10data_hex),bytes<64>(b11data_hex)}};
    const std::array<Code,3> src_code{{bytes<72>(b9code_hex),bytes<72>(b10code_hex),bytes<72>(b11code_hex)}};
    const std::array<Descriptor,2> records{{bytes<128>(bad_meta_hex),bytes<128>(good_meta_hex)}};
    std::array<std::array<Beat,2>,2> meta_data{};
    std::array<std::array<Code,2>,2> meta_code{};
    Code backing=seeded_code;
    std::array<Flight,flight_count> f{};
    std::array<int,2> source_slots{{-1,-1}},physical{{-1,-1}};
    std::array<unsigned,5> guard_calls{},guard_returns{};
    std::array<unsigned,2> lane_reads{},lane_writes{},lane_returns{};
    std::array<std::array<Row,128>,3> lmem_image{};
    unsigned checks=0,cycles=0,admitted=0,retired=0,sequence=0,lsu_tag_next=0x21;
    int active=-1;
    unsigned issued=0,returned=0,meta_issued=0,meta_returned=0,payload_issued=0,payload_returned=0;
    unsigned bank_writes=0,commits=0,cta_seen=0;
    bool store_started=false,store_paid=false,fetch_started=false,fetch_paid=false;
    bool cta_started=false,agg_paid=false,terminal_held=false;
    unsigned store_starts=0,store_results=0,fetch_starts=0,fetch_results=0,cta_starts=0,agg_results=0;
    unsigned scope_rejects=0,span_rejects=0,success=0;
    unsigned source_reads=0,source_returns=0,payload_reads=0,payload_returns=0;
    unsigned native_reads=0,native_writes=0,native_returns=0,acknowledged_models=0;
    unsigned real_bank_writes=0,real_commits=0,oob_bank_writes=0,cta_events=0;
    unsigned held_store=0,held_meta=0,held_payload=0,held_fetch_after_agg=0,held_agg=0,held_cta=0;
    unsigned held_outer=0,held_next=0,stock_seeds=0,stock_reads=0,causal_stock_reads=0;

    void need(bool safe,const char* why) {
        ++checks;
        if (!safe) throw std::runtime_error(std::string(why)+" at cycle "+std::to_string(cycles)
            +" (job="+std::to_string(active)+", store="+std::to_string(store_paid)
            +", metadata="+std::to_string(meta_issued)+"/"+std::to_string(meta_returned)
            +", CTA payload="+std::to_string(payload_issued)+"/"+std::to_string(payload_returned)
            +", bank="+std::to_string(bank_writes)+"/"+std::to_string(commits)+")");
    }
    template<typename P> unsigned pick(P&& p,const char* why) {
        unsigned i=flight_count;
        for (unsigned j=0;j<flight_count;++j) {
            if (!p(j)) continue;
            need(i==flight_count,"ambiguous independent actual media identity"); i=j;
        }
        need(i<flight_count,why); return i;
    }
    template<typename P> void until(P&& p,const char* why) {
        for (unsigned t=0;t<wait_cap&&!p();++t) tick();
        need(p(),why);
    }
    const Job& job() const {return jobs[unsigned(active)];}
    bool owed(unsigned i) const {return f[i].phy&&!f[i].phy_return;}
    bool write(unsigned i) const {return i==writer;}
    unsigned metadata_record() const {return active==Good ? 1 : 0;}
    const Beat& decoded_beat(unsigned i) const {
        if (i>=payload_first) return plain;
        if (i>=meta_first) return meta_data[metadata_record()][i-meta_first];
        return src_data.at(slices[i].beat()-9);
    }
    Quad narrow_value(unsigned i) const {
        const auto& q=slices[i]; Quad out=0;
        for (unsigned j=0;j<q.bytes;++j) out|=Quad(decoded_beat(i)[(q.addr+j)%64])<<(8*j);
        return out;
    }
    void oracle() {
        need(plain!=sentinel&&independent_secded(sentinel)==seeded_code
            &&host_crc(plain)==0x5810cadeu&&independent_secded(plain)==src_code[1],
            "independent stored record/footer/transmitted code oracle");
        for (unsigned b=0;b<3;++b)
            need(independent_secded(src_data[b])==src_code[b],"independent coded compressed source mismatch");
        for (unsigned k=0;k<frame.size();++k)
            need(frame[k]==src_data[(source+k)/64-9][(source+k)%64],"exact F87 source overlay disagreement");
        for (unsigned i=0;i<12;++i) {
            Word w=0xa1b2c3d4u;
            if (i>=4) {
                w=0;
                for (unsigned b=0;b<4;++b) w|=Word(plain[32+4*(i-4)+b])<<(8*b);
            }
            const unsigned lin=4*i;
            need(w==tensor_words[i]&&offsets[i]==(lin^((lin/32)*16)),
                "independent im2col output word/SW32 target position mismatch");
        }
        for (unsigned n=0;n<2;++n) {
            auto le=[&](unsigned off,unsigned width) {
                Quad v=0; for(unsigned b=0;b<width;++b) v|=Quad(records[n][off+b])<<(8*b); return v;
            };
            need(le(0,4)==0x32415844u&&le(4,4)==0x05020501u&&le(8,8)==dst&&le(86,8)==0x88776655a1b2c3d4ULL
                &&le(94,4)==48&&le(102,2)==1&&le(104,4)==0x00010001u
                &&le(108,4)==0x00010001u&&le(112,4)==0x00010000u&&le(116,8)==0&&le(124,4)==0,
                "canonical descriptor header/control/zero-tail serialization mismatch");
            need(le(16,8)==0x0002000200020002ULL&&le(24,2)==0&&le(26,8)==0x0001000100020002ULL
                &&le(34,2)==3&&le(56,6)==4&&le(62,6)==8&&le(68,6)==16&&le(74,6)==(n==0 ? 36 : 32)
                &&le(80,6)==0&&le(8,8)+le(56,6)+le(62,6)+le(68,6)+le(74,6)+4==(n==0 ? 0x544u : dst_end),
                "literal descriptor axes/clipped-span independent oracle mismatch");
            for (unsigned k=0;k<128;++k)
                if (k!=74) need(records[n][k]==records[0][k],"descriptor variants differ outside axis-3 stride low byte");
            for (unsigned l=0;l<2;++l) {
                for (unsigned b=0;b<64;++b) meta_data[n][l][b]=records[n][64*l+b];
                meta_code[n][l]=independent_secded(meta_data[n][l]);
            }
        }
    }
    void respond_phy() {
        d.phy_cpl_valid=0; d.phy_cpl_error=0;
        for (unsigned lane=0;lane<2;++lane) {
            d.phy_cpl_token[lane]=0; Code code{};
            if (physical[lane]>=0) {
                const unsigned i=unsigned(physical[lane]);
                if (cycles>=f[i].due) {
                    d.phy_cpl_valid|=1u<<lane; d.phy_cpl_token[lane]=f[i].token;
                    if (i<writer) code=src_code.at(slices[i].beat()-9);
                    if (i>=meta_first&&i<payload_first) code=meta_code[metadata_record()][i-meta_first];
                    if (i>=payload_first) code=backing;
                }
            }
            pack(d.phy_cpl_rcode[lane],code);
        }
    }
    void check_guard() {
        for (unsigned c=0;c<5;++c) {
            if (bit(d.guard_req_valid,c)) {
                unsigned i=flight_count,beat=0,tag=0;
                if (c<2) {
                    need(active>=0&&job().stores()&&store_started&&source_slots[c]>=0,"unowned compressed media READ offer");
                    i=unsigned(source_slots[c]); beat=slices[i].beat(); tag=source_tag;
                } else if (c==2) {
                    need(active>=0&&job().stores()&&store_started&&!store_paid,"unowned actual import WRITE offer");
                    i=writer; beat=dst/64; tag=guard_calls[2];
                } else if (c==3) {
                    need(active>=0&&job().stores()&&store_paid&&fetch_started&&meta_issued==meta_returned
                        &&meta_issued<2,"real metadata READ offer before true store/fetch or beyond two");
                    i=meta_first+meta_issued; beat=job().desc/64+meta_issued; tag=guard_calls[3];
                } else {
                    need(active==Good&&store_paid&&cta_started&&meta_returned==2
                        &&payload_returned<payload_issued&&payload_returned<8,
                        "actual payload READ offer before P32 admission/clipped authority or on rejected descriptor");
                    i=payload_first+payload_returned; beat=dst/64; tag=payload_tag;
                }
                const bool w=write(i);
                need(!f[i].guard&&d.guard_req_beat[c]==beat&&d.guard_req_tag[c]==tag&&d.guard_req_op[c]==unsigned(w)
                    &&d.guard_req_strobe[c]==(w ? std::numeric_limits<Quad>::max() : 0)
                    &&unpack<64>(d.guard_req_data[c])==(w ? plain : Beat{}),"actual guard request did not match exact typed source/destination/metadata authority");
                if (bit(d.guard_req_ready,c)) {
                    f[i].guard=true; f[i].client=c; f[i].tag=tag; f[i].beat=beat; f[i].seq=++sequence;
                    ++guard_calls[c]; meta_issued+=unsigned(c==3);
                }
            }
            if (bit(d.guard_rsp_valid,c)) {
                const unsigned i=pick([&](unsigned k) {
                    return f[k].guard&&!f[k].guard_return&&f[k].client==c;
                },"actual guard response unmatched to its requested lane/beat owner");
                const bool w=write(i);
                need(f[i].native_return&&f[i].phy_return&&d.guard_rsp_tag[c]==f[i].tag&&d.guard_rsp_op[c]==unsigned(w)
                    &&!bit(d.guard_rsp_corrected,c)&&!bit(d.guard_rsp_error,c)
                    &&unpack<64>(d.guard_rsp_data[c])==(w ? Beat{} : decoded_beat(i)),
                    "actual guard payload/echo/typed media ownership mismatch");
                if (bit(d.guard_rsp_ready,c)) {
                    f[i].guard_return=true; ++guard_returns[c]; meta_returned+=unsigned(c==3);
                }
            }
        }
    }
    void check_native() {
        if (d.native_req_valid) {
            unsigned i=flight_count,age=forever;
            for (unsigned k=0;k<flight_count;++k)
                if (f[k].guard&&!f[k].native&&f[k].beat==d.native_req_beat&&f[k].seq<age) { i=k; age=f[k].seq; }
            need(i<flight_count,"actual native offer has no owning authorized guard request");
            for (const auto& x:f)
                if (x.native&&x.beat==d.native_req_beat) need(x.native_return,"later same-beat native request passed earlier true terminal");
            const bool w=write(i);
            need(bool(d.native_req_write)==w&&unpack<64>(d.native_req_data)==(w ? plain : Beat{}),
                "actual native full write data/READ direction mismatch");
            if (d.native_req_ready) {
                for (const auto& x:f)
                    need(!x.native||x.native_return||x.native_tag!=d.native_req_tag,"live native tags alias");
                f[i].native=true; f[i].native_tag=d.native_req_tag;
                native_reads+=unsigned(!w); native_writes+=unsigned(w);
            }
        }
        if (d.native_rsp_valid) {
            const auto i=pick([&](unsigned k) {
                return f[k].native&&!f[k].native_return&&f[k].native_tag==d.native_rsp_tag;
            },"actual native result not matched to original accepted typed transaction");
            const bool w=write(i);
            need(f[i].phy_return&&bool(d.native_rsp_write)==w&&!d.native_rsp_error&&!d.native_rsp_corrected
                &&unpack<64>(d.native_rsp_data)==(w ? Beat{} : decoded_beat(i)),
                "actual native typed read/ack data before owned PHY response or wrong payload");
            if (d.native_rsp_ready) {f[i].native_return=true; ++native_returns;}
        }
    }
    void check_phy() {
        for (unsigned lane=0;lane<2;++lane) {
            const unsigned op=d.phy_cmd_op[lane];
            if (bit(d.phy_cmd_valid,lane)&&(op==phy_read||op==phy_write)) {
                const unsigned beat=(((unsigned(d.phy_cmd_row[lane])*8+d.phy_cmd_bank[lane])*64+d.phy_cmd_col[lane])*2)+lane;
                const unsigned i=pick([&](unsigned k) {
                    return f[k].native&&!f[k].phy&&f[k].beat==beat;
                },"physical CAS offer not accounted for by actual shared guard/native ownership");
                const bool w=write(i);
                const Code code=unpack<72>(d.phy_cmd_wcode[lane]);
                need(op==(w ? phy_write : phy_read)&&d.phy_cmd_row[lane]==0&&d.phy_cmd_bank[lane]==0
                    &&d.phy_cmd_col[lane]==beat/2&&code==(w ? src_code[1] : Code{}),"actual PHY direction, location or transmitted encoded data mismatch");
                if (bit(d.phy_cmd_ready,lane)) {
                    need(physical[lane]<0,"unexpected overlapping physical CAS on exact fixture lane");
                    if (i>=payload_first) need(active==Good&&acknowledged_models==2&&backing==src_code[1],
                        "CTA physical data must come from current good ACK-persisted transmitted code, not preseed");
                    f[i].phy=true; f[i].token=d.phy_cmd_token[lane]; f[i].encoded=code;
                    f[i].due=w||(active==Good&&(i==meta_first+1||i==payload_first)) ? forever : cycles+4;
                    physical[lane]=int(i);
                    lane_reads[lane]+=unsigned(!w); lane_writes[lane]+=unsigned(w);
                }
            }
            if (bit(d.phy_cpl_valid & d.phy_cpl_ready,lane)) {
                need(physical[lane]>=0,"actual physical response without accepted owning CAS");
                const unsigned i=unsigned(physical[lane]);
                need(f[i].phy&&!f[i].phy_return&&f[i].token==d.phy_cpl_token[lane]&&!bit(d.phy_cpl_error,lane),
                    "actual physical echo/tag failure in clean-media descriptor variants");
                if (write(i)) {
                    need((active==BadSpan&&acknowledged_models==0&&backing==seeded_code)
                        ||(active==Good&&acknowledged_models==1),"only genuine matched clean write can update modeled committed code");
                    backing=f[i].encoded; ++acknowledged_models;
                }
                f[i].phy_return=true; physical[lane]=-1; ++lane_returns[lane];
            }
        }
    }
    void check_source() {
        const unsigned busy=unsigned(source_slots[0]>=0)|(unsigned(source_slots[1]>=0)<<1);
        const unsigned iq=d.child_req_valid&d.child_req_ready, oq=d.child_rsp_valid&d.child_rsp_ready;
        const bool push=d.read_req_valid&&d.read_req_ready, pop=d.read_rsp_valid&&d.read_rsp_ready;
        need(d.reader_slot_busy==busy && (iq!=0)==push && iq!=3 && (oq!=0)==pop && oq!=3,
            "source private read handshakes do not match actual frozen child ownership");
        for (unsigned c=0;c<2;++c) if (bit(d.child_rsp_valid,c)) {
            need(source_slots[c]>=0,"actual source child response without independent private request acceptance");
            const unsigned i=unsigned(source_slots[c]);
            need(f[i].guard_return&&d.child_rsp_data[c]==narrow_value(i)&&!bit(d.child_rsp_error,c)
                &&bit(d.child_rsp_corrected,c)==false,"actual inner source ECC/data mismatch");
        }
        if (d.read_rsp_valid) {
            need(active>=0&&store_started&&returned<issued&&returned<slices.size(),"unexpected actual source receipt/ordering");
            const unsigned i=returned, c=f[i].client;
            need(c<2&&source_slots[c]==int(i)&&bit(d.child_rsp_valid,c)&&f[i].guard_return
                &&d.read_rsp_tag==c&&d.read_rsp_data==narrow_value(i)&&!d.read_rsp_error
                &&bool(d.read_rsp_corrected)==false,"ordered source receipt did not match authorized full member slice");
            if (pop) {
                need(oq==(1u<<c),"real source accepted a different child");
                f[i].narrow_return=true; source_slots[c]=-1; ++returned; ++source_returns;
            }
        }
        if (d.read_req_valid) need(active>=0&&job().stores()&&store_started&&issued<slices.size()&&d.read_req_ready,
            "actual source offer escaped target gate or frame window");
        if (push) {
            const unsigned i=issued, c=iq==1 ? 0 : 1;
            const auto& s=slices[i];
            need(!bit(busy,c)&&!f[i].narrow&&d.read_req_addr==s.addr&&(1u<<d.read_req_size)==s.bytes
                &&d.read_req_tag==c&&d.child_req_addr[c]==s.addr&&(1u<<d.child_req_size[c])==s.bytes,
                "actual inner source did not use exactly authorized greedy F87 fragments");
            f[i].narrow=true; source_slots[c]=int(i); ++issued; ++source_reads;
        }
    }
    void check_payload() {
        if (d.payload_req_valid) {
            need(active==Good&&cta_started&&store_paid&&meta_returned==2&&payload_issued==payload_returned
                &&payload_issued<8&&commits==2*(4+payload_issued),
                "actual payload request came before validated descriptor or four true OOB fills");
            const unsigned i=payload_first+payload_issued;
            need(!f[i].narrow&&d.payload_req_addr==0x520+4*payload_issued&&d.payload_req_size==2,
                "actual im2col READ address/width differs from exact in-range tensor sequence");
            if (d.payload_req_ready) {f[i].narrow=true; ++payload_issued; ++payload_reads;}
        }
        if (d.payload_rsp_valid) {
            need(active==Good&&cta_started&&payload_returned<payload_issued,"unowned actual tensor response");
            const unsigned i=payload_first+payload_returned;
            need(f[i].guard_return&&!f[i].narrow_return&&!d.payload_rsp_error
                &&d.payload_rsp_data==tensor_words[4+payload_returned],
                "real CTA narrow payload does not derive from the good stored encoded beat");
            if (d.payload_rsp_ready) {f[i].narrow_return=true; ++payload_returned; ++payload_returns;}
        }
    }
    void check_bank() {
        if (d.commit_valid) {
            need(active==Good&&cta_started&&commits<bank_writes&&!d.commit_error
                &&d.commit_id==((commits&1u) ? 2 : 0),"actual typed bridge commit did not follow true selected bank write");
            if (d.commit_ready) {++commits; ++real_commits;}
        }
        const unsigned fired=d.bank_fire;
        need(fired==(d.bank_valid&d.bank_ready)&&(fired==0||fired==1||fired==4),"actual stock DMA handshakes not sparse/onehot");
        for (unsigned c=0;c<3;++c) if (bit(d.bank_valid,c)) {
            need(active==Good&&cta_started&&store_paid&&meta_returned==2&&bank_writes<24,
                "actual stock DMA on alias, denied span, or before accepted genuine child command");
            const unsigned elem=bank_writes/2, addr=lm_base+offsets[elem], off=addr%32, row=addr/32;
            need(c==((bank_writes&1u) ? 2u : 0u)&&d.bank_row[c]==row&&d.bank_strb[c]==(Word(15)<<off),
                "actual SW32 stock bank row/strobe differs; reserved 0x20..0x2f interval must stay untouched");
            if (elem<4) need(payload_issued==0&&payload_returned==0,"OOB fill generated a payload READ");
            else need(f[payload_first+elem-4].narrow_return,"in-range bank write predates actual corresponding payload receipt");
            const auto got=unpack<32>(d.bank_data[c]);
            for (unsigned b=0;b<4;++b)
                need(got[off+b]==Byte(tensor_words[elem]>>(8*b)),"actual physical bank data isn't expected im2col fill/source word");
            if (bit(fired,c)) {
                need(d.bank_write_mask[c]==(1u<<(off/8)),"actual RTL bank write-enable differs from approved byte position");
                for (unsigned b=0;b<4;++b) lmem_image[c][row][off+b]=Byte(tensor_words[elem]>>(8*b));
                ++bank_writes; ++real_bank_writes; oob_bank_writes+=unsigned(elem<4);
            }
        }
        for (unsigned c=0;c<3;++c) if (!bit(fired,c))
            need(d.bank_write_mask[c]==0,"unaccepted stock CTA/neighbor bank received a DMA strobe");
    }
    void check_mailboxes() {
        for (unsigned c=0;c<3;++c) if (bit(d.cta_valid,c)) {
            need(active==Good&&cta_started&&bit(selected,c)&&!bit(cta_seen,c)&&commits==24
                &&d.cta_tag[c]==job().tag&&d.cta_outcome[c]==0&&d.cta_bytes[c]==48,
                "actual CTA terminal absent owner, duplicate, or not exact committed 48");
            if (bit(d.cta_ready,c)) {cta_seen|=1u<<c; ++cta_events;}
        }
        if (active==Good&&cta_seen==4&&bit(d.cta_valid,0)&&!bit(d.cta_ready,0)) {
            need(!d.agg_valid&&!d.rsp_valid,"aggregate ignored actual pending independent CTA0"); ++held_cta;
        }
        if (d.agg_valid) {
            need(active==Good&&cta_started&&!agg_paid&&cta_seen==selected
                &&d.agg_tag==job().tag&&d.agg_cta_mask==selected&&d.agg_notified_mask==selected
                &&d.agg_outcome==0&&d.agg_status==0&&d.agg_codec_status==0
                &&d.agg_bytes[0]==48&&d.agg_bytes[1]==0&&d.agg_bytes[2]==48,
                "actual P9 raw aggregate lacks exact selected sparse receipts/counts");
            need(bool(d.agg_ready)==bool(d.aggregate_terminal_allow),"actual P9 ACK does not honor real permit");
            if (d.agg_ready) {agg_paid=true; ++agg_results;}
            else {need(!d.rsp_valid,"outer terminal escaped real held aggregate"); ++held_agg;}
        }
    }
    void check_control() {
        if (active>=0)
            need(d.lease_valid&&d.lease_tag==job().tag&&d.lease_intermediate_addr==dst&&d.lease_desc_addr==job().desc
                &&d.lease_cta_mask==selected&&bool(d.lease_child_admitted)==cta_started
                &&!d.cmd_ready,"live import lease or genuine CTA admitted relation changed before outer retirement");
        if (d.cta_cmd_valid) {
            need(active==Good&&store_paid&&fetch_started&&meta_returned==2&&!cta_started,
                "actual P9 command offered before authentic accepted bounded two-beat descriptor (or from rejected one)");
            need(d.cta_cmd_tag==job().tag&&d.cta_cmd_source==dst&&d.cta_cmd_lmem==lm_base
                &&d.cta_cmd_mask==selected&&d.cta_cmd_rank==5&&d.cta_cmd_elem_log2==2
                &&d.cta_cmd_shape0==2&&d.cta_cmd_extent0==2&&d.cta_cmd_stride0==4
                &&d.cta_cmd_expected==48&&d.cta_cmd_tensor,"actual P9 descriptor shape, im2col, or SW32 binding changed");
            if (d.cta_cmd_ready) {cta_started=true; ++cta_starts;}
        }
        if (d.fetch_cmd_valid) {
            need(active>=0&&job().stores()&&store_paid&&!fetch_started&&f[writer].guard_return,
                "actual P32 metadata command offered before real accepted P49 WRITE ACK");
            need(d.fetch_cmd_tag==job().tag&&d.fetch_cmd_addr==job().desc&&d.fetch_cmd_window_base==job().lo
                &&d.fetch_cmd_window_end==job().hi&&d.fetch_payload_base==dst&&d.fetch_payload_end==dst_end,
                "actual P32 payload authority not clipped to exact whole committed 64-byte beat");
            if (d.fetch_cmd_ready) {fetch_started=true; ++fetch_starts;}
        }
        if (d.fetch_rsp_valid) {
            need(active>=0&&job().stores()&&fetch_started&&!fetch_paid&&meta_issued==2&&meta_returned==2
                &&d.fetch_rsp_tag==job().tag&&d.fetch_rsp_status==(active==BadSpan ? fetch_bad_span : 0)
                &&d.fetch_rsp_meta_beats==2&&!d.fetch_rsp_corrected&&cta_started==job().imports(),
                "actual P32 response not authentic span reject or actual accepted CTA descriptor");
            need(bool(d.fetch_rsp_ready)==bool(d.fetch_terminal_allow),"actual P32 receipt did not honor trusted permit");
            if (active==Good&&agg_paid&&!d.agg_valid&&!d.fetch_rsp_ready) {
                need(!d.rsp_valid,"public import result escaped actual held P32 receipt after true independent aggregate");
                ++held_fetch_after_agg;
            }
            if (d.fetch_rsp_ready) {fetch_paid=true; ++fetch_results;}
        }
        if (d.store_cmd_valid) {
            need(active>=0&&job().stores()&&!store_started&&d.store_cmd_tag==job().tag
                &&d.store_cmd_source==source&&d.store_cmd_dst==dst,"local metadata alias granted actual P49 store/verifier work");
            if (d.store_cmd_ready) {store_started=true; ++store_starts;}
        }
        if (d.store_rsp_valid) {
            need(active>=0&&job().stores()&&store_started&&!store_paid&&issued==13&&returned==13
                &&d.store_rsp_tag==job().tag&&d.store_rsp_status==0&&d.store_rsp_committed_bytes==64
                &&f[writer].guard_return,"actual P49 result lacks matching final physical WRITE credit");
            if (d.store_rsp_ready) {store_paid=true; ++store_results;}
        }
        if (owed(writer)) {
            need(!d.fetch_cmd_valid&&!d.cta_cmd_valid&&!bit(d.guard_req_valid,3)&&!bit(d.guard_req_valid,4)
                &&!d.rsp_valid&&!d.bank_valid,"real WRITE still owed before actual metadata/P9 issue");
            ++held_store;
        }
        if (active==Good&&owed(meta_first+1)) {
            need(store_paid&&fetch_started&&meta_returned==1&&!d.cta_cmd_valid&&!d.bank_valid&&!d.rsp_valid
                &&!bit(d.guard_req_valid,4),"real upper descriptor still owed before actual P9 operation");
            ++held_meta;
        }
        if (active==Good&&owed(payload_first)) {
            need(cta_started&&bank_writes==8&&commits==8&&payload_returned==0
                &&!d.cta_valid&&!d.agg_valid&&!d.rsp_valid,"real held first payload failed to prove four genuine independent OOB fills");
            ++held_payload;
        }
        if (terminal_held) need(d.rsp_valid,"genuine held public tensor receipt withdrew");
        if (d.rsp_valid) {
            need(active>=0&&d.rsp_tag==job().tag,"outer tensor receipt lost actual original identity");
            need(store_paid==job().stores()&&fetch_paid==job().stores()&&cta_started==job().imports()
                &&agg_paid==job().imports(),"outer result appeared before actual store and all genuine fetch/aggregate debts");
            need(d.rsp_status==job().status&&bool(d.rsp_store_valid)==job().stores()
                &&d.rsp_store_status==0&&d.rsp_committed_bytes==(job().stores() ? 64 : 0)
                &&bool(d.rsp_verify_valid)==job().stores()&&d.rsp_verify_status==0
                &&bool(d.rsp_source_valid)==job().stores()&&d.rsp_source_status==0
                &&d.rsp_source_bytes==(job().stores() ? 87u : 0u)&&!d.rsp_source_prefix_corrected
                &&bool(d.rsp_gzip_valid)==job().stores()&&d.rsp_gzip_status==0&&d.rsp_raw_error==0
                &&d.rsp_staged_bytes==(job().stores() ? 64 : 0),"held real store/source/gzip diagnostics or acknowledged 64-byte credit mismatch");
            need(bool(d.rsp_fetch_valid)==job().stores()&&d.rsp_fetch_status==(active==BadSpan ? fetch_bad_span : 0)
                &&d.rsp_fetch_meta_beats==(job().stores() ? 2 : 0)&&!d.rsp_fetch_corrected,
                "outer result did not preserve actual complete two-beat descriptor/span outcome");
            need(bool(d.rsp_agg_valid)==job().imports()&&d.rsp_agg_cta_mask==(job().imports() ? selected : 0)
                &&d.rsp_agg_notified_mask==(job().imports() ? selected : 0)&&d.rsp_agg_outcome==0
                &&d.rsp_agg_status==0&&d.rsp_agg_codec_status==0
                &&d.rsp_agg_bytes[0]==(job().imports() ? 48 : 0)&&d.rsp_agg_bytes[1]==0
                &&d.rsp_agg_bytes[2]==(job().imports() ? 48 : 0),"outer receipt was not actual 48/0/48 selected aggregate");
            if (d.rsp_ready) {
                scope_rejects+=unsigned(active==Alias); span_rejects+=unsigned(active==BadSpan); success+=unsigned(active==Good);
                active=-1; ++retired;
            } else {++held_outer; held_next+=unsigned(d.cmd_valid);}
        }
        terminal_held=d.rsp_valid&&!d.rsp_ready;
        if (d.cmd_valid&&d.cmd_ready) {
            need(active<0&&admitted==retired&&admitted<unsigned(JobCount)
                &&source_slots[0]<0&&source_slots[1]<0&&physical[0]<0&&physical[1]<0,
                "new request accepted before previous true owned terminal");
            const auto& j=jobs[admitted];
            need(d.cmd_tag==j.tag&&d.cmd_base==source&&d.cmd_bytes==87&&d.cmd_window_base==source_lo
                &&d.cmd_window_end==source_hi&&d.cmd_dst_addr==dst&&d.cmd_dst_window_base==dst
                &&d.cmd_dst_window_end==writable_end&&d.cmd_lmem_base==lm_base
                &&d.cmd_lmem_window_base==lm_base&&d.cmd_lmem_window_end==lm_end&&d.cmd_cta_mask==selected
                &&d.cmd_desc_addr==j.desc&&d.cmd_desc_window_base==j.lo&&d.cmd_desc_window_end==j.hi,
                "accepted host trusts/allocations differ from exact original requested descriptor");
            active=int(admitted++); f={};
            issued=returned=meta_issued=meta_returned=payload_issued=payload_returned=bank_writes=commits=cta_seen=0;
            store_started=store_paid=fetch_started=fetch_paid=cta_started=agg_paid=false;
        }
    }
    struct LsuEdge {unsigned requested,returned;};
    LsuEdge tick() {
        need(cycles<cap,"global modeled hardware watchdog");
        d.clk=0; respond_phy(); d.eval();
        if (!d.reset) {
            need(!d.source_guard_protocol_fault&&!d.source_protocol_fault&&!d.verify_protocol_fault
                &&!d.store_protocol_fault&&!d.fetch_protocol_fault&&!d.cta_guard_protocol_fault&&!d.cta_receiver_protocol_fault
                &&!d.cta_dispatch_protocol_fault&&!d.cta_hbm_corrected_pulse&&!d.import_protocol_fault
                &&!d.backend_guard_protocol_fault&&!d.phy_protocol_fault&&!d.refresh_overdue,"unexpected independent actual port diagnostic");
            check_guard(); check_native(); check_phy(); check_source(); check_payload();
            check_bank(); check_mailboxes(); check_control();
        }
        const LsuEdge edge{unsigned(d.lsu_valid & d.lsu_ready),unsigned(d.lsu_rsp_valid & d.lsu_rsp_ready)};
        d.clk=1; d.eval(); ++cycles;
        return edge;
    }
    void drive(JobId id) {
        const auto& j=jobs[id];
        d.cmd_valid=1; d.cmd_tag=j.tag; d.cmd_base=source; d.cmd_bytes=87;
        d.cmd_window_base=source_lo; d.cmd_window_end=source_hi; d.cmd_dst_addr=dst;
        d.cmd_dst_window_base=dst; d.cmd_dst_window_end=writable_end;
        d.cmd_lmem_base=lm_base; d.cmd_lmem_window_base=lm_base; d.cmd_lmem_window_end=lm_end; d.cmd_cta_mask=selected;
        d.cmd_desc_addr=j.desc; d.cmd_desc_window_base=j.lo; d.cmd_desc_window_end=j.hi;
    }
    void begin(JobId id) {
        need(admitted==unsigned(id),"wrong actual host submit order");
        drive(id);
        until([&] {return admitted==unsigned(id)+1;},"real tensor command didn't accept");
        d.cmd_valid=0;
    }
    void collect(JobId id) {
        need(active==int(id)&&!d.rsp_ready,"no expected owned tensor receipt");
        until([&] {return bool(d.rsp_valid);},jobs[id].label);
        for (unsigned i=0;i<hold_ticks;++i) {
            need(d.rsp_valid&&!d.rsp_ready&&retired==unsigned(id),"genuine typed receipt did not hold");
            tick();
        }
        for (unsigned i=0;i<flight_count;++i) {
            const bool expected=i<payload_first ? jobs[id].stores() : jobs[id].imports();
            const auto& x=f[i];
            if (expected) {
                need(x.guard&&x.native&&x.phy&&x.phy_return&&x.native_return&&x.guard_return,
                    "outstanding actual authorized media token remained at outer completion");
                if (i<writer||i>=payload_first)
                    need(x.narrow&&x.narrow_return,"true source/payload narrower debt remained");
            } else need(!x.narrow&&!x.guard&&!x.native&&!x.phy,"true forbidden command reached media");
        }
        d.rsp_ready=1; tick(); d.rsp_ready=0;
        need(retired==unsigned(id)+1&&active<0,"real tensor receipt didn't accept");
    }
    void release(unsigned i) {
        need(owed(i)&&f[i].due==forever,"could not identify actual held modeled media token");
        f[i].due=cycles;
    }
    void hold_write() {
        d.rsp_ready=1;
        until([&] {return owed(writer);},"real deferred full WRITE CAS not reached");
        for (unsigned i=0;i<hold_ticks;++i) tick();
        d.rsp_ready=0; release(writer);
    }
    unsigned send_lsu(unsigned c,unsigned row,bool is_write,const Row& data) {
        const unsigned b=1u<<c, tag=lsu_tag_next++&0xff;
        d.lsu_valid=b; d.lsu_write=is_write; d.lsu_row=row; d.lsu_tag=tag;
        pack(d.lsu_wdata,data);
        for (unsigned i=0;i<wait_cap;++i) {
            if (tick().requested==b) {
                d.lsu_valid=0;
                return tag;
            }
        }
        need(false,"ordinary stock LSU request did not accept");
        return 0;
    }
    void read_lsu(unsigned c,unsigned row,bool causal=false) {
        const unsigned b=1u<<c, tag=send_lsu(c,row,false,Row{});
        until([&] {return (d.lsu_rsp_valid&b)!=0;},"stock LSU readback did not arrive");
        need(d.lsu_rsp_valid==b&&d.lsu_rsp_tag[c]==tag&&d.lsu_rsp_mask[c]==15
            &&unpack<32>(d.lsu_rsp_data[c])==lmem_image[c][row],
            "actual stock LSU readback disagrees with exact selected bytes, peer or neighbor sentinels");
        d.lsu_rsp_ready=b;
        need(tick().returned==b,"expected one actual stock response transfer");
        d.lsu_rsp_ready=0;
        ++stock_reads; causal_stock_reads+=unsigned(causal);
    }
    void seed() {
        for (unsigned c=0;c<3;++c) for (unsigned r:seeded_rows) {
            auto& row=lmem_image[c][r];
            for (unsigned b=0;b<row.size();++b) row[b]=Byte((57*c+19*r+13*b)^0xa5);
            send_lsu(c,r,true,row);
            ++stock_seeds;
        }
    }
    void read_range(unsigned first) {
        for (unsigned c=0;c<3;++c)
            for (unsigned r=first;r<first+4;++r) read_lsu(c,r);
    }

    void accept_cta_in_order() {
        until([&] {return d.cta_valid==selected;},"two real sparse CTA mailboxes didn't form");
        d.cta_ready=4; tick(); d.cta_ready=0;
        need(cta_seen==4,"actual CTA2 independent first acceptance absent");
        for (unsigned i=0;i<hold_ticks;++i) {
            need(bit(d.cta_valid,0)&&!d.agg_valid&&!d.rsp_valid,"actual CTA0 didn't remain independently owed");
            tick();
        }
        d.cta_ready=1; tick(); d.cta_ready=0;
        need(cta_seen==selected,"actual CTA0 didn't accept after separate hold");
    }

public:
    void run() {
        oracle();
        d.reset=1; d.cmd_valid=0; d.cmd_tag=0; d.cmd_base=0; d.cmd_bytes=0;
        d.cmd_window_base=0; d.cmd_window_end=0; d.cmd_dst_addr=0; d.cmd_dst_window_base=0; d.cmd_dst_window_end=0;
        d.cmd_lmem_base=0; d.cmd_lmem_window_base=0; d.cmd_lmem_window_end=0; d.cmd_cta_mask=0;
        d.cmd_desc_addr=0; d.cmd_desc_window_base=0; d.cmd_desc_window_end=0;
        d.fetch_terminal_allow=1; d.aggregate_terminal_allow=0; d.cta_ready=0; d.rsp_ready=0;
        d.lsu_valid=0; d.lsu_write=0; d.lsu_row=0; d.lsu_tag=0; d.lsu_rsp_ready=0;
        pack(d.lsu_wdata,Row{}); d.phy_cmd_ready=3;
        for (unsigned i=0;i<4;++i) tick();
        d.reset=0; seed();

        begin(BadSpan); hold_write(); collect(BadSpan);
        read_range(10); // True out-of-beat descriptor rejection leaves every row sentinel.

        d.fetch_terminal_allow=0;
        begin(Good); hold_write();
        until([&] {return owed(meta_first+1);},"real upper metadata beat never accepted as physical command");
        for (unsigned i=0;i<hold_ticks;++i) tick();
        release(meta_first+1);
        until([&] {return owed(payload_first);},"first actual in-bounds tensor payload READ did not issue");
        need(!fetch_paid&&commits==8&&bank_writes==8,"actual OOB prefix did not complete while authentic P32 result remained held");
        read_lsu(0,11,true); read_lsu(2,11,true);
        for (unsigned i=0;i<hold_ticks;++i) tick();
        release(payload_first);
        drive(Alias); // Retain this local-only request until the current public receipt transfers.
        accept_cta_in_order();
        until([&] {return bool(d.agg_valid);},"actual held P9 aggregate never offered");
        need(d.fetch_rsp_valid&&!d.fetch_rsp_ready&&!d.agg_ready&&!d.rsp_valid,"both original actual receipt debts not independently holdable");
        read_range(10); // Exact swizzled row data, hole, neighbors, and unselected CTA while both terminals held.
        for (unsigned i=0;i<hold_ticks;++i) tick();
        d.aggregate_terminal_allow=1; tick();
        need(agg_paid&&!fetch_paid,"original true P9 aggregate did not accept before held P32 result");
        d.aggregate_terminal_allow=0;
        until([&] {return held_fetch_after_agg==hold_ticks;},"P32 hold after authentic earlier aggregate not witnessed");
        d.fetch_terminal_allow=1;
        collect(Good);
        need(admitted==unsigned(Alias),"queued grant alias accepted on older receipt edge");
        until([&] {return admitted==unsigned(Alias)+1;},"queued locally rejected alias command did not accept after true release");
        d.cmd_valid=0; collect(Alias);
        for (unsigned i=0;i<5;++i) tick();

        need(admitted==JobCount&&retired==JobCount&&active<0&&!d.rsp_valid&&!d.lease_valid
            &&scope_rejects==1&&span_rejects==1&&success==1,"typed imported tensor outcomes/local rejection totals");
        need(store_starts==2&&store_results==2&&fetch_starts==2&&fetch_results==2
            &&cta_starts==1&&agg_results==1&&cta_events==2&&real_bank_writes==24&&real_commits==24&&oob_bank_writes==8
            &&stock_seeds==12&&stock_reads==26&&causal_stock_reads==2,"actual tensor banks/OOB/stock LSU/selected deliveries totals");
        need(source_reads==26&&source_returns==26&&payload_reads==8&&payload_returns==8
            &&guard_calls==std::array<unsigned,5>{13,13,2,4,8}&&guard_returns==guard_calls
            &&native_reads==38&&native_writes==2&&native_returns==40&&lane_returns==std::array<unsigned,2>{28,12}
            &&lane_reads==std::array<unsigned,2>{26,12}&&lane_writes==std::array<unsigned,2>{2,0}
            &&acknowledged_models==2,"actual five-client guard/PHY media traffic mismatch");
        need(held_store>=2*hold_ticks&&held_meta>=hold_ticks&&held_payload>=hold_ticks
            &&held_fetch_after_agg==hold_ticks&&held_agg>=hold_ticks&&held_cta>=hold_ticks
            &&held_outer>=unsigned(JobCount)*hold_ticks&&held_next>=hold_ticks,"needed true owned latency/hold cases did not occur");
        d.final();
        std::cout<<"PASS dxa_v2_gzip_readahead_tensor_import checks="<<checks<<" cycles="<<cycles
            <<" commands="<<admitted<<" receipts="<<retired<<" span_rejected="<<span_rejects<<" scope_rejected="<<scope_rejects
            <<" success="<<success<<" store_starts="<<store_starts<<" store_results="<<store_results
            <<" fetch_starts="<<fetch_starts<<" fetch_results="<<fetch_results<<" cta_starts="<<cta_starts
            <<" agg_results="<<agg_results<<" cta_events="<<cta_events<<" bank_writes="<<real_bank_writes
            <<" commits="<<real_commits<<" oob_bank_writes="<<oob_bank_writes
            <<" stock_seeds="<<stock_seeds<<" stock_reads="<<stock_reads<<" causal_stock_reads="<<causal_stock_reads
            <<" source_reads="<<source_reads<<" source_returns="<<source_returns
            <<" payload_reads="<<payload_reads<<" payload_returns="<<payload_returns
            <<" p0="<<guard_calls[0]<<" p1="<<guard_calls[1]<<" p2="<<guard_calls[2]<<" p3="<<guard_calls[3]<<" p4="<<guard_calls[4]
            <<" native_reads="<<native_reads<<" native_writes="<<native_writes<<" native_returns="<<native_returns
            <<" phy_reads="<<lane_reads[0]+lane_reads[1]<<" phy_writes="<<lane_writes[0]+lane_writes[1]
            <<" phy_returns="<<lane_returns[0]+lane_returns[1]<<" lane0="<<lane_returns[0]<<" lane1="<<lane_returns[1]
            <<" modeled_commits="<<acknowledged_models<<" held_store="<<held_store<<" held_meta="<<held_meta
            <<" held_payload="<<held_payload<<" held_fetch_after_agg="<<held_fetch_after_agg<<" held_agg="<<held_agg
            <<" held_cta="<<held_cta<<" held_outer="<<held_outer<<" held_next="<<held_next<<'\n';
    }
};
} // namespace

int main(int argc,char** argv) {
    Verilated::commandArgs(argc,argv);
    try { Sim sim; sim.run(); return 0; }
    catch (const std::exception& e) { std::cerr<<"test_dxa_v2_gzip_readahead_tensor_import: "<<e.what()<<'\n'; return 1; }
}
