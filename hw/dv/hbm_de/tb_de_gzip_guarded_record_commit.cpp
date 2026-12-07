// SPDX-License-Identifier: Apache-2.0
//
// Real gzip -> staged64 -> shared guarded WRITE, with readback only from the
// actual encoded WRITE bytes stored on a clean matched modeled physical ACK.
#include "Vtb_de_gzip_guarded_record_commit_top.h"
#include <verilated.h>

#include <array>
#include <cstdint>
#include <iostream>
#include <limits>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using Byte = std::uint8_t;
using Word = std::uint32_t;
using Beat = std::array<Byte, 64>;
using Code = std::array<Byte, 72>;
using Frame = std::array<Byte, 87>;
constexpr Word source = 0x271, source_lo = 0x240, source_hi = 0x300;
constexpr Word trailer_addr = 0x2c0, good_dst = 0x500, bad_write_dst = 0x540;
constexpr unsigned read_tag = 0xd0, peer_tag = 0xc7;
constexpr unsigned read_op = 0, write_op = 1, phy_read = 2, phy_write = 3;
constexpr unsigned ok = 0, short_frame = 1, bad_source = 2, bad_dst = 3;
constexpr unsigned gzip_error = 4, media_read_error = 5, media_write_error = 6;
constexpr unsigned gzip_bad_crc = 5, gzip_bad_size = 6;
constexpr unsigned cap = 16000, wait_cap = 2200, hold_clocks = 8;
constexpr unsigned withheld = std::numeric_limits<unsigned>::max();

struct Slice { Word addr; unsigned log2; };
constexpr std::array<Slice, 13> slices{{
    {0x271, 0}, {0x272, 1}, {0x274, 2}, {0x278, 3},
    {0x280, 3}, {0x288, 3}, {0x290, 3}, {0x298, 3},
    {0x2a0, 3}, {0x2a8, 3}, {0x2b0, 3}, {0x2b8, 3}, {0x2c0, 3},
}};
static_assert(source + 10 + 5 + 64 == trailer_addr);
static_assert(source + 87 == trailer_addr + 8);

// Low byte first, with independent Hamming-position parities. CRC/ISIZE
// variants are separately valid SECDED words, not transport error injections.
constexpr char frame_hex[] =
    "1f8b08000000000000ff014000bfff2972bb044d96df2871ba034c95de2770b9024b94dd"
    "266fb8014a93dc256eb7004992db246db6ff4891da236cb5fe4790d9226bb4fd468fd821"
    "6ab3fc458ed720deca105840000000";
constexpr char plain_hex[] =
    "2972bb044d96df2871ba034c95de2770b9024b94dd266fb8014a93dc256eb7004992db24"
    "6db6ff4891da236cb5fe4790d9226bb4fd468fd8216ab3fc458ed720";
constexpr char record_hex[] =
    "cf226e174193e537940627778053a5f789384cab600965b7c91b5c06a069927789db2d00"
    "c4a4721b499bed3f2486297b045badff11c8c42d648d6dbfd123ec0e226d967f91e3b590";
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
constexpr char sentinel_hex[] =
    "9aa5b0bbc6d1dce7f2fd08131e29343f4a55606b76818c97a2adb8c3ced9e4effa05101b"
    "26313c47525d68737e89949faab5c0cbd6e1ecf7020d18232e39444f";
constexpr char sentinelCode_hex[] =
    "53591476ae7134f7f3105f1f6184470acd9fd0d40a6c9a5d2063cb915a15f7b073367977"
    "595f00e286490ccfa319550b6d9c5f22e5cf525a1678b275387b7b10d00163884b0e51a7";

unsigned digit(char c) {
    if (c >= '0' && c <= '9') return unsigned(c - '0');
    if (c >= 'a' && c <= 'f') return unsigned(c - 'a' + 10);
    throw std::runtime_error("invalid literal hex");
}
template <std::size_t N, std::size_t M>
std::array<Byte, N> bytes(const char (&hex)[M]) {
    static_assert(M == 2 * N + 1);
    std::array<Byte, N> data{};
    for (unsigned i = 0; i < N; ++i) data[i] = Byte(16 * digit(hex[2*i]) + digit(hex[2*i+1]));
    return data;
}
template <std::size_t N, typename Wide>
std::array<Byte, N> unpack(const Wide& value) {
    std::array<Byte, N> data{};
    for (unsigned i = 0; i < N; ++i) data[i] = Byte(value[i/4] >> (8*(i%4)));
    return data;
}
template <std::size_t N, typename Wide>
void pack(Wide& value, const std::array<Byte, N>& data) {
    static_assert(N % 4 == 0);
    for (unsigned i = 0; i < N / 4; ++i) {
        Word w = 0;
        for (unsigned b = 0; b < 4; ++b) w |= Word(data[4*i+b]) << (8*b);
        value[i] = w;
    }
}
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

struct Job {
    enum Kind { Short, Span, Overlap, Crc, Isize, ReadError, WriteError, Good } kind;
    const char* name;
    unsigned tag, input, status;
    Word src_end, dst, dst_lo, dst_end;

    bool reads() const { return kind >= Crc; }
    bool writes() const { return kind == WriteError || kind == Good; }
    bool gzip_result() const { return reads() && kind != ReadError; }
    unsigned nested_status() const { return kind == Crc ? gzip_bad_crc : kind == Isize ? gzip_bad_size : ok; }
};
constexpr std::array<Job, 8> jobs{{
    {Job::Short, "short-length", 0x22, 19, short_frame, source_hi, good_dst, good_dst, 0x580},
    {Job::Span, "short-window", 0x37, 87, bad_source, trailer_addr, good_dst, good_dst, 0x580},
    {Job::Overlap, "source-window-overlap", 0x41, 87, bad_dst, 0x340, 0x300, 0x300, 0x340},
    {Job::Crc, "readable-crc", 0x9b, 87, gzip_error, source_hi, good_dst, good_dst, 0x580},
    {Job::Isize, "readable-isize", 0x65, 87, gzip_error, source_hi, good_dst, good_dst, 0x580},
    {Job::ReadError, "true-tail-read-error", 0xa3, 87, media_read_error, source_hi, good_dst, good_dst, 0x580},
    {Job::WriteError, "true-write-error", 0xe4, 87, media_write_error, source_hi, bad_write_dst, good_dst, 0x580},
    {Job::Good, "clean-reuse", 0x59, 87, ok, source_hi, good_dst, good_dst, 0x580},
}};

struct Flight {
    unsigned client, beat, local_tag, ordinal;
    bool write, error;
    bool native = false, cas = false, paid = false, native_done = false;
    unsigned native_tag = 0, phy_token = 0, due = withheld;
    Code code{};
};
struct Progress {
    unsigned cmd = 0, results = 0, bytes_req = 0, bytes_rsp = 0;
    unsigned p0 = 0, p0_rsp = 0, p1 = 0, p1_rsp = 0, gzip_start = 0, gzip_input = 0, gzip_result = 0;
    unsigned staged = 0, stage_last = 0, trailer_acks = 0, write_acks = 0, private_resets = 0;
    bool gzip_ok = false, byte_error = false, receipt_held = false;
};
struct Totals {
    unsigned commands = 0, results = 0, queued = 0, gzip_starts = 0, gzip_input = 0, gzip_results = 0;
    unsigned source_bytes = 0, source_last = 0, byte_req = 0, byte_rsp = 0, private_resets = 0;
    unsigned native_req = 0, native_rsp = 0, phy_rd = 0, phy_wr = 0, phy_rsp = 0;
    unsigned phy_read_error = 0, phy_write_error = 0, committed = 0, trailer_acks = 0;
    unsigned trailer_hold = 0, write_hold = 0, receipt_hold = 0, peer_hold = 0, peer_req = 0, peer_rsp = 0;
    std::array<unsigned, 2> lane{};
    std::array<unsigned, 3> req{}, rsp{};
    std::array<unsigned, 8> status{};
};

class Bench {
    VerilatedContext context;
    Vtb_de_gzip_guarded_record_commit_top d{&context};
    const Beat plain = bytes<64>(plain_hex);
    const Frame frame = bytes<87>(frame_hex);
    const std::array<Beat, 3> good_beats{bytes<64>(b9data_hex), bytes<64>(b10data_hex), bytes<64>(b11data_hex)};
    const std::array<Code, 3> good_codes{bytes<72>(b9code_hex), bytes<72>(b10code_hex), bytes<72>(b11code_hex)};
    const Beat crc_bad = bytes<64>(badcrcdata_hex), isize_bad = bytes<64>(badsizedata_hex);
    const Code crc_code = bytes<72>(badcrccode_hex), isize_code = bytes<72>(badsizecode_hex);
    const Code record = bytes<72>(record_hex);
    Code backing = bytes<72>(sentinelCode_hex);
    std::optional<Flight> flight;
    const Job* current = nullptr;
    Progress p;
    Totals total;
    unsigned checks = 0, cycles = 0;
    bool peer_live = false, peer_held = false, good_receipt_accepted = false;

    void check(bool ok_check, const char* message) {
        ++checks;
        if (!ok_check)
            throw std::runtime_error(std::string(current ? current->name : "idle/peer") +
                                     ": " + message + " at cycle " + std::to_string(cycles));
    }
    void qualify_fixture() {
        check(host_crc(plain) == 0x5810cadeu, "independent CRC of each real payload byte");
        for (unsigned i = 0; i < 64; ++i) {
            check(plain[i] == Byte(73*i + 0x29), "literal output differs from independent formula");
            check(frame[15+i] == plain[i], "literal stored DEFLATE differs from output oracle");
        }
        check(frame[0] == 0x1f && frame[1] == 0x8b && frame[2] == 8 && frame[3] == 0 &&
              frame[10] == 1 && frame[11] == 64 && frame[12] == 0 &&
              frame[13] == 0xbf && frame[14] == 0xff, "fixed header/stored fixture bits");
        check(std::array<Byte, 8>{frame[79], frame[80], frame[81], frame[82], frame[83],
                frame[84], frame[85], frame[86]} == std::array<Byte, 8>{0xde,0xca,0x10,0x58,64,0,0,0},
              "literal CRC/ISIZE little endian trailer");
        for (unsigned b = 0; b < 3; ++b) {
            const Word first = (9 + b) * 64;
            for (unsigned i = 0; i < 64; ++i) {
                const Word a = first + i;
                const auto expected = a >= source && a < source + frame.size() ? frame[a-source] :
                    Byte((a * 73 + (a >> 2) + 0x6d) ^ ((a >> 6) * 3 + 0x25));
                check(good_beats[b][i] == expected, "fixed whole source beat/sentinel byte");
            }
            check(independent_secded(good_beats[b]) == good_codes[b], "independent complete source codeword");
        }
        auto crc = good_beats[2], isize = good_beats[2];
        crc[3] ^= 0x80;
        isize[7] ^= 1;
        check(crc == crc_bad && isize == isize_bad && independent_secded(crc) == crc_code &&
              independent_secded(isize) == isize_code, "exact separate readable trailer mutations and complete codewords");
        check(independent_secded(plain) == record && backing == independent_secded(bytes<64>(sentinel_hex)) &&
              backing != record, "record codeword and different initial backing");
        Word next = source;
        for (const auto& s : slices) {
            const unsigned len = 1u << s.log2;
            check(s.addr == next && !(s.addr & (len - 1)) &&
                  (s.addr >> 6) == ((s.addr + len - 1) >> 6), "literal byte-reader geometry");
            next += len;
        }
        check(next == source + frame.size() && slices.back().addr == trailer_addr,
              "literal exhaustive byte slices");
    }

    Byte expected_input(unsigned offset) const {
        Byte b = frame.at(offset);
        if (current->kind == Job::Crc && offset == 82) b ^= 0x80;
        if (current->kind == Job::Isize && offset == 86) b ^= 1;
        return b;
    }
    Beat source_beat(unsigned beat) const {
        if (beat == 11 && current->kind == Job::Crc) return crc_bad;
        if (beat == 11 && current->kind == Job::Isize) return isize_bad;
        return good_beats.at(beat - 9);
    }
    Code source_code(unsigned beat) const {
        if (beat == 11 && current->kind == Job::Crc) return crc_code;
        if (beat == 11 && current->kind == Job::Isize) return isize_code;
        return good_codes.at(beat - 9);
    }
    void drive_command(const Job& owner) {
        d.cmd_tag = owner.tag;
        d.cmd_source_base = source;
        d.cmd_source_window_base = source_lo;
        d.cmd_source_window_end = owner.src_end;
        d.cmd_input_bytes = owner.input;
        d.cmd_dst_addr = owner.dst;
        d.cmd_dst_window_base = owner.dst_lo;
        d.cmd_dst_window_end = owner.dst_end;
        d.cmd_valid = 1;
    }
    void drive_phy() {
        d.phy_cmd_ready = 3;
        d.phy_cpl_valid = d.phy_cpl_error = 0;
        for (unsigned lane = 0; lane < 2; ++lane) {
            d.phy_cpl_token[lane] = 0;
            pack(d.phy_cpl_rcode[lane], Code{});
        }
        if (flight && flight->cas && !flight->paid && flight->due <= cycles) {
            const auto& f = *flight;
            const unsigned lane = f.beat & 1;
            d.phy_cpl_valid = 1u << lane;
            if (f.error) d.phy_cpl_error = 1u << lane;
            d.phy_cpl_token[lane] = f.phy_token;
            if (!f.write) pack(d.phy_cpl_rcode[lane], f.code);
        }
    }
    void observe_outer() {
        if (p.receipt_held) check(d.rsp_valid, "held typed outer receipt disappeared");
        if (current && p.cmd && !p.results)
            check(!d.cmd_ready, "new job admitted before prior typed transfer");
        if (!d.rsp_valid) return;
        check(current && p.cmd == 1 && !p.results && !flight && !d.read_pending && !d.gzip_rsp_valid &&
              p.gzip_result == unsigned(current->gzip_result()) && p.p1_rsp == unsigned(current->writes()) &&
              p.write_acks == unsigned(current->writes()),
              "outer receipt before real gzip or actual physical/result debt closed");
        check(d.rsp_tag == current->tag && d.rsp_status == current->status &&
              bool(d.rsp_gzip_valid) == current->gzip_result() && d.rsp_gzip_status == current->nested_status() &&
              d.rsp_raw_error == 0 && d.rsp_staged_bytes == (current->reads() ? 64u : 0u) &&
              d.rsp_committed_bytes == (current->kind == Job::Good ? 64u : 0u) && !d.rsp_source_corrected,
              "typed record/CRC/ISIZE/ACK credit receipt fields");
        p.receipt_held = !d.rsp_ready;
        if (p.receipt_held) { ++total.receipt_hold; return; }
        ++p.results;
        ++total.results;
        ++total.status[d.rsp_status];
        if (current->kind == Job::Good) good_receipt_accepted = true;
    }
    void observe_return_native() {
        if (!d.native_rsp_valid) return;
        check(flight && flight->native && flight->cas && flight->paid && !flight->native_done,
              "native return before true matching PHY completion or duplicate");
        auto& f = *flight;
        const auto expected = f.error || f.write ? Beat{} : f.client == 0 ? source_beat(f.beat) : plain;
        check(d.native_rsp_write == f.write && d.native_rsp_tag == f.native_tag &&
              bool(d.native_rsp_error) == f.error && !d.native_rsp_corrected &&
              unpack<64>(d.native_rsp_data) == expected, "native returned wrong debt/data/type or status");
        if (d.native_rsp_ready) { f.native_done = true; ++total.native_rsp; }
    }
    void observe_return_guard() {
        const unsigned accepted = d.guard_rsp_valid & d.guard_rsp_ready;
        check(bool(d.read_terminal_fire) == bool(accepted & 1) &&
              bool(d.write_owned_terminal) == bool(accepted & 2), "true absorbed guard terminal monitor mismatch");
        for (unsigned c = 0; c < 3; ++c) {
            const unsigned mask = 1u << c;
            if (!(d.guard_rsp_valid & mask)) continue;
            check(flight && flight->client == c && flight->native_done, "guard returned early, foreign or twice");
            const auto& f = *flight;
            const auto expected = f.error || f.write ? Beat{} : c == 0 ? source_beat(f.beat) : plain;
            check(d.guard_rsp_tag[c] == f.local_tag && d.guard_rsp_op[c] == (f.write ? write_op : read_op) &&
                  bool(d.guard_rsp_error & mask) == f.error && !(d.guard_rsp_corrected & mask) &&
                  unpack<64>(d.guard_rsp_data[c]) == expected, "guard returned wrong original owner/full payload");
            if (c == 2) {
                check(peer_live && good_receipt_accepted && f.beat == good_dst / 64,
                      "independent readback lacked prior accepted clean write receipt");
                peer_held = !(accepted & mask);
                total.peer_hold += peer_held;
            }
            if (!(accepted & mask)) continue;
            ++total.rsp[c];
            if (c == 0) ++p.p0_rsp;
            else if (c == 1) ++p.p1_rsp;
            else ++total.peer_rsp;
            flight.reset();
        }
        if (peer_held)
            check(d.guard_rsp_valid & 4, "independent readback result withdrew under actual stall");
    }
    void observe_return_phy() {
        const unsigned accepted = d.phy_cpl_valid & d.phy_cpl_ready;
        if (!accepted) return;
        check(flight && flight->cas && !flight->paid, "physical completion lacked one genuine prior CAS");
        auto& f = *flight;
        const unsigned lane = f.beat & 1;
        check(accepted == (1u << lane) && d.phy_cpl_token[lane] == f.phy_token &&
              bool(d.phy_cpl_error & (1u << lane)) == f.error, "actual PHY completion token/phase mismatch");
        if (f.write) {
            check(current && current->writes() && p.gzip_ok && p.p1 == 1 && !p.results,
                  "physical WRITE ACK lacked genuinely admitted validated record");
            ++p.write_acks;
            if (f.error) ++total.phy_write_error;
            else {
                check(f.beat == good_dst / 64 && backing != record && total.committed == 0,
                      "accepted clean ACK at wrong address or duplicate");
                backing = f.code; // The actual accepted WCODE, never the static expected record.
                ++total.committed;
            }
        } else if (f.client == 0 && f.ordinal + 1 == slices.size()) {
            check(p.staged == 64 && d.staged_last && p.stage_last == 1 && p.gzip_result == 0 &&
                  p.p0_rsp + 1 == slices.size() && f.beat == trailer_addr / 64,
                  "true trailer-only PHY result was not held behind all 64 staged bytes");
            ++p.trailer_acks;
            ++total.trailer_acks;
            total.phy_read_error += f.error;
        }
        f.paid = true;
        ++total.phy_rsp;
    }
    void observe_byte() {
        if (d.byte_req_valid) {
            check(current && current->reads() && p.gzip_start && p.bytes_req < slices.size() &&
                  !p.byte_error && d.byte_req_addr == slices[p.bytes_req].addr &&
                  d.byte_req_size == slices[p.bytes_req].log2,
                  "real byte feeder offered out-of-span or wrong-size access, or work after fatal return");
            if (d.byte_req_ready) { ++p.bytes_req; ++total.byte_req; }
        }
        if (d.byte_rsp_valid) {
            check(current && p.bytes_rsp < slices.size() && p.bytes_req == p.bytes_rsp + 1 &&
                  p.p0_rsp == p.bytes_rsp + 1 && !p.byte_error, "byte response not attributable to true guard leg");
            const auto& s = slices[p.bytes_rsp];
            const bool bad = current->kind == Job::ReadError && p.bytes_rsp + 1 == slices.size();
            std::uint64_t expected = 0;
            if (!bad)
                for (unsigned i = 0; i < (1u << s.log2); ++i)
                    expected |= std::uint64_t(expected_input(s.addr - source + i)) << (8*i);
            check(d.byte_rsp_data == expected && bool(d.byte_rsp_error) == bad && !d.byte_rsp_corrected,
                  "byte reader extracted wrong little-endian source slice or accepted erroneous media data");
            if (d.byte_rsp_ready) {
                ++p.bytes_rsp;
                ++total.byte_rsp;
                p.byte_error = bad;
            }
        }
    }
    void observe_request_guard() {
        const unsigned accepted = d.guard_req_valid & d.guard_req_ready;
        check(bool(d.read_req_fire) == bool(accepted & 1) && bool(d.write_req_fire) == bool(accepted & 2),
              "real p0/p1 admission differs from passive source/store taps");
        for (unsigned c = 0; c < 3; ++c) {
            const unsigned mask = 1u << c;
            if (!(d.guard_req_valid & mask)) continue;
            const unsigned beat = d.guard_req_beat[c], tag = d.guard_req_tag[c], op = d.guard_req_op[c];
            const bool write = c == 1;
            bool error = false;
            unsigned ordinal = 0;
            if (c == 0) {
                check(current && current->reads() && p.cmd == 1 && p.gzip_start == 1 &&
                      p.p0 < slices.size() && p.bytes_req > p.p0 && !p.byte_error,
                      "source offered unauthorized/extra guard READ or crossed a known fatal boundary");
                ordinal = p.p0;
                check(beat == slices[ordinal].addr / 64 && tag == read_tag, "guard p0 wrong source beat/tag");
                error = current->kind == Job::ReadError && ordinal + 1 == slices.size();
            } else if (write) {
                check(current && current->writes() && p.staged == 64 && p.gzip_ok &&
                      p.gzip_result == 1 && p.trailer_acks == 1 && !p.p1,
                      "p1 WRITE VALID before actual validated gzip terminal, or on failed source");
                check(beat == current->dst / 64 && tag == total.req[1] && op == write_op &&
                      d.guard_req_strobe[c] == ~std::uint64_t{0} &&
                      unpack<64>(d.guard_req_data[c]) == plain, "p1 not one exact full-strobe captured record");
                error = current->kind == Job::WriteError;
            } else {
                check(peer_live && good_receipt_accepted && !total.peer_req &&
                      beat == good_dst / 64 && tag == peer_tag, "p2 read before same-beat accepted success");
            }
            if (!write)
                check(op == read_op && !d.guard_req_strobe[c] &&
                      unpack<64>(d.guard_req_data[c]) == Beat{}, "unexpected guard READ write payload");
            if (!(accepted & mask)) continue;
            check(!flight, "overlapping ownership at this serial fixture");
            flight = Flight{c, beat, tag, ordinal, write, error};
            ++total.req[c];
            if (c == 0) ++p.p0;
            else if (c == 1) ++p.p1;
            else ++total.peer_req;
        }
    }
    void observe_request_native() {
        if (!d.native_req_valid) return;
        check(flight && !flight->native, "unexpected/repeated native offer, including forbidden masked RMW");
        auto& f = *flight;
        check(d.native_req_beat == f.beat && bool(d.native_req_write) == f.write &&
              unpack<64>(d.native_req_data) == (f.write ? plain : Beat{}),
              "native request address/direction/payload differs from real front ownership");
        if (d.native_req_ready) {
            f.native = true;
            f.native_tag = d.native_req_tag;
            ++total.native_req;
        }
    }
    void observe_request_phy() {
        for (unsigned lane = 0; lane < 2; ++lane) {
            const unsigned bit = 1u << lane;
            if (!(d.phy_cmd_valid & bit)) continue;
            const unsigned op = d.phy_cmd_op[lane];
            if (op != phy_read && op != phy_write) continue;
            const auto beat = (((unsigned(d.phy_cmd_row[lane]) * 8 + d.phy_cmd_bank[lane]) * 64 +
                               d.phy_cmd_col[lane]) * 2) + lane;
            check(flight && flight->native && !flight->cas && beat == flight->beat &&
                  (op == phy_write) == flight->write, "unexpected/replayed real physical READ or WRITE offer");
            if (!(d.phy_cmd_ready & bit)) continue;
            auto& f = *flight;
            f.cas = true;
            f.phy_token = d.phy_cmd_token[lane];
            const bool tail = f.client == 0 && f.ordinal + 1 == slices.size();
            f.due = f.write || tail ? withheld : cycles + 2;
            if (f.write) {
                f.code = unpack<72>(d.phy_cmd_wcode[lane]);
                check(f.code == record && p.gzip_ok && p.gzip_result == 1,
                      "actual emitted SECDED WRITE codeword differs from independent record");
                ++total.phy_wr;
            } else {
                check(unpack<72>(d.phy_cmd_wcode[lane]) == Code{}, "physical READ had encode payload");
                if (f.client == 0) f.code = source_code(f.beat);
                else {
                    check(peer_live && good_receipt_accepted && total.committed == 1 && backing != bytes<72>(sentinelCode_hex),
                          "independent PHY readback did not use accepted transmitted backing");
                    f.code = backing;
                }
                ++total.phy_rd;
            }
            ++total.lane[lane];
        }
    }
    void observe_gzip() {
        if (current && p.cmd && !p.results)
            check(d.staged_bytes == p.staged && bool(d.staged_last) == (p.stage_last != 0),
                  "private staged count/LAST diverged from actual decoder output acceptance");
        if (d.gzip_req_fire) {
            check(current && current->reads() && p.cmd && !p.gzip_start,
                  "real gzip child request before valid owned launch or repeated");
            ++p.gzip_start;
            ++total.gzip_starts;
        }
        if (d.gzip_in_fire) {
            const unsigned limit = current && current->kind == Job::ReadError ? 79 : 87;
            check(current && p.gzip_start == 1 && !p.gzip_result && !p.byte_error &&
                  p.gzip_input < limit && d.gzip_in_data == expected_input(p.gzip_input),
                  "real gzip input did not originate from the chosen narrow source bytes");
            ++p.gzip_input;
            ++total.gzip_input;
        }
        if (d.source_out_fire) {
            check(current && p.gzip_start == 1 && !p.gzip_result && !p.byte_error &&
                  p.staged < plain.size() && d.source_out_data == plain[p.staged] &&
                  bool(d.source_out_last) == (p.staged + 1 == plain.size()),
                  "true provisional output data/order or successful stage LAST");
            ++p.staged;
            ++total.source_bytes;
            p.stage_last += d.source_out_last;
            total.source_last += d.source_out_last;
        }
        check(bool(d.gzip_rsp_fire) == (d.gzip_rsp_valid && d.gzip_rsp_ready), "real gzip result observation mismatch");
        if (d.gzip_rsp_valid)
            check(current && current->gzip_result() && !p.gzip_result && p.trailer_acks == 1 &&
                  p.bytes_req == slices.size() && p.bytes_rsp == p.bytes_req && p.gzip_input == frame.size() &&
                  p.staged == 64 && p.stage_last == 1 && d.gzip_rsp_status == current->nested_status() &&
                  d.gzip_raw_error == 0, "true gzip result before final real source read, or wrong distinct error");
        if (d.gzip_rsp_fire) {
            ++p.gzip_result;
            ++total.gzip_results;
            p.gzip_ok = d.gzip_rsp_status == ok;
        }
        if (d.source_failure)
            check(current && current->kind == Job::ReadError && p.trailer_acks == 1 &&
                  p.staged == 64 && !p.gzip_result && !(d.guard_req_valid & 3),
                  "source cut not from the owned final actual READ error");
        if (d.private_reset) {
            check(current && current->kind == Job::ReadError && p.byte_error && d.feed_error &&
                  d.source_idle && !d.read_pending && !flight && !p.gzip_result && p.private_resets == 0,
                  "private codec/feed reset before the real byte/guard debt was drained");
            ++p.private_resets;
            ++total.private_resets;
        }
        check(bool(d.write_authorized) == (d.gzip_rsp_fire && d.gzip_rsp_status == ok),
              "write permission was not sourced only by a real clean nested terminal");
        if (d.write_authorized)
            check(current && current->writes() && p.gzip_ok && p.gzip_result == 1 &&
                  p.staged == 64 && p.stage_last == 1, "write permission did not follow real successful envelope");
    }
    void tick() {
        check(cycles < cap, "global watchdog");
        d.clk = 0;
        drive_phy();
        d.eval();
        check(!d.source_protocol_fault && !d.store_protocol_fault && !d.guard_protocol_fault &&
              !d.phy_protocol_fault && !d.refresh_overdue, "unexpected real protocol/refresh fault");
        observe_outer();
        observe_return_guard();
        observe_return_native();
        observe_return_phy();
        observe_byte();
        observe_request_guard(); // Ordering oracle observes WRITE VALID before counting current gzip result.
        observe_request_native();
        observe_request_phy();
        observe_gzip();
        if (d.cmd_valid && d.cmd_ready) {
            check(current && !p.cmd && !d.rsp_valid && !flight, "unexpected command acceptance/refill");
            ++p.cmd;
            ++total.commands;
        }
        d.clk = 1;
        d.eval();
        ++cycles;
    }
    template <typename Condition>
    void wait(Condition ready, const char* failure) {
        for (unsigned i = 0; i < wait_cap && !ready(); ++i) tick();
        check(ready(), failure);
    }
    void run(const Job& j, const Job* next, bool queued) {
        current = &j;
        p = {};
        d.rsp_ready = 0;
        if (queued)
            check(d.cmd_valid && d.cmd_tag == j.tag && d.cmd_input_bytes == j.input &&
                  d.cmd_source_window_end == j.src_end && d.cmd_dst_addr == j.dst,
                  "next legal ready/valid offer changed while old receipt held");
        total.queued += queued;
        drive_command(j);
        wait([&] { return p.cmd == 1; }, "command timed out");
        d.cmd_valid = 0;
        if (j.reads()) {
            wait([&] { return flight && flight->client == 0 && flight->ordinal + 1 == slices.size() &&
                              flight->cas && p.staged == 64; }, "true held trailer CAS plus staged64 not reached");
            for (unsigned h = 0; h < hold_clocks; ++h) {
                tick();
                check(flight && flight->client == 0 && flight->due == withheld && !flight->paid && !p.trailer_acks &&
                      p.staged == 64 && d.staged_last && d.read_pending &&
                      !(d.guard_req_valid & 3) && !d.gzip_rsp_valid && !d.rsp_valid,
                      "validated/WRITE exposed while original real trailer token remained outstanding");
                ++total.trailer_hold;
            }
            flight->due = cycles;
        }
        if (j.writes()) {
            wait([&] { return flight && flight->write && flight->cas; }, "true full physical write not received");
            for (unsigned h = 0; h < hold_clocks; ++h) {
                tick();
                check(flight && flight->write && flight->due == withheld && !flight->paid &&
                      !p.write_acks && !p.p1_rsp && !d.rsp_valid && !d.cmd_ready,
                      "publication before genuine matched physical WRITE ACK");
                ++total.write_hold;
            }
            flight->due = cycles;
        }
        wait([&] { return d.rsp_valid; }, "real typed commit result not offered");
        if (next) drive_command(*next);
        for (unsigned h = 0; h < hold_clocks; ++h) tick();
        d.rsp_ready = 1;
        wait([&] { return p.results == 1; }, "held commit result did not retire");
        check(!flight && p.cmd == 1 && p.gzip_start == unsigned(j.reads()) &&
              p.gzip_result == unsigned(j.gzip_result()) && p.staged == (j.reads() ? 64u : 0u) &&
              p.stage_last == unsigned(j.reads()) &&
              p.gzip_input == (j.kind == Job::ReadError ? 79u : j.reads() ? 87u : 0u) &&
              p.bytes_req == (j.reads() ? slices.size() : 0u) && p.bytes_req == p.bytes_rsp &&
              p.p0 == p.bytes_req && p.p0_rsp == p.p0 && p.trailer_acks == unsigned(j.reads()) &&
              p.p1 == unsigned(j.writes()) && p.p1_rsp == p.p1 && p.write_acks == p.p1 &&
              p.private_resets == unsigned(j.kind == Job::ReadError),
              "exact per-job modeled source/guard/codec/write ledger");
        d.rsp_ready = 0;
        current = nullptr;
    }
    void peer() {
        check(good_receipt_accepted && total.committed == 1 && !flight,
              "independent readback was not after accepted success and true model commit");
        peer_live = true;
        d.p2_req_beat = good_dst / 64;
        d.p2_req_tag = peer_tag;
        d.p2_req_valid = 1;
        wait([&] { return total.peer_req == 1; }, "independent p2 read not admitted");
        d.p2_req_valid = 0;
        wait([&] { return bool(d.guard_rsp_valid & 4); }, "independent complete readback not offered");
        for (unsigned h = 0; h < hold_clocks; ++h) tick();
        d.p2_rsp_ready = 1;
        wait([&] { return total.peer_rsp == 1; }, "independent held readback did not retire");
        d.p2_rsp_ready = 0;
        peer_live = false;
    }

public:
    Bench(int argc, char** argv) {
        context.commandArgs(argc, argv);
        qualify_fixture();
        d.reset = 1;
        d.cmd_valid = d.rsp_ready = d.p2_req_valid = d.p2_rsp_ready = 0;
        d.cmd_tag = d.cmd_source_base = d.cmd_source_window_base = d.cmd_source_window_end = 0;
        d.cmd_input_bytes = d.cmd_dst_addr = d.cmd_dst_window_base = d.cmd_dst_window_end = 0;
        d.p2_req_tag = d.p2_req_beat = 0;
        d.phy_cmd_ready = d.phy_cpl_valid = d.phy_cpl_error = 0;
        for (unsigned lane = 0; lane < 2; ++lane) {
            d.phy_cpl_token[lane] = 0;
            pack(d.phy_cpl_rcode[lane], Code{});
        }
        for (unsigned i = 0; i < 4; ++i) { d.clk = 0; d.eval(); d.clk = 1; d.eval(); }
        d.reset = 0;
    }
    void all() {
        for (unsigned i = 0; i < jobs.size(); ++i)
            run(jobs[i], i + 1 < jobs.size() ? &jobs[i + 1] : nullptr, i != 0);
        peer();
        for (unsigned i = 0; i < 3; ++i) tick();
        check(!flight && d.cmd_ready && !d.rsp_valid &&
              total.commands == 8 && total.results == 8 && total.queued == 7 &&
              total.status == std::array<unsigned,8>{1,1,1,1,2,1,1,0} &&
              total.gzip_starts == 5 && total.gzip_input == 427 && total.gzip_results == 4 &&
              total.source_bytes == 320 && total.source_last == 5 && total.private_resets == 1 &&
              total.byte_req == 65 && total.byte_rsp == 65 &&
              total.req == std::array<unsigned,3>{65,2,1} && total.rsp == total.req &&
              total.native_req == 68 && total.native_rsp == 68 &&
              total.phy_rd == 66 && total.phy_wr == 2 && total.phy_rsp == 68 &&
              total.lane == std::array<unsigned,2>{42,26} && total.phy_read_error == 1 &&
              total.phy_write_error == 1 && total.trailer_acks == 5 && total.committed == 1 &&
              total.trailer_hold == 5*hold_clocks && total.write_hold == 2*hold_clocks &&
              total.receipt_hold >= 8*hold_clocks && total.peer_hold >= hold_clocks,
              "exact modeled work totals or causal holds incomplete");
        std::cout << "PASS de_gzip_guarded_record_commit checks=" << checks << " cycles=" << cycles
                  << " commands=" << total.commands << " results=" << total.results << " queued=" << total.queued
                  << " ok=" << total.status[ok] << " short_frame=" << total.status[short_frame]
                  << " bad_source=" << total.status[bad_source] << " bad_dst=" << total.status[bad_dst]
                  << " gzip_error=" << total.status[gzip_error] << " read_error=" << total.status[media_read_error]
                  << " write_error=" << total.status[media_write_error]
                  << " gzip_starts=" << total.gzip_starts << " gzip_input=" << total.gzip_input
                  << " gzip_results=" << total.gzip_results << " staged_bytes=" << total.source_bytes
                  << " staged_last=" << total.source_last << " byte_req=" << total.byte_req
                  << " byte_rsp=" << total.byte_rsp << " private_resets=" << total.private_resets
                  << " p0_req=" << total.req[0] << " p0_rsp=" << total.rsp[0]
                  << " p1_req=" << total.req[1] << " p1_rsp=" << total.rsp[1]
                  << " p2_req=" << total.req[2] << " p2_rsp=" << total.rsp[2]
                  << " native_req=" << total.native_req << " native_rsp=" << total.native_rsp
                  << " phy_rd=" << total.phy_rd << " phy_wr=" << total.phy_wr << " phy_rsp=" << total.phy_rsp
                  << " lane0=" << total.lane[0] << " lane1=" << total.lane[1]
                  << " phy_read_error=" << total.phy_read_error << " phy_write_error=" << total.phy_write_error
                  << " trailer_acks=" << total.trailer_acks << " trailer_hold=" << total.trailer_hold
                  << " write_hold=" << total.write_hold << " receipt_hold=" << total.receipt_hold
                  << " peer_hold=" << total.peer_hold << " model_commits=" << total.committed << '\n';
        d.final();
    }
};
}  // namespace

int main(int argc, char** argv) {
    try {
        Bench(argc, argv).all();
    } catch (const std::exception& e) {
        std::cerr << "tb_de_gzip_guarded_record_commit: " << e.what() << '\n';
        return 1;
    }
}
