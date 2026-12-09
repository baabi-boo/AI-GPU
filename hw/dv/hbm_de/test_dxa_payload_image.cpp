// SPDX-License-Identifier: Apache-2.0
#include "dxa_payload_image.h"

#include <array>
#include <cerrno>
#include <cstddef>
#include <cstdlib>
#include <iostream>
#include <sstream>
#include <string>
#include <string_view>
#include <vector>

#include <sys/mman.h>
#include <unistd.h>

namespace image = vortex::dxa::payload_image;

namespace {

unsigned checks = 0, cases = 0;

void check(bool ok, std::string_view why) {
    ++checks;
    if (!ok) {
        std::cerr << "P180 case " << cases << ", check " << checks << ": " << why << '\n';
        std::exit(1);
    }
}

using Args = std::vector<const char*>;

struct Reply {
    int code;
    std::string out, err;
};

Reply run(const Args& args) {
    ++cases;
    std::ostringstream out, err;
    const auto code = image::run(static_cast<int>(args.size()), args.data(), out, err);
    return {code, out.str(), err.str()};
}

void success(const Args& args, const std::string& expected) {
    const auto r = run(args);
    check(r.code == 0 && r.err.empty(), "success status, no diagnostic");
    check(r.out.size() == 384, "exact fixed image length");
    check(r.out == expected, "exact binary placement and fill");
}

void failure(const Args& args, int code, std::string_view why) {
    const auto r = run(args);
    check(r.code == code, why);
    check(r.out.empty(), "failure did not emit any binary output");
    check(r.err.compare(0, 19, "dxa-payload-image: ") == 0, "diagnostic on stderr");
}

class MemoryFile {
public:
    explicit MemoryFile(std::string_view bytes)
        : fd_(::memfd_create("p180-payload-test", MFD_CLOEXEC)) {
        check(fd_ >= 0, "create anonymous regular file");
        path_ = "/proc/self/fd/" + std::to_string(fd_);
        while (!bytes.empty()) {
            const auto n = ::write(fd_, bytes.data(), bytes.size());
            if (n < 0 && errno == EINTR)
                continue;
            check(n > 0, "seed regular file");
            bytes.remove_prefix(static_cast<std::size_t>(n));
        }
        // Leave its own cursor at EOF; an independent read open must start at 0.
    }
    MemoryFile(const MemoryFile&) = delete;
    MemoryFile& operator=(const MemoryFile&) = delete;
    ~MemoryFile() { ::close(fd_); }
    const char* path() const { return path_.c_str(); }
private:
    int fd_;
    std::string path_;
};

} // namespace

int main() {
    const std::string binary("\x00\x0a\x0d\x1a\x80\xff\x42\x7f", 8);
    const std::string tail("\x0a\xff", 2);
    const MemoryFile data(binary), two(tail), one("\x81"), empty(""),
                     oversized(std::string(32768, '\xe8'));

    // A default holes, sparse binary and exact two-byte tail; nonascending args.
    std::string want(384, '\0');
    want.replace(8, binary.size(), binary);
    want.replace(382, tail.size(), tail);
    success({"dxa-payload-image","--slot","A","--segment","0x37e",two.path(),
             "--segment","520",data.path()}, want);

    // Real adjacency, nontrivial fill, exact last B byte, options in any order.
    want.assign(384, '\x80');
    want.replace(0, 1, "\x81");
    want.replace(1, binary.size(), binary);
    want.replace(383, 1, "\x81");
    success({"dxa-payload-image","--segment","0x481",data.path(),"--fill-byte","0X80",
             "--segment","1535",one.path(),"--slot","B","--segment","0x480",one.path()}, want);
    want.assign(384, '\xff');
    want.replace(383, 1, "\x81");
    success({"dxa-payload-image","--slot","A","--fill-byte","255","--segment","0x37f",one.path()}, want);

    // A full-slot standalone source and capacity of 384 distinct single-byte segments.
    std::array<unsigned char, 384> pattern{};
    for (std::size_t i = 0; i < pattern.size(); ++i)
        pattern[i] = static_cast<unsigned char>((29u * i + 7u) & 255u);
    const std::string entire(reinterpret_cast<const char*>(pattern.data()), pattern.size());
    const MemoryFile full(entire);
    success({"dxa-payload-image","--slot","B","--fill-byte","173","--segment","0x480",full.path()}, entire);
    std::array<std::string, 384> addresses{};
    Args many{"dxa-payload-image","--slot","A"};
    for (std::size_t i = 0; i < addresses.size(); ++i) {
        addresses[i] = std::to_string(512 + addresses.size() - 1 - i);
        many.insert(many.end(), {"--segment", addresses[i].c_str(), one.path()});
    }
    success(many, std::string(384, '\x81'));
    many.insert(many.end(), {"--segment","0x200",one.path()});
    failure(many, 2, "more segments than available bytes");

    failure({"dxa-payload-image","--slot","A","--segment","0x201",full.path()}, 2, "full image shifted past window");
    failure({"dxa-payload-image","--slot","A","--segment","0x37f",two.path()}, 2, "late plus one");
    failure({"dxa-payload-image","--slot","B","--segment","0x480",oversized.path()}, 2, "large input");
    failure({"dxa-payload-image","--slot","A","--segment","0x200",empty.path()}, 2, "empty input");
    failure({"dxa-payload-image","--slot","B","--segment","0x481",one.path(),
             "--segment","0x483",empty.path()}, 2, "late empty did not emit earlier bytes");
    failure({"dxa-payload-image","--slot","A","--segment","0x201",two.path(),
             "--segment","0x200",two.path()}, 2, "earlier-starting range crossed prior range");
    failure({"dxa-payload-image","--slot","A","--segment","0x200",two.path(),
             "--segment","0x201",one.path()}, 2, "starts on an occupied byte");
    failure({"dxa-payload-image","--slot","A","--segment","0x220",one.path(),
             "--segment","544",one.path()}, 2, "duplicate address spellings");
    failure({"dxa-payload-image","--slot","B","--segment","0x5fe",two.path(),
             "--segment","0x480","/proc/self/fd/2147483647"}, 3, "late missing file");
    failure({"dxa-payload-image","--slot","A","--segment","0x200","/proc/self/fd"}, 2, "directory is not a payload file");
    failure({"dxa-payload-image","--slot","A","--segment","0x200","/dev/null"}, 2, "character special file is not read");
    int pipefd[2];
    check(::pipe(pipefd) == 0, "create pipe fixture without sending data");
    const auto pipe_path = "/proc/self/fd/" + std::to_string(pipefd[0]);
    failure({"dxa-payload-image","--slot","A","--segment","0x200",pipe_path.c_str()}, 2, "nonregular pipe refused without read");
    ::close(pipefd[0]);
    ::close(pipefd[1]);

    for (const char* bad : {"0x1ff","0x380","0x480","0x100000200","0xffffffffffffffff",
                            "18446744073709551616","0x10000000000000200","+512","-512",
                            "5e2","0x"," 512","512 ","512x",""}) {
        failure({"dxa-payload-image","--slot","A","--segment",bad,one.path()}, 2, "invalid or out-of-slot address");
    }
    for (const char* bad : {"0x47f","0x600","0x200"})
        failure({"dxa-payload-image","--slot","B","--segment",bad,one.path()}, 2, "B isolated slot bounds");
    for (const char* bad : {"256","0x100","0xffz","-1","+1","0xff ",""})
        failure({"dxa-payload-image","--slot","A","--fill-byte",bad,"--segment","512",one.path()}, 2, "invalid fill");
    failure({"dxa-payload-image"}, 2, "no input");
    failure({"dxa-payload-image","--slot","A"}, 2, "missing all segments");
    failure({"dxa-payload-image","--segment","512",one.path()}, 2, "missing slot");
    failure({"dxa-payload-image","--slot","a","--segment","512",one.path()}, 2, "slot spelling");
    failure({"dxa-payload-image","--slot","A","--slot","A","--segment","512",one.path()}, 2, "duplicate slot");
    failure({"dxa-payload-image","--slot","A","--fill-byte","0","--fill-byte","255",
             "--segment","512",one.path()}, 2, "duplicate fill");
    failure({"dxa-payload-image","--slot","A","--segment","512"}, 2, "missing file");
    failure({"dxa-payload-image","--slot","A","--segment","512","--fill-byte"}, 2, "option is not an implicit filename");
    failure({"dxa-payload-image","--slot","A","--segment","512","-"}, 2, "stdin not a segment file");
    failure({"dxa-payload-image","--slot","A","--segment","512",""}, 2, "empty filename");
    failure({"dxa-payload-image","--slot","A","--segment","512",one.path(),"--anything"}, 2, "unknown option");
    failure({"dxa-payload-image","--slot","A","--segment","512",one.path(),"extra"}, 2, "trailing bare word");

    // Output I/O is a distinct failure; semantic errors above never write.
    ++cases;
    const Args args{"dxa-payload-image","--slot","A","--segment","0x37f",one.path()};
    std::ostream closed(nullptr);
    std::ostringstream err;
    check(image::run(static_cast<int>(args.size()), args.data(), closed, err) == 3, "failed output sink");
    check(!err.str().empty(), "output I/O diagnostic");
    std::cout << "P180_DXA_PAYLOAD_IMAGE_PASS checks=" << checks << " cases=" << cases << '\n';
}
