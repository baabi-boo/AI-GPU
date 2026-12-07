// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <cstddef>
#include <cstdint>
#include <stdexcept>
#include <vector>

namespace aigpu::quant::af4s {

inline constexpr std::size_t weights_per_block = 32;
inline constexpr std::size_t weight_bytes_per_block = 16;
inline constexpr std::size_t bytes_per_plain_block = weight_bytes_per_block + 1;
inline constexpr std::size_t max_blocks = 1024;
inline constexpr std::size_t max_frame_bytes = 8 + 18 * max_blocks;

using Bytes = std::vector<std::uint8_t>;

// Already-quantized logical MXFP4 planes, not floating-point inputs.
// Within each weight byte the low nibble is the earlier weight.
struct Planes {
    Bytes weights;
    Bytes scales;

    std::size_t block_count() const noexcept { return scales.size(); }
};

struct EncodedFrame {
    Bytes bytes;
    std::size_t plain_byte_count;

    // A caller can keep the existing uncompressed route otherwise.
    bool smaller_than_plain() const noexcept { return bytes.size() < plain_byte_count; }
};

class FormatError final : public std::runtime_error {
public:
    using std::runtime_error::runtime_error;
};

// Encode one AF4S v1 frame. Throws std::invalid_argument for invalid planes.
EncodedFrame encode(const Planes& planes);

// Parse one exact AF4S v1 frame. Throws FormatError on malformed input.
// The destination planes are returned only after the whole frame is valid.
Planes decode(const Bytes& frame);

} // namespace aigpu::quant::af4s
