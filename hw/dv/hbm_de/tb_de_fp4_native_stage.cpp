// SPDX-License-Identifier: Apache-2.0
#include "Vtb_de_fp4_native_stage_top.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <iterator>
#include <optional>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
constexpr unsigned Channels = 2, ByteCount = 64, Beats = 32;
constexpr unsigned SourceCodeBit = 7 * 72 + 54;  // Selected data in byte 62, not an unused lane.
enum Phy { ACT, PRE, RD, WR, REF };
using Bytes = std::vector<uint8_t>;
using Beat = std::array<uint8_t, ByteCount>;
using Code = std::array<uint32_t, 18>;
using Space = std::array<Beat, Beats>;

Bytes read(const std::string& filename) {
    std::ifstream file(filename, std::ios::binary);
    if (!file) throw std::runtime_error("failed to open fixture " + filename);
    Bytes result((std::istreambuf_iterator<char>(file)), std::istreambuf_iterator<char>());
    if (file.bad() || result.empty()) throw std::runtime_error("empty or corrupt fixture " + filename);
    return result;
}

struct Frame {
    Bytes stream, weights, scales;
};

Frame load(const std::string& root) {
    Frame f{read(root + "/frame.af4s"), read(root + "/weights.input"), read(root + "/scales.input")};
    if (f.weights.size() != 16 * f.scales.size()) throw std::runtime_error("inconsistent independent planes");
    return f;
}

void flip(Code& code, unsigned bit) { code.at(bit / 32) ^= 1u << (bit % 32); }

Code encode(const Beat& payload) {
    // Independent systematic Hamming model: XOR the positions of data ones
    // to obtain check bits, then take parity over all 71 protected bits.
    Code code{};
    for (unsigned lane = 0; lane < 8; ++lane) {
        unsigned data_index = 0, syndrome = 0, parity = 0;
        for (unsigned k = 1; k <= 71; ++k) {
            if (!(k & (k - 1))) continue;
            if ((payload[lane * 8 + data_index / 8] >> (data_index % 8)) & 1u) {
                flip(code, lane * 72 + k - 1);
                syndrome ^= k;
                parity ^= 1;
            }
            ++data_index;
        }
        for (unsigned k = 1; k < 72; k *= 2) {
            if (!(syndrome & k)) continue;
            flip(code, lane * 72 + k - 1);
            parity ^= 1;
        }
        if (parity) flip(code, lane * 72 + 71);
    }
    return code;
}

void overlay(Space& space, uint32_t base, const Bytes& data, size_t length) {
    if (length > data.size()) throw std::runtime_error("fixture overlay exceeds its byte vector");
    for (size_t i = 0; i < length; ++i) {
        const auto address = base + i;
        space.at(address / ByteCount).at(address % ByteCount) = data[i];
    }
}

struct Plan {
    uint32_t source = 62, weights = 0x130, scales = 0x27e;
    unsigned status = 0;
    bool invalid_preflight = false;
    size_t stored_weights = 0, stored_scales = 0;
    std::optional<unsigned> ce_read, ue_read, transport_read, transport_write;
    std::optional<unsigned> delayed_write, second_delayed_write;
    unsigned write_delay = 0, read_fault_delay = 0;
};

struct Pending {
    unsigned beat, token;
    uint64_t due;
    unsigned held;
    bool write, error;
    Code code;
};

class Bench {
public:
    Vtb_de_fp4_native_stage_top dut;
    uint64_t checks = 0, cycles = 0, held_write_cycles = 0, byte_count_published = 0;
    unsigned successful = 0, rejected = 0, corrected = 0, abort_drain_witnesses = 0;
    std::array<unsigned, Channels> phy_returns{};

    Bench() {
        dut.reset = 1;
        dut.clk = 0;
        dut.cmd_valid = 0;
        dut.rsp_ready = 0;
        dut.phy_cmd_ready = 0;
        dut.phy_cpl_valid = 0;
        dut.phy_cpl_error = 0;
        dut.eval();
        edge();
        dut.reset = 0;
        dut.eval();
    }

    void require(bool condition, const char* diagnostic) {
        if (!condition) throw std::runtime_error(label + ": " + diagnostic + " at cycle " + std::to_string(cycles));
        ++checks;
    }

    void run(const std::string& name, const Frame& f, const Plan& plan = {}) {
        label = name;
        route = plan;
        require(!pending[0] && !pending[1] && dut.cmd_ready, "previous load was not fully retired");
        Space initial{};
        for (unsigned b = 0; b < Beats; ++b)
            for (unsigned i = 0; i < ByteCount; ++i)
                initial[b][i] = uint8_t((113u * (b + i) + 89u) ^ (17u * b));
        if (!plan.invalid_preflight) overlay(initial, plan.source, f.stream, f.stream.size());
        for (unsigned i = 0; i < Beats; ++i) storage[i] = encode(initial[i]);
        if (plan.ce_read) flip(storage[*plan.ce_read], SourceCodeBit);
        if (plan.ue_read) {
            flip(storage[*plan.ue_read], SourceCodeBit);
            flip(storage[*plan.ue_read], SourceCodeBit + 1);
        }
        physical_reads.fill(0);
        physical_writes.fill(0);
        admission = {};
        saw_read_error = false;
        current_abort_witness = false;
        const size_t expected_w_blocks = plan.status ? plan.stored_weights : f.scales.size();
        const size_t expected_s_blocks = plan.status ? plan.stored_scales : f.scales.size();
        Space golden = initial;
        if (expected_w_blocks) overlay(golden, plan.weights, f.weights, expected_w_blocks * 16);
        if (expected_s_blocks) overlay(golden, plan.scales, f.scales, expected_s_blocks);
        const uint64_t waits_start = held_write_cycles;

        dut.cmd_valid = 1;
        dut.cmd_blocks = f.scales.size();
        dut.cmd_input_bytes = f.stream.size();
        dut.cmd_source_base = plan.source;
        dut.cmd_weight_base = plan.weights;
        dut.cmd_scale_base = plan.scales;
        dut.rsp_ready = 0;
        step();
        dut.cmd_valid = 0;
        // Live addresses are no longer the descriptor: protect against an
        // accidental use of input pins while the HBM interface is stalled.
        dut.cmd_blocks = 0;
        dut.cmd_input_bytes = 0;
        dut.cmd_source_base = 0;
        dut.cmd_weight_base = 0;
        dut.cmd_scale_base = 0;

        for (unsigned i = 0; i < 14000 && !dut.rsp_valid; ++i) step();
        require(dut.rsp_valid && dut.rsp_error == plan.status, "wrong terminal status or timeout");
        const auto compare_response = [&]() {
            require(dut.rsp_valid && dut.rsp_error == plan.status && !dut.cmd_ready,
                    "terminal status changed or new launch admitted under backpressure");
            require(dut.rsp_blocks == (plan.status ? 0 : f.scales.size())
                    && dut.rsp_weight_bytes == (plan.status ? 0 : f.weights.size())
                    && dut.rsp_scale_bytes == (plan.status ? 0 : f.scales.size()), "wrong published extents");
            require(bool(dut.rsp_source_corrected) == (!plan.status && plan.ce_read.has_value()),
                    "wrong source ECC telemetry");
            require(!pending[0] && !pending[1], "result before terminal physical completions");
        };
        for (unsigned i = 0; i < 5; ++i) {
            compare_response();
            step();
        }
        compare_response();

        for (unsigned i = 0; i < Beats; ++i) {
            Code expect = encode(golden[i]);
            if (plan.ce_read && i == *plan.ce_read) flip(expect, SourceCodeBit);
            if (plan.ue_read && i == *plan.ue_read) {
                flip(expect, SourceCodeBit);
                flip(expect, SourceCodeBit + 1);
            }
            require(storage[i] == expect, "exact physical destination or neighboring sentinel bytes differed");
        }
        if (plan.status == 0) {
            require(admission[1] == f.scales.size() && admission[2] == f.scales.size(), "not one put per block per plane");
            const unsigned start = plan.source / ByteCount, end = (plan.source + f.stream.size() - 1) / ByteCount;
            require(start < end && physical_reads[start] && physical_reads[end], "source did not traverse both native addresses");
            require(((start ^ end) & 1) != 0, "fixture did not span both modeled channels");
            if (plan.delayed_write)
                require(held_write_cycles > waits_start && physical_writes[*plan.delayed_write],
                        "held physical write completion was not exercised");
            byte_count_published += f.weights.size() + f.scales.size();
            ++successful;
            if (plan.ce_read) ++corrected;
        } else {
            ++rejected;
            if (plan.invalid_preflight)
                require(admission == std::array<unsigned, 3>{} && physical_reads == std::array<unsigned, Beats>{}
                        && physical_writes == std::array<unsigned, Beats>{}, "preflight leaked native traffic");
            if (plan.transport_read && plan.stored_weights) {
                require(saw_read_error && current_abort_witness && held_write_cycles > waits_start,
                        "source abort did not actually overlap a held destination completion");
                require(admission[1] == 1 && admission[2] == 1, "more blocks staged after source truncation");
                ++abort_drain_witnesses;
            }
            if (plan.ue_read)
                require(admission[1] == 0 && admission[2] == 0, "uncorrectable header emitted writes");
        }

        dut.rsp_ready = 1;
        step();
        dut.rsp_ready = 0;
        dut.eval();
        require(!dut.rsp_valid && dut.cmd_ready, "load could not be reused after terminal result");
    }

private:
    std::array<Code, Beats> storage{};
    std::array<std::optional<Pending>, Channels> pending{};
    std::array<std::array<std::optional<unsigned>, 8>, Channels> open{};
    std::array<unsigned, Beats> physical_reads{}, physical_writes{};
    std::array<unsigned, 3> admission{};
    std::string label = "reset";
    Plan route;
    bool saw_read_error = false, current_abort_witness = false;

    void edge() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
        ++cycles;
    }

    void step() {
        dut.phy_cmd_ready = 0;
        dut.phy_cpl_valid = 0;
        dut.phy_cpl_error = 0;
        for (unsigned ch = 0; ch < Channels; ++ch) {
            if (!pending[ch] && (cycles + ch) % 7 != 3) dut.phy_cmd_ready |= 1u << ch;
            if (!pending[ch] || pending[ch]->due > cycles) continue;
            auto& p = *pending[ch];
            if (p.write && (route.delayed_write == p.beat || route.second_delayed_write == p.beat)
                && p.held < route.write_delay) {
                ++p.held;
                ++held_write_cycles;
                require(!dut.rsp_valid, "result published while a plane's write acknowledgment is still withheld");
                if (saw_read_error) current_abort_witness = true;
                continue;
            }
            dut.phy_cpl_valid |= 1u << ch;
            dut.phy_cpl_error |= unsigned(p.error) << ch;
            dut.phy_cpl_token[ch] = p.token;
            for (unsigned i = 0; i < p.code.size(); ++i) dut.phy_cpl_rcode[ch][i] = p.code[i];
        }
        dut.eval();
        require(!dut.refresh_overdue && !dut.phy_protocol_fault && !dut.guard_protocol_fault,
                "unexpected failure below modeled memory attachment");
        for (unsigned port = 0; port < 3; ++port) admission[port] += (dut.guard_accept >> port) & 1u;
        for (unsigned ch = 0; ch < Channels; ++ch) {
            if ((dut.phy_cpl_valid >> ch) & 1u) {
                require((dut.phy_cpl_ready >> ch) & 1u, "issued PHY completion was not accepted");
                const auto p = *pending[ch];
                if (p.write && !p.error) storage[p.beat] = p.code;
                if (!p.write && p.error) saw_read_error = true;
                ++phy_returns[ch];
                pending[ch].reset();
            }
            if (!(((dut.phy_cmd_valid & dut.phy_cmd_ready) >> ch) & 1u)) continue;
            const unsigned row = dut.phy_cmd_row[ch], bank = dut.phy_cmd_bank[ch], col = dut.phy_cmd_col[ch];
            const unsigned op = dut.phy_cmd_op[ch];
            if (op == ACT) {
                require(!open[ch][bank], "ACT to open bank");
                open[ch][bank] = row;
            } else if (op == PRE) {
                require(bool(open[ch][bank]), "PRE to closed bank");
                open[ch][bank].reset();
            } else if (op == REF) {
                require(!open[ch][bank], "REF to open bank");
            } else {
                require((op == RD || op == WR) && open[ch][bank] == row && !pending[ch], "invalid CAS or overlapping model slot");
                const unsigned beat = (((row * 8 + bank) * 64) + col) * Channels + ch;
                require(beat < storage.size(), "unexpected access beyond seeded test aperture");
                const bool write = op == WR;
                const bool error = write ? route.transport_write == beat : route.transport_read == beat;
                const unsigned delay = !write && error ? route.read_fault_delay : 0;
                Code value = storage[beat];
                if (write) {
                    ++physical_writes[beat];
                    for (unsigned i = 0; i < value.size(); ++i) value[i] = dut.phy_cmd_wcode[ch][i];
                } else ++physical_reads[beat];
                pending[ch] = Pending{beat, dut.phy_cmd_token[ch], cycles + 3 + ch + delay, 0, write, error, value};
            }
        }
        edge();
    }
};
}  // namespace

int main(int argc, char** argv) {
    try {
        if (argc != 3) throw std::runtime_error("usage: af4s-native-stage MIXED_CASE_DIRECTORY SPARSE_CASE_DIRECTORY");
        const auto mixed = load(argv[1]);
        const auto sparse = load(argv[2]);
        if (mixed.scales.size() != 4 || sparse.scales.size() != 1 || mixed.stream.size() < 16
            || mixed.stream[8] != 2 || sparse.scales[0] != 0xff)
            throw std::runtime_error("required mixed/negative-zero fixture shape missing");
        Bench b;
        b.run("C++ mixed frame across two native channels", mixed, {.delayed_write = 4, .second_delayed_write = 10, .write_delay = 11});
        b.run("signed zero and ff scale from ECC-corrected source", sparse, {.ce_read = 0});
        Frame empty = mixed;
        empty.stream.clear();
        b.run("bad compressed descriptor", empty, {.status = 3, .invalid_preflight = true});
        b.run("source and weights overlap", mixed, {.source = 0x131, .status = 7, .invalid_preflight = true});
        b.run("source extent outside native aperture", mixed, {.source = 0x7fff'fff8, .status = 7, .invalid_preflight = true});
        b.run("destination overlaps", mixed, {.scales = 0x16f, .status = 4, .invalid_preflight = true});
        b.run("uncorrectable source header", mixed, {.status = 8, .ue_read = 0});
        b.run("later source fault drains captured puts", mixed, {.source = 52, .status = 8, .stored_weights = 1,
            .stored_scales = 1, .transport_read = 1, .delayed_write = 4, .write_delay = 62, .read_fault_delay = 32});
        b.run("failed scale destination completion", mixed, {.status = 5, .stored_weights = 1, .transport_write = 9});
        Frame malformed = mixed;
        malformed.stream[10] = 3;
        b.run("late syntax failure leaves the first pair private", malformed, {.status = 1, .stored_weights = 1, .stored_scales = 1});
        b.run("ordinary recovery without hardware reset", mixed);
        b.require(b.successful == 3 && b.rejected == 8 && b.corrected == 1 && b.abort_drain_witnesses == 1,
                  "required native-stage fixture or abort-drain witness was lost");
        b.dut.final();
        std::cout << "PASS de_fp4_native_stage checks=" << b.checks << " successful=" << b.successful
                  << " rejected=" << b.rejected << " published_bytes=" << b.byte_count_published
                  << " held_write_cycles=" << b.held_write_cycles << " corrected=" << b.corrected
                  << " abort_drains=" << b.abort_drain_witnesses << " phy_returns_ch0=" << b.phy_returns[0]
                  << " phy_returns_ch1=" << b.phy_returns[1] << " cycles=" << b.cycles << '\n';
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "FAIL de_fp4_native_stage: " << e.what() << '\n';
        return 1;
    }
}
