// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <iosfwd>

namespace vortex::dxa::payload_image {

// GNU/Linux standalone synthetic slot-image builder. argv includes the
// program name. Success writes one 384-byte binary image. Exit 2 denotes
// invalid input, exit 3 denotes I/O failure. Invalid input never writes out.
int run(int argc, const char* const argv[], std::ostream& out, std::ostream& err);

} // namespace vortex::dxa::payload_image
