// SPDX-License-Identifier: Apache-2.0
#include "dxa_le128.h"

#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <initializer_list>
#include <limits>

namespace {
namespace le = vortex::dxa::le128;
using le::Axis;
using le::Codec;
using le::Descriptor;
using le::WireRecord;
using S = le::WireStatus;
static_assert(le::wire_size == 128);

struct Counts {
    unsigned checks = 0;
    unsigned golden = 0;
    unsigned wire_denials = 0;
    unsigned encode_denials = 0;
    unsigned random_valid = 0;
    unsigned random_denials = 0;

    void require(bool success, const char* group, const char* condition, int line) {
        ++checks;
        if (!success) {
            std::fprintf(stderr, "dxa_le128_host:%d [%s] %s failed (check %u)\n",
                         line, group, condition, checks);
            std::exit(EXIT_FAILURE);
        }
    }
} counts;

#define CHECK(condition, group) counts.require((condition), (group), #condition, __LINE__)

constexpr unsigned nibble(char c) {
    return c >= 'a' && c <= 'f' ? 10u + unsigned(c - 'a') : unsigned(c - '0');
}

constexpr WireRecord literal(const char (&hex)[257]) {
    WireRecord r{};
    for (std::size_t i = 0; i < r.size(); ++i)
        r[i] = static_cast<std::uint8_t>(nibble(hex[2 * i]) * 16u + nibble(hex[2 * i + 1]));
    return r;
}

// Independent LE128 bytes; each line is 16 consecutive bytes. These include
// fields spanning the 64-byte split, and are not produced by the codec.
constexpr auto affine_bytes = literal(
    "4458413201010303efcdab8900000000"
    "ff000000000000000000ff0000000000"
    "0000000000ffffff0000000000000000"
    "000000000000000098badcfe00000000"
    "00000000000000000000000000000000"
    "000000000000d4c3b2a155667788ff3f"
    "00000000000000000000000000000000"
    "00000000000000000000000000000000");
constexpr auto image_bytes = literal(
    "44584132010501061032547600000000"
    "11001f00070005000000020003000400"
    "05000600ff00000000ffffffffffffff"
    "00000000010000004433221100008877"
    "66550000ccbbaa99000001ffeedd0000"
    "05040302000008070605040302013412"
    "00000000000000001200340056007800"
    "9a00bc00000000000000000000000000");
constexpr auto deflate_bytes = literal(
    "44584132010100292000000000000000"
    "00000000000000000000010000000000"
    "00000000ff0000000000000000000000"
    "00000000000000000000000000000000"
    "00000000000000000000000000000000"
    "00000000000080706050403020100100"
    "000098badcfe00000000000000000000"
    "00000000000000000000000000000000");

Descriptor affine() {
    Descriptor d{};
    d.rank = 1;
    d.element_log2 = 3;
    d.swizzle = 3;
    d.source = 0x89abcdefu; // Structural u32, not a trusted source aperture.
    d.axes[0] = Axis{255, 255, -256, 0xfedcba98u};
    d.out_of_bounds_fill = 0x88776655a1b2c3d4ull;
    d.expected_bytes = 0x3fff;
    return d;
}

Descriptor image() {
    Descriptor d{};
    d.rank = 5;
    d.element_log2 = 1;
    d.swizzle = 2;
    d.im2col = true;
    d.source = 0x76543210u;
    d.axes = {Axis{17, 2, 255, 0x11223344u}, Axis{31, 3, -256, 0x55667788u},
              Axis{7, 4, -1, 0x99aabbccu}, Axis{5, 5, 0, 0xddeeff01u},
              Axis{0, 6, 1, 0x02030405u}};
    d.out_of_bounds_fill = 0x0102030405060708ull;
    d.expected_bytes = 0x1234;
    d.image.batch = 0;
    d.image.step = {0x12, 0x34};
    d.image.dilation = {0x56, 0x78};
    d.image.pad = {0x9a, 0xbc};
    return d;
}

Descriptor deflate() {
    Descriptor d{};
    d.rank = 1;
    d.swizzle = 1;
    d.compressed = true;
    d.codec = Codec::deflate_raw;
    d.source = 0x20;
    d.axes[0] = Axis{0, 1, 255, 0};
    d.out_of_bounds_fill = 0x1020304050607080ull;
    d.expected_bytes = 1;
    d.input_bytes = 0xfedcba98u;
    return d;
}

bool same(const Descriptor& a, const Descriptor& b) {
    if (a.source != b.source || a.out_of_bounds_fill != b.out_of_bounds_fill
        || a.expected_bytes != b.expected_bytes || a.input_bytes != b.input_bytes
        || a.rank != b.rank || a.element_log2 != b.element_log2 || a.swizzle != b.swizzle
        || a.im2col != b.im2col || a.compressed != b.compressed || a.codec != b.codec
        || a.image.batch != b.image.batch || a.image.step != b.image.step
        || a.image.dilation != b.image.dilation || a.image.pad != b.image.pad)
        return false;
    for (std::size_t i = 0; i < a.axes.size(); ++i) {
        const auto& l = a.axes[i];
        const auto& r = b.axes[i];
        if (l.shape != r.shape || l.extent != r.extent || l.origin != r.origin || l.stride != r.stride)
            return false;
    }
    return true;
}

WireRecord wire_canary() {
    WireRecord r{};
    for (std::size_t i = 0; i < r.size(); ++i)
        r[i] = static_cast<std::uint8_t>(19u + i * 73u);
    return r;
}

// Widened, visibly nonzero fields, not dependent on any valid input object.
Descriptor descriptor_canary() {
    Descriptor d{};
    d.source = 0xabcdef12356789ffull;
    d.axes = {Axis{601, 701, -801, 0x901ull}, Axis{602, 702, -802, 0x902ull},
              Axis{603, 703, -803, 0x903ull}, Axis{604, 704, -804, 0x904ull},
              Axis{605, 705, -805, 0x905ull}};
    d.out_of_bounds_fill = 0xf1e2d3c4b5a6978full;
    d.expected_bytes = 0x12345678u;
    d.input_bytes = 0x9abcdef0u;
    d.image.batch = 0x104;
    d.image.step = {0x105, 0x106};
    d.image.dilation = {0x107, 0x108};
    d.image.pad = {0x109, 0x10a};
    d.rank = 0xa5;
    d.element_log2 = 0x3c;
    d.swizzle = 0xc3;
    d.im2col = true;
    d.compressed = true;
    d.codec = Codec::snappy_block;
    return d;
}

void golden(const Descriptor& d, const WireRecord& expected, const char* name) {
    ++counts.golden;
    CHECK(le::validate(d) == S::ok, name);
    auto wire = wire_canary();
    CHECK(le::encode(d, wire) == S::ok, name);
    CHECK(wire == expected, name);
    auto decoded = descriptor_canary();
    CHECK(le::decode(expected, decoded) == S::ok, name);
    CHECK(same(decoded, d), name);
}

void deny_decoding(const WireRecord& r, S expected, const char* name) {
    ++counts.wire_denials;
    const auto before = descriptor_canary();
    auto out = before;
    const auto got = le::decode(r, out);
    if (got != expected)
        std::fprintf(stderr, "decode expected %s, got %s\n", le::status_name(expected), le::status_name(got));
    CHECK(got == expected, name);
    CHECK(same(out, before), name);
}

void deny_encoding(const Descriptor& d, S expected, const char* name) {
    ++counts.encode_denials;
    const auto before = wire_canary();
    auto out = before;
    CHECK(le::validate(d) == expected, name);
    const auto got = le::encode(d, out);
    if (got != expected)
        std::fprintf(stderr, "encode expected %s, got %s\n", le::status_name(expected), le::status_name(got));
    CHECK(got == expected, name);
    CHECK(out == before, name);
}

struct ByteEdit {
    std::size_t offset;
    std::uint8_t byte;
};

void wire_case(const char* name, const WireRecord& original, S s, std::initializer_list<ByteEdit> edits) {
    auto r = original;
    for (const auto e : edits)
        r[e.offset] = e.byte;
    CHECK(r != original, name);
    deny_decoding(r, s, name);
}

template<typename Edit>
void host_case(const char* name, Descriptor d, S s, Edit edit) {
    edit(d);
    deny_encoding(d, s, name);
}

void literal_goldens() {
    golden(affine(), affine_bytes, "rank-1 sign extension, fill, widths");
    golden(image(), image_bytes, "rank-5 im2col axis order and zero batch");
    golden(deflate(), deflate_bytes, "raw DEFLATE permits zero active shape");
    auto d = deflate();
    auto r = deflate_bytes;
    d.codec = Codec::lz4_block;
    r[7] = 0x09;
    golden(d, r, "LZ4 compression selector");
    d.codec = Codec::snappy_block;
    r[7] = 0x19;
    golden(d, r, "Snappy compression selector");
}

void malformed_wire() {
    const auto& a = affine_bytes;
    const auto& i = image_bytes;
    const auto& c = deflate_bytes;
    for (std::size_t j = 0; j < 4; ++j)
        wire_case("each magic byte", a, S::bad_magic, {{j, 0}});
    for (const auto version : {std::uint8_t{0}, std::uint8_t{2}, std::uint8_t{255}})
        wire_case("unknown version", a, S::bad_version, {{4, version}});
    wire_case("reserved flag bit 6", a, S::reserved_bits, {{7, 0x43}});
    wire_case("reserved flag bit 7", a, S::reserved_bits, {{7, 0x83}});
    for (std::size_t j = 116; j < 128; ++j)
        wire_case("each reserved tail byte", a, S::reserved_bits, {{j, 1}});

    wire_case("rank zero", a, S::bad_rank_or_element, {{5, 0}});
    wire_case("rank six", i, S::bad_rank_or_element, {{5, 6}});
    wire_case("element four", a, S::bad_rank_or_element, {{6, 4}});
    wire_case("source high byte alias", a, S::field_width, {{12, 1}});
    wire_case("shape high byte alias", a, S::field_width, {{17, 1}});
    wire_case("extent high byte alias", a, S::field_width, {{27, 1}});
    wire_case("stride 33rd bit alias", a, S::field_width, {{60, 1}});
    wire_case("stride 48th bit alias", a, S::field_width, {{61, 0x80}});
    wire_case("origin +256", i, S::field_width, {{36, 0}, {37, 1}});
    wire_case("origin -257", a, S::field_width, {{36, 0xff}, {37, 0xfe}});
    wire_case("origin -256 without sign extension", a, S::field_width, {{38, 0}, {39, 0}});
    wire_case("expected bytes zero", a, S::bad_expected_bytes, {{94, 0}, {95, 0}});
    wire_case("expected bytes 14-bit overflow", a, S::bad_expected_bytes, {{94, 0}, {95, 0x40}});

    wire_case("ordinary active shape zero", a, S::noncanonical_axis, {{16, 0}});
    wire_case("compressed active extent zero", c, S::noncanonical_axis, {{26, 0}});
    wire_case("inactive shape", a, S::noncanonical_axis, {{18, 1}});
    wire_case("inactive extent", a, S::noncanonical_axis, {{28, 1}});
    wire_case("inactive origin", a, S::noncanonical_axis, {{40, 1}});
    wire_case("inactive stride", a, S::noncanonical_axis, {{62, 1}});
    wire_case("final inactive axis is checked", a, S::noncanonical_axis, {{84, 1}});

    wire_case("plain mode codec bits", a, S::bad_compression, {{7, 0x13}});
    wire_case("plain mode input bytes", a, S::bad_compression, {{98, 1}});
    wire_case("reserved compressed codec 3", c, S::bad_compression, {{7, 0x39}});
    wire_case("compressed input zero", c, S::bad_compression, {{98, 0}, {99, 0}, {100, 0}, {101, 0}});
    wire_case("compression with im2col", i, S::bad_image, {{7, 0x0e}, {98, 1}});
    wire_case("plain mode image fields", a, S::bad_image, {{114, 1}});
    wire_case("im2col wrong rank", i, S::bad_image, {{5, 4}});
    wire_case("im2col step zero", i, S::bad_image, {{106, 0}});
    wire_case("im2col dilation zero", i, S::bad_image, {{108, 0}});
    wire_case("im2col batch width alias", i, S::field_width, {{103, 1}});
    wire_case("im2col step width alias", i, S::field_width, {{105, 1}});
    wire_case("im2col dilation width alias", i, S::field_width, {{111, 1}});
    wire_case("im2col pad width alias", i, S::field_width, {{115, 1}});
}

void malformed_descriptors() {
    const auto a = affine();
    const auto i = image();
    const auto c = deflate();
    host_case("empty descriptor", Descriptor{}, S::bad_rank_or_element, [](auto&) {});
    host_case("rank six", i, S::bad_rank_or_element, [](auto& d) { d.rank = 6; });
    host_case("element four", a, S::bad_rank_or_element, [](auto& d) { d.element_log2 = 4; });
    host_case("swizzle four", a, S::field_width, [](auto& d) { d.swizzle = 4; });
    host_case("source 32-bit low alias", a, S::field_width, [](auto& d) { d.source |= 1ull << 32; });
    host_case("stride 32-bit low alias", a, S::field_width, [](auto& d) { d.axes[0].stride |= 1ull << 32; });
    host_case("stride beyond even wire u48", a, S::field_width, [](auto& d) { d.axes[0].stride = 1ull << 48; });
    host_case("shape 256", a, S::field_width, [](auto& d) { d.axes[0].shape = 256; });
    host_case("extent 256", a, S::field_width, [](auto& d) { d.axes[0].extent = 256; });
    host_case("origin -257", a, S::field_width, [](auto& d) { d.axes[0].origin = -257; });
    host_case("origin +256", i, S::field_width, [](auto& d) { d.axes[0].origin = 256; });
    host_case("int32 min", a, S::field_width,
              [](auto& d) { d.axes[0].origin = std::numeric_limits<std::int32_t>::min(); });
    host_case("int32 max", a, S::field_width,
              [](auto& d) { d.axes[0].origin = std::numeric_limits<std::int32_t>::max(); });
    host_case("expected zero", a, S::bad_expected_bytes, [](auto& d) { d.expected_bytes = 0; });
    host_case("expected upper", a, S::bad_expected_bytes, [](auto& d) { d.expected_bytes = 0x4000; });
    host_case("expected high alias", a, S::bad_expected_bytes, [](auto& d) { d.expected_bytes |= 1u << 31; });
    host_case("physical shape empty", a, S::noncanonical_axis, [](auto& d) { d.axes[0].shape = 0; });
    host_case("compressed extent empty", c, S::noncanonical_axis, [](auto& d) { d.axes[0].extent = 0; });
    host_case("im2col physical shape empty", i, S::noncanonical_axis, [](auto& d) { d.axes[3].shape = 0; });
    host_case("im2col active nonphysical extent empty", i, S::noncanonical_axis, [](auto& d) { d.axes[4].extent = 0; });
    host_case("inactive shape garbage", a, S::noncanonical_axis, [](auto& d) { d.axes[1].shape = 1; });
    host_case("inactive extent garbage", a, S::noncanonical_axis, [](auto& d) { d.axes[2].extent = 1; });
    host_case("inactive signed garbage", a, S::noncanonical_axis, [](auto& d) { d.axes[3].origin = -1; });
    host_case("inactive stride garbage", a, S::noncanonical_axis, [](auto& d) { d.axes[4].stride = 1; });
    host_case("compressed no input", c, S::bad_compression, [](auto& d) { d.input_bytes = 0; });
    host_case("unknown compression selector", c, S::bad_compression, [](auto& d) { d.codec = static_cast<Codec>(3); });
    host_case("invalid host enum byte", c, S::bad_compression, [](auto& d) { d.codec = static_cast<Codec>(255); });
    host_case("plain input bytes", a, S::bad_compression, [](auto& d) { d.input_bytes = 1; });
    host_case("plain codec", a, S::bad_compression, [](auto& d) { d.codec = Codec::snappy_block; });
    host_case("im2col with compression", i, S::bad_image, [](auto& d) { d.compressed = true; d.input_bytes = 1; });
    host_case("im2col rank four", i, S::bad_image, [](auto& d) { d.rank = 4; d.axes[4] = {}; });
    host_case("im2col batch overflow", i, S::field_width, [](auto& d) { d.image.batch = 256; });
    host_case("unselected image batch", a, S::bad_image, [](auto& d) { d.image.batch = 1; });
    for (std::size_t axis = 0; axis < 2; ++axis) {
        host_case("unselected image step", a, S::bad_image, [axis](auto& d) { d.image.step[axis] = 1; });
        host_case("unselected image dilation", a, S::bad_image, [axis](auto& d) { d.image.dilation[axis] = 1; });
        host_case("unselected image pad", a, S::bad_image, [axis](auto& d) { d.image.pad[axis] = 1; });
        host_case("im2col step zero", i, S::bad_image, [axis](auto& d) { d.image.step[axis] = 0; });
        host_case("im2col dilation zero", i, S::bad_image, [axis](auto& d) { d.image.dilation[axis] = 0; });
        host_case("im2col step overflow", i, S::field_width, [axis](auto& d) { d.image.step[axis] = 256; });
        host_case("im2col dilation overflow", i, S::field_width, [axis](auto& d) { d.image.dilation[axis] = 256; });
        host_case("im2col pad overflow", i, S::field_width, [axis](auto& d) { d.image.pad[axis] = 256; });
    }
}

struct Prng {
    std::uint64_t state = 0x687d9e17b5612f3dull;

    std::uint64_t next() {
        state ^= state << 13;
        state ^= state >> 7;
        state ^= state << 17;
        return state;
    }

    std::uint32_t pick(std::uint32_t exclusive) { return static_cast<std::uint32_t>(next() % exclusive); }

    std::uint16_t byte() { return static_cast<std::uint16_t>(pick(256)); }

    std::uint16_t positive_byte() { return static_cast<std::uint16_t>(1u + pick(255)); }
};

Descriptor generated(Prng& rng, unsigned trial) {
    Descriptor d{};
    d.compressed = trial % 3 == 1;
    d.im2col = trial % 3 == 2;
    d.rank = static_cast<std::uint8_t>(d.im2col ? 5u : 1u + (trial / 3) % 5);
    d.element_log2 = static_cast<std::uint8_t>(rng.pick(4));
    d.swizzle = static_cast<std::uint8_t>(rng.pick(4));
    d.source = static_cast<std::uint32_t>(rng.next());
    d.out_of_bounds_fill = rng.next();
    d.expected_bytes = 1u + rng.pick(0x3fff);
    for (std::size_t j = 0; j < d.rank; ++j) {
        d.axes[j] = Axis{(d.compressed || (d.im2col && j == 4)) ? rng.byte() : rng.positive_byte(),
                         rng.positive_byte(), static_cast<std::int32_t>(rng.pick(512)) - 256,
                         static_cast<std::uint32_t>(rng.next())};
    }
    if (d.compressed) {
        d.input_bytes = static_cast<std::uint32_t>(rng.next()) | 1u;
        d.codec = static_cast<Codec>((trial / 3) % 3);
    }
    if (d.im2col) {
        d.image.batch = rng.byte();
        for (std::size_t j = 0; j < 2; ++j) {
            d.image.step[j] = rng.positive_byte();
            d.image.dilation[j] = rng.positive_byte();
            d.image.pad[j] = rng.byte();
        }
    }
    return d;
}

void randomized() {
    Prng rng{};
    for (unsigned trial = 0; trial < 240; ++trial) {
        const auto d = generated(rng, trial);
        auto r = wire_canary();
        CHECK(le::validate(d) == S::ok, "generated canonical record");
        CHECK(le::encode(d, r) == S::ok, "generated canonical record");
        // Independent byte checks in addition to the round-trip comparison.
        CHECK(r[0] == 'D' && r[1] == 'X' && r[2] == 'A' && r[3] == '2' && r[4] == 1,
              "generated header");
        CHECK(r[5] == d.rank && r[6] == d.element_log2, "generated shape header");
        const unsigned attr = d.swizzle + (d.im2col ? 4u : 0u)
            + (d.compressed ? 8u + 16u * static_cast<unsigned>(d.codec) : 0u);
        CHECK(r[7] == attr, "generated attribute byte");
        CHECK(r[8] == d.source % 256u && r[11] == d.source / 0x1000000u && r[12] == 0 && r[15] == 0,
              "generated little-endian source");
        const std::size_t axis = (trial / 3) % d.rank;
        const auto a = d.axes[axis];
        CHECK(r[16 + 2 * axis] == a.shape && r[17 + 2 * axis] == 0
                  && r[26 + 2 * axis] == a.extent && r[27 + 2 * axis] == 0,
              "generated exact dimensional byte");
        CHECK(r[36 + 4 * axis] == static_cast<std::uint32_t>(a.origin) % 256u
                  && r[39 + 4 * axis] == (a.origin < 0 ? 0xffu : 0u),
              "generated signed origin");
        CHECK(r[56 + 6 * axis] == a.stride % 256u && r[59 + 6 * axis] == a.stride / 0x1000000u
                  && r[60 + 6 * axis] == 0 && r[61 + 6 * axis] == 0,
              "generated 48-bit stride");
        CHECK(r[86] == d.out_of_bounds_fill % 256u && r[93] == d.out_of_bounds_fill / 0x100000000000000ull,
              "generated full-width fill");
        for (std::size_t j = 116; j < 128; ++j)
            CHECK(r[j] == 0, "generated reserved tail");

        auto out = descriptor_canary();
        CHECK(le::decode(r, out) == S::ok, "generated decode");
        CHECK(same(d, out), "generated field preservation");
        ++counts.random_valid;

        // Exactly one violated invariant. In particular, these high-bit
        // aliases preserve the otherwise legal low bits, except extent zero.
        // Cycle each mutation through all three modes.
        switch ((trial / 3) % 6) {
        case 0:
            r[116 + rng.pick(12)] = static_cast<std::uint8_t>(rng.positive_byte());
            deny_decoding(r, S::reserved_bits, "generated reserved violation");
            break;
        case 1:
            r[12 + rng.pick(4)] = static_cast<std::uint8_t>(rng.positive_byte());
            deny_decoding(r, S::field_width, "generated source width alias");
            break;
        case 2:
            r[95] |= 0x40;
            deny_decoding(r, S::bad_expected_bytes, "generated expected width alias");
            break;
        case 3:
            r[26 + 2 * axis] = 0;
            deny_decoding(r, S::noncanonical_axis, "generated empty active extent");
            break;
        case 4:
            r[4] = static_cast<std::uint8_t>(2u + rng.pick(254));
            deny_decoding(r, S::bad_version, "generated unsupported version");
            break;
        case 5:
            r[60 + 6 * axis] = 1;
            deny_decoding(r, S::field_width, "generated stride width alias");
            break;
        }
        host_case("generated same-low-bits extent alias", d, S::field_width,
                  [axis](auto& bad) { bad.axes[axis].extent |= 0x100; });
        counts.random_denials += 2;
    }
}

} // namespace

int main() {
    literal_goldens();
    malformed_wire();
    malformed_descriptors();
    randomized();
    std::printf("PASS dxa_le128_host checks=%u golden=%u wire_denials=%u encode_denials=%u "
                "random_valid=%u random_denials=%u\n",
                counts.checks, counts.golden, counts.wire_denials, counts.encode_denials,
                counts.random_valid, counts.random_denials);
}
