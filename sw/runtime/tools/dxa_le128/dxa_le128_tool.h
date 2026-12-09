// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <iosfwd>

namespace vortex::dxa::le128::tool {

// argc/argv include the program name. Exit codes: 0 success, 2 invalid
// command/record, 3 I/O failure. Invalid commands and records do not write out.
int run(int argc, const char* const argv[], std::ostream& out, std::ostream& err);

// Inspect exactly one canonical record from a caller-owned binary stream.
// A canonical record is not necessarily supported by the standalone simulator.
int inspect(std::istream& input, std::ostream& out, std::ostream& err);

} // namespace vortex::dxa::le128::tool
