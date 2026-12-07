// SPDX-License-Identifier: Apache-2.0
#include "mxfp4_b_layout.hpp"

#include <algorithm>
#include <array>
#include <iostream>
#include <limits>
#include <sstream>
#include <type_traits>

// Use the exact stock host packer and its real geometry, not a second copy of
// its loops. The host main is renamed and link-time dead stripping discards
// its device/runtime call graph. The only entry point below is this CPU test.
#define main unused_stock_wgmma_mx_main
#include "../../../../../tests/regression/sgemm_tcu_wg_mx/main.cpp"
#undef main

namespace {

namespace af4s = aigpu::quant::af4s;
namespace layout = af4s::tcu_layout;

#if !defined(VX_CFG_TCU_TYPE_TFR) || !defined(VX_CFG_TCU_WGMMA_ENABLE) \
    || !defined(VX_CFG_TCU_MXFP4_ENABLE) || defined(VX_CFG_TCU_FEDP2K)
#error "This test requires the stock aigpu-b2-tile MXFP4 configuration"
#endif
static_assert(std::is_same_v<vt::ITYPE, vt::mxfp4> && std::is_same_v<vt::OTYPE, vt::fp32>);
static_assert(VX_CFG_NUM_THREADS == layout::metadata_words_per_tile);
static_assert(VX_CFG_ISSUE_WIDTH == 2 && WGMMA_NRC == 8);
static_assert(cfg::xtileM == 8 && cfg::xtileN == layout::b_tile_columns && cfg::tileK == 16);
static_assert(cfg::tileK * kElemsPerByte == layout::logical_k_per_tile);
static_assert(vt::ITYPE::ele_block == af4s::weights_per_block);

struct Counts {
    std::size_t stock_cases = 0;
    std::size_t stock_words = 0;
    std::size_t literal_bytes = 0;
    std::size_t weight_nibbles = 0;
    std::size_t rejected_inputs = 0;
};

void require(bool condition, const char* message) {
    if (!condition)
        throw std::runtime_error(message);
}

std::uint8_t weight_nibble(std::size_t n, std::size_t k) {
    return static_cast<std::uint8_t>((3 * n + 5 * k + 7 * (k / 32)) % 16);
}

af4s::Planes make_planes(layout::BShape shape) {
    const auto kb = shape.logical_k / af4s::weights_per_block;
    af4s::Planes p{af4s::Bytes(shape.n_columns * shape.logical_k / 2),
                   af4s::Bytes(shape.n_columns * kb)};
    for (std::size_t n = 0; n < shape.n_columns; ++n) {
        for (std::size_t k = 0; k < shape.logical_k; k += 2) {
            p.weights[(n * shape.logical_k + k) / 2] = static_cast<std::uint8_t>(
                weight_nibble(n, k) | (weight_nibble(n, k + 1) << 4));
        }
        for (std::size_t b = 0; b < kb; ++b) {
            p.scales[n * kb + b] = static_cast<std::uint8_t>(
                (17 * n + 29 * b + n / 3 + b / 5) % 256);
        }
    }
    return p;
}

void compare_stock(const af4s::Planes& planes, layout::BShape shape,
                   const layout::MetadataWords& actual, Counts& counts) {
    // This AF4S B input is [column][K block]; the original host packer takes
    // [K block][column]. Feed it that layout using only the logical indices.
    const auto kb = shape.logical_k / vt::ITYPE::ele_block;
    af4s::Bytes stock_input(planes.scales.size());
    for (std::size_t b = 0; b < kb; ++b)
        for (std::size_t n = 0; n < shape.n_columns; ++n)
            stock_input[b * shape.n_columns + n] = planes.scales[n * kb + b];
    layout::MetadataWords expected;
    pack_mx_b_metadata(expected, stock_input, static_cast<std::uint32_t>(shape.n_columns),
                       static_cast<std::uint32_t>(shape.logical_k));
    require(actual.size() == expected.size(), "stock metadata word count differs");
    const auto mismatch = std::mismatch(actual.begin(), actual.end(), expected.begin());
    if (mismatch.first != actual.end()) {
        std::ostringstream reason;
        reason << "stock word differs at N=" << shape.n_columns << " K=" << shape.logical_k
               << " word=" << (mismatch.first - actual.begin());
        throw std::runtime_error(reason.str());
    }
    ++counts.stock_cases;
    counts.stock_words += expected.size();
}

af4s::Planes check_literal_fixture(Counts& counts) {
    constexpr std::size_t m = 16;
    constexpr layout::BShape shape{16, 64};
    static_assert(m == VX_CFG_ISSUE_WIDTH * cfg::xtileM);
    auto source = make_planes(shape);
    source.scales = {
        0x00, 0x87, 0x11, 0x4a, 0xff, 0xb2, 0x33, 0x1d,
        0x64, 0xe5, 0x75, 0x50, 0x86, 0xc3, 0x97, 0x26,
        0x1c, 0x8f, 0x2d, 0x91, 0x3e, 0x5b, 0x4f, 0xac,
        0x51, 0x7d, 0x62, 0xd6, 0x73, 0x32, 0x84, 0x09,
    };
    const auto planes = af4s::decode(af4s::encode(source).bytes);
    require(planes.weights == source.weights && planes.scales == source.scales,
            "AF4S producer/reference did not preserve the fixture planes");

    // Independently written device bytes: (Ntile,Ktile) = (0,0),(0,1),
    // (1,0),(1,1). Unlisted tails are literal zero padding in each tile.
    constexpr std::array<std::array<std::uint8_t, 32>, 4> expected_tiles{{
        {0x00, 0x11, 0xff, 0x33, 0x64, 0x75, 0x86, 0x97},
        {0x87, 0x4a, 0xb2, 0x1d, 0xe5, 0x50, 0xc3, 0x26},
        {0x1c, 0x2d, 0x3e, 0x4f, 0x51, 0x62, 0x73, 0x84},
        {0x8f, 0x91, 0x5b, 0xac, 0x7d, 0xd6, 0x32, 0x09},
    }};
    const auto actual = layout::pack_mxfp4_b_metadata(planes, shape);
    const auto bytes = layout::metadata_to_le_bytes(actual);
    require(bytes.size() == 128 && actual.size() == 32, "literal metadata length differs");
    require(actual[0] == 0x33ff1100 && actual[8] == 0x1db24a87 &&
            actual[16] == 0x4f3e2d1c && actual[24] == 0xac5b918f,
            "literal low-to-high scale bytes differ");
    for (const auto& tile : expected_tiles) {
        for (const auto byte : tile) {
            require(bytes[counts.literal_bytes] == byte, "literal metadata bytes differ");
            ++counts.literal_bytes;
        }
    }
    compare_stock(planes, shape, actual, counts);

    // B is still the original packed-weight plane. Ask the source-defined
    // MXFP4 nibble accessor to read its first fixture through the stock indexing.
    for (std::uint32_t n = 0; n < shape.n_columns; ++n) {
        for (std::uint32_t k = 0; k < shape.logical_k; ++k) {
            const auto offset = n * static_cast<std::uint32_t>(shape.logical_k) + k;
            require(vt::detail::data_accessor_t<vt::mxfp4>::read(planes.weights.data(), offset)
                        == weight_nibble(n, k),
                    "B plane does not match the stock column-major nibble order");
            ++counts.weight_nibbles;
        }
    }
    return planes;
}

void check_invalid(const af4s::Planes& fixture, Counts& counts) {
    auto reject = [&counts](const af4s::Planes& planes, layout::BShape shape) {
        try {
            (void)layout::pack_mxfp4_b_metadata(planes, shape);
        } catch (const std::invalid_argument&) {
            ++counts.rejected_inputs;
            return;
        }
        throw std::runtime_error("invalid B shape or plane lengths were accepted");
    };
    constexpr auto top = std::numeric_limits<std::size_t>::max();
    constexpr std::array<layout::BShape, 7> invalid{{
        {0, 64}, {16, 0}, {15, 64}, {16, 63}, {8, 32}, {1024, 64},
        {top - top % layout::b_tile_columns, top - top % layout::logical_k_per_tile},
    }};
    for (const auto shape : invalid)
        reject(fixture, shape);
    constexpr layout::BShape shape{16, 64};
    auto truncated_weights = fixture;
    truncated_weights.weights.pop_back();
    reject(truncated_weights, shape);
    auto extra_weights = fixture;
    extra_weights.weights.push_back(0);
    reject(extra_weights, shape);
    auto truncated_scales = fixture;
    truncated_scales.scales.pop_back();
    reject(truncated_scales, shape);
    auto extra_scales = fixture;
    extra_scales.scales.push_back(0);
    reject(extra_scales, shape);
}

} // namespace

int main() {
    try {
        Counts counts;
        const auto fixture = check_literal_fixture(counts);
        check_invalid(fixture, counts);
        constexpr auto max_tiles = af4s::max_blocks / layout::b_tile_columns;
        for (std::size_t n_tiles = 1; n_tiles <= max_tiles; ++n_tiles) {
            for (std::size_t k_tiles = 1; k_tiles <= max_tiles / n_tiles; ++k_tiles) {
                const layout::BShape shape{n_tiles * layout::b_tile_columns,
                                           k_tiles * layout::logical_k_per_tile};
                const auto planes = make_planes(shape);
                compare_stock(planes, shape, layout::pack_mxfp4_b_metadata(planes, shape), counts);
            }
        }
        std::cout << "PASS mxfp4_b_layout stock_cases=" << counts.stock_cases
                  << " stock_words=" << counts.stock_words
                  << " literal_bytes=" << counts.literal_bytes
                  << " weight_nibbles=" << counts.weight_nibbles
                  << " rejected_inputs=" << counts.rejected_inputs << '\n';
    } catch (const std::exception& error) {
        std::cerr << "test_mxfp4_b_layout: " << error.what() << '\n';
        return 1;
    }
}
