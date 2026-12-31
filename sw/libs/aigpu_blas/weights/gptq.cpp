// SPDX-License-Identifier: Apache-2.0
#include "writer.hpp"

namespace aigpu::blas::weights {
namespace detail {
namespace {

/// The fields of one input column group may cross 32-bit boundaries.
/// A stride of N walks the packed input axis of qweight. qzeros has
/// consecutive words along its output axis instead.
struct WordStream {
  const uint32_t* base;
  size_t stride;

  uint32_t code(size_t index, const Shape& shape) const {
    size_t bit = index * shape.bits;
    size_t word = bit / 32;
    size_t shift = bit % 32;
    uint32_t raw = base[word * stride] >> shift;
    if (shift + shape.bits > 32) {
      raw |= base[(word + 1) * stride] << (32 - shift);
    }
    return raw & levels(shape);
  }

  bool clean(size_t count, const Shape& shape) const {
    size_t bits = count * shape.bits;
    return bits % 32 == 0 || !(base[(bits / 32) * stride] >> (bits % 32));
  }
};

struct ExportLayout {
  size_t rows;
  size_t width;
  size_t weight_words;
  size_t zero_words;
  size_t scale_elements;

  Status bind(const Gptq& a, const Shape& s, const Sizes& sizes, kernels::Region output) {
    if (a.flags & ~AIGPU_GPTQ_ADD_ONE || a.reserved || s.encoding != AIGPU_WEIGHT_AFFINE
        || s.outliers || !(s.bits == 2 || s.bits == 3 || s.bits == 4 || s.bits == 8)) {
      return Status::unsupported;
    }
    size_t input_bits;
    size_t output_bits;
    if (!kernels::checked_mul(s.cols, s.bits, input_bits)
        || !kernels::checked_mul(s.rows, s.bits, output_bits)) {
      return Status::overflow;
    }
    rows = kernels::ceil_div(input_bits, 32);
    width = kernels::ceil_div(output_bits, 32);
    if (!kernels::checked_mul(rows, s.rows, weight_words)
        || !kernels::checked_mul(sizes.groups, width, zero_words)
        || !kernels::checked_mul(sizes.groups, s.rows, scale_elements)) {
      return Status::overflow;
    }
    size_t map_size = ordered(s) ? s.cols : 0;
    Status status = exact(a.qweight, a.weight_words, weight_words);
    if (status == Status::ok) {
      status = exact(a.qzeros, a.zero_words, zero_words);
    }
    if (status == Status::ok) {
      status = exact(a.scales, a.scale_elements, scale_elements);
    }
    if (status == Status::ok) {
      status = exact(a.group_index, a.group_indices, map_size);
    }
    if (status != Status::ok) {
      return status;
    }
    if (output.overlaps(range(a.qweight, weight_words))
        || output.overlaps(range(a.qzeros, zero_words))
        || output.overlaps(range(a.scales, scale_elements))
        || output.overlaps(range(a.group_index, map_size))
        || output.overlaps(range(&a, 1)) || output.overlaps(range(&s, 1))) {
      return Status::overlap;
    }
    for (size_t row = 0; row < s.rows; ++row) {
      WordStream column{a.qweight + row, s.rows};
      if (!column.clean(s.cols, s)) {
        return Status::malformed;
      }
    }
    for (size_t group = 0; group < sizes.groups; ++group) {
      WordStream zeros{a.qzeros + group * width, 1};
      if (!zeros.clean(s.rows, s)) {
        return Status::malformed;
      }
    }
    return Status::ok;
  }
};

Status reorder(Writer& writer, const Shape& s, const Sizes& sizes, const uint32_t* index) {
  if (!ordered(s)) {
    return Status::ok;
  }
  // Stable grouping preserves the caller's order within each group.
  // The sum of all capacities is exactly K. Bounding every increment
  // by its group's true capacity also excludes short interior groups.
  std::vector<uint32_t> used(sizes.groups);
  for (size_t logical = 0; logical < s.cols; ++logical) {
    size_t group = index[logical];
    if (group >= sizes.groups || used[group] >= group_size(s, group)) {
      return Status::malformed;
    }
    size_t packed = group * s.group + used[group]++;
    Status status = writer.assign(packed, logical);
    if (status != Status::ok) {
      return status;
    }
  }
  return Status::ok;
}

} // namespace
} // namespace detail

Status import_gptq(const Shape& s, const Gptq& a, Span<uint8_t> image) {
  Sizes sizes;
  Status status = requirements(s, sizes);
  if (status == Status::ok) {
    status = detail::exact(image.data, image.size, sizes.image_bytes);
  }
  detail::ExportLayout layout;
  if (status == Status::ok) {
    status = layout.bind(a, s, sizes, image.region(image.size));
  }
  if (status != Status::ok) {
    return status;
  }
  detail::Writer writer(s, sizes);
  status = detail::reorder(writer, s, sizes, a.group_index);
  if (status != Status::ok) {
    return status;
  }
  for (size_t group = 0; group < sizes.groups; ++group) {
    detail::WordStream zeros{a.qzeros + group * layout.width, 1};
    for (size_t row = 0; row < s.rows; ++row) {
      float scale = a.scales[group * s.rows + row];
      uint32_t zero = zeros.code(row, s) + ((a.flags & AIGPU_GPTQ_ADD_ONE) != 0);
      if (zero > levels(s) || !kernels::finite(scale) || scale <= 0) {
        return Status::malformed;
      }
      auto record = writer.entry(row, group);
      record.affine(scale, zero);
      detail::WordStream column{a.qweight + row, s.rows};
      for (size_t j = 0; j < group_size(s, group); ++j) {
        size_t logical = writer.logical(group * s.group + j);
        record.code(j, column.code(logical, s));
      }
    }
  }
  return writer.commit(image);
}

} // namespace aigpu::blas::weights
