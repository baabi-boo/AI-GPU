// SPDX-License-Identifier: Apache-2.0

#include "af4s.hpp"

#include <cstdint>
#include <iostream>
#include <random>
#include <stdexcept>
#include <string>

namespace {
namespace af4s = aigpu::quant::af4s;
using af4s::Bytes;
using af4s::Planes;

class Tests {
public:
    unsigned checks = 0, round_trips = 0, malformed = 0, invalid_planes = 0;

    void check(bool result, const std::string& detail) {
        if (!result) throw std::runtime_error(detail);
        ++checks;
    }

    template <typename Failure, typename F>
    void rejects(F test, const std::string& name) {
        try {
            test();
        } catch (const Failure&) {
            ++checks;
            return;
        }
        throw std::runtime_error("unexpected acceptance: " + name);
    }

    void bad_frame(const Bytes& frame, const std::string& name) {
        rejects<af4s::FormatError>([&] { (void)af4s::decode(frame); }, name);
        ++malformed;
    }

    void bad_planes(const Planes& planes, const std::string& name) {
        rejects<std::invalid_argument>([&] { (void)af4s::encode(planes); }, name);
        ++invalid_planes;
    }

    af4s::EncodedFrame round_trip(const Planes& input) {
        const auto frame = af4s::encode(input);
        const auto decoded = af4s::decode(frame.bytes);
        check(decoded.weights == input.weights, "round-trip changed the packed weights");
        check(decoded.scales == input.scales, "round-trip changed the scale plane");
        check(frame.plain_byte_count == 17 * input.block_count(), "plain-size accounting mismatch");
        check(frame.smaller_than_plain() == (frame.bytes.size() < frame.plain_byte_count),
              "compression-benefit decision mismatch");
        ++round_trips;
        return frame;
    }
};

Planes zero_planes(std::size_t count, std::uint8_t scale = 0x7f) {
    return {Bytes(16 * count), Bytes(count, scale)};
}

void set_weight(Planes& planes, unsigned block, unsigned i, std::uint8_t nibble) {
    // Test helper writes physical storage by byte and nibble, independently
    // of the encoder's bitmap walks and ordinal literal packing.
    std::uint8_t& dest = planes.weights[16 * block + i / 2];
    if ((i & 1) == 0)
        dest = static_cast<std::uint8_t>((dest & 0xf0u) | nibble);
    else
        dest = static_cast<std::uint8_t>((dest & 0x0fu) | (nibble << 4));
}
} // namespace

int main() {
    try {
        Tests t;
        const Bytes header_one{0x41, 0x46, 0x34, 0x53, 0x01, 0x00, 0x01, 0x00};
        const Bytes golden_zero{0x41, 0x46, 0x34, 0x53, 0x01, 0x00, 0x01, 0x00, 0x02, 0x7f};
        const Bytes golden_sparse{
            0x41, 0x46, 0x34, 0x53, 0x01, 0x00, 0x01, 0x00, 0x01, 0xff,
            0x01, 0x20, 0x00, 0x80, 0x83, 0x0f,
        };
        const Bytes golden_raw{
            0x41, 0x46, 0x34, 0x53, 0x01, 0x00, 0x01, 0x00, 0x00, 0x80,
            0x10, 0x32, 0x54, 0x76, 0x98, 0xba, 0xdc, 0xfe,
            0x10, 0x32, 0x54, 0x76, 0x98, 0xba, 0xdc, 0xfe,
        };
        t.check(t.round_trip(zero_planes(1)).bytes == golden_zero, "literal zero golden changed");
        auto exceptional = zero_planes(1, 0xff);
        set_weight(exceptional, 0, 0, 3);
        set_weight(exceptional, 0, 13, 8); // Negative zero is storage data, not omitted.
        set_weight(exceptional, 0, 31, 15);
        t.check(t.round_trip(exceptional).bytes == golden_sparse, "literal signed-zero golden changed");
        auto dense = zero_planes(1, 0x80);
        for (unsigned i = 0; i < 32; ++i)
            set_weight(dense, 0, i, static_cast<std::uint8_t>(i % 16));
        const auto raw_frame = t.round_trip(dense);
        t.check(raw_frame.bytes == golden_raw && !raw_frame.smaller_than_plain(), "literal raw golden changed");

        // Test every single-hot logical position and every nonzero nibble.
        for (unsigned position = 0; position < 32; ++position) {
            for (unsigned value = 1; value < 16; ++value) {
                auto one = zero_planes(1, static_cast<std::uint8_t>(7 * position + value));
                set_weight(one, 0, position, static_cast<std::uint8_t>(value));
                const auto frame = t.round_trip(one);
                t.check(frame.bytes.size() == 15 && frame.bytes[8] == 1 && frame.bytes[14] == value,
                        "single sparse nibble payload is not canonical");
                for (unsigned byte = 0; byte < 4; ++byte)
                    t.check(frame.bytes[10 + byte] == (byte == position / 8 ? 1u << (position % 8) : 0u),
                            "sparse set-bit was not emitted little-endian");
            }
        }

        // Exercise the exact record-mode decision on 0..32 nonzero patterns.
        for (unsigned active = 0; active <= 32; ++active) {
            auto one = zero_planes(1);
            for (unsigned i = 0; i < active; ++i) set_weight(one, 0, i, 0x08);
            const auto frame = t.round_trip(one);
            const unsigned mode = active == 0 ? 2 : active <= 22 ? 1 : 0;
            const unsigned bytes = mode == 2 ? 2 : mode == 1 ? 6 + (active + 1) / 2 : 18;
            t.check(frame.bytes[8] == mode && frame.bytes.size() == 8 + bytes,
                    "record mode or byte length changed at sparse threshold");
        }

        auto all_scales = zero_planes(256);
        for (unsigned i = 0; i < 256; ++i) all_scales.scales[i] = static_cast<std::uint8_t>(i);
        const auto scale_frame = t.round_trip(all_scales);
        t.check(scale_frame.bytes[6] == 0 && scale_frame.bytes[7] == 1,
                "multi-byte block count is not little-endian");

        auto limit = zero_planes(af4s::max_blocks, 0xff);
        limit.weights.back() = 0x80;
        const auto biggest_count = t.round_trip(limit);
        t.check(biggest_count.bytes[6] == 0 && biggest_count.bytes[7] == 4,
                "limit frame count was not preserved");

        // Different densities, scales, and mixtures; compare raw planes,
        // not numerical FP4 equality or the encoded data by round trip alone.
        std::mt19937 rng(0xaf45328u);
        for (unsigned trial = 0; trial < 80; ++trial) {
            auto input = zero_planes(1 + rng() % 17);
            for (unsigned b = 0; b < input.block_count(); ++b) {
                input.scales[b] = static_cast<std::uint8_t>(rng());
                const unsigned density = rng() % 33;
                for (unsigned i = 0; i < 32; ++i) {
                    if (rng() % 32 < density)
                        set_weight(input, b, i, static_cast<std::uint8_t>(rng() % 16));
                }
            }
            t.round_trip(input);
        }

        // Raw records may legally contain all zero even though canonical
        // production uses mode 2 for that natively represented block.
        auto alternate = header_one;
        alternate.push_back(0);
        alternate.push_back(0x7f);
        alternate.resize(26, 0);
        const auto all_zero_decoded = af4s::decode(alternate);
        t.check(all_zero_decoded.weights == Bytes(16) && all_zero_decoded.scales == Bytes{0x7f},
                "raw representation of zero misdecoded");

        t.bad_planes({}, "empty input planes");
        t.bad_planes({Bytes(1), {0}}, "mis-sized plane");
        t.bad_planes(zero_planes(af4s::max_blocks + 1), "block count beyond contract");
        t.bad_frame({}, "empty frame");
        auto mutant = golden_zero;
        mutant[0] ^= 1;
        t.bad_frame(mutant, "unrecognized magic");
        mutant = golden_zero;
        mutant[4] = 2;
        t.bad_frame(mutant, "unrecognized version");
        mutant = golden_zero;
        mutant[5] = 1;
        t.bad_frame(mutant, "nonzero reserved flags");
        mutant = golden_zero;
        mutant[6] = 0;
        t.bad_frame(mutant, "zero block count");
        mutant = golden_zero;
        mutant[7] = 5;
        t.bad_frame(mutant, "block count exceeds maximum");
        mutant = golden_zero;
        mutant[8] = 3;
        t.bad_frame(mutant, "unknown block mode");
        mutant = golden_raw;
        mutant.pop_back();
        t.bad_frame(mutant, "truncated raw block");
        mutant = golden_zero;
        mutant.push_back(0);
        t.bad_frame(mutant, "unexpected trailing byte");
        mutant = golden_sparse;
        mutant.pop_back();
        t.bad_frame(mutant, "truncated sparse literal");
        mutant = golden_sparse;
        mutant[15] |= 0xf0;
        t.bad_frame(mutant, "nonzero high nibble in odd sparse record");
        mutant = golden_sparse;
        mutant[14] &= 0xf0;
        t.bad_frame(mutant, "explicit positive zero in sparse record");
        mutant = golden_sparse;
        mutant[10] = mutant[11] = mutant[12] = mutant[13] = 0;
        t.bad_frame(mutant, "empty sparse bitmap");
        mutant = golden_sparse;
        mutant[10] = mutant[11] = mutant[12] = mutant[13] = 0xff;
        t.bad_frame(mutant, "sparse bitmap exceeds 22 slots");

        std::cout << "PASS af4s_cpp_api checks=" << t.checks << " round_trips=" << t.round_trips
                  << " rejected_frames=" << t.malformed << " rejected_planes=" << t.invalid_planes << '\n';
    } catch (const std::exception& error) {
        std::cerr << "test_af4s: " << error.what() << '\n';
        return 1;
    }
}
