// SPDX-License-Identifier: Apache-2.0
// Opt-in host oracle. Use the same unmodified TFR class as the SimX TCU.
#include <fedp.h>
#include <cstdint>
#include <cstring>

extern "C" uint32_t mx_oracle(uint32_t format, uint32_t a0, uint32_t a1,
                               uint32_t b0, uint32_t b1, uint32_t accumulator,
                               uint8_t sa, uint8_t sb) {
  const uint32_t a[] = {a0, a1};
  const uint32_t b[] = {b0, b1};
  const uint8_t left[] = {sa, sa, sa, sa};
  const uint8_t right[] = {sb, sb, sb, sb};
  const bool dense = format == 2 || format == 3;
  const int exponent = dense ? (format == 2 ? 5 : 8) : (format == 8 ? 4 : (format == 9 ? 5 : 2));
  const int fraction = dense ? (format == 2 ? 10 : 7) : (format == 8 ? 3 : (format == 9 ? 2 : 1));
  TfrFedp fedp(exponent, fraction);
  float c;
  std::memcpy(&c, &accumulator, sizeof(c));
  const float result = dense ? fedp(a, b, c, 2) : fedp(a, b, c, 2, left, right, format == 11);
  uint32_t word;
  std::memcpy(&word, &result, sizeof(word));
  return word;
}
