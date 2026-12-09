// SPDX-License-Identifier: Apache-2.0
#include "dxa_le128_tool.h"

#include "dxa_le128.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <sstream>
#include <string>
#include <string_view>
#include <vector>

namespace wire = vortex::dxa::le128;
namespace cli = vortex::dxa::le128::tool;

namespace {

unsigned checks = 0;
unsigned cases = 0;

void check(bool condition, std::string_view why) {
    ++checks;
    if (!condition) {
        std::cerr << "P175 case " << cases << ", check " << checks << ": " << why << '\n';
        std::exit(1);
    }
}

using Args = std::vector<const char*>;
struct Reply { int code; std::string out; std::string err; };

Reply run(const Args& args) {
    ++cases;
    std::ostringstream out, err;
    const int code = cli::run(static_cast<int>(args.size()), args.data(), out, err);
    return {code, out.str(), err.str()};
}

Args pack(const char* source, const char* extent, const char* width, const char* input) {
    return {"dxa-le128","pack-lz4","--source",source,"--extent",extent,"--element-bits",width,"--input-bytes",input};
}

wire::Descriptor decode(const Reply& r, wire::Codec codec) {
    check(r.code == 0 && r.err.empty() && r.out.size() == 128, "exact binary-only result");
    wire::WireRecord raw{};
    std::copy(r.out.begin(), r.out.end(), reinterpret_cast<char*>(raw.data()));
    wire::Descriptor d{};
    check(wire::decode(raw, d) == wire::WireStatus::ok, "stock host canonical decoder accepts result");
    check(d.rank == 1 && d.compressed && d.codec == codec && d.swizzle == 0 && !d.im2col
          && d.axes[0].shape == 0 && d.axes[0].origin == 0 && d.axes[0].stride == 0
          && d.out_of_bounds_fill == 0, "codec is distinct from plain mode and affine fields stay zero");
    return d;
}

void reject(const Args& args, std::string_view diagnostic) {
    const auto r = run(args);
    check(r.code == 2 && r.out.empty() && r.err.find(diagnostic) != std::string::npos, diagnostic);
}

void check_records() {
    // P175 B record, independent full LE128 layout including every zero.
    wire::WireRecord expected{};
    constexpr std::array<std::uint8_t, 12> head{
        0x44,0x58,0x41,0x32, 0x01,0x01,0x02,0x08, 0xf1,0x05,0x00,0x00
    };
    std::copy(head.begin(), head.end(), expected.begin());
    expected[26] = 9;
    expected[94] = 36;
    expected[98] = 15;
    auto b_args = pack("0x5f1","09","32","0xf");
    const auto b = run(b_args);
    const auto d = decode(b, wire::Codec::lz4_block);
    check(b.out == std::string(reinterpret_cast<const char*>(expected.data()), expected.size())
          && d.source == 0x5f1 && d.input_bytes == 15 && d.expected_bytes == 36,
          "LZ4 attr 08, little-endian byte counts and full B image match");
    b_args[1] = "pack-snappy";
    const auto snappy = run(b_args);
    const auto s = decode(snappy, wire::Codec::snappy_block);
    expected[7] = 0x18;
    check(snappy.out == std::string(reinterpret_cast<const char*>(expected.data()), expected.size())
          && s.input_bytes == d.input_bytes, "same Snappy tuple differs only in codec bits");

    const auto a = decode(run(pack("0X23C","12","16","12")), wire::Codec::lz4_block);
    check(a.source == 0x23c && a.element_log2 == 1 && a.expected_bytes == 24 && a.input_bytes == 12,
          "actual P175 A compressed length independent of output size");
    const auto outside = decode(run(pack("0x480","1","8","385")), wire::Codec::lz4_block);
    check(outside.expected_bytes == 1 && outside.input_bytes == 385, "no stock aperture decision in authoring");
    const auto max = decode(run(pack("0xffffffff","36","8","4294967295")), wire::Codec::lz4_block);
    check(max.source == 0xffffffffu && max.input_bytes == 0xffffffffu && max.expected_bytes == 36,
          "full canonical widths without source-plus-input arithmetic");

    ++cases;
    std::istringstream in(b.out, std::ios::binary);
    std::ostringstream text, err;
    check(cli::inspect(in, text, err) == 0 && err.str().empty(), "unchanged inspect consumes LZ4 result");
    check(text.str() == "format=le128\nrank=1\nelement_bits=32\nsource=0x5f1\nfill=0x0\nexpected_bytes=36\n"
          "swizzle=0\nim2col=no\ncompressed=yes\ncodec=lz4-block\ninput_bytes=15\n"
          "axis[0] shape=0 extent=9 origin=0 stride=0\n", "inspect distinguishes raw LZ4 from plain or Snappy");

    const auto help = run({"dxa-le128","pack-lz4","--help"});
    check(help.code == 0 && help.err.empty() && help.out.find("raw LZ4 block (not an LZ4 frame)") != std::string::npos,
          "subcommand advertises raw block, not a container");
}

void check_denials() {
    for (const auto* opt : {"--shape","--origin","--stride","--fill","--codec","--expected-bytes","--payload"}) {
        auto args = pack("0x23c","12","16","12");
        args.insert(args.end(), {opt,"0"});
        reject(args, "unknown pack-lz4 option");
    }
    auto args = pack("0x23c","12","16","12");
    args.insert(args.end(), {"--source","0x23c"});
    reject(args, "repeated option --source");
    args = pack("0x23c","12","16","12");
    args.pop_back();
    reject(args, "missing value for --input-bytes");
    args.pop_back();
    reject(args, "missing required option --input-bytes");
    for (const auto* len : {"0","4294967296","0x100000000"})
        reject(pack("0x23c","12","16",len), "--input-bytes must be 1 to 4294967295");
    for (const auto* len : {"+12","-1","0x","12junk"," 12"})
        reject(pack("0x23c","12","16",len), "invalid number for --input-bytes");
    reject(pack("0x100000000","12","16","12"), "field-width");
    reject(pack("0x23c","19","16","12"), "result must be 1 to 36 bytes");
    reject(pack("0x23c","12","64","12"), "--element-bits must be 8, 16, or 32");
}

} // namespace

int main() {
    check_records();
    check_denials();
    std::cout << "P175_LE128_LZ4_TOOL_PASS checks=" << checks << " cases=" << cases << '\n';
}
