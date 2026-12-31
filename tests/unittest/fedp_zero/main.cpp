// SPDX-License-Identifier: Apache-2.0
#include <fedp.h>

#include <cstdint>
#include <cstdio>

namespace {

// Pair two minimum subnormals with a signed zero times the largest
// finite operand. The latter has a larger *encoded* product exponent.
bool check(int exp_bits, int frac_bits, uint32_t largest, float square) {
  TfrFedp model(exp_bits, frac_bits);
  unsigned checks = 0;
  for (unsigned slot = 0; slot < 8; ++slot) {
    for (unsigned signs = 0; signs < 8; ++signs) {
      const uint32_t tiny = (signs & 1) ? 0x81 : 1;
      const uint32_t zero = (signs & 2) ? 0x80 : 0;
      const uint32_t large = largest | ((signs & 4) ? 0x80 : 0);
      const unsigned shift = (slot % 4) * 8;
      const unsigned other = shift ^ 8;
      uint32_t a[2] = {};
      uint32_t b[2] = {};
      a[slot / 4] = (tiny << shift) | (zero << other);
      b[slot / 4] = (1u << shift) | (large << other);
      for (unsigned order = 0; order < 2; ++order) {
        const auto* x = order ? b : a;
        const auto* y = order ? a : b;
        const float product = signs & 1 ? -square : square;
        for (const float c : {0.0f, 4.0f * square}) {
          // Scale the occupied pair by two. All other scales are unity.
          uint8_t sa[4] = {127, 127, 127, 127};
          const uint8_t sb[4] = {127, 127, 127, 127};
          sa[slot / 2] = 128;
          const float plain = model(x, y, c, 2);
          const float scaled = model(x, y, c, 2, sa, sb);
          if (plain != c + product || scaled != c + 2.0f * product) {
            std::fprintf(stderr, "e%dm%d slot=%u signs=%u order=%u c=%a product=%a"
                                 " plain=%a scaled=%a\n",
                         exp_bits, frac_bits, slot, signs, order, c, product, plain, scaled);
            return false;
          }
          checks += 2;
        }
      }
    }
  }
  std::printf("e%dm%d zero-product alignments passed %u checks\n",
              exp_bits, frac_bits, checks);
  return true;
}

} // namespace

int main() {
  // E4M3 minimum is 2^(1-7-3), E5M2 minimum is 2^(1-15-2).
  return check(4, 3, 0x7e, 0x1p-18f) && check(5, 2, 0x7b, 0x1p-32f) ? 0 : 1;
}
