// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_CC_RV64_MX_HPP
#define AIGPU_CC_RV64_MX_HPP

#include "lowp.hpp"

namespace aigpu {
namespace mx {

// Data and scale addresses are relative to independently broadcast batch
// origins. Line and reduction strides are measured in physical bytes.
template <uint32_t Bits, uint32_t Fraction, uint32_t Bias, uint32_t Last, bool Tiny,
          uint32_t K, uint32_t Lines, uint32_t DataLine, uint32_t DataK,
          uint32_t ScaleLine, uint32_t ScaleK>
struct Reader {
  using Codec = lowp::Codec<Bits, Fraction, Bias, Last, Tiny>;
  static_assert(Bits == 4 || Bits == 8, "MX WMMA requires FP4 or FP8");
  static_assert(!Tiny || Bits == 4, "E4M3 microscales require NVFP4");

  static constexpr uint32_t elements = 8 / Bits;
  static constexpr uint32_t width = (K + elements - 1u) / elements;
  static constexpr uint32_t groups = (K + Codec::group - 1u) / Codec::group;
  static constexpr uint32_t per_line = 32u * elements / Codec::group;
  static constexpr uint32_t neutral = Tiny ? 56u : 127u;
  static constexpr uint32_t sign = 1u << (Bits - 1u);

  static bool valid(uint32_t code) {
    // TFR inserts an implicit leading one for E4M3 scale significands.
    // Zero is supported by zeroing the associated data word instead.
    return code <= Codec::ceiling && (!Tiny || !code || code >= 8u);
  }

  static uint32_t metadata(const uint8_t* scales, uint32_t first_line, uint32_t step,
                           uint32_t lane, Completion& done, uint32_t item) {
    uint32_t word = 0;
    for (uint32_t i = 0; i < 4u; ++i) {
      const uint32_t offset = lane * 4u + i;
      const uint32_t line = first_line + offset / per_line;
      const uint32_t k = step * per_line + offset % per_line;
      uint32_t value = neutral;
      if (offset < 8u * per_line && line < Lines && k < groups) {
        const uint32_t source = scales[line * ScaleLine + k * ScaleK];
        if (!valid(source)) {
          fail(done, item, Fault::invalid_scale);
        } else if (!Tiny || source) {
          value = source;
        }
      }
      word |= value << (8u * i);
    }
    return word;
  }

  static uint32_t gather(const uint8_t* data, uint32_t line, uint32_t pos) {
    const uint8_t* base = data + line * DataLine + pos * DataK;
    if (DataK == 1 && DataLine % 4 == 0 && width % 4 == 0) {
      return read<uint32_t>(base, 0);
    }
    uint32_t result = base[0];
    for (uint32_t i = 1; i < 4u; ++i) {
      if (pos + i < width) {
        result |= uint32_t(base[DataK * i]) << (i * 8u);
      }
    }
    return result;
  }

  // A collective never exits early on a malformed packet. Return a
  // harmless word and carry the fault through all remaining CTA fences.
  static uint32_t word(const uint8_t* data, const uint8_t* scales, uint32_t line,
                       uint32_t step, uint32_t group, Completion& done, uint32_t item) {
    const uint32_t pos = step * 32u + group * 4u;
    if (line >= Lines || pos >= width) {
      return 0;
    }
    const uint32_t scale_index = pos * elements / Codec::group;
    const uint32_t factor = scales[line * ScaleLine + scale_index * ScaleK];
    if (!valid(factor)) {
      fail(done, item, Fault::invalid_scale);
      return 0;
    }
    const uint32_t packed = gather(data, line, pos);
    if (Bits == 4 && (K & 1u) && pos + 4u >= width) {
      const uint32_t shift = (width - 1u - pos) * 8u + 4u;
      if (packed >> shift) {
        fail(done, item, Fault::invalid_packing);
        return 0;
      }
    }
    if (Tiny) {
      return factor ? packed : 0;
    }
    // Reject reserved FP8 elements and finite values whose supplied
    // scale would overflow FP32. For the latter test the exact power
    // of two suffices because every element significand fits in FP32.
    for (uint32_t offset = 0; offset < 32u; offset += Bits) {
      const uint32_t level = (packed >> offset) & (sign - 1u);
      const uint32_t exponent = level >> Fraction;
      if (level > Last || exponent + factor > 254u + Bias) {
        fail(done, item, Fault::nonfinite_cast);
        return 0;
      }
    }
    return packed;
  }
};

} // namespace mx
} // namespace aigpu

#endif
