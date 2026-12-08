// SPDX-License-Identifier: Apache-2.0
//
// Unit boundary only: the exact RTL sees driven guard-client returns.
// This does not model stock, a PHY, ECC algorithms or DRAM timing.
#include "VVX_dxa_v2_guarded_source_read_buffer.h"
#include "verilated.h"

#include <array>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>

namespace {
using Beat = std::array<uint32_t, 16>;
constexpr unsigned kRead = 0, kWrite = 1;
constexpr uint32_t kBase = 0x3000, kLower = kBase >> 6, kUpper = kLower + 1;
constexpr unsigned kTag = 0xd0;

Beat pattern(uint32_t seed) {
    Beat b{};
    for (unsigned w = 0; w < b.size(); ++w)
        b[w] = (seed + 0x1000193u * w) ^ (0xa7f0121bu >> (w % 19));
    return b;
}

template <class Wide> void drive(Wide& p, const Beat& b) {
    for (unsigned w = 0; w < b.size(); ++w)
        p[w] = b[w];
}

template <class Wide> Beat sample(const Wide& p) {
    Beat b{};
    for (unsigned w = 0; w < b.size(); ++w)
        b[w] = p[w];
    return b;
}

struct Test {
    VerilatedContext ctx;
    VVX_dxa_v2_guarded_source_read_buffer dut{&ctx};
    unsigned checks = 0, cycles = 0, cases = 0;
    std::string phase;

    void check(bool ok, const char* message) {
        ++checks;
        if (!ok)
            throw std::runtime_error(phase + " cycle " + std::to_string(cycles) + " check "
                                     + std::to_string(checks) + ": " + message);
    }

    void tick() {
        dut.clk = 0;
        dut.eval();
        ctx.timeInc(1);
        dut.clk = 1;
        dut.eval();
        ctx.timeInc(1);
        dut.clk = 0;
        dut.eval();
        ++cycles;
    }

    void reset(const char* label) {
        phase = label;
        ++cases;
        dut.reset = 1;
        dut.scope_open_fire = 0;
        dut.scope_close_fire = 0;
        dut.scope_lease_active = 0;
        dut.scope_transport_fault = 0;
        dut.scope_slot = 0;
        dut.scope_source_epoch = 0;
        dut.scope_group_epoch = 0;
        dut.scope_source_base = 0;
        dut.scope_source_end = 0;
        dut.client_req_valid = 0;
        dut.client_req_op = kRead;
        dut.client_req_beat = 0;
        dut.client_req_tag = 0;
        drive(dut.client_req_data, Beat{});
        dut.client_req_strobe = 0;
        dut.client_rsp_ready = 0;
        dut.guard_req_ready = 0;
        dut.guard_rsp_valid = 0;
        dut.guard_rsp_op = kRead;
        dut.guard_rsp_tag = 0;
        drive(dut.guard_rsp_data, Beat{});
        dut.guard_rsp_corrected = 0;
        dut.guard_rsp_error = 0;
        tick();
        tick();
        dut.reset = 0;
        dut.eval();
        check(dut.idle && !dut.scope_active && !dut.snapshot_valid_mask
              && !dut.protocol_fault && !dut.scope_read_error && !dut.demand_fire
              && !dut.guard_req_valid && !dut.client_rsp_valid, "reset did not isolate transport");
    }

    void offer_open(unsigned slot, uint32_t source, uint32_t group, uint32_t base) {
        dut.scope_slot = slot;
        dut.scope_source_epoch = source;
        dut.scope_group_epoch = group;
        dut.scope_source_base = base;
        dut.scope_source_end = base + 128;
        dut.scope_lease_active = 1;
        dut.scope_open_fire = 1;
        dut.eval();
        check(!dut.scope_active && dut.idle && !dut.client_req_ready && !dut.demand_fire
              && !dut.guard_req_valid && !dut.client_rsp_valid, "open edge borrowed preexisting authority");
        tick();
        dut.scope_open_fire = 0;
        dut.eval();
    }

    void open(unsigned slot = 0, uint32_t source = 0x10, uint32_t group = 0x100,
              uint32_t base = kBase) {
        offer_open(slot, source, group, base);
        check(dut.scope_active && dut.idle && !dut.snapshot_valid_mask
              && !dut.protocol_fault && !dut.scope_read_error, "fresh exact scope did not start empty");
    }

    void close() {
        check(dut.scope_active && dut.idle && !dut.guard_req_valid && !dut.client_rsp_valid,
              "test tried to close with old request or response debt");
        dut.scope_lease_active = 0; // older lender has actually released at this boundary
        dut.scope_close_fire = 1;
        tick();
        dut.scope_close_fire = 0;
        dut.eval();
        check(!dut.scope_active && dut.idle && !dut.snapshot_valid_mask && !dut.protocol_fault,
              "checked idle close did not remove old authority");
    }

    void offer_demand(uint32_t beat, unsigned tag) {
        dut.client_req_valid = 1;
        dut.client_req_op = kRead;
        dut.client_req_beat = beat;
        dut.client_req_tag = tag;
        dut.eval();
    }

    void request(uint32_t beat, unsigned tag, bool hit) {
        offer_demand(beat, tag);
        check(dut.client_req_ready && dut.demand_fire && !!dut.hit_fire == hit
              && !!dut.miss_fire != hit && !dut.guard_req_valid && !dut.guard_pay_fire,
              "logical admission or clean snapshot classification was wrong");
        tick();
        dut.client_req_valid = 0;
        dut.client_req_tag ^= 0x55;
        dut.client_req_beat = 0;
        dut.eval();
    }

    void held_offer(uint32_t beat, unsigned tag) {
        check(dut.guard_req_valid && dut.guard_req_op == kRead && dut.guard_req_tag == tag
              && dut.guard_req_beat == beat && !dut.guard_req_strobe
              && sample(dut.guard_req_data) == Beat{} && !dut.client_rsp_valid,
              "guard missed or changed the real retained READ offer");
    }

    void take_guard(uint32_t beat, unsigned tag, unsigned hold = 2) {
        for (unsigned i = 0; i < hold; ++i) {
            held_offer(beat, tag);
            check(!dut.guard_req_ready && !dut.guard_pay_fire && !dut.snapshot_fill_fire,
                  "stalled native request fabricated debt or progress");
            tick();
        }
        held_offer(beat, tag);
        dut.guard_req_ready = 1;
        tick();
        dut.guard_req_ready = 0;
        dut.eval();
        check(!dut.guard_req_valid && !dut.client_rsp_valid && !dut.idle,
              "one actual guard request did not wait for its original return");
    }

    void completion(unsigned op, unsigned tag, const Beat& b, bool corrected, bool error,
                    bool matching, bool allocates) {
        dut.guard_rsp_valid = 1;
        dut.guard_rsp_op = op;
        dut.guard_rsp_tag = tag;
        drive(dut.guard_rsp_data, b);
        dut.guard_rsp_corrected = corrected;
        dut.guard_rsp_error = error;
        dut.eval();
        check(dut.guard_rsp_ready && !!dut.guard_pay_fire == matching
              && !!dut.snapshot_fill_fire == allocates,
              "lower return did not have exact phase/op/tag and clean allocation authority");
        tick();
        dut.guard_rsp_valid = 0;
        dut.eval();
    }

    void expect_reply(unsigned tag, const Beat& b, bool corrected, bool error) {
        check(dut.client_rsp_valid && dut.client_rsp_op == kRead && dut.client_rsp_tag == tag
              && sample(dut.client_rsp_data) == b && !!dut.client_rsp_corrected == corrected
              && !!dut.client_rsp_error == error && !dut.guard_req_valid && !dut.client_req_ready,
              "held original tagged response did not carry exact data/status");
    }

    void pay(unsigned tag, const Beat& b, bool corrected = false, bool error = false, unsigned hold = 3) {
        for (unsigned i = 0; i < hold; ++i) {
            expect_reply(tag, b, corrected, error);
            check(!dut.client_rsp_ready && !dut.demand_fire && !dut.guard_pay_fire,
                  "held logical reply lost its isolated original payment");
            tick();
        }
        expect_reply(tag, b, corrected, error);
        dut.client_rsp_ready = 1;
        tick();
        dut.client_rsp_ready = 0;
        dut.eval();
        check(dut.idle && !dut.client_rsp_valid && !dut.guard_req_valid, "logical reply did not pay exactly once");
    }

    void deny(uint32_t beat) {
        offer_demand(beat, kTag);
        for (unsigned i = 0; i < 4; ++i) {
            check(!dut.client_req_ready && !dut.demand_fire && !dut.hit_fire && !dut.miss_fire
                  && !dut.guard_req_valid && !dut.client_rsp_valid, "denied traffic obtained a path");
            tick();
        }
    }

    void clean_and_reopen() {
        reset("clean misses, held hits, same physical window with newer authority");
        const Beat a = pattern(0xc1u), b = pattern(0xa93u), newer = pattern(0x7be3u);
        check(a != b && a != newer && b != newer, "test lacks distinct whole-beat data");
        open();
        request(kLower, kTag, false);
        take_guard(kLower, kTag, 4);
        completion(kRead, kTag, a, false, false, true, true);
        check(dut.snapshot_valid_mask == 1 && !dut.protocol_fault, "first physical clean lower did not fill its line only");
        pay(kTag, a);
        request(kLower, kTag + 1, true);
        pay(kTag + 1, a, false, false, 6);
        request(kUpper, kTag + 2, false);
        take_guard(kUpper, kTag + 2);
        completion(kRead, kTag + 2, b, false, false, true, true);
        check(dut.snapshot_valid_mask == 3, "upper response did not independently fill the other line");
        pay(kTag + 2, b);
        request(kUpper, kTag + 3, true);
        pay(kTag + 3, b);
        close();
        open(0, 0x11, 0x101); // same slot, physical address, and client tag; new contents
        request(kLower, kTag, false);
        take_guard(kLower, kTag);
        completion(kRead, kTag, newer, false, false, true, true);
        pay(kTag, newer);
        request(kLower, kTag + 1, true);
        pay(kTag + 1, newer);
        close();
    }

    void corrected_bypass() {
        reset("corrected result is genuine but does not allocate");
        const Beat corrected = pattern(0xae55u), sample_clean = pattern(0x3025u);
        open();
        request(kLower, kTag, false);
        take_guard(kLower, kTag);
        completion(kRead, kTag, corrected, true, false, true, false);
        check(dut.snapshot_valid_mask == 0 && !dut.protocol_fault && !dut.scope_read_error,
              "corrected paid return allocated a snapshot or indicated a false fault");
        pay(kTag, corrected, true);
        request(kLower, kTag, false);
        take_guard(kLower, kTag);
        completion(kRead, kTag, sample_clean, false, false, true, true);
        pay(kTag, sample_clean);
        request(kLower, kTag + 1, true);
        pay(kTag + 1, sample_clean);
        close();
    }

    void typed_error() {
        reset("matched upper guard error and no fresh older hit");
        const Beat a = pattern(0x411u);
        open();
        request(kLower, kTag, false);
        take_guard(kLower, kTag);
        completion(kRead, kTag, a, false, false, true, true);
        pay(kTag, a);
        request(kUpper, kTag, false);
        take_guard(kUpper, kTag);
        completion(kRead, kTag, Beat{}, false, true, true, false);
        check(dut.scope_active && dut.scope_read_error && !dut.protocol_fault
              && dut.snapshot_valid_mask == 1, "real matched error cached data or claimed protocol error");
        pay(kTag, Beat{}, false, true, 5);
        deny(kLower);
        check(dut.scope_read_error && dut.snapshot_valid_mask == 1 && !dut.protocol_fault,
              "canonical error allowed a fresh cached hit or altered original history");
    }

    void old_debt_integrity() {
        reset("foreign phase, op and tag cannot settle older guard owner");
        const Beat a = pattern(0x854f1u);
        open();
        request(kUpper, kTag, false);
        held_offer(kUpper, kTag);
        completion(kRead, kTag, a, false, false, false, false); // before real admission
        check(dut.protocol_fault && dut.scope_active && !dut.client_rsp_valid,
              "same tag in wrong phase spent or retracted the held miss");
        take_guard(kUpper, kTag, 4);
        completion(kWrite, kTag, Beat{}, false, false, false, false);
        check(!dut.idle && !dut.client_rsp_valid, "wrong op debited the read owner");
        completion(kRead, kTag + 1, a, false, false, false, false);
        check(!dut.idle && !dut.client_rsp_valid && !dut.snapshot_valid_mask,
              "wrong full tag debited the read owner");
        completion(kRead, kTag, a, false, false, true, false);
        expect_reply(kTag, Beat{}, false, true);
        completion(kRead, kTag + 2, a, true, false, false, false);
        pay(kTag, Beat{}, false, true);
        check(dut.protocol_fault && !dut.scope_read_error && !dut.snapshot_valid_mask,
              "a local protocol fault was hidden or mislabeled a media error");
        deny(kUpper);
    }

    void malformed_terminal() {
        reset("matching but inconsistent error reply is canonicalized");
        open();
        request(kLower, kTag, false);
        take_guard(kLower, kTag);
        completion(kRead, kTag, pattern(0x98u), true, true, true, false);
        check(dut.protocol_fault && !dut.scope_read_error && !dut.snapshot_valid_mask,
              "malformed error appeared clean or canonical");
        pay(kTag, Beat{}, false, true);
    }

    void late_health_and_geometry() {
        reset("late independent transport health preserves actual old reply");
        const Beat a = pattern(0xf31u);
        open();
        request(kLower, kTag, false);
        dut.scope_transport_fault = 1;
        take_guard(kLower, kTag);
        completion(kRead, kTag, a, false, false, true, false);
        pay(kTag, a);
        deny(kLower);
        check(!dut.scope_read_error && !dut.protocol_fault && !dut.snapshot_valid_mask,
              "late unrelated health fault forged media evidence or allocated a snapshot");

        reset("foreign selected scope cannot alter an already held reply");
        open();
        request(kLower, kTag, false);
        take_guard(kLower, kTag);
        completion(kRead, kTag, a, false, false, true, true);
        dut.scope_group_epoch ^= 0x1000;
        dut.eval();
        expect_reply(kTag, a, false, false);
        tick();
        pay(kTag, a);
        deny(kLower);
        check(dut.scope_active && dut.protocol_fault && !dut.scope_read_error,
              "selected generation changed under old published data without a diagnostic");

        reset("widened proof rejects high-byte alias before native narrowing");
        offer_open(0, 0x10, 0x100, 0x80000000u);
        check(!dut.scope_active && dut.protocol_fault && !dut.snapshot_valid_mask,
              "high scope aliased to a legal 25-bit native address");
        deny(0);

        reset("last legal scope and outside stale demand");
        open(1, 0x20, 0x101, 0x7fffff80u);
        request(0x1ffffffu, kTag, false);
        take_guard(0x1ffffffu, kTag);
        completion(kRead, kTag, a, false, false, true, true);
        check(dut.snapshot_valid_mask == 2, "last legal upper beat wrapped or filled low");
        pay(kTag, a);
        deny(0x1fffffdu);
        check(dut.protocol_fault && !dut.scope_read_error,
              "outside read was not blocked and diagnosed");
    }
};
} // namespace

int main(int argc, char** argv) {
    try {
        Test t;
        t.ctx.commandArgs(argc, argv);
        t.ctx.assertOn(true);
        t.clean_and_reopen();
        t.corrected_bypass();
        t.typed_error();
        t.old_debt_integrity();
        t.malformed_terminal();
        t.late_health_and_geometry();
        t.dut.final();
        std::cout << "P106_READ_BUFFER_UNIT PASS checks=" << t.checks << " cycles=" << t.cycles
                  << " cases=" << t.cases << '\n';
    } catch (const std::exception& error) {
        std::cerr << "P106_READ_BUFFER_UNIT FAIL " << error.what() << '\n';
        return 1;
    }
    return 0;
}
