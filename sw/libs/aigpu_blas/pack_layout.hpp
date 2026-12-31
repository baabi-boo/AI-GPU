// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "panel.hpp"

namespace aigpu::blas::wmma::detail {

using Plane = kernels::Span<uint32_t>;

inline uint32_t compact(Format format, uint32_t code) {
  return format == Format::tf32 ? code >> 13 : code;
}

inline void insert(Plane words, size_t element, size_t bits, uint32_t raw) {
  size_t lanes = 32 / bits;
  words[element / lanes] |= raw << ((element % lanes) * bits);
}

inline uint32_t magnitude_code(Format format, uint32_t code) {
  if (format == Format::i8) {
    return code >= 128 ? 256 - code : code;
  }
  return code & (quant::encoding(format).sign() - 1);
}

struct Quartet {
  uint32_t raw[4]{};
  uint32_t magnitude[4]{};

  unsigned largest(unsigned begin, unsigned end, unsigned skip) const {
    unsigned best = begin == skip ? begin + 1 : begin;
    for (unsigned i = begin; i < end; ++i) {
      if (i != skip && magnitude[i] > magnitude[best]) {
        best = i;
      }
    }
    return best;
  }

  uint8_t select(Format format) const {
    unsigned first;
    unsigned second;
    if (format == Format::tf32) {
      // Each 32-bit half-group has exactly one available gather slot.
      first = largest(0, 2, 4);
      second = largest(2, 4, 4);
    } else {
      first = largest(0, 4, 4);
      second = largest(0, 4, first);
    }
    return static_cast<uint8_t>((1u << first) | (1u << second));
  }
};

inline void clear(Plane plane) {
  for (size_t i = 0; i < plane.size; ++i) {
    plane[i] = 0;
  }
}

struct Writer {
  const PanelMap& map;
  Plane values;
  Plane scales;
  Plane selectors;
  Pruning& pruning;

  Status compress_line(const quant::Reader& reader, size_t row) const {
    auto format = map.info.format;
    size_t bits = quant::encoding(format).bits;
    size_t destination = row * (map.stride() * 8 / bits);
    for (size_t begin = 0; begin < map.padded_depth(); begin += 4) {
      Quartet group;
      if (row < map.info.lines) {
        for (unsigned lane = 0; lane < 4 && begin + lane < map.info.depth; ++lane) {
          uint32_t raw = reader.raw(row, begin + lane);
          group.raw[lane] = raw;
          group.magnitude[lane] = magnitude_code(format, raw);
        }
      }
      uint8_t selected = group.select(format);
      for (unsigned lane = 0; lane < 4; ++lane) {
        bool nonzero = group.magnitude[lane] != 0;
        if ((selected & (1u << lane)) != 0) {
          pruning.retained_nonzero += nonzero;
          insert(values, destination++, bits, compact(format, group.raw[lane]));
          size_t bit = map.selector_bit(row, begin + lane);
          selectors[bit / 32] |= 1u << (bit % 32);
        } else if (nonzero) {
          if (map.info.policy == Policy::require_sparse) {
            return Status::rejected;
          }
          float lost = kernels::magnitude(reader(row, begin + lane));
          ++pruning.removed;
          pruning.squared_error += static_cast<double>(lost) * lost;
          pruning.max_error = kernels::maximum(pruning.max_error, lost);
        }
      }
    }
    return Status::ok;
  }

  void copy_scales(quant::Input input, quant::Capacity capacity, size_t line) const {
    size_t group_size = map.info.spec().group_size();
    for (size_t k = 0; k < map.padded_depth(); k += group_size) {
      uint8_t raw = map.info.scaling == Scaling::mx ? 127 : 0x38;
      if (line < map.info.lines && k < map.info.depth) {
        raw = input.scales[line * capacity.scales_per_line + k / group_size];
      }
      insert(scales, map.scale_byte(line, k), 8, raw);
    }
  }

  /// The owner supplies disjoint, exact-sized planes from the checked map.
  Status write(quant::Input input) const {
    quant::Reader reader;
    Status status = quant::Reader::open(input, reader);
    if (status != Status::ok) {
      return status;
    }
    clear(values);
    clear(scales);
    clear(selectors);
    size_t bits = quant::encoding(map.info.format).bits;
    for (size_t line = 0; line < map.padded_lines(); ++line) {
      if (!scales.empty()) {
        copy_scales(input, reader.capacity(), line);
      }
      if (map.info.policy != Policy::dense) {
        status = compress_line(reader, line);
        if (status != Status::ok) {
          return status;
        }
      } else if (line < map.info.lines) {
        for (size_t k = 0; k < map.info.depth; ++k) {
          uint32_t raw = map.info.left() ? reader.raw(line, k) : reader.raw(k, line);
          insert(values, line * map.padded_depth() + k, bits, compact(map.info.format, raw));
        }
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::blas::wmma::detail
