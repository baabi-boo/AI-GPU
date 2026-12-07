// SPDX-License-Identifier: Apache-2.0
//
// An independent stored-gzip fixture over the actual paired feeder, guard,
// PHY SECDED controller, and unchanged FLG=0 envelope/DEFLATE decoder.
#include "Vtb_de_gzip_readahead_record_top.h"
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
using Beat = std::array<Byte, 64>;
using Code = std::array<Byte, 72>;
using Frame = std::array<Byte, 87>;
constexpr Word source = 0x271, window_lo = 0x240, window_hi = 0x300, footer = 0x2c0;
constexpr unsigned first_beat = 9, middle_beat = 10, last_beat = 11;
constexpr unsigned read_tag = 0xd0, phy_read = 2, phy_write = 3;
constexpr unsigned ok = 0, source_fail = 1, gzip_fail = 2;
constexpr unsigned span_error = 1, read_error = 2, bad_length = 1, crc_error = 5, isize_error = 6;
constexpr unsigned forever = std::numeric_limits<unsigned>::max();
constexpr unsigned cap = 12000, wait_cap = 1400, hold_depth = 9;
constexpr unsigned older = 3, younger = 4, bad_payload = 11, trailer_slice = 12;
static_assert(source+15+64 == footer && source+87 == footer+8
    && source/64 == first_beat && (source+15)/64 == middle_beat && footer/64 == last_beat);

struct Slice {
    Word addr;
    unsigned bytes;
    unsigned beat() const { return addr / 64; }
};
constexpr std::array<Slice, 13> slices{{
    {0x271,1}, {0x272,2}, {0x274,4}, {0x278,8}, {0x280,8}, {0x288,8}, {0x290,8},
    {0x298,8}, {0x2a0,8}, {0x2a8,8}, {0x2b0,8}, {0x2b8,8}, {0x2c0,8},
}};
// Verified byte-for-byte against an independent host Hamming encoder below.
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
constexpr char badsizedata_hex[] =
    "deca1058400000016136ff440ad3986137fc450ad0996e37fd420bd0a66f34fd4308d1a6"
    "6c35fa4309dea76c32fb4009dfa46d32f84116dfa56a33f84e17dca5";
constexpr char badsizecode_hex[] =
    "f0ad198216100040808466e69f91c23466303d43bf480274a65b9be6af6881b4e91b4dfe"
    "9404215a295b8d7e21cde0fb149bcc3ed084fccdb4cd0c7e9045ef262a6d86bed305f7d2";

enum JobId { Span, Good, Crc, Isize, Media, Recovery, Dual, JobCount };
struct Job {
    const char* name;
    unsigned tag, status, source_status, gzip_status;
    unsigned input, output;
    bool corrected;
};
constexpr std::array<Job, JobCount> jobs{{
    {"true P47 BAD_SPAN",   0x36, source_fail, span_error, 0, 0, 0, false},
    {"true source held",   0x71, ok,          ok,         ok, 87, 64, true},
    {"readable CRC only",  0x9b, gzip_fail,   ok,         crc_error, 87, 64, false},
    {"readable ISIZE only",0x65, gzip_fail,   ok,         isize_error, 87, 64, false},
    {"real late media",    0xa3, source_fail, read_error, 0, 71, 56, false},
    {"true gzip held",     0x59, ok,          ok,         ok, 87, 64, false},
    {"both true failures", 0xea, source_fail, span_error, bad_length, 0, 0, false},
}};
struct Flight {
    bool narrow = false, guard = false, native = false, phy = false, phy_return = false;
    bool native_return = false, guard_return = false, narrow_return = false;
    unsigned slot = 2, tag = 0, guard_seq = 0, native_tag = 0, token = 0, due = forever;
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
    Vtb_de_gzip_readahead_record_top d;
    const Frame good = bytes<87>(frame_hex);
    const Beat plain = bytes<64>(plain_hex);
    const std::array<Beat,3> beats{{bytes<64>(b9data_hex), bytes<64>(b10data_hex), bytes<64>(b11data_hex)}};
    const std::array<Code,3> codes{{bytes<72>(b9code_hex), bytes<72>(b10code_hex), bytes<72>(b11code_hex)}};
    const Beat crc_data = bytes<64>(badcrcdata_hex), isize_data = bytes<64>(badsizedata_hex);
    const Code crc_code = bytes<72>(badcrccode_hex), isize_code = bytes<72>(badsizecode_hex);
    std::array<Flight,slices.size()> f{};
    std::array<int,2> owner{{-1,-1}}, phy{{-1,-1}};
    std::array<unsigned,2> lane_reads{}, lane_returns{};
    std::array<bool,2> held_child{};
    unsigned checks = 0, cycles = 0, admitted = 0, retired = 0;
    int active = -1;
    unsigned issued = 0, returned = 0, source_loaded = 0, input = 0, produced = 0, raw_input = 0, trailer = 0;
    bool feed_started = false, gzip_started = false, raw_started = false;
    bool feed_paid = false, gzip_paid = false, raw_paid = false, source_fault = false;
    bool stage_last_seen = false, held_receipt = false, held_feed = false, held_gzip = false;
    unsigned narrow_reads = 0, narrow_returns = 0, guard_reads = 0, guard_returns = 0;
    unsigned native_reads = 0, native_returns = 0, phy_writes = 0, media_errors = 0;
    unsigned native_corrected = 0, guard_corrected = 0, narrow_corrected = 0;
    unsigned source_starts = 0, gzip_starts = 0, raw_starts = 0;
    unsigned source_results = 0, gzip_results = 0, raw_results = 0;
    unsigned inputs = 0, raw_inputs = 0, trailers = 0, provisional = 0, provisional_lasts = 0;
    unsigned source_resets = 0, private_reset_for_job = 0, media_discards = 0, source_fails = 0;
    unsigned record_success = 0, gzip_fails = 0, receipt_hold = 0, next_command_hold = 0;
    unsigned read_ahead_hold = 0, trailer_hold = 0, media_drain_hold = 0;
    unsigned source_terminal_hold = 0, gzip_terminal_hold = 0, dual_codec_hold = 0;

    void need(bool good_condition, const char* why) {
        ++checks;
        if (!good_condition) throw std::runtime_error(std::string(why) + " at cycle " + std::to_string(cycles)
            + " (job=" + std::to_string(active) + " read=" + std::to_string(issued) + "/" + std::to_string(returned)
            + " gzip=" + std::to_string(input) + "/" + std::to_string(produced) + ")");
    }
    template <typename Predicate>
    unsigned pick(Predicate&& p, const char* absent) {
        unsigned i = unsigned(slices.size());
        for (unsigned k = 0; k < slices.size(); ++k) {
            if (!p(k)) continue;
            need(i == slices.size(), "ambiguous actual media identity");
            i = k;
        }
        need(i != slices.size(), absent);
        return i;
    }
    template <typename Predicate>
    void until(Predicate&& p, const char* why) {
        for (unsigned t = 0; t < wait_cap && !p(); ++t) tick();
        need(p(), why);
    }
    const Job& job() const { return jobs[unsigned(active)]; }
    Word window_end() const { return active == Span ? footer : active == Dual ? window_lo : window_hi; }
    bool physical_source() const { return active != Span && active != Dual; }
    bool error_at(unsigned i) const { return active == Media && i == bad_payload; }
    bool correction_at(unsigned i) const { return active == Good && i == younger; }
    bool actual_owed(unsigned i) const { return f[i].phy && !f[i].phy_return; }
    bool normal_envelope() const { return physical_source() && active != Media; }
    bool gzip_terminal_expected() const { return normal_envelope() || active == Dual; }
    Byte fixture_byte(unsigned i) const {
        Byte v = good.at(i);
        if (active == Crc && i == 82) v ^= 0x80;
        if (active == Isize && i == 86) v ^= 1;
        return v;
    }
    const Beat& backing(unsigned beat) const {
        if (beat == last_beat && active == Crc) return crc_data;
        if (beat == last_beat && active == Isize) return isize_data;
        return beats.at(beat-first_beat);
    }
    const Code& codeword(unsigned beat) const {
        if (beat == last_beat && active == Crc) return crc_code;
        if (beat == last_beat && active == Isize) return isize_code;
        return codes.at(beat-first_beat);
    }
    Quad narrow_payload(unsigned i) const {
        const auto& s = slices[i];
        Quad result = 0;
        for (unsigned k = 0; k < s.bytes; ++k)
            result |= Quad(backing(s.beat())[(s.addr+k)%64]) << (8*k);
        return result;
    }
    void verify_fixtures() {
        need(host_crc(plain) == 0x5810cadeu, "independent payload CRC32 mismatch");
        const std::array<Byte,15> start{{0x1f,0x8b,8,0,0,0,0,0,0,0xff,1,0x40,0,0xbf,0xff}};
        const std::array<Byte,8> end{{0xde,0xca,0x10,0x58,0x40,0,0,0}};
        for (unsigned i = 0; i < start.size(); ++i) need(good[i] == start[i], "stored member header mismatch");
        for (unsigned i = 0; i < plain.size(); ++i)
            need(plain[i] == Byte(73*i+0x29) && good[15+i] == plain[i], "independent 64-byte payload mismatch");
        for (unsigned i = 0; i < end.size(); ++i) need(good[79+i] == end[i], "independent CRC/ISIZE trailer mismatch");
        auto crc = beats[2], size = beats[2];
        crc[3] ^= 0x80;
        size[7] ^= 1;
        need(crc == crc_data && size == isize_data && independent_secded(crc) == crc_code
            && independent_secded(size) == isize_code, "checksum variants must be distinct valid SECDED data");
        for (unsigned i = 0; i < beats.size(); ++i) need(independent_secded(beats[i]) == codes[i], "bad independent media SECDED");
        for (unsigned i = 0; i < good.size(); ++i)
            need(good[i] == beats[(source+i)/64-first_beat][(source+i)%64], "sparse exact physical source overlay mismatch");
        Word cursor = source;
        for (const auto& s : slices) {
            need(s.addr == cursor && (s.addr & (s.bytes-1)) == 0 && s.beat() == (s.addr+s.bytes-1)/64,
                "independently declared accepted source slice exceeds the frame/beat");
            cursor += s.bytes;
        }
        need(cursor == source+87 && slices[bad_payload].addr-source == 71 && slices[trailer_slice].addr == footer,
            "actual split-source causal fixture boundaries changed");
    }
    void respond_phy() {
        d.phy_cpl_valid = 0;
        d.phy_cpl_error = 0;
        for (unsigned lane = 0; lane < 2; ++lane) {
            d.phy_cpl_token[lane] = 0;
            Code code{};
            if (phy[lane] >= 0) {
                const unsigned i = unsigned(phy[lane]);
                if (cycles >= f[i].due) {
                    d.phy_cpl_valid |= 1u << lane;
                    d.phy_cpl_token[lane] = f[i].token;
                    d.phy_cpl_error |= unsigned(error_at(i)) << lane;
                    code = codeword(slices[i].beat());
                    if (correction_at(i)) code[0] ^= Byte{4}; // selected data bit 0 in first 64-bit word
                }
            }
            pack(d.phy_cpl_rcode[lane], code);
        }
    }
    void check_guard() {
        for (unsigned slot = 0; slot < 2; ++slot) {
            if (bit(d.guard_req_valid, slot)) {
                need(owner[slot] >= 0, "raw full-beat READ offered outside an already accepted true fragment");
                const unsigned i = unsigned(owner[slot]);
                const auto& q = slices[i];
                need(!f[i].guard && d.guard_req_beat[slot] == q.beat()
                    && d.guard_req_op[slot] == 0 && d.guard_req_tag[slot] == read_tag
                    && d.guard_req_strobe[slot] == 0 && unpack<64>(d.guard_req_data[slot]) == Beat{},
                    "raw guard READ shape, count or authorized beat changed");
                if (bit(d.guard_req_ready, slot)) {
                    f[i].guard = true;
                    f[i].guard_seq = ++guard_reads;
                }
            }
            if (bit(d.guard_rsp_valid, slot)) {
                need(owner[slot] >= 0, "raw guard response without its actual original fragment slot");
                const unsigned i = unsigned(owner[slot]);
                const auto& q = slices[i];
                need(f[i].guard && f[i].native_return && !f[i].guard_return,
                    "raw guard response before physical native completion or duplicated");
                need(d.guard_rsp_op[slot] == 0 && d.guard_rsp_tag[slot] == read_tag
                    && bit(d.guard_rsp_error, slot) == error_at(i)
                    && bit(d.guard_rsp_corrected, slot) == correction_at(i)
                    && unpack<64>(d.guard_rsp_data[slot]) == (error_at(i) ? Beat{} : backing(q.beat())),
                    "actual full guard data/correction/media error disagree");
                if (bit(d.guard_rsp_ready, slot)) {
                    f[i].guard_return = true;
                    ++guard_returns;
                    guard_corrected += unsigned(correction_at(i));
                }
            }
        }
    }
    void check_native() {
        if (d.native_req_valid) {
            // Same-beat accepted guard entries may coexist. The unchanged
            // physical guard dispatches only the earlier actual admission.
            unsigned i = unsigned(slices.size());
            unsigned first = forever;
            for (unsigned k = 0; k < unsigned(slices.size()); ++k)
                if (f[k].guard && !f[k].native && slices[k].beat() == d.native_req_beat
                    && f[k].guard_seq < first) { i = k; first = f[k].guard_seq; }
            need(i != unsigned(slices.size()), "real native READ offer not associated with any admitted raw fragment");
            for (unsigned k = 0; k < unsigned(slices.size()); ++k)
                if (f[k].native && slices[k].beat() == d.native_req_beat)
                    need(f[k].native_return, "later same-beat real native offer passed an earlier outstanding result");
            need(!d.native_req_write && unpack<64>(d.native_req_data) == Beat{}, "read feeder unexpectedly offered a native WRITE");
            if (d.native_req_ready) {
                for (const auto& x : f)
                    need(!x.native || x.native_return || x.native_tag != d.native_req_tag, "aliased live native tags");
                f[i].native = true;
                f[i].native_tag = d.native_req_tag;
                ++native_reads;
            }
        }
        if (d.native_rsp_valid) {
            const unsigned i = pick([&](unsigned k) {
                return f[k].native && !f[k].native_return && f[k].native_tag == d.native_rsp_tag;
            }, "real native reply did not match a paid-by-PHY fragment tag");
            const auto& q = slices[i];
            need(f[i].phy_return && !d.native_rsp_write, "native response before matching physical completion");
            need(bool(d.native_rsp_error) == error_at(i) && bool(d.native_rsp_corrected) == correction_at(i)
                && unpack<64>(d.native_rsp_data) == (error_at(i) ? Beat{} : backing(q.beat())),
                "native correction/media/read data mismatch");
            if (d.native_rsp_ready) {
                f[i].native_return = true;
                ++native_returns;
                native_corrected += unsigned(correction_at(i));
            }
        }
    }
    void check_phy() {
        for (unsigned lane = 0; lane < 2; ++lane) {
            if (bit(d.phy_cmd_valid, lane)) {
                if (d.phy_cmd_op[lane] == phy_write && bit(d.phy_cmd_ready, lane)) ++phy_writes;
                need(d.phy_cmd_op[lane] != phy_write, "read feeder offered a physical WRITE");
                if (d.phy_cmd_op[lane] == phy_read) {
                    const unsigned beat = (((unsigned(d.phy_cmd_row[lane])*8
                        + d.phy_cmd_bank[lane])*64 + d.phy_cmd_col[lane])*2) + lane;
                    const unsigned i = pick([&](unsigned k) {
                        return f[k].native && !f[k].phy && slices[k].beat() == beat;
                    }, "physical READ offer not associated with accepted native address");
                    need(d.phy_cmd_bank[lane] == 0 && d.phy_cmd_row[lane] == 0
                        && d.phy_cmd_col[lane] == (beat >> 1) && unpack<72>(d.phy_cmd_wcode[lane]) == Code{},
                        "physical READ lane/address/code shape mismatch");
                    if (bit(d.phy_cmd_ready, lane)) {
                        need(phy[lane] < 0, "unexpected overlapping same-beat PHY command");
                        f[i].phy = true;
                        f[i].token = d.phy_cmd_token[lane];
                        const bool hold_this = (active == Good && i == older)
                            || (active == Media && i == bad_payload)
                            || (i == trailer_slice && active != Recovery);
                        f[i].due = hold_this ? forever : cycles + 4;
                        phy[lane] = int(i);
                        ++lane_reads[lane];
                    }
                }
            }
            if (bit(d.phy_cpl_valid & d.phy_cpl_ready, lane)) {
                need(phy[lane] >= 0, "physical completion accepted without original actual token");
                const unsigned i = unsigned(phy[lane]);
                need(f[i].phy && !f[i].phy_return && f[i].token == d.phy_cpl_token[lane]
                    && bit(d.phy_cpl_error, lane) == error_at(i),
                    "physical error was not the intended actual matching READ completion");
                f[i].phy_return = true;
                phy[lane] = -1;
                ++lane_returns[lane];
                media_errors += unsigned(error_at(i));
            }
        }
    }
    void check_streams() {
        if (feed_started) {
            need(d.accepted_bytes == input && d.serializer_bytes == source_loaded-input,
                "P47 accepted source bytes/serializer no longer match actual transfer ledger");
        }
        if (gzip_started) {
            need(d.staged_bytes == produced && bool(d.staged_last) == stage_last_seen,
                "private staging advanced without actual accepted gzip output");
        }
        const bool feed_byte = d.feed_out_valid && d.feed_out_ready;
        const bool gzip_byte = d.gzip_in_valid && d.gzip_in_ready;
        const bool raw_byte = d.raw_in_valid && d.raw_in_ready;
        need(feed_byte == gzip_byte, "old source byte did not cause actual gzip input acceptance");
        if (d.gzip_in_valid || d.feed_out_valid) {
            need(active >= 0 && feed_started && gzip_started && input < job().input
                && input < source_loaded && d.gzip_in_valid && d.feed_out_valid
                && d.gzip_in_data == fixture_byte(input) && d.feed_out_data == fixture_byte(input)
                && bool(d.feed_out_last) == (input == 86),
                "actual compressed byte wrong, unowned, failed-younger data, or premature LAST");
        }
        if (d.raw_in_valid)
            need(raw_started && d.gzip_in_valid && d.feed_out_valid && input >= 10 && input < 79
                && d.raw_in_data == fixture_byte(input), "real raw DEFLATE offer included a header/footer or wrong byte");
        if (raw_byte) {
            need(gzip_byte && raw_input+10 == input, "raw DEFLATE byte did not match actual frame-body handshake");
            ++raw_input;
            ++raw_inputs;
        }
        need(bool(d.gzip_trailer_fire) == (gzip_byte && input >= 79), "wrong actual member trailer partition");
        if (d.gzip_trailer_fire) {
            ++trailer;
            ++trailers;
        }
        if (gzip_byte) {
            if (input >= 10 && input < 79)
                need(raw_byte, "genuine frame-body acceptance was not an actual raw decoder transfer");
            ++input;
            ++inputs;
        }
        if (d.gzip_out_valid) {
            need(active >= 0 && gzip_started && raw_started && !gzip_paid && produced < job().output
                && d.gzip_out_data == plain.at(produced) && bool(d.gzip_out_last) == (produced == 63),
                "provisional actual gzip output incorrect, escaped source failure, or carried false LAST");
            if (d.gzip_out_ready) {
                ++produced;
                ++provisional;
                stage_last_seen = stage_last_seen || d.gzip_out_last;
                provisional_lasts += unsigned(d.gzip_out_last);
            }
        }
    }
    void check_source_reads() {
        const unsigned busy = unsigned(owner[0] >= 0) | (unsigned(owner[1] >= 0) << 1);
        const auto iq = d.child_req_valid & d.child_req_ready;
        const auto oq = d.child_rsp_valid & d.child_rsp_ready;
        const bool push = d.read_req_valid && d.read_req_ready;
        const bool pop = d.read_rsp_valid && d.read_rsp_ready;
        const bool err = pop && d.read_rsp_error && !source_fault;
        const bool drop = pop && source_fault;
        const bool load = pop && !source_fault && !d.read_rsp_error;
        need(d.reader_slot_busy == busy && d.desc_count == issued-returned && issued-returned <= 2
            && (iq != 0) == push && iq != 3 && (oq != 0) == pop && oq != 3,
            "actual narrow reader slot counts or true independent child handshakes");
        need(bool(d.load_fire) == load && bool(d.fail_fire) == err && bool(d.discard_fire) == drop,
            "real P47 load/fail/discard semantics differ from accepted ordered source response");
        if (source_fault || err)
            need(!d.read_req_valid && !d.child_req_valid, "actual new source offer after the observed ordered failure");
        if (d.read_req_valid)
            need(feed_started && physical_source() && issued < slices.size() && d.read_req_ready,
                "unexpected source fragment offer without a valid nonempty declared window/slot");
        for (unsigned slot = 0; slot < 2; ++slot) {
            if (held_child[slot])
                need(bit(d.child_rsp_valid, slot), "held actual narrow reader withdrew VALID");
            if (bit(d.child_rsp_valid, slot)) {
                need(owner[slot] >= 0, "actual narrow reader offered an unowned result");
                const unsigned i = unsigned(owner[slot]);
                need(f[i].guard_return && d.child_rsp_data[slot] == (error_at(i) ? 0 : narrow_payload(i))
                    && bit(d.child_rsp_corrected, slot) == correction_at(i)
                    && bit(d.child_rsp_error, slot) == error_at(i),
                    "actual frozen narrow result does not match independently modeled raw byte slice");
                if (active == Good && i == younger && actual_owed(older) && input == 7 && !d.feed_out_valid) {
                    need(f[i].phy_return && !bit(d.child_rsp_ready, slot) && !d.read_rsp_valid
                        && !d.rsp_valid && produced == 0,
                        "real younger exact physical/narrow data escaped ahead of the held older source fragment");
                    ++read_ahead_hold;
                }
            }
            held_child[slot] = bit(d.child_rsp_valid, slot) && !bit(d.child_rsp_ready, slot);
        }
        if (d.read_rsp_valid) {
            need(feed_started && returned < issued && returned < slices.size(), "actual ordered read response unowned");
            const unsigned i = returned, slot = f[i].slot;
            need(f[i].guard_return && !f[i].narrow_return && slot < 2 && owner[slot] == int(i)
                && bit(d.child_rsp_valid, slot) && d.read_rsp_tag == f[i].tag
                && d.read_rsp_data == (error_at(i) ? 0 : narrow_payload(i))
                && bool(d.read_rsp_error) == error_at(i) && bool(d.read_rsp_corrected) == correction_at(i),
                "real source fragment retired out of order or with wrong data/tag/checksum qualification");
            if (pop) {
                need(oq == (1u << slot), "actual earlier child did not own the accepted source fragment");
                if (load) {
                    need(source_loaded == input, "genuine good narrower response replaced an older unaccepted source byte");
                    source_loaded += slices[i].bytes;
                } else if (err) {
                    need(active == Media && i == bad_payload && f[trailer_slice].narrow
                        && actual_owed(trailer_slice) && input == 71 && produced == 56,
                        "did not witness real older error after actual output prefix with younger footer token still owed");
                    source_fault = true;
                } else {
                    need(drop && active == Media && i == trailer_slice && f[i].phy_return
                        && f[i].native_return && !d.feed_out_valid,
                        "later discarded footer was not a true already-admitted source debt");
                    ++media_discards;
                }
                f[i].narrow_return = true;
                owner[slot] = -1;
                ++returned;
                ++narrow_returns;
                narrow_corrected += unsigned(correction_at(i));
            }
        }
        if (push) {
            const unsigned i = issued, slot = iq == 1 ? 0 : 1;
            const auto& s = slices[i];
            need(!bit(busy, slot) && !f[i].narrow && d.read_req_addr == s.addr
                && (1u << d.read_req_size) == s.bytes && d.read_req_tag == slot
                && d.child_req_addr[slot] == s.addr && (1u << d.child_req_size[slot]) == s.bytes
                && Quad(s.addr)+s.bytes <= Quad(source)+87 && s.addr >= window_lo && s.addr+s.bytes <= window_end(),
                "actual greedy source address/size/slot outside independently known declared frame/whole-beat window");
            f[i].narrow = true;
            f[i].slot = slot;
            f[i].tag = d.read_req_tag;
            owner[slot] = int(i);
            ++issued;
            ++narrow_reads;
        }
    }
    void check_terminals() {
        const bool was_source_paid = feed_paid, was_gzip_paid = gzip_paid;
        if (held_feed) need(d.feed_rsp_valid, "genuine P47 held terminal withdrew");
        if (held_gzip) need(d.gzip_rsp_valid, "genuine gzip held terminal withdrew");
        if (d.raw_req_valid && d.raw_req_ready) {
            need(active >= 0 && physical_source() && gzip_started && !raw_started && input == 10
                && d.raw_req_input_bytes == 69 && d.raw_req_output_bytes == 64 && d.raw_req_codec == 2,
                "actual immutable raw decoder did not admit the exact stored-body length");
            raw_started = true;
            ++raw_starts;
        }
        if (d.raw_rsp_valid) {
            need(active >= 0 && normal_envelope() && raw_started && !raw_paid && d.raw_rsp_error == 0,
                "private incomplete source fabricated an actual raw terminal, or clean stored body failed");
            if (d.raw_rsp_ready) {
                need(input == 87 && raw_input == 69 && trailer == 8 && produced == 64,
                    "real raw body accepted terminal before the complete declared footer and actual outputs");
                raw_paid = true;
                ++raw_results;
            }
        }
        if (d.feed_rsp_valid) {
            need(active >= 0 && feed_started && !feed_paid && !d.feed_out_valid
                && issued == returned && issued == (physical_source() ? slices.size() : 0)
                && input == job().input && d.feed_rsp_tag == job().tag && d.feed_rsp_status == job().source_status
                && d.feed_rsp_bytes == input && bool(d.feed_rsp_prefix_corrected) == job().corrected,
                "actual P47 receipt lost original tag/totals or escaped true narrower debt drain");
            need(bool(d.feed_rsp_ready) == bool(d.source_terminal_allow), "source terminal permit did not bind actual READY");
            if (d.feed_rsp_ready) {
                feed_paid = true;
                ++source_results;
            } else if (active == Good && was_gzip_paid) {
                need(!d.rsp_valid && d.rsp_gzip_valid && !d.rsp_source_valid,
                    "public record escaped after gzip alone with genuine P47 terminal held");
                ++source_terminal_hold;
            }
        }
        if (d.gzip_rsp_valid) {
            const bool exact_decode = (normal_envelope() && raw_paid && input == 87 && produced == 64)
                || (active == Dual && !raw_started && !raw_paid && input == 0 && produced == 0);
            need(active >= 0 && gzip_terminal_expected() && gzip_started && exact_decode && !gzip_paid
                && d.gzip_rsp_status == job().gzip_status && d.gzip_raw_error == 0,
                "actual stored gzip receipt did not distinguish its exact bad footer or valid member");
            need(bool(d.gzip_rsp_ready) == bool(d.gzip_terminal_allow), "gzip terminal permit did not bind actual READY");
            if (d.gzip_rsp_ready) {
                gzip_paid = true;
                ++gzip_results;
            } else if (active == Recovery && was_source_paid) {
                need(!d.rsp_valid && d.rsp_source_valid && !d.rsp_gzip_valid,
                    "public record escaped after P47 alone with genuine gzip terminal held");
                ++gzip_terminal_hold;
            } else if (active == Dual && was_source_paid) {
                need(!d.rsp_valid && !d.private_codec_reset && d.rsp_source_valid && !d.rsp_gzip_valid
                    && !d.feed_rsp_valid && d.gzip_rsp_status == bad_length,
                    "source failure dropped an actual held BAD_LENGTH terminal or published before it accepted");
                ++dual_codec_hold;
            }
        }
        held_feed = d.feed_rsp_valid && !d.feed_rsp_ready;
        held_gzip = d.gzip_rsp_valid && !d.gzip_rsp_ready;
        if (d.private_codec_reset) {
            need(active >= 0 && !normal_envelope() && feed_paid && issued == returned && (active != Dual || gzip_paid)
                && !d.feed_rsp_valid && !d.gzip_rsp_valid && !d.raw_rsp_valid && !d.feed_out_valid
                && !d.gzip_out_valid && !d.reader_slot_busy && phy[0] < 0 && phy[1] < 0 && private_reset_for_job == 0,
                "actual private decoder reset preceded original real source drain, or repeated unexpectedly");
            ++private_reset_for_job;
            ++source_resets;
        }
        // All externally visible record bits are suppressed even before a
        // public VALID, independently of whether 64 provisional bytes exist.
        if (!d.rsp_valid || d.rsp_status != ok)
            need(unpack<64>(d.rsp_record) == Beat{}, "provisional or failed record data leaked");
        if (held_receipt) need(d.rsp_valid, "held typed sealed result withdrew VALID");
        if (active >= 0) need(!d.cmd_ready, "new frame overtook actual current typed retirement");
        if (d.rsp_valid) {
            need(active >= 0 && feed_paid && gzip_paid == gzip_terminal_expected()
                && !d.feed_rsp_valid && !d.gzip_rsp_valid && !d.gzip_out_valid && !d.gzip_in_valid
                && issued == returned && private_reset_for_job == unsigned(!normal_envelope())
                && d.rsp_status == job().status && d.rsp_tag == job().tag,
                "typed result emitted without both required genuine receipts or source-failure cleanup");
            need(d.rsp_source_valid && d.rsp_source_status == job().source_status && d.rsp_source_bytes == job().input
                && bool(d.rsp_source_prefix_corrected) == job().corrected
                && bool(d.rsp_gzip_valid) == gzip_terminal_expected() && d.rsp_gzip_status == job().gzip_status
                && d.rsp_gzip_raw_error == 0 && d.rsp_staged_bytes == job().output,
                "held typed original source/gzip diagnostics, provisional count, or credit incorrect");
            const bool success = job().status == ok;
            need(unpack<64>(d.rsp_record) == (success ? plain : Beat{}), "public verified 64-byte record did not match exact payload");
            if (d.rsp_ready) {
                record_success += unsigned(success);
                gzip_fails += unsigned(d.rsp_status == gzip_fail);
                source_fails += unsigned(d.rsp_status == source_fail);
                ++retired;
                active = -1;
            } else {
                ++receipt_hold;
                if (d.cmd_valid) ++next_command_hold;
            }
        } else need(d.rsp_staged_bytes == 0, "provisional byte-count leaked as a premature receipt");
        held_receipt = d.rsp_valid && !d.rsp_ready;

        const bool cmd = d.cmd_valid && d.cmd_ready;
        const bool source_cmd = d.feed_cmd_valid && d.feed_cmd_ready;
        const bool codec_cmd = d.gzip_req_valid && d.gzip_req_ready;
        need(cmd == source_cmd && cmd == codec_cmd, "public frame admission not simultaneous true source+gzip requests");
        if (cmd) {
            need(active < 0 && admitted == retired && admitted < unsigned(JobCount)
                && owner[0] < 0 && owner[1] < 0 && phy[0] < 0 && phy[1] < 0,
                "new frame accepted before old concrete order/physical ledger cleared");
            const Word end = admitted == Span ? footer : admitted == Dual ? window_lo : window_hi;
            const unsigned length = admitted == Dual ? 0 : 87;
            need(d.cmd_base == source && d.cmd_bytes == length && d.cmd_tag == jobs[admitted].tag
                && d.cmd_window_base == window_lo && d.cmd_window_end == end
                && d.feed_cmd_base == source && d.feed_cmd_bytes == length
                && d.feed_cmd_tag == jobs[admitted].tag && d.feed_cmd_window_base == window_lo
                && d.feed_cmd_window_end == end && d.gzip_req_input_bytes == length && d.gzip_req_output_bytes == 64,
                "source/codec real accepted command arguments differ from independent fixture");
            f = {};
            active = int(admitted++);
            issued = returned = source_loaded = input = produced = raw_input = trailer = 0;
            raw_started = feed_paid = gzip_paid = raw_paid = source_fault = stage_last_seen = false;
            private_reset_for_job = 0;
            feed_started = gzip_started = true;
            ++source_starts;
            ++gzip_starts;
        }
    }
    void tick() {
        need(cycles < cap, "global cycle watchdog");
        d.clk = 0;
        respond_phy();
        d.eval();
        if (!d.reset) {
            need(!d.protocol_fault && !d.source_protocol_fault && !d.guard_protocol_fault
                && !d.backend_guard_protocol_fault && !d.phy_protocol_fault && !d.refresh_overdue,
                "unexpected independent protocol/refresh diagnostic");
            check_guard();
            check_native();
            check_phy();
            check_streams();
            if (active >= 0) {
                if ((active == Good || active == Crc || active == Isize)
                    && actual_owed(trailer_slice) && d.staged_last && produced == 64) {
                    need(input == 79 && !d.rsp_valid,
                        "held physical footer did not fence a real staged full record");
                    ++trailer_hold;
                }
                if (active == Media && source_fault && actual_owed(trailer_slice)) {
                    need(!d.feed_rsp_valid && !d.gzip_rsp_valid && !d.rsp_valid && !d.private_codec_reset
                        && !d.feed_out_valid && !d.gzip_out_valid && input == 71 && produced == 56,
                        "source failure completed or reset codec before actual younger physical debt");
                    ++media_drain_hold;
                }
            }
            check_source_reads();
            check_terminals();
        }
        d.clk = 1;
        d.eval();
        ++cycles;
    }
    void drive(JobId id) {
        d.cmd_valid = 1;
        d.cmd_tag = jobs[id].tag;
        d.cmd_base = source;
        d.cmd_bytes = id == Dual ? 0 : 87;
        d.cmd_window_base = window_lo;
        d.cmd_window_end = id == Span ? footer : id == Dual ? window_lo : window_hi;
    }
    void begin(JobId id) {
        need(admitted == unsigned(id), "fixture command order mismatch");
        drive(id);
        until([&] { return admitted == unsigned(id)+1; }, "actual outer frame did not accept");
        d.cmd_valid = 0;
    }
    void collect(JobId id) {
        need(active == int(id) && !d.rsp_ready, "fixture did not own intended typed response");
        until([&] { return bool(d.rsp_valid); }, jobs[id].name);
        for (unsigned i = 0; i < hold_depth; ++i) {
            need(d.rsp_valid && !d.rsp_ready && retired == unsigned(id), "typed response not genuinely held");
            tick();
        }
        for (const auto& x : f) {
            if (id == Span || id == Dual)
                need(!x.narrow && !x.guard && !x.native && !x.phy, "bad child span reached the real source transport");
            else
                need(x.narrow && x.guard && x.native && x.phy && x.phy_return && x.native_return
                    && x.guard_return && x.narrow_return, "an accepted genuine source transport leg remained unpaid");
        }
        d.rsp_ready = 1;
        tick();
        need(retired == unsigned(id)+1 && active < 0, "true held frame result did not accept");
        d.rsp_ready = 0;
    }
    void release(unsigned i) {
        need(actual_owed(i) && f[i].due == forever, "test did not hold the genuine physical read token");
        f[i].due = cycles;
    }
    void hold_footer() {
        until([&] { return actual_owed(trailer_slice) && produced == 64 && d.staged_last; },
            "full actual 64-byte stage did not form while its separate true CRC/ISIZE PHY token was held");
        for (unsigned i = 0; i < hold_depth; ++i) tick();
        release(trailer_slice);
    }

public:
    void run() {
        verify_fixtures();
        d.reset = 1;
        d.cmd_valid = 0;
        d.cmd_tag = 0;
        d.cmd_base = 0;
        d.cmd_bytes = 0;
        d.cmd_window_base = 0;
        d.cmd_window_end = 0;
        d.source_terminal_allow = 1;
        d.gzip_terminal_allow = 1;
        d.rsp_ready = 0;
        d.phy_cmd_ready = 3;
        for (unsigned i = 0; i < 4; ++i) tick();
        d.reset = 0;

        begin(Span);
        collect(Span);

        d.source_terminal_allow = 0;
        begin(Good);
        until([&] { return read_ahead_hold == hold_depth; },
            "later real corrected read not independently ready while actual older cross-lane token held");
        release(older);
        hold_footer();
        until([&] { return source_terminal_hold == hold_depth; },
            "real gzip did not complete while genuine P47 receipt stayed held");
        d.source_terminal_allow = 1;
        drive(Crc);
        collect(Good);
        need(admitted == unsigned(Crc), "new frame accepted on genuine prior receipt edge");
        until([&] { return admitted == unsigned(Crc)+1; }, "queued next frame did not start");
        d.cmd_valid = 0;
        hold_footer();
        collect(Crc);

        begin(Isize);
        hold_footer();
        collect(Isize);

        begin(Media);
        until([&] { return actual_owed(bad_payload) && actual_owed(trailer_slice) && input == 71 && produced == 56; },
            "real late faulty payload/young footer tokens and actual 71/56 decoder prefix not all witnessed");
        release(bad_payload);
        until([&] { return media_drain_hold == hold_depth; }, "true P47 source abort did not wait for younger modeled PHY debt");
        release(trailer_slice);
        collect(Media);

        d.gzip_terminal_allow = 0;
        begin(Recovery);
        until([&] { return gzip_terminal_hold == hold_depth; },
            "clean recovery did not accept P47 independently before its real gzip receipt");
        d.gzip_terminal_allow = 1;
        collect(Recovery);

        d.gzip_terminal_allow = 0;
        begin(Dual);
        until([&] { return dual_codec_hold == hold_depth; },
            "actual offered BAD_LENGTH did not remain owed after accepted real BAD_SPAN");
        d.gzip_terminal_allow = 1;
        collect(Dual);
        for (unsigned i = 0; i < 5; ++i) tick();

        need(admitted == JobCount && retired == JobCount && active < 0 && !d.rsp_valid
            && !d.reader_slot_busy && !d.desc_count, "owned records/source did not fully quiesce");
        need(source_starts == 7 && source_results == 7 && gzip_starts == 7 && gzip_results == 5
            && raw_starts == 5 && raw_results == 4 && source_resets == 3
            && source_fails == 3 && gzip_fails == 2 && record_success == 2,
            "actual paired launch/terminal/private codec reset totals mismatch");
        need(narrow_reads == 65 && narrow_returns == 65 && guard_reads == 65 && guard_returns == 65
            && native_reads == 65 && native_returns == 65 && lane_reads == std::array<unsigned,2>{40,25}
            && lane_returns == lane_reads && phy_writes == 0 && media_errors == 1 && media_discards == 1
            && native_corrected == 1 && guard_corrected == 1 && narrow_corrected == 1,
            "actual authorized source/narrow/native/PHY totals mismatch");
        need(inputs == 419 && raw_inputs == 337 && trailers == 32
            && provisional == 312 && provisional_lasts == 4,
            "actual provisional output or separately-accounted gzip/frame bytes mismatch");
        need(read_ahead_hold == hold_depth && trailer_hold >= 3*hold_depth
            && media_drain_hold == hold_depth && source_terminal_hold == hold_depth
            && gzip_terminal_hold == hold_depth && dual_codec_hold == hold_depth && receipt_hold >= unsigned(JobCount)*hold_depth
            && next_command_hold >= hold_depth, "independent source, decoder or true held-public record witness missing");
        d.final();
        std::cout << "PASS de_gzip_readahead_record checks=" << checks << " cycles=" << cycles
            << " frames=" << admitted << " receipts=" << retired << " records=" << record_success
            << " source_starts=" << source_starts << " source_results=" << source_results
            << " gzip_starts=" << gzip_starts << " gzip_results=" << gzip_results
            << " raw_starts=" << raw_starts << " raw_results=" << raw_results
            << " inputs=" << inputs << " raw_inputs=" << raw_inputs << " trailers=" << trailers
            << " provisional=" << provisional << " provisional_lasts=" << provisional_lasts
            << " narrow_reads=" << narrow_reads << " narrow_returns=" << narrow_returns
            << " guard_reads=" << guard_reads << " guard_returns=" << guard_returns
            << " native_reads=" << native_reads << " native_returns=" << native_returns
            << " phy_reads=" << lane_reads[0]+lane_reads[1] << " phy_returns=" << lane_returns[0]+lane_returns[1]
            << " lane0=" << lane_reads[0] << " lane1=" << lane_reads[1] << " phy_writes=" << phy_writes
            << " native_corrected=" << native_corrected << " guard_corrected=" << guard_corrected
            << " narrow_corrected=" << narrow_corrected << " media_errors=" << media_errors
            << " media_discards=" << media_discards << " source_fails=" << source_fails
            << " gzip_fails=" << gzip_fails << " private_resets=" << source_resets
            << " read_ahead_hold=" << read_ahead_hold << " trailer_hold=" << trailer_hold
            << " media_drain_hold=" << media_drain_hold << " source_terminal_hold=" << source_terminal_hold
            << " gzip_terminal_hold=" << gzip_terminal_hold << " receipt_hold=" << receipt_hold
            << " next_command_hold=" << next_command_hold << " dual_codec_hold=" << dual_codec_hold << '\n';
    }
};
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        Sim sim;
        sim.run();
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "test_de_gzip_readahead_record: " << e.what() << '\n';
        return 1;
    }
}
