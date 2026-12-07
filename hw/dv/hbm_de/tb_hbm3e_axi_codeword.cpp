// SPDX-License-Identifier: Apache-2.0
#include "Vtb_hbm3e_axi_codeword_top.h"
#include <verilated.h>

#include <array>
#include <cstddef>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace {
using Byte = std::uint8_t;
using Word = std::uint32_t;
using Mask = std::uint64_t;
using Data = std::array<Byte, 64>;
using Code = std::array<Byte, 72>;

constexpr Word beat_a = 0x1448eca, beat_b = beat_a + 1;
constexpr std::uint64_t addr_a = std::uint64_t(beat_a) * 64;
constexpr unsigned max_cycles = 12000;
constexpr Mask mask_a = 0x8181841081824185ULL, mask_b = 0x6012404242118262ULL;
constexpr Mask remask = 0x8408100820840810ULL;
constexpr unsigned okay = 0, slverr = 2;
// Packed strings are ordered from low wire byte to high (not formatted bus integers).
// Independent SECDED oracle placed each data bit at the next non-power-of-two
// Hamming position and solved the parity checks per 72-bit lane. Symbol oracle
// solved the four GF(256) evaluations on each alternating 36-byte lane,
// independently checked by long division from the roots and by zero syndromes.
enum ImageId : unsigned { A0, B0, A1, B1, A2, B2 };
constexpr std::array<const char*, 6> raw_hex{
    "13385d82a7ccf1163b6085aacff4193e6388add2f71c41668bb0d5fa1f44698eb3d8fd22"
    "476c91b6db00254a6f94b9de03284d7297bce1062b50759abfe4092e",
    "e1c4a78a6d503316f9dcbfa285684b2e11f4d7ba9d806346290cefd2b5987b5e412407ea"
    "cdb09376593c1f02e5c8ab8e7154371afde0c3a6896c4f3215f8dbbe",
    "9d380782a7ccf110456085aacff4833e6322add2f71c416095b0d5fa1f446908b3d8fd22"
    "116c91b6db004f4a6f94b9588d284d7297bce1003550759abfe409a8",
    "e157a78a6d9bac16f9dfbfa285684b4556f4d7ba9a80634629efefd2b598445e417707ea"
    "cdb0cc76593c1f02e5c8548e7187371abae0c3a6896c4f32155364be",
    "9d380782fdccf110456085f0cff4833e6322f7d2f71c413a95b0d5fa1f1e6908b3d8fd78"
    "116c91b6db004f4a3594b9588d284d2897bce10035502f9abfe409f2",
    "e157a78ac89bac16f9dfbf0785684b4556f472ba9a8063e329efefd2b53d445e4177074f"
    "cdb0cc76593c1f0240c8548e718737bfbae0c3a6896cea321553641b"
};
constexpr std::array<const char*, 6> secded_hex{
    "1f01a7cbe02973bc8b5c03acd0ea337d861f1d86b1d5f43d4710b3dd88b65afe07511ac7"
    "958bbb5fc8115ba45bd60da044d21b652e6f9400a5c9dc256f3803dd02aa4ee62f790297",
    "844ef8d4621bd48c0b46cffb576821da12970f41fe5a6e27e098a3c442e1dd742de69e2f"
    "8f44e4407a33eca43bccc5e7c34039f22ac78ec7ea46463ff830d3cd48ed494c05fe365f",
    "6c09e7c0e02973bc88af04acd0ea33fda09f9f26a4d5f43d4710302c89b65afe07519a84"
    "9e8bbb5f48045ba4db5f0de049d21b65aeac6708a5c9dc256f38802c03aa4ee62f7982d4",
    "877eea5462db26ab0bcf7ffbd76821da52a2b245fedaae26e0982346f2fddd742d26912f"
    "0474ee407a332cb33b4cc5e7c340393215470d77f046862ef830534fc8ed494cc51419df",
    "6409e7c0603f73bc082c84ac10fc33fda01f1f26e4def43d47109d2489b65afe87479a04"
    "1d0bbb9f5e045ba45b570de049520d65ae2ce488a509ca256f3800ac03ea45e62f798279",
    "0f7eea5422f226ab0b46fffb774121da5222b9c55e4eae26e05871ce72fddd746d0f91af"
    "8df4eee053332cb3bbc4c5e7c3001032154784f7f0e6af2ef830d344484ddd4cc514d98d"
};
constexpr std::array<const char*, 6> symbol_hex{
    "13385d82a7ccf1163b6085aacff4193e6388add2f71c41668bb0d5fa1f44698eb3d8fd22"
    "476c91b6db00254a6f94b9de03284d7297bce1062b50759abfe4092e8509d3cf4034d7e0",
    "e1c4a78a6d503316f9dcbfa285684b2e11f4d7ba9d806346290cefd2b5987b5e412407ea"
    "cdb09376593c1f02e5c8ab8e7154371afde0c3a6896c4f3215f8dbbeb87faed168a8597b",
    "9d380782a7ccf110456085aacff4833e6322add2f71c416095b0d5fa1f446908b3d8fd22"
    "116c91b6db004f4a6f94b9588d284d7297bce1003550759abfe409a84b354c50b3e816a2",
    "e157a78a6d9bac16f9dfbfa285684b4556f4d7ba9a80634629efefd2b598445e417707ea"
    "cdb0cc76593c1f02e5c8548e7187371abae0c3a6896c4f32155364be5cc3cbf3ae8db09e",
    "9d380782fdccf110456085f0cff4833e6322f7d2f71c413a95b0d5fa1f1e6908b3d8fd78"
    "116c91b6db004f4a3594b9588d284d2897bce10035502f9abfe409f206500b9f1832453d",
    "e157a78ac89bac16f9dfbf0785684b4556f472ba9a8063e329efefd2b53d445e4177074f"
    "cdb0cc76593c1f0240c8548e718737bfbae0c3a6896cea321553641b8e9bb515f5cb8b71"
};

template <std::size_t N>
std::array<Byte, N> literal(const char* text) {
    const auto digit = [](const char c) {
        if (c >= '0' && c <= '9') return unsigned(c - '0');
        if (c >= 'a' && c <= 'f') return unsigned(c - 'a') + 10;
        throw std::runtime_error("non-hex byte oracle");
    };
    std::array<Byte, N> out{};
    for (unsigned i = 0; i < N; ++i)
        out[i] = static_cast<Byte>((digit(text[2*i]) << 4) | digit(text[2*i+1]));
    if (text[2*N] != '\0')
        throw std::runtime_error("overlong byte oracle");
    return out;
}

template <std::size_t N, typename Wide>
std::array<Byte, N> unpack(const Wide& packed) {
    std::array<Byte, N> bytes{};
    for (unsigned i = 0; i < N; ++i)
        bytes[i] = static_cast<Byte>(packed[i / 4] >> (8 * (i % 4)));
    return bytes;
}

template <std::size_t N, typename Wide>
void pack(Wide& packed, const std::array<Byte, N>& bytes) {
    static_assert(N % 4 == 0);
    for (unsigned w = 0; w < N / 4; ++w) {
        packed[w] = 0;
        for (unsigned b = 0; b < 4; ++b)
            packed[w] |= Word(bytes[4*w + b]) << (8*b);
    }
}

Data pattern(int seed, int stride) {
    Data out{};
    for (unsigned i = 0; i < out.size(); ++i)
        out[i] = static_cast<Byte>(seed + stride * int(i));
    return out;
}

Data merge(const Data& old, const Data& next, Mask strobe) {
    Data out{};
    for (unsigned i = 0; i < out.size(); ++i)
        out[i] = ((strobe >> i) & 1) ? next[i] : old[i];
    return out;
}

Data change(const Data& old, Byte bits) {
    Data out = old;
    for (auto& byte : out)
        byte ^= bits;
    return out;
}

enum class Fault { Clean, PairA, PairB, Media };

void perturb(Code& code, Fault fault) {
    const auto flip = [&](unsigned bit) { code[bit / 8] ^= Byte(1u << (bit % 8)); };
    if (fault == Fault::PairA || fault == Fault::PairB) {
        flip(2);
        flip(fault == Fault::PairA ? 12 : 80);
    }
}

struct Image {
    Data data;
    Code code;
};

struct Plan {
    unsigned channel;
    ImageId old_image, new_image;
    Fault fault;
    bool error, corrected;
    Mask mask;
    Data wdata;
};

struct Ledger {
    bool guard_issued = false, guard_done = false;
    bool native_read = false, native_write = false;
    bool physical_read = false, physical_write = false;
    bool read_return = false, write_return = false;
    unsigned old_tag = 0;
};

struct Pending {
    unsigned slot, token, due;
    bool write, media_error;
    Code code;
};

struct Totals {
    unsigned resets = 0, declarations = 0, mounts = 0, rejects = 0;
    unsigned unbound_offers = 0, rejected_offers = 0, rebind_offers = 0;
    unsigned aw = 0, w = 0, b = 0, ar = 0, r = 0;
    unsigned b_ok = 0, b_error = 0, r_ok = 0, r_error = 0;
    unsigned guard_reads = 0, guard_writes = 0, guard_results = 0, guard_errors = 0;
    unsigned read_corrected = 0, rmw_corrected = 0;
    unsigned native_reads = 0, native_writes = 0;
    unsigned phy_reads = 0, phy_writes = 0, phy_returns = 0, phy_errors = 0;
    unsigned pair_returns = 0, blocked_rmw = 0, write_hold = 0, corrected_write_hold = 0;
    unsigned b_hold = 0, r_hold = 0;
    std::array<unsigned, 2> lane_read{}, lane_write{};
};
#ifndef AXI_CODEWORD_FORMAT
#define AXI_CODEWORD_FORMAT 0
#endif
constexpr unsigned format = AXI_CODEWORD_FORMAT;
static_assert(format <= 1);

class Bench {
public:
    Bench() {
        for (unsigned i = 0; i < images.size(); ++i) {
            images[i].data = literal<64>(raw_hex[i]);
            images[i].code = literal<72>((format == 0 ? secded_hex : symbol_hex)[i]);
        }
        backing = {images[A0].code, images[B0].code};
        reset_interfaces();
    }

    void run() {
        const auto wa = pattern(0x9d, 53), wb = pattern(0x46, 17);
        const auto wa2 = change(images[A1].data, 0x5a);
        const auto wb2 = change(images[B1].data, 0xa5);
        check(images[A0].data == pattern(0x13, 37) && images[B0].data == pattern(0xe1, -29) &&
              merge(images[A0].data, wa, mask_a) == images[A1].data &&
              merge(images[B0].data, wb, mask_b) == images[B1].data &&
              merge(images[A1].data, wa2, remask) == images[A2].data &&
              merge(images[B1].data, wb2, remask) == images[B2].data,
              "independent literal seed or masked merge data drift");
        check(!(remask & 0x103ULL), "corrected old-data witness must retain bytes 0, 1 and 8");
        for (unsigned byte = 0; byte < wa.size(); ++byte)
            check(wa[byte] != images[A0].data[byte] && wb[byte] != images[B0].data[byte],
                  "first WDATA must differ in every byte, including both unselected regions");

        reject_mount(format ^ 1);
        reject_mount(3);
        check(backing == std::array<Code, 2>{images[A0].code, images[B0].code},
              "closed format probes changed the independently provisioned store");
        write_burst(0x31, {write_plan(0, A0, A1, mask_a, wa, Fault::Clean),
                           write_plan(1, B0, B1, mask_b, wb, Fault::Clean)}, true);

        // Once open, a later mismatching declaration cannot rebind the port.
        // Leave this unaccepted offer parked until coordinated reset.
        dut.media_format = format ^ 1;
        dut.media_format_valid = 1;
        for (unsigned i = 0; i < 8; ++i)
            tick();

        read_burst(0x42, {read_plan(0, A1, Fault::Clean), read_plan(1, B1, Fault::Clean)});
        read_burst(0x53, {read_plan(0, A1, Fault::PairA), read_plan(1, B1, Fault::PairB)});
        read_burst(0x64, {read_plan(0, A1, Fault::Media)});
        write_burst(0x75, {write_plan(0, A1, A2, remask, wa2, Fault::PairA)});
        write_burst(0x86, {write_plan(1, B1, B2, remask, wb2, Fault::PairB)});
        const ImageId final_a = format ? A2 : A1;
        const ImageId final_b = format ? B1 : B2;
        check(backing == std::array<Code, 2>{images[final_a].code, images[final_b].code},
              "uncorrectable old read changed backing or accepted rewrite did not commit exactly");
        reset_interfaces();
        declare(format);
        read_burst(0x97, {read_plan(0, final_a, Fault::Clean), read_plan(1, final_b, Fault::Clean)});
        for (unsigned i = 0; i < 6; ++i)
            tick();
        verify_totals();
    }

    void report() const {
        std::cout << (format == 0 ? "PASS hbm3e_axi_codeword_secded" : "PASS hbm3e_axi_codeword_symbol")
                  << " checks=" << checks << " cycles=" << cycles << " format=" << format
                  << " resets=" << total.resets << " declarations=" << total.declarations
                  << " mounts=" << total.mounts << " rejects=" << total.rejects
                  << " unbound_offers=" << total.unbound_offers << " rejected_offers=" << total.rejected_offers
                  << " rebind_offers=" << total.rebind_offers
                  << " aw=" << total.aw << " w=" << total.w << " b=" << total.b
                  << " ar=" << total.ar << " r=" << total.r << " b_ok=" << total.b_ok
                  << " b_error=" << total.b_error << " r_ok=" << total.r_ok << " r_error=" << total.r_error
                  << " guard_reads=" << total.guard_reads << " guard_writes=" << total.guard_writes
                  << " guard_results=" << total.guard_results << " guard_errors=" << total.guard_errors
                  << " read_corrected=" << total.read_corrected << " rmw_corrected=" << total.rmw_corrected
                  << " native_reads=" << total.native_reads << " native_writes=" << total.native_writes
                  << " phy_reads=" << total.phy_reads << " phy_writes=" << total.phy_writes
                  << " phy_returns=" << total.phy_returns << " phy_errors=" << total.phy_errors
                  << " lane0_read=" << total.lane_read[0] << " lane1_read=" << total.lane_read[1]
                  << " lane0_write=" << total.lane_write[0] << " lane1_write=" << total.lane_write[1]
                  << " pair_returns=" << total.pair_returns << " blocked_rmw=" << total.blocked_rmw
                  << " write_hold=" << total.write_hold << " corrected_write_hold=" << total.corrected_write_hold
                  << " b_hold=" << total.b_hold << " r_hold=" << total.r_hold << '\n';
    }

private:
    enum class Mount { Unbound, Open, Rejected };
    enum class Direction { None, Read, Write };
    Vtb_hbm3e_axi_codeword_top dut;
    Mount mount = Mount::Unbound;
    Direction direction = Direction::None;
    std::array<Image, 6> images{};
    std::array<Code, 2> backing{};
    std::array<std::optional<Pending>, 2> pending{};
    std::vector<Plan> plan;
    std::vector<Ledger> ledger;
    Totals total;
    unsigned cycles = 0, checks = 0, id = 0, guard_done = 0, w_taken = 0, r_taken = 0;
    bool address_taken = false, b_taken = false;

    void check(bool condition, const char* what) {
        ++checks;
        if (!condition)
            throw std::runtime_error(std::string(what) + " at cycle " + std::to_string(cycles) +
                                     ", format " + std::to_string(format) + ", AXI ID " + std::to_string(id));
    }

    template <typename Ready>
    void wait(Ready ready, const char* what) {
        for (unsigned i = 0; i < 1200 && !ready(); ++i)
            tick();
        check(ready(), what);
    }

    static bool corrects(Fault fault) {
        return (format == 1 && fault == Fault::PairA) || (format == 0 && fault == Fault::PairB);
    }

    static bool fails(Fault fault) { return fault != Fault::Clean && !corrects(fault); }

    static Plan read_plan(unsigned lane, ImageId old, Fault fault) {
        return {lane, old, old, fault, fails(fault), corrects(fault), 0, {}};
    }

    static Plan write_plan(unsigned lane, ImageId old, ImageId next, Mask mask, const Data& data, Fault fault) {
        return {lane, old, next, fault, fails(fault), corrects(fault), mask, data};
    }

    static Word beat(unsigned channel) { return channel ? beat_b : beat_a; }
    static std::uint64_t addr(unsigned channel) { return channel ? addr_a + 64 : addr_a; }
    bool writing() const { return direction == Direction::Write; }

    void reset_interfaces() {
        check(direction == Direction::None && !pending[0] && !pending[1],
              "coordinated reset attempted with live AXI/PHY debt");
        dut.reset = 1;
        dut.media_format_valid = dut.media_format = 0;
        dut.s_awvalid = dut.s_awid = dut.s_awlen = dut.s_awlock = 0;
        dut.s_awaddr = 0;
        dut.s_awsize = 6;
        dut.s_awburst = 1;
        dut.s_wvalid = dut.s_wlast = 0;
        dut.s_wstrb = 0;
        pack(dut.s_wdata, Data{});
        dut.s_bready = 0;
        dut.s_arvalid = dut.s_arid = dut.s_arlen = dut.s_arlock = 0;
        dut.s_araddr = 0;
        dut.s_arsize = 6;
        dut.s_arburst = 1;
        dut.s_rready = 0;
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_write = dut.phy_cpl_error = 0;
        for (unsigned lane = 0; lane < 2; ++lane) {
            dut.phy_cpl_token[lane] = 0;
            pack(dut.phy_cpl_rcode[lane], Code{});
        }
        const auto old_storage = backing;
        for (unsigned n = 0; n < 4; ++n) {
            dut.clk = 0;
            dut.eval();
            dut.clk = 1;
            dut.eval();
        }
        mount = Mount::Unbound;
        ++total.resets;
        dut.clk = 0;
        dut.reset = 0;
        dut.eval();
        check(dut.storage_format == format && dut.media_format_ready && !dut.media_open &&
              !dut.media_format_fault && backing == old_storage,
              "common reset did not unbind the port without touching encoded storage");
    }

    void declare(unsigned value) {
        check(mount == Mount::Unbound && dut.media_format_ready, "media declaration attempted outside unbound");
        dut.media_format = value;
        dut.media_format_valid = 1;
        tick();
        dut.media_format_valid = 0;
        check(mount == (value == format ? Mount::Open : Mount::Rejected) &&
              bool(dut.media_open) == (value == format) && !dut.media_format_ready &&
              bool(dut.media_format_fault) == (value != format),
              "actual registered declaration result changed or was not sampled");
    }

    void reject_mount(unsigned value) {
        // An aligned AW plus its local-only zero-strobe W and an out-of-aperture
        // AR would retire without physical traffic if inner AXI valid leaked.
        dut.s_awaddr = addr_a;
        dut.s_awid = 0xa1;
        dut.s_awlen = 0;
        dut.s_awvalid = 1;
        dut.s_wlast = 1;
        dut.s_wstrb = 0;
        dut.s_wvalid = 1;
        dut.s_araddr = addr_a + (std::uint64_t{1} << 31);
        dut.s_arid = 0xa2;
        dut.s_arlen = 0;
        dut.s_arvalid = 1;
        for (unsigned n = 0; n < 8; ++n)
            tick();
        declare(value);
        dut.media_format = format;
        dut.media_format_valid = 1;
        for (unsigned n = 0; n < 8; ++n)
            tick();
        check(!dut.media_format_ready && dut.media_format_fault && !dut.media_open,
              "post-reject retry was not blocked until coordinated reset");
        reset_interfaces();
    }

    void begin(Direction what, unsigned tag, std::vector<Plan> expected) {
        check(direction == Direction::None && !expected.empty() && !pending[0] && !pending[1],
              "AXI transaction overlapped a previous owner's debt");
        direction = what;
        id = tag;
        plan = std::move(expected);
        ledger.assign(plan.size(), Ledger{});
        guard_done = w_taken = r_taken = 0;
        address_taken = b_taken = false;
    }

    void drive_w(unsigned index) {
        pack(dut.s_wdata, plan[index].wdata);
        dut.s_wstrb = plan[index].mask;
        dut.s_wlast = index + 1 == plan.size();
        dut.s_wvalid = 1;
    }

    void write_burst(unsigned tag, std::vector<Plan> expected, bool mount_first = false) {
        begin(Direction::Write, tag, std::move(expected));
        dut.s_awaddr = addr(plan[0].channel);
        dut.s_awlen = plan.size() - 1;
        dut.s_awid = tag;
        dut.s_awvalid = 1;
        if (mount_first) {
            // Deliberately offer the first actual AW and W before the true
            // matching declaration. Neither can transfer on that edge.
            drive_w(0);
            for (unsigned n = 0; n < 8; ++n)
                tick();
            declare(format);
        }
        wait([&] { return address_taken; }, "AXI AW not accepted");
        dut.s_awvalid = 0;
        for (unsigned index = 0; index < plan.size(); ++index) {
            drive_w(index);
            wait([&] { return w_taken == index + 1; }, "AXI W not accepted");
            dut.s_wvalid = 0;
        }
        wait([&] { return bool(dut.s_bvalid); }, "AXI B not presented");
        for (unsigned n = 0; n < 8; ++n) {
            tick();
            check(dut.s_bvalid, "held AXI BVALID was withdrawn");
        }
        dut.s_bready = 1;
        tick();
        dut.s_bready = 0;
        check(b_taken && guard_done == plan.size(), "AXI B did not retire exactly once");
        direction = Direction::None;
    }

    void read_burst(unsigned tag, std::vector<Plan> expected) {
        begin(Direction::Read, tag, std::move(expected));
        dut.s_araddr = addr(plan[0].channel);
        dut.s_arlen = plan.size() - 1;
        dut.s_arid = tag;
        dut.s_arvalid = 1;
        wait([&] { return address_taken; }, "AXI AR not accepted");
        dut.s_arvalid = 0;
        for (unsigned index = 0; index < plan.size(); ++index) {
            wait([&] { return bool(dut.s_rvalid); }, "AXI R not presented");
            for (unsigned n = 0; n < 6; ++n) {
                tick();
                check(dut.s_rvalid, "held AXI RVALID was withdrawn");
            }
            dut.s_rready = 1;
            tick();
            dut.s_rready = 0;
            check(r_taken == index + 1, "AXI R did not retire exactly once");
        }
        check(guard_done == plan.size(), "AXI read ended with real guard debt");
        direction = Direction::None;
    }
    void check_mount() {
        const bool open = mount == Mount::Open;
        const bool cold = mount == Mount::Unbound;
        check(dut.storage_format == format, "reported media encoding does not match configured instance");
        check(bool(dut.media_open) == open && bool(dut.media_format_ready) == cold &&
              bool(dut.media_format_fault) == (mount == Mount::Rejected),
              "unbound/mismatched/reserved declaration did not stay closed or changed without a reset");
        if (!open) {
            check(!dut.s_awready && !dut.s_wready && !dut.s_arready && !dut.s_bvalid && !dut.s_rvalid &&
                  !dut.inner_awvalid && !dut.inner_wvalid && !dut.inner_arvalid &&
                  !dut.guard_req_valid && !dut.native_req_valid,
                  "closed format allowed public or actual inner AXI/guard traffic");
            for (unsigned lane = 0; lane < 2; ++lane)
                if (dut.phy_cmd_valid & (1u << lane))
                    check(dut.phy_cmd_op[lane] != 2 && dut.phy_cmd_op[lane] != 3,
                          "closed format let a real physical READ/WRITE be offered");
            if (dut.s_awvalid || dut.s_wvalid || dut.s_arvalid) {
                if (cold) ++total.unbound_offers;
                else ++total.rejected_offers;
            }
        } else {
            check(bool(dut.s_awready) == bool(dut.inner_awready) &&
                  bool(dut.s_wready) == bool(dut.inner_wready) &&
                  bool(dut.s_arready) == bool(dut.inner_arready) &&
                  bool(dut.s_awvalid) == bool(dut.inner_awvalid) &&
                  bool(dut.s_wvalid) == bool(dut.inner_wvalid) &&
                  bool(dut.s_arvalid) == bool(dut.inner_arvalid),
                  "open AXI did not reach the actual child handshakes");
            if (dut.media_format_valid)
                ++total.rebind_offers;
        }
    }

    void observe_axi_responses() {
        if (dut.s_bvalid) {
            check(writing() && address_taken && !b_taken && w_taken == plan.size() &&
                  guard_done == plan.size(),
                  "AXI BVALID before actual final matched WRITE/guard completion");
            bool error = false;
            for (const auto& p : plan)
                error |= p.error;
            check(dut.s_bid == id && dut.s_bresp == (error ? slverr : okay),
                  "AXI BID or burst write status differs");
            if (dut.s_bready) {
                ++total.b;
                if (error) ++total.b_error;
                else ++total.b_ok;
                b_taken = true;
            } else {
                ++total.b_hold;
            }
        }
        if (dut.s_rvalid) {
            check(direction == Direction::Read && address_taken && r_taken < guard_done && r_taken < plan.size(),
                  "AXI RVALID before genuine raw guard result or outside its owner");
            const auto& p = plan[r_taken];
            check(dut.s_rid == id && bool(dut.s_rlast) == (r_taken + 1 == plan.size()) &&
                  dut.s_rresp == (p.error ? slverr : okay), "AXI RID, RLAST or read status differs");
            check(unpack<64>(dut.s_rdata) == (p.error ? Data{} : images[p.old_image].data),
                  "AXI RDATA failed the independent full-beat/zero-data oracle");
            if (dut.s_rready) {
                ++r_taken;
                ++total.r;
                if (p.error) ++total.r_error;
                else ++total.r_ok;
            } else {
                ++total.r_hold;
            }
        }
    }

    void observe_axi_requests() {
        if (dut.s_awvalid && dut.s_awready) {
            check(writing() && !address_taken && dut.s_awaddr == addr(plan[0].channel) &&
                  dut.s_awid == id && unsigned(dut.s_awlen) + 1 == plan.size(),
                  "actual AW did not accept the selected descriptor");
            address_taken = true;
            ++total.aw;
        }
        if (dut.s_wvalid && dut.s_wready) {
            check(writing() && address_taken && w_taken < plan.size() && w_taken == guard_done,
                  "new W accepted while an earlier masked byte beat still owned a receipt");
            const auto& p = plan[w_taken];
            check(dut.s_wstrb == p.mask && unpack<64>(dut.s_wdata) == p.wdata &&
                  bool(dut.s_wlast) == (w_taken + 1 == plan.size()),
                  "W accepted stale mask, data or last");
            ++w_taken;
            ++total.w;
        }
        if (dut.s_arvalid && dut.s_arready) {
            check(direction == Direction::Read && !address_taken && dut.s_araddr == addr(plan[0].channel) &&
                  dut.s_arid == id && unsigned(dut.s_arlen) + 1 == plan.size(),
                  "actual AR did not accept the selected descriptor");
            address_taken = true;
            ++total.ar;
        }
    }

    void observe_guard() {
        const bool terminal = dut.guard_rsp_valid && dut.guard_rsp_ready;
        const bool read_pulse = terminal && !dut.guard_rsp_error && dut.guard_rsp_corrected && dut.guard_rsp_op == 0;
        const bool write_pulse = terminal && !dut.guard_rsp_error && dut.guard_rsp_corrected && dut.guard_rsp_op == 1;
        check(bool(dut.axi_read_corrected_pulse) == read_pulse && bool(dut.axi_rmw_corrected_pulse) == write_pulse,
              "correction pulse was not the successful true guard terminal of the correct direction");

        if (dut.guard_rsp_valid) {
            check(direction != Direction::None && guard_done < plan.size(), "unowned logical guard receipt");
            const auto& p = plan[guard_done];
            auto& l = ledger[guard_done];
            const bool rewrote = writing() && !p.error;
            check(l.guard_issued && !l.guard_done && l.native_read && l.physical_read && l.read_return &&
                  l.native_write == rewrote && l.physical_write == rewrote && l.write_return == rewrote,
                  "guard retired before a genuine read/rewritten physical ACK or wrote after an uncorrectable old read");
            check(dut.guard_rsp_op == unsigned(writing()) && dut.guard_rsp_tag == unsigned(writing()) &&
                  bool(dut.guard_rsp_error) == p.error && bool(dut.guard_rsp_corrected) == p.corrected,
                  "guard response shape, fixed request tag or exact ECC/media status differs");
            check(unpack<64>(dut.guard_rsp_data) == (writing() || p.error ? Data{} : images[p.old_image].data),
                  "guard returned incorrect complete decoded bytes or nonzero failed/WRITE payload");
            if (terminal) {
                l.guard_done = true;
                ++guard_done;
                ++total.guard_results;
                total.guard_errors += unsigned(p.error);
                total.read_corrected += unsigned(read_pulse);
                total.rmw_corrected += unsigned(write_pulse);
                total.blocked_rmw += unsigned(writing() && p.error);
            }
        }
        if (dut.guard_req_valid) {
            check(direction != Direction::None && address_taken && guard_done < plan.size() &&
                  (writing() ? guard_done < w_taken : guard_done == r_taken),
                  "guard offered a request without accepted AXI address/data or ahead of prior R retirement");
            auto& l = ledger[guard_done];
            const auto& p = plan[guard_done];
            check(!l.guard_issued && dut.guard_req_op == unsigned(writing()) &&
                  dut.guard_req_tag == unsigned(writing()) && dut.guard_req_beat == beat(p.channel),
                  "guard route lost full 25-bit beat address, operation or client tag");
            check(dut.guard_req_strobe == p.mask && unpack<64>(dut.guard_req_data) == p.wdata,
                  "AXI WDATA/WSTRB did not cross the existing masked guard boundary exactly");
            if (dut.guard_req_ready) {
                l.guard_issued = true;
                if (writing()) ++total.guard_writes;
                else ++total.guard_reads;
            }
        }
    }

    void observe_native() {
        if (!dut.native_req_valid)
            return;
        check(direction != Direction::None && guard_done < plan.size(), "unowned native media offer");
        auto& l = ledger[guard_done];
        const auto& p = plan[guard_done];
        check(l.guard_issued && dut.native_req_beat == beat(p.channel),
              "native offer did not carry the full owned guard beat");
        if (dut.native_req_write) {
            check(writing() && !p.error && l.native_read && l.read_return && !l.native_write,
                  "native WRITE offered before actual old-read completion or after uncorrectable old read");
            check(dut.native_req_tag == (l.old_tag ^ 4u), "RMW changed its reserved native address phase tag");
            if (dut.native_req_ready) {
                l.native_write = true;
                ++total.native_writes;
            }
        } else {
            check(!l.native_read && !(dut.native_req_tag & 4u), "native old-read phase duplicated an owned beat");
            if (dut.native_req_ready) {
                l.native_read = true;
                l.old_tag = dut.native_req_tag;
                ++total.native_reads;
            }
        }
    }

    void observe_phy_offers() {
        for (unsigned lane = 0; lane < 2; ++lane) {
            const unsigned line = 1u << lane;
            if (pending[lane] && pending[lane]->write && cycles < pending[lane]->due) {
                check(writing() && !dut.s_bvalid && !dut.axi_rmw_corrected_pulse &&
                      backing[lane] == images[plan[pending[lane]->slot].old_image].code,
                      "BVALID or RMW corrected pulse preceded the genuine matching PHY WRITE ACK");
                ++total.write_hold;
                total.corrected_write_hold += unsigned(plan[pending[lane]->slot].corrected);
            }

            if (!(dut.phy_cmd_valid & line))
                continue;
            const unsigned op = dut.phy_cmd_op[lane];
            check(op <= 4, "undefined physical media operation");
            if (op != 2 && op != 3)
                continue; // ACT/PRE/REF are not data or completion-bearing operations.
            check(direction != Direction::None && guard_done < plan.size(), "unowned PHY READ/WRITE offer");
            auto& l = ledger[guard_done];
            const auto& p = plan[guard_done];
            const Word normalized = (((Word(dut.phy_cmd_row[lane]) * 8u + dut.phy_cmd_bank[lane]) * 64u +
                                       dut.phy_cmd_col[lane]) * 2u) + lane;
            check(lane == p.channel && normalized == beat(lane) && dut.phy_cmd_row[lane] == 0x5123 &&
                  dut.phy_cmd_bank[lane] == 5 && dut.phy_cmd_col[lane] == 0x25,
                  "actual PHY changed row/bank/column or low-bit channel routing");
            const bool write = op == 3;
            check(write ? l.native_write && !l.physical_write && !p.error
                        : l.native_read && !l.physical_read,
                  "real PHY operation preceded accepted matching native operation or duplicated it");
            if (write)
                check(unpack<72>(dut.phy_cmd_wcode[lane]) == images[p.new_image].code,
                      "physical WRITE code differs from independent complete 72-byte merged oracle");

            if (dut.phy_cmd_ready & line) {
                check(!pending[lane] && backing[lane] == images[p.old_image].code,
                      "model saw overlapping token debt or wrong previous encoded image");
                if (write) {
                    const unsigned delay = p.corrected ? 14 : 10;
                    pending[lane] = Pending{guard_done, dut.phy_cmd_token[lane], cycles + delay,
                                            true, false, unpack<72>(dut.phy_cmd_wcode[lane])};
                    l.physical_write = true;
                    ++total.phy_writes;
                    ++total.lane_write[lane];
                } else {
                    auto code = backing[lane];
                    perturb(code, p.fault);
                    pending[lane] = Pending{guard_done, dut.phy_cmd_token[lane], cycles + 4u + 2u*lane,
                                            false, p.fault == Fault::Media, code};
                    l.physical_read = true;
                    ++total.phy_reads;
                    ++total.lane_read[lane];
                }
            }
        }
    }

    void observe_phy_returns() {
        for (unsigned lane = 0; lane < 2; ++lane) {
            const unsigned line = 1u << lane;
            if (!(dut.phy_cpl_valid & dut.phy_cpl_ready & line))
                continue;
            check(direction != Direction::None && pending[lane] && pending[lane]->slot == guard_done &&
                  dut.phy_cpl_token[lane] == pending[lane]->token &&
                  bool(dut.phy_cpl_write & line) == pending[lane]->write &&
                  bool(dut.phy_cpl_error & line) == pending[lane]->media_error,
                  "physical completion did not match the registered same-lane token/type/error");
            const auto p = *pending[lane];
            auto& l = ledger[p.slot];
            if (p.write) {
                check(writing() && !p.media_error && !l.write_return && l.read_return &&
                      backing[lane] == images[plan[p.slot].old_image].code,
                      "model write would commit without prior actual old read and matching successful ACK");
                backing[lane] = p.code;
                l.write_return = true;
            } else {
                check(!l.read_return, "physical old/read token retired twice");
                l.read_return = true;
                const auto fault = plan[p.slot].fault;
                total.pair_returns += unsigned(fault == Fault::PairA || fault == Fault::PairB);
            }
            total.phy_errors += unsigned(p.media_error);
            ++total.phy_returns;
            pending[lane].reset();
        }
    }

    void tick() {
        check(cycles < max_cycles, "configured fixture exceeded cycle bound");
        dut.clk = 0;
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_write = dut.phy_cpl_error = 0;
        for (unsigned lane = 0; lane < 2; ++lane) {
            const unsigned line = 1u << lane;
            if ((cycles + 2u*lane) % 5 != 1)
                dut.phy_cmd_ready |= line;
            if (pending[lane] && cycles >= pending[lane]->due) {
                dut.phy_cpl_valid |= line;
                if (pending[lane]->write) dut.phy_cpl_write |= line;
                if (pending[lane]->media_error) dut.phy_cpl_error |= line;
                dut.phy_cpl_token[lane] = pending[lane]->token;
                pack(dut.phy_cpl_rcode[lane], pending[lane]->write ? Code{} : pending[lane]->code);
            }
        }
        dut.eval();
        check_mount();
        check(!dut.axi_protocol_fault && !dut.guard_protocol_fault && !dut.phy_protocol_fault &&
              !dut.refresh_overdue, "ordinary hook reported unrelated AXI, guard, PHY or scheduler fault");
        const bool declares = dut.media_format_valid && dut.media_format_ready;
        const bool matching = dut.media_format == format;
        // Age-order checks intentionally see prior boundaries before crediting
        // an upstream same-edge action or a modeled completion.
        observe_axi_responses();
        observe_phy_offers();
        observe_native();
        observe_guard();
        observe_axi_requests();
        observe_phy_returns();
        dut.clk = 1;
        dut.eval();
        ++cycles;
        if (declares) {
            ++total.declarations;
            mount = matching ? Mount::Open : Mount::Rejected;
            if (matching) ++total.mounts;
            else ++total.rejects;
        }
    }

    void verify_totals() {
        check(direction == Direction::None && !pending[0] && !pending[1] && mount == Mount::Open,
              "test ended with live transaction, opaque format or unresolved physical debt");
        check(total.resets == 4 && total.declarations == 4 && total.mounts == 2 && total.rejects == 2 &&
              total.unbound_offers == 27 && total.rejected_offers == 16 && total.rebind_offers >= 8,
              "unbound/rejected/open admission or coordinated reset coverage drift");
        check(total.aw == 3 && total.w == 4 && total.b == 3 && total.ar == 4 && total.r == 7 &&
              total.b_ok == 2 && total.b_error == 1 && total.r_ok == 5 && total.r_error == 2 &&
              total.b_hold == 24 && total.r_hold == 42, "AXI response, backpressure or fault-matrix counts differ");
        check(total.guard_reads == 7 && total.guard_writes == 4 && total.guard_results == 11 &&
              total.guard_errors == 3 && total.read_corrected == 1 && total.rmw_corrected == 1 &&
              total.pair_returns == 4 && total.blocked_rmw == 1, "guard/ECC outcomes or directional pulse counts differ");
        check(total.native_reads == 11 && total.native_writes == 3 && total.phy_reads == 11 &&
              total.phy_writes == 3 && total.phy_returns == 14 && total.phy_errors == 1 &&
              total.lane_read == std::array<unsigned, 2>{6, 5} &&
              total.lane_write == (format ? std::array<unsigned, 2>{2, 1} : std::array<unsigned, 2>{1, 2}) &&
              total.write_hold == 31 && total.corrected_write_hold == 13,
              "actual media calls, registered WRITE delay or channel distribution differ");
    }
};
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        Bench b;
        b.run();
        b.report();
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "test_hbm3e_axi_codeword: " << e.what() << '\n';
        return 1;
    }
}
