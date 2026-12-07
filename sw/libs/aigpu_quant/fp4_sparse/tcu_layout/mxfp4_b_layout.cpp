// SPDX-License-Identifier: Apache-2.0
#include "mxfp4_b_layout.hpp"

namespace aigpu::quant::af4s::tcu_layout {
namespace {

constexpr std::size_t scales_per_word = 4;
static_assert(logical_k_per_tile == weights_per_block);
static_assert(b_tile_columns <= scales_per_word * metadata_words_per_tile);

} // namespace

MetadataWords pack_mxfp4_b_metadata(const Planes& planes, BShape shape) {
    if (shape.n_columns == 0 || shape.n_columns % b_tile_columns != 0)
        throw std::invalid_argument("B columns must be a positive multiple of 8");
    if (shape.logical_k == 0 || shape.logical_k % logical_k_per_tile != 0)
        throw std::invalid_argument("B logical K must be a positive multiple of 32");

    const auto k_blocks = shape.logical_k / logical_k_per_tile;
    if (shape.n_columns > max_blocks / k_blocks)
        throw std::invalid_argument("B shape exceeds one AF4S frame");
    const auto blocks = shape.n_columns * k_blocks;
    if (planes.scales.size() != blocks || planes.weights.size() != blocks * weight_bytes_per_block)
        throw std::invalid_argument("B shape does not match AF4S plane sizes");

    const auto column_tiles = shape.n_columns / b_tile_columns;
    MetadataWords words(column_tiles * k_blocks * metadata_words_per_tile, 0);
    for (std::size_t tile_n = 0; tile_n < column_tiles; ++tile_n) {
        for (std::size_t tile_k = 0; tile_k < k_blocks; ++tile_k) {
            const auto base = (tile_n * k_blocks + tile_k) * metadata_words_per_tile;
            for (std::size_t local_n = 0; local_n < b_tile_columns; ++local_n) {
                const auto n = tile_n * b_tile_columns + local_n;
                const auto scale = planes.scales[n * k_blocks + tile_k];
                words[base + local_n / scales_per_word] |=
                    std::uint32_t{scale} << (8 * (local_n % scales_per_word));
            }
        }
    }
    return words;
}

Bytes metadata_to_le_bytes(const MetadataWords& words) {
    constexpr std::size_t bytes_per_word = 4;
    Bytes bytes;
    if (words.size() > bytes.max_size() / bytes_per_word)
        throw std::length_error("B metadata byte count exceeds host limit");
    bytes.resize(words.size() * bytes_per_word);
    for (std::size_t w = 0; w < words.size(); ++w) {
        for (std::size_t b = 0; b < bytes_per_word; ++b)
            bytes[w * bytes_per_word + b] = static_cast<std::uint8_t>(words[w] >> (8 * b));
    }
    return bytes;
}

} // namespace aigpu::quant::af4s::tcu_layout
