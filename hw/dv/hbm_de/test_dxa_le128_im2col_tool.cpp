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
void check(bool condition, std::string_view reason) {
    ++checks;
    if (!condition) {
        std::cerr << "P179 case " << cases << ", check " << checks << ": " << reason << '\n';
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

Args image(const char* source, const char* bits, std::initializer_list<const char*> axes) {
    Args args{"dxa-le128","pack-im2col","--source",source,"--element-bits",bits,
              "--batch","0","--step","1:1","--dilation","1:1"};
    for (const auto* axis : axes)
        args.insert(args.end(), {"--axis",axis});
    return args;
}

Args job_a() {
    return {"dxa-le128","pack-im2col","--source","0x218","--element-bits","8",
            "--axis","2:2:1","--axis","4:2:3:1","--axis","5:2:13","--axis","2:2:71:-1","--axis","0:2:0",
            "--batch","1","--step","2:3","--dilation","1:2","--pad","2:1","--fill","0xe7"};
}

Args job_b(const char* source) {
    return {"dxa-le128","pack-im2col","--source",source,"--element-bits","16",
            "--axis","2:2:3","--axis","4:3:7","--axis","4:1:28:1","--axis","2:1:111:1","--axis","0:3:0:-1",
            "--batch","0","--step","2:1","--dilation","1:2","--pad","1:0","--fill","0xab95"};
}

void change(Args& args, const char* flag, const char* value) {
    for (std::size_t i = 2; i < args.size(); i += 2)
        if (std::string_view(args[i]) == flag) {
            args[i + 1] = value;
            return;
        }
    std::abort();
}

wire::Descriptor decode(const Reply& r) {
    check(r.status == 0 && r.err.empty() && r.out.size() == 128, "one exact binary record");
    wire::WireRecord w{};
    std::copy(r.out.begin(), r.out.end(), reinterpret_cast<char*>(w.data()));
    wire::Descriptor d{};
    check(wire::decode(w, d) == wire::WireStatus::ok, "existing codec decodes record");
    check(d.rank == 5 && d.im2col && !d.compressed && d.swizzle == 0 && d.input_bytes == 0
          && d.codec == wire::Codec::lz4_block && d.axes[4].shape == 0 && d.axes[4].stride == 0,
          "image mode only with zero dummy shape/stride");
    return d;
}

void denied(const Args& args, std::string_view detail) {
    const auto r = run(args);
    check(r.status == 2 && r.out.empty() && r.err.find(detail) != std::string::npos, detail);
}

void records() {
    // Independent complete LE128 layout for A; do not use encode as oracle.
    wire::WireRecord raw{};
    constexpr std::array<std::uint8_t, 10> head{0x44,0x58,0x41,0x32,1,5,0,4,0x18,0x02};
    std::copy(head.begin(),head.end(),raw.begin());
    constexpr std::array<std::uint8_t, 5> shape{2,4,5,2,0}, stride{1,3,13,71,0};
    for (std::size_t i = 0; i < 5; ++i) {
        raw[16+2*i] = shape[i];
        raw[26+2*i] = 2;
        raw[56+6*i] = stride[i];
    }
    raw[40] = 1;
    std::fill_n(raw.begin()+48,4,std::uint8_t{0xff});
    raw[86] = 0xe7;
    raw[94] = 32;
    raw[102] = 1;
    raw[104] = 2; raw[106] = 3; raw[108] = 1; raw[110] = 2; raw[112] = 2; raw[114] = 1;
    const auto a = run(job_a());
    const auto x = decode(a);
    check(a.out == std::string(reinterpret_cast<const char*>(raw.data()), raw.size()),
          "entire rank-five wire record, attr04, signed origins and image tuple");
    check(x.axes[3].origin == -1 && x.axes[3].shape == 2 && x.axes[3].stride == 71 && x.image.batch == 1,
          "lane 3 preserves independent kernel origin and physical batch geometry");

    const auto b = run(job_b("0x523"));
    const auto y = decode(b);
    check(y.source == 0x523 && y.element_log2 == 1 && y.expected_bytes == 36 && y.axes[4].extent == 3
          && y.axes[4].origin == -1 && y.image.batch == 0 && y.image.step[0] == 2 && y.image.pad[1] == 0,
          "B has a separate active kernel-y origin and exact maximum result");
    check(decode(run(job_b("0x524"))).source == 0x524, "stock span, not host authoring, owns one-past rejection");

    auto args = image("0xffffffff","32",{"1:1:0","1:1:0","1:1:0","1:1:0","0:1:0"});
    change(args,"--batch","0xff");
    change(args,"--step","0xff:255");
    change(args,"--dilation","255:0xFF");
    const auto z = decode(run(args));
    check(z.source == 0xffffffffu && z.image.batch == 255 && z.expected_bytes == 4
          && z.image.step[0] == 255 && z.image.step[1] == 255 && z.image.dilation[1] == 255
          && z.image.pad[0] == 0 && z.image.pad[1] == 0 && z.out_of_bounds_fill == 0,
          "explicit width bounds and optional defaults, no batch or source geometry decision");

    ++cases;
    std::istringstream in(a.out,std::ios::binary);
    std::ostringstream out, err;
    check(cli::inspect(in,out,err) == 0 && err.str().empty(), "unchanged inspect accepts new authoring");
    check(out.str().find("axis[4] shape=0 extent=2 origin=0 stride=0\n"
                         "image batch=1 step=2,3 dilation=1,2 pad=2,1\n") != std::string::npos,
          "inspect reports canonical image fields and the dummy physical lane");
}

void invalid() {
    denied(image("0x218","8",{"1:1:0","1:1:0","1:1:0","1:1:0"}),"exactly five --axis");
    denied(image("0x218","8",{"1:1:0","1:1:0","1:1:0","1:1:0","0:1:0","0:1:0"}),"at most five times");
    denied(image("0x218","8",{"1:1:0","1:1:0","1:1:0","1:1:0","1:1:0"}),"shape and stride must be zero");
    denied(image("0x218","8",{"1:1:0","1:1:0","1:1:0","1:1:0","0:1:1"}),"shape and stride must be zero");
    denied(image("0x218","8",{"0:1:0","1:1:0","1:1:0","1:1:0","0:1:0"}),"noncanonical-axis");
    denied(image("0x218","16",{"1:2:0","1:2:0","1:2:0","1:2:0","0:2:0"}),"1 to 36 bytes");
    for (const auto* flag : {"--batch","--step","--dilation"}) {
        auto args = job_a();
        const auto it = std::find_if(args.begin(),args.end(),[flag](const char* arg) { return std::string_view(arg) == flag; });
        check(it != args.end(), "fixture contains required image field");
        args.erase(it,it+2);
        denied(args,std::string("missing required option ")+flag);
    }
    auto args = job_a();
    args.insert(args.end(),{"--step","2:3"});
    denied(args,"repeated option --step");
    for (const auto* bad : {"1","1:",":1","1:1:1","1:-1","1:+2","1: 2","0x:2","1:18446744073709551616"}) {
        args = job_a();
        change(args,"--step",bad);
        denied(args,"invalid X:Y pair for --step");
    }
    for (const auto* flag : {"--step","--dilation"}) {
        args = job_a();
        change(args,flag,"0:1");
        denied(args,"bad-image");
    }
    args = job_a();
    change(args,"--batch","256");
    denied(args,"field-width");
    change(args,"--batch","65536");
    denied(args,"field-width: --batch");
    args = job_a();
    change(args,"--dilation","1:256");
    denied(args,"field-width");
    args = job_a();
    change(args,"--pad","1:65536");
    denied(args,"field-width: --pad");

    for (const auto* flag : {"--input-bytes","--codec","--swizzle","--shape0"}) {
        args = job_a();
        args.insert(args.end(),{flag,"1"});
        denied(args,"unknown pack-im2col option");
    }
    args = job_a();
    args[1] = "pack-affine";
    denied(args,"unknown pack-affine option");
    const auto help = run({"dxa-le128","pack-im2col","--help"});
    check(help.status == 0 && help.err.empty() && help.out.find("output axes C, OX, OY, KX, KY") != std::string::npos,
          "image axis ordering discoverable");
}

} // namespace

int main() {
    records();
    invalid();
    std::cout << "P179_LE128_IM2COL_TOOL_PASS checks=" << checks << " cases=" << cases << '\n';
}
