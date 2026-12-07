// SPDX-License-Identifier: Apache-2.0
//
// One exact member with FLG=0. The streaming output is provisional; only the
// actual typed completion authorizes it. libz independently checks the member,
// the raw block, and the CRC of fixed, precomputed byte fixtures.
#include "Vtb_de_gzip_top.h"
#include "verilated.h"
#include <zlib.h>

#include <array>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace {
using Bytes = std::vector<uint8_t>;
constexpr unsigned ok = 0, bad_length = 1, bad_header = 2, unsupported = 3;
constexpr unsigned raw_error = 4, bad_crc = 5, bad_isize = 6;
constexpr unsigned raw_format = 1, raw_size = 2;
constexpr std::size_t header_bytes = 10, trailer_bytes = 8;
constexpr unsigned last_hold_target = 16, tail_hold_target = 9, result_hold_target = 6;
constexpr unsigned job_limit = 2500, cycle_limit = 16000;

void require(bool pass, const std::string& reason) {
    if (!pass) throw std::runtime_error(reason);
}

Bytes hex(std::string_view value) {
    const auto digit = [](char c) -> unsigned {
        if (c >= '0' && c <= '9') return unsigned(c - '0');
        if (c >= 'a' && c <= 'f') return unsigned(c - 'a') + 10;
        throw std::runtime_error("invalid literal fixture hex");
    };
    require((value.size() & 1) == 0, "odd-size hex fixture");
    Bytes b;
    b.reserve(value.size() / 2);
    for (std::size_t i = 0; i < value.size(); i += 2)
        b.push_back(uint8_t(digit(value[i]) * 16 + digit(value[i + 1])));
    return b;
}
void append(Bytes& dst, const Bytes& src) {
    dst.insert(dst.end(), src.begin(), src.end());
}
uint32_t le32(const Bytes& b, std::size_t offset) {
    return uint32_t(b.at(offset)) | (uint32_t(b.at(offset + 1)) << 8) |
           (uint32_t(b.at(offset + 2)) << 16) | (uint32_t(b.at(offset + 3)) << 24);
}
struct Inflated {
    int status;
    std::size_t consumed;
    Bytes data;
};
Inflated reference(const Bytes& input, int window_bits) {
    z_stream stream{};
    require(inflateInit2(&stream, window_bits) == Z_OK, "independent inflate initialization");
    std::array<uint8_t, 1024> output{};
    stream.next_in = const_cast<Bytef*>(reinterpret_cast<const Bytef*>(input.data()));
    stream.avail_in = uInt(input.size());
    stream.next_out = output.data();
    stream.avail_out = uInt(output.size());
    const int status = inflate(&stream, Z_FINISH);
    const auto in_bytes = std::size_t(stream.total_in), out_bytes = std::size_t(stream.total_out);
    const int end = inflateEnd(&stream);
    require(end == Z_OK && out_bytes < output.size(), "independent inflate exceeds oracle bound");
    return {status, in_bytes, Bytes(output.begin(), output.begin() + out_bytes)};
}
struct Member {
    Bytes frame, body, plain;
};
constexpr int gzip_window = 15 + 16;
Member member(Bytes header, Bytes body, const Bytes& footer, Bytes plain,
              unsigned btype, uint32_t crc_literal) {
    require(header.size() == header_bytes && footer.size() == trailer_bytes &&
            body.size() >= 2 && (body[0] & 1u) && ((body[0] >> 1) & 3u) == btype,
            "literal final DEFLATE block type does not match");
    const uLong initial = crc32(0, Z_NULL, 0);
    require(crc32(initial, plain.data(), uInt(plain.size())) == crc_literal &&
            le32(footer, 0) == crc_literal && le32(footer, 4) == plain.size(),
            "independent CRC-32/ISIZE or little-endian fixture disagreement");
    Bytes frame = std::move(header);
    append(frame, body);
    append(frame, footer);
    const auto raw_ref = reference(body, -15);
    const auto gz_ref = reference(frame, gzip_window);
    require(raw_ref.status == Z_STREAM_END && raw_ref.consumed == body.size() && raw_ref.data == plain &&
            gz_ref.status == Z_STREAM_END && gz_ref.consumed == frame.size() && gz_ref.data == plain,
            "independent raw/gzip literal exact-size or payload disagreement");
    return {std::move(frame), std::move(body), std::move(plain)};
}
struct Job {
    std::string_view name;
    Bytes frame, provisional;
    unsigned output_bytes, status, raw_status;
    bool opens_raw, hold_last = false, hold_tail = false;
};

std::vector<Job> fixtures() {
    require(std::string_view(ZLIB_VERSION) == "1.3.1" && std::string_view(zlibVersion()) == "1.3.1",
            "independent gzip oracle requires linked and header zlib1.3.1");
    const Bytes common = hex("1f8b08000000000000ff");
    const auto empty = member(common, hex("0300"), hex("0000000000000000"), {}, 1, 0);
    Bytes stored_plain(64);
    for (unsigned i = 0; i < stored_plain.size(); ++i)
        stored_plain[i] = uint8_t(73 * i + 0x29);
    Bytes stored_body = hex("014000bfff");
    append(stored_body, stored_plain);
    const auto stored = member(common, std::move(stored_body), hex("deca105840000000"),
                               std::move(stored_plain), 0, 0x5810cade);
    const auto fixed = member(hex("1f8b0800785634120203"),
        hex("33ac3fc4890b3f548adc0200"), hex("7f5f5c4220000000"),
        hex("317fc209317fc209317fc209317fc209317fc209317fc209317fc209e12259b4"),
        1, 0x425c5f7f);
    const auto dynamic = member(common,
        hex("0d83050900000080b6f97f9411b8bbbbbbbb60"), hex("672891e420000000"),
        hex("41ff41ff41ff41ff41ff41ff41ff41ff41ff41ff41ff41ff41ff41ff414141ff"),
        2, 0xe4912867);
    require(empty.frame.size() == 20 && stored.frame.size() == 87 && fixed.frame.size() == 30 &&
            dynamic.frame.size() == 37, "immutable fixture member lengths");

    Bytes crc_bad = stored.frame, size_bad = stored.frame, both_bad = stored.frame;
    crc_bad[crc_bad.size() - 5] ^= 0x80;       // CRC bit31 only; ISIZE is 64.
    size_bad.back() ^= 0x01;                  // ISIZE bit24 only; CRC is unchanged.
    both_bad[both_bad.size() - 5] ^= 0x80;
    both_bad.back() ^= 0x01;
    require(le32(crc_bad, 79) == 0xd810cade && le32(crc_bad, 83) == 64 &&
            le32(size_bad, 79) == 0x5810cade && le32(size_bad, 83) == 0x01000040,
            "CRC and ISIZE negative fixtures were not independently isolated");
    for (const auto* f : {&crc_bad, &size_bad, &both_bad}) {
        const auto independent = reference(*f, gzip_window);
        require(independent.status == Z_DATA_ERROR && independent.data == stored.plain,
                "independent checksum/size failure must still inflate all controlled bytes");
    }

    Bytes bad_magic = empty.frame, bad_method = empty.frame, reserved = empty.frame, ftext = empty.frame;
    bad_magic[1] = 0x8a;
    bad_method[2] = 7;
    reserved[3] = 0x20;
    ftext[3] = 1;                             // Legal FTEXT, deliberately outside this profile.
    for (const auto* f : {&bad_magic, &bad_method, &reserved})
        require(reference(*f, gzip_window).status == Z_DATA_ERROR, "independent bad header was not bad");
    const auto ftext_ref = reference(ftext, gzip_window);
    require(ftext_ref.status == Z_STREAM_END && ftext_ref.consumed == ftext.size() && ftext_ref.data.empty(),
            "FTEXT fixture is not an ordinary legal member");

    Bytes short_declared = empty.frame, truncated = stored.frame, trailing = stored.frame;
    short_declared.pop_back();
    truncated.pop_back();
    trailing.push_back(0xa7);                 // True trailing byte AFTER the entire original member.
    Bytes concat = empty.frame;
    append(concat, empty.frame);
    const auto trunc_ref = reference(truncated, gzip_window);
    const Bytes prefix(stored.plain.begin(), stored.plain.end() - 1);
    const auto trunc_body = reference(
        Bytes(truncated.begin() + header_bytes, truncated.end() - trailer_bytes), -15);
    require(trunc_ref.status == Z_BUF_ERROR && trunc_ref.data == stored.plain &&
            trunc_body.status == Z_BUF_ERROR && trunc_body.data == prefix,
            "declared truncation must remove one actual raw-body byte from this exact-length ABI");
    const auto trailing_ref = reference(trailing, gzip_window), concat_ref = reference(concat, gzip_window);
    require(trailing_ref.status == Z_STREAM_END && trailing_ref.consumed == stored.frame.size() &&
            trailing_ref.data == stored.plain && concat_ref.status == Z_STREAM_END &&
            concat_ref.consumed == empty.frame.size() && concat_ref.data.empty(),
            "independent one-member inflate must explicitly leave surplus/second member unconsumed");

    Bytes invalid_raw = empty.frame;
    invalid_raw[10] = 7;                     // Final reserved BTYPE=3.
    invalid_raw[15] = 0x80;                  // Bad CRC as well, raw format error still owns status.
    invalid_raw[19] = 1;                     // And bad ISIZE.
    require(reference(invalid_raw, gzip_window).status == Z_DATA_ERROR,
            "bad body with corrupt trailer unexpectedly accepted");

    return {
        {"empty", empty.frame, {}, 0, ok, ok, true},
        {"stored-held-last", stored.frame, stored.plain, 64, ok, ok, true, true},
        {"fixed-informational-header", fixed.frame, fixed.plain, 32, ok, ok, true},
        {"dynamic", dynamic.frame, dynamic.plain, 32, ok, ok, true},
        {"crc-only", std::move(crc_bad), stored.plain, 64, bad_crc, ok, true, false, true},
        {"isize-only", std::move(size_bad), stored.plain, 64, bad_isize, ok, true},
        {"both-trailer-errors", std::move(both_bad), stored.plain, 64, bad_crc, ok, true},
        {"bad-magic", std::move(bad_magic), {}, 0, bad_header, ok, false},
        {"bad-method", std::move(bad_method), {}, 0, bad_header, ok, false},
        {"reserved-flg", std::move(reserved), {}, 0, bad_header, ok, false},
        {"unsupported-ftext", std::move(ftext), {}, 0, unsupported, ok, false},
        {"zero-declared", {}, {}, 0, bad_length, ok, false},
        {"short-declared", std::move(short_declared), {}, 0, bad_length, ok, false},
        {"after-member-surplus", std::move(trailing), stored.plain, 64, raw_error, raw_size, true},
        {"concatenated-members", std::move(concat), {}, 0, raw_error, raw_size, true},
        {"output-budget-not-isize", stored.frame, stored.plain, 65, raw_error, raw_size, true},
        {"bad-body-before-trailer", std::move(invalid_raw), {}, 0, raw_error, raw_format, true},
        {"truncated-declared", std::move(truncated), prefix, 64, raw_error, raw_format, true},
        {"empty-recovery", empty.frame, {}, 0, ok, ok, true},
    };
}

struct Totals {
    unsigned jobs = 0, queued_launches = 0, results = 0, member_bytes = 0, raw_commands = 0;
    unsigned raw_bytes = 0, trailer_bytes = 0, raw_returns = 0, raw_ok = 0, raw_format_count = 0, raw_size_count = 0;
    unsigned provisional = 0, ok_bytes = 0, rejected_bytes = 0, last_bytes = 0;
    unsigned out_stall = 0, held_last = 0, held_last_with_trailer_done = 0, raw_wait_tail = 0, rsp_hold = 0;
    unsigned crc_bytes = 0, isize_bytes = 0, both_bytes = 0, truncated_bytes = 0, trailing_bytes = 0;
    std::array<unsigned, 8> statuses{};
};

class Bench {
    VerilatedContext context;
    Vtb_de_gzip_top d{&context};
    unsigned checks = 0, cycles = 0;
    std::string_view label = "reset";
    Totals total;
    struct JobStats {
        unsigned input = 0, raw_input = 0, trailer = 0, output = 0, raw_jobs = 0, raw_results = 0;
        unsigned last_stall = 0, late_trailer_hold = 0, result_hold = 0, last_and_all_trailer = 0;
        bool input_offered = false, output_held = false, raw_held = false, result_held = false;
        bool last = false, old_result_seen = false;
        uint8_t value = 0, old_raw = 0, old_status = 0, old_error = 0;
    };

    void expect(bool pass, const char* detail) {
        ++checks;
        if (!pass) throw std::runtime_error(std::string(label) + ": " + detail +
                                            " at cycle " + std::to_string(cycles));
    }
    void low() { d.clk = 0; d.eval(); }
    void edge() {
        d.clk = 1;
        d.eval();
        ++cycles;
        expect(cycles <= cycle_limit, "exact fixture exceeded global cycle budget");
    }
    void submit(const Job& j, bool queued) {
        d.in_valid = 0;
        d.out_ready = 0;
        d.rsp_ready = 0;
        if (queued)
            expect(d.req_valid && d.req_input_bytes == j.frame.size() &&
                   d.req_output_bytes == j.output_bytes, "next descriptor lost its held inputs");
        d.req_valid = 1;
        d.req_input_bytes = j.frame.size();
        d.req_output_bytes = j.output_bytes;
        low();
        expect(d.req_ready && !d.rsp_valid && !d.out_valid && !d.raw_req_valid &&
               !d.raw_rsp_valid, "old owner leaked state before a new descriptor accepted");
        ++total.jobs;
        total.queued_launches += queued;
        edge();
    }
    void drive(const Job& j, const Job* next, JobStats& a) {
        const bool queue = next && a.old_result_seen;
        d.req_valid = queue;
        d.req_input_bytes = queue ? next->frame.size() : 0xfeed2100u;
        d.req_output_bytes = queue ? next->output_bytes : 0xc00178f0u;
        const bool last_sink_hold = j.hold_last && a.output + 1 == j.provisional.size() &&
                                    a.last_stall < last_hold_target;
        d.out_ready = !last_sink_hold && (cycles % 4 != 1);
        d.rsp_ready = a.result_hold == result_hold_target;

        if (!a.input_offered && a.input < j.frame.size()) {
            const bool hold_tail = j.hold_tail && a.input + 1 == j.frame.size() &&
                                   a.late_trailer_hold < tail_hold_target;
            const bool send_fast = (j.hold_last && a.input + trailer_bytes >= j.frame.size()) ||
                                   (j.hold_tail && a.input + 1 == j.frame.size());
            if (!hold_tail && (send_fast || (cycles + a.input) % 5 != 3))
                a.input_offered = true;
        }
        d.in_valid = a.input_offered;
        d.in_data = a.input_offered ? j.frame[a.input] : 0xf7;
    }

    bool sample(const Job& j, JobStats& a) {
        const bool in_fire = d.in_valid && d.in_ready;
        const bool raw_req_fire = d.raw_req_valid && d.raw_req_ready;
        const bool raw_rsp_fire = d.raw_rsp_valid && d.raw_rsp_ready;
        const bool out_fire = d.out_valid && d.out_ready;
        const bool result_fire = d.rsp_valid && d.rsp_ready;
        const bool body = j.opens_raw && a.input >= header_bytes &&
                          a.input + trailer_bytes < j.frame.size();
        const bool trailer = j.opens_raw && a.input < j.frame.size() &&
                             a.input + trailer_bytes >= j.frame.size();
        expect(!d.req_ready, "new descriptor ready before old typed result retires");
        expect(d.frame_left == j.frame.size() - a.input && d.accepted_out == a.output,
               "envelope input/output accounting changed without an actual transfer");
        expect(bool(d.raw_in_fire) == (in_fire && body) &&
               bool(d.trailer_fire) == (in_fire && trailer),
               "raw ingress and physical trailer handshakes do not partition the declared member");
        if (d.raw_req_valid)
            expect(j.opens_raw && a.input == header_bytes && a.raw_jobs == 0 &&
                   d.raw_req_codec == 2 && d.raw_req_input_bytes == j.frame.size() - 18 &&
                   d.raw_req_output_bytes == j.output_bytes,
                   "raw decoder launch/body boundary or codec 2 mismatch");
        if (d.raw_in_valid)
            expect(body && a.raw_jobs == 1 && d.in_valid && d.raw_in_data == j.frame[a.input] &&
                   a.raw_input == a.input - header_bytes && bool(d.raw_in_ready) == bool(d.in_ready),
                   "raw input offered a header/trailer byte or lost exact stream data");
        expect(bool(d.raw_out_valid) == bool(d.out_valid) && bool(d.raw_out_ready) == bool(d.out_ready),
               "provisional output was not the real raw output channel");
        if (a.output_held)
            expect(d.out_valid && d.out_data == a.value && bool(d.out_last) == a.last,
                   "held provisional output tuple changed");
        if (d.out_valid)
            expect(a.raw_jobs == 1 && a.output < j.provisional.size() &&
                   d.out_data == j.provisional[a.output] && d.out_data == d.raw_out_data &&
                   bool(d.out_last) == (a.output + 1 == j.output_bytes) &&
                   bool(d.out_last) == bool(d.raw_out_last), "provisional output, offset or LAST mismatch");

        if (a.input != j.frame.size())
            expect(!d.raw_rsp_ready, "raw result retired before actual eighth trailer byte");
        if (a.raw_held)
            expect(d.raw_rsp_valid && d.raw_rsp_error == a.old_raw, "held real raw result changed");
        if (d.raw_rsp_valid)
            expect(j.opens_raw && a.raw_jobs == 1 && a.raw_results == 0 &&
                   a.raw_input == j.frame.size() - 18 && a.output == j.provisional.size() &&
                   !d.out_valid && d.raw_rsp_error == j.raw_status,
                   "raw terminal before complete raw drain or wrong raw diagnostic");
        if (a.result_held)
            expect(d.rsp_valid && d.rsp_status == a.old_status && d.rsp_raw_error == a.old_error,
                   "held public typed completion changed");
        if (d.rsp_valid) {
            expect(a.input == j.frame.size() && a.output == j.provisional.size() &&
                   a.raw_jobs == unsigned(j.opens_raw) && a.raw_results == unsigned(j.opens_raw) &&
                   !d.out_valid && !d.raw_in_valid && !d.raw_rsp_valid,
                   "public typed receipt before real input/raw/output drain");
            expect(d.rsp_status == j.status && d.rsp_raw_error == j.raw_status,
                   "wrong typed gzip outcome or nested raw diagnostic");
            a.old_result_seen = true;
        }

        a.output_held = d.out_valid && !d.out_ready;
        a.raw_held = d.raw_rsp_valid && !d.raw_rsp_ready;
        a.result_held = d.rsp_valid && !d.rsp_ready;
        if (a.output_held) {
            a.value = d.out_data;
            a.last = d.out_last;
            ++total.out_stall;
            if (d.out_last) {
                ++a.last_stall;
                ++total.held_last;
                if (a.trailer == trailer_bytes) ++a.last_and_all_trailer;
            }
        }
        if (a.raw_held) {
            a.old_raw = d.raw_rsp_error;
            if (j.hold_tail && a.input + 1 == j.frame.size() && !d.in_valid)
                ++a.late_trailer_hold;
        }
        if (a.result_held) {
            a.old_status = d.rsp_status;
            a.old_error = d.rsp_raw_error;
            ++a.result_hold;
        }
        if (raw_req_fire) ++a.raw_jobs;
        if (in_fire) {
            ++a.input;
            a.raw_input += d.raw_in_fire;
            a.trailer += d.trailer_fire;
            a.input_offered = false;
        }
        if (out_fire) {
            ++a.output;
            total.last_bytes += d.out_last;
        }
        if (raw_rsp_fire) ++a.raw_results;
        return result_fire;
    }

    void run(const Job& j, const Job* next, bool queued) {
        label = j.name;
        submit(j, queued);
        JobStats a;
        bool done = false;
        for (unsigned n = 0; n < job_limit && !done; ++n) {
            drive(j, next, a);
            low();
            done = sample(j, a);
            edge();
        }
        expect(done, "typed result timed out");
        expect(a.result_hold == result_hold_target && a.input == j.frame.size() &&
               a.output == j.provisional.size() && a.trailer == (j.opens_raw ? trailer_bytes : 0) &&
               a.raw_input == (j.opens_raw ? j.frame.size() - 18 : 0),
               "exact per-job input/body/trailer/output and result stall ledger");
        if (j.hold_last)
            expect(a.last_stall >= last_hold_target && a.last_and_all_trailer >= 4,
                   "full trailer did not actually finish during independently held LAST");
        if (j.hold_tail)
            expect(a.late_trailer_hold == tail_hold_target,
                   "true raw terminal did not actually wait on the withheld final trailer byte");
        if (next) expect(d.req_valid, "no next descriptor was offered against the held old result");

        ++total.results;
        ++total.statuses[j.status];
        total.member_bytes += a.input;
        total.raw_commands += a.raw_jobs;
        total.raw_returns += a.raw_results;
        total.raw_bytes += a.raw_input;
        total.trailer_bytes += a.trailer;
        total.raw_ok += a.raw_results && j.raw_status == ok;
        total.raw_format_count += a.raw_results && j.raw_status == raw_format;
        total.raw_size_count += a.raw_results && j.raw_status == raw_size;
        total.provisional += a.output;
        if (j.status == ok) total.ok_bytes += a.output;
        else total.rejected_bytes += a.output;
        total.held_last_with_trailer_done += a.last_and_all_trailer;
        total.raw_wait_tail += a.late_trailer_hold;
        total.rsp_hold += a.result_hold;
        if (j.name == "crc-only") total.crc_bytes = a.output;
        if (j.name == "isize-only") total.isize_bytes = a.output;
        if (j.name == "both-trailer-errors") total.both_bytes = a.output;
        if (j.name == "truncated-declared") total.truncated_bytes = a.output;
        if (j.name == "after-member-surplus") total.trailing_bytes = a.output;
    }

public:
    explicit Bench(int argc, char** argv) {
        context.commandArgs(argc, argv);
        d.reset = 1;
        d.req_valid = d.in_valid = d.out_ready = d.rsp_ready = 0;
        d.req_input_bytes = d.req_output_bytes = d.in_data = 0;
        low(); edge(); low(); edge();
        d.reset = 0;
    }
    void all(const std::vector<Job>& jobs) {
        for (unsigned i = 0; i < jobs.size(); ++i)
            run(jobs[i], i + 1 < jobs.size() ? &jobs[i + 1] : nullptr, i != 0);
        label = "closed ledger";
        d.req_valid = d.in_valid = d.out_ready = d.rsp_ready = 0;
        low();
        expect(d.req_ready && !d.out_valid && !d.rsp_valid && !d.raw_rsp_valid,
               "clean no-reset reuse did not return both real owners to idle");
        // Deterministic fixed work from the fixture listing, not timing counts.
        const std::array<unsigned, 8> expected_statuses{5, 2, 3, 1, 5, 2, 1, 0};
        expect(total.jobs == 19 && total.results == 19 && total.queued_launches == 18 &&
               total.statuses == expected_statuses && total.member_bytes == 875 &&
               total.raw_commands == 13 && total.raw_returns == 13 &&
               total.raw_bytes == 542 && total.trailer_bytes == 104 &&
               total.raw_ok == 8 && total.raw_format_count == 2 && total.raw_size_count == 3 &&
               total.provisional == 511 && total.ok_bytes == 128 && total.rejected_bytes == 383 &&
               total.last_bytes == 7 && total.rsp_hold == 19 * result_hold_target &&
               total.crc_bytes == 64 && total.isize_bytes == 64 && total.both_bytes == 64 &&
               total.truncated_bytes == 63 && total.trailing_bytes == 64 &&
               total.held_last_with_trailer_done >= 4 && total.raw_wait_tail == tail_hold_target,
               "scenario totals or causal witnesses were incomplete");
        std::cout << "PASS de_gzip checks=" << checks << " cycles=" << cycles
                  << " jobs=" << total.jobs << " results=" << total.results
                  << " queued_launches=" << total.queued_launches
                  << " ok=" << total.statuses[ok] << " bad_length=" << total.statuses[bad_length]
                  << " bad_header=" << total.statuses[bad_header] << " unsupported=" << total.statuses[unsupported]
                  << " raw_error=" << total.statuses[raw_error] << " bad_crc=" << total.statuses[bad_crc]
                  << " bad_isize=" << total.statuses[bad_isize]
                  << " member_bytes=" << total.member_bytes << " raw_commands=" << total.raw_commands
                  << " raw_bytes=" << total.raw_bytes << " trailer_bytes=" << total.trailer_bytes
                  << " raw_returns=" << total.raw_returns << " raw_ok=" << total.raw_ok
                  << " raw_format=" << total.raw_format_count << " raw_size=" << total.raw_size_count
                  << " provisional=" << total.provisional << " ok_bytes=" << total.ok_bytes
                  << " rejected_bytes=" << total.rejected_bytes << " last_bytes=" << total.last_bytes
                  << " crc_only_bytes=" << total.crc_bytes << " isize_only_bytes=" << total.isize_bytes
                  << " both_error_bytes=" << total.both_bytes << " truncated_bytes=" << total.truncated_bytes
                  << " trailing_bytes=" << total.trailing_bytes << " out_stall=" << total.out_stall
                  << " held_last=" << total.held_last
                  << " held_last_with_trailer_done=" << total.held_last_with_trailer_done
                  << " raw_wait_tail=" << total.raw_wait_tail << " rsp_hold=" << total.rsp_hold << '\n';
        d.final();
    }
};
}  // namespace

int main(int argc, char** argv) {
    try {
        const auto jobs = fixtures();
        Bench(argc, argv).all(jobs);
    } catch (const std::exception& e) {
        std::cerr << "tb_de_gzip: " << e.what() << '\n';
        return 1;
    }
}
