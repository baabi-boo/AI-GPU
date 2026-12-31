// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

namespace aigpu::ccl::owner {

namespace {

void validate_input(const Shape& shape, const TypedInput& input, Layout layout) {
  argument(input.excluded_elements == shape.exclusions, "wrong exclusion count");
  if (!input.offset_elements) {
    argument(!shape.exclusions && !input.offsets, "missing or ambiguous exclusion offsets");
  } else {
    argument(input.offset_elements == uint64_t{shape.queries} + 1,
             "expected offsets for each query and one final sentinel");
  }
  span(input.exclusions, input.excluded_elements, "invalid exclusion span");
  span(input.offsets, input.offset_elements, "invalid offset span");
  if (input.offsets) {
    argument(!input.offsets[0] && input.offsets[shape.queries] == shape.exclusions,
             "offsets must cover all exclusions");
  }
  validate_matrix(input.queries, input.query_bytes, uint64_t{shape.queries} * shape.width,
                  layout.queries);
}

Bounds excluded(const Shape& shape, const TypedInput& input, uint32_t index) {
  if (!input.offsets) {
    return {};
  }
  auto first = input.offsets[index];
  auto end = input.offsets[index + 1];
  argument(first <= end && end <= shape.exclusions, "invalid exclusion offsets");
  Bounds bounds{static_cast<uint32_t>(first), static_cast<uint32_t>(first)};
  uint32_t previous = 0;
  for (uint64_t i = first; i < end; ++i) {
    uint32_t id = input.exclusions[i];
    argument(id < shape.rows && id != shape.padding, "invalid excluded row");
    argument(i == first || previous < id, "expected strictly increasing exclusions per query");
    previous = id;
    bounds.first += id < shape.first;
    bounds.stop += id < shape.first + shape.owned;
  }
  return bounds;
}

} // namespace

void validate_matrix(const void* values, uint64_t bytes, uint64_t elements, Type type) {
  // The admitted dimensions bound even a no-op query envelope below
  // 2^58 bytes. Check the exact byte count before inspecting any data.
  const wire::Scalar scalar(type);
  auto width = scalar.width();
  argument(width && bytes == elements * width, "wrong owner matrix byte count");
  auto source = static_cast<const uint8_t*>(values);
  span(source, bytes, "invalid owner matrix span");
  if (type == Type::f32) {
    for (uint64_t offset = 0; offset < bytes; offset += sizeof(float)) {
      uint32_t bits;
      __builtin_memcpy(&bits, source + offset, sizeof(bits));
      require(arithmetic::finite(bits), AIGPU_CCL_NON_FINITE,
              "owner retrieval requires finite FP32 coordinates");
    }
    return;
  }
  for (uint64_t offset = 0; offset < bytes; offset += width) {
    float decoded;
    require(scalar.read(source + offset, decoded), AIGPU_CCL_NON_FINITE,
            "owner retrieval requires finite coordinates");
  }
}

Storage snapshot(const Shape& shape, const Plan& plan, const TypedInput& input, Layout layout) {
  validate_input(shape, input, layout);
  Storage result;
  if (plan.pairs) {
    auto source = static_cast<const uint8_t*>(input.queries);
    result.queries.assign(source, source + input.query_bytes);
    if (shape.exclusions) {
      result.exclusions.assign(input.exclusions, input.exclusions + shape.exclusions);
    }
    result.bounds.resize(shape.queries);
    result.cursors.resize(shape.queries);
    result.reply.resize(plan.pairs);
  }
  for (uint32_t index = 0; index < shape.queries; ++index) {
    Bounds bounds = excluded(shape, input, index);
    if (plan.pairs) {
      result.bounds[index] = bounds;
      auto& cursor = result.cursors[index];
      cursor.first = bounds.first;
      cursor.next = bounds.first;
      cursor.stop = bounds.stop;
    }
  }
  return result;
}

} // namespace aigpu::ccl::owner
