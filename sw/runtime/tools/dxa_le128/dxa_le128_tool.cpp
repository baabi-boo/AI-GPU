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
    "pack-snappy writes one binary rank-one descriptor for a raw Snappy block;\n"
    "pack-lz4 does the same for a raw LZ4 block (not an LZ4 frame), and\n"
    "pack-deflate for a raw DEFLATE stream (not zlib or gzip). Each result is\n"
    "limited to 1 to 36 decoded bytes. --input-bytes is the exact raw stream\n"
    "or block length, not the image size. No payload is read or validated.\n"
    "inspect describes one canonical record, not its device eligibility.\n";

struct PackMode {
    std::string_view verb;
    std::string_view unknown_option;
    bool compressed;
    Codec codec;
};

constexpr std::array<PackMode, 4> pack_modes{{
    {"pack", "unknown pack option (see --help)", false, Codec::lz4_block},
    {"pack-snappy", "unknown pack-snappy option (see --help)", true, Codec::snappy_block},
    {"pack-lz4", "unknown pack-lz4 option (see --help)", true, Codec::lz4_block},
    {"pack-deflate", "unknown pack-deflate option (see --help)", true, Codec::deflate_raw},
}};

enum Option : std::size_t { source, shape, extent, element_bits, origin, stride, fill, input_bytes, option_count };
constexpr std::array<std::string_view, option_count> names{
    "--source", "--shape", "--extent", "--element-bits", "--origin", "--stride", "--fill", "--input-bytes"
};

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

int write(std::ostream& out, std::ostream& err, std::string_view bytes) {
    out.write(bytes.data(), static_cast<std::streamsize>(bytes.size()));
    out.flush();
    return out ? 0 : fail(io_failure, err, "cannot write standard output");
}

int pack(const PackMode& mode, int argc, const char* const argv[], std::ostream& out, std::ostream& err) {
    const bool compressed = mode.compressed;
    std::array<bool, option_count> seen{};
    std::array<std::uint64_t, option_count> numbers{};
    std::int32_t signed_origin = 0;
    for (int i = 0; i < argc; i += 2) {
        const auto option = std::string_view(argv[i]);
        const auto it = std::find(names.begin(), names.end(), option);
        if (it == names.end())
            return fail(invalid, err, mode.unknown_option);
        const auto j = static_cast<std::size_t>(it - names.begin());
        if (compressed ? (j == shape || j == origin || j == stride || j == fill) : (j == input_bytes))
            return fail(invalid, err, mode.unknown_option);
        if (seen[j])
            return fail(invalid, err, "repeated option", names[j]);
        if (i + 1 == argc)
            return fail(invalid, err, "missing value for", names[j]);
        const auto value = std::string_view(argv[i + 1]);
        if (!(j == origin ? parse_origin(value, signed_origin) : parse_unsigned(value, numbers[j])))
            return fail(invalid, err, "invalid number for", names[j]);
        seen[j] = true;
    }
    for (std::size_t i = source; i <= element_bits; ++i) {
        if ((!compressed || i != shape) && !seen[i])
            return fail(invalid, err, "missing required option", names[i]);
    }
    if (compressed && !seen[input_bytes])
        return fail(invalid, err, "missing required option", names[input_bytes]);

    const auto bits = numbers[element_bits];
    if (bits != 8 && bits != 16 && bits != 32)
        return fail(invalid, err, "--element-bits must be 8, 16, or 32");
    if (numbers[shape] > std::numeric_limits<std::uint16_t>::max())
        return fail(invalid, err, "field-width:", names[shape]);
    if (numbers[extent] > std::numeric_limits<std::uint16_t>::max())
        return fail(invalid, err, "field-width:", names[extent]);
    const auto element_bytes = bits / 8;
    const auto result_bytes = numbers[extent] * element_bytes;
    if (result_bytes == 0 || result_bytes > 36)
        return fail(invalid, err, "packed profile result must be 1 to 36 bytes");
    if (compressed && (numbers[input_bytes] == 0 || numbers[input_bytes] > std::numeric_limits<std::uint32_t>::max()))
        return fail(invalid, err, "--input-bytes must be 1 to 4294967295");

    Descriptor desc{};
    desc.rank = 1;
    desc.element_log2 = (bits == 8) ? std::uint8_t{0} : (bits == 16) ? std::uint8_t{1} : std::uint8_t{2};
    desc.source = numbers[source];
    desc.axes[0].extent = static_cast<std::uint16_t>(numbers[extent]);
    if (compressed) {
        // Only the descriptor is authored here. Stock validates the source
        // span and decoder input; the affine controls remain canonical zero.
        desc.compressed = true;
        desc.codec = mode.codec;
        desc.input_bytes = static_cast<std::uint32_t>(numbers[input_bytes]);
    } else {
        desc.axes[0].shape = static_cast<std::uint16_t>(numbers[shape]);
        desc.axes[0].origin = signed_origin;
        desc.axes[0].stride = seen[stride] ? numbers[stride] : element_bytes;
        desc.out_of_bounds_fill = numbers[fill];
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
