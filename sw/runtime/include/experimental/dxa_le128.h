// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <array>
#include <cstddef>
#include <cstdint>

namespace vortex::dxa::le128 {

// Exact fixed-width optional descriptor-queue profile: address32, dimension8,
// LMEM13 and signed nine-bit origins. This is not legacy DCR programming or
// a command-ring opcode. No function grants or maps an address.
inline constexpr std::size_t wire_size = 128;
using WireRecord = std::array<std::uint8_t, wire_size>;

enum class WireStatus : std::uint8_t {
    ok, bad_magic, bad_version, reserved_bits,
    field_width, bad_rank_or_element, noncanonical_axis,
    bad_compression, bad_image, bad_expected_bytes
};
enum class Codec : std::uint8_t { lz4_block = 0, snappy_block = 1, deflate_raw = 2 };

// Public fields intentionally wider than the hardware slices so an encoder
// can reject overflow instead of quietly discarding caller-supplied bits.
struct Axis {
    std::uint16_t shape = 0;
    std::uint16_t extent = 0;
    std::int32_t origin = 0;
    std::uint64_t stride = 0;
};
struct Image {
    std::uint16_t batch = 0;
    std::array<std::uint16_t, 2> step{};
    std::array<std::uint16_t, 2> dilation{};
    std::array<std::uint16_t, 2> pad{};
};
struct Descriptor {
    std::uint64_t source = 0;
    std::array<Axis, 5> axes{};
    std::uint64_t out_of_bounds_fill = 0;
    std::uint32_t expected_bytes = 0;
    std::uint32_t input_bytes = 0;
    Image image{};
    std::uint8_t rank = 0;
    std::uint8_t element_log2 = 0;
    std::uint8_t swizzle = 0;
    bool im2col = false;
    bool compressed = false;
    Codec codec = Codec::lz4_block;
};
// Out parameters change only for a valid canonical record.
[[nodiscard]] WireStatus validate(const Descriptor& d) noexcept;
[[nodiscard]] WireStatus encode(const Descriptor& d, WireRecord& out) noexcept;
[[nodiscard]] WireStatus decode(const WireRecord& bytes, Descriptor& out) noexcept;

const char* status_name(WireStatus status) noexcept;

} // namespace vortex::dxa::le128
