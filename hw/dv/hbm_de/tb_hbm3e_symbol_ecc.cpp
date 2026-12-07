// SPDX-License-Identifier: Apache-2.0

#include "VVX_hbm3e_symbol_ecc.h"
#include "verilated.h"

#include <array>
#include <cstdint>
#include <iostream>
#include <random>
#include <stdexcept>
#include <string>
#include <utility>

namespace {
constexpr unsigned lanes = 2, data_bytes = 64, code_bytes = 72, symbols = 36;
using Data = std::array<uint8_t, data_bytes>;
using Code = std::array<uint8_t, code_bytes>;

// Independent GF oracle: polynomial multiplication followed by reduction.
// The encoder below solves a syndrome system rather than copying the RTL's
// division shift register or its fixed generator coefficients.
uint8_t product(uint8_t a, uint8_t b) {
    uint32_t p = 0;
    for (unsigned i = 0; i < 8; ++i)
        if ((b >> i) & 1) p ^= uint32_t(a) << i;
    for (int i = 14; i >= 8; --i)
        if ((p >> i) & 1) p ^= 0x11du << (i - 8);
    return static_cast<uint8_t>(p);
}

uint8_t power(uint8_t a, unsigned n) {
    uint8_t r = 1;
    for (; n != 0; n >>= 1) {
        if ((n & 1) != 0) r = product(r, a);
        a = product(a, a);
    }
    return r;
}

uint8_t evaluation_coefficient(unsigned root, unsigned position) {
    return power(2, root * (symbols - 1 - position));
}

template <size_t N>
using Matrix = std::array<std::array<uint8_t, N + 1>, N>;

template <size_t N>
std::array<uint8_t, N> solve(Matrix<N> m) {
    for (size_t k = 0; k < N; ++k) {
        size_t pivot = k;
        while (pivot < N && m[pivot][k] == 0) ++pivot;
        if (pivot == N) throw std::runtime_error("oracle syndrome matrix is singular");
        std::swap(m[k], m[pivot]);
        const uint8_t inv = power(m[k][k], 254);
        for (size_t j = k; j <= N; ++j) m[k][j] = product(m[k][j], inv);
        for (size_t i = 0; i < N; ++i) {
            if (i == k) continue;
            const uint8_t v = m[i][k];
            for (size_t j = k; j <= N; ++j) m[i][j] ^= product(v, m[k][j]);
        }
    }
    std::array<uint8_t, N> result{};
    for (size_t i = 0; i < N; ++i) result[i] = m[i][N];
    return result;
}

Code reference_encode(const Data& data) {
    Code code{};
    for (unsigned i = 0; i < data_bytes; ++i) code[i] = data[i];
    for (unsigned lane = 0; lane < lanes; ++lane) {
        Matrix<4> m{};
        for (unsigned j = 0; j < 4; ++j) {
            for (unsigned i = 0; i < 4; ++i)
                m[j][i] = evaluation_coefficient(j + 1, 32 + i);
            for (unsigned i = 0; i < 32; ++i)
                m[j][4] ^= product(data[2 * i + lane], evaluation_coefficient(j + 1, i));
        }
        const auto parity = solve<4>(m);
        for (unsigned j = 0; j < parity.size(); ++j) code[data_bytes + 2 * j + lane] = parity[j];
    }
    return code;
}

std::array<uint8_t, 4> syndromes(const Code& code, unsigned lane) {
    std::array<uint8_t, 4> out{};
    for (unsigned j = 0; j < out.size(); ++j) {
        for (unsigned k = 0; k < symbols; ++k)
            out[j] ^= product(code[2 * k + lane], evaluation_coefficient(j + 1, k));
    }
    return out;
}

template <size_t N, typename Wide>
void write_port(Wide& port, const std::array<uint8_t, N>& data) {
    static_assert(N % 4 == 0);
    for (size_t i = 0; i < N; i += 4) {
        port[i / 4] = uint32_t(data[i]) | (uint32_t(data[i + 1]) << 8)
                    | (uint32_t(data[i + 2]) << 16) | (uint32_t(data[i + 3]) << 24);
    }
}

template <size_t N, typename Wide>
std::array<uint8_t, N> read_port(const Wide& port) {
    std::array<uint8_t, N> data{};
    for (size_t i = 0; i < N; ++i)
        data[i] = static_cast<uint8_t>(port[i / 4] >> (8 * (i % 4)));
    return data;
}

struct Result {
    Data data;
    Code code;
    unsigned repaired;
    unsigned failed;
    bool corrected;
    bool error;
    bool operator==(const Result& other) const {
        return data == other.data && code == other.code && repaired == other.repaired
            && failed == other.failed && corrected == other.corrected && error == other.error;
    }
};

class Bench {
public:
    VVX_hbm3e_symbol_ecc d;
    uint64_t checks = 0, cycles = 0, jobs = 0;
    uint64_t stall_cycles = 0;
    unsigned max_latency = 0;

    Bench() {
        d.clk = 0;
        d.req_valid = 0;
        d.rsp_ready = 0;
        reset();
    }

    void require(bool condition, const char* description) {
        if (!condition)
            throw std::runtime_error("job " + std::to_string(jobs) + ": " + description);
        ++checks;
    }

    void tick() {
        d.clk = 1;
        d.eval();
        d.clk = 0;
        d.eval();
        ++cycles;
    }

    void reset() {
        d.reset = 1;
        d.eval();
        tick();
        d.reset = 0;
        d.eval();
        require(d.req_ready && !d.rsp_valid, "reset did not discard transaction");
    }

    void start(bool decode, bool repair, const Data& data, const Code& code) {
        require(d.req_ready && !d.rsp_valid, "codec not idle before descriptor");
        d.req_valid = 1;
        d.req_decode = decode;
        d.req_correct = repair;
        write_port(d.req_data, data);
        write_port(d.req_code, code);
        d.eval();
        tick();
        d.req_valid = 0;
        // Change all descriptor fields immediately after acceptance; their
        // old values must be latched rather than consulted during decoding.
        d.req_decode = !decode;
        d.req_correct = !repair;
        write_port(d.req_data, Data{});
        write_port(d.req_code, Code{});
        d.eval();
        ++jobs;
    }

    Result result() const {
        return {read_port<data_bytes>(d.rsp_data), read_port<code_bytes>(d.rsp_code),
                d.rsp_corrected_lanes, d.rsp_failed_lanes,
                static_cast<bool>(d.rsp_corrected), static_cast<bool>(d.rsp_error)};
    }

    void wait_response() {
        for (unsigned i = 0; i < 75; ++i) {
            if (d.rsp_valid) {
                if (max_latency < i) max_latency = i;
                return;
            }
            require(!d.req_ready, "new descriptor accepted while engine busy");
            tick();
        }
        require(false, "response exceeded bounded scan latency");
    }

    void transact(bool decode, bool repair, const Data& uncompressed, const Code& input,
                  const Code& expected, unsigned corrected, unsigned failed,
                  const char* status_message = "wrong interleave status") {
        start(decode, repair, uncompressed, input);
        wait_response();
        const Result r = result();
        require(r.repaired == corrected && r.failed == failed, status_message);
        require(r.corrected == (corrected != 0) && r.error == (failed != 0), "wrong aggregate status");
        require(r.code == expected, "wrong systematic codeword or parity");
        for (unsigned i = 0; i < data_bytes; ++i)
            require(r.data[i] == expected[i], "wrong decoded byte");
        if (jobs % 7 == 0) {
            for (unsigned i = 0; i < 5; ++i) {
                tick();
                require(d.rsp_valid && !d.req_ready && result() == r, "stalled response changed");
                ++stall_cycles;
            }
        }
        d.rsp_ready = 1;
        d.eval();
        tick();
        d.rsp_ready = 0;
        d.eval();
        require(d.req_ready && !d.rsp_valid, "codec did not retire response");
    }
};

uint8_t nonzero(std::mt19937& rng) { return static_cast<uint8_t>(1 + rng() % 255); }

} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        std::mt19937 rng(0x3623a13u);
        Bench b;
        Data ramp{};
        for (unsigned i = 0; i < data_bytes; ++i) ramp[i] = static_cast<uint8_t>(i);
        const Code golden = reference_encode(ramp);
        unsigned gold_cases = 0;
        for (unsigned i = 0; i < 64; ++i) {
            Data data{};
            for (auto& byte : data) byte = static_cast<uint8_t>(rng());
            if (i == 0) data = {};
            if (i == 1) data.fill(0xff);
            if (i == 2) data = ramp;
            const Code expected = reference_encode(data);
            for (unsigned lane = 0; lane < lanes; ++lane)
                b.require(syndromes(expected, lane) == std::array<uint8_t, 4>{}, "golden code has syndrome");
            b.transact(false, false, data, {}, expected, 0, 0);
            b.transact(true, true, {}, expected, expected, 0, 0);
            b.transact(true, false, {}, expected, expected, 0, 0);
            ++gold_cases;
        }

        // Exhaust every nonzero byte error value at every data or parity
        // position. This is arbitrary symbol corruption, not bit-only ECC.
        unsigned singles = 0;
        for (unsigned pos = 0; pos < code_bytes; ++pos) {
            for (unsigned delta = 1; delta < 256; ++delta) {
                auto corrupt = golden;
                corrupt[pos] ^= static_cast<uint8_t>(delta);
                b.transact(true, true, {}, corrupt, golden, 1u << (pos % 2), 0);
                ++singles;
            }
        }

        unsigned two_lane = 0;
        for (unsigned i = 0; i < symbols; ++i) {
            for (unsigned j = 0; j < symbols; ++j) {
                auto corrupt = golden;
                corrupt[2 * i] ^= nonzero(rng);
                corrupt[2 * j + 1] ^= nonzero(rng);
                b.transact(true, true, {}, corrupt, golden, 3, 0);
                ++two_lane;
            }
        }

        unsigned rejects = 0;
        for (unsigned lane = 0; lane < lanes; ++lane) {
            for (unsigned i = 0; i < symbols; ++i) {
                for (unsigned j = i + 1; j < symbols; ++j) {
                    auto corrupt = golden;
                    corrupt[2 * i + lane] ^= nonzero(rng);
                    corrupt[2 * j + lane] ^= nonzero(rng);
                    // Repairable damage on the other interleave must not
                    // publish a partially valid code/data beat.
                    corrupt[2 * (rng() % symbols) + (1 - lane)] ^= nonzero(rng);
                    b.transact(true, true, {}, corrupt, {}, 0, 1u << lane);
                    ++rejects;
                }
            }
        }

        // Three errors deliberately reproduce the first three syndromes of
        // a false single-symbol correction; only S4 distinguishes them.
        constexpr std::array<unsigned, 3> bad_pos{1, 11, 32};
        constexpr unsigned false_pos = 7;
        constexpr uint8_t false_magnitude = 0x9d;
        Matrix<3> trap{};
        for (unsigned row = 0; row < 3; ++row) {
            for (unsigned k = 0; k < bad_pos.size(); ++k)
                trap[row][k] = evaluation_coefficient(row + 1, bad_pos[k]);
            trap[row][3] = product(false_magnitude, evaluation_coefficient(row + 1, false_pos));
        }
        const auto deltas = solve<3>(trap);
        for (unsigned lane = 0; lane < lanes; ++lane) {
            Code bad = golden, fake = golden;
            fake[2 * false_pos + lane] ^= false_magnitude;
            for (unsigned k = 0; k < bad_pos.size(); ++k) {
                b.require(deltas[k] != 0, "S4 trap did not contain three nonzero errors");
                bad[2 * bad_pos[k] + lane] ^= deltas[k];
            }
            const auto actual = syndromes(bad, lane), alias = syndromes(fake, lane);
            b.require(actual[0] == alias[0] && actual[1] == alias[1] && actual[2] == alias[2] &&
                      actual[3] != alias[3], "S4 negative control did not reach syndrome alias");
            b.transact(true, true, {}, bad, {}, 0, 1u << lane,
                       "fourth syndrome needed to reject false single-symbol alias");
            ++rejects;

            // A pair with S1 = 0 but other nonzero syndromes must not
            // appear clean or attempt a divide-by-zero locator search.
            bad = golden;
            bad[lane] ^= 0x53;
            bad[2 + lane] ^= product(0x53, 2);
            const auto zero_s1 = syndromes(bad, lane);
            b.require(zero_s1[0] == 0 && zero_s1[1] != 0, "cancelling S1 fixture invalid");
            b.transact(true, true, {}, bad, {}, 0, 1u << lane);
            ++rejects;
        }

        // Exercise every detect-only error weight through the distance
        // envelope, and randomized triple faults in correction mode.
        unsigned detections = 0;
        for (unsigned errors = 1; errors <= 4; ++errors) {
            for (unsigned lane = 0; lane < lanes; ++lane) {
                for (unsigned trial = 0; trial < 90; ++trial) {
                    Code bad = golden;
                    uint64_t used = 0;
                    for (unsigned k = 0; k < errors; ++k) {
                        unsigned at;
                        do { at = rng() % symbols; } while ((used >> at) & 1);
                        used |= uint64_t{1} << at;
                        bad[2 * at + lane] ^= nonzero(rng);
                    }
                    b.transact(true, false, {}, bad, {}, 0, 1u << lane);
                    ++detections;
                    if (errors == 3) {
                        b.transact(true, true, {}, bad, {}, 0, 1u << lane);
                        ++rejects;
                    }
                }
            }
        }

        // Both interleaves rejected; corrected flags/data must be suppressed.
        auto corrupt = golden;
        for (unsigned i = 0; i < 4; ++i) corrupt[i] ^= nonzero(rng);
        b.transact(true, true, {}, corrupt, {}, 0, 3);
        ++rejects;

        b.start(true, true, {}, corrupt);
        for (unsigned i = 0; i < 12; ++i) b.tick();
        b.require(!b.d.rsp_valid && !b.d.req_ready, "reset test did not interrupt an active scan");
        b.reset();
        b.start(false, false, ramp, {});
        b.wait_response();
        b.tick();
        b.require(b.d.rsp_valid, "reset test lacked a stalled response");
        b.reset();
        b.transact(true, true, {}, golden, golden, 0, 0);

        b.d.final();
        std::cout << "PASS hbm3e_symbol_ecc checks=" << b.checks << " jobs=" << b.jobs
                  << " golden_data_beats=" << gold_cases << " exhaustive_single_symbols=" << singles
                  << " two_interleave_locations=" << two_lane << " multisyms_rejected=" << rejects
                  << " detect_only_rejected=" << detections << " response_backpressure_cycles=" << b.stall_cycles
                  << " max_latency=" << b.max_latency << " cycles=" << b.cycles << '\n';
    } catch (const std::exception& e) {
        std::cerr << "tb_hbm3e_symbol_ecc: " << e.what() << '\n';
        return 1;
    }
}
