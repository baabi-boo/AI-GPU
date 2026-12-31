// SPDX-License-Identifier: Apache-2.0
// No application kernel or explicit queue is needed for this lifetime test.
#include <cstdio>
#include <vortex2.h>

int main() {
  vx_device_h device = nullptr;
  int result = vx_device_open(0, &device);
  if (result != VX_SUCCESS) {
    std::fprintf(stderr, "vx_device_open failed (%d)\n", result);
    return 1;
  }
  result = vx_device_release(device);
  if (result != VX_SUCCESS) {
    std::fprintf(stderr, "vx_device_release failed (%d)\n", result);
    return 1;
  }
  return 0;
}
