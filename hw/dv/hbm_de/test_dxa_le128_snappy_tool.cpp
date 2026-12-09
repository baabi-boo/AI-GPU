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
        std::cerr << "P174 case " << cases << ", check " << checks << ": " << why << '\n';
        std::exit(1);
    }
}

struct Reply {
    int status;
    std::string bytes;
    std::string err;
};
using Args = std::vector<const char*>;

Reply run(const Args& args) {
    ++cases;
    std::ostringstream out, err;
    const auto status = cli::run(static_cast<int>(args.size()), args.data(), out, err);
    return {status, out.str(), err.str()};
}

Args pack(const char* source, const char* extent, const char* bits, const char* bytes) {
    return {"dxa-le128", "pack-snappy", "--source", source, "--extent", extent,
            "--element-bits", bits, "--input-bytes", bytes};
}

wire::Descriptor checked(const Reply& r) {
    check(r.status == 0 && r.err.empty(), "pack succeeds without diagnostics");
    check(r.bytes.size() == 128, "exact binary record size");
    wire::WireRecord raw{};
    std::copy(r.bytes.begin(), r.bytes.end(), reinterpret_cast<char*>(raw.data()));
    wire::Descriptor d{};
    check(wire::decode(raw, d) == wire::WireStatus::ok, "actual canonical decoder accepts output");
    check(d.rank == 1 && d.compressed && d.codec == wire::Codec::snappy_block && !d.im2col
          && d.swizzle == 0 && d.out_of_bounds_fill == 0
          && d.axes[0].shape == 0 && d.axes[0].origin == 0 && d.axes[0].stride == 0,
          "only Snappy's size and rank fields are live");
    return d;
}

void denied(const Args& args, std::string_view why) {
    const auto r = run(args);
    check(r.status == 2 && r.bytes.empty(), "bad argument never publishes stdout");
    check(r.err.find(why) != std::string::npos, why);
}

void valid() {
    // Independent full record for P173 B: byte offsets, LE values and every
    // unused byte are checked without using the production encoder as oracle.
    wire::WireRecord expected{};
    constexpr std::array<std::uint8_t, 12> start{
        0x44,0x58,0x41,0x32, 0x01,0x01,0x02,0x18, 0xf6,0x05,0x00,0x00
    };
    std::copy(start.begin(), start.end(), expected.begin());
    expected[26] = 9;
    expected[94] = 36;
    expected[98] = 10;
    auto r = run({"dxa-le128","pack-snappy","--input-bytes","0x0a","--extent","09",
                  "--source","0X5f6","--element-bits","32"});
    const auto b = checked(r);
    check(r.bytes == std::string(reinterpret_cast<const char*>(expected.data()), expected.size()),
          "binary flags/endian/shape and all canonical zeros match independent golden");
    check(b.source == 0x5f6 && b.element_log2 == 2 && b.expected_bytes == 36 && b.input_bytes == 10,
          "P173 B is represented exactly");

    const auto a = checked(run(pack("0x23f", "12", "16", "9")));
    check(a.source == 0x23f && a.element_log2 == 1 && a.axes[0].extent == 12
          && a.expected_bytes == 24 && a.input_bytes == 9, "P173 A is represented exactly");

    const auto span = checked(run(pack("0x480", "1", "8", "385")));
    check(span.source == 0x480 && span.element_log2 == 0 && span.expected_bytes == 1
          && span.input_bytes == 385, "structural output preserves a count stock must reject");

    const auto max = checked(run(pack("4294967295", "36", "8", "0xffffffff")));
    check(max.source == 0xffffffffu && max.input_bytes == 0xffffffffu && max.expected_bytes == 36,
          "full independent wire widths, not geometry or wrapped sum validation");

    ++cases;
    std::istringstream input(r.bytes, std::ios::binary);
    std::ostringstream out, err;
    check(cli::inspect(input, out, err) == 0 && err.str().empty(), "pack interoperates with unchanged inspect");
    check(out.str() == "format=le128\nrank=1\nelement_bits=32\nsource=0x5f6\nfill=0x0\nexpected_bytes=36\n"
          "swizzle=0\nim2col=no\ncompressed=yes\ncodec=snappy-block\ninput_bytes=10\n"
          "axis[0] shape=0 extent=9 origin=0 stride=0\n", "exact inspect fields for original packed bytes");

    r = run({"dxa-le128","pack-snappy","--help"});
    check(r.status == 0 && r.err.empty() && r.bytes.find("raw Snappy block") != std::string::npos
          && r.bytes.find("not the image size") != std::string::npos, "subcommand help declares file-independent scope");
}

void invalid() {
    for (const auto* opt : {"--shape","--origin","--stride","--fill","--codec","--compressed","--expected-bytes"}) {
        auto args = pack("0x23f","12","16","9");
        args.insert(args.end(), {opt,"0"});
        denied(args,"unknown pack-snappy option");
    }
    auto args = pack("0x23f","12","16","9");
    args.insert(args.end(), {"--input-bytes","9"});
    denied(args,"repeated option --input-bytes");
    args = pack("0x23f","12","16","9");
    args.insert(args.end(), {"--extent","12"});
    denied(args,"repeated option --extent");
    args = pack("0x23f","12","16","9");
    args.pop_back();
    denied(args,"missing value for --input-bytes");
    args.pop_back();
    denied(args,"missing required option --input-bytes");
    args = pack("0x23f","12","16","9");
    args.erase(args.begin()+2,args.begin()+4);
    denied(args,"missing required option --source");

    for (const auto* bad : {"0","4294967296","0x100000000"})
        denied(pack("0x23f","12","16",bad),"--input-bytes must be 1 to 4294967295");
    for (const auto* bad : {"","-1","+1","0x","2B","9 ","18446744073709551616"})
        denied(pack("0x23f","12","16",bad),"invalid number for --input-bytes");
    denied(pack("0x100000000","12","16","9"),"field-width");
    denied(pack("0x23f","12","64","9"),"--element-bits must be 8, 16, or 32");
    denied(pack("0x23f","19","16","9"),"result must be 1 to 36 bytes");
    denied(pack("0x23f","0","32","9"),"result must be 1 to 36 bytes");
    denied(pack("0x23f","65536","8","9"),"field-width:");
    denied({"dxa-le128","pack","--source","0x23f","--shape","1","--extent","1",
            "--element-bits","8","--input-bytes","9"}, "unknown pack option");
}

} // namespace

int main() {
    valid();
    invalid();
    std::cout << "P174_LE128_SNAPPY_TOOL_PASS checks=" << checks << " cases=" << cases << '\n';
}
