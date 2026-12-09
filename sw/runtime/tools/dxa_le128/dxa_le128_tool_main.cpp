// SPDX-License-Identifier: Apache-2.0
#include "dxa_le128_tool.h"

#include <exception>
#include <iostream>
#include <string_view>

#ifdef _WIN32
#include <cstdio>
#include <fcntl.h>
#include <io.h>
#endif

int main(int argc, char* argv[]) {
#ifdef _WIN32
    const auto verb = argc >= 2 ? std::string_view(argv[1]) : std::string_view{};
    if ((verb == "pack" || verb == "pack-affine2" || verb == "pack-affine" || verb == "pack-im2col"
         || verb == "pack-snappy" || verb == "pack-lz4" || verb == "pack-deflate")
        && ::_setmode(::_fileno(stdout), _O_BINARY) == -1) {
        std::cerr << "dxa-le128: cannot set binary standard output\n";
        return 3;
    }
#endif
    try {
        return vortex::dxa::le128::tool::run(argc, argv, std::cout, std::cerr);
    } catch (const std::exception& e) {
        std::cerr << "dxa-le128: " << e.what() << '\n';
        return 3;
    }
}
