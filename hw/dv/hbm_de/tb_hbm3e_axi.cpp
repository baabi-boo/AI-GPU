// SPDX-License-Identifier: Apache-2.0
#include "VVX_hbm3e_axi.h"
#include "verilated.h"

#include <array>
#include <cstdint>
#include <deque>
#include <iostream>
#include <optional>
#include <stdexcept>

namespace {
constexpr unsigned words = 16;
constexpr unsigned beat_bytes = 64;
constexpr uint64_t aperture = uint64_t{1} << 31;
constexpr uint64_t full_strobe = ~uint64_t{0};
constexpr unsigned okay = 0, slverr = 2, decerr = 3;
using Beat = std::array<uint32_t, words>;

struct Address {
    uint64_t byte_addr;
    unsigned id, last_index;
    unsigned size = 6, burst = 1;
    bool locked = false;
};
struct WriteBeat {
    Beat data;
    uint64_t strobe;
    bool last;
};
struct NativeBeat {
    unsigned addr;
    Beat data;
    bool error = false;
    unsigned delay = 4;
    bool wrong_kind = false;
};
struct NativeCommand {
    bool write;
    unsigned addr, tag;
    Beat data;
    bool operator==(const NativeCommand& rhs) const {
        return write == rhs.write && addr == rhs.addr && tag == rhs.tag && data == rhs.data;
    }
};
struct ReadResponse {
    unsigned id, status;
    bool last;
    Beat data;
    unsigned minimum_completions;
    bool operator==(const ReadResponse& rhs) const {
        return id == rhs.id && status == rhs.status && last == rhs.last && data == rhs.data;
    }
};
struct WriteResponse {
    unsigned id, status, minimum_completions, minimum_write_beats;
    bool operator==(const WriteResponse& rhs) const { return id == rhs.id && status == rhs.status; }
};
struct ReturnedNative {
    NativeBeat beat;
    unsigned due;
};
struct Accepted { bool aw, ar, w; };

Beat pattern(unsigned salt) {
    Beat b{};
    for (unsigned i = 0; i < words; ++i)
        b[i] = ((salt + 1) * 0xb2162b87u) ^ ((i + 3) * 0x39aa99b3u);
    return b;
}

class Test {
public:
    Test() {
        dut.reset = 1;
        step();
        dut.reset = 0;
        cycles = 0;
    }

    Accepted step(std::optional<Address> aw = {}, std::optional<Address> ar = {},
                  std::optional<WriteBeat> w = {}, bool ready = true,
                  bool rready = true, bool bready = true, bool deliver = true,
                  bool inject_bad_tag = false) {
        dut.clk = 0;
        dut.s_awvalid = aw.has_value();
        dut.s_arvalid = ar.has_value();
        dut.s_wvalid = w.has_value();
        dut.s_rready = rready;
        dut.s_bready = bready;
        dut.native_req_ready = ready;
        if (aw) {
            dut.s_awaddr = aw->byte_addr;
            dut.s_awlen = aw->last_index;
            dut.s_awid = aw->id;
            dut.s_awsize = aw->size;
            dut.s_awburst = aw->burst;
            dut.s_awlock = aw->locked;
        }
        if (ar) {
            dut.s_araddr = ar->byte_addr;
            dut.s_arlen = ar->last_index;
            dut.s_arid = ar->id;
            dut.s_arsize = ar->size;
            dut.s_arburst = ar->burst;
            dut.s_arlock = ar->locked;
        }
        if (w) {
            dut.s_wstrb = w->strobe;
            dut.s_wlast = w->last;
            for (unsigned i = 0; i < words; ++i)
                dut.s_wdata[i] = w->data[i];
        }
        std::optional<unsigned> chosen;
        if (deliver)
            for (unsigned i = 0; i < pending.size(); ++i)
                if (pending[i] && pending[i]->due <= cycles)
                    chosen = i;

        dut.native_rsp_valid = chosen.has_value() || inject_bad_tag;
        if (chosen) {
            const auto& reply = pending[*chosen]->beat;
            dut.native_rsp_tag = *chosen;
            dut.native_rsp_write = (*chosen != 0) != reply.wrong_kind;
            dut.native_rsp_error = reply.error;
            for (unsigned i = 0; i < words; ++i)
                dut.native_rsp_rdata[i] = reply.data[i];
        } else if (inject_bad_tag) {
            dut.native_rsp_tag = 77;
            dut.native_rsp_write = 0;
            dut.native_rsp_error = 0;
        }
        dut.eval();

        if (!dut.reset) {
            observe_native_command(ready);
            observe_axi_response(rready, bready);
            if (chosen) {
                check(dut.native_rsp_ready, "expected native completion not consumed");
                ++native_completed[*chosen];
                pending[*chosen].reset();
            }
            if (dut.s_wvalid && dut.s_wready)
                ++writes_accepted;
        }
        const Accepted accepted{dut.s_awvalid && dut.s_awready,
                                dut.s_arvalid && dut.s_arready,
                                dut.s_wvalid && dut.s_wready};
        dut.clk = 1;
        dut.eval();
        ++cycles;
        return accepted;
    }

    void aw(const Address& header) {
        for (unsigned i = 0; i < 3000; ++i) if (step(header).aw) return;
        check(false, "AW never accepted");
    }
    void ar(const Address& header) {
        for (unsigned i = 0; i < 3000; ++i) if (step({}, header).ar) return;
        check(false, "AR never accepted");
    }
    void w(const WriteBeat& beat, bool rready = true, bool bready = true) {
        for (unsigned i = 0; i < 3000; ++i)
            if (step({}, {}, beat, i % 3 != 0, rready, bready).w) return;
        check(false, "W never accepted");
    }
    void drain() {
        for (unsigned i = 0; i < 10000 && busy(); ++i)
            step({}, {}, {}, i % 3 != 1, i % 7 != 1, i % 5 != 0);
        check(!busy(), "transaction timed out");
        for (unsigned i = 0; i < 4; ++i) step();
    }
    bool busy() const {
        return !native[0].empty() || !native[1].empty() || pending[0] || pending[1]
            || !expect_read.empty() || !expect_write.empty();
    }
    void check(bool pass, const char* message) {
        ++checks;
        if (!pass)
            throw std::runtime_error("cycle " + std::to_string(cycles) + ": " + message);
    }

    void rejected_read(const Address& header, unsigned status) {
        for (unsigned i = 0; i <= header.last_index; ++i)
            expect_read.push_back({header.id, status, i == header.last_index, {}, native_completed[0]});
        ar(header);
        drain();
    }
    void rejected_write(const Address& header, unsigned status) {
        expect_write.push_back({header.id, status, native_completed[1], writes_accepted + header.last_index + 1});
        aw(header);
        for (unsigned i = 0; i <= header.last_index; ++i)
            w({pattern(i), full_strobe, i == header.last_index});
        drain();
    }

    VVX_hbm3e_axi dut;
    unsigned cycles = 0, checks = 0, writes_accepted = 0, read_responses = 0, write_responses = 0;
    std::array<unsigned, 2> native_completed{};
    bool shared_inflight = false;
    std::array<std::deque<NativeBeat>, 2> native;
    std::deque<ReadResponse> expect_read;
    std::deque<WriteResponse> expect_write;

private:
    std::array<std::optional<ReturnedNative>, 2> pending;
    std::optional<NativeCommand> held_native;
    std::optional<ReadResponse> held_r;
    std::optional<WriteResponse> held_b;

    void observe_native_command(bool ready) {
        if (!dut.native_req_valid) {
            check(!held_native, "native valid dropped while stalled");
            return;
        }
        NativeCommand cmd{dut.native_req_write != 0, dut.native_req_addr, dut.native_req_tag, {}};
        for (unsigned i = 0; i < words; ++i)
            cmd.data[i] = dut.native_req_wdata[i];
        if (held_native)
            check(cmd == *held_native, "native command changed while stalled");
        if (!ready) {
            held_native = cmd;
            return;
        }
        held_native.reset();
        const auto direction = unsigned(cmd.write);
        check(cmd.tag == direction, "native tags are not bound to direction");
        check(!pending[direction], "second native beat reused a live tag");
        check(!native[direction].empty(), "unexpected memory traffic from rejected/no-op burst");
        auto next = native[direction].front();
        native[direction].pop_front();
        check(next.addr == cmd.addr, "native address lost, aliased, or out of order");
        check(cmd.data == (cmd.write ? next.data : Beat{}), "native write payload or read zeroing wrong");
        pending[direction] = ReturnedNative{next, cycles + next.delay};
        shared_inflight = shared_inflight || bool(pending[0] && pending[1]);
    }
    void observe_axi_response(bool rready, bool bready) {
        if (dut.s_rvalid) {
            ReadResponse r{dut.s_rid, dut.s_rresp, dut.s_rlast != 0, {}, 0};
            for (unsigned i = 0; i < words; ++i)
                r.data[i] = dut.s_rdata[i];
            check(!expect_read.empty(), "unsolicited or duplicated R beat");
            check(r == expect_read.front(), "R ID, data, status or RLAST mismatch");
            check(native_completed[0] >= expect_read.front().minimum_completions, "R preceded native completion");
            if (held_r) check(r == *held_r, "R changed while stalled");
            if (rready) {
                held_r.reset();
                expect_read.pop_front();
                ++read_responses;
            } else held_r = r;
        } else {
            check(!held_r, "RVALID dropped under stall");
        }
        if (dut.s_bvalid) {
            WriteResponse b{dut.s_bid, dut.s_bresp, 0, 0};
            check(!expect_write.empty(), "unsolicited or duplicated B");
            check(b == expect_write.front(), "B ID or status mismatch");
            check(native_completed[1] >= expect_write.front().minimum_completions, "B preceded native completion");
            check(writes_accepted >= expect_write.front().minimum_write_beats, "B preceded AWLEN data drainage");
            if (held_b) check(b == *held_b, "B changed while stalled");
            if (bready) {
                held_b.reset();
                expect_write.pop_front();
                ++write_responses;
            } else held_b = b;
        } else {
            check(!held_b, "BVALID dropped under stall");
        }
    }
};
}

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        Test t;
        const WriteBeat first{pattern(31), full_strobe, false};
        t.check(!t.step({}, {}, first).w, "W accepted before its address");
        for (unsigned i = 0; i < 4; ++i) {
            auto data = pattern(100 + i);
            t.native[0].push_back({0x1400 / beat_bytes + i, data, false, 11});
            t.expect_read.push_back({19, okay, i == 3, data, i + 1});
        }
        t.native[1].push_back({0x1080 / beat_bytes, first.data, false, 20});
        t.native[1].push_back({0x1080 / beat_bytes + 1, pattern(32), false, 3});
        t.native[1].push_back({0x1080 / beat_bytes + 2, pattern(33), false, 12});
        t.expect_write.push_back({155, okay, 3, 3});
        auto both = t.step(Address{0x1080, 155, 2}, Address{0x1400, 19, 3}, first, false, false, false);
        t.check(both.aw && both.ar && !both.w, "independent AW and AR weren't accepted");
        for (unsigned i = 0; i < 5; ++i)
            if (i == 0) t.check(t.step({}, {}, first, false, false, false).w, "pre-existing W valid lost");
            else t.step({}, {}, {}, false, false, false);
        t.w({pattern(32), full_strobe, false}, false, false);
        t.w({pattern(33), full_strobe, true}, false, false);
        for (unsigned i = 0; i < 50; ++i) t.step({}, {}, {}, true, false, false);
        t.check(t.dut.s_rvalid && t.dut.s_bvalid && t.shared_inflight,
                "both AXI and native directions did not progress concurrently");
        for (unsigned i = 0; i < 120; ++i) t.step({}, {}, {}, i % 3 != 0, i % 2 != 0, false);
        t.check(t.read_responses == 4 && t.write_responses == 0, "B stall stopped read burst");
        t.drain();

        // A legal burst can end exactly at a page/aperture boundary.
        for (unsigned i = 0; i < 64; ++i) {
            auto data = pattern(i);
            t.native[0].push_back({static_cast<unsigned>((aperture - 4096) / beat_bytes + i), data, false, i % 7});
            t.expect_read.push_back({41, okay, i == 63, data, t.native_completed[0] + i + 1});
        }
        t.ar({aperture - 4096, 41, 63});
        t.drain();

        // A native read fault is per beat and cannot leak bad data for that beat.
        for (unsigned i = 0; i < 3; ++i) {
            const bool error = i == 1;
            auto data = pattern(222 + i);
            t.native[0].push_back({0x3000 / beat_bytes + i, data, error});
            t.expect_read.push_back({75, error ? slverr : okay, i == 2, error ? Beat{} : data,
                                     t.native_completed[0] + i + 1});
        }
        t.ar({0x3000, 75, 2});
        t.drain();

        // Check the terminal addition, aperture, unsupported envelopes, and
        // extended AXI4 LEN count even though 256 full beats exceed 4 KiB.
        const std::array<Address, 7> invalid = {
            Address{0x0fc0, 10, 1}, Address{0x2000, 11, 255},
            Address{0x2801, 12, 2}, Address{0x2000, 13, 2, 5},
            Address{0x2000, 14, 2, 6, 0}, Address{0x2000, 15, 3, 6, 2},
            Address{0x2000, 16, 0, 6, 1, true}
        };
        for (const auto& header : invalid) t.rejected_read(header, slverr);
        t.rejected_write(invalid[0], slverr);
        t.rejected_write(invalid[1], slverr);
        t.rejected_write(invalid[4], slverr);
        t.rejected_write(invalid[6], slverr);
        t.rejected_read({aperture - beat_bytes, 17, 1}, decerr);
        t.rejected_write({aperture - beat_bytes, 18, 1}, decerr);
        t.rejected_read({(uint64_t{1} << 48) - beat_bytes, 19, 1}, decerr);
        t.rejected_write({aperture, 20, 0}, decerr);

        // No implicit read-modify-write. After a partial beat or PHY failure,
        // later write beats drain, and already completed beats are not undone.
        for (const bool native_error : {false, true}) {
            const unsigned begin_w = t.writes_accepted;
            const unsigned begin_cpl = t.native_completed[1];
            t.native[1].push_back({0x3400 / beat_bytes, pattern(50)});
            if (native_error)
                t.native[1].push_back({0x3400 / beat_bytes + 1, pattern(51), true, 10});
            t.expect_write.push_back({22, slverr, begin_cpl + (native_error ? 2u : 1u), begin_w + 3});
            t.aw({0x3400, 22, 2});
            t.w({pattern(50), full_strobe, false});
            t.w({pattern(51), native_error ? full_strobe : 0x180u, false});
            t.w({pattern(52), full_strobe, true});
            t.drain();
        }

        t.expect_write.push_back({100, okay, t.native_completed[1], t.writes_accepted + 2});
        t.aw({0x4000, 100, 1});
        t.w({pattern(71), 0, false});
        t.w({pattern(72), 0, true});
        t.drain();
        t.expect_write.push_back({101, slverr, t.native_completed[1], t.writes_accepted + 3});
        t.aw({0x4000, 101, 2});
        t.w({pattern(80), full_strobe, true});
        t.w({pattern(81), full_strobe, false});
        t.w({pattern(82), full_strobe, false});
        t.drain();
        t.check(!t.dut.native_protocol_fault, "unexpected backend protocol fault");

        // Consume and diagnose malformed native responses; never treat a
        // wrong-direction payload as successful bus data.
        t.native[0].push_back({0x4000 / beat_bytes, pattern(90), false, 1, true});
        t.expect_read.push_back({105, slverr, true, {}, t.native_completed[0] + 1});
        t.ar({0x4000, 105, 0});
        t.drain();
        t.check(t.dut.native_protocol_fault, "wrong native direction not reported");

        Test stray;
        stray.step({}, {}, {}, true, true, true, false, true);
        stray.check(stray.dut.native_protocol_fault && !stray.dut.s_bvalid && !stray.dut.s_rvalid,
                    "unsolicited native tag incorrectly created an AXI response");
        std::cout << "PASS hbm3e_axi checks=" << t.checks + stray.checks
                  << " r_beats=" << t.read_responses << " b_responses=" << t.write_responses
                  << " native_reads=" << t.native_completed[0]
                  << " native_writes=" << t.native_completed[1] << '\n';
        t.dut.final();
        stray.dut.final();
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
