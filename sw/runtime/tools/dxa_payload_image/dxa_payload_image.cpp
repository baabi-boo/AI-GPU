// SPDX-License-Identifier: Apache-2.0
#include "dxa_payload_image.h"

#include <algorithm>
#include <array>
#include <cerrno>
#include <charconv>
#include <cstddef>
#include <cstdint>
#include <ostream>
#include <string>
#include <string_view>
#include <system_error>

#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

namespace vortex::dxa::payload_image {
namespace {

constexpr std::size_t image_bytes = 384;
constexpr std::uint64_t base_a = 0x200, base_b = 0x480;
constexpr int invalid = 2, io_failure = 3;

struct Segment {
    std::uint64_t address;
    const char* path;
};

int fail(int code, std::ostream& err, std::string_view message) {
    err << "dxa-payload-image: " << message << '\n';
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
    const auto* end = text.data() + text.size();
    const auto parsed = std::from_chars(text.data(), end, out, base);
    return parsed.ec == std::errc{} && parsed.ptr == end;
}

int open_path(const char* path, int flags) {
    int fd;
    do {
        fd = ::open(path, flags);
    } while (fd < 0 && errno == EINTR);
    return fd;
}

class File {
public:
    explicit File(int fd) : fd_(fd) {}
    File(const File&) = delete;
    File& operator=(const File&) = delete;
    ~File() {
        if (fd_ >= 0)
            ::close(fd_);
    }
    int get() const { return fd_; }

private:
    int fd_;
};

int read_segment(const Segment& segment, unsigned char* bytes, std::size_t limit,
                 std::size_t& used, std::ostream& err) {
    // First pin the inode without opening a data channel. Inspecting that
    // handle and reopening the same inode avoids a path-swap to a device or
    // pipe between the regular-file check and the read. This requires procfs.
    const File handle(open_path(segment.path, O_PATH | O_CLOEXEC));
    if (handle.get() < 0)
        return fail(io_failure, err, "cannot locate segment file");
    struct stat info{};
    if (::fstat(handle.get(), &info) != 0)
        return fail(io_failure, err, "cannot inspect segment file");
    if (!S_ISREG(info.st_mode))
        return fail(invalid, err, "segment must be a regular file");

    const auto fd_path = "/proc/self/fd/" + std::to_string(handle.get());
    const File input(open_path(fd_path.c_str(), O_RDONLY | O_CLOEXEC | O_NONBLOCK));
    if (input.get() < 0)
        return fail(io_failure, err, "cannot open regular segment file");

    // Read no more than one byte beyond the available range, even if the file
    // is huge or changes size. Do not rely on a prior size measurement.
    used = 0;
    while (used <= limit) {
        const auto got = ::read(input.get(), bytes + used, limit + 1 - used);
        if (got < 0) {
            if (errno == EINTR)
                continue;
            return fail(io_failure, err, "cannot read segment file");
        }
        if (got == 0)
            break;
        used += static_cast<std::size_t>(got);
    }
    return 0;
}

} // namespace

int run(int argc, const char* const argv[], std::ostream& out, std::ostream& err) {
    std::uint64_t base = 0, fill = 0;
    bool fill_seen = false;
    std::array<Segment, image_bytes> segments{};
    std::size_t count = 0;
    for (int i = 1; i < argc; ++i) {
        const std::string_view option(argv[i]);
        if (option == "--slot") {
            if (base != 0 || argc - i < 2)
                return fail(invalid, err, "supply --slot A|B exactly once");
            const std::string_view value(argv[++i]);
            if (value != "A" && value != "B")
                return fail(invalid, err, "slot must be A or B");
            base = value == "A" ? base_a : base_b;
        } else if (option == "--fill-byte") {
            if (fill_seen || argc - i < 2 || !parse_unsigned(argv[++i], fill) || fill > 255)
                return fail(invalid, err, "supply --fill-byte 0..255 at most once");
            fill_seen = true;
        } else if (option == "--segment") {
            if (argc - i < 3 || count == segments.size())
                return fail(invalid, err, "supply ADDRESS FILE per segment (up to 384)");
            std::uint64_t address = 0;
            if (!parse_unsigned(argv[++i], address))
                return fail(invalid, err, "segment address must be decimal or 0x hexadecimal");
            const std::string_view path(argv[++i]);
            if (path.empty() || path == "-" || path.substr(0, 2) == "--")
                return fail(invalid, err, "segment needs a file path (not stdin or an option)");
            segments[count++] = {address, argv[i]};
        } else {
            return fail(invalid, err, "unknown option");
        }
    }
    if (base == 0 || count == 0)
        return fail(invalid, err, "usage: dxa-payload-image --slot A|B [--fill-byte N] --segment ADDRESS FILE ...");
    for (std::size_t i = 0; i < count; ++i) {
        const auto address = segments[i].address;
        if (address < base || address - base >= image_bytes)
            return fail(invalid, err, "segment address outside selected slot");
    }

    std::array<unsigned char, image_bytes> image{};
    image.fill(static_cast<unsigned char>(fill));
    std::array<bool, image_bytes> occupied{};
    std::array<unsigned char, image_bytes + 1> buffer{};
    for (std::size_t i = 0; i < count; ++i) {
        const auto& segment = segments[i];
        const auto offset = static_cast<std::size_t>(segment.address - base);
        auto end = offset;
        while (end < occupied.size() && !occupied[end])
            ++end;
        if (end == offset)
            return fail(invalid, err, "segments overlap");

        std::size_t length = 0;
        const auto status = read_segment(segment, buffer.data(), end - offset, length, err);
        if (status != 0)
            return status;
        if (length == 0)
            return fail(invalid, err, "segment file is empty");
        if (length > end - offset)
            return fail(invalid, err, end == image.size() ? "segment extends beyond selected slot" : "segments overlap");
        std::copy_n(buffer.data(), length, image.data() + offset);
        std::fill_n(occupied.data() + offset, length, true);
    }

    out.write(reinterpret_cast<const char*>(image.data()), static_cast<std::streamsize>(image.size()));
    out.flush();
    return out ? 0 : fail(io_failure, err, "cannot write payload image");
}

} // namespace vortex::dxa::payload_image
