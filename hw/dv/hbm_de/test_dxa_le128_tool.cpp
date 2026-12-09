// SPDX-License-Identifier: Apache-2.0
#include "dxa_le128_tool.h"

#include "dxa_le128.h"

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <locale>
#include <sstream>
#include <streambuf>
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
        std::cerr << "P172 case " << cases << ", check " << checks << ": " << why << '\n';
        std::exit(1);
    }
}

struct Reply {
    int status;
    std::string out;
    std::string err;
};
using Args = std::vector<const char*>;

Reply invoke(const Args& args) {
    ++cases;
    std::ostringstream out, err;
    const int status = cli::run(static_cast<int>(args.size()), args.data(), out, err);
    return {status, out.str(), err.str()};
}

Args normal() {
    return {"dxa-le128", "pack", "--source", "0x23d", "--shape", "1",
            "--extent", "1", "--element-bits", "32"};
}

void set(Args& args, const char* option, const char* value) {
    for (std::size_t i = 2; i < args.size(); i += 2) {
        if (std::string_view(args[i]) == option) {
            args[i + 1] = value;
            return;
        }
    }
    args.push_back(option);
    args.push_back(value);
}

std::string as_bytes(const wire::WireRecord& wire_record) {
    return {reinterpret_cast<const char*>(wire_record.data()), wire_record.size()};
}

wire::WireRecord golden_record() {
    wire::WireRecord w{};
    constexpr std::array<std::uint8_t, 12> header{
        0x44,0x58,0x41,0x32, 0x01,0x01,0x01,0x00, 0x98,0xba,0xdc,0xfe
    };
    std::copy(header.begin(), header.end(), w.begin());
    w[16] = 0xff;
    w[26] = 0x12;
    w[37] = w[38] = w[39] = 0xff; // -256
    constexpr std::array<std::uint8_t, 4> stride{0x40,0x30,0x20,0x10};
    std::copy(stride.begin(), stride.end(), w.begin() + 56);
    constexpr std::array<std::uint8_t, 9> fill_then_count{0x87,0x96,0xa5,0xb4,0xc3,0xd2,0xe1,0xf0,0x24};
    std::copy(fill_then_count.begin(), fill_then_count.end(), w.begin() + 86);
    return w;
}

class GroupedDigits : public std::numpunct<char> {
    char do_thousands_sep() const override { return '_'; }
    std::string do_grouping() const override { return "\1"; }
};

Reply inspect_bytes(const std::string& bytes) {
    ++cases;
    std::istringstream in(bytes, std::ios::binary);
    std::ostringstream out, err;
    const std::locale grouped(std::locale::classic(), new GroupedDigits);
    in.imbue(grouped);
    out.imbue(grouped);
    const int status = cli::inspect(in, out, err);
    return {status, out.str(), err.str()};
}

void denied(const Reply& r, int wanted, std::string_view detail) {
    check(r.status == wanted, "typed rejection status");
    check(r.out.empty(), "rejected invocation never publishes stdout");
    check(r.err.find(detail) != std::string::npos, detail);
}

wire::Descriptor decode_valid(const Reply& r) {
    check(r.status == 0 && r.err.empty(), "valid pack succeeds without diagnostics");
    check(r.out.size() == 128, "valid pack emits exactly one binary record");
    wire::WireRecord w{};
    std::copy(r.out.begin(), r.out.end(), reinterpret_cast<char*>(w.data()));
    wire::Descriptor d{};
    check(wire::decode(w, d) == wire::WireStatus::ok, "encoded output pays canonical decode");
    return d;
}

void pack_cases() {
    const auto r = invoke({"dxa-le128", "pack", "--stride", "0x10203040",
        "--fill", "0xf0e1d2c3b4a59687", "--origin", "-0X100", "--source", "0XFEDCBA98",
        "--extent", "18", "--shape", "255", "--element-bits", "0x10"});
    check(r.status == 0 && r.err.empty(), "wide canonical pack succeeds");
    check(r.out == as_bytes(golden_record()), "manual full 128-byte golden, including canonical zeros");

    auto d = decode_valid(invoke(normal()));
    check(d.source == 0x23d && d.rank == 1 && d.element_log2 == 2 && d.expected_bytes == 4,
          "plain unaligned source and derived one-element result");
    check(d.axes[0].shape == 1 && d.axes[0].extent == 1 && d.axes[0].stride == 4
          && d.axes[0].origin == 0 && d.out_of_bounds_fill == 0, "field defaults");

    auto args = normal();
    set(args, "--source", "0256");
    set(args, "--element-bits", "8");
    set(args, "--extent", "36");
    set(args, "--stride", "0");
    set(args, "--origin", "255");
    set(args, "--fill", "18446744073709551615");
    d = decode_valid(invoke(args));
    check(d.source == 256 && d.axes[0].stride == 0 && d.element_log2 == 0,
          "leading-zero decimal is not octal; explicit zero stride retained");
    check(d.axes[0].extent == 36 && d.expected_bytes == 36 && d.axes[0].origin == 255
          && d.out_of_bounds_fill == UINT64_MAX, "packed maximum size, positive origin and unsigned fill");

    args = normal();
    set(args, "--extent", "09");
    d = decode_valid(invoke(args));
    check(d.expected_bytes == 36 && d.axes[0].extent == 9 && d.axes[0].shape == 1,
          "width32 inclusive limit with independent shape and extent");

    struct Bad { const char* key; const char* value; const char* detail; };
    constexpr Bad invalid[] = {
        {"--source", "", "invalid number"}, {"--source", " 1", "invalid number"},
        {"--source", "1 ", "invalid number"}, {"--source", "+1", "invalid number"},
        {"--source", "-1", "invalid number"}, {"--source", "0x", "invalid number"},
        {"--source", "0x-1", "invalid number"}, {"--source", "0x2g", "invalid number"},
        {"--source", "1e2", "invalid number"}, {"--source", "000000000000000000000", "invalid number"},
        {"--source", "4294967296", "field-width"}, {"--stride", "0x100000000", "field-width"},
        {"--fill", "18446744073709551616", "invalid number"}, {"--fill", "0x10000000000000000", "invalid number"},
        {"--origin", "-", "invalid number"}, {"--origin", "+1", "invalid number"},
        {"--origin", "--1", "invalid number"}, {"--origin", "-0x", "invalid number"},
        {"--origin", "-2147483648", "field-width"}, {"--origin", "2147483648", "invalid number"},
        {"--origin", "-4294967040", "invalid number"}, {"--origin", "-257", "field-width"},
        {"--origin", "256", "field-width"}, {"--shape", "65537", "field-width"},
        {"--shape", "256", "field-width"}, {"--shape", "0", "noncanonical-axis"},
        {"--extent", "65537", "field-width"}, {"--extent", "0", "1 to 36 bytes"},
        {"--extent", "10", "1 to 36 bytes"}, {"--element-bits", "64", "must be 8, 16, or 32"}
    };
    for (const auto& bad : invalid) {
        args = normal();
        set(args, bad.key, bad.value);
        denied(invoke(args), 2, bad.detail);
    }

    args = normal();
    args.insert(args.end(), {"--source", "0x23d"});
    denied(invoke(args), 2, "repeated option --source");
    args = normal();
    args.insert(args.end(), {"--stride", "4", "--stride", "0"});
    denied(invoke(args), 2, "repeated option --stride");
    args = normal();
    args.push_back("--fill");
    denied(invoke(args), 2, "missing value for --fill");
    args = normal();
    args.insert(args.end(), {"--nonsense", "1"});
    denied(invoke(args), 2, "unknown pack option");
    denied(invoke({"dxa-le128","pack","--shape","1","--extent","1","--element-bits","8"}), 2,
           "missing required option --source");
    denied(invoke({"dxa-le128","pack","raw.le128"}), 2, "unknown pack option");
    denied(invoke({"dxa-le128","bad"}), 2, "unknown command");
    denied(invoke({"dxa-le128"}), 2, "missing command");
    const auto help = invoke({"dxa-le128","--help"});
    check(help.status == 0 && help.err.empty() && help.out.find("128-byte plain rank-one") != std::string::npos,
          "explicit successful help is textual, not a binary record");
}

void inspect_cases() {
    const auto g = golden_record();
    const auto expected = "format=le128\nrank=1\nelement_bits=16\nsource=0xfedcba98\n"
        "fill=0xf0e1d2c3b4a59687\nexpected_bytes=36\nswizzle=0\nim2col=no\ncompressed=no\n"
        "codec=none\ninput_bytes=0\naxis[0] shape=255 extent=18 origin=-256 stride=270544960\n";
    auto r = inspect_bytes(as_bytes(g));
    check(r.status == 0 && r.err.empty() && r.out == expected, "literal inspect output is locale-invariant");

    for (const auto size : {0u, 1u, 127u, 129u, 256u}) {
        auto wrong = as_bytes(g);
        wrong.resize(size);
        denied(inspect_bytes(wrong), 2, "exactly 128 bytes");
    }
    struct Corrupt { std::size_t offset; std::uint8_t byte; const char* detail; };
    constexpr Corrupt corrupt[] = {
        {0, 0x45, "bad-magic"}, {4, 0x02, "bad-version"}, {7, 0x80, "reserved-bits"},
        {116, 0x01, "reserved-bits"}, {127, 0x01, "reserved-bits"}, {12, 0x01, "field-width"},
        {18, 0x01, "noncanonical-axis"}, {7, 0x38, "bad-compression"}, {5, 0x00, "bad-rank-or-element"}
    };
    for (const auto& c : corrupt) {
        auto bad = g;
        bad[c.offset] = c.byte;
        denied(inspect_bytes(as_bytes(bad)), 2, c.detail);
    }

    wire::Descriptor d{};
    d.rank = 2;
    d.element_log2 = 3;
    d.axes[0] = {0, 2, -13, 17};
    d.axes[1] = {0, 1, 0, 48};
    d.expected_bytes = 16;
    d.input_bytes = 7;
    d.swizzle = 2;
    d.compressed = true;
    d.codec = wire::Codec::deflate_raw;
    wire::WireRecord canonical{};
    check(wire::encode(d, canonical) == wire::WireStatus::ok, "stock codec generated separate broad inspect case");
    r = inspect_bytes(as_bytes(canonical));
    check(r.status == 0 && r.err.empty(), "canonical compressed rank2 is inspectable, not packable");
    check(r.out.find("rank=2\nelement_bits=64\n") != std::string::npos
          && r.out.find("expected_bytes=16\nswizzle=2\n") != std::string::npos
          && r.out.find("compressed=yes\ncodec=deflate-raw\ninput_bytes=7\n") != std::string::npos
          && r.out.find("axis[0] shape=0 extent=2 origin=-13 stride=17\n") != std::string::npos
          && r.out.find("axis[1] shape=0 extent=1 origin=0 stride=48\n") != std::string::npos
          && r.out.find("axis[2]") == std::string::npos, "accurate broad inspect fields without invented active axes");

    d = {};
    d.rank = 5;
    d.im2col = true;
    d.expected_bytes = 1;
    for (auto& a : d.axes)
        a = {2,1,0,8};
    d.image = {3, {1,2}, {3,4}, {0,5}};
    check(wire::encode(d, canonical) == wire::WireStatus::ok, "stock codec generated separate image inspect case");
    r = inspect_bytes(as_bytes(canonical));
    check(r.status == 0 && r.err.empty() && r.out.find("im2col=yes\n") != std::string::npos
          && r.out.find("axis[4] shape=2 extent=1 origin=0 stride=8\n") != std::string::npos
          && r.out.find("image batch=3 step=1,2 dilation=3,4 pad=0,5\n") != std::string::npos,
          "canonical inspect preserves image fields");

    denied(invoke({"dxa-le128","inspect","one","two"}), 2, "exactly one file");
    denied(invoke({"dxa-le128","inspect","--bogus"}), 2, "unknown inspect option");
    ++cases;
    std::istringstream broken;
    broken.setstate(std::ios::badbit);
    std::ostringstream no_output, err;
    const auto status = cli::inspect(broken, no_output, err);
    denied({status, no_output.str(), err.str()}, 3, "cannot read record");
}

class RejectingOutput : public std::streambuf {
    std::streamsize xsputn(const char*, std::streamsize) override { return 0; }
};

void output_failure() {
    ++cases;
    const auto args = normal();
    RejectingOutput buffer;
    std::ostream out(&buffer);
    std::ostringstream err;
    const auto status = cli::run(static_cast<int>(args.size()), args.data(), out, err);
    check(status == 3 && err.str().find("cannot write standard output") != std::string::npos,
          "output I/O is not claimed successful");
}

} // namespace

int main() {
    pack_cases();
    inspect_cases();
    output_failure();
    std::cout << "P172_LE128_TOOL_PASS checks=" << checks << " cases=" << cases << '\n';
}
