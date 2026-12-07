// SPDX-License-Identifier: Apache-2.0
#include "Vtb_cp_b2_queue_aperture.h"
#include "verilated.h"

#include <array>
#include <cstdint>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <vector>

namespace {

enum class Kind { none, global, queue };

struct Field {
    Kind kind = Kind::none;
    unsigned queue = 0;
    unsigned offset = 0;
};

class Bench {
public:
    Bench() {
        dut.clk = 0;
        dut.reset = 1;
        dut.probe_addr = 0;
        dut.legacy_valid = 0;
        edge();
        dut.reset = 0;
    }

    void check(bool condition, const char* reason) {
        ++checks;
        if (!condition) {
            std::ostringstream error;
            error << reason << " at byte 0x" << std::hex << std::setw(4) << std::setfill('0') << dut.probe_addr;
            throw std::runtime_error(error.str());
        }
    }

    void geometry(unsigned addr, Field field) {
        dut.probe_addr = addr;
        dut.eval();
        const bool in_window = addr < 8192;
        const bool hit_global = field.kind == Kind::global;
        const bool hit_queue = field.kind == Kind::queue;
        check(dut.in_aperture == in_window, "wrong 8 KiB aperture membership");
        check(!(dut.global_hit && dut.queue_hit), "overlapping global and queue hits");
        check(dut.global_hit == hit_global && dut.queue_hit == hit_queue, "wrong register window hit");
        check(dut.queue_id == field.queue && dut.byte_offset == field.offset,
              "wrong queue/offset or inactive-field alias");

        in_bytes += in_window;
        outside_bytes += !in_window;
        unaligned += addr % 4 != 0;
        if (dut.global_hit) {
            const auto word = dut.byte_offset / 4;
            check(!seen_global[word], "global word aliased at a second byte address");
            seen_global[word] = true;
            ++global_hits;
        }
        if (dut.queue_hit) {
            const auto q = dut.queue_id;
            const auto word = dut.byte_offset / 4;
            check(!seen_queue[q][word], "queue word aliased at a second byte address");
            seen_queue[q][word] = true;
            ++queue_hits;
            extension_hits += q >= 60;
        }
    }

    void legacy_read(Field field) {
        const unsigned addr = dut.probe_addr;
        dut.legacy_valid = 1;
        dut.eval();
        check(dut.legacy_ready && !dut.legacy_rvalid, "stock AR was not ready for exactly one request");
        edge();
        dut.legacy_valid = 0;
        edge();
        check(dut.legacy_rvalid, "stock read response did not appear");
        const bool expected_hit = field.kind != Kind::none;
        check(dut.legacy_rresp == (expected_hit ? 0 : 3), "stock legacy hit/miss differs");
        check(expected_hit == bool(dut.global_hit || dut.queue_hit), "new decoder differs from legacy read");
        if (field.kind == Kind::queue && field.offset == 0x28) {
            check(dut.legacy_rdata == 0x89ab1000U + dut.queue_id,
                  "stock per-queue sequence field is not at the decoded byte address");
            ++stock_qid_reads;
        }
        if (field.kind == Kind::queue && field.offset == 0x30) {
            check(dut.legacy_rdata == 0x5a71290cU, "stock last DCR response offset differs");
            ++stock_dcr_reads;
        }
        if (addr == 0x08)
            check((dut.legacy_rdata & 0xffU) == 60, "reference register bank not configured for 60 queues");
        ++stock_reads;
        stock_hits += expected_hit;
        edge();
        check(!dut.legacy_rvalid, "stock read was duplicated or not accepted");
    }

    void finish() {
        for (const auto seen : seen_global)
            check(seen, "not all global words reached");
        for (const auto& queue : seen_queue)
            for (const auto seen : queue)
                check(seen, "not all per-queue words reached");
        check(in_bytes == 8192 && outside_bytes == 57344 && unaligned == 49152 &&
              global_hits == 16 && queue_hits == 1024 && extension_hits == 64 &&
              stock_reads == 4096 && stock_hits == 976 && stock_qid_reads == 60 && stock_dcr_reads == 60,
              "address coverage totals differ");
        std::cout << "PASS cp_b2_queue_aperture checks=" << checks
                  << " addresses=" << in_bytes + outside_bytes << " in_aperture=" << in_bytes
                  << " outside=" << outside_bytes << " unaligned=" << unaligned
                  << " global_hits=" << global_hits << " queue_hits=" << queue_hits
                  << " extension_hits=" << extension_hits << " stock_reads=" << stock_reads
                  << " stock_hits=" << stock_hits << " stock_qid_reads=" << stock_qid_reads
                  << " stock_dcr_reads=" << stock_dcr_reads << '\n';
    }

private:
    void edge() {
        dut.clk = 0;
        dut.eval();
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
    }

    Vtb_cp_b2_queue_aperture dut;
    std::array<bool, 16> seen_global{};
    std::array<std::array<bool, 16>, 64> seen_queue{};
    unsigned checks = 0, in_bytes = 0, outside_bytes = 0, unaligned = 0;
    unsigned global_hits = 0, queue_hits = 0, extension_hits = 0;
    unsigned stock_reads = 0, stock_hits = 0, stock_qid_reads = 0, stock_dcr_reads = 0;
};

std::vector<Field> expected_layout() {
    // Construct independent byte-addressed occupancy, not an RTL bit slice.
    constexpr std::array<unsigned, 16> offsets{
        0x00, 0x04, 0x08, 0x0c, 0x10, 0x14, 0x18, 0x1c,
        0x20, 0x24, 0x28, 0x2c, 0x30, 0x34, 0x38, 0x3c,
    };
    std::vector<Field> table(65536);
    for (const auto offset : offsets)
        table.at(offset) = Field{Kind::global, 0, offset};
    unsigned queue_base = 0x100;
    for (unsigned q = 0; q < 64; ++q) {
        for (const auto offset : offsets)
            table.at(queue_base + offset) = Field{Kind::queue, q, offset};
        queue_base += 0x40;
    }
    return table;
}

} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        Bench bench;
        const auto table = expected_layout();
        for (unsigned addr = 0; addr < table.size(); ++addr) {
            bench.geometry(addr, table[addr]);
            if (addr < 0x1000)
                bench.legacy_read(table[addr]);
        }
        bench.finish();
    } catch (const std::exception& error) {
        std::cerr << "test_cp_b2_queue_aperture: " << error.what() << '\n';
        return 1;
    }
}
