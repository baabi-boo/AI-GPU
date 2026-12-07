// SPDX-License-Identifier: Apache-2.0
#include "Vtb_de_zlib_guarded_source_top.h"
#include <verilated.h>

#include <array>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using Byte = std::uint8_t;
using Word = std::uint32_t;
using Payload = std::array<Byte, 96>;
using Frame = std::array<Byte, 107>;
using Beat = std::array<Byte, 64>;
using Code = std::array<Byte, 72>;
constexpr unsigned cap_cycles = 30000, job_cycles = 8000;
constexpr Word window_start = 0x200, window_end = 0x2c0, origin = 0x23d;
constexpr unsigned fault_read = 10, hazard_byte = 59, prefix_input = 67, read_tag = 0xd0;
constexpr unsigned ok = 0, bad_length = 1, bad_span = 2, source_error = 3, decode_error = 5;
constexpr unsigned z_bad_header = 2, z_bad_adler = 5;

// Independent Hamming codeword literals, low wire byte first. They encode
// each byte of the full three-beat backing store, including non-frame
// sentinels. The fault run uses the *clean* code and an explicit PHY error.
constexpr std::array<const char*, 3> clean_codes{
    "bf66a290cda854b0b8746eb381ef8a7692fcbaf79c3281ec08f4a071ff8d23a3ce2ad6e4"
    "2644fe4c4520cca8a9ed4cef5d6702ee8aed2255d86e3964806c9168ddc97f1b065e4000",
    "8906e0f37f8adcae826c64f29b4a9cee8026aee9fb845caec0924a6c6de40d6e80d2a46e"
    "2662ed164092e4369264e6f69f52a4f608b6a76bff0864b6c81ada67efe8917688da2c7e",
    "2de4f11a489aec3e22e5e8fa035aacfe90c62eede38c6cbed022ea6561ec957e90e2b48e"
    "ac66f51e102f3ecc582644fe4c4520cca8a9e95dc97f1b46a24ed52255d86e3964806c91"
};
constexpr const char* bad_adler_code =
    "2de4f11a489aec3e22e5e8fa035aacfe90c62eede38c6cbed022ea6561ec957e90e2b48e"
    "27e6f59e102f3e8cd82644fe4c4520cca8a9e95dc97f1b46a24ed52255d86e3964806c91";
constexpr const char* bad_header_code =
    "bf66a290cda854b0b8746eb381ef8a7692fcbaf79c3281ec08f4a071ff8d23a3ce2ad6e4"
    "2644fe4c4520cca8a9ed4cef5d6702ee8aed2255d86e3964806c91635dc9ff1b061e4000";

enum class Image : unsigned { Clean, BadAdler, BadHeader };
struct Slice {
    Word address;
    unsigned bytes, frame_offset;
    std::uint64_t clean_data;
};
constexpr std::array<Slice, 15> slices{{
    {0x23d, 1, 0, 0x78ULL},
    {0x23e, 2, 1, 0x0101ULL},
    {0x240, 8, 3, 0x04bb7229ff9f0060ULL},
    {0x248, 8, 11, 0x4c03ba7128df964dULL},
    {0x250, 8, 19, 0x944b02b97027de95ULL},
    {0x258, 8, 27, 0xdc934a01b86f26ddULL},
    {0x260, 8, 35, 0x24db924900b76e25ULL},
    {0x268, 8, 43, 0x6c23da9148ffb66dULL},
    {0x270, 8, 51, 0xb46b22d99047feb5ULL},
    {0x278, 8, 59, 0xfcb36a21d88f46fdULL},
    {0x280, 8, 67, 0x44fbb26920d78e45ULL},
    {0x288, 8, 75, 0x8c43fab1681fd68dULL},
    {0x290, 8, 83, 0xd48b42f9b0671ed5ULL},
    {0x298, 8, 91, 0x1cd38a41f8af661dULL},
    {0x2a0, 8, 99, 0xb130f8bc40f7ae65ULL}
}};

struct Case {
    const char* name;
    unsigned tag;
    Word source;
    unsigned input, status, zlib_status;
    Image image;
    unsigned calls, fed, output;
    bool fault;

    bool launched() const { return calls != 0; }
    bool raw_started() const { return launched() && image != Image::BadHeader; }
    bool decoder_retires() const { return launched() && !fault; }
    unsigned raw_bytes() const { return raw_started() ? (fault ? prefix_input - 2 : 101) : 0; }
};
constexpr std::array<Case, 6> cases{{
    {"bad-adler-real-media", 0xb5, origin, 107, decode_error, z_bad_adler, Image::BadAdler, 15, 107, 96, false},
    {"real-phy-error-held-byte", 0xe2, origin, 107, source_error, 0, Image::Clean, 11, 67, 60, true},
    {"clean-recovery-no-global-reset", 0x71, origin, 107, ok, 0, Image::Clean, 15, 107, 96, false},
    {"bad-fcheck-real-drain", 0x4e, origin, 107, decode_error, z_bad_header, Image::BadHeader, 15, 107, 0, false},
    {"one-byte-past-window", 0x92, 0x256, 107, bad_span, 0, Image::Clean, 0, 0, 0, false},
    {"zero-length", 0x17, origin, 0, bad_length, 0, Image::Clean, 0, 0, 0, false}
}};

Payload known_payload() {
    Payload out{};
    for (unsigned i = 0; i < out.size(); ++i)
        out[i] = static_cast<Byte>(73u * i + 0x29u);
    return out;
}

Frame known_frame(const Payload& plain, Image image) {
    Frame frame{0x78, 0x01, 0x01, 0x60, 0x00, 0x9f, 0xff};
    unsigned s1 = 1, s2 = 0;
    for (unsigned i = 0; i < plain.size(); ++i) {
        frame[7 + i] = plain[i];
        s1 = (s1 + plain[i]) % 65521u;
        s2 = (s2 + s1) % 65521u;
    }
    const Word sum = (s2 << 16) | s1;
    if (sum != 0xbcf830b1u)
        throw std::runtime_error("independent Adler or payload oracle differs");
    for (unsigned i = 0; i < 4; ++i)
        frame[103 + i] = static_cast<Byte>(sum >> (24 - 8*i));
    if (image == Image::BadAdler)
        frame.back() ^= 1;
    if (image == Image::BadHeader)
        frame[1] = 0;
    return frame;
}

unsigned digit(char c) {
    if (c >= '0' && c <= '9') return unsigned(c - '0');
    if (c >= 'a' && c <= 'f') return unsigned(c - 'a') + 10;
    throw std::runtime_error("malformed literal codeword");
}

Code literal(const char* hex) {
    Code code{};
    for (unsigned i = 0; i < code.size(); ++i)
        code[i] = static_cast<Byte>((digit(hex[2*i]) << 4) | digit(hex[2*i+1]));
    if (hex[2*code.size()] != '\0')
        throw std::runtime_error("extra literal codeword bytes");
    return code;
}

Beat extract(const Code& code) {
    // Cross-check each literal by independently examining the eight
    // (72,64) even parity/syndrome constraints and extracting data positions.
    Beat result{};
    for (unsigned lane = 0; lane < 8; ++lane) {
        unsigned syndrome = 0, odd = 0, position_data = 0;
        for (unsigned pos = 1; pos <= 72; ++pos) {
            const unsigned bit = (code[lane * 9 + (pos - 1) / 8] >> ((pos - 1) % 8)) & 1u;
            odd ^= bit;
            if (pos == 72)
                continue;
            if (bit)
                syndrome ^= pos;
            if (pos & (pos - 1)) {
                result[lane * 8 + position_data / 8] |= static_cast<Byte>(bit << (position_data % 8));
                ++position_data;
            }
        }
        if (odd || syndrome || position_data != 64)
            throw std::runtime_error("literal media code has a nonzero independent syndrome");
    }
    return result;
}

Byte memory_byte(Word addr, const Frame& frame) {
    if (addr >= origin && addr - origin < frame.size())
        return frame[addr - origin];
    return static_cast<Byte>((addr * 113u) ^ (addr >> 4) ^ 0x47u);
}

Beat at_beat(unsigned beat, const Frame& frame) {
    Beat out{};
    for (unsigned i = 0; i < out.size(); ++i)
        out[i] = memory_byte(beat*64 + i, frame);
    return out;
}

template <unsigned N, typename Wide>
std::array<Byte, N> unpack(const Wide& wide) {
    std::array<Byte, N> out{};
    for (unsigned b = 0; b < N; ++b)
        out[b] = static_cast<Byte>(wide[b / 4] >> (8*(b % 4)));
    return out;
}

template <typename Wide>
void pack_code(Wide& wide, const Code& code) {
    for (unsigned w = 0; w < code.size() / 4; ++w) {
        wide[w] = 0;
        for (unsigned b = 0; b < 4; ++b)
            wide[w] |= Word(code[4*w + b]) << (8*b);
    }
}

struct Pending {
    unsigned index, token, due;
    bool error;
    Code code;
};
struct Progress {
    unsigned byte_req = 0, byte_rsp = 0, guard_req = 0, guard_rsp = 0, native_req = 0, native_rsp = 0;
    unsigned phy_req = 0, phy_rsp = 0, zlib_req = 0, zlib_rsp = 0, raw_req = 0, raw_rsp = 0;
    unsigned input = 0, raw_input = 0, output = 0, raw_output = 0;
    unsigned source_faults = 0, post_fault_hold = 0, private_resets = 0;
    bool received = false, previously_stalled = false, previous_last = false;
    Byte previous_byte = 0;
    std::array<unsigned, 15> native_tag{};
};
struct Totals {
    unsigned jobs = 0, results = 0, queued_handoffs = 0, response_holds = 0;
    unsigned byte_req = 0, byte_rsp = 0, byte_errors = 0, guard_req = 0, guard_rsp = 0, guard_errors = 0;
    unsigned native_req = 0, native_rsp = 0, native_errors = 0;
    unsigned phy_req = 0, phy_rsp = 0, phy_errors = 0, phy_writes = 0;
    unsigned zlib_req = 0, zlib_rsp = 0, raw_req = 0, raw_rsp = 0, input = 0, raw_input = 0;
    unsigned provisional = 0, raw_output = 0, out_last = 0, uncertain = 0, output_holds = 0;
    unsigned source_fail = 0, private_reset = 0, delay_armed = 0, pre_fault_hold = 0, post_fault_hold = 0;
    std::array<unsigned, 6> status{};
    std::array<unsigned, 2> lanes{};
    std::array<unsigned, 3> beats{};
};
class Bench {
public:
    Bench() {
        for (unsigned k = 0; k < frames.size(); ++k)
            frames[k] = known_frame(plain, static_cast<Image>(k));
        for (auto& image : codes)
            for (unsigned b = 0; b < image.size(); ++b)
                image[b] = literal(clean_codes[b]);
        codes[unsigned(Image::BadAdler)][2] = literal(bad_adler_code);
        codes[unsigned(Image::BadHeader)][0] = literal(bad_header_code);
        for (unsigned k = 0; k < frames.size(); ++k) {
            for (unsigned b = 0; b < codes[k].size(); ++b)
                verify(extract(codes[k][b]) == at_beat(8 + b, frames[k]),
                       "independent memory/image literal bytes differ");
            for (unsigned i = 0; i < slices.size(); ++i) {
                std::uint64_t data = 0;
                for (unsigned b = 0; b < slices[i].bytes; ++b)
                    data |= std::uint64_t(memory_byte(slices[i].address + b, frames[k])) << (8*b);
                verify(data == known_slice(static_cast<Image>(k), i),
                       "little-endian byte slice oracle drift");
            }
        }
        verify(plain[hazard_byte] == 0xfc && plain[hazard_byte + 1] == 0x45 &&
               slices[fault_read].address == 0x280 && slices[fault_read].frame_offset == prefix_input &&
               cases[4].source + cases[4].input == window_end + 1, "fault or span boundary drift");
        dut.clk = 0;
        dut.reset = 1;
        dut.cmd_valid = dut.cmd_tag = dut.cmd_source_base = 0;
        dut.cmd_source_window_base = window_start;
        dut.cmd_source_window_end = window_end;
        dut.cmd_input_bytes = dut.cmd_output_bytes = 0;
        dut.out_ready = dut.rsp_ready = 0;
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_error = 0;
        for (unsigned ch = 0; ch < 2; ++ch) {
            dut.phy_cpl_token[ch] = 0;
            pack_code(dut.phy_cpl_rcode[ch], Code{});
        }
        for (unsigned i = 0; i < 4; ++i) {
            dut.clk = 0;
            dut.eval();
            dut.clk = 1;
            dut.eval();
        }
        dut.clk = 0;
        dut.reset = 0;
        dut.eval();
        verify(dut.cmd_ready && dut.source_idle && !dut.private_reset, "shared startup did not reach idle");
    }

    void run() {
        offer(0);
        for (unsigned i = 0; i < cases.size(); ++i) {
            tick();
            verify(active == &cases[i] && !queued, "next command did not take the true first idle edge");
            const unsigned started = cycles;
            while (!dut.rsp_valid && cycles - started < job_cycles) {
                if (active->fault && p.output == hazard_byte && !queued)
                    offer(i + 1);
                // Let the source reach the independent next read while the
                // actual sixtieth decoded byte is waiting at the output.
                const bool at_hazard = active->fault && p.output == hazard_byte;
                dut.out_ready = at_hazard ? p.post_fault_hold == 8 : ((cycles + 2*total.jobs) % 5 != 1);
                tick();
            }
            verify(dut.rsp_valid, "bounded wait for guarded-source typed result");
            if (!queued && i + 1 < cases.size())
                offer(i + 1);
            dut.out_ready = 1;
            for (unsigned n = 0; n < 8; ++n) {
                tick();
                verify(dut.rsp_valid, "held typed receipt VALID dropped");
            }
            dut.rsp_ready = 1;
            tick();
            dut.rsp_ready = 0;
            verify(!active && total.results == i + 1, "exact typed receipt did not retire");
        }
        for (unsigned n = 0; n < 4; ++n)
            tick();
        verify_totals();
    }

    void report() const {
        std::cout << "PASS de_zlib_guarded_source checks=" << checks << " cycles=" << cycles
                  << " jobs=" << total.jobs << " results=" << total.results
                  << " ok=" << total.status[ok] << " bad_length=" << total.status[bad_length]
                  << " bad_span=" << total.status[bad_span] << " source_error=" << total.status[source_error]
                  << " decode_error=" << total.status[decode_error]
                  << " byte_req=" << total.byte_req << " byte_rsp=" << total.byte_rsp
                  << " byte_errors=" << total.byte_errors << " guard_req=" << total.guard_req
                  << " guard_rsp=" << total.guard_rsp << " guard_errors=" << total.guard_errors
                  << " native_req=" << total.native_req << " native_rsp=" << total.native_rsp
                  << " native_errors=" << total.native_errors << " phy_reads=" << total.phy_req
                  << " phy_returns=" << total.phy_rsp << " phy_errors=" << total.phy_errors
                  << " phy_writes=" << total.phy_writes << " lane0=" << total.lanes[0] << " lane1=" << total.lanes[1]
                  << " beat8=" << total.beats[0] << " beat9=" << total.beats[1] << " beat10=" << total.beats[2]
                  << " zlib_launches=" << total.zlib_req << " zlib_retires=" << total.zlib_rsp
                  << " raw_launches=" << total.raw_req << " raw_retires=" << total.raw_rsp
                  << " zlib_input_bytes=" << total.input << " raw_input_bytes=" << total.raw_input
                  << " provisional_bytes=" << total.provisional << " raw_output_bytes=" << total.raw_output
                  << " out_last=" << total.out_last << " uncertain_bytes=" << total.uncertain
                  << " output_holds=" << total.output_holds << " source_failures=" << total.source_fail
                  << " private_resets=" << total.private_reset << " delay_armed=" << total.delay_armed
                  << " pre_fault_hold=" << total.pre_fault_hold << " post_fault_hold=" << total.post_fault_hold
                  << " response_holds=" << total.response_holds << " queued_handoffs=" << total.queued_handoffs << '\n';
    }

private:
    Vtb_de_zlib_guarded_source_top dut;
    const Payload plain = known_payload();
    std::array<Frame, 3> frames{};
    std::array<std::array<Code, 3>, 3> codes{};
    std::array<std::optional<Pending>, 2> pending{};
    const Case* active = nullptr;
    const Case* queued = nullptr;
    Progress p;
    Totals total;
    unsigned checks = 0, cycles = 0;

    void verify(bool condition, const char* why) {
        ++checks;
        if (!condition)
            throw std::runtime_error(std::string(active ? active->name : "idle") + ": " + why +
                " at cycle " + std::to_string(cycles) + ", guard/PHY/output " +
                std::to_string(p.guard_req) + "/" + std::to_string(p.phy_rsp) + "/" + std::to_string(p.output));
    }

    static std::uint64_t known_slice(Image image, unsigned i) {
        if (image == Image::BadHeader && i == 1)
            return 0x0100;
        if (image == Image::BadAdler && i == 14)
            return slices[i].clean_data ^ (std::uint64_t{1} << 56);
        return slices[i].clean_data;
    }

    const Frame& frame() const { return frames[unsigned(active->image)]; }
    static unsigned beat_for(unsigned i) { return slices[i].address >> 6; }
    bool expected_error(unsigned i) const { return active->fault && i == fault_read; }
    unsigned wanted_bytes() const { return active->launched() ? active->input : 0; }

    void offer(unsigned i) {
        verify(!queued && !dut.cmd_valid, "test tried to replace a held command");
        queued = &cases[i];
        dut.cmd_tag = queued->tag;
        dut.cmd_source_base = queued->source;
        dut.cmd_source_window_base = window_start;
        dut.cmd_source_window_end = window_end;
        dut.cmd_input_bytes = queued->input;
        dut.cmd_output_bytes = plain.size();
        dut.cmd_valid = 1;
    }

    void observe_public_receipt() {
        if (!dut.rsp_valid)
            return;
        verify(active && !p.received && dut.source_idle && !dut.out_valid && !dut.cmd_ready &&
               !dut.read_pending && !pending[0] && !pending[1],
               "typed receipt offered with active/output/physical debt");
        verify(dut.rsp_tag == active->tag && dut.rsp_status == active->status &&
               dut.rsp_zlib_status == active->zlib_status && dut.rsp_raw_error == 0 &&
               dut.rsp_transferred_bytes == active->output && !dut.rsp_source_corrected,
               "typed outcome, raw sideband or exact provisional transfer count differs");
        verify(p.output == active->output && p.raw_output == p.output && p.input == active->fed &&
               p.raw_input == active->raw_bytes() && p.zlib_req == unsigned(active->launched()) &&
               p.raw_req == unsigned(active->raw_started()) &&
               p.zlib_rsp == unsigned(active->decoder_retires()) &&
               p.raw_rsp == unsigned(active->decoder_retires() && active->raw_started()),
               "typed receipt did not exactly follow real private decoder work");
        verify(p.byte_req == active->calls && p.byte_rsp == active->calls &&
               p.guard_req == active->calls && p.guard_rsp == active->calls &&
               p.native_req == active->calls && p.native_rsp == active->calls &&
               p.phy_req == active->calls && p.phy_rsp == active->calls &&
               p.source_faults == unsigned(active->fault) && p.private_resets == unsigned(active->fault),
               "typed receipt escaped exact source drain or performed extra media/abort work");
        if (active->fault)
            verify(p.post_fault_hold == 8, "source abort omitted post-error held-byte witness");
        if (dut.rsp_ready) {
            p.received = true;
            ++total.results;
            ++total.status[active->status];
            total.queued_handoffs += unsigned(queued != nullptr);
        } else {
            ++total.response_holds;
        }
    }

    void observe_abort() {
        if (active && active->fault && p.source_faults && p.output == hazard_byte) {
            verify(queued && dut.held_abort_output && dut.out_valid && dut.out_data == plain[hazard_byte] &&
                   !dut.out_last && !dut.rsp_valid && !dut.private_reset && !dut.cmd_ready &&
                   !dut.guard_req_valid && !dut.native_req_valid,
                   "media fault withdrew held byte, reset early, offered new work or escaped into receipt");
            if (!dut.out_ready && dut.source_idle && dut.feed_error && p.byte_rsp == fault_read + 1) {
                ++p.post_fault_hold;
                ++total.post_fault_hold;
            }
        }
        if (dut.private_reset) {
            verify(active && active->fault && p.source_faults == 1 && !p.private_resets &&
                   p.output == hazard_byte + 1 && p.byte_rsp == fault_read + 1 &&
                   p.guard_rsp == fault_read + 1 && p.native_rsp == fault_read + 1 &&
                   p.phy_rsp == fault_read + 1 && !pending[0] && !pending[1] &&
                   dut.source_idle && dut.feed_error && !dut.feed_active && !dut.read_pending &&
                   !dut.out_valid && !dut.held_abort_output && !dut.rsp_valid,
                   "private reset occurred before real reader/feeder drain and held-byte acceptance");
            ++p.private_resets;
            ++total.private_reset;
        }
    }
    void observe_decoders() {
        const bool actual_zlib_in = dut.zlib_in_valid && dut.zlib_in_ready;
        const bool actual_raw_in = dut.raw_in_valid && dut.raw_in_ready;
        const bool actual_zlib_out = dut.zlib_out_valid && dut.zlib_out_ready;
        const bool actual_raw_out = dut.raw_out_valid && dut.raw_out_ready;
        const bool public_out = dut.out_valid && dut.out_ready;
        verify(bool(dut.zlib_in_fire) == actual_zlib_in && bool(dut.raw_in_fire) == actual_raw_in &&
               actual_raw_out == actual_zlib_out && actual_zlib_out == public_out,
               "passive codec boundary did not match true feed and output handshakes");

        if (dut.zlib_rsp_valid) {
            verify(active && active->decoder_retires() && p.zlib_req == 1 && !p.zlib_rsp &&
                   p.input == active->fed && p.output == active->output && p.byte_rsp == active->calls &&
                   dut.zlib_rsp_status == active->zlib_status && dut.zlib_raw_error == 0,
                   "zlib terminal preceded genuine buffered source drain or had wrong nested outcome");
            if (dut.zlib_rsp_ready) {
                ++p.zlib_rsp;
                ++total.zlib_rsp;
            }
        }
        if (dut.raw_rsp_valid) {
            verify(active && active->raw_started() && !active->fault && p.raw_req == 1 && !p.raw_rsp &&
                   p.raw_input == active->raw_bytes() && p.raw_output == active->output &&
                   dut.raw_rsp_error == 0 && !dut.raw_out_valid,
                   "raw terminal came from rejected header, partial abort or non-complete body/output");
            if (dut.raw_rsp_ready) {
                verify(p.input == active->fed, "raw terminal consumed before actual held-frame trailer bytes");
                ++p.raw_rsp;
                ++total.raw_rsp;
            }
        }
        if (dut.raw_req_valid) {
            verify(active && active->raw_started() && p.zlib_req == 1 && !p.raw_req && p.input == 2 &&
                   dut.raw_req_input_bytes == 101 && dut.raw_req_output_bytes == plain.size() &&
                   dut.raw_req_codec == 2,
                   "FCHECK rejection reached raw child or exact verified body request changed");
            if (dut.raw_req_ready) {
                ++p.raw_req;
                ++total.raw_req;
            }
        }
        if (dut.zlib_in_valid) {
            verify(active && p.zlib_req == 1 && !p.source_faults && p.input < active->fed && p.byte_rsp &&
                   p.input < slices[p.byte_rsp - 1].frame_offset + slices[p.byte_rsp - 1].bytes &&
                   dut.zlib_in_data == frame()[p.input],
                   "zlib consumed an unfetched byte, wrong order or bytes beyond failed source");
        }
        const bool body = active && active->raw_started() && p.input >= 2 && p.input < 103;
        if (dut.raw_in_valid)
            verify(body && p.raw_req == 1 && dut.zlib_in_valid && p.raw_input == p.input - 2 &&
                   dut.raw_in_data == frame()[p.input],
                   "header/trailer leaked into raw child or body byte changed");
        verify(actual_raw_in == (body && actual_zlib_in),
               "raw accepted bytes other than genuine wrapped body transfers");
        if (actual_raw_in) {
            ++p.raw_input;
            ++total.raw_input;
        }
        if (actual_zlib_in) {
            ++p.input;
            ++total.input;
        }
        if (dut.zlib_req_valid) {
            verify(active && active->launched() && !p.zlib_req && !p.byte_req && p.input == 0 &&
                   dut.zlib_req_input_bytes == wanted_bytes() && dut.zlib_req_output_bytes == plain.size(),
                   "invalid window/length or altered descriptor reached the real zlib launch");
        }
        verify(bool(dut.feed_start) == bool(dut.zlib_req_valid && dut.zlib_req_ready),
               "feeder did not start only at actual same zlib descriptor acceptance");
        if (dut.feed_start) {
            ++p.zlib_req;
            ++total.zlib_req;
        }
    }

    void observe_output() {
        if (p.previously_stalled)
            verify(dut.out_valid && dut.out_data == p.previous_byte &&
                   bool(dut.out_last) == p.previous_last, "previously stalled output was withdrawn or changed");
        if (dut.out_valid) {
            verify(active && p.raw_req == 1 && p.output < active->output &&
                   dut.zlib_out_valid && dut.raw_out_valid && p.output == p.raw_output,
                   "unowned, synthetic or extra decoded output");
            const bool last = p.output + 1 == plain.size();
            verify(dut.out_data == plain[p.output] && dut.zlib_out_data == dut.out_data &&
                   dut.raw_out_data == dut.out_data && bool(dut.out_last) == last &&
                   bool(dut.zlib_out_last) == last && bool(dut.raw_out_last) == last,
                   "provisional output byte/last differs from independent payload/original descriptor");
            if (dut.out_ready) {
                ++p.output;
                ++p.raw_output;
                ++total.provisional;
                ++total.raw_output;
                total.uncertain += unsigned(active->status != ok);
                total.out_last += unsigned(last);
            } else {
                ++total.output_holds;
            }
        }
        p.previously_stalled = dut.out_valid && !dut.out_ready;
        if (p.previously_stalled) {
            p.previous_byte = dut.out_data;
            p.previous_last = dut.out_last;
        }
    }

    void observe_byte_bridge() {
        verify(bool(dut.byte_req_fire) == bool(dut.byte_req_valid && dut.byte_req_ready) &&
               bool(dut.byte_rsp_fire) == bool(dut.byte_rsp_valid && dut.byte_rsp_ready),
               "byte reader taps were not actual handshakes");
        if (dut.byte_rsp_valid) {
            const unsigned i = p.byte_rsp;
            verify(active && i < active->calls && i < p.byte_req && i < p.guard_rsp,
                   "byte reader result preceded matching physical guard receipt");
            const bool error = expected_error(i);
            verify(!dut.byte_rsp_corrected && bool(dut.byte_rsp_error) == error &&
                   dut.byte_rsp_data == (error ? 0 : known_slice(active->image, i)),
                   "byte reader little-endian slice or actual error data differs");
            if (dut.byte_rsp_fire) {
                ++p.byte_rsp;
                ++total.byte_rsp;
                total.byte_errors += unsigned(error);
            }
        }
        if (dut.byte_req_valid) {
            const unsigned i = p.byte_req;
            verify(active && p.zlib_req == 1 && !p.source_faults && i < active->calls && i == p.byte_rsp,
                   "byte reader offered source access beyond its owned burst/error cut");
            verify(dut.byte_req_addr == slices[i].address && (1u << dut.byte_req_size) == slices[i].bytes &&
                   p.input == slices[i].frame_offset,
                   "actual byte reader address, size or prior feed consumption differs");
            if (dut.byte_req_fire) {
                ++p.byte_req;
                ++total.byte_req;
            }
        }
    }

    void observe_guard() {
        verify(bool(dut.guard_req_fire) == bool(dut.guard_req_valid && dut.guard_req_ready) &&
               bool(dut.guard_rsp_fire) == bool(dut.guard_rsp_valid && dut.guard_rsp_ready) &&
               bool(dut.owned_read_fire) == bool(dut.guard_rsp_fire),
               "guard/read ownership taps did not match connected real p0 handshakes");
        verify(bool(dut.read_pending) == (p.guard_req != p.guard_rsp),
               "real source read debt started or cleared on anything other than physical guard handshake");
        const bool fault = dut.guard_rsp_fire && dut.guard_rsp_error;
        verify(bool(dut.matched_source_failure) == fault && bool(dut.source_failure) == fault,
               "genuine matching guard media error did not uniquely cause source failure");
        if (dut.guard_rsp_valid) {
            const unsigned i = p.guard_rsp;
            verify(active && i < p.guard_req && i < p.native_rsp && i < active->calls &&
                   dut.guard_rsp_op == 0 && dut.guard_rsp_tag == read_tag && !dut.guard_rsp_corrected,
                   "guard response preceded actual native matched reply or lost READ identity");
            const bool error = expected_error(i);
            verify(bool(dut.guard_rsp_error) == error &&
                   unpack<64>(dut.guard_rsp_data) == (error ? Beat{} : at_beat(beat_for(i), frame())),
                   "actual guard decoded beat, non-frame sentinels or true media error differs");
            if (dut.guard_rsp_fire) {
                ++p.guard_rsp;
                ++total.guard_rsp;
                total.guard_errors += unsigned(error);
                if (error) {
                    verify(!p.source_faults && dut.out_valid && !dut.out_ready &&
                           p.output == hazard_byte && p.input == prefix_input &&
                           dut.out_data == plain[hazard_byte] && !dut.out_last,
                           "matched guard error did not arrive during the genuine held sixtieth output");
                    ++p.source_faults;
                    ++total.source_fail;
                }
            }
        }
        if (dut.guard_req_valid) {
            const unsigned i = p.guard_req;
            verify(active && !p.source_faults && i < active->calls && i < p.byte_req &&
                   dut.guard_req_op == 0 && dut.guard_req_tag == read_tag &&
                   dut.guard_req_beat == beat_for(i) && dut.guard_req_strobe == 0 &&
                   unpack<64>(dut.guard_req_data) == Beat{},
                   "unowned, non-read or extra guard request offered at source boundary");
            if (dut.guard_req_fire) {
                ++p.guard_req;
                ++total.guard_req;
            }
        }
    }

    void observe_native() {
        verify(bool(dut.native_req_fire) == bool(dut.native_req_valid && dut.native_req_ready) &&
               bool(dut.native_rsp_fire) == bool(dut.native_rsp_valid && dut.native_rsp_ready),
               "native monitor did not reflect the real controller handshakes");
        if (dut.native_rsp_valid) {
            const unsigned i = p.native_rsp;
            verify(active && i < active->calls && i < p.native_req && i < p.phy_rsp &&
                   !dut.native_rsp_write && dut.native_rsp_tag == p.native_tag[i] && !dut.native_rsp_corrected,
                   "native response preceded actual matched PHY token or lost owner tag");
            const bool error = expected_error(i);
            verify(bool(dut.native_rsp_error) == error &&
                   unpack<64>(dut.native_rsp_data) == (error ? Beat{} : at_beat(beat_for(i), frame())),
                   "actual native decoded response or real media error differs");
            if (dut.native_rsp_fire) {
                ++p.native_rsp;
                ++total.native_rsp;
                total.native_errors += unsigned(error);
            }
        }
        if (dut.native_req_valid) {
            const unsigned i = p.native_req;
            verify(active && !p.source_faults && i < active->calls && i < p.guard_req &&
                   !dut.native_req_write && dut.native_req_beat == beat_for(i),
                   "unowned, write or extra native read offer before media readiness");
            if (dut.native_req_fire) {
                p.native_tag[i] = dut.native_req_tag;
                ++p.native_req;
                ++total.native_req;
            }
        }
    }
    void drive_phy() {
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_error = 0;
        for (unsigned ch = 0; ch < 2; ++ch) {
            const unsigned line = 1u << ch;
            if ((cycles + 2 * ch) % 5 != 1)
                dut.phy_cmd_ready |= line;
            if (pending[ch] && pending[ch]->due != 0 && pending[ch]->due <= cycles) {
                dut.phy_cpl_valid |= line;
                if (pending[ch]->error)
                    dut.phy_cpl_error |= line;
                dut.phy_cpl_token[ch] = pending[ch]->token;
                pack_code(dut.phy_cpl_rcode[ch], pending[ch]->code);
            }
        }
    }

    void observe_phy() {
        for (unsigned ch = 0; ch < 2; ++ch) {
            const unsigned line = 1u << ch;
            if (pending[ch] && pending[ch]->error) {
                auto& debt = *pending[ch];
                const bool truly_held = active && active->fault && queued && p.guard_req == fault_read + 1 &&
                    p.native_req == fault_read + 1 && p.input == prefix_input && p.output == hazard_byte &&
                    dut.read_pending && dut.out_valid && !dut.out_ready && !dut.out_last &&
                    dut.out_data == plain[hazard_byte] && !dut.rsp_valid && !dut.private_reset;
                if (debt.due == 0 && truly_held) {
                    debt.due = cycles + 9;
                    ++total.delay_armed;
                }
                if (debt.due != 0) {
                    verify(truly_held, "actual held byte disappeared while matched PHY error was still owed");
                    total.pre_fault_hold += unsigned(cycles < debt.due);
                }
            }
            if (dut.phy_cpl_valid & dut.phy_cpl_ready & line) {
                verify(active && pending[ch] && pending[ch]->index == p.phy_rsp &&
                       dut.phy_cpl_token[ch] == pending[ch]->token &&
                       bool(dut.phy_cpl_error & line) == pending[ch]->error,
                       "actual PHY return did not echo the real channel/token/error");
                if (pending[ch]->error)
                    verify(total.delay_armed == 1 && total.pre_fault_hold >= 8 &&
                           pending[ch]->code == codes[unsigned(Image::Clean)][2],
                           "failure must be one genuine physical error with untouched clean encoded bytes");
                total.phy_errors += unsigned(pending[ch]->error);
                pending[ch].reset();
                ++p.phy_rsp;
                ++total.phy_rsp;
            }
            if (!(dut.phy_cmd_valid & line))
                continue;
            if (dut.phy_cmd_op[ch] == 3) {
                total.phy_writes += unsigned(bool(dut.phy_cmd_ready & line));
                verify(false, "read-only zlib source offered a real physical WRITE");
            }
            if (dut.phy_cmd_op[ch] != 2)
                continue; // scheduler maintenance is not a data transfer.
            const unsigned i = p.phy_req;
            const Word beat = (((Word(dut.phy_cmd_row[ch]) * 8 + dut.phy_cmd_bank[ch]) * 64 +
                                dut.phy_cmd_col[ch]) * 2) + ch;
            verify(active && !p.source_faults && i < active->calls && i < p.native_req &&
                   beat == beat_for(i) && beat >= 8 && beat <= 10,
                   "actual PHY offered an extra or wrong physical READ before readiness");
            if (dut.phy_cmd_ready & line) {
                verify(!pending[ch], "PHY replaced an outstanding owned token");
                const bool error = expected_error(i);
                pending[ch] = Pending{i, dut.phy_cmd_token[ch], error ? 0 : cycles + 3 + i % 3,
                                      error, codes[unsigned(active->image)][beat - 8]};
                ++p.phy_req;
                ++total.phy_req;
                ++total.lanes[ch];
                ++total.beats[beat - 8];
            }
        }
    }

    void tick() {
        verify(cycles < cap_cycles, "fixture exceeded global timeout");
        dut.clk = 0;
        drive_phy();
        dut.eval();
        const bool launch = dut.cmd_valid && dut.cmd_ready;
        verify(bool(dut.cmd_fire) == launch && bool(dut.cmd_valid) == (queued != nullptr),
               "shared command monitor or queued ownership differs");
        if (queued)
            verify(dut.cmd_tag == queued->tag && dut.cmd_source_base == queued->source &&
                   dut.cmd_input_bytes == queued->input && dut.cmd_output_bytes == plain.size() &&
                   dut.cmd_source_window_base == window_start && dut.cmd_source_window_end == window_end,
                   "queued next command changed while waiting for exclusive source");
        verify(!dut.guard_protocol_fault && !dut.backend_guard_protocol_fault && !dut.phy_protocol_fault &&
               !dut.refresh_overdue && !dut.read_poison,
               "ordinary media error must never appear as wrong guard/PHY echo or timer fault");
        if (active) {
            verify(!dut.cmd_ready && !launch, "new command admitted before original typed receipt transfer");
        } else {
            verify(dut.source_idle && !dut.rsp_valid && !dut.out_valid && !dut.private_reset &&
                   !dut.read_pending && !pending[0] && !pending[1],
                   "unowned phase retained work after previous terminal");
        }

        // Older observations must exist before their downstream receipts.
        observe_public_receipt();
        observe_abort();
        observe_decoders();
        observe_output();
        observe_byte_bridge();
        observe_guard();
        observe_native();
        observe_phy();
        dut.clk = 1;
        dut.eval();
        ++cycles;
        if (active && p.received)
            active = nullptr;
        if (launch) {
            verify(!active && queued && !pending[0] && !pending[1], "overlapped accept or stale real token");
            active = queued;
            queued = nullptr;
            p = {};
            dut.cmd_valid = 0;
            ++total.jobs;
        }
    }

    void verify_totals() {
        verify(!active && !queued && !pending[0] && !pending[1] && total.jobs == 6 && total.results == 6 &&
               total.status == std::array<unsigned, 6>{1, 1, 1, 1, 0, 2} &&
               total.response_holds == 48 && total.queued_handoffs == 5,
               "guarded zlib local/decoded outcomes or exact held receipt counts differ");
        verify(total.byte_req == 56 && total.byte_rsp == 56 && total.byte_errors == 1 &&
               total.guard_req == 56 && total.guard_rsp == 56 && total.guard_errors == 1 &&
               total.native_req == 56 && total.native_rsp == 56 && total.native_errors == 1 &&
               total.phy_req == 56 && total.phy_rsp == 56 && total.phy_errors == 1 && total.phy_writes == 0 &&
               total.lanes == std::array<unsigned, 2>{24, 32} &&
               total.beats == std::array<unsigned, 3>{8, 32, 16}, "actual typed source traffic/count channels differ");
        verify(total.zlib_req == 4 && total.zlib_rsp == 3 && total.raw_req == 3 && total.raw_rsp == 2 &&
               total.input == 388 && total.raw_input == 267 && total.provisional == 252 &&
               total.raw_output == 252 && total.out_last == 2 && total.uncertain == 156,
               "actual frame/body/codec provisional work or raw rejection boundary differs");
        verify(total.output_holds >= 8 && total.source_fail == 1 && total.private_reset == 1 &&
               total.delay_armed == 1 && total.pre_fault_hold == 9 && total.post_fault_hold == 8,
               "real held-byte failure or private reset sequence was not causally witnessed");
    }
};
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        Bench b;
        b.run();
        b.report();
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "test_de_zlib_guarded_source: " << e.what() << '\n';
        return 1;
    }
}
