// SPDX-License-Identifier: Apache-2.0
// Exercise the checked-in public descriptor writer. Capture every call at
// the vx_dcr_write boundary without opening a device or programming a slot.
#include <dxa.h>

#include <cstdio>

extern "C" int vx_dcr_write(vx_device_h, uint32_t address, uint32_t value) {
  if (std::printf("%u %u\n", address, value) < 0) {
    return -1;
  }
  return 0;
}

int main() {
  constexpr uint64_t base = (uint64_t{1} << 40) + 64;
  for (uint32_t width : {1u, 2u, 4u, 8u}) {
    using namespace vortex::dxa;
    if (program_1d(nullptr, 0, base, 13, 9, width)
        || program_2d(nullptr, 2, base, 13, 17, 128, 9, 5, width)
        || program_3d(nullptr, 8, base, 13, 17, 4, 128, 2304, 9, 5, 2, width)
        || program_4d(nullptr, 14, base, 13, 17, 4, 5, 128, 2304, 10000, 9, 5, 2, 3, width)
        || program_5d(nullptr, 15, base, 13, 17, 4, 5, 7, 128, 2304, 10000, 60000,
                      9, 5, 2, 3, 4, width)) {
      return 1;
    }
  }
  return 0;
}
