// SPDX-License-Identifier: Apache-2.0
#include "dxa_le128.h"

#include <limits>

namespace vortex::dxa::le128 {
namespace {

constexpr std::uint32_t magic = 0x32415844;
constexpr std::uint8_t version = 1;
constexpr std::uint16_t dim_max = 0xff;
constexpr std::uint32_t count_max = 0x3fff;
constexpr std::int32_t origin_min = -256;
constexpr std::int32_t origin_max = 255;
constexpr std::uint64_t address_max = std::numeric_limits<std::uint32_t>::max();

struct Offset {
    static constexpr std::size_t magic = 0, version = 4, rank = 5, elem = 6, attr = 7;
    static constexpr std::size_t source = 8, shape = 16, extent = 26, origin = 36, stride = 56;
    static constexpr std::size_t out_of_bounds = 86, expected = 94, compressed = 98;
    static constexpr std::size_t batch = 102, step = 104, dilation = 108, pad = 112, reserved = 116;
};
static_assert(Offset::reserved + 12 == wire_size);

template<unsigned Width>
constexpr std::uint64_t load(const WireRecord& r, std::size_t off) noexcept {
    static_assert(Width > 0 && Width <= 8);
    std::uint64_t v = 0;
    for (unsigned i = 0; i < Width; ++i)
        v |= std::uint64_t(r[off + i]) << (8 * i);
    return v;
}

template<unsigned Width>
constexpr void store(WireRecord& r, std::size_t off, std::uint64_t v) noexcept {
    static_assert(Width > 0 && Width <= 8);
    for (unsigned i = 0; i < Width; ++i)
        r[off + i] = static_cast<std::uint8_t>(v >> (8 * i));
}

constexpr std::int32_t signed32(std::uint32_t raw) noexcept {
    const std::int64_t widened = raw;
    return static_cast<std::int32_t>(
        (raw & 0x80000000u) != 0 ? widened - (std::int64_t{1} << 32) : widened);
}

constexpr bool empty(Axis a) noexcept {
    return a.shape == 0 && a.extent == 0 && a.origin == 0 && a.stride == 0;
}

constexpr bool image_zero(const Image& image) noexcept {
    return image.batch == 0 && image.step[0] == 0 && image.step[1] == 0
        && image.dilation[0] == 0 && image.dilation[1] == 0
        && image.pad[0] == 0 && image.pad[1] == 0;
}

WireStatus check_image(const Descriptor& d) noexcept {
    if (!d.im2col)
        return image_zero(d.image) ? WireStatus::ok : WireStatus::bad_image;
    if (d.rank != 5 || d.compressed || d.image.step[0] == 0 || d.image.step[1] == 0
        || d.image.dilation[0] == 0 || d.image.dilation[1] == 0)
        return WireStatus::bad_image;
    if (d.image.batch > dim_max)
        return WireStatus::field_width;
    for (unsigned i = 0; i < 2; ++i) {
        if (d.image.step[i] > dim_max || d.image.dilation[i] > dim_max || d.image.pad[i] > dim_max)
            return WireStatus::field_width;
    }
    return WireStatus::ok;
}

} // namespace

WireStatus validate(const Descriptor& d) noexcept {
    if (d.rank == 0 || d.rank > d.axes.size() || d.element_log2 > 3)
        return WireStatus::bad_rank_or_element;
    if (d.source > address_max || d.swizzle > 3)
        return WireStatus::field_width;
    if (d.expected_bytes == 0 || d.expected_bytes > count_max)
        return WireStatus::bad_expected_bytes;
    const auto codec = static_cast<std::uint8_t>(d.codec);
    if (d.compressed ? (codec > 2 || d.input_bytes == 0) : (codec != 0 || d.input_bytes != 0))
        return WireStatus::bad_compression;
    if (const auto i = check_image(d); i != WireStatus::ok)
        return i;

    const unsigned physical_rank = d.im2col ? 4 : d.rank;
    for (unsigned i = 0; i < d.axes.size(); ++i) {
        const auto& a = d.axes[i];
        if (i >= d.rank) {
            if (!empty(a))
                return WireStatus::noncanonical_axis;
            continue;
        }
        if (a.shape > dim_max || a.extent > dim_max || a.origin < origin_min
            || a.origin > origin_max || a.stride > address_max)
            return WireStatus::field_width;
        if (a.extent == 0 || (!d.compressed && i < physical_rank && a.shape == 0))
            return WireStatus::noncanonical_axis;
    }
    return WireStatus::ok;
}

WireStatus encode(const Descriptor& d, WireRecord& out) noexcept {
    if (const auto status = validate(d); status != WireStatus::ok)
        return status;
    WireRecord r{};
    store<4>(r, Offset::magic, magic);
    r[Offset::version] = version;
    r[Offset::rank] = d.rank;
    r[Offset::elem] = d.element_log2;
    r[Offset::attr] = static_cast<std::uint8_t>(d.swizzle | (unsigned(d.im2col) << 2)
        | (unsigned(d.compressed) << 3) | (unsigned(d.codec) << 4));
    store<8>(r, Offset::source, d.source);
    for (unsigned i = 0; i < d.axes.size(); ++i) {
        const auto& a = d.axes[i];
        store<2>(r, Offset::shape + i * 2, a.shape);
        store<2>(r, Offset::extent + i * 2, a.extent);
        store<4>(r, Offset::origin + i * 4, static_cast<std::uint32_t>(a.origin));
        store<6>(r, Offset::stride + i * 6, a.stride);
    }
    store<8>(r, Offset::out_of_bounds, d.out_of_bounds_fill);
    store<4>(r, Offset::expected, d.expected_bytes);
    store<4>(r, Offset::compressed, d.input_bytes);
    store<2>(r, Offset::batch, d.image.batch);
    for (unsigned i = 0; i < 2; ++i) {
        store<2>(r, Offset::step + i * 2, d.image.step[i]);
        store<2>(r, Offset::dilation + i * 2, d.image.dilation[i]);
        store<2>(r, Offset::pad + i * 2, d.image.pad[i]);
    }
    out = r;
    return WireStatus::ok;
}

WireStatus decode(const WireRecord& r, Descriptor& out) noexcept {
    if (load<4>(r, Offset::magic) != magic)
        return WireStatus::bad_magic;
    if (r[Offset::version] != version)
        return WireStatus::bad_version;
    const unsigned attr = r[Offset::attr];
    if ((attr & 0xc0u) != 0)
        return WireStatus::reserved_bits;
    for (std::size_t i = Offset::reserved; i < r.size(); ++i) {
        if (r[i] != 0)
            return WireStatus::reserved_bits;
    }

    Descriptor d{};
    d.rank = r[Offset::rank];
    d.element_log2 = r[Offset::elem];
    d.swizzle = static_cast<std::uint8_t>(attr & 3u);
    d.im2col = (attr & 4u) != 0;
    d.compressed = (attr & 8u) != 0;
    d.codec = static_cast<Codec>((attr >> 4) & 3u);
    d.source = load<8>(r, Offset::source);
    for (unsigned i = 0; i < d.axes.size(); ++i) {
        auto& a = d.axes[i];
        a.shape = static_cast<std::uint16_t>(load<2>(r, Offset::shape + 2 * i));
        a.extent = static_cast<std::uint16_t>(load<2>(r, Offset::extent + 2 * i));
        a.origin = signed32(static_cast<std::uint32_t>(load<4>(r, Offset::origin + 4 * i)));
        a.stride = load<6>(r, Offset::stride + 6 * i);
    }
    d.out_of_bounds_fill = load<8>(r, Offset::out_of_bounds);
    d.expected_bytes = static_cast<std::uint32_t>(load<4>(r, Offset::expected));
    d.input_bytes = static_cast<std::uint32_t>(load<4>(r, Offset::compressed));
    d.image.batch = static_cast<std::uint16_t>(load<2>(r, Offset::batch));
    for (unsigned i = 0; i < 2; ++i) {
        d.image.step[i] = static_cast<std::uint16_t>(load<2>(r, Offset::step + 2 * i));
        d.image.dilation[i] = static_cast<std::uint16_t>(load<2>(r, Offset::dilation + 2 * i));
        d.image.pad[i] = static_cast<std::uint16_t>(load<2>(r, Offset::pad + 2 * i));
    }
    if (const auto status = validate(d); status != WireStatus::ok)
        return status;
    out = d;
    return WireStatus::ok;
}

const char* status_name(WireStatus s) noexcept {
    switch (s) {
    case WireStatus::ok: return "ok";
    case WireStatus::bad_magic: return "bad-magic";
    case WireStatus::bad_version: return "bad-version";
    case WireStatus::reserved_bits: return "reserved-bits";
    case WireStatus::field_width: return "field-width";
    case WireStatus::bad_rank_or_element: return "bad-rank-or-element";
    case WireStatus::noncanonical_axis: return "noncanonical-axis";
    case WireStatus::bad_compression: return "bad-compression";
    case WireStatus::bad_image: return "bad-image";
    case WireStatus::bad_expected_bytes: return "bad-expected-bytes";
    }
    return "unknown-wire-status";
}

} // namespace vortex::dxa::le128
