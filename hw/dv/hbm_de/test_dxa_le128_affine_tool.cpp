// SPDX-License-Identifier: Apache-2.0
#include "dxa_le128_tool.h"

#include "dxa_le128.h"

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <initializer_list>
#include <iostream>
#include <sstream>
#include <string>
#include <string_view>
#include <vector>

namespace wire = vortex::dxa::le128;
namespace cli = vortex::dxa::le128::tool;

namespace {

unsigned checks = 0, cases = 0;
void check(bool ok, std::string_view reason) {
    ++checks;
    if (!ok) {
        std::cerr << "P178 case " << cases << ", check " << checks << ": " << reason << '\n';
        std::exit(1);
    }
}

using Args = std::vector<const char*>;
struct Reply { int status; std::string out; std::string err; };

Reply run(const Args& args) {
    ++cases;
    std::ostringstream out, err;
    const int status = cli::run(static_cast<int>(args.size()), args.data(), out, err);
    return {status, out.str(), err.str()};
}

Args affine(const char* source, const char* bits, std::initializer_list<const char*> axes) {
    Args args{"dxa-le128","pack-affine","--source",source,"--element-bits",bits};
    for (const auto* axis : axes)
        args.insert(args.end(), {"--axis",axis});
    return args;
}

wire::Descriptor decode(const Reply& r) {
    check(r.status == 0 && r.err.empty() && r.out.size() == 128, "one binary record");
    wire::WireRecord w{};
    std::copy(r.out.begin(), r.out.end(), reinterpret_cast<char*>(w.data()));
    wire::Descriptor d{};
    check(wire::decode(w, d) == wire::WireStatus::ok, "canonical decode");
    check(!d.compressed && !d.im2col && d.swizzle == 0 && d.input_bytes == 0
          && d.codec == wire::Codec::lz4_block, "plain affine record only");
    return d;
}

void denied(const Args& args, std::string_view why) {
    const auto r = run(args);
    check(r.status == 2 && r.out.empty() && r.err.find(why) != std::string::npos, why);
}

void positive() {
    // Independent 128-byte rank-five wire layout for actual P178 A.
    wire::WireRecord golden{};
    constexpr std::array<std::uint8_t,10> head{0x44,0x58,0x41,0x32,1,5,0,0,0x3d,0x02};
    std::copy(head.begin(),head.end(),golden.begin());
    constexpr std::array<std::uint8_t,5> shape{3,2,2,2,2}, stride{1,4,8,16,32};
    for (std::size_t i=0; i<5; ++i) {
        golden[16+2*i] = shape[i];
        golden[26+2*i] = 2;
        golden[56+6*i] = stride[i];
    }
    std::fill_n(golden.begin()+36,4,std::uint8_t{0xff});
    golden[86] = 0xe3;
    golden[94] = 32;
    const auto five = run({"dxa-le128","pack-affine","--axis","3:2:1:-1","--source","0x23d",
        "--axis","2:2:4","--fill","0xe3","--axis","2:2:8","--element-bits","8",
        "--axis","2:2:16","--axis","2:2:32"});
    const auto a = decode(five);
    check(five.out == std::string(reinterpret_cast<const char*>(golden.data()), golden.size()),
          "full independent rank-five byte order and unused zeros");
    check(a.rank == 5 && a.expected_bytes == 32 && a.axes[0].origin == -1 && a.axes[4].stride == 32,
          "repeated flags preserve encounter order through axis 4");

    auto args = affine("0x580","16",{"3:3:3:1","3:2:12:1","3:2:48"});
    args.insert(args.end(),{"--fill","0xf920"});
    const auto three = run(args);
    const auto b = decode(three);
    check(b.rank == 3 && b.expected_bytes == 24 && b.axes[1].origin == 1 && b.axes[2].origin == 0
          && b.axes[2].stride == 48 && b.out_of_bounds_fill == 0xf920, "root B and optional origin");
    args[3] = "0x581";
    check(decode(run(args)).source == 0x581, "preserves stock's one-past full-shape rejection tuple");

    const auto four = decode(run(affine("0x207","16",{"2:2:2","2:2:7","2:2:13","2:2:19"})));
    check(four.rank == 4 && four.expected_bytes == 32 && four.axes[3].stride == 19
          && four.axes[4].shape == 0 && four.axes[4].extent == 0 && four.axes[4].stride == 0
          && four.axes[4].origin == 0, "rank four leaves fifth axis canonical zero");

    const auto one = run(affine("0x23d","32",{"1:1:4"}));
    const auto old1 = run({"dxa-le128","pack","--source","0x23d","--element-bits","32","--shape","1","--extent","1"});
    check(decode(one).rank == 1 && old1.status == 0 && one.out == old1.out, "old rank-one record equivalence");
    const auto two = run(affine("0x597","32",{"3:3:7:1","4:3:29:-1"}));
    const auto old2 = run({"dxa-le128","pack-affine2","--source","0x597","--element-bits","32","--shape0","3",
        "--shape1","4","--extent0","3","--extent1","3","--stride0","7","--stride1","29","--origin0","1","--origin1","-1"});
    check(decode(two).rank == 2 && old2.status == 0 && two.out == old2.out, "old rank-two record equivalence");

    const auto limit = decode(run(affine("4294967295","08",{"0xff:2:0xffffffff:-0x100",
        "0xff:3:0:255","2:3:2","2:2:7","1:1:0"})));
    check(limit.expected_bytes == 36 && limit.source == 0xffffffffu && limit.axes[0].origin == -256
          && limit.axes[0].stride == 0xffffffffu && limit.axes[1].origin == 255 && limit.axes[1].stride == 0,
          "max output, signed endpoints, explicit zero and no window calculation");

    ++cases;
    std::istringstream in(five.out,std::ios::binary);
    std::ostringstream out,err;
    check(cli::inspect(in,out,err) == 0 && err.str().empty(), "unchanged inspect accepts fifth axis");
    check(out.str().find("axis[0] shape=3 extent=2 origin=-1 stride=1\n") != std::string::npos
          && out.str().find("axis[4] shape=2 extent=2 origin=0 stride=32\n") != std::string::npos,
          "true first/last axis inspection");
}

void negative() {
    denied(affine("0x23d","8",{}),"missing required option --axis");
    denied(affine("0x23d","8",{"1:1:0","1:1:0","1:1:0","1:1:0","1:1:0","1:1:0"}),"at most five times");
    for (const auto* bad : {"","1","1:2","1:2:",":1:4","1::4","1:2:4:","1:2:4:0:",
                            "1:2:4:0:1","1:2:-1","1:2:4:+1","1: 2:4","0x:1:2",
                            "1:2:18446744073709551616"}) {
        denied(affine("0x23d","8",{bad}),"invalid --axis");
    }
    denied(affine("0x23d","8",{"0:1:1"}),"noncanonical-axis");
    denied(affine("0x23d","8",{"256:1:1"}),"field-width");
    denied(affine("0x23d","8",{"65536:1:1"}),"field-width: --axis");
    denied(affine("0x23d","8",{"1:65536:1"}),"field-width: --axis");
    denied(affine("0x23d","8",{"1:1:0x100000000"}),"field-width");
    denied(affine("0x23d","8",{"1:1:1:-257"}),"field-width");
    denied(affine("0x23d","8",{"1:1:1:256"}),"field-width");
    denied(affine("0x23d","8",{"1:1:1","1:0:1"}),"result must be 1 to 36 bytes");
    denied(affine("0x23d","8",{"2:3:1","2:3:2","2:2:4","2:2:8","1:2:16"}),"result must be 1 to 36 bytes");
    denied(affine("0x23d","64",{"1:1:1"}),"must be 8, 16, or 32");

    for (const auto* bad : {"--shape0","--origin","--input-bytes","--codec","--extent","--stride1"}) {
        auto args = affine("0x23d","8",{"1:1:0"});
        args.insert(args.end(),{bad,"1"});
        denied(args,"unknown pack-affine option");
    }
    auto args = affine("0x23d","8",{"1:1:0"});
    args.insert(args.end(),{"--fill","0","--fill","0"});
    denied(args,"repeated option --fill");
    args = affine("0x23d","8",{"1:1:0"});
    args.push_back("--axis");
    denied(args,"missing value for --axis");
    denied({"dxa-le128","pack-deflate","--source","0","--extent","1","--element-bits","8","--input-bytes","2",
            "--axis","1:1:0"},"unknown pack-deflate option");

    const auto h = run({"dxa-le128","pack-affine","--help"});
    check(h.status == 0 && h.err.empty() && h.out.find("one to five axes in order") != std::string::npos,
          "repeatable axis syntax is discoverable");
}

} // namespace

int main() {
    positive();
    negative();
    std::cout << "P178_LE128_AFFINE_TOOL_PASS checks=" << checks << " cases=" << cases << '\n';
}
