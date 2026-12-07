// SPDX-License-Identifier: Apache-2.0
//
// A real verified P48 record is borrowed directly into the full-write
// guard, then independently read back from a modeled, ACK-updated PHY image.
#include "Vtb_de_gzip_readahead_store_top.h"
#include <verilated.h>

#include <array>
#include <cstdint>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>

namespace {
using Byte = std::uint8_t;
using Word = std::uint32_t;
using Quad = std::uint64_t;
using Beat = std::array<Byte,64>;
using Code = std::array<Byte,72>;
using Frame = std::array<Byte,87>;
constexpr Word source=0x271, source_lo=0x240, source_hi=0x340, footer=0x2c0;
constexpr Word overlap_dst=0x300, good_dst=0x500, failed_dst=0x540, dst_hi=0x580;
constexpr unsigned src_first_beat=9, src_last_beat=11, read_tag=0xd0, probe_tag=0xc7;
constexpr unsigned read_op=0, write_op=1, phy_read=2, phy_write=3;
constexpr unsigned success=0, bad_scope=1, check_fail=2, write_fail=3, verify_gzip_fail=2, bad_crc=5;
constexpr unsigned cap=12000, wait_cap=1600, hold_depth=9;
constexpr unsigned forever=std::numeric_limits<unsigned>::max();
static_assert(source+15+64 == footer && source+87 == 0x2c8);
static_assert(source+87 < overlap_dst && footer+64 == overlap_dst && overlap_dst+64 == source_hi);
static_assert(good_dst/64 == 20 && failed_dst/64 == 21);

struct Slice {
    Word addr;
    unsigned bytes;
    unsigned beat() const { return addr/64; }
};
constexpr std::array<Slice,13> slices{{
    {0x271,1}, {0x272,2}, {0x274,4}, {0x278,8}, {0x280,8}, {0x288,8}, {0x290,8},
    {0x298,8}, {0x2a0,8}, {0x2a8,8}, {0x2b0,8}, {0x2b8,8}, {0x2c0,8},
}};
constexpr unsigned trailer_idx=12, writer_idx=13, peer_idx=14, flight_count=15;
// Bytewise-independent media and payload. CRC damage is valid separate SECDED.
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


enum JobId { Overlap, Crc, FaultWrite, Good, JobCount };
struct Job {
    const char* name;
    unsigned tag, status;
    Word dst, lo, hi;
    bool starts() const { return status != bad_scope; }
    bool writes() const { return status == success || status == write_fail; }
};
constexpr std::array<Job,JobCount> jobs{{
    {"trusted whole-window overlap", 0x31, bad_scope,  overlap_dst, overlap_dst, source_hi},
    {"readable CRC failure",        0x82, check_fail,  good_dst, good_dst, dst_hi},
    {"matched real write failure",  0xc7, write_fail,  failed_dst, good_dst, dst_hi},
    {"clean reuse then peer read",  0x56, success,     good_dst, good_dst, dst_hi},
}};
struct Flight {
    bool narrow=false, guard=false, native=false, phy=false, phy_return=false;
    bool native_return=false, guard_return=false, narrow_return=false;
    unsigned client=4, local_tag=0, guard_seq=0, native_tag=0, token=0, due=forever, beat=0;
    Code write_code{};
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
    Vtb_de_gzip_readahead_store_top d;
    const Frame clean_frame=bytes<87>(frame_hex);
    const Beat plain=bytes<64>(plain_hex), sentinel=bytes<64>(sentinel_hex);
    const Code sentinel_code=bytes<72>(sentinelCode_hex);
    const std::array<Beat,3> source_beats{{bytes<64>(b9data_hex),bytes<64>(b10data_hex),bytes<64>(b11data_hex)}};
    const std::array<Code,3> source_codes{{bytes<72>(b9code_hex),bytes<72>(b10code_hex),bytes<72>(b11code_hex)}};
    const Beat crc_data=bytes<64>(badcrcdata_hex);
    const Code crc_code=bytes<72>(badcrccode_hex);
    Code good_memory=sentinel_code; // Change only on the actual accepted clean WRITE completion below.
    std::array<Flight,flight_count> f{};
    std::array<int,2> owner{{-1,-1}}, physical{{-1,-1}};
    std::array<unsigned,4> guard_calls{}, guard_returns{};
    std::array<unsigned,2> lane_reads{}, lane_writes{}, lane_returns{};
    std::array<bool,2> held_child{};
    unsigned checks=0, cycles=0, admitted=0, retired=0;
    int active=-1;
    unsigned issued=0, returned=0, compressed=0, produced=0, raw_seq=0;
    bool completed_last=false, verified_started=false, verified_paid=false, held_receipt=false;
    bool source_paid=false, decoder_paid=false, held_verified=false;
    bool good_receipt_paid=false, good_memory_committed=false, held_peer=false;
    unsigned verify_starts=0, verify_returns=0, verify_failures=0, true_joint_writes=0;
    unsigned source_terminals=0, gzip_terminals=0;
    unsigned narrow_reads=0, narrow_returns=0, native_reads=0, native_writes=0, native_returns=0;
    unsigned source_bytes=0, provisional=0, provisional_lasts=0, media_write_failures=0;
    unsigned modeled_commits=0, receipts_ok=0, typed_bad_scope=0, typed_crc=0, typed_write_error=0;
    unsigned native_corr=0, raw_corr=0, narrow_corr=0;
    unsigned footer_hold=0, write_ack_hold=0, receipt_hold=0, next_offer_hold=0, peer_hold=0;

    void need(bool safe, const char* why) {
        ++checks;
        if (!safe) throw std::runtime_error(std::string(why)+" at cycle "+std::to_string(cycles)
            +" (job="+std::to_string(active)+", source="+std::to_string(issued)+"/"+std::to_string(returned)
            +", compressed="+std::to_string(compressed)+", staged="+std::to_string(produced)+")");
    }
    template <typename Predicate>
    unsigned pick(Predicate&& p, const char* why) {
        unsigned i=flight_count;
        for (unsigned k=0;k<flight_count;++k) {
            if (!p(k)) continue;
            need(i==flight_count,"ambiguous independent media attribution");
            i=k;
        }
        need(i<flight_count,why);
        return i;
    }
    template <typename Predicate>
    void until(Predicate&& p,const char* why) {
        for (unsigned i=0;i<wait_cap && !p();++i) tick();
        need(p(),why);
    }
    const Job& job() const { return jobs[unsigned(active)]; }
    bool actual_owed(unsigned i) const { return f[i].phy && !f[i].phy_return; }
    bool actual_write(unsigned i) const { return i==writer_idx; }
    bool media_fails(unsigned i) const { return actual_write(i) && active==FaultWrite; }
    bool source_corrected(unsigned i) const { return i==4 && active==Good; }
    Byte frame_byte(unsigned pos) const { return clean_frame.at(pos) ^ Byte((active==Crc && pos==82) ? 0x80 : 0); }
    const Beat& data_source(unsigned i) const {
        const unsigned beat=slices[i].beat();
        return beat==src_last_beat && active==Crc ? crc_data : source_beats.at(beat-src_first_beat);
    }
    Quad narrow_value(unsigned i) const {
        const auto& s=slices[i];
        Quad value=0;
        for (unsigned n=0;n<s.bytes;++n) value |= Quad(data_source(i)[(s.addr+n)%64])<<(8*n);
        return value;
    }
    const Code& code_source(unsigned i) const {
        const unsigned beat=slices[i].beat();
        return beat==src_last_beat && active==Crc ? crc_code : source_codes.at(beat-src_first_beat);
    }
    const Beat& result_data(unsigned i) const {
        return i==peer_idx ? plain : data_source(i);
    }
    void verify_fixture() {
        need(plain!=sentinel && independent_secded(sentinel)==sentinel_code,
            "independent seeded destination must differ from the decoded payload");
        need(host_crc(plain)==0x5810cadeu && independent_secded(plain)==source_codes[1],
            "independent CRC32/encoded full store codeword");
        for (unsigned i=0;i<plain.size();++i)
            need(plain[i]==Byte(73*i+0x29) && clean_frame[15+i]==plain[i],"exact stored frame payload differs");
        const std::array<Byte,8> trailer{{0xde,0xca,0x10,0x58,0x40,0,0,0}};
        for (unsigned i=0;i<trailer.size();++i)
            need(clean_frame[79+i]==trailer[i],"independent CRC/ISIZE exact expected footer differs");
        for (unsigned i=0;i<source_beats.size();++i)
            need(independent_secded(source_beats[i])==source_codes[i],"independent actual source codeword format mismatch");
        auto crc=source_beats[2];
        crc[3]^=0x80;
        need(crc==crc_data && independent_secded(crc)==crc_code,"CRC-only case was not independently valid SECDED media");
        for (unsigned n=0;n<clean_frame.size();++n)
            need(clean_frame[n]==source_beats[(source+n)/64-src_first_beat][(source+n)%64],"whole payload footprint mismatch");
    }
    void respond_phy() {
        d.phy_cpl_valid=0;
        d.phy_cpl_error=0;
        for (unsigned lane=0;lane<2;++lane) {
            d.phy_cpl_token[lane]=0;
            Code code{};
            if (physical[lane]>=0) {
                const unsigned i=unsigned(physical[lane]);
                if (cycles>=f[i].due) {
                    d.phy_cpl_valid|=1u<<lane;
                    d.phy_cpl_token[lane]=f[i].token;
                    d.phy_cpl_error|=unsigned(media_fails(i))<<lane;
                    if (i<writer_idx) {
                        code=code_source(i);
                        if (source_corrected(i)) code[0]^=Byte{4}; // selected first payload byte bit0
                    } else if (i==peer_idx) code=good_memory;
                }
            }
            pack(d.phy_cpl_rcode[lane],code);
        }
    }
    void check_guard() {
        for (unsigned c=0;c<4;++c) {
            if (bit(d.guard_req_valid,c)) {
                unsigned i=flight_count, beat=0, expected_tag=0;
                if (c<2) {
                    need(active>=0 && job().starts() && owner[c]>=0,"unowned real source READ offer");
                    i=unsigned(owner[c]);
                    beat=slices[i].beat();
                    expected_tag=read_tag;
                } else if (c==2) {
                    need(active>=0 && job().writes() && verified_started && !verified_paid && d.verify_rsp_valid
                        && d.verify_rsp_status==success && d.verify_rsp_tag==job().tag
                        && unpack<64>(d.verify_rsp_record)==plain,
                        "new writer offered before genuine held successful P48 record");
                    i=writer_idx;
                    beat=job().dst/64;
                    expected_tag=guard_calls[2]; // increments only on actual writer admission, including failed ACK
                } else {
                    need(good_receipt_paid && good_memory_committed && active<0 && d.peer_req_valid
                        && d.peer_req_beat==good_dst/64 && d.peer_req_tag==probe_tag,
                        "independent readback offered before accepted public success/backing update");
                    i=peer_idx;
                    beat=good_dst/64;
                    expected_tag=probe_tag;
                }
                const bool write=actual_write(i);
                need(!f[i].guard && d.guard_req_beat[c]==beat && d.guard_req_tag[c]==expected_tag
                    && d.guard_req_op[c]==(write ? write_op : read_op)
                    && d.guard_req_strobe[c]==(write ? std::numeric_limits<Quad>::max() : 0)
                    && unpack<64>(d.guard_req_data[c])==(write ? plain : Beat{}),
                    "guard request did not carry exact authorized full write/read, data or original tag");
                if (bit(d.guard_req_ready,c)) {
                    f[i].guard=true;
                    f[i].client=c;
                    f[i].beat=beat;
                    f[i].local_tag=expected_tag;
                    f[i].guard_seq=++raw_seq;
                    ++guard_calls[c];
                }
            }
            if (bit(d.guard_rsp_valid,c)) {
                const unsigned i=pick([&](unsigned k) {
                    return f[k].guard && !f[k].guard_return && f[k].client==c;
                },"real guard returned without its actual owning read/write");
                const bool write=actual_write(i);
                need(f[i].native_return && f[i].phy_return && d.guard_rsp_tag[c]==f[i].local_tag
                    && d.guard_rsp_op[c]==(write ? write_op : read_op)
                    && bit(d.guard_rsp_error,c)==media_fails(i)
                    && bit(d.guard_rsp_corrected,c)==source_corrected(i)
                    && unpack<64>(d.guard_rsp_data[c])==(write ? Beat{} : result_data(i)),
                    "real guard reply actual owner, data, error, correction or native completion mismatch");
                if (c==3) {
                    need(good_receipt_paid && good_memory_committed,"peer response preceded its real scheduled result");
                    if (!d.peer_rsp_ready) ++peer_hold;
                }
                if (bit(d.guard_rsp_ready,c)) {
                    f[i].guard_return=true;
                    ++guard_returns[c];
                    raw_corr+=unsigned(source_corrected(i));
                }
            }
        }
        if (held_peer) need(bit(d.guard_rsp_valid,3),"held genuine peer result withdrew VALID");
        held_peer=bit(d.guard_rsp_valid,3) && !d.peer_rsp_ready;
    }
    void check_native() {
        if (d.native_req_valid) {
            unsigned i=flight_count, oldest=forever;
            for (unsigned k=0;k<flight_count;++k) {
                if (f[k].guard && !f[k].native && f[k].beat==d.native_req_beat
                    && f[k].guard_seq<oldest) { i=k; oldest=f[k].guard_seq; }
            }
            need(i<flight_count,"native offer did not follow an actual authorized guard command");
            for (const auto& x:f) {
                if (x.native && x.beat==d.native_req_beat)
                    need(x.native_return,"later same-beat native offer passed prior actual response");
            }
            const bool write=actual_write(i);
            need(bool(d.native_req_write)==write && unpack<64>(d.native_req_data)==(write ? plain : Beat{}),
                "unexpected destination RMW/native direction or lost exact payload");
            if (d.native_req_ready) {
                for (const auto& x:f)
                    need(!x.native || x.native_return || x.native_tag!=d.native_req_tag,"aliased live native transaction tag");
                f[i].native=true;
                f[i].native_tag=d.native_req_tag;
                native_reads+=unsigned(!write);
                native_writes+=unsigned(write);
            }
        }
        if (d.native_rsp_valid) {
            const unsigned i=pick([&](unsigned k) {
                return f[k].native && !f[k].native_return && f[k].native_tag==d.native_rsp_tag;
            },"native result unmatched to paid-by-PHY owner/tag");
            const bool write=actual_write(i);
            need(f[i].phy_return && bool(d.native_rsp_write)==write && bool(d.native_rsp_error)==media_fails(i)
                && bool(d.native_rsp_corrected)==source_corrected(i)
                && unpack<64>(d.native_rsp_data)==(write ? Beat{} : result_data(i)),
                "actual matched native READ/WRITE result shape or codeword-to-data mismatch");
            if (d.native_rsp_ready) {
                f[i].native_return=true;
                ++native_returns;
                native_corr+=unsigned(source_corrected(i));
            }
        }
    }
    void check_phy() {
        for (unsigned lane=0;lane<2;++lane) {
            const unsigned op=d.phy_cmd_op[lane];
            if (bit(d.phy_cmd_valid,lane) && (op==phy_read || op==phy_write)) {
                const unsigned beat=(((unsigned(d.phy_cmd_row[lane])*8+d.phy_cmd_bank[lane])*64
                    +d.phy_cmd_col[lane])*2)+lane;
                const unsigned i=pick([&](unsigned k) {
                    return f[k].native && !f[k].phy && f[k].beat==beat;
                },"actual physical CAS offer not attached to valid actual native/source/destination ledger");
                const bool write=actual_write(i);
                need(op==(write ? phy_write : phy_read) && d.phy_cmd_row[lane]==0 && d.phy_cmd_bank[lane]==0
                    && d.phy_cmd_col[lane]==(beat>>1),"physical read/write or address geometry changed (unexpected RMW)");
                const Code encoded=unpack<72>(d.phy_cmd_wcode[lane]);
                need(encoded==(write ? source_codes[1] : Code{}),"actual physical write encoded wrong full verified record");
                if (bit(d.phy_cmd_ready,lane)) {
                    need(physical[lane]<0,"unexpected overlapping physical CAS on this single-beat lane schedule");
                    physical[lane]=int(i);
                    f[i].phy=true;
                    f[i].token=d.phy_cmd_token[lane];
                    f[i].write_code=encoded;
                    f[i].due=(i==writer_idx || (i==trailer_idx && (active==Crc || active==Good)))
                        ? forever : cycles+4;
                    lane_reads[lane]+=unsigned(!write);
                    lane_writes[lane]+=unsigned(write);
                }
            }
            if (bit(d.phy_cpl_valid & d.phy_cpl_ready,lane)) {
                need(physical[lane]>=0,"actual PHY completion escaped its real owned token");
                const unsigned i=unsigned(physical[lane]);
                need(f[i].phy && !f[i].phy_return && d.phy_cpl_token[lane]==f[i].token
                    && bit(d.phy_cpl_error,lane)==media_fails(i),"actual completion did not pay its genuine accepted token");
                if (actual_write(i)) {
                    if (media_fails(i)) {
                        ++media_write_failures;
                    } else {
                        need(active==Good && !good_memory_committed && good_memory==sentinel_code,
                            "only the actual owned clean WRITE ACK may change good modeled image");
                        good_memory=f[i].write_code;
                        good_memory_committed=true;
                        ++modeled_commits;
                    }
                }
                f[i].phy_return=true;
                physical[lane]=-1;
                ++lane_returns[lane];
            }
        }
    }
    void check_source() {
        const unsigned busy=unsigned(owner[0]>=0)|(unsigned(owner[1]>=0)<<1);
        const unsigned iq=d.child_req_valid & d.child_req_ready;
        const unsigned oq=d.child_rsp_valid & d.child_rsp_ready;
        const bool push=d.read_req_valid && d.read_req_ready;
        const bool pop=d.read_rsp_valid && d.read_rsp_ready;
        need(d.reader_slot_busy==busy && (iq!=0)==push && iq!=3 && (oq!=0)==pop && oq!=3
            && issued-returned<=2,"actual owned source slots do not match independent true request/retire ledger");
        for (unsigned c=0;c<2;++c) {
            if (held_child[c]) need(bit(d.child_rsp_valid,c),"held genuine source READ withdrew VALID");
            if (bit(d.child_rsp_valid,c)) {
                need(owner[c]>=0,"frozen child returned an unowned actual source fragment");
                const unsigned i=unsigned(owner[c]);
                need(f[i].guard_return && d.child_rsp_data[c]==narrow_value(i)
                    && !bit(d.child_rsp_error,c) && bit(d.child_rsp_corrected,c)==source_corrected(i),
                    "actual frozen narrow fragment did not match independent authorized source data/correction");
            }
            held_child[c]=bit(d.child_rsp_valid,c) && !bit(d.child_rsp_ready,c);
        }
        if (d.read_rsp_valid) {
            need(verified_started && active>=0 && job().starts() && returned<issued && returned<slices.size(),
                "actual source receipt was not previously authorized");
            const unsigned i=returned, c=f[i].client;
            need(c<2 && owner[c]==int(i) && bit(d.child_rsp_valid,c) && f[i].guard_return
                && !f[i].narrow_return && d.read_rsp_data==narrow_value(i) && d.read_rsp_tag==c
                && !d.read_rsp_error && bool(d.read_rsp_corrected)==source_corrected(i),
                "actual P46 source is not the original ordered narrow result");
            if (pop) {
                need(oq==(1u<<c),"genuine ordered source receipt retired a different child");
                f[i].narrow_return=true;
                owner[c]=-1;
                ++returned;
                ++narrow_returns;
                narrow_corr+=unsigned(source_corrected(i));
            }
        }
        if (d.read_req_valid)
            need(active>=0 && job().starts() && verified_started && issued<slices.size() && d.read_req_ready,
                "actual source request escaped local overlap, bounded frame, or two-slot private credit");
        if (push) {
            const unsigned i=issued, c=iq==1 ? 0 : 1;
            const auto& s=slices[i];
            need(!bit(busy,c)&&!f[i].narrow&&d.read_req_addr==s.addr&&(1u<<d.read_req_size)==s.bytes
                &&d.read_req_tag==c&&d.child_req_addr[c]==s.addr&&(1u<<d.child_req_size[c])==s.bytes
                && s.addr>=source_lo && s.addr+s.bytes<=source+87,
                "actual greedy narrow source request changed authorized frame/slot");
            f[i].narrow=true;
            owner[c]=int(i);
            ++issued;
            ++narrow_reads;
        }
        if (verified_started)
            need(d.staged_bytes==produced && bool(d.staged_last)==completed_last,
                "actual provisional verified stage advanced without accepted decoded output");
        const bool in_fire=d.gzip_in_valid && d.gzip_in_ready;
        need(in_fire==bool(d.feed_out_valid && d.feed_out_ready),"real P47 input transfer did not feed actual gzip decoder");
        if (d.gzip_in_valid || d.feed_out_valid) {
            need(active>=0&&job().starts()&&verified_started&&compressed<87
                && !verified_paid && d.feed_out_valid&&d.gzip_in_valid
                &&d.feed_out_data==frame_byte(compressed)&&d.gzip_in_data==frame_byte(compressed)
                &&bool(d.feed_out_last)==(compressed==86),
                "actual compressed member byte/LAST changed before verified record");
            if (in_fire) {
                ++compressed;
                ++source_bytes;
            }
        }
        if (d.gzip_out_valid) {
            need(active>=0&&verified_started&&!verified_paid&&produced<64
                &&d.gzip_out_data==plain.at(produced)&&bool(d.gzip_out_last)==(produced==63),
                "genuine provisional gzip byte mapping/length/LAST did not match independent payload");
            if (d.gzip_out_ready) {
                ++produced;
                ++provisional;
                completed_last=completed_last||d.gzip_out_last;
                provisional_lasts+=unsigned(d.gzip_out_last);
            }
        }
    }
    void check_receipts() {
        const bool actual_writer_req=bit(d.guard_req_valid & d.guard_req_ready,2);
        const bool verify_fire=d.verify_rsp_valid && d.verify_rsp_ready;
        if (d.feed_rsp_valid && d.feed_rsp_ready) {
            need(active>=0&&job().starts()&&verified_started&&!source_paid
                &&compressed==87&&issued==slices.size()&&issued==returned&&d.feed_rsp_status==0,
                "actual complete source receipt arrived without its full original compressed media path");
            source_paid=true;
            ++source_terminals;
        }
        if (d.gzip_rsp_valid && d.gzip_rsp_ready) {
            need(active>=0&&job().starts()&&verified_started&&!decoder_paid
                &&compressed==87&&produced==64&&d.gzip_rsp_status==(active==Crc ? bad_crc : 0),
                "actual sealed-source gzip receipt did not match its independent checksum/result");
            decoder_paid=true;
            ++gzip_terminals;
        }
        if (held_verified) need(d.verify_rsp_valid,"held genuine P48 record receipt withdrew VALID");
        need(actual_writer_req==(verify_fire && d.verify_rsp_status==success),
            "successful P48 retirement did not co-accept with exact genuine writer admission");
        if (d.verify_rsp_valid) {
            need(active>=0&&job().starts()&&verified_started&&!verified_paid&&source_paid&&decoder_paid
                &&d.verify_rsp_tag==job().tag&&d.verify_rsp_status==(active==Crc ? verify_gzip_fail : success)
                &&d.verify_rsp_source_valid&&d.verify_rsp_source_status==0&&d.verify_rsp_source_bytes==87
                &&bool(d.verify_rsp_source_prefix_corrected)==(active==Good)&&d.verify_rsp_gzip_valid
                &&d.verify_rsp_gzip_status==(active==Crc ? bad_crc : 0)&&d.verify_rsp_raw_error==0
                &&d.verify_rsp_staged_bytes==64&&unpack<64>(d.verify_rsp_record)==(active==Crc ? Beat{} : plain),
                "offered actual P48 verification/status/diagnostics/record not complete or independent");
            if (verify_fire) {
                verified_paid=true;
                ++verify_returns;
                verify_failures+=unsigned(active==Crc);
                true_joint_writes+=unsigned(actual_writer_req);
            }
        }
        held_verified=d.verify_rsp_valid&&!d.verify_rsp_ready;
        if (d.verify_cmd_valid) {
            need(active>=0&&job().starts()&&!verified_started
                &&d.verify_cmd_tag==job().tag&&d.verify_cmd_base==source&&d.verify_cmd_bytes==87
                &&d.verify_cmd_window_base==source_lo&&d.verify_cmd_window_end==source_hi,
                "local BAD_SCOPE unexpectedly offered the verifier or changed the accepted trusted source");
            if (d.verify_cmd_ready) {
                verified_started=true;
                ++verify_starts;
            }
        }
        if ((active==Good || active==Crc) && actual_owed(trailer_idx)
            && produced==64 && d.staged_last) {
            need(compressed==79 && !d.verify_rsp_valid && !d.rsp_valid
                && !bit(d.guard_req_valid,2) && !d.rsp_committed_bytes,
                "full provisional decoded stage caused early destination WRITE or receipt with real footer owed");
            ++footer_hold;
        }
        if (actual_owed(writer_idx)) {
            need(!d.rsp_valid && !d.rsp_committed_bytes && !bit(d.guard_rsp_valid,2)
                && !bit(d.guard_req_valid,3), "write admission incorrectly paid true uncompleted physical ACK");
            ++write_ack_hold;
        }
        if (held_receipt) need(d.rsp_valid,"held public typed result withdrew VALID");
        if (!d.rsp_valid) need(d.rsp_committed_bytes==0,"unqualified acknowledged write credit");
        if (active>=0) need(!d.cmd_ready,"new command surfaced before held prior verified store retirement");
        if (d.rsp_valid) {
            need(active>=0&&d.rsp_tag==job().tag,"public verified-store result lost actual original identity");
            need(verified_paid==job().starts() && (!job().writes() || f[writer_idx].guard_return)
                &&((job().starts() && issued==returned && returned==13)||(!job().starts()&&issued==0)),
                "actual result before the real verifier and required physical matched write terminal");
            need(d.rsp_status==job().status,"actual typed public verified-store status mismatch");
            need(bool(d.rsp_verify_valid)==job().starts()
                &&d.rsp_verify_status==(active==Crc ? verify_gzip_fail : success)
                &&bool(d.rsp_source_valid)==job().starts()&&d.rsp_source_status==0
                &&d.rsp_source_bytes==(job().starts() ? 87u : 0u)
                &&bool(d.rsp_source_prefix_corrected)==(active==Good)
                &&bool(d.rsp_gzip_valid)==job().starts()&&d.rsp_gzip_status==(active==Crc ? bad_crc : 0)
                &&d.rsp_raw_error==0&&d.rsp_staged_bytes==(job().starts() ? 64 : 0)
                &&d.rsp_committed_bytes==(active==Good ? 64 : 0),
                "held typed raw diagnostics/provisional stage/real write-ack credit mismatch");
            if (d.rsp_ready) {
                if (active==Good) { ++receipts_ok; good_receipt_paid=true; }
                if (active==Overlap) ++typed_bad_scope;
                if (active==Crc) ++typed_crc;
                if (active==FaultWrite) ++typed_write_error;
                active=-1;
                ++retired;
            } else {
                ++receipt_hold;
                next_offer_hold+=unsigned(d.cmd_valid);
            }
        }
        held_receipt=d.rsp_valid&&!d.rsp_ready;
        if (d.cmd_valid&&d.cmd_ready) {
            need(active<0&&admitted==retired&&admitted<unsigned(JobCount)
                &&owner[0]<0&&owner[1]<0&&physical[0]<0&&physical[1]<0,
                "actual replacement accepted before original transport/typed debts drained");
            const auto& next=jobs[admitted];
            need(d.cmd_tag==next.tag&&d.cmd_base==source&&d.cmd_bytes==87&&d.cmd_window_base==source_lo
                &&d.cmd_window_end==source_hi&&d.cmd_dst_addr==next.dst&&d.cmd_dst_window_base==next.lo
                &&d.cmd_dst_window_end==next.hi,"unexpected exact accepted host source/destination grant");
            active=int(admitted++);
            f={};
            issued=returned=compressed=produced=0;
            completed_last=verified_started=verified_paid=source_paid=decoder_paid=false;
        }
    }
    void tick() {
        need(cycles<cap,"global bounded model watchdog");
        d.clk=0;
        respond_phy();
        d.eval();
        if (!d.reset) {
            need(!d.rd_guard_protocol_fault&&!d.source_protocol_fault&&!d.verify_protocol_fault&&!d.store_protocol_fault
                &&!d.backend_guard_protocol_fault&&!d.phy_protocol_fault&&!d.refresh_overdue,
                "unexpected real production / shared guard / PHY diagnostics");
            check_guard();
            check_native();
            check_phy();
            check_source();
            check_receipts();
        }
        d.clk=1;
        d.eval();
        ++cycles;
    }
    void drive(JobId id) {
        const auto& j=jobs[id];
        d.cmd_valid=1;
        d.cmd_tag=j.tag;
        d.cmd_base=source;
        d.cmd_bytes=87;
        d.cmd_window_base=source_lo;
        d.cmd_window_end=source_hi;
        d.cmd_dst_addr=j.dst;
        d.cmd_dst_window_base=j.lo;
        d.cmd_dst_window_end=j.hi;
    }
    void begin(JobId id) {
        need(admitted==unsigned(id),"fixture command order changed");
        drive(id);
        until([&] {return admitted==unsigned(id)+1;},"actual host command did not accept");
        d.cmd_valid=0;
    }
    void collect(JobId id) {
        need(active==int(id)&&!d.rsp_ready,"fixture no typed result to hold");
        until([&] {return bool(d.rsp_valid);},jobs[id].name);
        for (unsigned i=0;i<hold_depth;++i) {
            need(d.rsp_valid&&!d.rsp_ready&&retired==unsigned(id),"true result was not held");
            tick();
        }
        for (unsigned i=0;i<slices.size();++i) {
            const auto& x=f[i];
            if (id==Overlap)
                need(!x.narrow&&!x.guard&&!x.native&&!x.phy,"local scope denial issued actual source/physical traffic");
            else
                need(x.narrow&&x.guard&&x.native&&x.phy&&x.phy_return&&x.native_return&&x.guard_return
                    && x.narrow_return,"accepted actual source leg failed to close");
        }
        const auto& w=f[writer_idx];
        if (jobs[id].writes())
            need(w.guard&&w.native&&w.phy&&w.phy_return&&w.native_return&&w.guard_return,
                "actual write receipt lacked owned modeled PHY completion");
        else need(!w.guard&&!w.native&&!w.phy,"a rejected record reached actual destination");
        d.rsp_ready=1;
        tick();
        need(retired==unsigned(id)+1&&active<0,"typed result did not accept");
        d.rsp_ready=0;
    }
    void release(unsigned i) {
        need(actual_owed(i)&&f[i].due==forever,"delay did not hold genuine original PHY token");
        f[i].due=cycles;
    }
    void hold_footer() {
        until([&] {return actual_owed(trailer_idx)&&produced==64&&d.staged_last;},
            "did not hold real isolated footer while all64 decoded bytes were genuinely staged");
        for (unsigned i=0;i<hold_depth;++i) tick();
        release(trailer_idx);
    }
    void hold_write() {
        d.rsp_ready=1; // If early result appears it would really transfer; oracle forbids it.
        until([&] {return actual_owed(writer_idx);},"actual eligible whole-beat WRITE did not reach PHY");
        for (unsigned i=0;i<hold_depth;++i) tick();
        d.rsp_ready=0;
        release(writer_idx);
    }
    void probe_good() {
        need(good_receipt_paid&&good_memory_committed&&good_memory==source_codes[1]
            && good_memory!=sentinel_code,"no absolute actual accepted success to authorize fixture readback");
        d.peer_req_valid=1;
        d.peer_req_beat=good_dst/64;
        d.peer_req_tag=probe_tag;
        until([&] {return f[peer_idx].guard;},"independent real p3 READ not accepted");
        d.peer_req_valid=0;
        until([&] {return bit(d.guard_rsp_valid,3);},"independent good read did not return");
        for (unsigned i=0;i<hold_depth;++i) tick();
        d.peer_rsp_ready=1;
        tick();
        need(f[peer_idx].guard_return && f[peer_idx].phy_return && f[peer_idx].native_return,
            "true independent readback guard and PHY debts did not close");
        d.peer_rsp_ready=0;
    }

public:
    void run() {
        verify_fixture();
        d.reset=1;
        d.cmd_valid=0; d.cmd_tag=0; d.cmd_base=0; d.cmd_bytes=0;
        d.cmd_window_base=0; d.cmd_window_end=0;
        d.cmd_dst_addr=0; d.cmd_dst_window_base=0; d.cmd_dst_window_end=0;
        d.rsp_ready=0;
        d.peer_req_valid=0; d.peer_req_beat=0; d.peer_req_tag=0; d.peer_rsp_ready=0;
        d.phy_cmd_ready=3;
        for (unsigned i=0;i<4;++i) tick();
        d.reset=0;

        begin(Overlap);
        collect(Overlap);
        begin(Crc);
        hold_footer();
        collect(Crc);
        begin(FaultWrite);
        hold_write();
        drive(Good); // Remain offered until the original real failed receipt accepts.
        collect(FaultWrite);
        need(admitted==Good&&!good_memory_committed&&!f[peer_idx].guard,
            "failed write granted modeled store credit or admitted a successor before result release");
        until([&] {return admitted==unsigned(Good)+1;},"queued good job did not accept");
        d.cmd_valid=0;
        hold_footer();
        hold_write();
        collect(Good);
        probe_good();
        for (unsigned i=0;i<5;++i) tick();

        need(admitted==JobCount&&retired==JobCount&&active<0&&!d.rsp_valid&&!d.reader_slot_busy
            &&receipts_ok==1&&typed_bad_scope==1&&typed_crc==1&&typed_write_error==1
            && verify_starts==3&&verify_returns==3&&verify_failures==1&&source_terminals==3&&gzip_terminals==3,
            "actual four public statuses or original verified/source/gzip receipts mismatch");
        need(narrow_reads==39&&narrow_returns==39&&guard_calls==std::array<unsigned,4>{20,19,2,1}
            &&guard_returns==guard_calls&&native_reads==40&&native_writes==2&&native_returns==42
            &&lane_reads==std::array<unsigned,2>{25,15}&&lane_writes==std::array<unsigned,2>{1,1}
            &&lane_returns==std::array<unsigned,2>{26,16},"genuine four-client/dual-channel transaction counts mismatch");
        need(source_bytes==261&&provisional==192&&provisional_lasts==3&&true_joint_writes==2
            &&media_write_failures==1&&modeled_commits==1&&native_corr==1&&raw_corr==1&&narrow_corr==1,
            "verified source prefix/codec/write/independent correction trace counts");
        need(footer_hold>=2*hold_depth&&write_ack_hold>=2*hold_depth&&receipt_hold>=unsigned(JobCount)*hold_depth
            &&next_offer_hold>=hold_depth&&peer_hold>=hold_depth,"bounded true held footer/ACK/public debt/readback not witnessed");
        d.final();
        std::cout<<"PASS de_gzip_readahead_store checks="<<checks<<" cycles="<<cycles
            <<" commands="<<admitted<<" receipts="<<retired<<" scope_rejected="<<typed_bad_scope
            <<" crc_rejected="<<typed_crc<<" write_failed="<<typed_write_error<<" success="<<receipts_ok
            <<" verify_starts="<<verify_starts<<" verify_returns="<<verify_returns<<" verify_fails="<<verify_failures
            <<" source_terminals="<<source_terminals<<" gzip_terminals="<<gzip_terminals
            <<" source_bytes="<<source_bytes<<" staged="<<provisional<<" staged_lasts="<<provisional_lasts
            <<" narrow_reads="<<narrow_reads<<" narrow_returns="<<narrow_returns
            <<" p0="<<guard_calls[0]<<" p1="<<guard_calls[1]<<" p2="<<guard_calls[2]<<" p3="<<guard_calls[3]
            <<" native_reads="<<native_reads<<" native_writes="<<native_writes<<" native_returns="<<native_returns
            <<" phy_reads="<<lane_reads[0]+lane_reads[1]<<" phy_writes="<<lane_writes[0]+lane_writes[1]
            <<" phy_returns="<<lane_returns[0]+lane_returns[1]<<" lane0="<<lane_returns[0]<<" lane1="<<lane_returns[1]
            <<" joint_writes="<<true_joint_writes<<" media_write_failures="<<media_write_failures
            <<" modeled_commits="<<modeled_commits<<" native_corrected="<<native_corr
            <<" guard_corrected="<<raw_corr<<" narrow_corrected="<<narrow_corr
            <<" footer_hold="<<footer_hold<<" write_ack_hold="<<write_ack_hold
            <<" receipt_hold="<<receipt_hold<<" next_offer_hold="<<next_offer_hold<<" peer_hold="<<peer_hold<<'\n';
    }
};
} // namespace

int main(int argc,char** argv) {
    Verilated::commandArgs(argc,argv);
    try {
        Sim sim;
        sim.run();
        return 0;
    } catch (const std::exception& e) {
        std::cerr<<"test_de_gzip_readahead_store: "<<e.what()<<'\n';
        return 1;
    }
}
