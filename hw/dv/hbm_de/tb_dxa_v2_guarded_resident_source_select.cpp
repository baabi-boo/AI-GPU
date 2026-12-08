// SPDX-License-Identifier: Apache-2.0
//
// Standalone RTL test of the P105 resident selector. The harness supplies
// the existing binder and lender boundary pins; it is not a stock or HBM
// substitute for the actual mounted acceptance test.
#include "VVX_dxa_v2_guarded_resident_source_select.h"
#include "verilated.h"

#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>

namespace {
constexpr uint32_t kA = 0x10;
constexpr uint32_t kB = 0x20;
constexpr uint32_t kFirstGroup = 0x100;
constexpr uint32_t kSecondGroup = 0x101;
constexpr uint32_t kFirstSeq0 = 0x200;
constexpr uint32_t kFirstSeq1 = 0x300;
constexpr uint32_t kSecondSeq0 = kFirstSeq0 + 1;
constexpr uint32_t kSecondSeq1 = kFirstSeq1 + 1;

uint64_t pack(uint32_t low, uint32_t high) {
    return (static_cast<uint64_t>(high) << 32) | low;
}

class Test {
public:
    VerilatedContext ctx;
    VVX_dxa_v2_guarded_resident_source_select dut{&ctx};
    unsigned checks = 0;
    unsigned cycles = 0;
    unsigned cases = 0;
    std::string current;

    void test(bool ok, const char* what) {
        ++checks;
        if (!ok) {
            throw std::runtime_error(current + ": check " + std::to_string(checks)
                                     + " at cycle " + std::to_string(cycles) + ": " + what);
        }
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

    void reset(const char* name) {
        current = name;
        ++cases;
        dut.clk = 0;
        dut.reset = 1;
        dut.media_open = 0;
        dut.bind_valid = 0;
        dut.bind_context_ok = 0;
        dut.bind_slot = 0;
        dut.bind_source_epoch = 0;
        dut.bind_epoch = 0;
        dut.bind_seq = 0;
        dut.source_prepared = 0;
        dut.source_lease_active = 0;
        dut.source_lease_epoch = 0;
        dut.source_quarantined = 0;
        dut.source_release_fire = 0;
        dut.adapter_active = 0;
        dut.adapter_transport_fault = 0;
        dut.tile_lease_active = 0;
        dut.route_bind_ready = 0;
        tick();
        tick();
        dut.reset = 0;
        dut.eval();
        test(dut.configuration_ok && !dut.scope_valid && !dut.protocol_fault
             && !dut.route_bind_valid && !dut.bind_ready && dut.route_mask == 0
             && dut.slot_transport_fault == 0, "clean initial fixed scope");
    }

    void residents(bool mount = true) {
        dut.media_open = mount;
        dut.source_lease_active = 3;
        dut.source_prepared = 3;
        dut.source_lease_epoch = pack(kA, kB);
        dut.eval();
    }

    void submit(unsigned slot, uint32_t source_epoch, uint32_t group_epoch,
                uint32_t seq0, uint32_t seq1) {
        dut.bind_valid = 1;
        dut.bind_context_ok = 1;
        dut.bind_slot = slot;
        dut.bind_source_epoch = source_epoch;
        dut.bind_epoch = group_epoch;
        dut.bind_seq = pack(seq0, seq1);
        dut.eval();
    }

    void scope(unsigned slot, uint32_t source_epoch, uint32_t group_epoch,
               uint64_t sequence, bool live) {
        const uint32_t source = slot ? 0x3080 : 0x3000;
        const uint32_t meta = slot ? 0x3200 : 0x3180;
        test(dut.scope_valid && !!dut.scope_live == live && dut.selected_slot == slot
             && dut.route_mask == (1u << slot), "exact reserved/live slot");
        test(dut.selected_source_epoch == source_epoch && dut.selected_group_epoch == group_epoch
             && dut.selected_seq == sequence, "stable full source/group identities and role sequences");
        test(dut.selected_source_base == source && dut.selected_source_end == source + 128
             && dut.selected_metadata_base == meta && dut.selected_metadata_end == meta + 128,
             "exact distinct source and metadata windows");
    }

    void reserve(unsigned slot, uint32_t source_epoch, uint32_t group_epoch, uint64_t sequence,
                 unsigned stall_cycles = 1) {
        test(dut.scope_reserve_fire && !dut.scope_valid && !dut.route_bind_valid
             && !dut.route_joint_fire && !dut.bind_ready, "reservation is not a public acceptance");
        tick();
        for (unsigned i = 0; i < stall_cycles; ++i) {
            scope(slot, source_epoch, group_epoch, sequence, false);
            test(dut.route_bind_valid && !dut.route_joint_fire && !dut.bind_ready
                 && !dut.scope_reserve_fire && !dut.scope_clear_fire,
                 "routed VALID is held without downstream joint");
            tick();
        }
    }

    void joint(unsigned slot, uint32_t source_epoch, uint32_t group_epoch, uint64_t sequence) {
        dut.route_bind_ready = 1;
        dut.eval();
        test(dut.route_bind_valid && dut.route_joint_fire && dut.bind_ready && !dut.scope_live,
             "actual old lender/tile joint READY alone pays public bind");
        tick();
        dut.bind_valid = 0;
        dut.route_bind_ready = 0;
        dut.adapter_active = 1;
        dut.tile_lease_active = 1;
        dut.eval();
        scope(slot, source_epoch, group_epoch, sequence, true);
        test(!dut.route_bind_valid && !dut.route_joint_fire && !dut.bind_ready, "one joint only");
    }

    void begin_b(unsigned stall_cycles = 1) {
        submit(1, kB, kFirstGroup, kFirstSeq0, kFirstSeq1);
        reserve(1, kB, kFirstGroup, pack(kFirstSeq0, kFirstSeq1), stall_cycles);
        joint(1, kB, kFirstGroup, pack(kFirstSeq0, kFirstSeq1));
    }

    void release_b(bool rearm = false, bool late_fault = false) {
        dut.tile_lease_active = 0;
        dut.source_release_fire = 2;
        dut.eval();
        scope(1, kB, kFirstGroup, pack(kFirstSeq0, kFirstSeq1), true);
        test(!dut.scope_clear_fire && !dut.scope_reserve_fire && !dut.bind_ready
             && !dut.protocol_fault, "checked B release alone does not clear old scope");
        tick();
        dut.source_release_fire = 0;
        dut.source_lease_active = 1;
        dut.source_prepared = 1;
        dut.source_lease_epoch = pack(kA, 0);
        dut.eval();
        test(!dut.scope_clear_fire && !dut.scope_reserve_fire && !dut.bind_ready,
             "inactive old lender is not enough while binder still active");
        tick();
        dut.adapter_active = 0;
        if (rearm) {
            // The old slot was observably idle on the prior edge; a new
            // physical lease now uses that same slot with a newer identity.
            dut.source_lease_active = 3;
            dut.source_lease_epoch = pack(kA, kB + 1);
        }
        dut.adapter_transport_fault = late_fault;
        dut.eval();
        scope(1, kB, kFirstGroup, pack(kFirstSeq0, kFirstSeq1), true);
        test(dut.slot_transport_fault == 0 && !dut.protocol_fault,
             "retired old selection cannot poison the current slot generation or peer");
        if (late_fault) {
            test(!dut.scope_clear_fire && !dut.bind_ready && !dut.route_bind_valid,
                 "a real late adapter fault stops future stock use");
            tick();
            scope(1, kB, kFirstGroup, pack(kFirstSeq0, kFirstSeq1), true);
            test(dut.slot_transport_fault == 0 && !dut.scope_clear_fire,
                 "fault-retained old scope does not reach rearmed source");
        } else {
            test(dut.scope_clear_fire && !dut.scope_reserve_fire && !dut.bind_ready,
                 "only later observed source and real binder/tile idle clear B");
            tick();
            test(!dut.scope_valid && dut.route_mask == 0 && !dut.protocol_fault
                 && !dut.scope_clear_fire, "old selection paid once");
        }
    }

    void no_admission(const char* reason) {
        dut.route_bind_ready = 1;
        for (unsigned i = 0; i < 5; ++i) {
            dut.eval();
            test(!dut.scope_reserve_fire && !dut.scope_valid && !dut.route_bind_valid
                 && !dut.route_joint_fire && !dut.bind_ready && dut.route_mask == 0
                 && dut.slot_transport_fault == 0 && !dut.protocol_fault, reason);
            tick();
        }
    }

    void success() {
        reset("two-resident B then A");
        residents();
        begin_b(4);
        submit(0, kA, kSecondGroup, kSecondSeq0, kSecondSeq1);
        for (unsigned i = 0; i < 3; ++i) {
            test(!dut.scope_reserve_fire && !dut.bind_ready && !dut.route_bind_valid,
                 "A cannot consume the sole live B stock lease");
            scope(1, kB, kFirstGroup, pack(kFirstSeq0, kFirstSeq1), true);
            tick();
        }
        release_b(true);
        reserve(0, kA, kSecondGroup, pack(kSecondSeq0, kSecondSeq1), 3);
        joint(0, kA, kSecondGroup, pack(kSecondSeq0, kSecondSeq1));
        test(!dut.protocol_fault && dut.slot_transport_fault == 0,
             "lower numeric source epoch on A with newer actual group was accepted independently");
        dut.tile_lease_active = 0;
        dut.source_release_fire = 1;
        tick();
        dut.source_release_fire = 0;
        dut.source_lease_active = 2;
        dut.source_prepared = 0;
        dut.source_lease_epoch = pack(0, kB + 1);
        tick();
        dut.adapter_active = 0;
        dut.eval();
        scope(0, kA, kSecondGroup, pack(kSecondSeq0, kSecondSeq1), true);
        test(dut.scope_clear_fire && !dut.protocol_fault, "A has its own separate checked clearance");
        tick();
        test(!dut.scope_valid && dut.route_mask == 0 && !dut.bind_ready,
             "both scoped groups settled exactly once");
    }

    void negatives() {
        reset("closed mount");
        // Deliberately independent unit pins: mock residents cannot turn on a closed mount.
        residents(false);
        submit(1, kB, kFirstGroup, kFirstSeq0, kFirstSeq1);
        no_admission("cold offer remains untouched even with simulated downstream READY");

        reset("wrong slot source epoch");
        residents();
        submit(0, kB, kFirstGroup, kFirstSeq0, kFirstSeq1);
        no_admission("peer's source epoch does not grant selected A");

        reset("bad profile");
        residents();
        dut.bind_context_ok = 0;
        dut.bind_valid = 1;
        dut.bind_slot = 1;
        dut.bind_source_epoch = kB;
        dut.bind_epoch = kFirstGroup;
        dut.bind_seq = pack(kFirstSeq0, kFirstSeq1);
        no_admission("structural preflight failure does not reserve");

        reset("stale actual group");
        residents();
        begin_b();
        release_b();
        submit(0, kA, kFirstGroup, kSecondSeq0, kSecondSeq1);
        no_admission("fresh A source cannot reuse old actual stock group epoch");

        reset("stale actual role zero");
        residents();
        begin_b();
        release_b();
        submit(0, kA, kSecondGroup, kFirstSeq0, kSecondSeq1);
        no_admission("role zero floor follows accepted joint");

        reset("stale actual role one");
        residents();
        begin_b();
        release_b();
        submit(0, kA, kSecondGroup, kSecondSeq0, kFirstSeq1);
        no_admission("role one floor follows accepted joint");
    }

    void adapter_faults() {
        reset("held authentic B offer survives adapter fault");
        residents();
        submit(1, kB, kFirstGroup, kFirstSeq0, kFirstSeq1);
        reserve(1, kB, kFirstGroup, pack(kFirstSeq0, kFirstSeq1), 2);
        dut.adapter_transport_fault = 1;
        dut.source_quarantined = 2;
        dut.eval();
        test(dut.slot_transport_fault == 2 && dut.route_bind_valid && !dut.bind_ready
             && !dut.route_joint_fire && !dut.protocol_fault,
             "current adapter fault reaches only B without retracting held offer");
        tick();
        scope(1, kB, kFirstGroup, pack(kFirstSeq0, kFirstSeq1), false);
        test(dut.route_bind_valid && dut.slot_transport_fault == 2 && !dut.bind_ready,
             "stalled B held through persistent fault, never a fabricated joint");
        joint(1, kB, kFirstGroup, pack(kFirstSeq0, kFirstSeq1));
        test(dut.slot_transport_fault == 2 && !dut.scope_clear_fire,
             "actually accepted older held bind is observed, not marked as a clean release");
        tick();

        reset("late adapter fault after old B idle and rearm");
        residents();
        begin_b();
        release_b(true, true);
    }

    void foreign_release() {
        reset("foreign release cannot debit selected B");
        residents();
        begin_b();
        submit(0, kA, kSecondGroup, kSecondSeq0, kSecondSeq1);
        dut.tile_lease_active = 0;
        dut.source_release_fire = 1;
        dut.eval();
        test(dut.slot_transport_fault == 0 && !dut.protocol_fault && !dut.scope_clear_fire
             && !dut.bind_ready, "current foreign pulse cannot open clearance or create feedback");
        tick();
        dut.source_release_fire = 0;
        dut.eval();
        test(dut.protocol_fault && dut.slot_transport_fault == 2 && !dut.scope_clear_fire
             && !dut.scope_reserve_fire && !dut.bind_ready,
             "foreign checked-release pulse made sticky fault on old B only");
        scope(1, kB, kFirstGroup, pack(kFirstSeq0, kFirstSeq1), true);
        tick();
        test(dut.protocol_fault && dut.route_mask == 2 && dut.slot_transport_fault == 2,
             "clearing foreign pulse does not permit entry or erase selected ownership");
    }
};
} // namespace

int main(int argc, char** argv) {
    try {
        Test t;
        t.ctx.commandArgs(argc, argv);
        t.ctx.assertOn(true);
        t.success();
        t.negatives();
        t.adapter_faults();
        t.foreign_release();
        t.dut.final();
        std::cout << "P105_SELECTOR_UNIT PASS checks=" << t.checks
                  << " cycles=" << t.cycles << " cases=" << t.cases << '\n';
    } catch (const std::exception& error) {
        std::cerr << "P105_SELECTOR_UNIT FAIL " << error.what() << '\n';
        return 1;
    }
    return 0;
}
