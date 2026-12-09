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

unsigned checks = 0, cases = 0;
void check(bool condition, std::string_view reason) {
    ++checks;
    if (!condition) {
        std::cerr << "P176 case " << cases << ", check " << checks << ": " << reason << '\n';
        std::exit(1);
    }
}

using Args = std::vector<const char*>;
struct Reply { int status; std::string out; std::string err; };

Reply run(const Args& args) {
    ++cases;
    std::ostringstream out, err;
    const auto status = cli::run(static_cast<int>(args.size()), args.data(), out, err);
    return {status, out.str(), err.str()};
}

Args pack(const char* source, const char* extent, const char* bits, const char* input) {
    return {"dxa-le128","pack-deflate","--source",source,"--extent",extent,"--element-bits",bits,"--input-bytes",input};
}

wire::Descriptor checked(const Reply& reply) {
    check(reply.status == 0 && reply.err.empty() && reply.out.size() == 128, "one binary record");
    wire::WireRecord bytes{};
    std::copy(reply.out.begin(), reply.out.end(), reinterpret_cast<char*>(bytes.data()));
    wire::Descriptor desc{};
    check(wire::decode(bytes, desc) == wire::WireStatus::ok, "valid canonical record");
    check(desc.rank == 1 && desc.compressed && desc.codec == wire::Codec::deflate_raw && !desc.im2col
          && desc.swizzle == 0 && desc.out_of_bounds_fill == 0 && desc.axes[0].shape == 0
          && desc.axes[0].origin == 0 && desc.axes[0].stride == 0, "raw codec and zero affine controls");
    return desc;
}

void reject(const Args& args, std::string_view reason) {
    const auto r = run(args);
    check(r.status == 2 && r.out.empty() && r.err.find(reason) != std::string::npos, reason);
}

void records() {
    auto args = pack("0X5d2","09","0x20","46");
    const auto b = run(args);
    const auto d = checked(b);
    wire::WireRecord golden{};
    constexpr std::array<std::uint8_t,12> head{
        0x44,0x58,0x41,0x32, 0x01,0x01,0x02,0x28, 0xd2,0x05,0x00,0x00
    };
    std::copy(head.begin(), head.end(), golden.begin());
    golden[26] = 9;
    golden[94] = 36;
    golden[98] = 46;
    const auto raw = [&golden] { return std::string(reinterpret_cast<const char*>(golden.data()), golden.size()); };
    check(b.out == raw() && d.source == 0x5d2 && d.expected_bytes == 36 && d.input_bytes == 46,
          "P176 B matches all 128 independent LE bytes including codec and separate lengths");
    for (const auto* mode : {"pack-lz4","pack-snappy"}) {
        args[1] = mode;
        golden[7] = std::string_view(mode) == "pack-lz4" ? std::uint8_t{0x08} : std::uint8_t{0x18};
        const auto other = run(args);
        check(other.status == 0 && other.err.empty() && other.out == raw(), "same compressed tuple changes only codec");
    }

    const auto a = checked(run(pack("0x23e","12","16","10")));
    check(a.source == 0x23e && a.element_log2 == 1 && a.input_bytes == 10 && a.expected_bytes == 24,
          "P176 A uses 16-bit elements and distinct input count");
    const auto outside = checked(run(pack("0x480","1","8","385")));
    check(outside.expected_bytes == 1 && outside.input_bytes == 385, "stock-only span denial remains stock-only");
    const auto max = checked(run(pack("0xffffffff","36","8","4294967295")));
    check(max.source == 0xffffffffu && max.expected_bytes == 36 && max.input_bytes == 0xffffffffu,
          "source and input fields checked independently without truncation");

    ++cases;
    std::istringstream in(b.out, std::ios::binary);
    std::ostringstream out, err;
    check(cli::inspect(in, out, err) == 0 && err.str().empty(), "compatible with unchanged inspect");
    check(out.str() == "format=le128\nrank=1\nelement_bits=32\nsource=0x5d2\nfill=0x0\nexpected_bytes=36\n"
          "swizzle=0\nim2col=no\ncompressed=yes\ncodec=deflate-raw\ninput_bytes=46\n"
          "axis[0] shape=0 extent=9 origin=0 stride=0\n", "inspect reports exact raw codec and sizes");
    const auto help = run({"dxa-le128","pack-deflate","--help"});
    check(help.status == 0 && help.err.empty()
          && help.out.find("raw DEFLATE stream (not zlib or gzip)") != std::string::npos,
          "help explicitly excludes wrappers");
}

void denials() {
    for (const auto* arg : {"--shape","--origin","--stride","--fill","--codec","--gzip","--zlib","--payload"}) {
        auto args = pack("0x23e","12","16","10");
        args.insert(args.end(), {arg,"0"});
        reject(args,"unknown pack-deflate option");
    }
    auto args = pack("0x23e","12","16","10");
    args.insert(args.end(), {"--input-bytes","10"});
    reject(args,"repeated option --input-bytes");
    args = pack("0x23e","12","16","10");
    args.pop_back();
    reject(args,"missing value for --input-bytes");
    args.pop_back();
    reject(args,"missing required option --input-bytes");
    for (const auto* len : {"0","0x100000000"})
        reject(pack("0x23e","12","16",len),"--input-bytes must be 1 to 4294967295");
    for (const auto* len : {"-1","+10","10x","0x","18446744073709551616"})
        reject(pack("0x23e","12","16",len),"invalid number for --input-bytes");
    reject(pack("0x100000000","12","16","10"),"field-width");
    reject(pack("0x23e","10","32","10"),"result must be 1 to 36 bytes");
    reject(pack("0x23e","12","64","10"),"--element-bits must be 8, 16, or 32");
}

} // namespace

int main() {
    records();
    denials();
    std::cout << "P176_LE128_DEFLATE_TOOL_PASS checks=" << checks << " cases=" << cases << '\n';
}
