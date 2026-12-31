// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

namespace aigpu::ccl::owner {

namespace {

void validate_input(const Shape& shape, const Input& input) {
  uint64_t expected = uint64_t{shape.queries} * shape.width;
  argument(expected == input.query_elements, "wrong query element count");
  argument(input.excluded_elements == shape.exclusions, "wrong exclusion count");
  if (!input.offset_elements) {
    argument(!shape.exclusions && !input.offsets, "missing or ambiguous exclusion offsets");
  } else {
    argument(input.offset_elements == uint64_t{shape.queries} + 1,
             "expected offsets for each query and one final sentinel");
  }
  span(input.queries, input.query_elements, "invalid query span");
  span(input.exclusions, input.excluded_elements, "invalid exclusion span");
  span(input.offsets, input.offset_elements, "invalid offset span");
  if (input.offsets) {
    argument(!input.offsets[0] && input.offsets[shape.queries] == shape.exclusions,
             "offsets must cover all exclusions");
  }
}

Bounds excluded(const Shape& shape, const Input& input, uint32_t index) {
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

void finite(const float* values, uint64_t count) {
  for (uint64_t i = 0; i < count; ++i) {
    require(arithmetic::finite(arithmetic::word(values[i])), AIGPU_CCL_NON_FINITE,
            "owner retrieval requires finite FP32 coordinates");
  }
}

Storage snapshot(const Shape& shape, const Plan& plan, const Input& input) {
  validate_input(shape, input);
  finite(input.queries, input.query_elements);
  Storage result;
  if (plan.pairs) {
    result.queries.assign(input.queries, input.queries + input.query_elements);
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
