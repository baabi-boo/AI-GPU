// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"
#include <cstring>

namespace aigpu::ccl::mlp::detail {

ReductionPlan plan_reduction(const Topology& topology, const Partition& partition, Options options) {
  std::vector<Segment> segments;
  std::size_t elements = 0;
  auto include = [&](std::size_t index) {
    const auto& field = partition.destinations[index];
    if (field.placement == Placement::replicated) {
      invariant(field.element_bytes == sizeof(float) && field.elements() == field.global_elements(),
                "invalid FFN reduction region");
      segments.push_back({index, elements, field.elements()});
      elements = add(elements, field.elements());
    }
  };
  include(result);
  for (std::size_t i = 0; i < AIGPU_FFN_COUNT; ++i) {
    include(i);
  }
  const auto bytes = addressable(multiply(elements, sizeof(float)));
  auto request = TensorRequest::all_reduce(Type::f32, {elements}, Reduction::sum, Overflow::reject);
  auto tensor = TensorPlan::compile(topology, std::move(request), options);
  auto program = transport::Program::prepare(std::move(tensor));
  return {std::move(segments), elements, bytes, std::move(program)};
}

Floats pack(const ReductionPlan& plan, Outputs& outputs) {
  Floats buffer(plan.elements);
  for (const auto& segment : plan.segments) {
    const auto& values = destination(outputs, segment.destination);
    invariant(values.size() == segment.elements, "missing local FFN partial result");
    std::memcpy(buffer.data() + segment.first, values.data(), values.size() * sizeof(float));
  }
  return buffer;
}

void publish(const ReductionPlan& plan, const Result& reduced, Outputs& outputs) {
  invariant(reduced.bytes.size() == plan.bytes && !reduced.saturated, "invalid reduced FFN result");
  for (const auto& segment : plan.segments) {
    auto& values = destination(outputs, segment.destination);
    const auto* packed = reduced.bytes.data() + segment.first * sizeof(float);
    std::memcpy(values.data(), packed, segment.elements * sizeof(float));
  }
}

} // namespace aigpu::ccl::mlp::detail
