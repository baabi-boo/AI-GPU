// SPDX-License-Identifier: Apache-2.0
#include "dxa_le128_tool.h"

#include "dxa_le128.h"

#include <algorithm>
#include <array>
#include <charconv>
#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <ios>
#include <limits>
#include <locale>
#include <sstream>
#include <string_view>
#include <system_error>

namespace vortex::dxa::le128::tool {
namespace {

constexpr int invalid = 2;
constexpr int io_failure = 3;
constexpr std::string_view usage =
    "Usage:\n"
    "  dxa-le128 pack --source N --shape N --extent N --element-bits 8|16|32\n"
    "      [--origin N] [--stride N] [--fill N]\n"
    "  dxa-le128 pack-affine2 --source N --element-bits 8|16|32\n"
    "      --shape0 N --shape1 N --extent0 N --extent1 N --stride0 N --stride1 N\n"
    "      [--origin0 N] [--origin1 N] [--fill N]\n"
    "  dxa-le128 pack-affine --source N --element-bits 8|16|32\n"
    "      --axis SHAPE:EXTENT:STRIDE[:ORIGIN] [--axis ...] [--fill N]\n"
    "  dxa-le128 pack-im2col --source N --element-bits 8|16|32\n"
    "      --axis SHAPE:EXTENT:STRIDE[:ORIGIN] (five axes)\n"
    "      --batch N --step X:Y --dilation X:Y [--pad X:Y] [--fill N]\n"
    "  dxa-le128 pack-snappy --source N --extent N --element-bits 8|16|32 --input-bytes N\n"
    "  dxa-le128 pack-lz4 --source N --extent N --element-bits 8|16|32 --input-bytes N\n"
    "  dxa-le128 pack-deflate --source N --extent N --element-bits 8|16|32 --input-bytes N\n"
    "  dxa-le128 inspect [--] FILE\n"
    "\n"
    "pack writes one binary 128-byte plain rank-one record to standard output.\n"
    "The result must be 1 to 36 bytes. Source and stride are byte quantities;\n"
    "stride defaults to the element byte width and can be zero. Origin and\n"
    "fill default to zero. Use decimal or 0x hexadecimal; only origin can have\n"
    "a leading minus sign. The device separately checks the source span.\n"
    "pack-affine2 writes one binary plain rank-two record; axis 0 varies fastest.\n"
    "Both byte strides are required (zero broadcasts); origins and fill default to zero.\n"
    "Its result also must be 1 to 36 bytes.\n"
    "pack-affine accepts one to five axes in order; axis 0 varies fastest.\n"
    "Specify each byte stride; omit :ORIGIN to use zero. Its result also must\n"
    "be 1 to 36 bytes, and fill defaults to zero.\n"
    "pack-im2col expects output axes C, OX, OY, KX, KY in that order. The first\n"
    "four shape/stride pairs describe physical C, W, H, N; the fifth pair\n"
    "must be zero. Step, dilation and pad are X:Y. Pad and fill default to zero;\n"
    "the result is limited to 1 to 36 bytes.\n"
    "pack-snappy writes one binary rank-one descriptor for a raw Snappy block;\n"
    "pack-lz4 does the same for a raw LZ4 block (not an LZ4 frame), and\n"
    "pack-deflate for a raw DEFLATE stream (not zlib or gzip). Each result is\n"
    "limited to 1 to 36 decoded bytes. --input-bytes is the exact raw stream\n"
    "or block length, not the image size. No payload is read or validated.\n"
    "For the opt-in wide simulator only, any pack verb accepts --result-limit 96.\n"
    "Without that option (or with --result-limit 36), the limit stays 36 bytes.\n"
    "inspect describes one canonical record, not its device eligibility.\n";

enum Option : std::size_t {
    source, shape, extent, element_bits, origin, stride, fill, input_bytes,
    shape0, shape1, extent0, extent1, stride0, stride1, origin0, origin1, axis_option,
    image_batch, image_step, image_dilation, image_pad, result_limit, option_count
};
constexpr std::array<std::string_view, option_count> names{
    "--source", "--shape", "--extent", "--element-bits", "--origin", "--stride", "--fill", "--input-bytes",
    "--shape0", "--shape1", "--extent0", "--extent1", "--stride0", "--stride1", "--origin0", "--origin1",
    "--axis", "--batch", "--step", "--dilation", "--pad", "--result-limit"
};

using OptionMask = std::uint32_t;
static_assert(option_count <= std::numeric_limits<OptionMask>::digits);

constexpr OptionMask option_bit(std::size_t slot) noexcept {
    return OptionMask{1} << slot;
}

template<typename... Slots>
constexpr OptionMask option_bits(Slots... slots) noexcept {
    return (OptionMask{0} | ... | option_bit(slots));
}

constexpr auto common_required = option_bits(source, element_bits);
constexpr auto plain_required = common_required | option_bits(shape, extent);
constexpr auto plain_optional = option_bits(origin, stride, fill);
constexpr auto compressed_required = common_required | option_bits(extent, input_bytes);
constexpr auto affine2_required = common_required | option_bits(shape0, shape1, extent0, extent1, stride0, stride1);
constexpr auto affine2_optional = option_bits(origin0, origin1, fill);
constexpr auto affine_required = common_required | option_bits(axis_option);
constexpr auto im2col_required = affine_required | option_bits(image_batch, image_step, image_dilation);
constexpr auto image_pair_options = option_bits(image_step, image_dilation, image_pad);
constexpr auto origin_options = option_bits(origin, origin0, origin1);
constexpr std::uint64_t default_result_bytes = 36;
constexpr std::uint64_t wide_result_bytes = 96;

enum class AxisLayout { single, named_pair, repeated };
enum class RecordKind { plain, compressed, im2col };
struct PackMode {
    std::string_view verb;
    std::string_view unknown_option;
    OptionMask required, optional;
    AxisLayout axes;
    RecordKind kind;
    Codec codec;
};

constexpr std::array<PackMode, 7> pack_modes{{
    {"pack", "unknown pack option (see --help)",
        plain_required, plain_optional, AxisLayout::single, RecordKind::plain, Codec::lz4_block},
    {"pack-affine2", "unknown pack-affine2 option (see --help)",
        affine2_required, affine2_optional, AxisLayout::named_pair, RecordKind::plain, Codec::lz4_block},
    {"pack-affine", "unknown pack-affine option (see --help)",
        affine_required, option_bit(fill), AxisLayout::repeated, RecordKind::plain, Codec::lz4_block},
    {"pack-im2col", "unknown pack-im2col option (see --help)",
        im2col_required, option_bits(image_pad, fill), AxisLayout::repeated, RecordKind::im2col, Codec::lz4_block},
    {"pack-snappy", "unknown pack-snappy option (see --help)",
        compressed_required, 0, AxisLayout::single, RecordKind::compressed, Codec::snappy_block},
    {"pack-lz4", "unknown pack-lz4 option (see --help)",
        compressed_required, 0, AxisLayout::single, RecordKind::compressed, Codec::lz4_block},
    {"pack-deflate", "unknown pack-deflate option (see --help)",
        compressed_required, 0, AxisLayout::single, RecordKind::compressed, Codec::deflate_raw},
}};

struct AxisOptions { Option shape, extent, stride, origin; };
constexpr AxisOptions linear_axis{shape, extent, stride, origin};
constexpr std::array<AxisOptions, 2> affine2_axes{{
    {shape0, extent0, stride0, origin0}, {shape1, extent1, stride1, origin1}
}};

int fail(int code, std::ostream& err, std::string_view message, std::string_view field = {}) {
    err << "dxa-le128: " << message;
    if (!field.empty())
        err << ' ' << field;
    err << '\n';
    return code;
}

bool parse_unsigned(std::string_view text, std::uint64_t& out) {
    int base = 10;
    if (text.size() >= 2 && text[0] == '0' && (text[1] == 'x' || text[1] == 'X')) {
        text.remove_prefix(2);
        base = 16;
    }
    if (text.empty() || text.size() > (base == 10 ? 20u : 16u))
        return false;

    std::uint64_t value = 0;
    const auto* end = text.data() + text.size();
    const auto parsed = std::from_chars(text.data(), end, value, base);
    if (parsed.ec != std::errc{} || parsed.ptr != end)
        return false;
    out = value;
    return true;
}

bool parse_origin(std::string_view text, std::int32_t& out) {
    const bool negative = !text.empty() && text.front() == '-';
    if (negative)
        text.remove_prefix(1);
    std::uint64_t magnitude = 0;
    constexpr auto signed_max = std::uint64_t{std::numeric_limits<std::int32_t>::max()};
    if (!parse_unsigned(text, magnitude) || magnitude > signed_max + (negative ? 1u : 0u))
        return false;
    const auto wide = static_cast<std::int64_t>(magnitude);
    out = static_cast<std::int32_t>(negative ? -wide : wide);
    return true;
}

using ImagePair = std::array<std::uint64_t, 2>;

bool parse_image_pair(std::string_view text, ImagePair& out) {
    const auto colon = text.find(':');
    ImagePair values{};
    if (colon == std::string_view::npos || !parse_unsigned(text.substr(0, colon), values[0])
        || !parse_unsigned(text.substr(colon + 1), values[1]))
        return false;
    out = values;
    return true;
}

struct ParsedAxis {
    std::uint64_t shape = 0, extent = 0, stride = 0;
    std::int32_t origin = 0;
};

bool parse_axis(std::string_view text, ParsedAxis& out) {
    std::array<std::string_view, 4> parts{};
    std::size_t count = 0;
    for (;;) {
        if (count == parts.size())
            return false;
        const auto colon = text.find(':');
        parts[count++] = text.substr(0, colon);
        if (colon == std::string_view::npos)
            break;
        text.remove_prefix(colon + 1);
    }
    ParsedAxis axis{};
    if (count < 3 || !parse_unsigned(parts[0], axis.shape) || !parse_unsigned(parts[1], axis.extent)
        || !parse_unsigned(parts[2], axis.stride) || (count == 4 && !parse_origin(parts[3], axis.origin)))
        return false;
    out = axis;
    return true;
}

int write(std::ostream& out, std::ostream& err, std::string_view bytes) {
    out.write(bytes.data(), static_cast<std::streamsize>(bytes.size()));
    out.flush();
    return out ? 0 : fail(io_failure, err, "cannot write standard output");
}

int pack(const PackMode& mode, int argc, const char* const argv[], std::ostream& out, std::ostream& err) {
    OptionMask seen = 0;
    std::array<std::uint64_t, option_count> numbers{};
    std::array<std::int32_t, option_count> signed_numbers{};
    std::array<ImagePair, image_pad - image_step + 1> image_pairs{};
    std::array<ParsedAxis, Descriptor{}.axes.size()> axes{};
    std::size_t axis_count = 0;
    for (int i = 0; i < argc; i += 2) {
        const auto option = std::string_view(argv[i]);
        const auto it = std::find(names.begin(), names.end(), option);
        if (it == names.end())
            return fail(invalid, err, mode.unknown_option);
        const auto j = static_cast<std::size_t>(it - names.begin());
        const auto mask = option_bit(j);
        if (((mode.required | mode.optional | option_bit(result_limit)) & mask) == 0)
            return fail(invalid, err, mode.unknown_option);
        if (j != axis_option && (seen & mask) != 0)
            return fail(invalid, err, "repeated option", names[j]);
        if (i + 1 == argc)
            return fail(invalid, err, "missing value for", names[j]);
        const auto value = std::string_view(argv[i + 1]);
        if (j == axis_option) {
            if (axis_count == axes.size())
                return fail(invalid, err, "--axis may be used at most five times");
            if (!parse_axis(value, axes[axis_count]))
                return fail(invalid, err, "invalid --axis (use SHAPE:EXTENT:STRIDE[:ORIGIN])");
            ++axis_count;
        } else if ((image_pair_options & mask) != 0) {
            if (!parse_image_pair(value, image_pairs[j - image_step]))
                return fail(invalid, err, "invalid X:Y pair for", names[j]);
        } else {
            const bool okay = (origin_options & mask) != 0 ? parse_origin(value, signed_numbers[j])
                                                           : parse_unsigned(value, numbers[j]);
            if (!okay)
                return fail(invalid, err, "invalid number for", names[j]);
        }
        seen |= mask;
    }
    const auto missing = mode.required & ~seen;
    for (std::size_t i = 0; i < option_count; ++i) {
        if ((missing & option_bit(i)) != 0)
            return fail(invalid, err, "missing required option", names[i]);
    }

    const auto max_result_bytes = (seen & option_bit(result_limit)) != 0
        ? numbers[result_limit] : default_result_bytes;
    if (max_result_bytes != default_result_bytes && max_result_bytes != wide_result_bytes)
        return fail(invalid, err, "--result-limit must be 36 or 96");
    const auto bits = numbers[element_bits];
    if (bits != 8 && bits != 16 && bits != 32)
        return fail(invalid, err, "--element-bits must be 8, 16, or 32");
    const auto element_bytes = bits / 8;
    auto result_bytes = element_bytes;
    const bool repeated = mode.axes == AxisLayout::repeated;
    const bool pair = mode.axes == AxisLayout::named_pair;
    const auto rank = repeated ? axis_count : (pair ? 2u : 1u);
    const bool compressed = mode.kind == RecordKind::compressed;
    const bool im2col = mode.kind == RecordKind::im2col;
    if (im2col && rank != axes.size())
        return fail(invalid, err, "pack-im2col requires exactly five --axis entries");
    if (im2col && (axes.back().shape != 0 || axes.back().stride != 0))
        return fail(invalid, err, "fifth im2col axis shape and stride must be zero");

    Descriptor desc{};
    desc.rank = static_cast<std::uint8_t>(rank);
    desc.element_log2 = (bits == 8) ? std::uint8_t{0} : (bits == 16) ? std::uint8_t{1} : std::uint8_t{2};
    desc.source = numbers[source];
    for (std::size_t i = 0; i < rank; ++i) {
        const auto fields = pair ? affine2_axes[i] : linear_axis;
        const auto axis = repeated ? axes[i] : ParsedAxis{
            numbers[fields.shape], numbers[fields.extent],
            (seen & option_bit(fields.stride)) != 0 ? numbers[fields.stride] : element_bytes,
            signed_numbers[fields.origin]
        };
        if (axis.shape > std::numeric_limits<std::uint16_t>::max())
            return fail(invalid, err, "field-width:", names[repeated ? axis_option : fields.shape]);
        if (axis.extent > std::numeric_limits<std::uint16_t>::max())
            return fail(invalid, err, "field-width:", names[repeated ? axis_option : fields.extent]);
        if (axis.extent == 0 || axis.extent > max_result_bytes / result_bytes)
            return fail(invalid, err, max_result_bytes == wide_result_bytes
                ? "packed profile result must be 1 to 96 bytes"
                : "packed profile result must be 1 to 36 bytes");
        result_bytes *= axis.extent;
        auto& dest = desc.axes[i];
        dest.extent = static_cast<std::uint16_t>(axis.extent);
        if (!compressed) {
            dest.shape = static_cast<std::uint16_t>(axis.shape);
            dest.origin = axis.origin;
            dest.stride = axis.stride;
        }
    }
    if (compressed) {
        // Only the descriptor is authored here. Stock validates the source
        // span and decoder input; the affine controls remain canonical zero.
        if (numbers[input_bytes] == 0 || numbers[input_bytes] > std::numeric_limits<std::uint32_t>::max())
            return fail(invalid, err, "--input-bytes must be 1 to 4294967295");
        desc.compressed = true;
        desc.codec = mode.codec;
        desc.input_bytes = static_cast<std::uint32_t>(numbers[input_bytes]);
    } else {
        desc.out_of_bounds_fill = numbers[fill];
    }
    if (im2col) {
        constexpr auto max_field = std::numeric_limits<std::uint16_t>::max();
        if (numbers[image_batch] > max_field)
            return fail(invalid, err, "field-width:", names[image_batch]);
        for (std::size_t i = 0; i < image_pairs.size(); ++i) {
            if (image_pairs[i][0] > max_field || image_pairs[i][1] > max_field)
                return fail(invalid, err, "field-width:", names[image_step + i]);
        }
        const auto narrowed_pair = [&image_pairs](Option field) {
            const auto& v = image_pairs[field - image_step];
            return std::array<std::uint16_t, 2>{static_cast<std::uint16_t>(v[0]), static_cast<std::uint16_t>(v[1])};
        };
        desc.im2col = true;
        desc.image.batch = static_cast<std::uint16_t>(numbers[image_batch]);
        desc.image.step = narrowed_pair(image_step);
        desc.image.dilation = narrowed_pair(image_dilation);
        desc.image.pad = narrowed_pair(image_pad);
    }
    desc.expected_bytes = static_cast<std::uint32_t>(result_bytes);
    WireRecord record{};
    if (const auto status = encode(desc, record); status != WireStatus::ok)
        return fail(invalid, err, "cannot pack canonical record:", status_name(status));
    return write(out, err, {reinterpret_cast<const char*>(record.data()), record.size()});
}

const char* codec_name(Codec codec) noexcept {
    switch (codec) {
    case Codec::lz4_block: return "lz4-block";
    case Codec::snappy_block: return "snappy-block";
    case Codec::deflate_raw: return "deflate-raw";
    }
    return "unknown";
}

} // namespace

int inspect(std::istream& input, std::ostream& out, std::ostream& err) {
    WireRecord record{};
    const auto size = static_cast<std::streamsize>(record.size());
    input.read(reinterpret_cast<char*>(record.data()), size);
    if (input.bad() || (input.fail() && !input.eof()))
        return fail(io_failure, err, "cannot read record");
    if (input.gcount() != size)
        return fail(invalid, err, "record must be exactly 128 bytes");
    const auto extra = input.peek();
    if (input.bad() || (extra == std::char_traits<char>::eof() && !input.eof()))
        return fail(io_failure, err, "cannot check record length");
    if (extra != std::char_traits<char>::eof())
        return fail(invalid, err, "record must be exactly 128 bytes");

    Descriptor desc{};
    if (const auto status = decode(record, desc); status != WireStatus::ok)
        return fail(invalid, err, "not a canonical record:", status_name(status));
    std::ostringstream rendered;
    rendered.imbue(std::locale::classic());
    rendered << "format=le128\nrank=" << unsigned(desc.rank)
             << "\nelement_bits=" << (8u << desc.element_log2) << "\nsource=0x" << std::hex << desc.source
             << "\nfill=0x" << desc.out_of_bounds_fill << std::dec
             << "\nexpected_bytes=" << desc.expected_bytes << "\nswizzle=" << unsigned(desc.swizzle)
             << "\nim2col=" << (desc.im2col ? "yes" : "no")
             << "\ncompressed=" << (desc.compressed ? "yes" : "no")
             << "\ncodec=" << (desc.compressed ? codec_name(desc.codec) : "none")
             << "\ninput_bytes=" << desc.input_bytes << '\n';
    for (unsigned i = 0; i < desc.rank; ++i) {
        const auto& a = desc.axes[i];
        rendered << "axis[" << i << "] shape=" << a.shape << " extent=" << a.extent
                 << " origin=" << a.origin << " stride=" << a.stride << '\n';
    }
    if (desc.im2col) {
        const auto& image = desc.image;
        rendered << "image batch=" << image.batch
                 << " step=" << image.step[0] << ',' << image.step[1]
                 << " dilation=" << image.dilation[0] << ',' << image.dilation[1]
                 << " pad=" << image.pad[0] << ',' << image.pad[1] << '\n';
    }
    return write(out, err, rendered.str());
}

int run(int argc, const char* const argv[], std::ostream& out, std::ostream& err) {
    if (argc < 2)
        return fail(invalid, err, "missing command (see --help)");
    const auto verb = std::string_view(argv[1]);
    const auto mode = std::find_if(pack_modes.begin(), pack_modes.end(),
                                   [verb](const PackMode& choice) { return choice.verb == verb; });
    const bool pack_command = mode != pack_modes.end();
    if ((argc == 2 && verb == "--help")
        || (argc == 3 && (pack_command || verb == "inspect") && std::string_view(argv[2]) == "--help"))
        return write(out, err, usage);
    if (pack_command)
        return pack(*mode, argc - 2, argv + 2, out, err);
    if (verb != "inspect")
        return fail(invalid, err, "unknown command (see --help)");
    const bool separator = argc == 4 && std::string_view(argv[2]) == "--";
    if (argc != 3 && !separator)
        return fail(invalid, err, "inspect requires exactly one file");
    const auto* path = argv[separator ? 3 : 2];
    const auto filename = std::string_view(path);
    if (!separator && !filename.empty() && filename.front() == '-')
        return fail(invalid, err, "unknown inspect option (use -- before a filename starting with '-')");
    std::error_code error;
    if (!std::filesystem::is_regular_file(path, error))
        return fail(io_failure, err, "inspect input is not a readable regular file");
    std::ifstream file(path, std::ios::binary);
    if (!file)
        return fail(io_failure, err, "cannot open inspect input");
    return inspect(file, out, err);
}

} // namespace vortex::dxa::le128::tool
