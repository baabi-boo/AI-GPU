// SPDX-License-Identifier: Apache-2.0
#include "af4s.hpp"

#include <algorithm>
#include <array>

namespace aigpu::quant::af4s {
namespace {

constexpr std::array<std::uint8_t, 6> prefix{{0x41, 0x46, 0x34, 0x53, 0x01, 0x00}};
constexpr std::size_t header_size = 8;
constexpr unsigned sparse_limit = 22;
enum Mode : std::uint8_t { raw = 0, sparse = 1, zero = 2 };

std::size_t nibble_bytes(unsigned count) {
    return (count + 1u) / 2u;
}

std::uint8_t nibble(const std::uint8_t* bytes, unsigned index) {
    return static_cast<std::uint8_t>((bytes[index / 2] >> (4 * (index % 2))) & 0x0f);
}

void pack_nibble(std::uint8_t* bytes, unsigned index, std::uint8_t value) {
    bytes[index / 2] |= static_cast<std::uint8_t>(value << (4 * (index % 2)));
}

unsigned bit_count(std::uint32_t bitmap) {
    unsigned count = 0;
    for (; bitmap != 0; bitmap &= bitmap - 1)
        ++count;
    return count;
}

void append_bitmap(Bytes& bytes, std::uint32_t bitmap) {
    for (unsigned i = 0; i < 4; ++i)
        bytes.push_back(static_cast<std::uint8_t>(bitmap >> (8 * i)));
}

class Cursor {
public:
    explicit Cursor(const Bytes& bytes) : bytes_(bytes) {}

    const std::uint8_t* take(std::size_t count) {
        if (count > bytes_.size() - position_)
            throw FormatError("truncated AF4S record");
        const auto* start = bytes_.data() + position_;
        position_ += count;
        return start;
    }

    bool at_end() const { return position_ == bytes_.size(); }

private:
    const Bytes& bytes_;
    std::size_t position_ = 0;
};

std::uint32_t read_bitmap(const std::uint8_t* bytes) {
    return std::uint32_t{bytes[0]} | (std::uint32_t{bytes[1]} << 8)
        | (std::uint32_t{bytes[2]} << 16) | (std::uint32_t{bytes[3]} << 24);
}

void decode_sparse(Cursor& cursor, std::uint8_t* block) {
    const std::uint32_t bitmap = read_bitmap(cursor.take(4));
    const unsigned active = bit_count(bitmap);
    if (active == 0 || active > sparse_limit)
        throw FormatError("AF4S sparse bitmap must contain 1 through 22 set bits");

    const auto* literals = cursor.take(nibble_bytes(active));
    if ((active & 1u) != 0 && (literals[active / 2] & 0xf0u) != 0)
        throw FormatError("AF4S odd sparse payload has nonzero padding");

    unsigned j = 0;
    for (unsigned i = 0; i < weights_per_block; ++i) {
        if ((bitmap & (std::uint32_t{1} << i)) == 0)
            continue;
        const auto value = nibble(literals, j++);
        if (value == 0)
            throw FormatError("AF4S sparse record explicitly stores a positive zero");
        pack_nibble(block, i, value);
    }
}

} // namespace

EncodedFrame encode(const Planes& planes) {
    const std::size_t count = planes.block_count();
    if (count == 0 || count > max_blocks)
        throw std::invalid_argument("AF4S requires 1 to 1024 blocks per frame");
    if (planes.weights.size() != count * weight_bytes_per_block)
        throw std::invalid_argument("AF4S requires 16 packed weight bytes per scale byte");

    EncodedFrame frame{{}, count * bytes_per_plain_block};
    auto& bytes = frame.bytes;
    bytes.reserve(header_size + 18 * count);
    bytes.insert(bytes.end(), prefix.begin(), prefix.end());
    bytes.push_back(static_cast<std::uint8_t>(count));
    bytes.push_back(static_cast<std::uint8_t>(count >> 8));

    for (std::size_t i = 0; i < count; ++i) {
        const auto* block = planes.weights.data() + i * weight_bytes_per_block;
        std::uint32_t bitmap = 0;
        for (unsigned index = 0; index < weights_per_block; ++index) {
            if (nibble(block, index) != 0)
                bitmap |= std::uint32_t{1} << index;
        }
        const unsigned active = bit_count(bitmap);
        const Mode mode = active == 0 ? zero : active <= sparse_limit ? sparse : raw;
        bytes.push_back(mode);
        bytes.push_back(planes.scales[i]);
        if (mode == raw) {
            bytes.insert(bytes.end(), block, block + weight_bytes_per_block);
        } else if (mode == sparse) {
            append_bitmap(bytes, bitmap);
            const std::size_t values_start = bytes.size();
            bytes.resize(values_start + nibble_bytes(active), 0);
            unsigned packed_index = 0;
            for (unsigned index = 0; index < weights_per_block; ++index) {
                if ((bitmap & (std::uint32_t{1} << index)) != 0)
                    pack_nibble(bytes.data() + values_start, packed_index++, nibble(block, index));
            }
        }
    }
    return frame;
}

Planes decode(const Bytes& bytes) {
    if (bytes.size() < header_size || bytes.size() > max_frame_bytes)
        throw FormatError("AF4S frame length outside the supported bounds");
    Cursor cursor(bytes);
    const auto* header = cursor.take(header_size);
    if (!std::equal(prefix.begin(), prefix.end(), header))
        throw FormatError("invalid AF4S magic, version or flags");
    const std::size_t count = header[6] | (std::size_t{header[7]} << 8);
    if (count == 0 || count > max_blocks)
        throw FormatError("AF4S header declares an unsupported block count");
    if (bytes.size() < header_size + 2 * count || bytes.size() > header_size + 18 * count)
        throw FormatError("AF4S frame length disagrees with the block count");

    Planes planes;
    planes.weights.resize(count * weight_bytes_per_block, 0);
    planes.scales.reserve(count);
    for (std::size_t i = 0; i < count; ++i) {
        const auto* record = cursor.take(2);
        auto* block = planes.weights.data() + i * weight_bytes_per_block;
        planes.scales.push_back(record[1]);
        switch (record[0]) {
        case raw: {
            const auto* values = cursor.take(weight_bytes_per_block);
            std::copy_n(values, weight_bytes_per_block, block);
            break;
        }
        case sparse:
            decode_sparse(cursor, block);
            break;
        case zero:
            break;
        default:
            throw FormatError("unsupported AF4S record mode");
        }
    }

    if (!cursor.at_end())
        throw FormatError("unexpected trailing bytes after AF4S frame");
    return planes;
}

} // namespace aigpu::quant::af4s
