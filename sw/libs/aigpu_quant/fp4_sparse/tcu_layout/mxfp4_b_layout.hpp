// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "../af4s.hpp"

namespace aigpu::quant::af4s::tcu_layout {

// Stock sgemm_tcu_wg_mx MXFP4 -> FP32, aigpu-b2-tile (NT=8, NRC=8).
inline constexpr std::size_t b_tile_columns = 8;
inline constexpr std::size_t logical_k_per_tile = 32;
inline constexpr std::size_t metadata_words_per_tile = 8;

struct BShape {
    std::size_t n_columns;
    std::size_t logical_k;
};

using MetadataWords = std::vector<std::uint32_t>;

// AF4S block i = n * (logical_k / 32) + kb. The weight plane remains
// the stock column-major B buffer; only the opaque scale bytes are repacked.
// Throws std::invalid_argument for an unsupported shape or plane size.
[[nodiscard]] MetadataWords pack_mxfp4_b_metadata(const Planes& planes, BShape shape);

// Serialize the numeric words for the little-endian stock loader, regardless
// of the host byte order. This does not transfer data or publish a B buffer.
[[nodiscard]] Bytes metadata_to_le_bytes(const MetadataWords& words);

} // namespace aigpu::quant::af4s::tcu_layout
