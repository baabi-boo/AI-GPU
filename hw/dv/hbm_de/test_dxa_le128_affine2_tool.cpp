// SPDX-License-Identifier: Apache-2.0
#include "dxa_le128_tool.h"

#include "dxa_le128.h"

#include <algorithm>
#include <array>
#include <cstddef>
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
void check(bool ok, std::string_view detail) {
    ++checks;
    if (!ok) {
        std::cerr << "P177 case " << cases << ", check " << checks << ": " << detail << '\n';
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

Args b_args() {
    return {"dxa-le128","pack-affine2","--source","0x597","--element-bits","32","--shape0","3","--shape1","4",
            "--extent0","3","--extent1","3","--stride0","7","--stride1","29","--origin0","1","--origin1","-1",
            "--fill","0x8899aabbcc5a7d03"};
}
void change(Args& args, const char* flag, const char* value) {
    for (std::size_t i = 2; i < args.size(); i += 2)
        if (std::string_view(args[i]) == flag) {
            args[i + 1] = value;
            return;
        }
    std::abort(); // Test typo, not a CLI rejection.
}

wire::Descriptor decode(const Reply& r) {
    check(r.status == 0 && r.err.empty() && r.out.size() == 128, "binary record only");
    wire::WireRecord w{};
    std::copy(r.out.begin(), r.out.end(), reinterpret_cast<char*>(w.data()));
    wire::Descriptor d{};
    check(wire::decode(w, d) == wire::WireStatus::ok, "stock host codec decodes result");
    check(d.rank == 2 && !d.compressed && d.codec == wire::Codec::lz4_block
          && d.input_bytes == 0 && !d.im2col && d.swizzle == 0, "plain rank two, no unrelated authorizations");
    return d;
}

void reject(const Args& args, std::string_view detail) {
    const auto r = run(args);
    check(r.status == 2 && r.out.empty() && r.err.find(detail) != std::string::npos, detail);
}

void records() {
    // Independent full byte layout, not a self-comparison through encode().
    wire::WireRecord golden{};
    constexpr std::array<std::uint8_t, 10> header{0x44,0x58,0x41,0x32,1,2,2,0,0x97,0x05};
    std::copy(header.begin(), header.end(), golden.begin());
    golden[16] = 3; golden[18] = 4;
    golden[26] = 3; golden[28] = 3;
    golden[36] = 1;
    std::fill_n(golden.begin() + 40, 4, std::uint8_t{0xff});
    golden[56] = 7; golden[62] = 29;
    constexpr std::array<std::uint8_t, 9> fill_and_count{0x03,0x7d,0x5a,0xcc,0xbb,0xaa,0x99,0x88,36};
    std::copy(fill_and_count.begin(), fill_and_count.end(), golden.begin() + 86);
    const auto b = run(b_args());
    const auto d = decode(b);
    check(b.out == std::string(reinterpret_cast<const char*>(golden.data()), golden.size())
          && d.source == 0x597 && d.expected_bytes == 36, "exact 128-byte B golden and checked product");

    auto args = b_args();
    change(args,"--source","0x598");
    check(decode(run(args)).source == 0x598, "one-past physical shape stays stock-only admission");
    const auto a = decode(run({"dxa-le128","pack-affine2","--source","0x22a","--element-bits","16","--shape1","3",
        "--shape0","3","--extent0","4","--extent1","3","--stride1","21","--stride0","3","--origin0","-1",
        "--origin1","1","--fill","0x1122334455669bde"}));
    check(a.expected_bytes == 24 && a.axes[0].origin == -1 && a.axes[1].origin == 1
          && a.axes[0].stride == 3 && a.axes[1].stride == 21 && a.axes[0].extent == 4,
          "A permits out-of-bounds tiles and non-natural explicit strides");

    const auto broadcast = decode(run({"dxa-le128","pack-affine2","--source","0xffffffff","--element-bits","8",
        "--shape0","255","--shape1","255","--extent0","6","--extent1","6","--stride0","0","--stride1","0"}));
    check(broadcast.source == 0xffffffffu && broadcast.expected_bytes == 36 && broadcast.axes[1].stride == 0
          && broadcast.axes[0].stride == 0 && broadcast.axes[0].origin == 0 && broadcast.axes[1].origin == 0
          && broadcast.out_of_bounds_fill == 0, "explicit broadcast and default origins/fill");
    args = b_args();
    change(args,"--origin0","-256");
    change(args,"--origin1","255");
    change(args,"--stride1","0xffffffff");
    const auto endpoints = decode(run(args));
    check(endpoints.axes[0].origin == -256 && endpoints.axes[1].origin == 255
          && endpoints.axes[1].stride == 0xffffffffu, "signed endpoints and structural stride width");

    ++cases;
    std::istringstream in(b.out,std::ios::binary);
    std::ostringstream printed, err;
    check(cli::inspect(in,printed,err) == 0 && err.str().empty(), "existing inspect accepts both axes");
    check(printed.str().find("axis[0] shape=3 extent=3 origin=1 stride=7\n"
                             "axis[1] shape=4 extent=3 origin=-1 stride=29\n") != std::string::npos,
          "inspect retains actual axis order/fields");
}

void invalid() {
    for (const auto* flag : {"--shape","--extent","--stride","--origin","--codec","--input-bytes","--image"}) {
        auto args = b_args();
        args.insert(args.end(), {flag,"1"});
        reject(args,"unknown pack-affine2 option");
    }
    auto args = b_args();
    args.insert(args.end(), {"--stride0","7"});
    reject(args,"repeated option --stride0");
    args = b_args();
    args.erase(args.begin()+14,args.begin()+16);
    reject(args,"missing required option --stride0");
    args = b_args();
    args.erase(args.begin()+16,args.begin()+18);
    reject(args,"missing required option --stride1");
    args = b_args();
    args.pop_back();
    reject(args,"missing value for --fill");

    struct Invalid { const char* flag; const char* value; const char* detail; };
    constexpr Invalid malformed[] = {
        {"--shape0","0","noncanonical-axis"}, {"--shape1","256","field-width"},
        {"--shape1","65536","field-width:"}, {"--extent0","0","1 to 36 bytes"},
        {"--extent1","4","1 to 36 bytes"}, {"--extent1","65536","field-width:"},
        {"--extent1","18446744073709551615","field-width:"},
        {"--element-bits","64","8, 16, or 32"}, {"--source","0x100000000","field-width"},
        {"--stride0","0x100000000","field-width"}, {"--stride1","-1","invalid number"},
        {"--origin0","-257","field-width"}, {"--origin1","256","field-width"},
        {"--origin1","+1","invalid number"}, {"--extent1","0x","invalid number"}
    };
    for (const auto& item : malformed) {
        args = b_args();
        change(args,item.flag,item.value);
        reject(args,item.detail);
    }
    const auto h = run({"dxa-le128","pack-affine2","--help"});
    check(h.status == 0 && h.err.empty() && h.out.find("axis 0 varies fastest") != std::string::npos
          && h.out.find("Both byte strides are required") != std::string::npos, "layout rules are explicit");
}

} // namespace

int main() {
    records();
    invalid();
    std::cout << "P177_LE128_AFFINE2_TOOL_PASS checks=" << checks << " cases=" << cases << '\n';
}
