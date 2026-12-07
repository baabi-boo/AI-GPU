// SPDX-License-Identifier: Apache-2.0
#include "VVX_hbm3e_codeword_port.h"

#include <array>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>
#include <string_view>

#ifndef CODEWORD_TEST_MODE
#define CODEWORD_TEST_MODE 0
#endif
#ifndef CODEWORD_TEST_BITS
#define CODEWORD_TEST_BITS 512
#endif

namespace {
constexpr unsigned Mode = CODEWORD_TEST_MODE, DataBytes = CODEWORD_TEST_BITS / 8;
constexpr unsigned CodeBytes = (DataBytes / 8) * 9;
static_assert(DataBytes == 64 || (DataBytes == 16 && Mode == 0));
using Data = std::array<uint8_t, DataBytes>;
using Code = std::array<uint8_t, CodeBytes>;

struct Golden {
    std::string_view bytes, hamming, symbol_parity;
};

// Literal media fixtures, not generated from this DUT or a previous write.
// Hamming bytes were derived from independent parity equations, and RS bytes
// by solving the four zero-syndrome equations at alpha^1 through alpha^4
// for each interleave (0x11d). Neither copies the leaf's encode procedure.
constexpr std::array<Golden, 4> vectors{{
    {"000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f"
     "202122232425262728292a2b2c2d2e2f303132333435363738393a3b3c3d3e3f",
     "019040600041814103c9904161024383c38708914262044585c58bc091436306478"
     "7470f0a924464084989c913c29245650a4b8b4b97039346660c4d8d4d9bcb9347670e4f8fcf1f",
     "a9dc83c220875d8b"},
    {"cf9c693682513c8b5526f35c28fb4611fb481de2b605e8bf01d2a708dcaf72c5"
     "a774c19e6a3994633d8e5b3480532ef95320f54a1eed4017e9ba0fe0b407daad",
     "f5cc33cd8d6014cf45a5e5649e17cabed108df8fa9c3b86d017adf8420fa9402f"
     "7abdce2b64a2e58a75a0ee5b164e3718b0de094cbfc9f85a45e92473bd08bcd2ef70138ed8176d6",
     "ee5ee1b12bcab171"},
    {"a2130000000000864a000000000000fb5c00000000000000000000000000003d"
     "2f000000000000000000000000000000420000000000000000000000000000e6",
     "1aba020000000080c35884008000000040fd6305000000000000008b8000800000"
     "00409efd02000000000000000000000000000000009a04000000000000800b00000000000080f3",
     "6509e5c723b08583"},
    {"ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff"
     "ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff",
     "ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff"
     "ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff",
     "c8c8cece33332020"},
}};

unsigned nibble(char value) {
    if (value >= '0' && value <= '9') return unsigned(value - '0');
    if (value >= 'a' && value <= 'f') return unsigned(value - 'a' + 10);
    throw std::runtime_error("invalid literal hex fixture");
}

template <size_t N>
std::array<uint8_t, N> prefix(std::string_view s, size_t full) {
    if (s.size() != 2 * full || N > full) throw std::runtime_error("wrong literal fixture width");
    std::array<uint8_t, N> out{};
    for (size_t i = 0; i < N; ++i) out[i] = uint8_t(16 * nibble(s[2 * i]) + nibble(s[2 * i + 1]));
    return out;
}

template <typename Port, size_t N>
void write(Port& port, const std::array<uint8_t, N>& bytes) {
    for (size_t word = 0; word < (N + 3) / 4; ++word) {
        uint32_t value = 0;
        for (size_t lane = 0; lane < 4 && word * 4 + lane < N; ++lane)
            value |= uint32_t(bytes[word * 4 + lane]) << (8 * lane);
        port[word] = value;
    }
}

template <size_t N, typename Port>
std::array<uint8_t, N> read(const Port& port) {
    std::array<uint8_t, N> bytes{};
    for (size_t i = 0; i < N; ++i) bytes[i] = uint8_t(port[i / 4] >> (8 * (i % 4)));
    return bytes;
}

void flip_bit(Code& code, unsigned bit) { code.at(bit / 8) ^= uint8_t(1 << (bit % 8)); }

struct Payload {
    Data data;
    Code code;
    uint8_t tag;
    bool decode;
};

struct Status {
    bool corrected = false, error = false;
};

class Bench {
public:
    VVX_hbm3e_codeword_port dut;
    uint64_t checks = 0, cycles = 0, held = 0, blocked_offers = 0;
    unsigned encodes = 0, decodes = 0, repaired = 0, failures = 0, reset_aborts = 0, accepted = 0;

    Bench() {
        dut.clk = 0;
        initialize();
    }

    void check(bool ok, const char* detail) {
        if (!ok) throw std::runtime_error(std::string(detail) + " at cycle " + std::to_string(cycles));
        ++checks;
    }

    void tick() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
        ++cycles;
    }

    void offer(const Payload& p) {
        dut.req_valid = 1;
        dut.req_decode = p.decode;
        dut.req_tag = p.tag;
        write(dut.req_data, p.data);
        write(dut.req_code, p.code);
        dut.eval();
    }

    void take(const Payload& p) {
        check(dut.req_valid && dut.req_ready && !dut.rsp_valid, "request did not have exclusive codec ownership");
        tick();
        ++accepted;
        // Prove the accepted fields aren't live wires while the caller is idle.
        dut.req_valid = 0;
        dut.req_decode = !p.decode;
        dut.req_tag = p.tag ^ 0xff;
        write(dut.req_data, Data{});
        write(dut.req_code, Code{});
        dut.eval();
    }

    void launch(const Payload& p) { offer(p); take(p); }

    void await() {
        for (unsigned t = 0; t < 96 && !dut.rsp_valid; ++t) {
            check(!dut.req_ready, "another tag admitted before the active codec finished");
            if (dut.req_valid) ++blocked_offers;
            tick();
        }
        check(dut.rsp_valid && !dut.req_ready, "missing exclusive codec result");
    }

    void verify(const Payload& want, Status status) {
        check(dut.storage_format == Mode, "wrong static on-media format ID");
        check(dut.rsp_valid && dut.rsp_tag == want.tag && bool(dut.rsp_decode) == want.decode,
              "result lost accepted tag or direction");
        check(bool(dut.rsp_error) == status.error && bool(dut.rsp_corrected) == status.corrected,
              "incorrect whole-beat ECC status");
        check(read<DataBytes>(dut.rsp_data) == (status.error ? Data{} : want.data), "incorrect data or failed beat exposed data");
        check(read<CodeBytes>(dut.rsp_code) == (status.error ? Code{} : want.code), "incorrect codeword or failed beat exposed code");
    }

    Code complete(const Payload& want, Status status = {}, unsigned stall = 3) {
        await();
        for (unsigned i = 0; i < stall; ++i) {
            check(!dut.rsp_ready && !dut.req_ready, "early retirement or admission across stalled result");
            verify(want, status);
            ++held;
            if (dut.req_valid) ++blocked_offers;
            tick();
        }
        verify(want, status);
        const Code stored = read<CodeBytes>(dut.rsp_code);
        dut.rsp_ready = 1;
        tick();
        dut.rsp_ready = 0;
        dut.eval();
        check(!dut.rsp_valid && dut.req_ready, "response handshake did not retire exactly one transaction");
        if (want.decode) ++decodes; else ++encodes;
        if (status.corrected) ++repaired;
        if (status.error) ++failures;
        return stored;
    }

    Code transact(const Payload& p, const Payload& want, Status status = {}, unsigned stall = 3) {
        launch(p);
        return complete(want, status, stall);
    }

    void cancel(const Payload& active, bool hold_result, const Payload& next) {
        launch(active);
        offer(next);
        if (hold_result) await(); else tick();
        check(!dut.req_ready, "reset fixture did not enter its intended in-flight phase");
        if (hold_result) check(dut.rsp_valid, "reset fixture did not hold an actual response");
        if (!hold_result && Mode == 1) check(!dut.rsp_valid, "symbol reset missed sequential work window");
        initialize();
        ++reset_aborts;
        for (unsigned t = 0; t < 80; ++t) {
            check(dut.req_ready && !dut.rsp_valid && !dut.rsp_corrected && !dut.rsp_error,
                  "unretired result resurrected after reset");
            tick();
        }
    }

private:
    void initialize() {
        dut.req_valid = 0;
        dut.rsp_ready = 0;
        dut.reset = 1;
        dut.eval();
        check(!dut.req_ready && !dut.rsp_valid, "reset did not suppress both handshakes");
        tick();
        dut.reset = 0;
        dut.eval();
        check(dut.req_ready && !dut.rsp_valid && dut.storage_format == Mode, "reset retained a transaction or changed format");
    }
};
}  // namespace

int main() {
    try {
        Bench b;
        std::array<Data, vectors.size()> golden_data{};
        std::array<Code, vectors.size()> golden_code{}, stored{};
        const auto junk_data = prefix<DataBytes>(vectors[3].bytes, 64);
        for (size_t i = 0; i < vectors.size(); ++i) {
            const auto& vec = vectors[i];
            golden_data[i] = prefix<DataBytes>(vec.bytes, 64);
            const auto legacy = prefix<CodeBytes>(vec.hamming, 72);
            auto symbol = legacy;
            if constexpr (DataBytes == 64) {
                const auto parity = prefix<8>(vec.symbol_parity, 8);
                for (size_t byte = 0; byte < DataBytes; ++byte) symbol[byte] = golden_data[i][byte];
                for (size_t byte = 0; byte < parity.size(); ++byte) symbol[DataBytes + byte] = parity[byte];
                b.check(legacy != symbol, "test formats accidentally shared their nonzero codeword");
            }
            golden_code[i] = Mode == 0 ? legacy : symbol;
        }

        for (size_t i = 0; i < vectors.size(); ++i) {
            const auto& data = golden_data[i];
            const auto& code = golden_code[i];
            // Read from an independently preloaded code, then encode and
            // round-trip the actual stored bytes. Don't loop wires together.
            b.transact({junk_data, code, uint8_t(0xe0 + i), true}, {data, code, uint8_t(0xe0 + i), true});
            stored[i] = b.transact({data, golden_code[3], uint8_t(i), false}, {data, code, uint8_t(i), false});
            b.transact({junk_data, stored[i], uint8_t(0x80 + i), true}, {data, code, uint8_t(0x80 + i), true});
        }

        const auto& data = golden_data[0];
        const auto& code = golden_code[0];
        const unsigned positions = CodeBytes * (Mode == 0 ? 8 : 1);
        for (unsigned pos = 0; pos < positions; ++pos) {
            Code damaged = code;
            if (Mode == 0) flip_bit(damaged, pos);
            else damaged[pos] ^= uint8_t(1 + (53 * pos) % 255);
            const auto tag = uint8_t(pos * 31 + 7);
            b.transact({junk_data, damaged, tag, true}, {data, code, tag, true}, {.corrected = true}, 1 + pos % 4);
        }

        Code repaired_pair = code, failed_pair = code;
        if (Mode == 0) {
            flip_bit(repaired_pair, 2);
            flip_bit(repaired_pair, CodeBytes * 8 - 1);
            failed_pair = repaired_pair;
            flip_bit(failed_pair, 5);
        } else {
            repaired_pair[0] ^= 0x17;
            repaired_pair[CodeBytes - 1] ^= 0xb5;
            failed_pair = repaired_pair;
            failed_pair[2] ^= 0xda;
        }
        b.transact({junk_data, repaired_pair, 0x5e, true}, {data, code, 0x5e, true}, {.corrected = true});
        b.transact({junk_data, failed_pair, 0x6f, true}, {data, code, 0x6f, true}, {.error = true}, 6);

        // Next valid is stable while blocked, yet differs in tag, direction,
        // code and data: it may be accepted only after the first retirement.
        const Payload first{junk_data, repaired_pair, 0xff, true};
        const Payload second{golden_data[1], golden_code[2], 0x2a, false};
        b.launch(first);
        b.offer(second);
        b.complete({data, code, first.tag, true}, {.corrected = true}, 13);
        b.take(second);
        b.complete({golden_data[1], golden_code[1], second.tag, false}, {}, 13);

        b.cancel(first, false, second);
        b.transact({golden_data[2], {}, first.tag, false}, {golden_data[2], golden_code[2], first.tag, false});
        b.cancel(second, true, first);
        b.transact({junk_data, stored[2], second.tag, true}, {golden_data[2], golden_code[2], second.tag, true});
        b.check(b.accepted == b.encodes + b.decodes + b.reset_aborts && b.reset_aborts == 2
                && b.repaired == positions + 2 && b.failures == 1 && b.blocked_offers >= 13,
                "codec did not cover mixed traffic, bounded repairs, or cancellations");
        b.dut.final();
        std::cout << "PASS hbm3e_codeword_port format=" << Mode << " data_bits=" << DataBytes * 8
                  << " checks=" << b.checks << " encodes=" << b.encodes << " decodes=" << b.decodes
                  << " corrected=" << b.repaired << " failed=" << b.failures << " held_cycles=" << b.held
                  << " blocked_offers=" << b.blocked_offers << " reset_aborts=" << b.reset_aborts << " cycles=" << b.cycles << '\n';
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "FAIL hbm3e_codeword_port: " << e.what() << '\n';
        return 1;
    }
}
