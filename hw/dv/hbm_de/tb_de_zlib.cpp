// SPDX-License-Identifier: Apache-2.0
#include "Vtb_de_zlib_top.h"
#include <verilated.h>
#include <zlib.h>

#include <array>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace {
using Byte = std::uint8_t;
using Bytes = std::vector<Byte>;
constexpr unsigned max_cycles = 120000, max_job_cycles = 30000;
constexpr unsigned ok = 0, bad_length = 1, bad_header = 2, unsupported = 3, raw_error = 4, bad_adler = 5;
constexpr unsigned raw_format = 1, raw_size = 2;
constexpr unsigned no_type = 255;
constexpr const char* pinned_zlib = "1.3.1";

void require(bool ok, const char* why) {
    if (!ok)
        throw std::runtime_error(why);
}

struct ZEnd {
    z_stream& stream;
    bool encoder;
    ~ZEnd() {
        if (encoder) deflateEnd(&stream);
        else inflateEnd(&stream);
    }
};

Bytes encode(const Bytes& plain, int strategy, const Bytes& dictionary = {}) {
    z_stream z{};
    require(deflateInit2(&z, 6, Z_DEFLATED, 15, 8, strategy) == Z_OK, "libz encoder init");
    const ZEnd cleanup{z, true};
    if (!dictionary.empty())
        require(deflateSetDictionary(&z, dictionary.data(), uInt(dictionary.size())) == Z_OK,
                "libz could not produce real FDICT fixture");
    Bytes packed(deflateBound(&z, static_cast<uLong>(plain.size())) + 16);
    z.next_in = const_cast<Bytef*>(plain.data());
    z.avail_in = uInt(plain.size());
    z.next_out = packed.data();
    z.avail_out = uInt(packed.size());
    require(deflate(&z, Z_FINISH) == Z_STREAM_END && z.avail_in == 0,
            "libz did not produce a complete unpadded member");
    packed.resize(z.total_out);
    return packed;
}

struct InflateResult {
    int status;
    unsigned consumed;
    bool requested_dictionary;
    std::uint32_t dictionary_id;
    Bytes data;
};

InflateResult reference(const Bytes& frame, const Bytes& dictionary = {}) {
    z_stream z{};
    require(inflateInit(&z) == Z_OK, "libz reference init");
    const ZEnd cleanup{z, false};
    Bytes out(4128);
    z.next_in = const_cast<Bytef*>(frame.data());
    z.avail_in = uInt(frame.size());
    z.next_out = out.data();
    z.avail_out = uInt(out.size());
    int status = inflate(&z, Z_FINISH);
    const bool asked = status == Z_NEED_DICT;
    const std::uint32_t dict_id = asked ? std::uint32_t(z.adler) : 0;
    if (asked && !dictionary.empty()) {
        require(inflateSetDictionary(&z, dictionary.data(), uInt(dictionary.size())) == Z_OK,
                "reference did not accept fixture dictionary ID");
        status = inflate(&z, Z_FINISH);
    }
    out.resize(z.total_out);
    return {status, unsigned(frame.size() - z.avail_in), asked, dict_id, std::move(out)};
}

std::uint32_t checksum(const Bytes& bytes) {
    const auto init = adler32(0, Z_NULL, 0);
    return std::uint32_t(adler32(init, bytes.data(), uInt(bytes.size())));
}

Byte checked_flg(Byte cmf, Byte high) {
    const unsigned candidate = (unsigned(cmf) << 8) | (high & 0xe0u);
    return static_cast<Byte>((high & 0xe0u) | ((31u - candidate % 31u) % 31u));
}

unsigned block_type(const Bytes& frame) {
    require(frame.size() >= 8 && !(frame[1] & 0x20), "BTYPE test needs ordinary unpadded member");
    return (frame[2] >> 1) & 3;
}

Bytes stored_ff() {
    // One final stored RFC1951 block, little endian LEN/NLEN, then the
    // independently checked big-endian RFC1950 Adler. Exact sent bytes only.
    Bytes frame{0x78, 0x01, 0x01, 0x01, 0x01, 0xfe, 0xfe};
    frame.insert(frame.end(), 257, 0xff);
    frame.insert(frame.end(), {0x08, 0x0f, 0x00, 0x0f});
    return frame;
}

Bytes fixed_payload() {
    constexpr std::array<Byte, 12> motif{0, 0x80, 0xff, 'z', 'l', 'i', 'b', 7, 0x33, 0x3e, 0x6d, 0x6d};
    Bytes plain;
    for (unsigned i = 0; i < 360; ++i)
        plain.push_back(motif[i % motif.size()]);
    return plain;
}

Bytes dynamic_payload() {
    constexpr std::array<Byte, 16> alphabet{
        0x00, 0x01, 0x31, 0x55, 0x7f, 0x80, 0x9a, 0xff,
        0x12, 0x22, 0x4b, 0x61, 0x74, 0x88, 0xb6, 0xc3
    };
    std::uint32_t prng = 0x695fa173;
    Bytes plain;
    for (unsigned i = 0; i < 1536; ++i) {
        prng ^= prng << 13;
        prng ^= prng >> 17;
        prng ^= prng << 5;
        const unsigned select = (prng >> 24) < 192 ? (prng & 7u) : (8u | ((prng >> 16) & 7u));
        plain.push_back(alphabet[select]);
    }
    return plain;
}

struct Fixture {
    const char* name;
    Bytes frame, provisional;
    unsigned expected_bytes, status, raw_status, btype = no_type;
    bool hold_trailer = false, hold_last_out = false;

    bool child() const { return status == ok || status == raw_error || status == bad_adler; }
};

struct Corpus {
    std::vector<Fixture> tests;
    unsigned libz_checks = 0, fixed_frame_bytes = 0, dynamic_frame_bytes = 0, dict_frame_bytes = 0;
};

Corpus fixtures() {
    require(std::string(zlibVersion()) == pinned_zlib && std::string(ZLIB_VERSION) == pinned_zlib,
            "wrong real libz runtime or headers; expected 1.3.1");
    Corpus c;
    const auto check_ok = [&](const Bytes& frame, const Bytes& plain, unsigned btype) {
        const auto ref = reference(frame);
        require(ref.status == Z_STREAM_END && ref.consumed == frame.size() && !ref.requested_dictionary &&
                ref.data == plain && block_type(frame) == btype, "libz positive bytes, size or exact first BTYPE differ");
        ++c.libz_checks;
    };
    const auto check_bad = [&](const Bytes& frame, int want) {
        const auto ref = reference(frame);
        require(ref.status == want, "libz negative fixture had a different error category");
        ++c.libz_checks;
        return ref;
    };

    const Bytes empty{0x78, 0x9c, 0x03, 0x00, 0x00, 0x00, 0x00, 0x01};
    const Bytes ff(257, 0xff);
    const Bytes stored = stored_ff();
    require(checksum(ff) == 0x080f000fu, "zero-wrap Adler prefix differs");
    auto f = fixed_payload();
    auto d = dynamic_payload();
    auto fixed = encode(f, Z_FIXED);
    // A deterministic 16-symbol skew corpus in Huffman-only mode has a
    // substantial real dynamic-tree advantage; still reject any other BTYPE.
    auto dynamic = encode(d, Z_HUFFMAN_ONLY);
    check_ok(empty, {}, 1);
    check_ok(stored, ff, 0);
    check_ok(fixed, f, 1);
    check_ok(dynamic, d, 2);
    c.fixed_frame_bytes = unsigned(fixed.size());
    c.dynamic_frame_bytes = unsigned(dynamic.size());
    c.tests.push_back({"literal-empty", empty, {}, 0, ok, 0, 1});
    c.tests.push_back({"stored-adler-wrap", stored, ff, 257, ok, 0, 0, false, true});
    c.tests.push_back({"fixed-real-libz", std::move(fixed), std::move(f), 360, ok, 0, 1});
    c.tests.push_back({"dynamic-real-libz", std::move(dynamic), std::move(d), 1536, ok, 0, 2});

    Bytes wrong = stored;
    wrong.back() ^= 1;
    require(check_bad(wrong, Z_DATA_ERROR).data == ff, "bad trailer lost independent provisional bytes");
    c.tests.push_back({"late-bad-adler", std::move(wrong), ff, 257, bad_adler, 0, no_type, true, false});

    Bytes cm = empty;
    cm[0] = 0x79;
    cm[1] = checked_flg(cm[0], cm[1]);
    check_bad(cm, Z_DATA_ERROR);
    c.tests.push_back({"bad-cm-valid-fcheck", std::move(cm), {}, 0, bad_header, 0});

    Bytes fcheck = empty;
    fcheck[1] ^= 1;
    check_bad(fcheck, Z_DATA_ERROR);
    c.tests.push_back({"bad-fcheck", std::move(fcheck), {}, 0, bad_header, 0});

    Bytes small = empty;
    small[0] = 0x68; // Valid CINFO=6 (16 KiB), intentionally not this ABI.
    small[1] = checked_flg(small[0], small[1]);
    check_ok(small, {}, 1);
    c.tests.push_back({"valid-cinfo6-unsupported", std::move(small), {}, 0, unsupported, 0});

    Bytes dict;
    for (unsigned i = 0; i < 128; ++i)
        dict.push_back(static_cast<Byte>(i * 71u + (i >> 1) + 0x82u));
    const Bytes dict_plain(dict.end() - 64, dict.end());
    auto dict_frame = encode(dict_plain, Z_DEFAULT_STRATEGY, dict);
    require((dict_frame[0] >> 4) == 7 && (dict_frame[1] & 0x20) &&
            ((unsigned(dict_frame[0]) << 8) | dict_frame[1]) % 31 == 0,
            "libz FDICT fixture lacks a structurally valid header");
    const auto needs = check_bad(dict_frame, Z_NEED_DICT);
    const auto restored = reference(dict_frame, dict);
    require(needs.requested_dictionary && needs.dictionary_id == checksum(dict) &&
            restored.status == Z_STREAM_END && restored.requested_dictionary &&
            restored.consumed == dict_frame.size() && restored.data == dict_plain,
            "real FDICT member did not first require and then restore with the intended dictionary");
    ++c.libz_checks;
    c.dict_frame_bytes = unsigned(dict_frame.size());
    c.tests.push_back({"valid-fdict-unsupported", std::move(dict_frame), {}, 64, unsupported, 0});

    Bytes extra = empty;
    extra.insert(extra.end() - 4, 0xa0);
    check_bad(extra, Z_DATA_ERROR);
    c.tests.push_back({"extra-raw-body-byte", std::move(extra), {}, 0, raw_error, raw_size});

    Bytes concat = empty;
    concat.insert(concat.end(), empty.begin(), empty.end());
    const auto first = reference(concat);
    require(first.status == Z_STREAM_END && first.consumed == empty.size() && first.data.empty(),
            "libz reference failed to leave the second member unconsumed");
    ++c.libz_checks;
    c.tests.push_back({"concatenated-members", std::move(concat), {}, 0, raw_error, raw_size});

    Bytes zero;
    check_bad(zero, Z_BUF_ERROR);
    c.tests.push_back({"zero-declared-envelope", {}, {}, 0, bad_length, 0});
    Bytes short_frame(empty.begin(), empty.end() - 1);
    check_bad(short_frame, Z_BUF_ERROR);
    c.tests.push_back({"short-declared-envelope", std::move(short_frame), {}, 0, bad_length, 0});

    // Dropping the last two source bytes leaves a wrapper length big enough.
    // Reserving four trailer bytes then gives the raw child only 255 of 257
    // stored bytes. Libz's streaming path can deliver 257 but cannot finish
    // that same truncated member; no oracle here accepts it as a zlib frame.
    Bytes truncated(stored.begin(), stored.end() - 2);
    require(check_bad(truncated, Z_BUF_ERROR).data == ff, "truncation fixture lost its known raw data prefix");
    c.tests.push_back({"truncated-declared-member", std::move(truncated), Bytes(255, 0xff), 257, raw_error, raw_format});

    const Bytes malformed{0x78, 0x01, 0x07, 0xfc, 0xde, 0xad, 0xbe, 0xef};
    check_bad(malformed, Z_DATA_ERROR);
    c.tests.push_back({"reserved-btype-plus-bad-adler", malformed, {}, 0, raw_error, raw_format});
    return c;
}
struct Progress {
    unsigned input = 0, output = 0, raw_input = 0, raw_output = 0;
    unsigned raw_launch = 0, raw_retire = 0, raw_tail_wait = 0, last_output_wait = 0;
    bool retired = false, stalled_output = false;
    Byte stalled_byte = 0;
    bool stalled_last = false;
};

struct Totals {
    unsigned jobs = 0, responses = 0, input = 0, output = 0, output_last = 0;
    unsigned raw_launch = 0, raw_input = 0, raw_output = 0, raw_retire = 0;
    unsigned raw_format_errors = 0, raw_size_errors = 0;
    unsigned provisional_bad_adler_bytes = 0, truncated_prefix = 0;
    unsigned input_gaps = 0, output_holds = 0, response_holds = 0;
    unsigned late_trailer_hold = 0, late_output_hold = 0;
    unsigned queued_busy = 0, queued_handoffs = 0;
    std::array<unsigned, 6> status{};
    std::array<unsigned, 3> btype{};
};

class Bench {
public:
    explicit Bench(const Corpus& corpus) : corpus(corpus) {
        dut.clk = 0;
        dut.reset = 1;
        dut.req_valid = dut.req_input_bytes = dut.req_output_bytes = 0;
        dut.in_valid = dut.in_data = dut.out_ready = dut.rsp_ready = 0;
        for (unsigned i = 0; i < 4; ++i) {
            dut.clk = 0;
            dut.eval();
            dut.clk = 1;
            dut.eval();
        }
        dut.clk = 0;
        dut.reset = 0;
        dut.eval();
        expect(dut.req_ready && !dut.rsp_valid && !dut.out_valid, "expected idle after coordinated reset");
    }

    void run() {
        offer(0);
        for (unsigned index = 0; index < corpus.tests.size(); ++index) {
            // The previous terminal uses the old owner through its actual
            // acceptance edge. This following edge may take the queued job.
            step();
            expect(active == &corpus.tests[index] && !queued, "next request did not take the newly idle edge");
            const unsigned job_start = cycles;
            while (!dut.rsp_valid && cycles - job_start < max_job_cycles) {
                maybe_queue(index);
                drive_stream();
                step();
            }
            expect(dut.rsp_valid, "frame timeout waiting for actual terminal");
            expect(!input_offered && p.input == active->frame.size(), "response left unconsumed input debt");
            if (!queued && index + 1 < corpus.tests.size())
                offer(index + 1);
            dut.out_ready = 1;
            for (unsigned i = 0; i < 8; ++i) {
                step();
                expect(dut.rsp_valid, "held response VALID dropped");
            }
            dut.rsp_ready = 1;
            step();
            dut.rsp_ready = 0;
            expect(!active && total.responses == index + 1, "wrapped response did not retire once");
        }
        for (unsigned n = 0; n < 4; ++n)
            step();
        verify_totals();
    }

    void report() const {
        std::cout << "PASS de_zlib checks=" << checks << " cycles=" << cycles
                  << " jobs=" << total.jobs << " responses=" << total.responses
                  << " libz_checks=" << corpus.libz_checks
                  << " fixed_frame_bytes=" << corpus.fixed_frame_bytes << " dynamic_frame_bytes=" << corpus.dynamic_frame_bytes
                  << " dict_frame_bytes=" << corpus.dict_frame_bytes << " input_bytes=" << total.input
                  << " output_bytes=" << total.output << " output_last=" << total.output_last
                  << " raw_launches=" << total.raw_launch << " raw_input_bytes=" << total.raw_input
                  << " raw_output_bytes=" << total.raw_output << " raw_retires=" << total.raw_retire
                  << " ok=" << total.status[ok] << " bad_length=" << total.status[bad_length]
                  << " bad_header=" << total.status[bad_header] << " unsupported_header=" << total.status[unsupported]
                  << " raw_error=" << total.status[raw_error] << " bad_adler=" << total.status[bad_adler]
                  << " raw_format_errors=" << total.raw_format_errors << " raw_size_errors=" << total.raw_size_errors
                  << " btype0=" << total.btype[0] << " btype1=" << total.btype[1] << " btype2=" << total.btype[2]
                  << " provisional_bad_adler_bytes=" << total.provisional_bad_adler_bytes
                  << " truncated_prefix=" << total.truncated_prefix
                  << " input_gaps=" << total.input_gaps << " output_holds=" << total.output_holds
                  << " late_trailer_hold=" << total.late_trailer_hold << " late_output_hold=" << total.late_output_hold
                  << " response_holds=" << total.response_holds << " queued_busy=" << total.queued_busy
                  << " queued_handoffs=" << total.queued_handoffs << '\n';
    }

private:
    Vtb_de_zlib_top dut;
    const Corpus& corpus;
    const Fixture* active = nullptr;
    const Fixture* queued = nullptr;
    bool input_offered = false;
    Progress p;
    Totals total;
    unsigned checks = 0, cycles = 0;

    void expect(bool condition, const char* what) {
        ++checks;
        if (!condition)
            throw std::runtime_error(std::string(active ? active->name : "idle") + ": " + what +
                " at cycle " + std::to_string(cycles) + ", input/output/raw-body " +
                std::to_string(p.input) + "/" + std::to_string(p.output) + "/" + std::to_string(p.raw_input));
    }

    void offer(unsigned index) {
        expect(!queued && !dut.req_valid, "test attempted to change a queued request");
        queued = &corpus.tests[index];
        dut.req_input_bytes = unsigned(queued->frame.size());
        dut.req_output_bytes = queued->expected_bytes;
        dut.req_valid = 1;
    }

    void maybe_queue(unsigned index) {
        if (queued || index + 1 == corpus.tests.size())
            return;
        if ((active->hold_trailer && p.input + 1 == active->frame.size()) ||
            (active->hold_last_out && p.output + 1 == active->provisional.size()))
            offer(index + 1);
    }

    void drive_stream() {
        // Input offers never withdraw under backpressure; gaps are inserted
        // only before a new byte. Both selected tail holds permit progress on
        // the opposite side of the wrapper without changing either byte.
        const bool final_trailer = active->hold_trailer && p.input + 1 == active->frame.size();
        const bool offer_new = p.input < active->frame.size() &&
            (final_trailer ? p.raw_tail_wait == 8
                           : ((cycles + p.input + total.jobs) % 7 != 2 && cycles % 13 != 5));
        if (!input_offered && offer_new) {
            dut.in_data = active->frame[p.input];
            dut.in_valid = 1;
            input_offered = true;
        }
        const bool final_output = active->hold_last_out && p.output + 1 == active->provisional.size();
        dut.out_ready = final_output ? p.last_output_wait == 8 : ((cycles + 3 * total.jobs) % 5 != 1);
    }

    void observe_response() {
        if (!dut.rsp_valid)
            return;
        expect(active && !p.retired && !dut.out_valid && !dut.in_ready && !dut.req_ready &&
               p.input == active->frame.size() && p.output == active->provisional.size(),
               "wrapped terminal offered before all expected input/output work was complete");
        expect(p.raw_launch == unsigned(active->child()) && p.raw_retire == p.raw_launch,
               "wrapped terminal not caused by its actual raw child or rejected frame isolation");
        expect(dut.rsp_status == active->status && dut.rsp_raw_error == active->raw_status,
               "exact wrapped status, checksum, or raw error precedence differs");
        if (active->hold_trailer)
            expect(p.raw_tail_wait == 8, "bad-Adler case did not hold the last trailer after complete provisional data");
        if (active->hold_last_out)
            expect(p.last_output_wait == 8, "final output was not held with all wrapper input already accepted");
        if (dut.rsp_ready) {
            p.retired = true;
            ++total.responses;
            ++total.status[active->status];
            if (active->btype != no_type)
                ++total.btype[active->btype];
            total.queued_handoffs += unsigned(queued != nullptr);
        } else {
            ++total.response_holds;
        }
    }

    void observe_raw_and_output(bool input_fire) {
        if (dut.raw_req_valid) {
            expect(active && active->child() && p.input == 2 && !p.raw_launch &&
                   dut.raw_req_codec == 2 && dut.raw_req_input_bytes == active->frame.size() - 6 &&
                   dut.raw_req_output_bytes == active->expected_bytes,
                   "raw DEFLATE launch did not use exactly the accepted header/body descriptor");
            if (dut.raw_req_ready) {
                ++p.raw_launch;
                ++total.raw_launch;
            }
        }

        const bool body = active && active->child() && p.input >= 2 && p.input + 4 < active->frame.size();
        if (dut.raw_in_valid) {
            expect(body && p.raw_launch == 1 && dut.in_valid &&
                   dut.raw_in_data == active->frame[p.input] && dut.raw_in_data == dut.in_data &&
                   p.raw_input == p.input - 2 && bool(dut.raw_in_ready) == bool(dut.in_ready),
                   "CMF/FLG/Adler or a reordered byte escaped to the actual raw child");
        }
        expect(bool(dut.raw_in_fire) == bool(dut.raw_in_valid && dut.raw_in_ready) &&
               bool(dut.raw_in_fire) == (body && input_fire),
               "raw body handshake did not match the actual parent body byte");
        if (dut.raw_in_fire) {
            ++p.raw_input;
            ++total.raw_input;
        }

        expect(bool(dut.raw_out_valid) == bool(dut.out_valid) && bool(dut.raw_out_ready) == bool(dut.out_ready),
               "wrapper broke the true child output ready/valid path");
        if (p.stalled_output)
            expect(dut.out_valid && dut.out_data == p.stalled_byte && bool(dut.out_last) == p.stalled_last,
                   "provisional output payload/last was withdrawn or changed while stalled");
        if (dut.out_valid) {
            expect(active && active->child() && p.raw_launch == 1 && p.output < active->provisional.size() &&
                   p.raw_output == p.output,
                   "unowned, extra, or synthetic wrapper output");
            const bool last = p.output + 1 == active->expected_bytes;
            expect(dut.raw_out_data == dut.out_data && dut.out_data == active->provisional[p.output] &&
                   bool(dut.raw_out_last) == bool(dut.out_last) && bool(dut.out_last) == last,
                   "actual provisional stream byte or last differs from independent data");
            if (dut.out_ready) {
                ++p.output;
                ++p.raw_output;
                ++total.output;
                ++total.raw_output;
                total.output_last += unsigned(last);
                total.provisional_bad_adler_bytes += unsigned(active->hold_trailer);
                total.truncated_prefix += unsigned(active->raw_status == raw_format && active->expected_bytes != 0);
            } else {
                ++total.output_holds;
                if (last && active->hold_last_out && p.input == active->frame.size()) {
                    expect(queued && !dut.raw_rsp_valid && !dut.rsp_valid,
                           "held final data must block completion without blocking input");
                    ++p.last_output_wait;
                    ++total.late_output_hold;
                }
            }
        }
        p.stalled_output = dut.out_valid && !dut.out_ready;
        if (p.stalled_output) {
            p.stalled_byte = dut.out_data;
            p.stalled_last = dut.out_last;
        }

        if (dut.raw_rsp_ready)
            expect(active && active->child() && p.raw_launch == 1 && !p.raw_retire &&
                   p.input == active->frame.size(),
                   "actual child result could be consumed before the exact wrapper trailer");
        if (dut.raw_rsp_valid) {
            expect(active && active->child() && p.raw_launch == 1 && !p.raw_retire && !dut.out_valid &&
                   p.raw_input == active->frame.size() - 6 && p.output == active->provisional.size(),
                   "actual raw result not caused by complete body and provisional output");
            expect(dut.raw_rsp_error == active->raw_status, "actual raw parser error classification differs");
            if (dut.raw_rsp_ready) {
                ++p.raw_retire;
                ++total.raw_retire;
                total.raw_format_errors += unsigned(dut.raw_rsp_error == raw_format);
                total.raw_size_errors += unsigned(dut.raw_rsp_error == raw_size);
            } else if (active->hold_trailer && p.input + 1 == active->frame.size() && !dut.in_valid) {
                expect(queued && p.output == active->expected_bytes && !dut.rsp_valid,
                       "bad-Adler witness did not leave a true successful raw result and queued host request waiting");
                ++p.raw_tail_wait;
                ++total.late_trailer_hold;
            }
        }
    }
    void step() {
        expect(cycles < max_cycles, "fixed corpus exceeded global cycle bound");
        dut.clk = 0;
        dut.eval();
        const bool launch = dut.req_valid && dut.req_ready;
        const bool input_fire = dut.in_valid && dut.in_ready;
        expect(bool(dut.req_valid) == (queued != nullptr) && bool(dut.in_valid) == input_offered,
               "test did not preserve queued input or descriptor valid");
        if (queued)
            expect(dut.req_input_bytes == queued->frame.size() && dut.req_output_bytes == queued->expected_bytes,
                   "queued host descriptor changed while waiting");
        if (active) {
            expect(!dut.req_ready && !launch, "next request was admitted before held terminal consumption");
            total.queued_busy += unsigned(queued != nullptr);
            if (p.input < active->frame.size() && !dut.in_valid)
                ++total.input_gaps;
            if (p.input == active->frame.size())
                expect(!dut.in_ready, "wrapper tried to borrow undeclared next-frame bytes");
        } else {
            expect(!dut.in_valid && !dut.in_ready && !dut.out_valid && !dut.rsp_valid &&
                   !dut.raw_req_valid && !dut.raw_in_valid && !dut.raw_rsp_valid,
                   "unowned stream or terminal offered at idle/next launch");
        }

        // Compare oldest boundaries first. A same-edge raw or envelope fire
        // cannot justify an already offered upstream terminal.
        observe_response();
        observe_raw_and_output(input_fire);
        if (dut.in_valid)
            expect(active && p.input < active->frame.size() && dut.in_data == active->frame[p.input],
                   "exact frame input offered wrong byte or exhausted declared length");
        if (input_fire) {
            ++p.input;
            ++total.input;
        }
        dut.clk = 1;
        dut.eval();
        ++cycles;
        if (input_fire) {
            input_offered = false;
            dut.in_valid = 0;
        }
        if (active && p.retired)
            active = nullptr;
        if (launch) {
            expect(!active && queued, "duplicated or unowned command");
            active = queued;
            queued = nullptr;
            p = {};
            dut.req_valid = 0;
            ++total.jobs;
        }
    }

    void verify_totals() {
        expect(!active && !queued && !input_offered && total.jobs == 15 && total.responses == 15 &&
               corpus.libz_checks == 16 && total.queued_handoffs == 14 && total.queued_busy >= 120,
               "missing bounded independent corpus/reference, command, or ordered terminal work");
        expect(total.status == std::array<unsigned, 6>{4, 2, 2, 2, 4, 1} &&
               total.btype == std::array<unsigned, 3>{1, 2, 1} &&
               total.raw_format_errors == 2 && total.raw_size_errors == 2,
               "wrapped status, raw priority or actual positive BTYPE counts differ");
        expect(total.input == 874 + corpus.fixed_frame_bytes + corpus.dynamic_frame_bytes + corpus.dict_frame_bytes &&
               total.raw_input == 789 + corpus.fixed_frame_bytes + corpus.dynamic_frame_bytes &&
               total.raw_launch == 9 && total.raw_retire == 9 && total.output == 2665 &&
               total.raw_output == 2665 && total.output_last == 4, "actual input, raw body, output or EOS totals differ");
        expect(total.provisional_bad_adler_bytes == 257 && total.truncated_prefix == 255 &&
               total.input_gaps > 0 && total.output_holds >= 8 && total.late_trailer_hold == 8 &&
               total.late_output_hold == 8 && total.response_holds == 120,
               "late trailer/late data causal or independent backpressure coverage missing");
    }
};
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        const auto corpus = fixtures();
        Bench b(corpus);
        b.run();
        b.report();
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "test_de_zlib: " << e.what() << '\n';
        return 1;
    }
}
