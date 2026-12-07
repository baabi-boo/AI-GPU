// SPDX-License-Identifier: Apache-2.0

#include "Vtb_dxa_v2_hbm_top.h"
#include "verilated.h"

#include <array>
#include <cstddef>
#include <cstdint>
#include <cinttypes>
#include <cstdio>
#include <iostream>
#include <limits>
#include <optional>
#include <random>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
constexpr unsigned kRowBytes = 32;
constexpr unsigned kBeatBytes = 64;
constexpr unsigned kNcta = 5;
constexpr unsigned kLocalBytes = 4096;
constexpr unsigned kCountBits = 13;
constexpr uint32_t kDefaultDest = 0x118;
constexpr uint32_t kSourceLimit = 1u << 31;
constexpr int kOk = 0, kReadError = 3, kWriteError = 4;
using HbmCode = std::array<uint32_t, 18>;

struct Copy {
    uint32_t address = 61;
    uint32_t stride = 65;
    unsigned elements = 3;
    unsigned elem_log2 = 3;
    unsigned cta_mask = 0b10001;
    unsigned destination = kDefaultDest;
    std::vector<uint8_t> compressed;
    unsigned codec = 0;
};

struct Options {
    std::optional<unsigned> corrected_read;
    std::optional<unsigned> bad_read;
    std::optional<unsigned> bad_commit;
    std::optional<unsigned> wrong_commit;
};

struct Result {
    unsigned status = 0;
    unsigned codec_status = 0;
    unsigned corrected = 0;
    unsigned expects = 0;
    unsigned writes = 0;
    unsigned commits = 0;
    std::vector<uint32_t> beats;
    std::array<unsigned, kNcta> counts{};
    std::array<std::array<int, kLocalBytes>, kNcta> lmem{};
};

template<class Wide>
unsigned bits(const Wide& a, unsigned offset, unsigned width) {
    unsigned result = 0;
    for (unsigned i = 0; i < width; ++i) {
        result |= (((a[(offset + i) / 32] >> ((offset + i) % 32)) & 1u) << i);
    }
    return result;
}

uint8_t hbm_byte(const Copy& copy, uint32_t byte) {
    if (byte >= copy.address && byte - copy.address < copy.compressed.size()) {
        return copy.compressed[byte - copy.address];
    }
    return ((byte * 113u) ^ (byte >> 4) ^ 0x47u) & 255u;
}

void toggle(HbmCode& code, unsigned where) {
    code[where / 32] ^= 1u << (where % 32);
}

HbmCode encode_hbm(const Copy& copy, uint32_t base) {
    HbmCode encoded{};
    for (unsigned lane = 0; lane < 8; ++lane) {
        unsigned data_index = 0;
        unsigned row_syndrome = 0;
        unsigned total_parity = 0;
        const unsigned lane_start = lane * 72;
        for (unsigned index = 1; index <= 71; ++index) {
            if ((index & (index - 1)) != 0) {
                if ((hbm_byte(copy, base + lane * 8 + data_index / 8) >> (data_index % 8)) & 1) {
                    toggle(encoded, lane_start + index - 1);
                    row_syndrome ^= index;
                    total_parity ^= 1;
                }
                ++data_index;
            }
        }
        for (unsigned parity = 1; parity < 72; parity *= 2) {
            if ((row_syndrome & parity) != 0) {
                toggle(encoded, lane_start + parity - 1);
                total_parity ^= 1;
            }
        }
        if (total_parity != 0) {
            toggle(encoded, lane_start + 71);
        }
    }
    return encoded;
}

class Bench {
public:
    Bench() {
        dut_.reset = 1;
        dut_.cmd_valid = 0;
        dut_.expect_ready = 0;
        dut_.done_ready = 0;
        dut_.phy_cmd_ready = 0;
        dut_.phy_cpl_valid = 0;
        dut_.phy_cpl_error = 0;
        dut_.cta_req_ready = 0;
        dut_.cta_commit_valid = 0;
        for (unsigned i = 0; i < 4; ++i) {
            dut_.clk = 0;
            dut_.eval();
            dut_.clk = 1;
            dut_.eval();
        }
        dut_.reset = 0;
    }

    void check(bool ok, const std::string& description) {
        if (!ok) {
            throw std::runtime_error(label_ + ": " + description);
        }
        ++checks_;
    }

    Result execute(const std::string& label, const Copy& copy, const Options& options = {}) {
        label_ = label;
        ++cases_;
        const unsigned tag = next_tag_++;
        const unsigned elem_bytes = 1u << copy.elem_log2;
        const unsigned expected = elem_bytes * copy.elements;
        dut_.cmd_valid = 1;
        dut_.cmd_tag = tag;
        dut_.cmd_rank = 1;
        dut_.cmd_elem_log2 = copy.elem_log2;
        dut_.cmd_source_base = copy.address;
        dut_.cmd_lmem_base = copy.destination;
        dut_.cmd_cta_mask = copy.cta_mask;
        dut_.cmd_expected_bytes = expected;
        dut_.cmd_oob_fill = 0;
        dut_.cmd_swizzle = 0;
        dut_.cmd_im2col = 0;
        dut_.cmd_batch = 0;
        dut_.cmd_step = 0;
        dut_.cmd_dilation = 0;
        dut_.cmd_pad = 0;
        dut_.cmd_decompress = !copy.compressed.empty();
        dut_.cmd_codec = copy.codec;
        dut_.cmd_input_bytes = copy.compressed.size();
        dut_.cmd_shape = {};
        dut_.cmd_extent = {};
        dut_.cmd_origin = {};
        dut_.cmd_strides = {};
        dut_.cmd_shape[0] = copy.elements;
        dut_.cmd_extent[0] = copy.elements;
        dut_.cmd_strides[0] = copy.stride;

        struct Phys {
            unsigned tag, when;
            HbmCode encoded;
        };
        struct Local {
            unsigned cta, row, strobe, when;
            bool error, wrong_id;
            std::array<int, kRowBytes> data{};
        };

        std::array<std::optional<Phys>, 2> phy{};
        std::optional<Local> local;
        unsigned done_hold = 0;
        Result result;
        for (auto& tile : result.lmem) {
            tile.fill(-1);
        }
        std::array<unsigned, kNcta> counted{};

        for (unsigned cycle = 0; cycle < 30000; ++cycle) {
            dut_.clk = 0;
            dut_.expect_ready = cycle > 20 && (rng_() % 4 != 0);
            dut_.done_ready = (done_hold >= 3);
            dut_.phy_cmd_ready = rng_() % 4;
            dut_.phy_cpl_valid = 0;
            for (unsigned channel = 0; channel < 2; ++channel) {
                if (phy[channel] && phy[channel]->when <= cycle) {
                    dut_.phy_cpl_valid |= 1u << channel;
                    dut_.phy_cpl_token[channel] = phy[channel]->tag;
                    for (unsigned word = 0; word < phy[channel]->encoded.size(); ++word) {
                        dut_.phy_cpl_rcode[channel][word] = phy[channel]->encoded[word];
                    }
                }
            }
            dut_.cta_req_ready = rng_() % 3 != 0;
            dut_.cta_commit_valid = local && local->when <= cycle;
            dut_.cta_commit_id = local ? ((local->cta + unsigned(local->wrong_id)) % kNcta) : 0;
            dut_.cta_commit_error = local && local->error;
            dut_.eval();

            const bool cmd_transfer = dut_.cmd_valid && dut_.cmd_ready;
            check(dut_.phy_protocol_fault == 0 && dut_.refresh_overdue == 0, "native HBM protocol fault");
            if (dut_.expect_valid && dut_.expect_ready) {
                check(result.expects++ == 0 && dut_.expect_tag == tag && dut_.expect_cta_mask == copy.cta_mask
                      && dut_.expect_bytes == expected, "incorrect or duplicate barrier arm");
            }
            if (dut_.hbm_corrected_pulse) {
                ++result.corrected;
            }
            for (unsigned channel = 0; channel < 2; ++channel) {
                const unsigned bit = 1u << channel;
                if (dut_.phy_cpl_valid & dut_.phy_cpl_ready & bit) {
                    phy[channel].reset();
                }
                if (dut_.phy_cmd_valid & dut_.phy_cmd_ready & bit) {
                    check(dut_.phy_cmd_op[channel] != 3, "DXA read bridge issued an HBM write");
                    if (dut_.phy_cmd_op[channel] == 2) {
                        check(result.expects == 1 && !phy[channel], "read was unarmed or overlapped");
                        const auto beat = (((dut_.phy_cmd_row[channel] * 8u + dut_.phy_cmd_bank[channel])
                                           * 64u + dut_.phy_cmd_col[channel]) * 2u) + channel;
                        HbmCode code = encode_hbm(copy, beat * kBeatBytes);
                        if (options.corrected_read && *options.corrected_read == result.beats.size()) {
                            toggle(code, 5);
                        }
                        if (options.bad_read && *options.bad_read == result.beats.size()) {
                            toggle(code, 5);
                            toggle(code, 8);
                        }
                        result.beats.push_back(beat);
                        phy[channel] = Phys{dut_.phy_cmd_token[channel], cycle + 2 + unsigned(rng_() % 10), code};
                    }
                }
            }
            if (dut_.cta_commit_valid && dut_.cta_commit_ready) {
                if (!local->error && !local->wrong_id) {
                    const unsigned row_base = local->row * kRowBytes;
                    for (unsigned byte = 0; byte < kRowBytes; ++byte) {
                        if ((local->strobe >> byte) & 1u) {
                            int& mem = result.lmem[local->cta][row_base + byte];
                            check(mem < 0, "duplicate endpoint commit to the same byte");
                            mem = local->data[byte];
                            ++counted[local->cta];
                        }
                    }
                    ++result.commits;
                }
                local.reset();
            }
            if (dut_.cta_req_valid && dut_.cta_req_ready) {
                check(result.expects == 1 && !local, "write before barrier arm or overlapping committed row");
                const bool error = options.bad_commit && *options.bad_commit == result.writes;
                const bool wrong = options.wrong_commit && *options.wrong_commit == result.writes;
                local = Local{dut_.cta_req_id, dut_.cta_req_row, dut_.cta_req_strb,
                              cycle + 10 + unsigned(rng_() % 20), error, wrong, {}};
                check(local->cta < kNcta && ((copy.cta_mask >> local->cta) & 1),
                      "write targeted an unselected CTA");
                check(local->row < (kLocalBytes / kRowBytes), "LMEM row outside allocation");
                for (unsigned byte = 0; byte < kRowBytes; ++byte) {
                    local->data[byte] = bits(dut_.cta_req_data, 8 * byte, 8);
                    if (!((local->strobe >> byte) & 1)) {
                        check(local->data[byte] == 0, "masked-off store byte was not zero");
                    }
                }
                ++result.writes;
            }
            if (dut_.done_valid) {
                ++done_hold;
                check(!phy[0] && !phy[1] && !local && dut_.done_tag == tag
                      && dut_.done_cta_mask == copy.cta_mask, "completion preceded commit or lost identity");
                if (dut_.done_ready) {
                    result.status = dut_.done_status;
                    result.codec_status = dut_.done_codec_status;
                    for (unsigned i = 0; i < kNcta; ++i) {
                        result.counts[i] = bits(dut_.done_bytes, i * kCountBits, kCountBits);
                    }
                    check(result.counts == counted, "engine counted admitted rather than committed bytes");
                    dut_.clk = 1;
                    dut_.eval();
                    return result;
                }
            }
            dut_.clk = 1;
            dut_.eval();
            if (cmd_transfer) {
                dut_.cmd_valid = 0;
            }
        }
        throw std::runtime_error(label_ + ": timed out");
    }

    unsigned cases() const {
        return cases_;
    }

    unsigned checks() const {
        return checks_;
    }

private:
    Vtb_dxa_v2_hbm_top dut_;
    std::mt19937 rng_{0x1600b1};
    std::string label_;
    unsigned checks_ = 0;
    unsigned cases_ = 0;
    unsigned next_tag_ = 1;
};

void verify_success(Bench& bench, const Result& result, const Copy& copy, const std::vector<uint8_t>& payload) {
    bench.check(result.status == kOk && result.codec_status == 0 && result.expects == 1,
                "transfer did not succeed");
    for (unsigned cta = 0; cta < kNcta; ++cta) {
        for (unsigned byte = 0; byte < kLocalBytes; ++byte) {
            const bool in_range = byte >= copy.destination && byte - copy.destination < payload.size();
            const int expected = ((copy.cta_mask >> cta) & 1) && in_range
                ? payload[byte - copy.destination] : -1;
            bench.check(result.lmem[cta][byte] == expected, "CTA row/strb lanes or bytes differ from the oracle");
        }
    }
}

void tests(Bench& bench) {
    Copy crossing;
    std::vector<uint8_t> plain;
    for (unsigned element = 0; element < crossing.elements; ++element) {
        for (unsigned byte = 0; byte < (1u << crossing.elem_log2); ++byte) {
            plain.push_back(hbm_byte(crossing, crossing.address + crossing.stride * element + byte));
        }
    }
    Options ecc;
    ecc.corrected_read = 1;
    const auto good = bench.execute("unaligned full-beat split across HBM channels with corrected second half",
                                    crossing, ecc);
    verify_success(bench, good, crossing, plain);
    bench.check(good.beats == std::vector<uint32_t>{0, 1, 1, 2, 2, 3} && good.corrected == 1,
                "wrong stitched-beat request sequence or missing corrected telemetry");

    for (unsigned fail_index : {0, 1}) {
        Options error;
        error.bad_read = fail_index;
        const auto bad = bench.execute("uncorrectable ECC on constituent beat " + std::to_string(fail_index),
                                       crossing, error);
        bench.check(bad.beats.size() == fail_index + 1 && bad.status == kReadError && bad.writes == 0
                    && bad.corrected == 0, "faulted partial element escaped as good data");
    }

    Copy end;
    end.address = kSourceLimit - 1;
    end.elements = 1;
    end.elem_log2 = 0;
    const auto last = bench.execute("exact last byte in native address space", end);
    verify_success(bench, last, end, {hbm_byte(end, end.address)});
    bench.check(last.beats == std::vector<uint32_t>{(kSourceLimit / kBeatBytes) - 1}, "last byte addressed incorrectly");
    end.elem_log2 = 1;
    const auto above = bench.execute("element crosses top of native address window", end);
    bench.check(above.status == kReadError && above.beats.empty() && above.writes == 0,
                "out-of-range split wrapped into native address");
    end.address = kSourceLimit;
    end.elem_log2 = 0;
    const auto alias = bench.execute("first byte above native address window", end);
    bench.check(alias.status == kReadError && alias.beats.empty() && alias.writes == 0,
                "upper address bits were silently dropped");

    for (bool wrong_id : {false, true}) {
        Options error;
        if (wrong_id) {
            error.wrong_commit = 1;
        } else {
            error.bad_commit = 1;
        }
        const auto bad = bench.execute(wrong_id ? "wrong target commit" : "destination commit error", crossing, error);
        bench.check(bad.status == kWriteError && bad.writes == 2 && bad.commits == 1
                    && bad.counts == std::array<unsigned, kNcta>{8, 0, 0, 0, 0},
                    "destination failure leaked an uncommitted byte or subsequent write");
    }

    Copy lz;
    lz.elements = 4;
    lz.elem_log2 = 2;
    lz.cta_mask = 0b10110;
    lz.compressed = {0x43, 'A', 'B', 'C', 'D', 4, 0, 0x50, 'V', 'W', 'X', 'Y', 'Z'};
    const auto decoded = bench.execute("native HBM controller to LZ4 to three delayed CTA commits", lz);
    verify_success(bench, decoded, lz, {'A','B','C','D','A','B','C','D','A','B','C','V','W','X','Y','Z'});
    bench.check(decoded.beats.front() == 0 && decoded.beats.back() == 1 && decoded.commits == 12,
                "decompression did not traverse both physical channels or reach every CTA");

    Copy deflate;
    deflate.address = 0x17e;
    deflate.elem_log2 = 1;
    deflate.elements = 4;
    deflate.cta_mask = 1;
    deflate.codec = 2;
    deflate.compressed = {0x01, 0x08, 0x00, 0xf7, 0xff, 10, 20, 30, 40, 50, 60, 70, 80};
    const auto zipped = bench.execute("native HBM controller to stored Deflate to delayed CTA commits", deflate);
    verify_success(bench, zipped, deflate, {10, 20, 30, 40, 50, 60, 70, 80});

    Copy snappy;
    snappy.address = 0x23e;  // source frame crosses HBM channels at 0x240
    snappy.destination = 0x11c;  // output crosses CTA bank rows at 0x120
    snappy.elem_log2 = 1;
    snappy.elements = 4;
    snappy.cta_mask = 0b10101;
    snappy.codec = 1;
    // Raw Snappy: uncompressed length 8, literal "SnA", then COPY_1
    // length 5/distance 1. Each copied 'A' becomes data for the next.
    snappy.compressed = {8, 0x08, 'S', 'n', 'A', 0x05, 1};
    const auto snappy_tile = bench.execute("native HBM controller to overlapping Snappy to sparse CTA rows", snappy);
    verify_success(bench, snappy_tile, snappy, {'S', 'n', 'A', 'A', 'A', 'A', 'A', 'A'});
    bench.check(snappy_tile.beats == std::vector<uint32_t>{8, 9, 9}
                && snappy_tile.commits == 12 && snappy_tile.counts == std::array<unsigned, kNcta>{8, 0, 8, 0, 8},
                "Snappy frame or committed bytes did not cross the intended endpoints");
}
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        Bench bench;
        tests(bench);
        std::cout << "CHECKS_PASSED=" << bench.checks() << " CHECKS_FAILED=0 SVA_FAILURES=0 CASES=" << bench.cases() << '\n';
        return 0;
    } catch (const std::runtime_error& error) {
        std::cerr << "DXA + HBM: " << error.what() << '\n';
        return 1;
    }
}
