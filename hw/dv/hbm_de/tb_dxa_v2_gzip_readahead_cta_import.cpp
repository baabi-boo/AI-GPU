// SPDX-License-Identifier: Apache-2.0
//
// Real verified HBM write credit precedes a separate typed CTA operation.
// The PHY model retains only accepted clean encoded WRITE completions.
#include "Vtb_dxa_v2_gzip_readahead_cta_import_top.h"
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
constexpr Word source=0x271, source_lo=0x240, source_hi=0x340;
constexpr Word good_dst=0x500, failed_dst=0x540, partial_dst=0x580, dst_hi=0x5c0;
constexpr unsigned good_lmem=0x13c, partial_lmem=0x23c;
constexpr unsigned selected=5, source_tag=0xd0, payload_tag=0xd1, phy_read=2, phy_write=3;
constexpr unsigned ok=0, bad_target=1, store_fail=2, cta_fail=3;
constexpr unsigned old_record_fail=2, old_write_fail=3, verify_gzip_fail=2, gzip_crc_error=5;
constexpr unsigned transfer_fail=2, gmem_error=3;
constexpr unsigned cap=12000, wait_cap=1900, hold_ticks=9;
constexpr unsigned forever=std::numeric_limits<unsigned>::max();
constexpr unsigned writer=13, payload_first=14, flight_count=30;
static_assert(source+87==0x2c8 && good_dst/64==20 && failed_dst/64==21 && partial_dst/64==22);
static_assert(good_lmem/32==9 && partial_lmem/32==17 && 0xfe0+64>4096);

struct Slice { Word addr; unsigned bytes; unsigned beat() const { return addr/64; } };
constexpr std::array<Slice,13> slices{{
    {0x271,1},{0x272,2},{0x274,4},{0x278,8},{0x280,8},{0x288,8},{0x290,8},
    {0x298,8},{0x2a0,8},{0x2a8,8},{0x2b0,8},{0x2b8,8},{0x2c0,8},
}};
constexpr std::array<Word,16> payload_words{{
    0x04bb7229u, 0x28df964du, 0x4c03ba71u, 0x7027de95u,
    0x944b02b9u, 0xb86f26ddu, 0xdc934a01u, 0x00b76e25u,
    0x24db9249u, 0x48ffb66du, 0x6c23da91u, 0x9047feb5u,
    0xb46b22d9u, 0xd88f46fdu, 0xfcb36a21u, 0x20d78e45u,
}};
// Independent exact payload, sparse whole-media reads and CRC-only SECDED.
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
constexpr char badcrcdata_hex[] =
    "deca10d8400000006136ff440ad3986137fc450ad0996e37fd420bd0a66f34fd4308d1a6"
    "6c35fa4309dea76c32fb4009dfa46d32f84116dfa56a33f84e17dca5";
constexpr char badcrccode_hex[] =
    "712d198236100000008466e69f91c23466303d43bf480274a65b9be6af6881b4e91b4dfe"
    "9404215a295b8d7e21cde0fb149bcc3ed084fccdb4cd0c7e9045ef262a6d86bed305f7d2";

constexpr char sentinel_hex[] =
    "9aa5b0bbc6d1dce7f2fd08131e29343f4a55606b76818c97a2adb8c3ced9e4effa05101b"
    "26313c47525d68737e89949faab5c0cbd6e1ecf7020d18232e39444f";
constexpr char sentinelCode_hex[] =
    "53591476ae7134f7f3105f1f6184470acd9fd0d40a6c9a5d2063cb915a15f7b073367977"
    "595f00e286490ccfa319550b6d9c5f22e5cf525a1678b275387b7b10d00163884b0e51a7";



enum JobId { Crc, BadWrite, Partial, Good, Local, JobCount };
struct Job {
    const char* name;
    unsigned tag,status,store_status,cta_reads,lmem,window_base,window_end;
    Word dst;
    bool starts() const { return status!=bad_target; }
    bool writes() const { return status==ok || status==cta_fail || store_status==old_write_fail; }
    bool imports() const { return status==ok || status==cta_fail; }
    unsigned payload_committed() const { return status==ok ? 64 : status==cta_fail ? 8 : 0; }
};
constexpr std::array<Job,JobCount> jobs{{
    {"readable complete CRC-only error", 0x26,store_fail,old_record_fail, 0,good_lmem,  0x100,0x180,good_dst},
    {"true matching store WRITE error",  0x3b,store_fail,old_write_fail,  0,good_lmem,  0x100,0x180,failed_dst},
    {"stored 64 / CTA actual prefix",    0x58,cta_fail,  0,               3,partial_lmem,0x200,0x280,partial_dst},
    {"clean no-shared-reset import",     0x71,ok,        0,              16,good_lmem,  0x100,0x180,good_dst},
    {"mapped LMEM boundary reject",      0x96,bad_target,0,               0,0xfe0,      0xfc0,0x1000,good_dst},
}};
constexpr std::array<unsigned,10> seeded_rows{{8,9,10,11,12,16,17,18,19,20}};
struct Flight {
    bool narrow=false, guard=false, native=false, phy=false, phy_return=false;
    bool native_return=false, guard_return=false, narrow_return=false;
    unsigned client=4, tag=0, seq=0, native_tag=0, token=0, due=forever, beat=0;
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
    Vtb_dxa_v2_gzip_readahead_cta_import_top d;
    const Frame frame=bytes<87>(frame_hex);
    const Beat plain=bytes<64>(plain_hex), sentinel=bytes<64>(sentinel_hex);
    const Code seeded_code=bytes<72>(sentinelCode_hex);
    const std::array<Beat,3> src_data{{bytes<64>(b9data_hex),bytes<64>(b10data_hex),bytes<64>(b11data_hex)}};
    const std::array<Code,3> src_code{{bytes<72>(b9code_hex),bytes<72>(b10code_hex),bytes<72>(b11code_hex)}};
    const Beat crc_data=bytes<64>(badcrcdata_hex);
    const Code crc_code=bytes<72>(badcrccode_hex);
    std::array<Code,2> actual_backing{{seeded_code,seeded_code}}; // good, partial; never read the failed destination.
    std::array<bool,2> committed_media{};
    std::array<Flight,flight_count> f{};
    std::array<int,2> source_slots{{-1,-1}}, physical{{-1,-1}};
    std::array<unsigned,4> guard_calls{}, guard_returns{};
    std::array<unsigned,2> lane_reads{}, lane_writes{}, lane_returns{};
    std::array<std::array<Row,128>,3> lmem_image{};
    unsigned checks=0, cycles=0, admitted=0, retired=0, sequence=0, lsu_tag_next=0x20;
    int active=-1;
    unsigned issued=0, returned=0, payload_issued=0, payload_returned=0;
    unsigned bank_writes=0, commits=0, cta_seen=0;
    bool store_started=false, store_paid=false, cta_started=false, agg_paid=false, terminal_held=false;
    unsigned store_starts=0, store_results=0, cta_starts=0, agg_results=0;
    unsigned crc_rejects=0, write_rejects=0, target_rejects=0, cta_errors=0, success=0;
    unsigned source_reads=0, source_returns=0, payload_reads=0, payload_returns=0;
    unsigned native_reads=0, native_writes=0, native_returns=0, source_ce=0;
    unsigned phy_write_errors=0, phy_read_errors=0, actual_media_commits=0;
    unsigned real_bank_writes=0, real_commits=0, cta_events=0, held_cta=0, held_agg=0, held_outer=0;
    unsigned held_store_media=0, held_payload_media=0, held_next=0;
    unsigned stock_seeds=0, stock_reads=0, causal_stock_reads=0;

    void need(bool good,const char* why) {
        ++checks;
        if (!good) throw std::runtime_error(std::string(why)+" at cycle "+std::to_string(cycles)
            +" (job="+std::to_string(active)+", store="+std::to_string(store_paid)
            +", CTA payload="+std::to_string(payload_issued)+"/"+std::to_string(payload_returned)
            +", bank="+std::to_string(bank_writes)+"/"+std::to_string(commits)+")");
    }
    template<typename Predicate>
    unsigned pick(Predicate&& pred,const char* why) {
        unsigned i=flight_count;
        for (unsigned k=0;k<flight_count;++k) {
            if (!pred(k)) continue;
            need(i==flight_count,"ambiguous real outstanding media identity");
            i=k;
        }
        need(i<flight_count,why);
        return i;
    }
    template<typename Predicate>
    void until(Predicate&& pred,const char* why) {
        for (unsigned i=0;i<wait_cap&&!pred();++i) tick();
        need(pred(),why);
    }
    const Job& job() const {return jobs[unsigned(active)];}
    bool owed(unsigned i) const {return f[i].phy&&!f[i].phy_return;}
    bool failure(unsigned i) const {return (i==writer&&active==BadWrite)||(i==payload_first+2&&active==Partial);}
    bool corrected(unsigned i) const {return active==Good && i==4;}
    bool write(unsigned i) const {return i==writer;}
    unsigned backing_index() const {return active==Partial ? 1 : 0;}
    unsigned source_beat(unsigned i) const {return slices[i].beat();}
    const Beat& decoded_beat(unsigned i) const {
        if (i>=payload_first) return plain;
        const auto b=source_beat(i);
        return b==11&&active==Crc ? crc_data : src_data.at(b-9);
    }
    Quad narrow_value(unsigned i) const {
        const auto& s=slices[i];
        Quad value=0;
        for (unsigned j=0;j<s.bytes;++j) value|=Quad(decoded_beat(i)[(s.addr+j)%64])<<(8*j);
        return value;
    }
    void oracle() {
        need(plain!=sentinel&&independent_secded(sentinel)==seeded_code&&host_crc(plain)==0x5810cadeu,
            "independent stored data/footer/persistent sentinel fixture");
        for (unsigned i=0;i<3;++i)
            need(independent_secded(src_data[i])==src_code[i],"independent source SECDED golden mismatch");
        auto bad=src_data[2]; bad[3]^=0x80;
        need(independent_secded(bad)==crc_code&&bad==crc_data&&independent_secded(plain)==src_code[1],
            "CRC-only image must still be valid coded media and actual stores correctly encoded");
        for (unsigned i=0;i<frame.size();++i)
            need(frame[i]==src_data[(source+i)/64-9][(source+i)%64],"literal F87 overlay doesn't match independent body media");
        for (unsigned i=0;i<16;++i) {
            Word v=0;
            for (unsigned b=0;b<4;++b) {
                const unsigned j=4*i+b;
                need(frame[15+j]==plain[j]&&plain[j]==Byte(73*j+0x29),"independent decoded payload formula mismatch");
                v|=Word(plain[j])<<(8*b);
            }
            need(v==payload_words[i],"independent exact P9 little-endian operand words mismatch");
        }
    }
    void respond_phy() {
        d.phy_cpl_valid=0; d.phy_cpl_error=0;
        for (unsigned lane=0;lane<2;++lane) {
            d.phy_cpl_token[lane]=0;
            Code code{};
            if (physical[lane]>=0) {
                const unsigned i=unsigned(physical[lane]);
                if (cycles>=f[i].due) {
                    d.phy_cpl_valid|=1u<<lane;
                    d.phy_cpl_token[lane]=f[i].token;
                    d.phy_cpl_error|=unsigned(failure(i))<<lane;
                    if (i<writer) {
                        const auto beat=source_beat(i);
                        code=beat==11&&active==Crc ? crc_code : src_code.at(beat-9);
                        if (corrected(i)) code[0]^=Byte{4};
                    } else if (i>=payload_first) code=actual_backing[backing_index()];
                }
            }
            pack(d.phy_cpl_rcode[lane],code);
        }
    }
    void check_guard() {
        for (unsigned c=0;c<4;++c) {
            if (bit(d.guard_req_valid,c)) {
                unsigned i=flight_count, beat=0, tag=0;
                if (c<2) {
                    need(active>=0&&job().starts()&&store_started&&source_slots[c]>=0,
                        "real compressed source offer escaped local target admission or source ownership");
                    i=unsigned(source_slots[c]); beat=source_beat(i); tag=source_tag;
                } else if (c==2) {
                    need(active>=0&&job().writes()&&store_started&&!store_paid,
                        "failed scope/CRC or settled attempt offered a real full WRITE");
                    i=writer; beat=job().dst/64; tag=guard_calls[2];
                } else {
                    need(active>=0&&job().imports()&&store_paid&&cta_started
                        &&committed_media[backing_index()]&&payload_returned<payload_issued
                        &&payload_returned<job().cta_reads,"real P9 payload READ escaped before genuine clean store/CTA admission or after failed beat");
                    i=payload_first+payload_returned; beat=job().dst/64; tag=payload_tag;
                }
                const bool w=write(i);
                need(!f[i].guard && d.guard_req_beat[c]==beat && d.guard_req_tag[c]==tag
                    &&d.guard_req_op[c]==unsigned(w)&&d.guard_req_strobe[c]==(w ? std::numeric_limits<Quad>::max() : 0)
                    &&unpack<64>(d.guard_req_data[c])==(w ? plain : Beat{}),"actual guard request owner/footprint/data/strobe mismatch");
                if (bit(d.guard_req_ready,c)) {
                    f[i].guard=true; f[i].client=c; f[i].tag=tag; f[i].beat=beat; f[i].seq=++sequence;
                    ++guard_calls[c];
                }
            }
            if (bit(d.guard_rsp_valid,c)) {
                const unsigned i=pick([&](unsigned k) {
                    return f[k].guard&&!f[k].guard_return&&f[k].client==c;
                },"actual guard response didn't have outstanding original physical owner");
                const bool w=write(i);
                need(f[i].native_return&&f[i].phy_return&&d.guard_rsp_op[c]==unsigned(w)&&d.guard_rsp_tag[c]==f[i].tag
                    &&bit(d.guard_rsp_error,c)==failure(i)&&bit(d.guard_rsp_corrected,c)==corrected(i)
                    &&unpack<64>(d.guard_rsp_data[c])==((w||failure(i)) ? Beat{} : decoded_beat(i)),
                    "actual guard response lost exact media qualification, error or pure payload");
                if (bit(d.guard_rsp_ready,c)) {
                    f[i].guard_return=true;
                    ++guard_returns[c];
                    source_ce+=unsigned(corrected(i));
                }
            }
        }
    }
    void check_native() {
        if (d.native_req_valid) {
            unsigned i=flight_count, age=forever;
            for (unsigned k=0;k<flight_count;++k)
                if (f[k].guard&&!f[k].native&&f[k].beat==d.native_req_beat&&f[k].seq<age) {
                    i=k; age=f[k].seq;
                }
            need(i<flight_count,"native offer is not from the actual earlier authorized shared-guard request");
            for (const auto& x:f)
                if (x.native&&x.beat==d.native_req_beat) need(x.native_return,"same-beat native issue overtook true result");
            const bool w=write(i);
            need(bool(d.native_req_write)==w&&unpack<64>(d.native_req_data)==(w ? plain : Beat{}),
                "native direction or full record data changed (including unwanted destination RMW)");
            if (d.native_req_ready) {
                for (const auto& x:f)
                    need(!x.native||x.native_return||x.native_tag!=d.native_req_tag,"aliased native tags");
                f[i].native=true; f[i].native_tag=d.native_req_tag;
                native_writes+=unsigned(w); native_reads+=unsigned(!w);
            }
        }
        if (d.native_rsp_valid) {
            const unsigned i=pick([&](unsigned k) {
                return f[k].native&&!f[k].native_return&&f[k].native_tag==d.native_rsp_tag;
            },"native terminal did not pay an actual owning native tag");
            const bool w=write(i);
            need(f[i].phy_return&&bool(d.native_rsp_write)==w&&bool(d.native_rsp_error)==failure(i)
                &&bool(d.native_rsp_corrected)==corrected(i)
                &&unpack<64>(d.native_rsp_data)==((w||failure(i)) ? Beat{} : decoded_beat(i)),
                "native receipt did not come from actual matching modeled physical data/error");
            if (d.native_rsp_ready) {f[i].native_return=true; ++native_returns;}
        }
    }
    void check_phy() {
        for (unsigned lane=0;lane<2;++lane) {
            const unsigned op=d.phy_cmd_op[lane];
            if (bit(d.phy_cmd_valid,lane)&&(op==phy_read||op==phy_write)) {
                const unsigned beat=(((unsigned(d.phy_cmd_row[lane])*8+d.phy_cmd_bank[lane])*64
                        +d.phy_cmd_col[lane])*2)+lane;
                const unsigned i=pick([&](unsigned k) {
                    return f[k].native&&!f[k].phy&&f[k].beat==beat;
                },"actual CAS not from real accepted native ownership");
                const bool w=write(i);
                const Code enc=unpack<72>(d.phy_cmd_wcode[lane]);
                need(op==(w ? phy_write : phy_read)&&d.phy_cmd_row[lane]==0&&d.phy_cmd_bank[lane]==0
                    &&d.phy_cmd_col[lane]==beat/2&&enc==(w ? src_code[1] : Code{}),"real PHY direction/geometry or full encoded store mismatch");
                if (bit(d.phy_cmd_ready,lane)) {
                    need(physical[lane]<0,"unexpected overlapping PHY CAS in exact fixture lane");
                    if (i>=payload_first)
                        need(store_paid&&cta_started&&committed_media[backing_index()]
                            &&actual_backing[backing_index()]==src_code[1],"P9 model read is not from selected ACK-updated transmitted codeword");
                    f[i].phy=true; f[i].token=d.phy_cmd_token[lane]; f[i].encoded=enc;
                    f[i].due=(w||(active==Partial&&i==payload_first+2)||(active==Good&&i==payload_first))
                        ? forever : cycles+4;
                    physical[lane]=int(i);
                    lane_writes[lane]+=unsigned(w); lane_reads[lane]+=unsigned(!w);
                }
            }
            if (bit(d.phy_cpl_valid & d.phy_cpl_ready,lane)) {
                need(physical[lane]>=0,"completion without accepted physical transaction");
                const unsigned i=unsigned(physical[lane]);
                need(f[i].phy&&!f[i].phy_return&&d.phy_cpl_token[lane]==f[i].token
                    &&bit(d.phy_cpl_error,lane)==failure(i),"physical completion did not echo its actual owning token/error");
                if (write(i)) {
                    if (failure(i)) ++phy_write_errors;
                    else {
                        const unsigned img=backing_index();
                        need((active==Partial||active==Good)&&!committed_media[img]&&actual_backing[img]==seeded_code,
                            "only original clean actual WRITE ACK may change that modeled intermediate backing");
                        actual_backing[img]=f[i].encoded;
                        committed_media[img]=true;
                        ++actual_media_commits;
                    }
                } else phy_read_errors+=unsigned(failure(i));
                f[i].phy_return=true;
                physical[lane]=-1;
                ++lane_returns[lane];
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
                &&bit(d.child_rsp_corrected,c)==corrected(i),"actual inner source ECC/data mismatch");
        }
        if (d.read_rsp_valid) {
            need(active>=0&&store_started&&returned<issued&&returned<slices.size(),"unexpected actual source receipt/ordering");
            const unsigned i=returned, c=f[i].client;
            need(c<2&&source_slots[c]==int(i)&&bit(d.child_rsp_valid,c)&&f[i].guard_return
                &&d.read_rsp_tag==c&&d.read_rsp_data==narrow_value(i)&&!d.read_rsp_error
                &&bool(d.read_rsp_corrected)==corrected(i),"ordered source receipt did not match authorized full member slice");
            if (pop) {
                need(oq==(1u<<c),"real source accepted a different child");
                f[i].narrow_return=true; source_slots[c]=-1; ++returned; ++source_returns;
            }
        }
        if (d.read_req_valid) need(active>=0&&job().starts()&&store_started&&issued<slices.size()&&d.read_req_ready,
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
            need(active>=0&&job().imports()&&cta_started&&store_paid&&payload_issued==payload_returned
                &&payload_issued<job().cta_reads&&commits==2*payload_issued,
                "actual P9 next READ offered before original store/CTA/commits or after a real error");
            const unsigned i=payload_first+payload_issued;
            need(!f[i].narrow&&d.payload_req_addr==job().dst+4*payload_issued&&d.payload_req_size==2,
                "actual P9 direct rank-one READ address/size differs from stored record traversal");
            if (d.payload_req_ready) {f[i].narrow=true; ++payload_issued; ++payload_reads;}
        }
        if (d.payload_rsp_valid) {
            need(active>=0&&cta_started&&payload_returned<payload_issued,"actual unknown P9 response receipt");
            const unsigned i=payload_first+payload_returned;
            const Quad word=failure(i) ? 0 : payload_words[payload_returned];
            need(f[i].guard_return&&!f[i].narrow_return&&d.payload_rsp_data==word
                &&bool(d.payload_rsp_error)==failure(i),"actual P9 narrow value didn't come from persistent encoded store or real failed token");
            if (d.payload_rsp_ready) {f[i].narrow_return=true; ++payload_returned; ++payload_returns;}
        }
    }
    void check_bank() {
        if (d.commit_valid) {
            need(active>=0&&cta_started&&commits<bank_writes&&!d.commit_error
                &&d.commit_id==((commits&1u) ? 2 : 0),"successful bridge commit did not follow actual selected prior bank write");
            if (d.commit_ready) {++commits; ++real_commits;}
        }
        const unsigned fired=d.bank_fire;
        need(fired==(d.bank_valid&d.bank_ready) && (fired==0||fired==1||fired==4),
            "DMA strobes are not genuine selected stock write acceptances");
        for (unsigned c=0;c<3;++c) if (bit(d.bank_valid,c)) {
            need(active>=0&&cta_started&&store_paid&&job().imports()&&bank_writes<job().payload_committed()/2,
                "actual stock DMA offer before successful source or past typed good prefix");
            const unsigned elem=bank_writes/2;
            const unsigned addr=job().lmem+4*elem, off=addr%32, row=addr/32;
            const unsigned i=payload_first+elem;
            const Word strb=Word(0xf)<<off;
            need(c==((bank_writes&1u) ? 2u : 0u)&&f[i].narrow_return&&!failure(i)
                &&d.bank_row[c]==row&&d.bank_strb[c]==strb,"actual stock bank address/CTA/byte enable not matching direct plan");
            const auto raw=unpack<32>(d.bank_data[c]);
            for (unsigned b=0;b<4;++b)
                need(raw[off+b]==plain[4*elem+b],"true enabled stock bank lane data differs from encoded source");
            if (bit(fired,c)) {
                need(d.bank_write_mask[c]==(1u<<(off/8)),"physical RTL LMEM bank write strobe not exact selected word");
                for (unsigned b=0;b<4;++b) lmem_image[c][row][off+b]=plain[4*elem+b];
                ++bank_writes; ++real_bank_writes;
            }
        }
        for (unsigned c=0;c<3;++c)
            if (!bit(fired,c)) need(d.bank_write_mask[c]==0,"unaccepted stock/neighbor bank received a DMA write strobe");
    }
    void check_mailboxes() {
        for (unsigned c=0;c<3;++c) if (bit(d.cta_valid,c)) {
            need(active>=0&&job().imports()&&cta_started&&bit(selected,c)&&!bit(cta_seen,c)
                &&commits==job().payload_committed()/2&&payload_returned==job().cta_reads,
                "actual per-CTA terminal exposed before its committed counts/terminal media");
            need(d.cta_tag[c]==job().tag&&d.cta_outcome[c]==(active==Partial ? transfer_fail : 0)
                &&d.cta_bytes[c]==job().payload_committed(),"actual selected CTA recipient count/typed owner mismatch");
            if (bit(d.cta_ready,c)) {cta_seen|=1u<<c; ++cta_events;}
        }
        if (active>=0&&cta_seen==4&&bit(d.cta_valid,0)&&!bit(d.cta_ready,0)) {
            need(!d.agg_valid&&!d.rsp_valid,"aggregate/outer terminal ignored held independent CTA0 debt");
            ++held_cta;
        }
        if (d.agg_valid) {
            need(active>=0&&job().imports()&&cta_started&&!agg_paid&&cta_seen==selected
                &&d.agg_tag==job().tag&&d.agg_cta_mask==selected&&d.agg_notified_mask==selected
                &&d.agg_outcome==(active==Partial ? transfer_fail : 0)
                &&d.agg_status==(active==Partial ? gmem_error : 0)&&d.agg_codec_status==0
                &&d.agg_bytes[0]==job().payload_committed()&&d.agg_bytes[1]==0
                &&d.agg_bytes[2]==job().payload_committed(),"actual P9 aggregate is not the exact accepted selected counts/status");
            need(bool(d.agg_ready)==bool(d.aggregate_terminal_allow),"actual aggregate READY did not honor outer permit");
            if (d.agg_ready) {agg_paid=true; ++agg_results;}
            else {
                need(!d.rsp_valid,"public import result escaped genuinely held actual P9 aggregate");
                ++held_agg;
            }
        }
    }
    void check_control() {
        if (d.cta_cmd_valid) {
            need(active>=0&&job().imports()&&store_paid&&!cta_started&&f[writer].guard_return
                &&committed_media[backing_index()],
                "real P9 command offer preceded actual accepted clean P49 WRITE receipt");
            need(d.cta_cmd_tag==job().tag&&d.cta_cmd_source==job().dst&&d.cta_cmd_lmem==job().lmem
                &&d.cta_cmd_mask==selected&&d.cta_cmd_rank==1&&d.cta_cmd_elem_log2==2
                &&d.cta_cmd_shape0==16&&d.cta_cmd_extent0==16&&d.cta_cmd_stride0==4
                &&d.cta_cmd_expected==64&&d.cta_cmd_direct,"actual P9 admission did not receive exact rank1 16×4B direct descriptor");
            if (d.cta_cmd_ready) {cta_started=true; ++cta_starts;}
        }
        if (d.store_cmd_valid) {
            need(active>=0&&job().starts()&&!store_started&&d.store_cmd_tag==job().tag
                &&d.store_cmd_source==source&&d.store_cmd_dst==job().dst,
                "locally out-of-range LMEM launched P49 or changed actual trusted store admission");
            if (d.store_cmd_ready) {store_started=true; ++store_starts;}
        }
        if (d.store_rsp_valid) {
            need(active>=0&&job().starts()&&store_started&&!store_paid&&issued==13&&returned==13
                &&d.store_rsp_tag==job().tag&&d.store_rsp_status==job().store_status
                &&d.store_rsp_committed_bytes==(job().imports() ? 64 : 0)
                &&(!job().writes()||f[writer].guard_return),"actual P49 store receipt is wrong or lacks matched physical WRITE completion");
            if (d.store_rsp_ready) {store_paid=true; ++store_results;}
        }
        if (owed(writer)) {
            need(!d.cta_cmd_valid&&!bit(d.guard_req_valid,3)&&!d.rsp_valid&&!d.bank_valid,
                "physical store ACK still owed, but actual P9/source/terminal was exposed");
            ++held_store_media;
        }
        if ((active==Good&&owed(payload_first))||(active==Partial&&owed(payload_first+2))) {
            need(store_paid&&cta_started&&!d.rsp_valid&&!d.agg_valid&&!d.cta_valid
                &&bank_writes==(active==Partial ? 4 : 0) && commits==bank_writes,
                "owned P9 token hold did not fence real stock/prefix/typed terminal at intended boundary");
            ++held_payload_media;
        }
        if (active>=0) {
            need(!d.cmd_ready,"new command offered acceptance before old actual outer typed receipt");
            if (job().starts())
                need(d.lease_valid&&d.lease_tag==job().tag&&d.lease_intermediate_addr==job().dst
                    &&d.lease_cta_mask==selected,"live external import lease changed before true outer retirement");
        }
        if (terminal_held) need(d.rsp_valid,"held published import receipt withdrew VALID");
        if (d.rsp_valid) {
            need(active>=0&&d.rsp_tag==job().tag,"public import receipt lost owned tag");
            need(store_paid==job().starts() && agg_paid==job().imports()
                && cta_started==job().imports() && store_started==job().starts(),
                "public import completion attributed to store alone or before real CTA aggregate acceptance");
            need(d.rsp_status==job().status&&bool(d.rsp_store_valid)==job().starts()
                &&d.rsp_store_status==job().store_status&&d.rsp_committed_bytes==(job().imports() ? 64 : 0),
                "actual intermediate ACK credit or final typed import status mismatch");
            need(bool(d.rsp_verify_valid)==job().starts()&&d.rsp_verify_status==(active==Crc ? verify_gzip_fail : 0)
                &&bool(d.rsp_source_valid)==job().starts()&&d.rsp_source_status==0
                &&d.rsp_source_bytes==(job().starts() ? 87u : 0u)&&bool(d.rsp_source_prefix_corrected)==(active==Good)
                &&bool(d.rsp_gzip_valid)==job().starts()&&d.rsp_gzip_status==(active==Crc ? gzip_crc_error : 0)
                &&d.rsp_raw_error==0&&d.rsp_staged_bytes==(job().starts() ? 64 : 0),
                "owned raw P49/P48/codec diagnostics changed at held public delivery");
            need(bool(d.rsp_agg_valid)==job().imports()
                &&d.rsp_agg_cta_mask==(job().imports() ? selected : 0)
                &&d.rsp_agg_notified_mask==(job().imports() ? selected : 0)
                &&d.rsp_agg_outcome==(active==Partial ? transfer_fail : 0)
                &&d.rsp_agg_status==(active==Partial ? gmem_error : 0)&&d.rsp_agg_codec_status==0
                &&d.rsp_agg_bytes[0]==job().payload_committed()&&d.rsp_agg_bytes[1]==0
                &&d.rsp_agg_bytes[2]==job().payload_committed(),"outer summary not original real P9 typed aggregate/committed prefix");
            if (d.rsp_ready) {
                crc_rejects+=unsigned(active==Crc); write_rejects+=unsigned(active==BadWrite);
                target_rejects+=unsigned(active==Local); cta_errors+=unsigned(active==Partial);
                success+=unsigned(active==Good);
                active=-1; ++retired;
            } else {
                ++held_outer; held_next+=unsigned(d.cmd_valid);
            }
        }
        terminal_held=d.rsp_valid&&!d.rsp_ready;
        if (d.cmd_valid&&d.cmd_ready) {
            need(active<0&&admitted==retired&&admitted<unsigned(JobCount)
                &&source_slots[0]<0&&source_slots[1]<0&&physical[0]<0&&physical[1]<0,
                "accepted new job while original actually owed");
            const auto& j=jobs[admitted];
            need(d.cmd_tag==j.tag&&d.cmd_base==source&&d.cmd_bytes==87&&d.cmd_window_base==source_lo
                &&d.cmd_window_end==source_hi&&d.cmd_dst_addr==j.dst&&d.cmd_dst_window_base==good_dst
                &&d.cmd_dst_window_end==dst_hi&&d.cmd_lmem_base==j.lmem
                &&d.cmd_lmem_window_base==j.window_base&&d.cmd_lmem_window_end==j.window_end
                &&d.cmd_cta_mask==selected,"actual submitted trusted HBM/local extent changed");
            active=int(admitted++); f={};
            issued=returned=payload_issued=payload_returned=bank_writes=commits=cta_seen=0;
            store_started=store_paid=cta_started=agg_paid=false;
        }
    }
    struct LsuEdge { unsigned requested, returned; };
    LsuEdge tick() {
        need(cycles<cap,"global exact model watchdog");
        d.clk=0; respond_phy(); d.eval();
        if (!d.reset) {
            need(!d.source_guard_protocol_fault&&!d.source_protocol_fault&&!d.verify_protocol_fault
                &&!d.store_protocol_fault&&!d.cta_guard_protocol_fault&&!d.cta_receiver_protocol_fault
                &&!d.cta_dispatch_protocol_fault&&!d.cta_hbm_corrected_pulse&&!d.import_protocol_fault
                &&!d.backend_guard_protocol_fault&&!d.phy_protocol_fault&&!d.refresh_overdue,
                "unexpected real endpoint, guard, correction or PHY diagnostic");
            check_guard(); check_native(); check_phy(); check_source(); check_payload();
            check_bank(); check_mailboxes(); check_control();
        }
        const LsuEdge edge{unsigned(d.lsu_valid & d.lsu_ready), unsigned(d.lsu_rsp_valid & d.lsu_rsp_ready)};
        d.clk=1; d.eval(); ++cycles;
        return edge;
    }
    void drive(JobId id) {
        const auto& j=jobs[id];
        d.cmd_valid=1; d.cmd_tag=j.tag; d.cmd_base=source; d.cmd_bytes=87;
        d.cmd_window_base=source_lo; d.cmd_window_end=source_hi;
        d.cmd_dst_addr=j.dst; d.cmd_dst_window_base=good_dst; d.cmd_dst_window_end=dst_hi;
        d.cmd_lmem_base=j.lmem; d.cmd_lmem_window_base=j.window_base; d.cmd_lmem_window_end=j.window_end;
        d.cmd_cta_mask=selected;
    }
    void begin(JobId id) {
        need(admitted==unsigned(id),"exact fixture admission order");
        drive(id);
        until([&] {return admitted==unsigned(id)+1;},"real import command not accepted");
        d.cmd_valid=0;
    }
    void record_collect(JobId id) {
        need(active==int(id)&&!d.rsp_ready,"fixture has no owned receipt to hold");
        until([&] {return bool(d.rsp_valid);},jobs[id].name);
        for (unsigned i=0;i<hold_ticks;++i) {
            need(d.rsp_valid&&!d.rsp_ready&&retired==unsigned(id),"genuine public import receipt not held");
            tick();
        }
        for (unsigned i=0;i<flight_count;++i) {
            const auto& x=f[i];
            const bool expected=i<writer ? jobs[id].starts() : i==writer ? jobs[id].writes()
                : i-payload_first<jobs[id].cta_reads;
            if (expected)
                need(x.guard&&x.native&&x.phy&&x.phy_return&&x.native_return&&x.guard_return
                    &&(i==writer||(x.narrow&&x.narrow_return)),"an actual accepted transport leg remained unresolved");
            else need(!x.guard&&!x.native&&!x.phy&&!x.narrow,"unexpected forbidden source/destination/CTA physical leg");
        }
        d.rsp_ready=1; tick();
        need(active<0&&retired==unsigned(id)+1,"actual public import receipt did not accept");
        d.rsp_ready=0;
    }
    void release(unsigned i) {
        need(owed(i)&&f[i].due==forever,"test did not hold the actual original PHY token");
        f[i].due=cycles;
    }
    void hold_store() {
        d.rsp_ready=1;
        until([&] {return owed(writer);},"true eligible full intermediate store did not issue");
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
            for (unsigned r=first;r<first+5;++r) read_lsu(c,r);
    }
    void retire_ctas(unsigned range_first) {
        until([&] {return (d.cta_valid&selected)==selected;},"both actual selected stock terminals did not arrive");
        d.cta_ready=4; tick(); d.cta_ready=0;
        need(cta_seen==4,"separate true CTA2 did not accept first");
        for (unsigned i=0;i<hold_ticks;++i) {
            need(bit(d.cta_valid,0)&&!d.agg_valid&&!d.rsp_valid,"actual CTA0 hold was not independent");
            tick();
        }
        d.cta_ready=1; tick(); d.cta_ready=0;
        need(cta_seen==selected,"true CTA0 terminal did not accept");
        until([&] {return bool(d.agg_valid);},"actual aggregate not offered");
        need(!d.aggregate_terminal_allow&&!d.agg_ready,"actual aggregate was not held independently");
        read_range(range_first);
        for (unsigned i=0;i<hold_ticks;++i) {
            need(d.agg_valid&&!d.agg_ready&&!d.rsp_valid,"actual held P9 aggregate or lease expired");
            tick();
        }
        d.aggregate_terminal_allow=1; tick();
        need(agg_paid,"actual selected aggregate didn't accept after permit");
        d.aggregate_terminal_allow=0;
    }

public:
    void run() {
        oracle();
        d.reset=1; d.cmd_valid=0; d.cmd_tag=0; d.cmd_base=0; d.cmd_bytes=0;
        d.cmd_window_base=0; d.cmd_window_end=0; d.cmd_dst_addr=0; d.cmd_dst_window_base=0; d.cmd_dst_window_end=0;
        d.cmd_lmem_base=0; d.cmd_lmem_window_base=0; d.cmd_lmem_window_end=0; d.cmd_cta_mask=0;
        d.aggregate_terminal_allow=0; d.cta_ready=0; d.rsp_ready=0;
        d.lsu_valid=0; d.lsu_write=0; d.lsu_row=0; d.lsu_tag=0; d.lsu_rsp_ready=0;
        pack(d.lsu_wdata,Row{}); d.phy_cmd_ready=3;
        for (unsigned i=0;i<4;++i) tick();
        d.reset=0;
        seed();

        begin(Crc); record_collect(Crc); read_range(8);
        begin(BadWrite); hold_store(); record_collect(BadWrite); read_range(8);
        need(!committed_media[0]&&!committed_media[1],"failed write changed an authorized fixture backing");

        begin(Partial); hold_store();
        until([&] {return owed(payload_first+2);},
            "actual third P9 narrow READ did not reach the physical response fence");
        need(commits==4&&bank_writes==4&&payload_returned==2&&store_paid,
            "true third READ did not own original two committed selected words");
        read_lsu(0,17,true); read_lsu(2,18,true);
        for (unsigned i=0;i<hold_ticks;++i) tick();
        release(payload_first+2);
        retire_ctas(16); record_collect(Partial);

        begin(Good); hold_store();
        until([&] {return owed(payload_first);},"actual first clean P9 READ did not reach PHY");
        for (unsigned i=0;i<hold_ticks;++i) tick();
        release(payload_first);
        drive(Local); // Keep the next, local-only command offered across raw + public terminal hold.
        retire_ctas(8); record_collect(Good);
        need(admitted==unsigned(Local),"new command accepted before old actual outer receipt");
        until([&] {return admitted==unsigned(Local)+1;},"queued local command did not accept");
        d.cmd_valid=0;
        record_collect(Local);
        for (unsigned i=0;i<5;++i) tick();

        need(admitted==JobCount&&retired==JobCount&&active<0&&!d.rsp_valid&&!d.lease_valid
            &&crc_rejects==1&&write_rejects==1&&cta_errors==1&&target_rejects==1&&success==1,
            "final typed composed outcomes or idle state mismatch");
        need(store_starts==4&&store_results==4&&cta_starts==2&&agg_results==2&&cta_events==4
            &&real_bank_writes==36&&real_commits==36&&stock_seeds==30&&stock_reads==62&&causal_stock_reads==2,
            "actual stock/selected recipient/staged policy workload totals");
        need(source_reads==52&&source_returns==52&&payload_reads==19&&payload_returns==19
            &&guard_calls==std::array<unsigned,4>{26,26,3,19}&&guard_returns==guard_calls
            &&native_reads==71&&native_writes==3&&native_returns==74
            &&lane_reads==std::array<unsigned,2>{51,20}&&lane_writes==std::array<unsigned,2>{2,1}
            &&lane_returns==std::array<unsigned,2>{53,21}&&phy_read_errors==1&&phy_write_errors==1
            &&actual_media_commits==2&&source_ce==1,"actual transport/failed token/stored code/source CE totals");
        need(held_store_media>=3*hold_ticks&&held_payload_media>=2*hold_ticks&&held_cta>=2*hold_ticks
            &&held_agg>=2*hold_ticks&&held_outer>=unsigned(JobCount)*hold_ticks&&held_next>=hold_ticks,
            "required true staged owner holds not demonstrated");
        d.final();
        std::cout<<"PASS dxa_v2_gzip_readahead_cta_import checks="<<checks<<" cycles="<<cycles
            <<" commands="<<admitted<<" receipts="<<retired<<" crc_rejected="<<crc_rejects
            <<" write_rejected="<<write_rejects<<" cta_failed="<<cta_errors<<" target_rejected="<<target_rejects
            <<" success="<<success<<" store_starts="<<store_starts<<" store_results="<<store_results
            <<" cta_starts="<<cta_starts<<" agg_results="<<agg_results<<" cta_events="<<cta_events
            <<" bank_writes="<<real_bank_writes<<" commits="<<real_commits
            <<" stock_seeds="<<stock_seeds<<" stock_reads="<<stock_reads<<" causal_stock_reads="<<causal_stock_reads
            <<" source_reads="<<source_reads<<" source_returns="<<source_returns
            <<" payload_reads="<<payload_reads<<" payload_returns="<<payload_returns
            <<" p0="<<guard_calls[0]<<" p1="<<guard_calls[1]<<" p2="<<guard_calls[2]<<" p3="<<guard_calls[3]
            <<" native_reads="<<native_reads<<" native_writes="<<native_writes<<" native_returns="<<native_returns
            <<" phy_reads="<<lane_reads[0]+lane_reads[1]<<" phy_writes="<<lane_writes[0]+lane_writes[1]
            <<" phy_returns="<<lane_returns[0]+lane_returns[1]<<" lane0="<<lane_returns[0]<<" lane1="<<lane_returns[1]
            <<" phy_read_errors="<<phy_read_errors<<" phy_write_errors="<<phy_write_errors
            <<" actual_media_commits="<<actual_media_commits<<" source_ce="<<source_ce
            <<" held_store_media="<<held_store_media<<" held_payload_media="<<held_payload_media
            <<" held_cta="<<held_cta<<" held_agg="<<held_agg<<" held_outer="<<held_outer<<" held_next="<<held_next<<'\n';
    }
};
} // namespace

int main(int argc,char** argv) {
    Verilated::commandArgs(argc,argv);
    try { Sim sim; sim.run(); return 0; }
    catch (const std::exception& e) {
        std::cerr<<"test_dxa_v2_gzip_readahead_cta_import: "<<e.what()<<'\n';
        return 1;
    }
}
