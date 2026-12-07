// SPDX-License-Identifier: Apache-2.0
#include "VVX_hbm3e_secded.h"

#include <array>
#include <cstdint>
#include <iostream>
#include <random>
#include <stdexcept>

namespace {
using Code = std::array<uint32_t, 3>;

void flip(Code& code, unsigned bit) {
    code.at(bit / 32) ^= uint32_t{1} << (bit % 32);
}

// Generate the reference by populating the data positions and imposing seven
// independent parity equations, then whole-code even parity.
Code reference(uint64_t data) {
    Code code{};
    unsigned input = 0;
    std::array<unsigned, 7> checks{};
    for (unsigned position = 1; position < 72; ++position) {
        if (!(position & (position - 1))) continue;
        if ((data >> input++) & 1) {
            flip(code, position - 1);
            for (unsigned i = 0; i < checks.size(); ++i)
                checks[i] ^= (position >> i) & 1;
        }
    }
    for (unsigned i = 0; i < checks.size(); ++i)
        if (checks[i]) flip(code, (1u << i) - 1);
    if ((__builtin_popcount(code[0]) + __builtin_popcount(code[1])
         + __builtin_popcount(code[2])) & 1)
        flip(code, 71);
    return code;
}

void drive(VVX_hbm3e_secded& dut, const Code& code) {
    for (unsigned i = 0; i < code.size(); ++i)
        dut.code_in[i] = code[i];
    dut.eval();
}
}

int main() {
    try {
        VVX_hbm3e_secded dut;
        std::mt19937_64 rng(0xb216ecc);
        unsigned checks = 0;
        auto check = [&checks](bool ok, const char* description) {
            ++checks;
            if (!ok) throw std::runtime_error(description);
        };
        for (unsigned word = 0; word < 16; ++word) {
            const uint64_t value = word == 0 ? 0 : word == 1 ? ~uint64_t{0} : rng();
            auto code = reference(value);
            dut.data_in = value;
            drive(dut, code);
            for (unsigned i = 0; i < code.size(); ++i)
                check(dut.encoded[i] == code[i], "encoding mismatch");
            check(dut.decoded == value && !dut.corrected && !dut.uncorrectable,
                  "clean word not delivered");
            for (unsigned i = 0; i < 72; ++i) {
                auto bad = code;
                flip(bad, i);
                drive(dut, bad);
                check(dut.corrected && !dut.uncorrectable && dut.decoded == value,
                      "single-bit correction failed");
                for (unsigned j = 0; j < code.size(); ++j)
                    check(dut.corrected_code[j] == code[j], "codeword not repaired");
                for (unsigned j = i + 1; j < 72; ++j) {
                    auto double_bad = bad;
                    flip(double_bad, j);
                    drive(dut, double_bad);
                    check(!dut.corrected && dut.uncorrectable && dut.decoded == 0,
                          "double-bit error not rejected");
                }
            }
        }
        dut.final();
        std::cout << "PASS hbm3e_secded checks=" << checks << '\n';
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
